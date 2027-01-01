"""Native (pure-python / stdlib) writers for the archive formats that
:mod:`tarfile` and :mod:`zipfile` do not cover: ``ar``, ``cpio`` and (via an
external tool or optional ``py7zr``) ``7z``.

Only what xcur-gen needs is implemented: packing a directory tree into one of
these container formats, with a best-effort progress callback.
"""

from __future__ import annotations

import os
import shutil
import stat
import struct
import subprocess
from pathlib import Path
from typing import Callable, List, Optional, Tuple


# ---------------------------------------------------------------------------
# ar
# ---------------------------------------------------------------------------
def _iter_tree(src: Path):
    """Yield (relative_path_str, absolute_path) for files and symlinks under
    *src*, recursively. Directories are implied by entry names."""
    stack = [src]
    entries: List[Tuple[str, Path]] = []
    while stack:
        base = stack.pop()
        with os.scandir(base) as it:
            for e in it:
                p = Path(e.path)
                rel = p.relative_to(src).as_posix()
                if p.is_symlink():
                    entries.append((rel, p))
                elif p.is_dir():
                    entries.append((rel + "/", p))
                    stack.append(p)
                else:
                    entries.append((rel, p))
    return entries


def write_ar(src: Path, out: Path,
             progress: Optional[Callable[[str, int], None]] = None) -> None:
    """Write a GNU/qemu style ``ar`` archive of directory *src* to *out*.

    Uses the System V / GNU ``ar`` format with the ``#1/<len>`` long-name
    extension so paths longer than 16 bytes survive. Symlinks are stored as
    regular members whose body is the link target (best effort)."""
    src = Path(src)
    out = Path(out)
    entries = _iter_tree(src)
    with out.open("wb") as f:
        f.write(b"!<arch>\n")
        long_names: List[bytes] = []
        for rel, p in entries:
            if rel.endswith("/"):
                continue  # ar has no directory entries; names encode nesting
            body = _member_body(p)
            name = rel.encode("utf-8")
            # long name handling
            header_name = name
            if len(name) > 15 or b"/" in name:
                long_names.append(name)
                header_name = f"#1/{len(name)}".encode("ascii")
            hdr = _ar_header(header_name, len(body))
            f.write(hdr)
            if header_name.startswith(b"#1/"):
                f.write(name)
            f.write(body)
            if len(body) % 2:
                f.write(b"\n")
            if progress:
                progress(rel, len(body))
    # NOTE: a real symbol table (// and /) is optional for our use case.


def _member_body(p: Path) -> bytes:
    if p.is_symlink():
        return os.readlink(p).encode("utf-8")
    return p.read_bytes()


def _ar_header(name: bytes, size: int) -> bytes:
    name_f = name.ljust(16)[:16]
    mtime = "0".ljust(12)
    uid = "0".ljust(6)
    gid = "0".ljust(6)
    mode = "644".ljust(8)
    size_f = str(size).ljust(10)
    end = "`\n"
    return (name_f + mtime + uid + gid + mode + size_f + end)


# ---------------------------------------------------------------------------
# cpio (new ASCII format, SVR4 — magic 070701)
# ---------------------------------------------------------------------------
def write_cpio(src: Path, out: Path,
               progress: Optional[Callable[[str, int], None]] = None) -> None:
    """Write a new-ASCII (070701) cpio archive of *src* to *out*."""
    src = Path(src)
    out = Path(out)
    entries = _iter_tree(src)
    with out.open("wb") as f:
        ino = 1
        for rel, p in entries:
            rel_no_slash = rel.rstrip("/")
            is_dir = rel.endswith("/")
            is_link = p.is_symlink()
            if is_link:
                body = os.readlink(p).encode("utf-8")
                mode = 0o120777
                rdev_maj = rdev_min = 0
            elif is_dir:
                body = b""
                mode = 0o040755
                rdev_maj = rdev_min = 0
            else:
                body = p.read_bytes()
                mode = 0o100644
                rdev_maj = rdev_min = 0
            namesize = len(rel_no_slash.encode("utf-8")) + 1
            _cpio_write_header(f, ino, mode, len(body), namesize,
                               rdev_maj, rdev_min)
            f.write(rel_no_slash.encode("utf-8") + b"\x00")
            f.write(body)
            # pad to 4-byte boundary
            pad = (4 - (len(body) % 4)) % 4
            if pad:
                f.write(b"\x00" * pad)
            ino += 1
            if progress:
                progress(rel, len(body))
        # trailer
        _cpio_write_header(f, ino, 0, 0, len("TRAILER!!!") + 1, 0, 0)
        f.write(b"TRAILER!!!\x00")


def _cpio_write_header(f, ino, mode, filesize, namesize, rmaj, rmin):
    def hx(n):
        return f"{n:08X}"
    rec = (
        "070701" + hx(ino) + hx(mode) + hx(0) + hx(0) + hx(0) +
        hx(0) + hx(filesize) + hx(0) + hx(0) + hx(0) +
        hx(0) + hx(namesize) + hx(0)
    )
    f.write(rec.encode("ascii"))


# ---------------------------------------------------------------------------
# 7z — shell out to 7z/7za, else try py7zr
# ---------------------------------------------------------------------------
def have_7z_writer() -> Optional[str]:
    """Return 'cmd' if a 7z CLI exists, 'py7zr' if the module imports, else
    None. Used by callers to decide if 7z output is possible."""
    if shutil.which("7z") or shutil.which("7za"):
        return "cmd"
    try:
        import py7zr  # noqa: F401
        return "py7zr"
    except Exception:
        return None


def write_7z(src: Path, out: Path, level: Optional[int] = None,
             progress: Optional[Callable[[str, int], None]] = None) -> None:
    src = Path(src)
    out = Path(out)
    backend = have_7z_writer()
    if backend == "cmd":
        cmd = "7z" if shutil.which("7z") else "7za"
        argv = [cmd, "a", "-y", str(out)]
        if level is not None and 0 <= int(level) <= 9:
            argv += [f"-mx={int(level)}"]
        argv += [str(src / "*")]
        r = subprocess.run(argv, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        if r.returncode != 0:
            raise OSError(f"7z 打包失败: {r.stderr.decode(errors='ignore')}")
        if progress:
            for p in src.rglob("*"):
                if p.is_file(follow_symlinks=False):
                    progress(p.relative_to(src).as_posix(),
                             p.stat().st_size)
        return
    if backend == "py7zr":
        import py7zr
        with py7zr.SevenZipFile(out, "w") as z:
            for p in src.rglob("*"):
                rel = p.relative_to(src).as_posix()
                if p.is_symlink():
                    z.write(os.readlink(p), rel)
                elif p.is_dir():
                    z.writeall(str(p), rel) if False else None
                elif p.is_file():
                    z.write(str(p), rel)
                    if progress:
                        progress(rel, p.stat().st_size)
        return
    raise OSError("无可用 7z 写入后端（需要 7z/7za 命令或 py7zr）")


__all__ = ["write_ar", "write_cpio", "write_7z", "have_7z_writer"]
