"""Colour output and progress reporting for xcur-gen.

Kept dependency free. Honours the usual environment conventions:

* ``NO_COLOR`` or ``TERM=dumb`` → force no colour
* ``FORCE_COLOR`` / ``MAKE_TERMERR`` → colour even when not a TTY
* ``--json`` (set :data:`OPT_JSON`) silences human readable output unless
  :data:`OPT_FORCE_LOG` is also set.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import signal
import sys
import time
from pathlib import Path

BAR_WIDTH = 20

# Global options filled by the CLI / embedding GUI.
OPT_JSON = False
OPT_FORCE_LOG = False

_ANSI_RE = re.compile(r"\033\[[0-9;]*m")


def _env_truthy(name: str) -> bool:
    v = os.environ.get(name)
    if v is None:
        return False
    return v.strip().lower() not in ("", "0", "no", "false", "off")


def _color_enabled() -> bool:
    if _env_truthy("NO_COLOR"):
        return False
    if os.environ.get("TERM", "") == "dumb":
        return False
    if _env_truthy("FORCE_COLOR") or _env_truthy("MAKE_TERMERR"):
        return True
    return sys.stderr.isatty()


COLOR = _color_enabled()

C_RESET = "\033[0m" if COLOR else ""
C_BOLD = "\033[1m" if COLOR else ""
C_DIM = "\033[2m" if COLOR else ""
C_GREEN = "\033[32m" if COLOR else ""
C_CYAN = "\033[36m" if COLOR else ""
C_YELLOW = "\033[33m" if COLOR else ""
C_BLUE = "\033[34m" if COLOR else ""
C_MAGENTA = "\033[35m" if COLOR else ""
C_RED = "\033[31m" if COLOR else ""


def set_output_flags(json_mode=False, force_log=False):
    global OPT_JSON, OPT_FORCE_LOG
    OPT_JSON = bool(json_mode)
    OPT_FORCE_LOG = bool(force_log)


def eprint(*args, **kwargs) -> None:
    """Human readable output → stderr. Silent under ``--json`` unless
    ``--force-log``."""
    if OPT_JSON and not OPT_FORCE_LOG:
        return
    kwargs.setdefault("file", sys.stderr)
    kwargs.setdefault("flush", True)
    print(*args, **kwargs)


def emit_json(obj) -> None:
    if not OPT_JSON:
        return
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    sys.stdout.write("\n")
    sys.stdout.flush()


def quote_name(name: str) -> str:
    if not name:
        return name
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in name):
        return shlex.quote(name)
    out = []
    for ch in name:
        if ch == " ":
            out.append("\\ ")
        elif ch in r"!\"$&'()*;<>?\[\]`{|}~":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def tty_interactive() -> bool:
    if OPT_JSON and not OPT_FORCE_LOG:
        return False
    if not sys.stderr.isatty():
        return False
    if os.environ.get("TERM", "") == "dumb":
        return False
    return True


class Progress:
    """Progress reporter with a TTY double-line bar and a plain fallback.

    Embedders (e.g. the GUI) may monkey-patch / subclass and override
    ``set_total`` / ``completed`` / ``finish`` to redirect reporting.
    """

    def __init__(self, interactive: bool):
        self.interactive = interactive
        self.total_bytes = 0
        self.done_bytes = 0
        self.cur_name = ""
        self.last = 0.0
        self.finished = False
        self.started = False
        self._resize()
        if interactive:
            try:
                signal.signal(signal.SIGWINCH, self._on_winch)
            except Exception:
                pass

    def _resize(self):
        try:
            sz = shutil.get_terminal_size((80, 24))
        except Exception:
            sz = os.terminal_size((80, 24))
        self.w = sz.columns
        self.h = sz.lines

    def _on_winch(self, signum, frame):
        self._resize()
        if self.started and not self.finished:
            self._draw(self.cur_name, force=True)

    def set_total(self, total: int):
        self.total_bytes = total
        emit_json({"event": "start", "total_bytes": total})

    def discovered(self, n: str, size: int):
        self.cur_name = n
        self._draw(n, False)

    def completed(self, n: str, size: int):
        self.done_bytes += size
        self.cur_name = n
        emit_json({
            "event": "file", "file": n, "size": size,
            "done_bytes": self.done_bytes, "total_bytes": self.total_bytes,
            "ratio": round(self._pct() / 100.0, 4),
        })
        self._draw(n, True)

    def touch(self, n: str):
        self.cur_name = n
        self._draw(n, False)

    def _pct(self) -> float:
        if self.total_bytes > 0:
            return min(100.0, self.done_bytes / self.total_bytes * 100)
        return 0.0

    def _human(self, b) -> str:
        b = float(b)
        for u in ("B", "K", "M", "G", "T"):
            if b < 1024 or u == "T":
                if u == "B":
                    return f"{b:.0f}{u}"
                return f"{b:.1f}{u}".rstrip("0").rstrip(".")
            b /= 1024
        return f"{b:.1f}T"

    def _bar(self) -> str:
        pct = self._pct()
        if self.total_bytes > 0:
            f = int(BAR_WIDTH * pct / 100)
            filled = "#" * f
            empty = "-" * (BAR_WIDTH - f)
            bar = f"{C_GREEN}{filled}{C_RESET}{C_DIM}{empty}{C_RESET}"
            return (f"{bar} {C_BOLD}{C_CYAN}{pct:5.1f}%{C_RESET}  "
                    f"{C_DIM}{self._human(self.done_bytes)}/"
                    f"{self._human(self.total_bytes)}{C_RESET}")
        return f"[{'-' * BAR_WIDTH}] {C_DIM}--.-%{C_RESET}"

    def _fit(self, s: str) -> str:
        room = max(8, self.w - 1)
        return s if len(s) <= room else "..." + s[-(room - 3):]

    def _vlen(self, s: str) -> int:
        return len(_ANSI_RE.sub("", s))

    def _draw(self, name, force):
        self.cur_name = name or self.cur_name
        if self.finished:
            return
        if not self.interactive:
            if force:
                disp = quote_name(self.cur_name)
                eprint(f"{C_MAGENTA}{disp}{C_RESET}  "
                       f"{C_BOLD}{C_CYAN}{int(self._pct())}%{C_RESET}  "
                       f"{C_DIM}{self._human(self.done_bytes)}/"
                       f"{self._human(self.total_bytes)}{C_RESET}")
            return
        now = time.time()
        if not force and (now - self.last < 0.05):
            return
        self.last = now
        disp = self._fit(quote_name(self.cur_name))
        if not self.started:
            sys.stderr.write("\033[?25l\n\n")
            sys.stderr.flush()
            self.started = True
        r1 = self.h - 1
        r2 = self.h
        sys.stderr.write(f"\033[{r1};0H\r{self._bar()}\033[K")
        sys.stderr.write(f"\033[{r2};0H\r{C_YELLOW}{disp}{C_RESET}\033[K")
        sys.stderr.write(f"\033[{r1};0H")
        sys.stderr.flush()

    def finish(self):
        if self.finished:
            return
        self.finished = True
        emit_json({"event": "done", "done_bytes": self.done_bytes,
                   "total_bytes": self.total_bytes,
                   "ratio": round(self._pct() / 100.0, 4)})
        if not self.interactive or not self.started:
            return
        r1 = self.h - 1
        r2 = self.h
        sys.stderr.write(f"\033[{r1};0H\033[K\033[{r2};0H\033[K")
        sys.stderr.write(f"\033[{r1};0H\033[?25h")
        sys.stderr.flush()


__all__ = [
    "BAR_WIDTH", "OPT_JSON", "OPT_FORCE_LOG",
    "COLOR", "C_RESET", "C_BOLD", "C_DIM", "C_GREEN", "C_CYAN",
    "C_YELLOW", "C_BLUE", "C_MAGENTA", "C_RED",
    "eprint", "emit_json", "quote_name", "tty_interactive", "Progress",
]
