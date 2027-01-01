"""xcur-gen — generate self-contained Xcursor theme installers, install themes,
package themes, and convert Windows cursor packs.

Public API is re-exported from :mod:`xcur_gen.core` so callers can embed the
functionality (e.g. the GUI) without spawning ``--json`` subprocesses::

    from xcur_gen import generate, python_install, package_theme

Command line:

* ``xcur-gen``       — see :func:`xcur_gen.cli.main`
* ``xcur-gen --gui``  — PySide6 GUI (optional ``gui`` extra)
* ``python -m xcur_gen`` — same as ``xcur-gen``
"""

from __future__ import annotations

__version__ = "1.0.0"

# Lazy imports: keep ``import xcur_gen`` cheap and avoid hard failures when an
# optional dependency (e.g. PySide6) is missing. Core symbols have no third
# party deps, so they are safe to import eagerly.
from .core import (  # noqa: F401  (re-exported public API)
    generate,
    python_install,
    package_theme,
    resolve_input_meta,
    is_meta_name,
    parse_output_meta,
    Progress,
    UnsupportedFormat,
    MARKER,
    SYSTEM_ICONS_DIR,
)

__all__ = [
    "__version__",
    "generate",
    "python_install",
    "package_theme",
    "resolve_input_meta",
    "is_meta_name",
    "parse_output_meta",
    "Progress",
    "UnsupportedFormat",
    "MARKER",
    "SYSTEM_ICONS_DIR",
]


def __getattr__(name: str):  # pragma: no cover - trivial lazy shim
    # Allow ``from xcur_gen import gui`` without importing PySide6 at package
    # import time.
    if name == "gui":
        from . import gui as _gui
        return _gui
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
