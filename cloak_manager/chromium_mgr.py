"""Manager for keyless open-source adryfish/fingerprint-chromium binaries."""

from __future__ import annotations

import hashlib
import os
import platform
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

# 150.0.7871.186 has an upstream C++ SIGSEGV bug on canvas readbacks (Google SignUp / Pixelscan);
# 148.0.7778.215 runs all C++ canvas/audio/clientrects/webgl patches cleanly without crashing.
STABLE_CHROMIUM_TAG = "148.0.7778.215"
GITHUB_STABLE_API = (
    f"https://api.github.com/repos/adryfish/fingerprint-chromium/releases/tags/{STABLE_CHROMIUM_TAG}"
)


def get_chromium_install_root() -> Path:
    """Return local cache directory for fingerprint-chromium."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "fingerprint-chromium"


@lru_cache(maxsize=8)
def supports_fingerprint_memory(executable_path: str) -> bool:
    """Return True if the binary compiles --fingerprint-memory (Chrome 150+)."""
    try:
        dll = Path(executable_path).with_name("chrome.dll")
        target = dll if dll.is_file() else Path(executable_path)
        data = target.read_bytes()
        return b"fingerprint-memory" in data
    except OSError:
        return False


def find_installed_chromium(preferred_version: str | None = None) -> dict[str, Any]:
    """Find installed fingerprint-chromium binary, preferring STABLE_CHROMIUM_TAG."""
    empty = {"installed": False, "version": None, "path": None, "supports_memory_flag": False}
    try:
        root = get_chromium_install_root()
        if not root.exists():
            return empty
        dirs = [p for p in root.iterdir() if p.is_dir()]
    except OSError:
        return empty

    exe_name = "chrome.exe" if platform.system() == "Windows" else "chrome"

    def _sort_key(p: Path) -> tuple[int, str]:
        if preferred_version and p.name == preferred_version:
            return (2, p.name)
        if p.name == STABLE_CHROMIUM_TAG:
            return (1, p.name)
        return (0, p.name)

    dirs.sort(key=_sort_key, reverse=True)
    for ver_dir in dirs:
        try:
            for exe in ver_dir.rglob(exe_name):
                if exe.is_file():
                    exe_str = str(exe)
                    return {
                        "installed": True,
                        "version": ver_dir.name,
                        "path": exe_str,
                        "supports_memory_flag": supports_fingerprint_memory(exe_str),
                    }
        except OSError:
            continue
    return empty


def download_latest_chromium() -> dict[str, Any]:
    """Download and verify stable Windows x64 fingerprint-chromium release from GitHub."""
    if platform.system() != "Windows":
        raise RuntimeError("Tải tự động fingerprint-chromium hiện hỗ trợ Windows x64")

    resp = httpx.get(GITHUB_STABLE_API, follow_redirects=True, timeout=20.0)
    resp.raise_for_status()
    meta = resp.json()
    tag = str(meta.get("tag_name") or "").strip()
    assets = meta.get("assets") or []
    asset = next((a for a in assets if str(a.get("name", "")).endswith("windows_x64.zip")), None)
    if not tag or asset is None:
        raise RuntimeError("Không tìm thấy gói Windows x64 trong bản phát hành ổn định của fingerprint-chromium")

    url = asset["browser_download_url"]
    expected_digest = str(asset.get("digest") or "")
    expected_sha256 = expected_digest.split(":", 1)[1].lower() if expected_digest.startswith("sha256:") else None

    dest_dir = get_chromium_install_root() / tag
    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_path = dest_dir / asset["name"]

    hasher = hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=240.0) as stream:
        stream.raise_for_status()
        with open(zip_path, "wb") as fh:
            for chunk in stream.iter_bytes(1024 * 1024):
                fh.write(chunk)
                hasher.update(chunk)

    if expected_sha256 and hasher.hexdigest().lower() != expected_sha256:
        zip_path.unlink(missing_ok=True)
        raise RuntimeError("Lỗi kiểm tra mã SHA-256 của gói fingerprint-chromium")

    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest_dir)
    zip_path.unlink(missing_ok=True)

    info = find_installed_chromium(preferred_version=tag)
    if not info.get("installed"):
        raise RuntimeError("Giải nén hoàn tất nhưng không tìm thấy chrome.exe")
    return info
