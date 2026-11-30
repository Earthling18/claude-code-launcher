"""Render a terminal command as data; this module never executes the command."""
import base64
import os
from pathlib import Path, PureWindowsPath, PurePosixPath
import shlex
import subprocess
import sys


def ps_quote(text):
    return "'" + text.replace("'", "''") + "'"


def build(data, profile, python=None, script=None, windows=None):
    windows = os.name == "nt" if windows is None else windows
    shell = data.get("shell")
    if shell not in (("cmd", "powershell") if windows else ("shell",)):
        raise ValueError("请选择本机终端")
    cli = data.get("cli")
    if cli not in ("codex", "claude"):
        raise ValueError("请选择 CLI")
    cwd = data.get("directory", "").strip()
    if any(ord(c) < 32 for c in cwd):
        raise ValueError("目录含控制字符")
    path_type = PureWindowsPath if windows else PurePosixPath
    if cwd and not path_type(cwd).is_absolute():
        raise ValueError("请填写项目目录的完整路径")
    argv = [python or sys.executable, script or str(Path(__file__).with_name("ai-connection.py").resolve()), "--profile", profile]
    if cwd:
        argv += ["--cwd", cwd]
    argv += ["run", "--", cli]
    if data.get("bypass") is True:
        argv.append("--dangerously-bypass-approvals-and-sandbox" if cli == "codex" else "--dangerously-skip-permissions")
    if shell == "shell":
        return shlex.join(argv)
    powershell = "& " + " ".join(map(ps_quote, argv))
    if shell == "powershell":
        return powershell
    # Quoted CMD paths still expand %variables% and sometimes !variables!.
    if any(any(c in arg for c in '%!"^&|<>()') for arg in argv):
        encoded = base64.b64encode(powershell.encode("utf-16le")).decode("ascii")
        return "powershell.exe -NoProfile -EncodedCommand " + encoded
    return subprocess.list2cmdline(argv)
