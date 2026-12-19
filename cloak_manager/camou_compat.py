"""Python 3.15+ compatibility shims, C++ GPU catalogs (Chrome 148/150 + Camoufox), and binary helpers."""

from __future__ import annotations

import base64
import threading
from functools import lru_cache
from typing import Any

_PATCH_LOCK = threading.Lock()
_PATCHED = False

# Verified C++ GPUs built into stable Chrome 148.0.7778.215 with concrete deterministic seeds
_CHROME_148_SEEDS: dict[str, list[tuple[str, str, int]]] = {
    "windows": [
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028E0) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10008),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Laptop GPU (0x00002560) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10012),
        ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon(TM) Graphics (0x00001638) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10002),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Arc(TM) Graphics (0x00007D55) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10005),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x0000A7A0) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10000),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x000046A6) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10004),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x00009A49) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10006),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics (0x00009B41) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10003),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics (0x0000A78B) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10009),
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 620 (0x00003EA0) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10007),
    ],
    "macos": [
        ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)", 10000),
        ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)", 10001),
    ],
    "linux": [
        ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x00009A49) Direct3D11 vs_5_0 ps_5_0, D3D11)", 10000),
    ],
}

# Exact C++ GPU tables compiled inside Chrome 150.0.7871.186 (seed % len -> GPU)
_CHROME_150_GPUS: dict[str, tuple[int, list[tuple[str, str]]]] = {
    "windows": (
        13,
        [
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x000046A6) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x0000A7A0) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x00009A49) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon(TM) Graphics (0x00001638) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon 780M Graphics (0x00001900) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028E0) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028A0) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Laptop GPU (0x00002560) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002504) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 (0x00002882) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Laptop GPU (0x000025E2) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 5060 Ti (0x00002D04) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 5060 (0x00002D05) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ],
    ),
    "macos": (
        6,
        [
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M3, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M5, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M4 Pro, Unspecified Version)"),
        ],
    ),
    "linux": (
        1,
        [
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x00009A49) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ],
    ),
}

# Optional extra GPUs (used if JS fallback explicitly enabled)
_EXTRA_GPUS: dict[str, list[tuple[str, str]]] = {
    "windows": [
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4090 (0x00002684) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 SUPER (0x00002783) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Ti (0x00002805) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 2080 Ti (0x00001E07) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA RTX A4000 (0x000024B0) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 (0x00001F82) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6700 XT (0x000073DF) Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ],
    "macos": [],
    "linux": [
        ("NVIDIA Corporation", "NVIDIA GeForce RTX 3060/PCIe/SSE2"),
        ("Intel", "Mesa Intel(R) UHD Graphics 630 (CFL GT2)"),
    ],
}

_EXTRA_MACOS_INTEL_GPUS: list[tuple[str, str]] = [
    ("Google Inc. (Intel)", "ANGLE (Intel, ANGLE Metal Renderer: Intel(R) Iris(TM) Plus Graphics, Unspecified Version)"),
    ("Google Inc. (AMD)", "ANGLE (AMD, ANGLE Metal Renderer: AMD Radeon Pro 5500M, Unspecified Version)"),
]


def resolve_chrome_cpp_gpu_seed(
    os_name: str,
    vendor: str,
    renderer: str,
    base_seed: int,
    *,
    chrome_version: str | None = None,
) -> int | None:
    """Return a C++ --fingerprint seed matching Chrome's native GPU table, or None."""
    os_norm = os_name.lower()
    if os_norm.startswith("mac"):
        os_norm = "macos"

    if chrome_version and chrome_version.startswith("150."):
        entry = _CHROME_150_GPUS.get(os_norm)
        if not entry:
            return None
        mod, items = entry
        for idx, (v, r) in enumerate(items):
            if r == renderer and (not vendor or v == vendor):
                aligned = base_seed - (base_seed % mod) + idx
                if aligned < 10000:
                    aligned += mod * ((10000 - aligned + mod - 1) // mod)
                return aligned
        return None

    # Default / 148.x verified seed table
    for v, r, seed_val in _CHROME_148_SEEDS.get(os_norm, []):
        if r == renderer and (not vendor or v == vendor):
            return seed_val
    return None


def is_chrome_cpp_gpu(
    os_name: str,
    vendor: str,
    renderer: str,
    *,
    chrome_version: str | None = None,
) -> bool:
    return (
        resolve_chrome_cpp_gpu_seed(
            os_name, vendor, renderer, 10000, chrome_version=chrome_version
        )
        is not None
    )


def apply_fpgen_py315_patch() -> None:
    """Fix fpgen.unpacker.base85_to_int on Python 3.15+."""
    global _PATCHED
    if _PATCHED:
        return
    with _PATCH_LOCK:
        if _PATCHED:
            return
        from camoufox.fpgen_model import load_fpgen

        load_fpgen()
        import fpgen.unpacker as unpacker

        orig_fn = unpacker.base85_to_int

        def _compat_base85_to_int(s: str) -> int:
            if s == "!":
                return 0
            if len(s) % 5 == 1:
                padded = s + "~" * 4
                decoded = base64.b85decode(padded)[:-4]
                return int.from_bytes(decoded, byteorder="big")
            return orig_fn(s)

        unpacker.base85_to_int = _compat_base85_to_int
        _PATCHED = True


@lru_cache(maxsize=4)
def _native_camoufox_gpu_set(os_name: str = "windows") -> frozenset[tuple[str, str]]:
    apply_fpgen_py315_patch()
    from camoufox.fingerprints import OS_KEYS
    from camoufox.webgl import firefox_gpus

    os_key = OS_KEYS.get(os_name.lower(), "win")
    return firefox_gpus(os_key)


def is_native_camoufox_gpu(os_name: str, vendor: str, renderer: str) -> bool:
    """Return True if (vendor, renderer) exists in Camoufox's recorded fpgen WebGL database."""
    try:
        return (vendor, renderer) in _native_camoufox_gpu_set(os_name)
    except Exception:
        return False


@lru_cache(maxsize=8)
def list_available_gpus(os_name: str = "windows") -> list[dict[str, Any]]:
    """Return unified GPU list tagging native C++ Chrome 148 and native C++ Camoufox support."""
    raw_os = (os_name or "windows").strip().lower()
    if raw_os in ("macos_arm", "macos_intel"):
        base_macos = list_available_gpus("macos")
        if raw_os == "macos_arm":
            return [
                dict(g)
                for g in base_macos
                if "apple" in g["vendor"].lower() or "apple m" in g["renderer"].lower()
            ]
        filtered = [
            dict(g)
            for g in base_macos
            if "apple" not in g["vendor"].lower() and "apple m" not in g["renderer"].lower()
        ]
        seen_pairs = {(g["vendor"], g["renderer"]) for g in filtered}
        for v, r in _EXTRA_MACOS_INTEL_GPUS:
            if (v, r) not in seen_pairs:
                seen_pairs.add((v, r))
                filtered.append(
                    {
                        "vendor": v,
                        "renderer": r,
                        "chrome_cpp_native": False,
                        "camoufox_native": False,
                    }
                )
        return filtered

    os_norm = raw_os
    if os_norm.startswith("mac"):
        os_norm = "macos"
    elif os_norm not in ("windows", "macos", "linux"):
        os_norm = "windows"

    native_ff: frozenset[tuple[str, str]] = frozenset()
    try:
        native_ff = _native_camoufox_gpu_set(os_norm)
    except Exception:
        pass

    chrome_pairs = {(v, r) for v, r, _ in _CHROME_148_SEEDS.get(os_norm, [])}

    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def _add(v: str, r: str) -> None:
        if (v, r) in seen:
            return
        seen.add((v, r))
        merged.append(
            {
                "vendor": v,
                "renderer": r,
                "chrome_cpp_native": (v, r) in chrome_pairs,
                "camoufox_native": (v, r) in native_ff,
            }
        )

    for v, r, _ in _CHROME_148_SEEDS.get(os_norm, []):
        _add(v, r)

    for v, r in sorted(native_ff):
        if v == "Mozilla" or "SwiftShader" in r or "Basic Render Driver" in r:
            continue
        _add(v, r)

    for v, r in _CHROME_150_GPUS.get(os_norm, (1, []))[1]:
        _add(v, r)

    for v, r in _EXTRA_GPUS.get(os_norm, []):
        _add(v, r)

    return merged


def check_camoufox_installed() -> dict[str, Any]:
    """Return local Camoufox binary installation info without triggering download."""
    from camoufox.pkgman import LAUNCH_FILE, OS_NAME, camoufox_path, installed_verstr

    try:
        root = camoufox_path()
        exe = root / LAUNCH_FILE[OS_NAME]
        ver = installed_verstr()
        return {
            "installed": exe.is_file(),
            "version": ver,
            "path": str(exe),
        }
    except Exception as exc:
        return {
            "installed": False,
            "version": None,
            "path": None,
            "error": str(exc),
        }
