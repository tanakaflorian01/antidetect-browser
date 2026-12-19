"""Windows OS integration helpers: open folders, folder picker dialog, Desktop shortcuts."""

from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
from pathlib import Path


def open_folder_in_explorer(folder_path: Path) -> Path:
    """Ensure *folder_path* exists and open it in Windows File Explorer."""
    target = Path(folder_path).resolve()
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.Popen(["explorer.exe", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])
    return target


def pick_folder_dialog(initial_dir: str = "") -> str | None:
    """Open a native folder selection dialog in an isolated Python subprocess."""
    script = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.attributes('-topmost', True)\n"
        "init = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None\n"
        "chosen = filedialog.askdirectory(initialdir=init, title='Chọn thư mục dự án lưu Profile')\n"
        "root.destroy()\n"
        "print(chosen or '')\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", script, str(initial_dir or "")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    chosen = (res.stdout or "").strip()
    return chosen or None


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sanitize_shortcut_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "Profile").strip(" .")
    return (cleaned or "Profile")[:60]


def create_desktop_shortcut(
    *,
    profile_id: str,
    profile_name: str,
    project_dir: Path,
    app_script: Path,
    icon_path: str | None = None,
    desktop_dir: Path | None = None,
) -> Path:
    """Create a Windows Desktop .lnk shortcut that launches *profile_id* directly."""
    py_exe = Path(sys.executable)
    pyw = py_exe.with_name("pythonw.exe")
    target_exe = str(pyw if pyw.is_file() else py_exe)

    safe_name = _sanitize_shortcut_name(profile_name)
    shortcut_filename = f"AntiProfile - {safe_name}.lnk"
    args = (
        f'"{app_script}" --project-dir "{project_dir}" --launch-profile "{profile_id}"'
    )
    workdir = str(app_script.parent)
    resolved_icon = (
        f"{icon_path},0"
        if icon_path and Path(icon_path).is_file()
        else f"{target_exe},0"
    )

    if desktop_dir is not None:
        desktop_dir.mkdir(parents=True, exist_ok=True)
        lnk_expr = _ps_quote(str(desktop_dir / shortcut_filename))
    else:
        lnk_expr = (
            "(Join-Path $WshShell.SpecialFolders('Desktop') "
            f"{_ps_quote(shortcut_filename)})"
        )

    ps_script = "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            "$WshShell = New-Object -ComObject WScript.Shell",
            f"$LnkPath = {lnk_expr}",
            "$Shortcut = $WshShell.CreateShortcut($LnkPath)",
            f"$Shortcut.TargetPath = {_ps_quote(target_exe)}",
            f"$Shortcut.Arguments = {_ps_quote(args)}",
            f"$Shortcut.WorkingDirectory = {_ps_quote(workdir)}",
            f"$Shortcut.Description = {_ps_quote(f'Mở profile {profile_name}')}",
            f"$Shortcut.IconLocation = {_ps_quote(resolved_icon)}",
            "$Shortcut.Save()",
            "Write-Output $LnkPath",
        ]
    )
    encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "Lỗi tạo shortcut").strip()
        raise RuntimeError(err)

    created_path = (res.stdout or "").strip().splitlines()[-1].strip()
    return Path(created_path)
