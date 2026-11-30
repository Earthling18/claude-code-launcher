"""Loopback-only configuration UI. No global proxy, shell or service changes."""

import asyncio
import copy
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import secrets
import signal
import threading
import time
import urllib.parse
import webbrowser

import profiles
import latency
import global_proxy
import native_proxy
import launch_commands
import subscriptions
import launcher_presets
import components
from resident import Resident
from runner import child_environment
from desktop import DesktopSession

ASSETS = Path(__file__).parent / "web"
FIELDS = {"name", "server_ip", "server_port", "server_name", "tls_fingerprint", "interface", "default",
          "direct", "proxy", "block", "company_dns", "china_routing", "routing_mode", "connection_type", "subscription_ref"}


class Manager:
    def __init__(self, loop):
        self.loop = loop
        self.resident = Resident()
        self.system = global_proxy.GlobalSession()
        self.token = secrets.token_urlsafe(32)
        self.origin = ""
        self.stop = asyncio.Event()
        self.lock = threading.Lock()
        self.touched = time.monotonic()
        self.diagnostic = {"state": "idle"}
        self.probe_task = None
        self.diagnostics = {}
        self.batch_task = None
        self.batches = {}
        self.desktop = DesktopSession()
        self.component_task = None
        self.component_state = "ready" if components.available() else "missing"

    def call(self, coro):
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return future.result(timeout=45)
        except BaseException:
            future.cancel()
            raise

    async def state(self):
        return {"global_proxy": self.system.status(), "active": self.resident.snapshot(), "diagnostic": dict(self.diagnostic),
                "desktop": self.desktop.snapshot(), "components": self.component_state, "diagnostics": dict(self.diagnostics),
                "batches": copy.deepcopy(self.batches)}

    async def install_components(self):
        if self.component_task and not self.component_task.done():
            return {"state": "installing"}
        self.component_state = "installing"
        async def work():
            try:
                await components.install()
                self.component_state = "ready"
            except asyncio.CancelledError:
                self.component_state = "missing"
                raise
            except Exception:
                self.component_state = "failed"
        self.component_task = asyncio.create_task(work())
        return {"state": self.component_state}

    async def session(self, profile):
        if not self.resident.server or self.resident.profile != profile:
            raise ValueError("请先启动所选方案的常驻代理")
        return {"port": self.resident.port, "token": ""}

    def probing(self):
        return any(task and not task.done() for task in (self.probe_task, self.batch_task))

    async def begin_probe(self, profile, settings=None):
        if self.probing():
            raise ValueError("诊断正在进行")
        if settings is None:
            profiles.load(profile)
        self.diagnostic = {"state": "running", "profile": profile}
        self.probe_task = asyncio.create_task(self.probe(profile, settings))
        return dict(self.diagnostic)

    async def probe(self, profile, settings=None):
        try:
            self.diagnostic = await self.measure(profile, settings)
        except asyncio.CancelledError:
            self.diagnostic = {"state": "cancelled", "profile": profile, "time": time.time()}
            raise
        finally:
            self.diagnostics[profile] = dict(self.diagnostic)

    async def measure(self, profile, settings):
        test = Resident()
        try:
            config, creds, base = settings or profiles.load(profile)
            state = await test.start(profile, settings=(latency.force_probe_route(profiles.runtime_rules(config)), creds, base))
            result = await latency.check(child_environment(state["port"]))
            if test.relay.last_error:
                result = {"state": "failed", "error": test.relay.last_error}
            elif result["state"] == "response" and not test.relay.stats["proxy"]:
                result = {"state": "failed", "error": "PROXY_ROUTE"}
        except Exception:
            result = {"state": "failed", "error": "DIAGNOSTIC"}
        finally:
            await test.stop()
        return dict(result, profile=profile, time=time.time())

    async def begin_batch(self, source, rows):
        if self.probing():
            raise ValueError("诊断正在进行")
        pending = [r for r in rows if not r["reason"]]
        if not pending:
            raise ValueError("没有可检测的兼容节点")
        batch = {"state": "running", "started": time.time(), "total": len(pending),
                 "skipped": len(rows)-len(pending), "passed": 0, "failed": 0, "nodes": {}}
        self.batches[source] = batch
        self.batch_task = asyncio.create_task(self.run_batch(source, iter(pending), batch))
        return {"total": len(pending)}

    async def run_batch(self, source, pending, batch):
        async def work():
            for row in pending:
                key = row["id"]
                batch["nodes"][key] = {"state": "running"}
                try:
                    ident, settings = subscriptions.candidate(source, key, snapshot=row["node"])
                    result = await self.measure(ident, settings)
                except Exception:
                    result = {"state": "failed", "error": "DIAGNOSTIC", "time": time.time()}
                batch["nodes"][key] = result
                batch["passed" if result["state"] == "response" else "failed"] += 1
        try:
            async with asyncio.TaskGroup() as workers:
                for _ in range(min(4, batch["total"])):
                    workers.create_task(work())
            batch["state"] = "done"
        finally:
            if batch["state"] == "running":
                batch["state"] = "cancelled"
            for item in batch["nodes"].values():
                if item["state"] == "running":
                    item.update(state="cancelled", time=time.time())

    async def stop_batch(self, source=None, forget=False):
        for key, batch in list(self.batches.items()):
            if source is not None and source != key:
                continue
            if batch["state"] == "running" and self.batch_task:
                self.batch_task.cancel()
                await asyncio.gather(self.batch_task, return_exceptions=True)
                batch["state"] = "cancelled"
            if forget:
                del self.batches[key]

    async def cancel_probe(self):
        if self.probe_task and not self.probe_task.done():
            self.probe_task.cancel()
            await asyncio.gather(self.probe_task, return_exceptions=True)

    async def quit(self, confirmed=()):
        running = {name for name, active in (
            ("global", self.system.status()["on"]), ("shared", self.resident.server),
            ("desktop", self.desktop.process)) if active}
        if running.difference(confirmed):
            raise ValueError("连接状态已变化，请重新点击退出并确认。")
        await self.system.disable()
        if self.component_task and not self.component_task.done():
            self.component_task.cancel()
            await asyncio.gather(self.component_task, return_exceptions=True)
        await self.desktop.stop()
        await self.resident.stop()
        self.stop.set()


def profile_view(profile):
    c, _, _ = profiles.load(profile)
    return {"id": profile, "revision": profiles.revision(profile),
            "config": {k: v for k, v in c.items() if k in FIELDS},
            "has_credentials": True}


def handler_for(manager):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Connection"

        def log_message(self, *_):
            pass  # No access URLs, tokens or request bodies in logs.

        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def reply(self, status, data, mime="application/json; charset=utf-8"):
            content = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(content)

        def authorized(self):
            if self.headers.get("Host") != urllib.parse.urlsplit(manager.origin).netloc:
                return False
            origin = self.headers.get("Origin")
            if origin is not None and origin != manager.origin:
                return False
            return hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + manager.token)

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if self.headers.get("Host") != urllib.parse.urlsplit(manager.origin).netloc:
                self.reply(403, {"error": "请求来源不匹配"})
                return
            assets = {"/": ("index.html", "text/html; charset=utf-8"),
                      "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                      "/style.css": ("style.css", "text/css; charset=utf-8")}
            if parsed.path in assets:
                name, mime = assets[parsed.path]
                self.reply(200, (ASSETS / name).read_bytes(), mime)
                return
            if not self.authorized():
                self.reply(403, {"error": "管理页已失效，请从启动器重新打开"})
                return
            manager.touched = time.monotonic()
            try:
                with manager.lock:
                    if parsed.path == "/api/state":
                        rows = []
                        for ident in profiles.list_profiles():
                            try:
                                c, _, _ = profiles.load(ident)
                                rows.append({"id": ident, "name": c.get("name") or ident, "type": c.get("connection_type", "cloud"), "subscription_ref": c.get("subscription_ref")})
                            except Exception:
                                rows.append({"id": ident, "name": ident + "（配置需修复）"})
                        self.reply(200, dict(manager.call(manager.state()), profiles=rows, windows=os.name == "nt", current=profiles.current_profile(), source=profiles.selection().get("source", "")))
                    elif parsed.path == "/api/direct-list":
                        self.reply(200, profiles.direct_view())
                    elif parsed.path == "/api/blocks":
                        self.reply(200, {"rules": profiles.shared_blocks()})
                    elif parsed.path == "/api/default-rules":
                        self.reply(200, profiles.default_rules())
                    elif parsed.path == "/api/subscriptions":
                        self.reply(200, {"sources": subscriptions.view()})
                    elif parsed.path == "/api/profile":
                        ident = urllib.parse.parse_qs(parsed.query).get("id", [""])[0]
                        self.reply(200, profile_view(ident))
                    else:
                        self.reply(404, {"error": "不存在的操作"})
            except Exception:
                self.reply(400, {"error": "读取失败，请检查方案文件和配置格式"})

        def do_POST(self):
            if not self.authorized() or self.headers.get("Origin") != manager.origin:
                self.reply(403, {"error": "请求来源或管理凭据无效"})
                return
            try:
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    raise ValueError()
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 3 * 1024 * 1024:
                    raise ValueError()
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError()
                manager.touched = time.monotonic()
                with manager.lock:
                    path = urllib.parse.urlsplit(self.path).path
                    if path == "/api/launcher/preset":
                        try:
                            self.reply(200, launcher_presets.add(data.get("id")))
                        except launcher_presets.RegistrationError as exc:
                            self.reply(409, {"error": str(exc)})
                        except OSError:
                            self.reply(400, {"error": "无法写入启动器配置，请检查当前用户的文件权限后重试。"})
                    elif path == "/api/components/install":
                        self.reply(200, manager.call(manager.install_components()))
                    elif path == "/api/subscriptions/rename":
                        result = subscriptions.rename_source(data.get("id"), data.get("name"))
                        self.reply(200, dict(result, **launcher_presets.sync_names(source=result["id"], renamed=True)))
                    elif path == "/api/subscriptions/import":
                        old_name = subscriptions.catalog()["sources"].get(data.get("id"), {}).get("name")
                        result = subscriptions.import_source(data.get("name", ""), data.get("text", ""), data.get("url", ""), data.get("id"))
                        manager.call(manager.stop_batch(result["id"], forget=True))
                        if data.get("id") and data.get("name"):
                            result.update(launcher_presets.sync_names(source=result["id"], renamed=old_name != data["name"].strip()))
                        self.reply(200, result)
                    elif path == "/api/subscriptions/select":
                        result = subscriptions.select(data["source"], data["node"])
                        profiles.use(result["id"])
                        self.reply(200, dict(result, **launcher_presets.sync_names(follow_only=True)))
                    elif path == "/api/command":
                        if not profiles.current_profile():
                            self.reply(400, {"error": "请先到配置页选用连接"})
                            return
                        try:
                            command = launch_commands.build(data, profiles.follow_id())
                        except ValueError:
                            self.reply(400, {"error": "请选择本机终端并填写完整目录，或留空使用当前目录。"})
                            return
                        self.reply(200, {"command": command})
                    elif path == "/api/direct-list":
                        try:
                            self.reply(200, profiles.edit_direct(data))
                        except ValueError as exc:
                            self.reply(400, {"error": str(exc)})
                    elif path == "/api/blocks":
                        try:
                            profiles.set_blocks(data["rules"], data["previous"])
                        except ValueError:
                            self.reply(409 if data["previous"] != profiles.shared_blocks() else 400,
                                       {"error": "规则已变化或格式无效。每行填写域名、*.域名、IP 或网段，可重新载入已保存的清单。"})
                            return
                        self.reply(200, {"rules": profiles.shared_blocks()})
                    elif path == "/api/subscriptions/choose":
                        result = subscriptions.choose_source(data["id"])
                        self.reply(200, dict(result, **launcher_presets.sync_names(follow_only=True)))
                    elif path == "/api/subscriptions/remove":
                        subscriptions.remove_source(data["id"])
                        manager.call(manager.stop_batch(data["id"], forget=True))
                        self.reply(200, {"ok": True})
                    elif path == "/api/cloud/edit":
                        profile = data["id"]
                        cfg, creds, _ = profiles.load(profile)
                        if cfg.get("connection_type", "cloud") != "cloud":
                            raise ValueError("请选择云方案")
                        self.reply(200, dict(profile_view(profile), credentials={k: creds[k] for k in ("username", "password")}))
                    elif path == "/api/cloud/saved-auth":
                        cfg, creds, _ = profiles.load(data["id"])
                        if cfg.get("connection_type", "cloud") != "cloud":
                            raise ValueError("请选择云方案")
                        self.reply(200, {k: creds[k] for k in ("username", "password")})
                    elif path == "/api/subscriptions/saved-url":
                        source = subscriptions.catalog()["sources"].get(data["id"])
                        if not source:
                            raise ValueError("订阅不存在")
                        self.reply(200, {"url": source.get("url", "")})
                    elif path == "/api/subscriptions/test-all":
                        source = subscriptions.catalog()["sources"].get(data["id"])
                        if not source:
                            raise ValueError("订阅不存在")
                        self.reply(200, manager.call(manager.begin_batch(data["id"], source["nodes"])))
                    elif path == "/api/subscriptions/cancel-all":
                        manager.call(manager.stop_batch(data["id"]))
                        self.reply(200, {"ok": True})
                    elif path == "/api/subscriptions/test":
                        ident, settings = subscriptions.candidate(data["source"], data["node"])
                        ident = "test-" + ident
                        self.reply(200, manager.call(manager.begin_probe(ident, settings)))
                    elif path == "/api/use":
                        profiles.use(data["id"])
                        self.reply(200, dict(id=data["id"], **launcher_presets.sync_names(follow_only=True)))
                    elif path == "/api/save":
                        ident = data.get("id") or "connection-" + secrets.token_hex(6)
                        old, creds = {}, {}
                        if ident in profiles.list_profiles():
                            old, creds, _ = profiles.load(ident)
                            if data.get("revision") != profiles.revision(ident):
                                self.reply(409, {"error": "方案已被修改，请重新载入再编辑"})
                                return
                        edited = data.get("config", {})
                        if not isinstance(edited, dict) or set(edited) - FIELDS:
                            raise ValueError()
                        if old and (edited.get("connection_type", old.get("connection_type", "cloud")) != old.get("connection_type", "cloud") or edited.get("subscription_ref", old.get("subscription_ref")) != old.get("subscription_ref")):
                            raise ValueError()
                        c = dict(old, **edited)
                        replacement = data.get("credentials")
                        if replacement:
                            creds = replacement
                        profiles.save(ident, c, creds, data.get("revision"))
                        result = profile_view(ident)
                        if old:
                            sync_label = old.get("name") != c.get("name") or (old == c and not replacement)
                            result.update(launcher_presets.sync_names(profile=ident, renamed=sync_label))
                        self.reply(200, result)
                    elif path == "/api/global/on":
                        manager.call(manager.system.enable(profiles.current_profile()))
                        self.reply(200, manager.system.status())
                    elif path == "/api/global/off":
                        manager.call(manager.system.disable())
                        self.reply(200, manager.system.status())
                    elif path == "/api/start":
                        port = data.get("port", 0)
                        if type(port) is not int or not 0 <= port <= 65535:
                            raise ValueError()
                        self.reply(200, manager.call(manager.resident.start(data["id"], port)))
                    elif path == "/api/stop":
                        manager.call(manager.resident.stop())
                        self.reply(200, {"state": "stopped"})
                    elif path == "/api/diagnose":
                        self.reply(200, manager.call(manager.begin_probe(data["id"])))
                    elif path == "/api/cancel-diagnostic":
                        manager.call(manager.cancel_probe())
                        self.reply(200, {"ok": True})
                    elif path == "/api/session":
                        self.reply(200, manager.call(manager.session(data["id"])))
                    elif path == "/api/desktop/start":
                        try:
                            result = manager.call(manager.desktop.start(data["id"], data.get("mode", "existing")))
                        except ValueError as exc:
                            if str(exc) == "DESKTOP_QUIT_REQUIRED":
                                self.reply(409, {"error": "请先在 Codex 菜单中选择“退出”（Mac：⌘Q，含之前的试用窗口），再回来点击打开。仅关闭窗口不够；我们不会强制退出或修改你的记录。", "code": "DESKTOP_QUIT_REQUIRED"})
                                return
                            raise
                        self.reply(200, result)
                    elif path == "/api/desktop/stop":
                        manager.call(manager.desktop.stop())
                        self.reply(200, {"state": "stopped"})
                    elif path == "/api/quit":
                        manager.call(manager.quit(data.get("confirmed", [])))
                        self.reply(200, {"ok": True})
                    else:
                        self.reply(404, {"error": "不存在的操作"})
            except native_proxy.ProxyError as exc:
                self.reply(409, {"error": str(exc)})
            except ValueError as exc:
                path = urllib.parse.urlsplit(self.path).path
                if path == "/api/quit":
                    self.reply(409 if data.get("confirmed") else 400, {"error": "连接状态已变化，请再点一次退出，确认要关闭的连接。"})
                elif path == "/api/save":
                    self.reply(400, {"error": "保存失败，请检查 IP、端口、TLS 证书域名、认证及分流格式。原方案仍可使用。"})
                elif path.startswith("/api/subscriptions/"):
                    safe = {
                        "诊断正在进行", "没有可检测的兼容节点", "订阅不存在", "请填写订阅名称（最多 80 字）", "请先安装节点支持组件", "请输入完整 HTTPS 订阅地址", "订阅获取失败；检查地址、有效期及网络，也可以粘贴配置内容",
                        "更新后的订阅没有支持的节点；保留原节点，请检查订阅类型", "订阅过大", "订阅为空", "订阅不存在",
                        "没有找到有效节点列表（最多 2000 个）", "没有找到节点", "SS URI 无效",
                        "订阅发生跳转，请使用服务商的最终 HTTPS 订阅地址", "订阅含 YAML 引用；请导出不带引用的节点列表",
                        "不支持内网订阅地址", "请填写订阅名称（最多 80 字）"
                    }
                    message = str(exc) if str(exc) in safe else "无法导入或读取节点。请检查链接是否有效，或粘贴 SS 链接、Clash YAML / JSON 配置。"
                    self.reply(400, {"error": message})
                else:
                    self.reply(400, {"error": "操作未完成，请检查所选连接和配置。"})
            except Exception:
                message = ("客户端未打开：检查官方客户端安装；已有专用窗口时请先退出它再试。原客户端未修改。"
                           if urllib.parse.urlsplit(self.path).path.startswith("/api/desktop/") else
                           "操作未完成，请检查连接设置后重试。")
                self.reply(400, {"error": message})
    return Handler


def single_manager():
    return profiles.store_lock(profiles.ROOT / ".manager.lock", wait=False)


async def run(profile, open_browser=True, start_resident=False, port=0, page="apps"):
    manager = Manager(asyncio.get_running_loop())
    launcher_presets.sync_names()  # Repair display names left by older versions.
    if manager.system.pending:
        with contextlib.suppress(native_proxy.ProxyError):
            await manager.system.disable()
    if start_resident:
        await manager.resident.start(profile, port)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(manager))
    server.daemon_threads = True
    manager.origin = f"http://127.0.0.1:{server.server_port}"
    runtime = profiles.ROOT / ".manager.json"
    profiles.atomic_json(runtime, {"origin": manager.origin, "token": manager.token})
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = manager.origin + "/#" + urllib.parse.urlencode({"token": manager.token, "profile": profile, "page": page})
    print(f"连接管理页：{manager.origin}", flush=True)
    print("使用全局代理时，请保留这个终端窗口。网页可以关，再次打开会回到同一个连接助手。", flush=True)
    print("点网页右上角「退出连接助手」可结束管理并关闭全局代理。单独启动的 CLI 终端可继续使用。", flush=True)
    if open_browser:
        await asyncio.to_thread(webbrowser.open, url)
    registered = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            manager.loop.add_signal_handler(sig, manager.stop.set)
            registered.append(sig)
        except NotImplementedError:
            pass
    try:
        while not manager.stop.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(manager.stop.wait(), 5)
            # No proxy ownership => stale management page may exit. Active
            # residents deliberately remain alive until explicitly stopped.
            if not manager.system.resident.server and not manager.resident.server and not manager.desktop.process and time.monotonic() - manager.touched > 900:
                manager.stop.set()
    finally:
        if manager.component_task and not manager.component_task.done():
            manager.component_task.cancel()
            await asyncio.gather(manager.component_task, return_exceptions=True)
        with contextlib.suppress(native_proxy.ProxyError):
            await manager.system.disable()
        await manager.stop_batch()
        await manager.cancel_probe()
        await manager.desktop.stop()
        await manager.resident.stop()
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        runtime.unlink(missing_ok=True)
        for sig in registered:
            manager.loop.remove_signal_handler(sig)


def existing_manager():
    """The lock can become visible before the manager has published its port."""
    import http.client
    deadline = time.monotonic() + 4
    while True:
        conn = None
        try:
            data = json.loads((profiles.ROOT / ".manager.json").read_text(encoding="utf-8-sig"))
            address = urllib.parse.urlsplit(data["origin"])
            if address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port:
                raise ValueError("管理页地址无效")
            conn = http.client.HTTPConnection(address.hostname, address.port, timeout=2)
            conn.request("GET", "/api/state", headers={"Authorization": "Bearer " + data["token"]})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError("管理页验证失败")
            return data, conn, json.loads(response.read())
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            if conn:
                conn.close()
            if time.monotonic() >= deadline:
                raise ValueError("连接助手暂时没有响应。请稍后重新打开。") from None
            time.sleep(0.1)


def main(profile="default", open_browser=True, start_resident=False, port=0, page="apps"):
    lock = single_manager()
    try:
        lock.__enter__()
    except (BlockingIOError, PermissionError):
        # Reopen this installation's existing manager, never start a second one.
        import http.client
        data, conn, state = existing_manager()
        try:
            if start_resident:
                active = state["active"]
                if active["state"] != "stopped":
                    if active["profile"] != profile or (port and active["port"] != port):
                        raise ValueError("已有其他常驻连接，请先在管理页停止")
                else:
                    conn.request("POST", "/api/start", json.dumps({"id": profile, "port": port}), headers={
                        "Authorization": "Bearer " + data["token"], "Origin": data["origin"],
                        "Content-Type": "application/json",
                    })
                    response = conn.getresponse()
                    response.read()
                    if response.status != 200:
                        raise ValueError("常驻启动失败，请检查管理页")
        finally:
            conn.close()
        if open_browser:
            print("已打开正在运行的连接助手，当前代理继续使用。", flush=True)
            webbrowser.open(data["origin"] + "/#" + urllib.parse.urlencode({"token": data["token"], "profile": profile, "page": page}))
        return
    try:
        asyncio.run(run(profile, open_browser, start_resident, port, page))
    finally:
        lock.__exit__(None, None, None)


def attach(profile, args):
    """Explicit terminal attachment. Secrets travel only in local HTTP/env."""
    import http.client
    import subprocess
    import sys
    import runner
    data = json.loads((profiles.ROOT / ".manager.json").read_text(encoding="utf-8-sig"))
    address = urllib.parse.urlsplit(data["origin"])
    if address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port:
        raise ValueError("管理页地址无效")
    conn = http.client.HTTPConnection(address.hostname, address.port, timeout=5)
    try:
        conn.request("POST", "/api/session", json.dumps({"id": profile}), headers={
            "Authorization": "Bearer " + data["token"], "Origin": data["origin"],
            "Content-Type": "application/json",
        })
        reply = conn.getresponse()
        if reply.status != 200:
            raise ValueError("请先在管理页启动所选方案的常驻代理")
        session = json.loads(reply.read(8192))
    finally:
        conn.close()
    argv = asyncio.run(runner.isolated_child_argv(args))
    runner.own_windows_process_tree()
    interactive = sys.stdin.isatty()
    grouped = os.name != "nt" and not interactive
    child = subprocess.Popen(argv, env=child_environment(session["port"]),
                             start_new_session=grouped)
    handlers = []
    terminating = False

    def signal_group(sig):
        try:
            os.killpg(child.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            # macOS can report EPERM for a group whose last member just exited.
            # A live child still means cleanup really failed: do not hide it.
            if child.poll() is None:
                raise

    def forward(sig, _frame):
        nonlocal terminating
        if child.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                if grouped:
                    signal_group(sig)
                elif sig != signal.SIGINT:
                    child.send_signal(sig)
        if sig != signal.SIGINT:
            terminating = True
            raise SystemExit(128 + sig)

    print("[connection] 使用常驻代理；退出此次 CLI 不会停止常驻代理。", flush=True)
    try:
        for sig in ([signal.SIGINT] if os.name == "nt" else [signal.SIGINT, signal.SIGTERM, signal.SIGHUP]):
            handlers.append((sig, signal.signal(sig, forward)))
        code = child.wait()
        return code if code >= 0 else 128 - code
    finally:
        if grouped and not terminating:
            signal_group(signal.SIGTERM)
        elif not grouped and not terminating and child.poll() is None:
            child.terminate()
        if child.poll() is None:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if grouped:
                    signal_group(signal.SIGKILL)
                else:
                    child.kill()
                child.wait()
        for sig, previous in handlers:
            signal.signal(sig, previous)

