"""Native HTTP(S) proxy settings, scoped to the active Mac service or Windows LAN."""
import contextlib
import ctypes as C
import plistlib
import re
import subprocess
import sys


class ProxyError(ValueError):
    pass


CONFLICT = "已有系统代理或 VPN 正在使用。请先关闭它，或选择仅终端使用。"
PERMISSION = "系统未允许修改网络设置。请检查系统授权后重试。"


class MacSettings:
    fields = ("HTTPEnable", "HTTPProxy", "HTTPPort", "HTTPSEnable", "HTTPSProxy", "HTTPSPort")

    def __init__(self, prefs_file=None):
        self.prefs_file = prefs_file
        def library(name):
            return C.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")
        self.cf = library("CoreFoundation")
        self.sc = library("SystemConfiguration")
        self.security = library("Security")
        ptr, size, byte = C.c_void_p, C.c_long, C.c_ubyte
        def bind(lib, name, result, *args):
            f = getattr(lib, name)
            f.restype, f.argtypes = result, args
        bind(self.cf, "CFRelease", None, ptr)
        bind(self.cf, "CFStringCreateWithCString", ptr, ptr, C.c_char_p, C.c_uint32)
        bind(self.cf, "CFDataCreate", ptr, ptr, C.c_char_p, size)
        bind(self.cf, "CFDataGetLength", size, ptr)
        bind(self.cf, "CFDataGetBytePtr", ptr, ptr)
        bind(self.cf, "CFPropertyListCreateData", ptr, ptr, ptr, size, size, ptr)
        bind(self.cf, "CFPropertyListCreateWithData", ptr, ptr, ptr, size, ptr, ptr)
        bind(self.sc, "SCPreferencesCreateWithAuthorization", ptr, ptr, ptr, ptr, ptr)
        bind(self.sc, "SCPreferencesLock", byte, ptr, byte)
        bind(self.sc, "SCPreferencesUnlock", byte, ptr)
        bind(self.sc, "SCPreferencesSynchronize", None, ptr)
        bind(self.sc, "SCPreferencesPathGetValue", ptr, ptr, ptr)
        bind(self.sc, "SCPreferencesPathSetValue", byte, ptr, ptr, ptr)
        bind(self.sc, "SCPreferencesCommitChanges", byte, ptr)
        bind(self.sc, "SCPreferencesApplyChanges", byte, ptr)
        bind(self.security, "AuthorizationCreate", C.c_int32, ptr, ptr, C.c_uint32, C.POINTER(ptr))
        bind(self.security, "AuthorizationFree", C.c_int32, ptr, C.c_uint32)

    def target(self):
        output = subprocess.check_output(["/usr/sbin/scutil", "--proxy"], text=True)
        if re.search(r"^\s*(?:HTTPEnable|HTTPSEnable|SOCKSEnable|ProxyAutoConfigEnable|ProxyAutoDiscoveryEnable)\s*:\s*1\s*$", output, re.M):
            raise ProxyError(CONFLICT)
        for version in ("IPv4", "IPv6"):
            state = subprocess.check_output(["/usr/sbin/scutil"], input=f"show State:/Network/Global/{version}\n", text=True)
            if re.search(r"PrimaryInterface\s*:\s*(?:utun|ppp|ipsec|tun)", state):
                raise ProxyError(CONFLICT)
            match = re.search(r"PrimaryService\s*:\s*([0-9a-fA-F-]{36})\s*$", state, re.M)
            if match:
                return match.group(1)
        raise ProxyError("未找到活动网络，请连接网络后再试。")

    def desired(self, port):
        return {k: (1 if k.endswith("Enable") else port if k.endswith("Port") else "127.0.0.1") for k in self.fields}

    def read_or_change(self, target, expected=None, replacement=None, inspect=False):
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", target):
            raise ProxyError("网络服务标识无效。")
        with contextlib.ExitStack() as stack:
            def owned(value):
                if not value:
                    raise ProxyError(PERMISSION)
                stack.callback(self.cf.CFRelease, value)
                return value
            def string(text):
                return owned(self.cf.CFStringCreateWithCString(None, text.encode(), 0x08000100))
            auth = C.c_void_p()
            if expected is not None and not self.prefs_file:
                if self.security.AuthorizationCreate(None, None, 0, C.byref(auth)):
                    raise ProxyError(PERMISSION)
                stack.callback(self.security.AuthorizationFree, auth, 0)
            prefs = owned(self.sc.SCPreferencesCreateWithAuthorization(None, string("CC 连接助手"), string(self.prefs_file) if self.prefs_file else None, auth))
            if expected is not None:
                if not self.sc.SCPreferencesLock(prefs, False):
                    raise ProxyError(PERMISSION)
                stack.callback(self.sc.SCPreferencesUnlock, prefs)
                self.sc.SCPreferencesSynchronize(prefs)
            path = string(f"/NetworkServices/{target}/Proxies")
            raw = self.sc.SCPreferencesPathGetValue(prefs, path)
            if not raw:
                raise ProxyError("当前网络服务没有可用的代理配置。")
            data = owned(self.cf.CFPropertyListCreateData(None, raw, 100, 0, None))
            config = plistlib.loads(C.string_at(self.cf.CFDataGetBytePtr(data), self.cf.CFDataGetLength(data)))
            current = {k: config[k] for k in self.fields if k in config}
            if inspect:
                return current
            if expected is None:
                if any(config.get(k) for k in ("HTTPEnable", "HTTPSEnable", "SOCKSEnable", "ProxyAutoConfigEnable", "ProxyAutoDiscoveryEnable")):
                    raise ProxyError(CONFLICT)
                return current
            if current != expected:
                return False
            for k in self.fields:
                config.pop(k, None)
            config.update(replacement)
            encoded = plistlib.dumps(config)
            data = owned(self.cf.CFDataCreate(None, encoded, len(encoded)))
            value = owned(self.cf.CFPropertyListCreateWithData(None, data, 0, None, None))
            if not self.sc.SCPreferencesPathSetValue(prefs, path, value) or not self.sc.SCPreferencesCommitChanges(prefs):
                raise ProxyError(PERMISSION)
            if not self.prefs_file and not self.sc.SCPreferencesApplyChanges(prefs):
                raise ProxyError(PERMISSION)
            return True


class WindowsSettings:
    def __init__(self):
        from ctypes import wintypes as W
        class Value(C.Union):
            _fields_ = [("number", W.DWORD), ("text", C.c_void_p), ("time", W.FILETIME)]
        class Option(C.Structure):
            _fields_ = [("key", W.DWORD), ("value", Value)]
        class Options(C.Structure):
            _fields_ = [("size", W.DWORD), ("connection", W.LPWSTR), ("count", W.DWORD),
                        ("error", W.DWORD), ("options", C.POINTER(Option))]
        self.Option, self.Options = Option, Options
        self.api = C.WinDLL("wininet", use_last_error=True)
        self.api.InternetQueryOptionW.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, C.POINTER(W.DWORD)]
        self.api.InternetSetOptionW.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.DWORD]
        self.free = C.WinDLL("kernel32").GlobalFree
        self.free.argtypes, self.free.restype = [C.c_void_p], C.c_void_p

    def target(self):
        return "LAN"

    def desired(self, port):
        endpoint = f"127.0.0.1:{port}"
        return {"flags": 3, "server": f"http={endpoint};https={endpoint}"}

    def options(self, flags_key):
        items = (self.Option * 2)()
        items[0].key, items[1].key = flags_key, 2
        return self.Options(C.sizeof(self.Options), None, 2, 0, items), items

    def read(self):
        from ctypes import wintypes as W
        for key in (10, 1):  # FLAGS_UI, then FLAGS on older systems
            opts, items = self.options(key)
            size = W.DWORD(C.sizeof(opts))
            if self.api.InternetQueryOptionW(None, 75, C.byref(opts), C.byref(size)):
                ptr = items[1].value.text
                try:
                    return {"flags": items[0].value.number, "server": C.wstring_at(ptr) if ptr else ""}
                finally:
                    if ptr:
                        self.free(ptr)
        raise ProxyError(PERMISSION)

    def read_or_change(self, target, expected=None, replacement=None, inspect=False):
        if target != "LAN":
            raise ProxyError("系统网络配置无效。")
        current = self.read()
        if inspect:
            return current
        if expected is None:
            if current["flags"] & (2 | 4):
                raise ProxyError(CONFLICT)
            if current["flags"] & 8:
                raise ProxyError("系统已启用自动检测代理。请先确认并关闭该选项，或选择仅终端使用。")
            return current
        if current != expected:
            return False
        opts, items = self.options(1)
        text = C.create_unicode_buffer(replacement["server"])
        items[0].value.number = replacement["flags"]
        items[1].value.text = C.cast(text, C.c_void_p)
        if not self.api.InternetSetOptionW(None, 75, C.byref(opts), C.sizeof(opts)):
            raise ProxyError(PERMISSION)
        for flag in (39, 37):
            if not self.api.InternetSetOptionW(None, flag, None, 0):
                raise ProxyError(PERMISSION)
        if self.read() != replacement:
            raise ProxyError("系统未应用代理设置，请检查网络策略。")
        return True


def backend():
    if sys.platform == "darwin":
        return MacSettings()
    if sys.platform == "win32":
        return WindowsSettings()
    raise ProxyError("全局使用仅支持 macOS 和 Windows。")
