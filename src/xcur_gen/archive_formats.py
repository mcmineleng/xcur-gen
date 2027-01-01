"""Archive format registry for xcur-gen.

Centralises the mapping between user facing format names (``tar.gz``, ``zip``,
``tar.xz`` ...) and the properties the rest of the code needs: how to open them
with :mod:`tarfile`, what flag/command an installer stub must use, suffixes, and
whether the format is writable/usable on the current machine.

This module intentionally has **no third party dependencies**; everything is
derived from the standard library plus ``shutil.which`` probes.
"""

from __future__ import annotations

import shutil
import tarfile
from typing import Dict, Optional, Tuple

# ---------------------------------------------------------------------------
# tar family: recognised by tarfile and by the `tar` command line flag.
# `flag` is the argument passed to `tar -x<flag>` in the generated stub.
# ---------------------------------------------------------------------------
_TAR_FORMATS: Dict[str, Dict] = {
    "tar":      {"flag": "",  "mode": "w",                 "level": False},
    "tar.gz":   {"flag": "z", "mode": "w:gz",             "level": True},
    "tgz":      {"flag": "z", "mode": "w:gz",             "level": True},
    "tar.bz2":  {"flag": "j", "mode": "w:bz2",            "level": True},
    "tbz2":     {"flag": "j", "mode": "w:bz2",            "level": True},
    "tbz":      {"flag": "j", "mode": "w:bz2",            "level": True},
    "tar.xz":   {"flag": "J", "mode": "w:xz",             "level": True},
    "txz":      {"flag": "J", "mode": "w:xz",             "level": True},
    "tar.zst":  {"flag": "--zstd", "mode": "",            "level": True, "need_tar": True},
    "tzst":     {"flag": "--zstd", "mode": "",            "level": True, "need_tar": True},
}

# ---------------------------------------------------------------------------
# Non-tar formats the stub knows how to unpack (kind == "ext").
# `cmd` selects the external tool branch in the stub.
# ---------------------------------------------------------------------------
_EXT_FORMATS: Dict[str, Dict] = {
    "zip":  {"kind": "ext", "cmd": "unzip", "suffix": ".zip",  "writable": True},
    "7z":   {"kind": "ext", "cmd": "7z",    "suffix": ".7z",   "writable": True},
    "ar":   {"kind": "ext", "cmd": "ar",    "suffix": ".ar",   "writable": True},
    "cpio": {"kind": "ext", "cmd": "cpio",  "suffix": ".cpio", "writable": True},
}

# Unified view consumed by the rest of the code.
STUB_FORMATS: Dict[str, Dict] = {}
for _name, _info in _TAR_FORMATS.items():
    STUB_FORMATS[_name] = {
        "kind": "tar",
        "flag": _info["flag"],
        "mode": _info["mode"],
        "level": _info["level"],
        "suffix": "." + _name if not _name.startswith("tar") else "." + _name,
        "need_tar": _info.get("need_tar", False),
        "writable": bool(_info["mode"]),  # zstd has no tarfile mode -> shell out
    }
for _name, _info in _EXT_FORMATS.items():
    STUB_FORMATS[_name] = dict(_info)

STUB_DEFAULT = "tar.gz"


def tar_mode(key: str) -> str:
    """Return the :mod:`tarfile` open mode for *key*, or ``""`` if it is not a
    tar-stream-writable format (zstd, or a non-tar format)."""
    info = STUB_FORMATS.get(key)
    if not info or info.get("kind") != "tar":
        return ""
    return info.get("mode", "")


def level_kwargs(key: str, level: Optional[int]):
    """Return kwargs dict injecting a compression *level* (0-9) for *key*.

    Empty dict when the format ignores level or *level* is None.
    """
    info = STUB_FORMATS.get(key, {})
    if not info.get("level") or level is None:
        return {}
    try:
        lv = int(level)
    except (TypeError, ValueError):
        return {}
    if not (0 <= lv <= 9):
        return {}
    mode = info.get("mode", "")
    if mode.endswith("gz"):
        return {"compresslevel": lv}
    if mode.endswith("bz2"):
        return {"compresslevel": lv}
    if mode.endswith("xz"):
        # pylint: disable=import-outside-toplevel
        return {"preset": lv}
    return {}


def suffix_of(key: str) -> str:
    """Canonical file suffix for a format key."""
    info = STUB_FORMATS.get(key)
    if info and info.get("suffix"):
        return info["suffix"]
    return "." + key


def pick_format(spec: str) -> Tuple[Optional[str], Dict]:
    """Resolve a user supplied format *spec* to a canonical (key, info).

    Returns ``(None, error_message_dict)`` when unknown, matching the original
    ``(key, info)`` contract where a falsy key means *info* is an error string
    (callers do ``if not key: die(info)``).
    """
    if not spec:
        return STUB_DEFAULT, STUB_FORMATS[STUB_DEFAULT]
    s = spec.strip().lower().lstrip(".")
    # Common aliases
    aliases = {
        "gztar": "tar.gz", "targz": "tar.gz",
        "bztar": "tar.bz2", "tarbz2": "tar.bz2",
        "xztar": "tar.xz", "tarxz": "tar.xz",
        "zstd": "tar.zst", "tarzst": "tar.zst", "zst": "tar.zst",
        "tarball": "tar",
    }
    s = aliases.get(s, s)
    info = STUB_FORMATS.get(s)
    if info:
        return s, info
    return None, f"不支持的归档格式: {spec}（可用: {', '.join(sorted(STUB_FORMATS))}）"


def cli_ok(key: str) -> bool:
    """Whether the external tool needed to *unpack* this format is probably
    available (best effort — used only to warn)."""
    info = STUB_FORMATS.get(key, {})
    if info.get("kind") == "tar":
        return True
    cmd = info.get("cmd", "")
    if cmd in ("7z",):
        return shutil.which("7z") is not None or shutil.which("7za") is not None
    if cmd:
        return shutil.which(cmd) is not None
    return True


def tar_compressible(key: str) -> bool:
    """Whether tarfile can create this tar format directly in-process."""
    info = STUB_FORMATS.get(key, {})
    return info.get("kind") == "tar" and bool(info.get("mode"))


def is_tar(key: str) -> bool:
    info = STUB_FORMATS.get(key, {})
    return info.get("kind") == "tar"


__all__ = [
    "STUB_FORMATS",
    "STUB_DEFAULT",
    "tar_mode",
    "level_kwargs",
    "suffix_of",
    "pick_format",
    "cli_ok",
    "stream_accepts",
    "tar_compressible",
    "is_tar",
    "tarfile",
]

def stream_accepts(key):
    """Python 能否直接流式写出该格式（脚本 payload / package 用）。"""
    i = STUB_FORMATS.get(key, {})
    if i.get("kind") == "tar":
        return bool(tar_mode(key))
    if key in ("zip", "ar", "cpio"):
        return True
    if key == "7z":
        from . import native_ar as NA
        return NA.have_7z_writer() is not None
    return False


def cli_ok(key):
    """解压该格式所需的外部工具是否可用（无外部依赖也返回 True）。"""
    i = STUB_FORMATS.get(key, {})
    cmd = i.get("cmd")
    if not cmd:
        return True
    import shutil
    if cmd in ("tar", "unzip"):
        return True
    return shutil.which(cmd) is not None or shutil.which(cmd + "a") is not None

