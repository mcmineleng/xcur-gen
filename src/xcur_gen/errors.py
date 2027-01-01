"""Error handling, graceful exit and shared process-global state.

These were module globals in the original single-file tool. They live here so
that :mod:`progress`, :mod:`meta` and :mod:`core` can share them without cyclic
imports (leaf modules import :func:`die` lazily / from here).
"""

from __future__ import annotations

import shutil
import signal
import sys
from pathlib import Path

from .progress import emit_json, eprint, C_RESET, C_YELLOW, C_RED

# Process-global state (mutable).
CLEANUP_DIRS = []      # type: list
INTERRUPTED = False
PROGRESS = None        # current Progress or None


def register_cleanup_dir(d) -> None:
    CLEANUP_DIRS.append(Path(d))


def cleanup_all() -> None:
    for d in CLEANUP_DIRS:
        shutil.rmtree(d, ignore_errors=True)
    CLEANUP_DIRS.clear()


def _sigint_handler(signum, frame):
    global INTERRUPTED
    INTERRUPTED = True
    emit_json({"event": "cancel"})
    try:
        if PROGRESS:
            PROGRESS.finish()
    except Exception:
        pass
    cleanup_all()
    eprint(f"\n{C_YELLOW}xcur-gen:{C_RESET} 已取消 (Ctrl+C)")
    sys.exit(130)


def install_signal_handlers() -> None:
    signal.signal(signal.SIGINT, _sigint_handler)
    try:
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    except Exception:
        pass


def die(msg, code=1):
    emit_json({"event": "error", "message": msg})
    cleanup_all()
    if PROGRESS:
        try:
            PROGRESS.finish()
        except Exception:
            pass
    eprint(f"{C_RED}xcur-gen:{C_RESET} {msg}")
    sys.exit(code)


def reset_state() -> None:
    """Reset process-global state. Mainly useful for tests / embedding."""
    global INTERRUPTED, PROGRESS
    INTERRUPTED = False
    PROGRESS = None
    CLEANUP_DIRS.clear()


__all__ = [
    "CLEANUP_DIRS", "INTERRUPTED", "PROGRESS",
    "register_cleanup_dir", "cleanup_all", "install_signal_handlers",
    "die", "reset_state",
]
