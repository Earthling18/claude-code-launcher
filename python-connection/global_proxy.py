"""The settings owner restores on explicit stop or EOF when the manager dies."""
import asyncio
import contextlib
import json
import os
from pathlib import Path
import sys

import native_proxy
import profiles
from resident import Resident


class Lease:
    def __init__(self, root, adapter):
        self.path = root / ".system-proxy-restore.json"
        self.adapter = adapter

    def acquire(self, port):
        self.release()
        target = self.adapter.target()
        before = self.adapter.read_or_change(target)
        after = self.adapter.desired(port)
        profiles.atomic_json(self.path, {"target": target, "before": before, "after": after})
        if not self.adapter.read_or_change(target, before, after):
            raise native_proxy.ProxyError("系统代理刚刚发生变化，请重新检查。")

    def release(self):
        if not self.path.exists():
            return
        record = json.loads(self.path.read_text(encoding="utf-8"))
        target, before, owned = (record[key] for key in ("target", "before", "after"))
        current = self.adapter.read_or_change(target, inspect=True)
        replacement = dict(current)
        if current == owned:
            replacement = before
        elif "HTTPPort" in owned:
            for prefix in ("HTTP", "HTTPS"):
                keys = [prefix+suffix for suffix in ("Enable", "Proxy", "Port")]
                if all(current.get(k) == owned[k] for k in keys[1:]):
                    for k in keys:
                        if k in before:
                            replacement[k] = before[k]
                        else:
                            replacement.pop(k, None)
        elif current["server"] == owned["server"]:
            replacement["server"] = before["server"]
            replacement["flags"] = (current["flags"] & ~2) | (before["flags"] & 2)
        elif any(part in current["server"] for part in owned["server"].split(";")):
            raise native_proxy.ProxyError("系统代理被其他应用部分修改。请在系统网络设置中移除本工具的本地端口，再关闭全局使用。")
        if replacement != current and not self.adapter.read_or_change(target, current, replacement):
            raise native_proxy.ProxyError("系统设置正在变化，请重试关闭全局使用。")
        self.path.unlink()


@contextlib.contextmanager
def worker_lock(root):
    file = (root / ".system-proxy.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            if file.tell() == 0:
                file.write(b"0")
                file.flush()
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        file.close()


def worker(root, port):
    with worker_lock(root):
        lease = Lease(root, native_proxy.backend())
        if not port:
            lease.release()
            return
        try:
            lease.acquire(port)
            print("READY", flush=True)
            sys.stdin.buffer.readline()
        finally:
            lease.release()


class GlobalSession:
    def __init__(self):
        self.resident = Resident()
        self.process = None

    @property
    def pending(self):
        return (profiles.ROOT / ".system-proxy-restore.json").is_file()

    def status(self):
        running = self.process is not None and self.process.returncode is None
        return {"on": running, "recover": (not running and self.pending),
                "profile": self.resident.profile, "port": self.resident.port}

    async def spawn(self, port):
        opts = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
        return await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).resolve()), str(profiles.ROOT), str(port),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, **opts)

    async def enable(self, profile):
        if self.status()["on"]:
            return
        await self.disable()
        state = await self.resident.start(profile)
        try:
            self.process = await self.spawn(state["port"])
            line = await asyncio.wait_for(self.process.stdout.readline(), 35)
            if line.strip() != b"READY":
                raise native_proxy.ProxyError(line.decode("utf-8", errors="replace").strip() or "系统代理未能启用。")
        except BaseException:
            await self.disable()
            raise

    async def disable(self):
        if self.process:
            self.process.stdin.close()
            await asyncio.wait_for(self.process.wait(), 35)
            self.process = None
        if self.pending:
            recover = await self.spawn(0)
            output, _ = await recover.communicate()
            if recover.returncode:
                raise native_proxy.ProxyError(output.decode("utf-8", errors="replace").strip() or "系统设置尚未恢复，请重试。")
        await self.resident.stop()


if __name__ == "__main__":
    try:
        worker(Path(sys.argv[1]), int(sys.argv[2]))
    except native_proxy.ProxyError as exc:
        print(str(exc), flush=True)
        sys.exit(1)
    except Exception:
        print("无法更改系统代理，请检查系统授权或重试恢复。", flush=True)
        sys.exit(1)
