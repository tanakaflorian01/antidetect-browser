"""Desktop launcher for AntiProfile Manager (Dual-Engine Account Browser)."""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from cloak_manager.server import LocalManagerServer
from cloak_manager.storage import GatewayConfigStore

ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = ROOT_DIR / "data"
WORKSPACE_CFG_FILE = ROOT_DIR / "workspace.json"
GATEWAY_CFG_FILE = ROOT_DIR / "gateway.json"
STATIC_DIR = ROOT_DIR / "static"


def _find_app_browser() -> str | None:
    """Find Microsoft Edge or Google Chrome on Windows for standalone --app window mode."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    for exe in ("msedge.exe", "chrome.exe"):
        found = shutil.which(exe)
        if found:
            return found
    return None


def _open_ui(url: str, *, headless_server: bool = False) -> None:
    if headless_server:
        return
    browser_exe = _find_app_browser()
    if browser_exe:
        try:
            subprocess.Popen(
                [browser_exe, f"--app={url}", "--window-size=1280,820"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def _try_launch_on_running_server(
    host: str,
    port: int,
    profile_id: str,
    project_dir: str | None = None,
    remote_port: int | None = None,
) -> bool:
    base = f"http://{host}:{port}"
    try:
        with urllib.request.urlopen(f"{base}/api/health", timeout=1.5) as resp:
            if resp.status != 200:
                return False
    except Exception:
        return False

    if project_dir:
        try:
            req = urllib.request.Request(
                f"{base}/api/workspace/select",
                data=json.dumps({"project_dir": project_dir}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=5)
        except Exception:
            pass

    payload: dict[str, object] = {}
    if remote_port is not None:
        payload["remote_port"] = remote_port
    req = urllib.request.Request(
        f"{base}/api/profiles/{profile_id}/launch",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.status == 200


def _bind_server_with_port_fallback(
    data_dir: Path,
    *,
    host: str,
    explicit_port: int | None,
    preferred_port: int,
    workspace_config_file: Path | None,
    gateway_config_file: Path,
) -> LocalManagerServer:
    candidates: list[int] = []
    if explicit_port is not None:
        candidates.append(int(explicit_port))
        if int(explicit_port) != 0:
            candidates.append(0)
    else:
        for p in (int(preferred_port), 9495):
            if p > 0 and p not in candidates:
                candidates.append(p)
        rng_ports = [random.randint(8000, 10000) for _ in range(15)]
        for p in rng_ports:
            if p not in candidates:
                candidates.append(p)
        candidates.append(0)

    last_exc: Exception | None = None
    for port in candidates:
        try:
            return LocalManagerServer(
                data_dir,
                STATIC_DIR,
                host=host,
                port=port,
                workspace_config_file=workspace_config_file,
                gateway_config_file=gateway_config_file,
                write_port_file=True,
            )
        except OSError as exc:
            last_exc = exc
            continue
    raise last_exc or RuntimeError("Không thể mở cổng HTTP")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="AntiProfile Manager (Keyless Chrome & Firefox Account Launcher + Local API)"
    )
    parser.add_argument("--host", default=None, help="Bind address (default from gateway.json or 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (default 9495 / 8000-10000 fallback)")
    parser.add_argument("--no-browser", action="store_true", help="Start server without opening UI window")
    parser.add_argument("--project-dir", default="", help="Override active project directory")
    parser.add_argument("--launch-profile", default="", help="Auto-launch specific profile ID on startup")
    parser.add_argument("--remote-port", type=int, default=None, help="Remote debugging port for --launch-profile")
    args = parser.parse_args()

    gw_cfg = GatewayConfigStore(GATEWAY_CFG_FILE, default_port=9495).load()
    bind_host = args.host or ("0.0.0.0" if gw_cfg.get("allow_remote") else "127.0.0.1")
    connect_host = "127.0.0.1" if bind_host == "0.0.0.0" else bind_host
    probe_port = args.port if args.port is not None else int(gw_cfg.get("port") or 9495)

    if args.launch_profile and _try_launch_on_running_server(
        connect_host,
        probe_port,
        args.launch_profile,
        args.project_dir or None,
        args.remote_port,
    ):
        return

    use_workspace_cfg = WORKSPACE_CFG_FILE
    data_dir = Path(args.project_dir).resolve() if args.project_dir else DEFAULT_DATA_DIR

    server = _bind_server_with_port_fallback(
        data_dir,
        host=bind_host,
        explicit_port=args.port,
        preferred_port=int(gw_cfg.get("port") or 9495),
        workspace_config_file=None if args.project_dir else use_workspace_cfg,
        gateway_config_file=GATEWAY_CFG_FILE,
    )

    print(f"AntiProfile Manager dang chay tai: {server.url}")
    print(f"Local API v1: {server.url}/api/v1")
    print(f"MCP Endpoint: {server.url}/mcp")
    print(f"Thu muc du an: {server.app_ctx.store.data_dir}")
    print("Nhan Ctrl+C de dung ung dung va dong toan bo trinh duyet.")
    sys.stdout.flush()

    server.start_background()
    time.sleep(0.2)

    if args.launch_profile:
        try:
            server.app_ctx.sessions.launch_profile(
                args.launch_profile,
                remote_port=args.remote_port,
            )
        except Exception as exc:
            print(f"Khong the tu mo profile {args.launch_profile}: {exc}")
    else:
        _open_ui(server.url, headless_server=args.no_browser)

    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nDang dong cac trinh duyet va tat server...")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
