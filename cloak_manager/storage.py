"""Persistent profile, group, proxy, extension, and gateway configuration repositories."""

from __future__ import annotations

import copy
import json
import math
import os
import secrets
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import (
    default_profile,
    generate_seed,
    merge_and_validate_profile,
    utc_now_iso,
)
from .proxy_utils import parse_proxy_string


class ProfileNotFoundError(KeyError):
    """Raised when a profile ID does not exist."""

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else "Profile not found"


class ResourceNotFoundError(KeyError):
    """Raised when a group, proxy, or extension ID does not exist."""

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else "Resource not found"


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json_file(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def paginate_items(
    items: list[dict[str, Any]],
    *,
    page: int = 1,
    page_size: int = 30,
) -> dict[str, Any]:
    """Return standard pagination envelope."""
    per_page = max(1, min(200, int(page_size or 30)))
    total = len(items)
    last_page = max(1, math.ceil(total / per_page))
    cur_page = max(1, min(int(page or 1), last_page))
    start = (cur_page - 1) * per_page
    return {
        "current_page": cur_page,
        "per_page": per_page,
        "total": total,
        "last_page": last_page,
        "data": items[start : start + per_page],
    }


class GatewayConfigStore:
    """Stores Local API port, remote access flag, MCP server toggle, and bearer token."""

    def __init__(self, config_file: str | Path, *, default_port: int = 9495) -> None:
        self.config_file = Path(config_file)
        self.default_port = int(default_port)
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            raw = _read_json_file(self.config_file, {})
            if not isinstance(raw, dict):
                raw = {}
            token = str(raw.get("mcp_token") or "").strip() or secrets.token_urlsafe(24)
            cfg = {
                "port": int(raw.get("port") or self.default_port),
                "allow_remote": bool(raw.get("allow_remote", False)),
                "mcp_enabled": bool(raw.get("mcp_enabled", False)),
                "mcp_token": token,
                "default_launch_args": str(raw.get("default_launch_args") or "").strip(),
            }
            if not self.config_file.is_file() or not raw.get("mcp_token"):
                _atomic_write_json(self.config_file, cfg)
            return cfg

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            current = _read_json_file(self.config_file, {})
            if not isinstance(current, dict):
                current = {}
            merged = {
                "port": int(current.get("port") or self.default_port),
                "allow_remote": bool(current.get("allow_remote", False)),
                "mcp_enabled": bool(current.get("mcp_enabled", False)),
                "mcp_token": str(current.get("mcp_token") or "").strip() or secrets.token_urlsafe(24),
                "default_launch_args": str(current.get("default_launch_args") or "").strip(),
            }
            if "port" in patch and patch["port"] is not None:
                p = int(patch["port"])
                if not (1 <= p <= 65535):
                    raise ValueError("Cổng API Gateway phải từ 1..65535")
                merged["port"] = p
            if "allow_remote" in patch:
                merged["allow_remote"] = bool(patch["allow_remote"])
            if "mcp_enabled" in patch:
                merged["mcp_enabled"] = bool(patch["mcp_enabled"])
            if "mcp_token" in patch and str(patch["mcp_token"]).strip():
                merged["mcp_token"] = str(patch["mcp_token"]).strip()
            if "default_launch_args" in patch:
                merged["default_launch_args"] = str(patch.get("default_launch_args") or "").strip()
            _atomic_write_json(self.config_file, merged)
            return merged

    def regenerate_token(self) -> dict[str, Any]:
        return self.update({"mcp_token": secrets.token_urlsafe(24)})


class WorkspaceConfigStore:
    """Stores the active project directory path and recent project workspaces."""

    def __init__(self, config_file: str | Path, default_project_dir: str | Path) -> None:
        self.config_file = Path(config_file)
        self.default_project_dir = str(Path(default_project_dir).resolve())
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            project_dir = self.default_project_dir
            recent: list[str] = []
            raw = _read_json_file(self.config_file, {})
            if isinstance(raw, dict):
                p = str(raw.get("project_dir") or "").strip()
                if p:
                    project_dir = str(Path(p).expanduser().resolve())
                if isinstance(raw.get("recent_projects"), list):
                    recent = [
                        str(Path(x).expanduser().resolve())
                        for x in raw["recent_projects"]
                        if str(x).strip()
                    ]
            if project_dir not in recent:
                recent.insert(0, project_dir)
            return {"project_dir": project_dir, "recent_projects": recent[:8]}

    def set_project_dir(self, new_dir: str | Path) -> dict[str, Any]:
        resolved = Path(new_dir).expanduser().resolve()
        if not resolved.drive and not resolved.is_absolute():
            raise ValueError("Đường dẫn thư mục dự án phải là đường dẫn tuyệt đối")
        resolved.mkdir(parents=True, exist_ok=True)
        resolved_str = str(resolved)

        with self._lock:
            raw = _read_json_file(self.config_file, {})
            recent = (
                [
                    str(Path(x).expanduser().resolve())
                    for x in raw.get("recent_projects", [])
                    if str(x).strip()
                ]
                if isinstance(raw, dict) and isinstance(raw.get("recent_projects"), list)
                else []
            )
            recent = [resolved_str] + [x for x in recent if x.lower() != resolved_str.lower()]
            data = {"project_dir": resolved_str, "recent_projects": recent[:8]}
            _atomic_write_json(self.config_file, data)
            return data


class ProfileStore:
    """Thread-safe local JSON repository with per-profile UUID directories."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.profiles_file = self.data_dir / "profiles.json"
        self.groups_file = self.data_dir / "groups.json"
        self.proxies_file = self.data_dir / "proxies.json"
        self.extensions_file = self.data_dir / "extensions.json"
        self.backup_dir = self.data_dir / "_backup"
        self.state_root = self.data_dir / "_state"
        self.legacy_profiles_root = self.data_dir / "profiles"
        self._lock = threading.RLock()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_default_group()

    def _safe_id(self, entity_id: str) -> str:
        safe_id = Path(entity_id).name
        if (
            not safe_id
            or safe_id != entity_id
            or safe_id in (".", "..", "_backup", "_state", "profiles", "groups.json", "proxies.json", "extensions.json", "profiles.json", "http.port")
        ):
            raise ValueError(f"ID không hợp lệ: {entity_id!r}")
        return safe_id

    def _read_all_unlocked(self) -> list[dict[str, Any]]:
        data = _read_json_file(self.profiles_file, [])
        if isinstance(data, dict) and isinstance(data.get("profiles"), list):
            return data["profiles"]
        if isinstance(data, list):
            return data
        return []

    def _write_all_unlocked(self, profiles: list[dict[str, Any]]) -> None:
        if self.profiles_file.is_file():
            try:
                self.backup_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
                shutil.copy2(self.profiles_file, self.backup_dir / f"profiles_{stamp}.json")
                backups = sorted(self.backup_dir.glob("profiles_*.json"), reverse=True)
                for stale in backups[5:]:
                    stale.unlink(missing_ok=True)
            except OSError:
                pass
        _atomic_write_json(self.profiles_file, {"profiles": profiles})

    def _ensure_default_group(self) -> dict[str, Any]:
        with self._lock:
            groups = self._read_groups_unlocked()
            if not groups:
                now = utc_now_iso()
                default_g = {
                    "id": str(uuid.uuid4()),
                    "name": "Default group",
                    "sort_order": 0,
                    "created_at": now,
                    "updated_at": now,
                    "creator": None,
                }
                _atomic_write_json(self.groups_file, {"groups": [default_g]})
                return default_g
            return groups[0]

    def _resolve_group_pair(self, group_name: str | None, group_id: str | None) -> tuple[str, str]:
        groups = self._read_groups_unlocked()
        if group_id:
            match = next((g for g in groups if g["id"] == group_id), None)
            if match is None:
                raise ResourceNotFoundError(f"Không tìm thấy group: {group_id}")
            return match["id"], match["name"]
        target_name = (group_name or "Default group").strip() or "Default group"
        match = next((g for g in groups if g["name"].lower() == target_name.lower()), None)
        if match is not None:
            return match["id"], match["name"]
        created = self.create_group(target_name, sort_order=len(groups))
        return created["id"], created["name"]

    # ---------------- Directories & State ----------------

    def profile_dir(self, profile_id: str) -> Path:
        safe_id = self._safe_id(profile_id)
        legacy = self.legacy_profiles_root / safe_id / "browser_data"
        if legacy.exists():
            return self.legacy_profiles_root / safe_id
        return self.data_dir / safe_id

    def browser_data_dir(self, profile_id: str) -> Path:
        safe_id = self._safe_id(profile_id)
        legacy = self.legacy_profiles_root / safe_id / "browser_data"
        if legacy.exists():
            return legacy
        return self.data_dir / safe_id

    def _state_dir(self, profile_id: str) -> Path:
        return self.state_root / self._safe_id(profile_id)

    def pending_cookies_path(self, profile_id: str) -> Path:
        safe_id = self._safe_id(profile_id)
        legacy = self.legacy_profiles_root / safe_id / "pending_cookies.json"
        if legacy.exists():
            return legacy
        return self._state_dir(safe_id) / "pending_cookies.json"

    def cookies_snapshot_path(self, profile_id: str) -> Path:
        return self._state_dir(self._safe_id(profile_id)) / "cookies_snapshot.json"

    def fingerprint_path(self, profile_id: str) -> Path:
        safe_id = self._safe_id(profile_id)
        legacy = self.legacy_profiles_root / safe_id / "fingerprint.json"
        if legacy.exists():
            return legacy
        return self._state_dir(safe_id) / "fingerprint.json"

    def load_fingerprint(self, profile_id: str) -> dict[str, Any] | None:
        data = _read_json_file(self.fingerprint_path(profile_id), None)
        return data if isinstance(data, dict) else None

    def save_fingerprint(self, profile_id: str, fingerprint: dict[str, Any]) -> Path:
        path = self.fingerprint_path(profile_id)
        _atomic_write_json(path, fingerprint)
        return path

    def clear_fingerprint(self, profile_id: str) -> None:
        self.fingerprint_path(profile_id).unlink(missing_ok=True)

    # ---------------- Profiles CRUD ----------------

    def list_profiles(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items = self._read_all_unlocked()
            if not include_deleted:
                items = [p for p in items if not p.get("is_deleted")]
            return copy.deepcopy(items)

    def list_profiles_paginated(
        self,
        *,
        page: int = 1,
        page_size: int = 30,
        search: str = "",
        sort: int = 0,
    ) -> dict[str, Any]:
        items = self.list_profiles(include_deleted=False)
        q = (search or "").strip().lower()
        if q:
            items = [p for p in items if q in str(p.get("name") or "").lower()]
        if sort == 1:
            items.sort(key=lambda p: str(p.get("created_at") or ""))
        elif sort == 2:
            items.sort(key=lambda p: str(p.get("name") or "").lower())
        elif sort == 3:
            items.sort(key=lambda p: str(p.get("name") or "").lower(), reverse=True)
        else:
            items.sort(key=lambda p: str(p.get("created_at") or ""), reverse=True)
        # Keep pinned items first while preserving selected secondary order
        items.sort(key=lambda p: bool(p.get("pinned")), reverse=True)
        return paginate_items(items, page=page, page_size=page_size)

    def get_profile(self, profile_id: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self._lock:
            for item in self._read_all_unlocked():
                if item.get("id") == profile_id:
                    if item.get("is_deleted") and not include_deleted:
                        break
                    return copy.deepcopy(item)
        raise ProfileNotFoundError(profile_id)

    def create_profile(self, raw: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            profiles = self._read_all_unlocked()
            raw_data = dict(raw or {})
            if "name" not in raw_data or not str(raw_data.get("name", "")).strip():
                active_count = sum(1 for p in profiles if not p.get("is_deleted"))
                raw_data["name"] = f"Tài khoản #{active_count + 1}"
            gid, gname = self._resolve_group_pair(raw_data.get("group"), raw_data.get("group_id"))
            raw_data["group"] = gname
            raw_data["group_id"] = gid

            profile = merge_and_validate_profile(raw_data, existing=default_profile())
            while any(p.get("id") == profile["id"] for p in profiles):
                profile["id"] = str(uuid.uuid4())
            profiles.insert(0, profile)
            self._write_all_unlocked(profiles)
            self.browser_data_dir(profile["id"]).mkdir(parents=True, exist_ok=True)
            return copy.deepcopy(profile)

    def update_profile(self, profile_id: str, raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            profiles = self._read_all_unlocked()
            for idx, item in enumerate(profiles):
                if item.get("id") == profile_id and not item.get("is_deleted"):
                    raw_patch = dict(raw)
                    if "group" in raw_patch or "group_id" in raw_patch:
                        gid, gname = self._resolve_group_pair(
                            raw_patch.get("group"),
                            raw_patch.get("group_id"),
                        )
                        raw_patch["group"] = gname
                        raw_patch["group_id"] = gid

                    updated = merge_and_validate_profile(raw_patch, existing=item)
                    updated["id"] = profile_id
                    updated["created_at"] = item.get("created_at", utc_now_iso())
                    updated["last_opened_at"] = item.get("last_opened_at")

                    old_hw = item.get("hardware", {})
                    new_hw = updated.get("hardware", {})
                    old_sw = item.get("software", {})
                    new_sw = updated.get("software", {})
                    if (
                        old_sw.get("os") != new_sw.get("os")
                        or old_hw.get("screen_preset") != new_hw.get("screen_preset")
                        or old_hw.get("screen_width") != new_hw.get("screen_width")
                        or old_hw.get("screen_height") != new_hw.get("screen_height")
                        or old_hw.get("seed") != new_hw.get("seed")
                    ):
                        self.clear_fingerprint(profile_id)

                    profiles[idx] = updated
                    self._write_all_unlocked(profiles)
                    return copy.deepcopy(updated)
        raise ProfileNotFoundError(profile_id)

    def touch_last_opened(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            profiles = self._read_all_unlocked()
            for idx, item in enumerate(profiles):
                if item.get("id") == profile_id:
                    item["last_opened_at"] = utc_now_iso()
                    profiles[idx] = item
                    self._write_all_unlocked(profiles)
                    return copy.deepcopy(item)
        raise ProfileNotFoundError(profile_id)

    def clone_profile(
        self,
        profile_id: str,
        *,
        new_seed: bool = True,
        copy_browser_data: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            profiles = self._read_all_unlocked()
            src = next((p for p in profiles if p.get("id") == profile_id and not p.get("is_deleted")), None)
            if src is None:
                raise ProfileNotFoundError(profile_id)
            cloned = copy.deepcopy(src)
            cloned["id"] = str(uuid.uuid4())
            while any(p.get("id") == cloned["id"] for p in profiles):
                cloned["id"] = str(uuid.uuid4())
            cloned["name"] = f"{src.get('name', 'Profile')} (Copy)"[:120]
            now = utc_now_iso()
            cloned["created_at"] = now
            cloned["updated_at"] = now
            cloned["last_opened_at"] = None
            if new_seed:
                cloned.setdefault("hardware", {})["seed"] = generate_seed()

            dst_bdir = self.browser_data_dir(cloned["id"])
            dst_bdir.mkdir(parents=True, exist_ok=True)
            if copy_browser_data:
                src_bdir = self.browser_data_dir(profile_id)
                if src_bdir.exists():
                    shutil.copytree(src_bdir, dst_bdir, dirs_exist_ok=True)
            if not new_seed:
                src_fp = self.load_fingerprint(profile_id)
                if src_fp is not None:
                    self.save_fingerprint(cloned["id"], src_fp)

            profiles.insert(0, cloned)
            self._write_all_unlocked(profiles)
            return copy.deepcopy(cloned)

    def delete_profile(self, profile_id: str, *, delete_data: bool = True, soft: bool = False) -> None:
        with self._lock:
            profiles = self._read_all_unlocked()
            target = next((p for p in profiles if p.get("id") == profile_id), None)
            if target is None or (soft and target.get("is_deleted")):
                raise ProfileNotFoundError(profile_id)

            if soft:
                target["is_deleted"] = True
                target["deleted_at"] = utc_now_iso()
                target["updated_at"] = utc_now_iso()
                self._write_all_unlocked(profiles)
                return

            remaining = [p for p in profiles if p.get("id") != profile_id]
            self._write_all_unlocked(remaining)

        if delete_data:
            for target_dir in (
                self.data_dir / self._safe_id(profile_id),
                self._state_dir(profile_id),
                self.legacy_profiles_root / self._safe_id(profile_id),
            ):
                if target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)

    def restore_profile(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            profiles = self._read_all_unlocked()
            for item in profiles:
                if item.get("id") == profile_id:
                    item["is_deleted"] = False
                    item["deleted_at"] = None
                    item["updated_at"] = utc_now_iso()
                    self._write_all_unlocked(profiles)
                    return copy.deepcopy(item)
        raise ProfileNotFoundError(profile_id)

    def clear_browser_data(self, profile_id: str) -> None:
        self.get_profile(profile_id)
        bdir = self.browser_data_dir(profile_id)
        for path in (self.pending_cookies_path(profile_id), self.cookies_snapshot_path(profile_id)):
            path.unlink(missing_ok=True)
        if bdir.exists():
            shutil.rmtree(bdir, ignore_errors=True)
        bdir.mkdir(parents=True, exist_ok=True)

    def save_pending_cookies(self, profile_id: str, cookies: list[dict[str, Any]]) -> Path:
        self.get_profile(profile_id)
        path = self.pending_cookies_path(profile_id)
        _atomic_write_json(path, cookies)
        return path

    def load_pending_cookies(self, profile_id: str) -> list[dict[str, Any]]:
        data = _read_json_file(self.pending_cookies_path(profile_id), [])
        return data if isinstance(data, list) else []

    def clear_pending_cookies(self, profile_id: str) -> None:
        self.pending_cookies_path(profile_id).unlink(missing_ok=True)

    def save_cookies_snapshot(self, profile_id: str, cookies: list[dict[str, Any]]) -> Path:
        path = self.cookies_snapshot_path(profile_id)
        _atomic_write_json(path, cookies)
        return path

    def load_cookies_snapshot(self, profile_id: str) -> list[dict[str, Any]]:
        data = _read_json_file(self.cookies_snapshot_path(profile_id), [])
        return data if isinstance(data, list) else []

    # ---------------- Groups CRUD ----------------

    def _read_groups_unlocked(self) -> list[dict[str, Any]]:
        raw = _read_json_file(self.groups_file, {})
        if isinstance(raw, dict) and isinstance(raw.get("groups"), list):
            return raw["groups"]
        return []

    def list_groups(self) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_default_group()
            return copy.deepcopy(self._read_groups_unlocked())

    def list_groups_paginated(self, *, page: int = 1, page_size: int = 30, search: str = "", sort: int = 0) -> dict[str, Any]:
        items = self.list_groups()
        q = (search or "").strip().lower()
        if q:
            items = [g for g in items if q in str(g.get("name") or "").lower()]
        if sort == 1:
            items.sort(key=lambda g: str(g.get("created_at") or ""))
        elif sort == 2:
            items.sort(key=lambda g: str(g.get("name") or "").lower())
        elif sort == 3:
            items.sort(key=lambda g: str(g.get("name") or "").lower(), reverse=True)
        else:
            items.sort(key=lambda g: (int(g.get("sort_order") or 0), str(g.get("created_at") or "")))
        return paginate_items(items, page=page, page_size=page_size)

    def get_group(self, group_id: str) -> dict[str, Any]:
        with self._lock:
            for g in self._read_groups_unlocked():
                if g.get("id") == group_id:
                    return copy.deepcopy(g)
        raise ResourceNotFoundError(f"Không tìm thấy group: {group_id}")

    def create_group(self, name: str, sort_order: int = 0) -> dict[str, Any]:
        clean = (name or "").strip()[:60]
        if not clean:
            raise ValueError("Tên group không được để trống")
        with self._lock:
            groups = self._read_groups_unlocked()
            now = utc_now_iso()
            grp = {
                "id": str(uuid.uuid4()),
                "name": clean,
                "sort_order": int(sort_order or 0),
                "created_at": now,
                "updated_at": now,
                "creator": None,
            }
            groups.append(grp)
            _atomic_write_json(self.groups_file, {"groups": groups})
            return copy.deepcopy(grp)

    def update_group(self, group_id: str, name: str, sort_order: int | None = None) -> dict[str, Any]:
        clean = (name or "").strip()[:60]
        if not clean:
            raise ValueError("Tên group không được để trống")
        with self._lock:
            groups = self._read_groups_unlocked()
            for g in groups:
                if g.get("id") == group_id:
                    g["name"] = clean
                    if sort_order is not None and int(sort_order) > 0:
                        g["sort_order"] = int(sort_order)
                    g["updated_at"] = utc_now_iso()
                    _atomic_write_json(self.groups_file, {"groups": groups})
                    # Sync group name on linked profiles
                    profiles = self._read_all_unlocked()
                    changed = False
                    for p in profiles:
                        if p.get("group_id") == group_id:
                            p["group"] = clean
                            changed = True
                    if changed:
                        self._write_all_unlocked(profiles)
                    return copy.deepcopy(g)
        raise ResourceNotFoundError(f"Không tìm thấy group: {group_id}")

    def delete_group(self, group_id: str) -> None:
        with self._lock:
            groups = self._read_groups_unlocked()
            remaining = [g for g in groups if g.get("id") != group_id]
            if len(remaining) == len(groups):
                raise ResourceNotFoundError(f"Không tìm thấy group: {group_id}")
            _atomic_write_json(self.groups_file, {"groups": remaining})
            self._ensure_default_group()

    # ---------------- Shared Proxies CRUD ----------------

    def _read_proxies_unlocked(self) -> list[dict[str, Any]]:
        raw = _read_json_file(self.proxies_file, {})
        if isinstance(raw, dict) and isinstance(raw.get("proxies"), list):
            return raw["proxies"]
        return []

    def list_proxies(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._read_proxies_unlocked())

    def list_proxies_paginated(self, *, page: int = 1, page_size: int = 30, search: str = "", sort: int = 0) -> dict[str, Any]:
        items = self.list_proxies()
        q = (search or "").strip().lower()
        if q:
            items = [p for p in items if q in str(p.get("raw_proxy") or "").lower()]
        if sort == 1:
            items.sort(key=lambda p: str(p.get("created_at") or ""))
        elif sort == 2:
            items.sort(key=lambda p: str(p.get("raw_proxy") or "").lower())
        elif sort == 3:
            items.sort(key=lambda p: str(p.get("raw_proxy") or "").lower(), reverse=True)
        else:
            items.sort(key=lambda p: str(p.get("created_at") or ""), reverse=True)
        return paginate_items(items, page=page, page_size=page_size)

    def get_proxy(self, proxy_id: str) -> dict[str, Any]:
        with self._lock:
            for p in self._read_proxies_unlocked():
                if p.get("id") == proxy_id:
                    return copy.deepcopy(p)
        raise ResourceNotFoundError(f"Không tìm thấy proxy: {proxy_id}")

    def create_proxy(self, raw_proxy: str, meta_data: Any = None) -> dict[str, Any]:
        clean = (raw_proxy or "").strip()
        if not clean:
            raise ValueError("Chuỗi proxy không được để trống")
        parse_proxy_string(clean)
        with self._lock:
            proxies = self._read_proxies_unlocked()
            now = utc_now_iso()
            item = {
                "id": str(uuid.uuid4()),
                "raw_proxy": clean,
                "meta_data": meta_data,
                "created_at": now,
                "updated_at": now,
                "tags": [],
            }
            proxies.insert(0, item)
            _atomic_write_json(self.proxies_file, {"proxies": proxies})
            return copy.deepcopy(item)

    def update_proxy(self, proxy_id: str, raw_proxy: str) -> dict[str, Any]:
        clean = (raw_proxy or "").strip()
        if not clean:
            raise ValueError("Chuỗi proxy không được để trống")
        parse_proxy_string(clean)
        with self._lock:
            proxies = self._read_proxies_unlocked()
            for item in proxies:
                if item.get("id") == proxy_id:
                    item["raw_proxy"] = clean
                    item["updated_at"] = utc_now_iso()
                    _atomic_write_json(self.proxies_file, {"proxies": proxies})
                    return copy.deepcopy(item)
        raise ResourceNotFoundError(f"Không tìm thấy proxy: {proxy_id}")

    def delete_proxy(self, proxy_id: str) -> None:
        with self._lock:
            proxies = self._read_proxies_unlocked()
            remaining = [p for p in proxies if p.get("id") != proxy_id]
            if len(remaining) == len(proxies):
                raise ResourceNotFoundError(f"Không tìm thấy proxy: {proxy_id}")
            _atomic_write_json(self.proxies_file, {"proxies": remaining})

    # ---------------- Extensions CRUD ----------------

    def _read_extensions_unlocked(self) -> list[dict[str, Any]]:
        raw = _read_json_file(self.extensions_file, {})
        if isinstance(raw, dict) and isinstance(raw.get("extensions"), list):
            return raw["extensions"]
        return []

    def list_extensions(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._read_extensions_unlocked())

    def register_extension(
        self,
        path: str,
        *,
        name: str | None = None,
        version: str | None = None,
        ext_id: str | None = None,
        is_active: bool = True,
        applied_group_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        ext_path = Path(path).expanduser().resolve()
        if not ext_path.is_dir():
            raise ValueError(f"Thư mục extension không tồn tại: {ext_path}")
        manifest_path = ext_path / "manifest.json"
        m_name, m_ver = name or ext_path.name, version or "1.0"
        if manifest_path.is_file():
            manifest = _read_json_file(manifest_path, {})
            if isinstance(manifest, dict):
                m_name = name or str(manifest.get("name") or m_name)
                m_ver = version or str(manifest.get("version") or m_ver)

        with self._lock:
            exts = self._read_extensions_unlocked()
            item = {
                "id": ext_id or str(uuid.uuid4()),
                "name": m_name,
                "version": m_ver,
                "path": str(ext_path),
                "is_active": bool(is_active),
                "applied_group_ids": list(applied_group_ids or []),
            }
            exts.append(item)
            _atomic_write_json(self.extensions_file, {"extensions": exts})
            return copy.deepcopy(item)

    def update_extension_state(
        self,
        ext_id: str,
        *,
        active: bool,
        applied_group_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            exts = self._read_extensions_unlocked()
            for item in exts:
                if item.get("id") == ext_id:
                    item["is_active"] = bool(active)
                    if applied_group_ids is not None:
                        item["applied_group_ids"] = [g.strip() for g in applied_group_ids if g.strip()]
                    _atomic_write_json(self.extensions_file, {"extensions": exts})
                    return copy.deepcopy(item)
        raise ResourceNotFoundError(f"Không tìm thấy extension: {ext_id}")

    def delete_extension(self, ext_id: str) -> None:
        with self._lock:
            exts = self._read_extensions_unlocked()
            remaining = [e for e in exts if e.get("id") != ext_id]
            if len(remaining) == len(exts):
                raise ResourceNotFoundError(f"Không tìm thấy extension: {ext_id}")
            _atomic_write_json(self.extensions_file, {"extensions": remaining})

    def get_active_extension_paths(self, group_id: str = "") -> list[str]:
        with self._lock:
            out: list[str] = []
            for item in self._read_extensions_unlocked():
                if not item.get("is_active"):
                    continue
                groups = item.get("applied_group_ids") or []
                if groups and group_id not in groups:
                    continue
                p = Path(str(item.get("path") or ""))
                if p.is_dir():
                    out.append(str(p))
            return out
