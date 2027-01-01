"""``@`` meta-name resolution layer.

Names beginning with ``@`` are *not* physical paths — they denote special
sources/sinks:

Input (``src`` / ``--wincur`` / ``--install``):

* ``@fd:N``        read from file descriptor N (spooled to a temp file)
* ``@stdin``       alias for ``@fd:0``
* ``@0``..``@9``   shorthand for ``@fd:N``
* ``@https://…`` / ``@http://…``   download to a temp file

Output (``-o``, only for single-file products):

* ``@stdout`` / ``@fd:1``
* ``@stderr`` / ``@fd:2``
* ``@fd:N``        write to an already-open fd N (N≥3 prepared by caller)

A bare ``@`` (no name) is reserved and errors out.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional, Tuple

from .progress import emit_json, eprint, C_CYAN, C_RESET

# Temp files/materialised streams are registered here so the caller can clean
# them up. core.maintenance keeps a module-level list; we expose our own.
CLEANUP_DIRS = []  # type: list


def is_meta_name(s) -> bool:
    return isinstance(s, str) and s.startswith("@")


def _materialize_fd(fd: int) -> Path:
    tmp = tempfile.NamedTemporaryFile(prefix="xcur_fd", delete=False)
    CLEANUP_DIRS.append(Path(tmp.name))
    try:
        with os.fdopen(fd, "rb") as fi, open(tmp.name, "wb") as fo:
            shutil.copyfileobj(fi, fo)
    except OSError as e:
        from .errors import die  # local import to avoid cycles
        die(f"读取 fd 失败: {e}")
    return Path(tmp.name)


def _download_url(url: str) -> Path:
    suffix = Path(urllib.parse.urlparse(url).path).suffix or ".bin"
    tmp = tempfile.NamedTemporaryFile(prefix="xcur_url", suffix=suffix,
                                      delete=False)
    CLEANUP_DIRS.append(Path(tmp.name))
    emit_json({"event": "download_start", "url": url})
    eprint(f"{C_CYAN}fetch:{C_RESET} 下载 {url}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "xcur-gen"})
        with urllib.request.urlopen(req, timeout=120) as r, \
                open(tmp.name, "wb") as fo:
            shutil.copyfileobj(r, fo)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        from .errors import die
        die(f"下载失败 {url}: {e}")
    emit_json({"event": "download_done", "url": url, "path": tmp.name,
               "size": Path(tmp.name).stat().st_size})
    return Path(tmp.name)


def resolve_input_meta(s):
    """Resolve an input meta-name to a usable :class:`Path`. Non-``@`` values
    are returned as resolved paths."""
    if not is_meta_name(s):
        return Path(s).resolve() if s else s
    body = s[1:]
    if body == "":
        from .errors import die
        die("裸 @ 不是合法路径；输入请用 @fd:N / @stdin / @http(s)://... ")
    low = body.lower()
    if low == "stdin":
        return _materialize_fd(0)
    if low.startswith("fd:"):
        try:
            n = int(body[3:])
        except ValueError:
            from .errors import die
            die(f"@fd:N 需要数字，得到: {s}")
        return _materialize_fd(n)
    if body.isdigit():
        return _materialize_fd(int(body))
    if low.startswith("http://") or low.startswith("https://"):
        return _download_url(s[1:])
    from .errors import die
    die(f"无法识别的输入元名: {s}（支持 @fd:N/@stdin/@http(s)://...）")
    return None


_OUT_STDOUT = {"stdout", "fd:1"}
_OUT_STDERR = {"stderr", "fd:2"}


def parse_output_meta(s):
    """Parse an output meta-name.

    Returns ``("path", Path)`` / ``("fd", int)`` / ``("none", None)``.
    """
    if not s:
        return ("none", None)
    if not is_meta_name(s):
        return ("path", Path(s))
    body = s[1:]
    low = body.lower()
    if low in _OUT_STDOUT:
        return ("fd", 1)
    if low in _OUT_STDERR:
        return ("fd", 2)
    if low.startswith("fd:"):
        try:
            n = int(body[3:])
        except ValueError:
            from .errors import die
            die(f"@fd:N 需要数字，得到: {s}")
        if n < 0:
            from .errors import die
            die(f"@fd:N 的 N 不能为负: {s}")
        return ("fd", n)
    from .errors import die
    die(f"无法识别的输出元名: {s}（单文件输出支持 @stdout/@stderr/@fd:N）")
    return ("none", None)


def open_output_fd(kind, value, path_fallback):
    """Open an output sink.

    Returns ``(fp, must_close, display)``.
    """
    if kind == "fd":
        if value == 1:
            return (sys.stdout.buffer, False, "@stdout")
        if value == 2:
            return (sys.stderr.buffer, False, "@stderr")
        try:
            fp = os.fdopen(value, "wb")
            return (fp, True, f"@fd:{value}")
        except OSError as e:
            from .errors import die
            die(f"打开输出 fd {value} 失败: {e}")
    path_fallback.parent.mkdir(parents=True, exist_ok=True)
    try:
        fp = open(path_fallback, "wb")
    except OSError as e:
        from .errors import die
        die(f"打开输出文件 {path_fallback} 失败: {e}")
    return (fp, True, str(path_fallback))


__all__ = [
    "is_meta_name", "resolve_input_meta", "parse_output_meta",
    "open_output_fd", "CLEANUP_DIRS",
]
