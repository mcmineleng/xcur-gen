"""Windows cursor package (.cur/.ani + inf) conversion via win2xcur.

win2xcur is an *optional* dependency: install with ``pip install xcur-gen[wincur]``.
Everything in this module is imported lazily so the core CLI/GUI work without it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

from .errors import CLEANUP_DIRS, die, register_cleanup_dir
from .progress import C_CYAN, C_GREEN, C_RESET, emit_json, eprint

INF_CANDIDATES = ("install.inf", "installer.inf", "inst.inf")
_WIN2XCUR_MOD = None
_WIN2XCUR_TRIED = False
_WIN2XCUR_THEME_ENV = "XCUR_GEN_WIN2XCUR_SCALE"
_WIN2XCUR_SHADOW_ENV = "XCUR_GEN_WIN2XCUR_SHADOW"
_META_FILES = {"index.theme", "cursor.theme", "README", "metadata.json"}


def _load_win2xcur():
    global _WIN2XCUR_MOD, _WIN2XCUR_TRIED
    if _WIN2XCUR_TRIED:
        return _WIN2XCUR_MOD
    _WIN2XCUR_TRIED = True
    try:
        import win2xcur  # noqa: F401
        _WIN2XCUR_MOD = win2xcur
    except Exception:
        _WIN2XCUR_MOD = None
    return _WIN2XCUR_MOD


def _require_win2xcur():
    mod = _load_win2xcur()
    if mod is None:
        die("需要 win2xcur 才能处理 --wincur，但未安装。"
            "请先安装：pip install xcur-gen[wincur]；不使用 --wincur 时基础功能不受影响。")
    return mod


def _extract_archive(arch, dest):
    p = Path(arch)
    if zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as zf:
            zf.extractall(dest)
        return True
    try:
        if tarfile.is_tarfile(p):
            with tarfile.open(p) as tf:
                try:
                    tf.extractall(dest, filter="data")
                except TypeError:
                    tf.extractall(dest)
            return True
    except Exception:
        pass
    return False


def prepare_wincur_input(wincur):
    wp = Path(wincur)
    if not wp.exists():
        die(f"--wincur 路径不存在: {wincur}")
    if wp.is_dir():
        return wp, False
    tmp = Path(tempfile.mkdtemp(prefix="wincur_"))
    register_cleanup_dir(tmp)
    if not _extract_archive(wp, tmp):
        die(f"无法解压 --wincur（需 zip 或 tar/tar.gz/tar.xz 等）: {wincur}")
    return tmp, True


def _wanted_inf(d):
    for name in INF_CANDIDATES:
        for cand in (d / name, d / name.upper(), d / name.lower()):
            if cand.is_file():
                return cand
    return None


def find_inf_dir(root):
    root = Path(root)
    hit = _wanted_inf(root)
    if hit:
        return hit.parent, hit
    entries = list(root.iterdir()) if root.is_dir() else []
    top_dirs = [e for e in entries if e.is_dir()]
    if len(top_dirs) == 1:
        sub = top_dirs[0]
        hit = _wanted_inf(sub)
        if hit:
            return sub, hit
        sub_sub = [e for e in sub.iterdir() if e.is_dir()]
        if len(sub_sub) > 1:
            die(f"inf 不在预期位置，且 {sub.name}/ 下存在多个子目录（嵌套层级不确定），已终止。")
        infs = list(sub.glob("*.inf")) + list(sub.glob("*.INF"))
        if len(infs) == 1:
            return sub, infs[0]
        if len(infs) > 1:
            die(f"{sub.name}/ 下找到多个 inf，无法确定用哪个：{[i.name for i in infs]}")
        die(f"在 {root} 及其唯一子目录 {sub.name}/ 中均未找到 install.inf/installer.inf/inst.inf 或任何 .inf")
    if len(top_dirs) > 1:
        die(f"{root} 下有 {len(top_dirs)} 个顶层子目录，无法确定光标所在目录；")
    infs = list(root.glob("*.inf")) + list(root.glob("*.INF"))
    if len(infs) == 1:
        return root, infs[0]
    if len(infs) > 1:
        die(f"{root} 下找到多个 inf，无法确定用哪个：{[i.name for i in infs]}")
    die(f"在 {root} 中未找到 install.inf/installer.inf/inst.inf，也没有任何 .inf 可兜底")


def _run_cli_main(mod_path, argv):
    import importlib
    try:
        m = importlib.import_module(mod_path)
    except Exception:
        return False
    fn = getattr(m, "main", None)
    if not callable(fn):
        return False
    old = list(__import__("sys").argv)
    try:
        import sys
        sys.argv = [mod_path.rsplit(".", 1)[-1]] + list(argv)
        fn()
        return True
    except SystemExit as e:
        return e.code in (0, None)
    except Exception:
        return False
    finally:
        import sys
        sys.argv = old


def _have_cli(cmd):
    return shutil.which(cmd) is not None


def _run_cli_bin(cmd, argv):
    try:
        r = subprocess.run([cmd] + list(argv), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=600)
        return r.returncode == 0
    except Exception:
        return False


def count_cursor_entries(d):
    d = Path(d)
    if not d.is_dir():
        return 0
    n = 0
    for p in d.rglob("*"):
        if p.is_symlink() or not p.is_file():
            continue
        if p.name in _META_FILES:
            continue
        n += 1
    return n


def _extra_args():
    argv = []
    scale = os.environ.get(_WIN2XCUR_THEME_ENV)
    if scale:
        argv += ["--scale", scale]
    if os.environ.get(_WIN2XCUR_SHADOW_ENV) in ("1", "true", "yes"):
        argv += ["-s"]
    return argv


def convert_via_win2xcurtheme(inf_path, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    argv = [str(inf_path), "-o", str(out_dir)] + _extra_args()
    ok = _run_cli_main("win2xcur.main.win2xcurtheme", argv)
    if not ok and _have_cli("win2xcurtheme"):
        ok = _run_cli_bin("win2xcurtheme", argv)
    return ok and count_cursor_entries(out_dir) > 0


def convert_via_win2xcur_files(inf_dir, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = [p for p in Path(inf_dir).iterdir()
             if p.is_file() and p.suffix.lower() in (".cur", ".ani")]
    if not files:
        return False
    argv = [str(p) for p in files] + ["-o", str(out_dir)] + _extra_args()
    ok = _run_cli_main("win2xcur.main.win2xcur", argv)
    if not ok and _have_cli("win2xcur"):
        ok = _run_cli_bin("win2xcur", argv)
    return ok and count_cursor_entries(out_dir) > 0


def write_index_theme(theme_dir, name):
    from pathlib import Path as _P
    cdir = _P(theme_dir) / "cursors"
    idx = _P(theme_dir) / "index.theme"
    if idx.is_file() and "[Icon Theme]" in idx.read_text(errors="ignore"):
        return
    has_default = (cdir / "default").exists() or any(cdir.glob("default*"))
    lines = ["[Icon Theme]", f"Name={name}",
             f"Comment={name} (converted from Windows cursors by win2xcur via xcur-gen)", ""]
    if not has_default:
        lines += ["Inherits=Adwaita", ""]
    lines.append("Hidden=true")
    idx.write_text("\n".join(lines), encoding="utf-8")


def convert_wincur_to_theme(wincur, theme_name):
    _require_win2xcur()
    root, _is_tmp = prepare_wincur_input(wincur)
    inf_dir, inf_path = find_inf_dir(root)
    emit_json({"event": "wincur_inf", "inf": str(inf_path), "dir": str(inf_dir)})
    eprint(f"{C_CYAN}wincur:{C_RESET} 使用 inf: {inf_path}")

    out_theme = Path(tempfile.mkdtemp(prefix="xcur_theme_"))
    register_cleanup_dir(out_theme)
    cursor_dir = out_theme / "cursors"
    cursor_dir.mkdir(parents=True, exist_ok=True)

    ok = convert_via_win2xcurtheme(inf_path, cursor_dir)
    method = "win2xcurtheme"
    if not ok:
        ok = convert_via_win2xcur_files(inf_dir, cursor_dir)
        method = "win2xcur(files)"

    n = count_cursor_entries(cursor_dir)
    if not ok or n <= 0:
        die("win2xcur 转换未产出任何光标文件。请确认 inf 与 .cur/.ani 源文件有效。")
    write_index_theme(out_theme, theme_name)
    emit_json({"event": "wincur_converted", "theme": theme_name,
               "cursor_count": n, "method": method, "dir": str(out_theme)})
    eprint(f"{C_GREEN}wincur:{C_RESET} 已用 {method} 转换 {n} 个光标 -> {cursor_dir}")

    final = out_theme.parent / f"xcur_named_{theme_name}" / theme_name
    if final.parent.exists():
        shutil.rmtree(final.parent, ignore_errors=True)
    final.mkdir(parents=True, exist_ok=True)
    shutil.copytree(out_theme, final, dirs_exist_ok=True)
    return final, theme_name


# ---- unpack a theme archive and locate the theme root ----

def _looks_like_theme_dir(d):
    d = Path(d)
    if not (d / "cursors").is_dir():
        return False
    try:
        return any((d / "cursors").iterdir())
    except OSError:
        return False


def _ar_magic(p):
    try:
        with open(p, "rb") as f:
            return f.read(8) == b"!<arch>\n"
    except OSError:
        return False


def _cpio_magic(p):
    try:
        with open(p, "rb") as f:
            return f.read(6) in (b"070701", b"070702", b"070707")
    except OSError:
        return False


def _sz_magic(p):
    try:
        with open(p, "rb") as f:
            return f.read(6) == b"7z" + bytes([0xBC, 0xAF, 0x27, 0x1C])
    except OSError:
        return False


def _ar_extract(arch, tmp):
    import struct as _su  # noqa: F401  (kept for parity)
    data = Path(arch).read_bytes()
    if data[:8] != b"!<arch>\n":
        raise ValueError("不是 ar 归档")
    off = 8
    long = b""
    while off + 60 <= len(data):
        h = data[off:off + 60]
        off += 60
        name = h[:16].decode("ascii", "ignore").strip()
        sz = int(h[48:58].decode("ascii", "strip") or 0)
        body = data[off:off + sz]
        off += sz
        if off % 2:
            off += 1
        if name.startswith("#1/"):
            nl = int(name[3:] or 0)
            long = body[:nl]
            body = body[nl:]
        elif name.startswith("/") or name.startswith("__.SYMDEF"):
            continue
        else:
            long = name.rstrip("/").encode()
        fn = long.rstrip(b"\x00").decode("utf-8", "replace")
        if fn in ("/", "//"):
            continue
        tp = Path(tmp) / fn
        tp.parent.mkdir(parents=True, exist_ok=True)
        tp.write_bytes(body)
        long = b""


def _unpack_native_archives(arch, tmp):
    arch = Path(arch)
    tmp = Path(tmp)
    suf = arch.name.lower()
    if suf.endswith(".ar") or _ar_magic(arch):
        try:
            _ar_extract(arch, tmp)
            return True
        except Exception:
            return False
    if suf.endswith(".cpio") or _cpio_magic(arch):
        if not shutil.which("cpio"):
            return False
        with arch.open("rb") as fi:
            r = subprocess.run(["cpio", "-id"], stdin=fi, cwd=str(tmp), capture_output=True)
        return r.returncode == 0
    if suf.endswith(".7z") or _sz_magic(arch):
        for cmd in (["7z", "x", "-y"], ["7za", "x", "-y"]):
            if shutil.which(cmd[0]):
                r = subprocess.run(cmd + [str(arch.resolve())], cwd=str(tmp), capture_output=True)
                if r.returncode == 0:
                    return True
        try:
            from py7zr import SevenZipFile
            SevenZipFile(arch).extractall(tmp)
            return True
        except Exception:
            return False
    return False


def theme_name_from_index(d):
    try:
        idx = Path(d) / "index.theme"
        if idx.is_file():
            for line in idx.read_text(errors="ignore").splitlines():
                t = line.strip()
                if t.lower().startswith("name="):
                    v = t.split("=", 1)[1].strip()
                    if v:
                        return v
    except OSError:
        pass
    return None


def unpack_and_locate_theme(archive):
    from .core import ARCHIVE_SUFFIXES
    arch = Path(archive)
    if not arch.exists():
        die(f"归档不存在: {archive}")
    tmp = Path(tempfile.mkdtemp(prefix="xcur_inst_"))
    register_cleanup_dir(tmp)
    if zipfile.is_zipfile(arch):
        with zipfile.ZipFile(arch) as zf:
            zf.extractall(tmp)
    else:
        try:
            with tarfile.open(arch) as tf:
                try:
                    tf.extractall(tmp, filter="data")
                except TypeError:
                    tf.extractall(tmp)
        except Exception as e:
            if not _unpack_native_archives(arch, tmp):
                die(f"无法解压归档（需 tar.gz/tgz/tar.xz/tar.bz2/tar/zip/ar/cpio/7z）: {archive} ({e})")

    if _looks_like_theme_dir(tmp):
        name = arch.name
        for suf in ARCHIVE_SUFFIXES:
            if name.lower().endswith(suf):
                name = name[: -len(suf)]
                break
        name = theme_name_from_index(tmp) or name or "cursor-theme"
        final = tmp / name
        shutil.copytree(tmp, final, dirs_exist_ok=True, ignore=shutil.ignore_patterns(name))
        return final, name

    cand = []
    for root, dirs, _files in os.walk(tmp):
        if "cursors" in dirs and _looks_like_theme_dir(Path(root)):
            cand.append(Path(root))
    if not cand:
        die(f"归档内未找到任何含 cursors/ 的主题目录: {archive}")
    if len(cand) > 1:
        top_dirs = [p for p in tmp.iterdir() if p.is_dir()]
        if len(top_dirs) == 1 and (top_dirs[0] / "cursors").is_dir():
            theme_root = top_dirs[0]
        else:
            names = ", ".join(str(c.relative_to(tmp)) for c in cand)
            die(f"归档内含多个主题目录，无法确定装哪个：{names}")
    else:
        theme_root = cand[0]

    name = theme_root.name
    if name == "cursors":
        name = theme_name_from_index(theme_root) or theme_name_from_index(theme_root.parent) or name
    if name in ("cursors",) or name.startswith(("xcur_inst_", "xcur_fd", "xcur_")):
        name = arch.name
        for suf in ARCHIVE_SUFFIXES:
            if name.lower().endswith(suf):
                name = name[: -len(suf)]
                break
        if name.startswith(("xcur_fd", "xcur_inst_")) or not name:
            name = ""
            for cand_idx in (theme_root / "index.theme", theme_root.parent / "index.theme"):
                if cand_idx.is_file():
                    for line in cand_idx.read_text(errors="ignore").splitlines():
                        s = line.strip()
                        if s.lower().startswith("name="):
                            name = s.split("=", 1)[1].strip()
                            break
                    if name:
                        break
            if not name:
                name = theme_name_from_index(theme_root) or "cursor-theme"
    idx = theme_root / "index.theme"
    if not (idx.is_file() and "[Icon Theme]" in idx.read_text(errors="ignore")):
        lines = ["[Icon Theme]", f"Name={name}",
                 f"Comment={name} (installed from archive by xcur-gen)", "",
                 "Inherits=Adwaita", "", "Hidden=true"]
        idx.write_text("\n".join(lines), encoding="utf-8")
    emit_json({"event": "archive_theme", "archive": str(archive),
               "theme": name, "dir": str(theme_root)})
    return theme_root, name
