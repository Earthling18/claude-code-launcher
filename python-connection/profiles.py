"""Portable profile store. Only this tool reads/writes connection credentials."""

import contextlib
import getpass
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import hashlib
import sys

# Windows pipes otherwise inherit the ANSI locale and cannot emit Chinese JSON.
if sys.platform == "win32":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent / "profiles"
PROFILE_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def default_rules():
    # The private distribution can supply its own split-DNS defaults.
    policy = ROOT / ".company-dns.json"
    company = json.loads(policy.read_text(encoding="utf-8-sig")) if policy.exists() else {"domains": [], "servers": []}
    return {
        "default": "proxy", "block": [], "proxy": [],
        "direct": ["localhost", "127.0.0.0/8", "::1/128", "10.0.0.0/8",
                   "172.16.0.0/12", "192.168.0.0/16", "*.cn"],
        "company_dns": company, "china_routing": {"enabled": True, "bundled": True},
    }


def selection():
    path = ROOT / ".current.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def current_profile():
    return selection().get("id", "")


def shared_blocks():
    path = ROOT / ".blocked.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def set_blocks(items, previous):
    if previous != shared_blocks():
        raise ValueError("屏蔽规则已被修改，请重新载入")
    if not isinstance(items, list) or len(items) > 4096:
        raise ValueError("屏蔽规则格式无效")
    validate_rules({"default": "proxy", "block": items})
    for rule in items:
        if "/" in rule:
            ipaddress.ip_network(rule, strict=False)
        elif not re.fullmatch(r"(?:\*\.)?[\w.-]+|[0-9a-fA-F:]+", rule):
            raise ValueError("屏蔽规则格式无效")
    atomic_json(ROOT / ".blocked.json", list(dict.fromkeys(items)))


def normalize_direct(value):
    if not isinstance(value, str):
        raise ValueError("请输入域名、IP 或网段")
    value = value.strip().lower().rstrip(".")
    try:
        if "/" in value:
            return str(ipaddress.ip_network(value, strict=False))
        return str(ipaddress.ip_address(value))
    except ValueError:
        pass
    suffix = value.startswith("*.")
    try:
        host = (value[2:] if suffix else value).encode("idna").decode("ascii")
    except UnicodeError:
        host = ""
    if (not host or len(host) > 253 or re.fullmatch(r"[0-9.]+", host)
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                       for part in host.split("."))):
        raise ValueError("请输入域名、IP 或网段，例如 *.example.com")
    return ("*." if suffix else "") + host


@contextlib.contextmanager
def store_lock(path, wait=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            if stream.tell() == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def direct_policy():
    """Initialize once even if two terminals start together."""
    path = ROOT / ".direct-list.json"
    with store_lock(ROOT / ".direct-list.lock"):
        policy = json.loads(path.read_text(encoding="utf-8")) if path.exists() else initial_direct_policy()
        if policy.get("version", 1) == 1:
            entries = policy["entries"]
            if "*.cn" in entries and "*.bigmodel.cn" in entries and "*.bigmodel.cn" not in policy["dns"]:
                entries.remove("*.bigmodel.cn")
            policy["version"] = 2
            atomic_json(path, policy)
        return policy


def initial_direct_policy():
    seed = default_rules()
    company = seed["company_dns"]
    entries = list(dict.fromkeys([*company["domains"], *seed["direct"], "*.localhost", "*.local"]))
    dns = {domain: company["servers"] for domain in company["domains"]}
    blocked = []
    for ident in list_profiles():
        try:
            cfg, _, _ = load(ident)
        except (ValueError, KeyError, OSError):
            continue
        legacy = cfg.get("company_dns", {})
        for domain in legacy.get("domains", []):
            dns.setdefault(domain, legacy["servers"])
        for rule in [*legacy.get("domains", []), *cfg.get("direct", [])]:
            if rule not in entries:
                entries.append(rule)
        blocked.extend(cfg.get("block", []))
    return {"entries": entries, "china": True, "dns": dns, "blocks": list(dict.fromkeys(blocked))}


def direct_view():
    policy = direct_policy()
    version = hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()
    return {key: policy[key] for key in ("entries", "china", "dns")} | {"revision": version}


def edit_direct(data):
    # All writes are serialized by the manager lock. CLI editors open the same page.
    view = direct_view()
    if data.get("revision") != view["revision"]:
        raise ValueError("清单已在其他窗口修改，请再试一次")
    policy = direct_policy()
    op = data.get("op")
    if op == "china" and type(data.get("enabled")) is bool:
        policy["china"] = data["enabled"]
    elif op == "remove" and data.get("value") in policy["entries"]:
        policy["entries"].remove(data["value"])
    elif op == "add":
        value = normalize_direct(data.get("value"))
        if value in policy["entries"]:
            raise ValueError("这条直连规则已经存在")
        if len(policy["entries"]) >= 4096:
            raise ValueError("直连条目已满")
        policy["entries"].append(value)
    else:
        raise ValueError("操作无效，请重新打开直连清单")
    atomic_json(ROOT / ".direct-list.json", policy)
    return direct_view()


def runtime_rules(config):
    policy = direct_policy()
    dns = {domain: policy["dns"][domain] for domain in policy["entries"] if domain in policy["dns"]}
    return dict(config, routing_mode="rules", default="proxy", proxy=[], block=policy["blocks"],
                direct=policy["entries"], company_dns={"domains": list(dns), "servers": list(dict.fromkeys(server for servers in dns.values() for server in servers))},
                private_resolvers=dns, china_routing={"enabled": policy["china"], "bundled": True})


def follow_id():
    # Existing fixed profile IDs always keep their original meaning.
    name = "follow-current"
    while name in list_profiles():
        name += "-"
    return name


def use(profile):
    config, _, _ = load(profile)
    data = selection()
    source = config.get("subscription_ref", {}).get("source", "")
    if source:
        data.setdefault("remembered", {})[source] = profile
    data.update(id=profile, source=source)
    atomic_json(ROOT / ".current.json", data)


def directory(profile):
    if not PROFILE_ID.fullmatch(profile):
        raise ValueError("方案 ID 只能包含字母、数字、横线和下划线")
    return ROOT / profile


def list_profiles():
    return sorted(
        p.name
        for p in ROOT.glob("*")
        if p.is_dir() and PROFILE_ID.fullmatch(p.name) and (
            (p / "config.json").is_file() or (p / "connection.json").is_file()
        )
    )


def labels():
    result = {}
    for ident in list_profiles():
        try:result[ident] = load(ident)[0].get("name") or ident
        except Exception:result[ident] = ident + "（需修复）"
    return result


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".save-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def certificate_pin(value):
    if value == "":
        return b""
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{64}|(?:[0-9a-fA-F]{2}:){31}[0-9a-fA-F]{2})", value):
        raise ValueError("证书指纹应为 SHA-256 的 64 个十六进制字符，可用冒号分隔")
    return bytes.fromhex(value.replace(":", ""))


def validate(c):
    if c.get("routing_mode", "rules") not in ("rules", "proxy_all"):
        raise ValueError("分流模式无效")
    if c.get("connection_type", "cloud") not in ("cloud", "node"):
        raise ValueError("连接类型无效")
    if c.get("connection_type") == "node":
        validate_rules(c)
        return
    ipaddress.ip_address(c["server_ip"])
    if type(c["server_port"]) is not int or not 1 <= c["server_port"] <= 65535:
        raise ValueError("服务器端口无效")
    name = c.get("server_name", "")
    if not isinstance(name, str) or any(ch.isspace() or ch in "/\\\r\n" for ch in name):
        raise ValueError("TLS 证书名称无效")
    certificate_pin(c.get("tls_fingerprint", ""))
    validate_rules(c)


def validate_rules(c):
    if c.get("default") not in ("proxy", "direct", "block"):
        raise ValueError("默认分流规则无效")
    for key in ("block", "proxy", "direct"):
        if not isinstance(c.get(key, []), list):
            raise ValueError("规则必须是列表")
        for rule in c.get(key, []):
            if not isinstance(rule, str) or not rule or any(x.isspace() for x in rule):
                raise ValueError("域名规则无效")
            if "/" in rule:
                ipaddress.ip_network(rule, strict=False)
    dns = c.get("company_dns", {})
    if dns.get("domains") and not dns.get("servers"):
        raise ValueError("公司域名必须同时指定公司 DNS")
    for server in dns.get("servers", []):
        ipaddress.IPv4Address(server)
    for domain in dns.get("domains", []):
        if (
            not isinstance(domain, str)
            or not domain
            or any(x.isspace() for x in domain)
        ):
            raise ValueError("公司域名规则无效")
    cn = c.get("china_routing", {})
    if cn.get("enabled") and cn.get("bundled") is not True:
        for key in ("domains_file", "ip_file"):
            path = Path(cn[key])
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("国内规则文件必须位于方案目录内")


def load(profile):
    base = directory(profile)
    bundle = base / "connection.json"
    if not bundle.is_file() and not (base / "config.json").is_file():
        raise ValueError("方案不存在，请先在“管理连接与分流”中创建或导入旧包")
    if bundle.is_file():
        data = json.loads(bundle.read_text(encoding="utf-8-sig"))
        if data.get("version") != 1:
            raise ValueError("连接方案版本不支持")
        c, creds = data["config"], data["credentials"]
    else:
        c = json.loads((base / "config.json").read_text(encoding="utf-8-sig"))
        creds = json.loads((base / "credentials.json").read_text(encoding="utf-8-sig"))
    validate(c)
    # Automatic OS routing by default; old hard-coded en0 is not portable.
    c.setdefault("interface", "")
    if c.get("connection_type") == "node":
        from nodes import validate as validate_node
        validate_node(creds.get("node"))
        return c, creds, base
    if not all(
        isinstance(creds.get(k), str) and creds[k] for k in ("username", "password")
    ):
        raise ValueError("缺少代理凭据")
    if ":" in creds["username"] or any(
        ch in creds["username"] + creds["password"] for ch in "\r\n"
    ):
        raise ValueError("代理凭据格式无效")
    return c, creds, base


def revision(profile):
    c, creds, _ = load(profile)
    return hashlib.sha256(json.dumps([c, creds], sort_keys=True).encode()).hexdigest()


def save(profile, c, creds, expected_revision=None):
    """One commit for endpoint + credentials. Legacy files remain a rollback copy.

    The manager serializes saves. An expected revision rejects stale browser tabs.
    """
    base = directory(profile)
    if profile in list_profiles():
        if expected_revision != revision(profile):
            raise ValueError("方案已被修改，请重新载入后再保存")
    elif base.exists():
        raise ValueError("目标目录已存在，不会覆盖")
    validate(c)
    if c.get("connection_type") == "node":
        from nodes import validate as validate_node
        validate_node(creds.get("node"))
    elif not all(isinstance(creds.get(k), str) and creds[k] for k in ("username", "password")):
        raise ValueError("请填写用户名和密码")
    if c.get("connection_type") != "node" and (":" in creds["username"] or any(ch in creds["username"] + creds["password"] for ch in "\r\n")):
        raise ValueError("认证信息格式无效")
    if len(c.get("name", "")) > 80:
        raise ValueError("方案名称不能超过 80 个字符")
    from routing import Router
    Router(c, base, None)
    atomic_json(base / "connection.json", {"version": 1, "config": c, "credentials": creds})
    return revision(profile)


def import_legacy(source, profile):
    source = Path(source).expanduser().resolve()
    dest = directory(profile)
    if dest.exists():
        raise ValueError("方案已存在，请使用新的方案 ID；旧文件不会覆盖")
    c = json.loads((source / "config.json").read_text(encoding="utf-8-sig"))
    creds = json.loads((source / "credentials.json").read_text(encoding="utf-8-sig"))
    c["interface"] = ""
    validate(c)
    ROOT.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".import-", dir=ROOT))
    try:
        cn = c.get("china_routing", {})
        if cn.get("enabled") and cn.get("bundled") is not True:
            for key in ("domains_file", "ip_file"):
                rel = Path(cn[key])
                origin = (source / rel).resolve()
                if not origin.is_relative_to(source):
                    raise ValueError("规则文件超出旧包目录")
                (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(origin, stage / rel)
        atomic_json(stage / "credentials.json", creds)
        atomic_json(stage / "config.json", c)
        from routing import Router

        Router(c, stage, None)
        if not all(
            isinstance(creds.get(k), str) and creds[k] for k in ("username", "password")
        ):
            raise ValueError("缺少代理凭据")
        os.rename(stage, dest)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def new_profile(profile):
    dest = directory(profile)
    if dest.exists():
        raise ValueError("方案已存在")
    c = {
        "server_ip": input("服务器 IP：").strip(),
        "server_port": int(input("TLS 端口：").strip()),
        "server_name": input("TLS 证书域名（可留空，默认校验 IP）：").strip(),
        "tls_fingerprint": input("服务端证书 SHA-256 指纹（可选）：").strip(),
        "interface": "",
        **default_rules(),
    }
    creds = {
        "username": input("代理用户名：").strip(),
        "password": getpass.getpass("代理密码（不显示）："),
    }
    validate(c)
    if not creds["username"] or not creds["password"]:
        raise ValueError("用户名和密码不能为空")
    atomic_json(dest / "credentials.json", creds)
    atomic_json(dest / "config.json", c)


def menu(profile):
    while True:
        print(f"\n连接与分流 · 当前方案 {profile}")
        print(
            "1 选择方案  2 导入旧代理包  3 新建连接  4 通用直连清单  6 诊断  7 更新连接凭据  0 退出"
        )
        choice = input("选择：").strip()
        try:
            if choice == "0":
                return
            if choice == "1":
                print("可选方案：" + ", ".join(list_profiles()))
                name = input("方案 ID：").strip()
                load(name)
                profile = name
            elif choice == "2":
                source = (
                    input("旧包目录（包含 config.json 和 credentials.json）：")
                    .strip()
                    .strip('"')
                )
                name = input("新方案 ID [default]：").strip() or "default"
                import_legacy(source, name)
                profile = name
                print("导入成功，旧包未修改。请在启动器重新检测并选择此方案。")
            elif choice == "3":
                name = input("新方案 ID：").strip()
                new_profile(name)
                profile = name
            elif choice in ("4", "5"):
                import manager
                manager.main(profile, page="rules")
            elif choice == "7":
                c, _, _ = load(profile)
                before = revision(profile)
                creds = {"username": input("代理用户名：").strip(),
                         "password": getpass.getpass("代理密码（不显示）：")}
                save(profile, c, creds, before)
                print("凭据已更新。")
            elif choice == "6":
                import runner

                runner.run(profile, [], doctor=True)
        except (ValueError, OSError, KeyError, json.JSONDecodeError) as exc:
            # Config/parser error text can contain file contents: never echo it.
            print(
                f"操作未完成（{type(exc).__name__}）；请检查方案、路径、端口和规则格式。原配置保持不变。"
            )
