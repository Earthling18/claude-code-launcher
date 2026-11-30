"""Register a fixed Python connection in the current Windows user's CC Launcher."""
import contextlib
import json
import os
import re
from pathlib import Path
import sys
import uuid

import profiles
import subscriptions


class RegistrationError(ValueError):
    pass


@contextlib.contextmanager
def windows_lock():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, r'Local\CCLauncherConfiguration')
    if not handle:
        raise RegistrationError('无法访问启动器配置，请检查当前 Windows 用户权限。')
    acquired = False
    try:
        acquired = kernel.WaitForSingleObject(handle, 5000) in (0, 0x80)
        if not acquired:
            raise RegistrationError('启动器正在保存设置，请稍后再点一次。')
        yield
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def display_name(config):
    name = config['name'].strip()
    if config.get('connection_type') != 'node':
        return '云 · ' + name
    source_id = config.get('subscription_ref', {}).get('source')
    source = subscriptions.catalog()['sources'].get(source_id, {}).get('name')
    if source and not name.startswith(source + ' · '):
        name = source + ' · ' + name
    return '订阅 · ' + name


def add(profile):
    if sys.platform != 'win32' or not os.environ.get('APPDATA'):
        raise RegistrationError('此入口需要 Windows 版 CC 启动器。')
    script = Path(__file__).resolve().with_name('ai-connection.py')
    directory = Path(os.environ['APPDATA']) / 'CCLauncher'
    if not ((directory / 'config.json').exists() or (directory / 'presets.json').exists()
            or (script.parent.parent / 'CC 启动器.exe').is_file()):
        raise RegistrationError('尚未找到 CC 启动器。请先打开本机启动器一次，再回来添加。')
    with windows_lock():
        return save_preset(directory, script, profile)


def save_preset(directory, script, profile):
    if not profile or profile != profiles.current_profile():
        raise RegistrationError('当前连接已变化，请确认页面上的连接后再添加。')
    config, _, _ = profiles.load(profile)
    path, before, data = read_store(directory)
    entries = data['proxies']
    base = display_name(config)
    for entry in entries:
        if bound_profile(entry, script) == profile:
            # Older web packages used these prefixes. Repair a stale generated
            # label on repeated registration without replacing a manual alias.
            if entry['name'].startswith(('云 · ', '订阅 · ')) and rename_entry(entry, entries, base):
                write_store(path, before, data)
                return {'status': 'updated', 'name': entry['name']}
            return {'status': 'existing', 'name': entry['name']}
    entry = {'id': str(uuid.uuid4()), 'name': '', 'url': '', 'python_connection': {
        'python': sys.executable, 'script': str(script), 'profile': profile}}
    rename_entry(entry, entries, base)
    entries.append(entry)
    write_store(path, before, data)
    return {'status': 'created', 'name': entry['name']}


def read_store(directory):
    path = directory / 'presets.json'
    try:
        project = directory / 'config.json'
        if project.exists() and json.loads(project.read_text(encoding='utf-8-sig')).get('version') != 2:
            raise RegistrationError('请先用新版 CC 启动器打开一次旧项目，完成迁移后再添加。')
        before = path.read_bytes() if path.exists() else None
        data = json.loads(before.decode('utf-8-sig')) if before is not None else {'proxies': [], 'models': [], 'last_used_config': None}
        entries = data['proxies']
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            raise TypeError
    except (KeyError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError):
        raise RegistrationError('无法读取已有启动器配置，请先在启动器中检查代理列表。') from None
    return path, before, data


def bound_profile(entry, script):
    conn = entry.get('python_connection') or {}
    location = conn.get('script')
    if isinstance(location, str) and Path(location).is_absolute() and Path(location).resolve() == script.resolve():
        return conn.get('profile')


def rename_entry(entry, entries, base):
    names = {str(e.get('name', '')).strip().casefold() for e in entries if e is not entry}
    current = entry['name']
    if current.casefold() not in names and (current == base or re.fullmatch(re.escape(base) + r' \(([2-9]|[1-9][0-9]+)\)', current)):
        return False
    name = base
    suffix = 2
    while name.casefold() in names:
        name = f'{base} ({suffix})'
        suffix += 1
    entry['name'] = name
    return True


def write_store(path, before, data):
    if before != (path.read_bytes() if path.exists() else None):
        raise RegistrationError('启动器配置刚刚发生变化，请再保存一次。')
    if before is not None:
        path.with_suffix('.json.bak').write_bytes(before)
    profiles.atomic_json(path, data)


def sync_names(*, profile=None, source=None, renamed=False, follow_only=False):
    """Update pre-existing fixed bindings, including inactive subscription nodes."""
    script = Path(__file__).resolve().with_name('ai-connection.py')
    if sys.platform == 'win32' and os.environ.get('APPDATA'):
        directory = Path(os.environ['APPDATA']) / 'CCLauncher'
        lock = windows_lock
    elif sys.platform == 'darwin':
        directory = Path.home() / 'Library/Application Support/CCLauncher'
        lock = lambda: profiles.store_lock(directory / '.connection-names.lock')
    else:
        return {}
    if not (directory / 'presets.json').is_file():
        return {}
    try:
        with lock():
            path, before, data = read_store(directory)
            entries = data['proxies']
            known = set(profiles.list_profiles())
            changed = []
            current = profiles.current_profile()
            follow_id = profiles.follow_id()
            for entry in entries:
                ident = bound_profile(entry, script)
                if ident == follow_id and entry.get('id') == 'cc-python-follow-portable':
                    label = '跟随当前 · ' + (display_name(profiles.load(current)[0]) if current in known else '尚未选择连接')
                    if rename_entry(entry, entries, label):
                        changed.append(entry['name'])
                    continue
                if follow_only or ident not in known or (profile and ident != profile):
                    continue
                cfg, _, _ = profiles.load(ident)
                if source and cfg.get('subscription_ref', {}).get('source') != source:
                    continue
                if not renamed and not entry.get('name', '').startswith(('云 · ', '订阅 · ')):
                    continue
                if rename_entry(entry, entries, display_name(cfg)):
                    changed.append(entry['name'])
            if changed:
                write_store(path, before, data)
                return {'launcher_names': changed}
    except (OSError, ValueError, KeyError, TypeError):
        return {'launcher_warning': '连接已保存，启动器名称同步失败。请检查启动器配置，再次保存即可重试。'}
    return {}
