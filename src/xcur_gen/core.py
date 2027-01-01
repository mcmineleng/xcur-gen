"""Core logic: generate self-contained installers, install themes, package
themes. Pure standard library. This is the API the CLI and the GUI both call
into (no subprocess / ``--json`` spawning required)."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from . import archive_formats as AF
from . import native_ar as NA
from . import errors as _err
from .errors import CLEANUP_DIRS, cleanup_all, die, register_cleanup_dir
from .meta import (is_meta_name, open_output_fd, parse_output_meta,
                   resolve_input_meta)
from .progress import (C_CYAN, C_DIM, C_GREEN, C_MAGENTA, C_RED, C_RESET,
                       C_YELLOW, Progress, emit_json, eprint,
                       quote_name, tty_interactive)

MARKER = "XCUR_PAYLOAD_BELOW"
SYSTEM_ICONS_DIR = "/usr/local/share/icons"

ARCHIVE_SUFFIXES = (".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz",
                    ".txz", ".tar.zst", ".tzst", ".tar", ".zip",
                    ".ar", ".cpio", ".7z")

# Platform detection
PLATFORM = platform.system()
IS_LINUX = PLATFORM == "Linux"
IS_WINDOWS = PLATFORM == "Windows"
IS_UNIX_NONLINUX = (not IS_LINUX) and (not IS_WINDOWS)

STUB_SYNTAX_OK = False

# The bash installer stub (kept verbatim from the original tool).
STUB_TEMPLATE = r'''#!/bin/bash
# 由 xcur-gen 生成，请勿手工编辑
THEME_NAME="__XCUR_THEME_NAME__"
LAYOUT="__XCUR_LAYOUT__"
EXPECT_SHA256="__XCUR_SHA256__"
MARKER="__XCUR_MARKER__"
COMP="__XCUR_COMP__"
PAYLOAD_FMT="__XCUR_PAYLOAD_FMT__"
PAYLOAD_SUFFIX="__XCUR_PAYLOAD_SUFFIX__"
UNTAR_FLAG="__XCUR_UNTAR_FLAG__"
UNTAR_EXT="__XCUR_UNTAR_EXT__"
SYS_DIR="__XCUR_SYS_DIR__"
PLATFORM=$(uname -s 2>/dev/null || echo Unknown)
SKIP=0
INSTALL_PATH=""
OUT_ARCHIVE=""
SYSTEM_INSTALL=0
FORCE_INSTALL=0
while [ $# -gt 0 ]; do
    a="$1"; shift
    case "$a" in
        --skip) SKIP=1 ;;
        --system-install) SYSTEM_INSTALL=1 ;;
        --force-install) FORCE_INSTALL=1 ;;
        --force-install=*) FORCE_INSTALL="${a#--force-install=}" ;;
        --install-path) INSTALL_PATH="${1:-}" ;;
        --install-path=*) INSTALL_PATH="${a#--install-path=}" ;;
        --out-archive) OUT_ARCHIVE="${1:-}" ;;
        --out-archive=*) OUT_ARCHIVE="${a#--out-archive=}" ;;
        -h|--help) echo "用法: $0 [--skip] [--system-install] [--install-path DIR] [--force-install] [--out-archive FILE]"; exit 0 ;;
    esac
done
die() { echo "xcur-install: $*" >&2; exit 1; }
if [ "$PLATFORM" != "Linux" ]; then
    if [ "$FORCE_INSTALL" != "1" ] || [ -z "$INSTALL_PATH" ]; then
        die "当前系统为 $PLATFORM（非 Linux）；安装需同时指定 --force-install --install-path DIR"
    fi
fi
have() { command -v "$1" >/dev/null 2>&1; }
LINE=$(awk '/^XCUR_EXIT_BARRIER=/ {n=NR} END {print n+0}' "$0")
[ -n "$LINE" ] && [ "$LINE" != "0" ] || die "找不到 payload 屏障，脚本已损坏"
OFFSET=$(head -n "$LINE" "$0" | wc -c | awk '{print $1}')
TMP=$(mktemp -d) || die "无法创建临时目录"
trap 'rm -rf "$TMP"' EXIT
PAYLOAD="$TMP/payload"
tail -c +"$((OFFSET + 1))" "$0" > "$PAYLOAD"
if [ -n "$OUT_ARCHIVE" ]; then
    case "$OUT_ARCHIVE" in
        @*) die "--out-archive 不支持 @元名，请给物理路径" ;;
        /*) OOA="$OUT_ARCHIVE" ;;
        *)  OOA="$PWD/$OUT_ARCHIVE" ;;
    esac
    mkdir -p "$(dirname "$OOA")" || die "无法创建输出目录: $(dirname "$OOA")"
    cp "$PAYLOAD" "$OOA" || die "写出归档失败: $OOA"
    printf '已导出归档: %q\n' "$OOA"
    printf '  (内嵌格式: %s)\n' "$PAYLOAD_FMT"
    exit 0
fi
if [ "$SKIP" != "1" ]; then
    if have sha256sum; then ACTUAL=$(sha256sum "$PAYLOAD" | awk '{print $1}')
    elif have shasum; then ACTUAL=$(shasum -a 256 "$PAYLOAD" | awk '{print $1}')
    else die "找不到 sha256sum/shasum；坚持安装用 --skip"; fi
    [ "$ACTUAL" = "$EXPECT_SHA256" ] || die "校验和不匹配（期望 $EXPECT_SHA256，实际 $ACTUAL）"
else
    echo "警告：--skip 已跳过校验和检查"
fi
mkdir -p "$TMP/x"
case "$PAYLOAD_FMT" in
    tar)
        have tar || die "需要 tar"
        if [ -n "$UNTAR_FLAG" ]; then tar -x"$UNTAR_FLAG" -f "$PAYLOAD" -C "$TMP/x" || \
            die "解压 tar（flag $UNTAR_FLAG）失败；当前 tar 可能不支持该压缩格式"
        else tar -xf "$PAYLOAD" -C "$TMP/x" || die "解压 tar 失败"; fi ;;
    ext)
        case "$UNTAR_EXT" in
            unzip) have unzip || die "需要 unzip"; unzip -q "$PAYLOAD" -d "$TMP/x" || die "unzip 解压失败" ;;
            7z)    have 7z || have 7za || die "需要 7z"; command -v 7z >/dev/null 2>&1 && 7z x -y -o"$TMP/x" "$PAYLOAD" >/dev/null || 7za x -y -o"$TMP/x" "$PAYLOAD" >/dev/null || die "7z 解压失败" ;;
            cpio)  have cpio || die "需要 cpio"; (cd "$TMP/x" && cpio -id < "$PAYLOAD") || die "cpio 解压失败" ;;
            ar)    have ar || die "需要 ar"; (cd "$TMP/x" && ar x "$PAYLOAD") || die "ar 解包失败" ;;
            *)     die "不支持的 payload 格式: $PAYLOAD_FMT" ;;
        esac ;;
    *) die "不支持的 payload 格式: $PAYLOAD_FMT" ;;
esac
SRC="$TMP/x/$THEME_NAME"
[ -d "$SRC/cursors" ] || die "解压后未找到 $THEME_NAME/cursors，包内容异常"
if [ -n "$INSTALL_PATH" ]; then
    DEST="$INSTALL_PATH/$THEME_NAME"
elif [ "$SYSTEM_INSTALL" = "1" ]; then
    DEST="$SYS_DIR/$THEME_NAME"
elif [ "$LAYOUT" = "bare" ]; then
    DEST="$HOME/.icons/$THEME_NAME"
else
    DEST="$HOME/.local/share/icons/$THEME_NAME"
fi
DEST_PARENT=$(dirname "$DEST")
if [ ! -d "$DEST_PARENT" ] || [ ! -w "$DEST_PARENT" ]; then
    if [ "$SYSTEM_INSTALL" = "1" ] || [ -n "$INSTALL_PATH" ]; then
        echo "xcur-install: 无权限写入 $DEST_PARENT（需要 root 或目录写权限）" >&2
        if command -v sudo >/dev/null 2>&1; then
            printf '可尝试: sudo %s --system-install\n' "$0" >&2
            printf '  或  : sudo %s --install-path %q\n' "$0" "$INSTALL_PATH" >&2
        else
            printf '请用 root 重试，或对目录授权后重试: %s\n' "$DEST_PARENT" >&2
        fi
        exit 13
    fi
fi
mkdir -p "$DEST" 2>/dev/null || { echo "xcur-install: 创建 $DEST 失败（权限？）" >&2; exit 13; }
cp -r "$SRC/." "$DEST/" || die "复制到 $DEST 失败"
printf '已安装: %q\n' "$DEST"
exit 0
'''


# ---------------------------------------------------------------------------
# Validation / hashing / scanning
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_theme(d: Path) -> None:
    d = Path(d)
    if not d.is_dir():
        die(f"不是目录: {d}")
    if not (d / "cursors").is_dir():
        die(f"缺少 cursors/: {d}")
    if not any((d / "cursors").iterdir()):
        die("cursors/ 为空")
    idx = d / "index.theme"
    if not idx.is_file() or "[Icon Theme]" not in idx.read_text(errors="ignore"):
        die("index.theme 缺失或格式错误")


def _scan_total_bytes(src: Path) -> int:
    total = 0
    stack = [src]
    while stack:
        p = stack.pop()
        try:
            with os.scandir(p) as it:
                for e in it:
                    if e.is_file(follow_symlinks=False):
                        try:
                            total += e.stat().st_size
                        except OSError:
                            pass
                    elif e.is_dir(follow_symlinks=False):
                        stack.append(Path(e.path))
        except OSError:
            pass
    return total


def _top_level_name(member_name: str) -> str:
    parts = member_name.replace("\\", "/").split("/")
    return parts[0] if parts and parts[0] else ""


# ---------------------------------------------------------------------------
# Archive writers with progress
# ---------------------------------------------------------------------------
def _is_interrupted():
    from . import errors as _err
    return _err.INTERRUPTED


def stream_archive(src, out, key, level, p):
    """Pack directory *src* (top-level dir = src.name) into *out* as format
    *key*. Returns the format key actually used."""
    src = Path(src)
    out = Path(out)
    total = _scan_total_bytes(src)
    p.set_total(total)
    mode = AF.tar_mode(key)
    if mode:
        kw = AF.level_kwargs(key, level)
        with tarfile.open(out, mode, **kw) as tf:
            stack = [src]
            while stack:
                if _is_interrupted():
                    return key
                path = stack.pop()
                rel = path.relative_to(src.parent)
                p.touch(str(rel))
                if path.is_symlink() or path.is_dir():
                    tf.addfile(tf.gettarinfo(path, arcname=rel))
                    if path.is_dir():
                        with os.scandir(path) as it:
                            for e in it:
                                stack.append(Path(e.path))
                else:
                    sz = path.stat().st_size
                    p.discovered(str(rel), sz)
                    with path.open("rb") as f:
                        tf.addfile(tf.gettarinfo(path, arcname=rel), f)
                    p.completed(str(rel), sz)
        return key
    if key == "zip":
        kw = AF.level_kwargs(key, level)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, **kw) as zf:
            stack = [src]
            while stack:
                if _is_interrupted():
                    return key
                path = stack.pop()
                rel = path.relative_to(src.parent)
                p.touch(str(rel))
                if path.is_symlink():
                    zi = zipfile.ZipInfo(str(rel))
                    zi.create_system = 3
                    zi.external_attr = (stat.S_IFLNK | 0o777) << 16
                    zf.writestr(zi, os.readlink(path))
                    continue
                if path.is_dir():
                    zi = zipfile.ZipInfo(str(rel) + "/")
                    zf.writestr(zi, "")
                    with os.scandir(path) as it:
                        for e in it:
                            stack.append(Path(e.path))
                else:
                    sz = path.stat().st_size
                    p.discovered(str(rel), sz)
                    zf.write(path, str(rel))
                    p.completed(str(rel), sz)
        return key
    if key in ("ar", "cpio", "7z"):
        if key == "ar":
            NA.write_ar(src, out, progress=lambda n, z: (p.touch(n), p.completed(n, z)))
        elif key == "cpio":
            NA.write_cpio(src, out, progress=lambda n, z: (p.touch(n), p.completed(n, z)))
        else:
            NA.write_7z(src, out, level=level,
                        progress=lambda n, z: (p.touch(n), p.completed(n, z)))
        return key
    raise UnsupportedFormat(key)


class UnsupportedFormat(Exception):
    pass


def stream_accepts(key: str) -> bool:
    i = AF.STUB_FORMATS.get(key, {})
    if i.get("kind") == "tar":
        return bool(AF.tar_mode(key))
    if key in ("zip", "ar", "cpio"):
        return True
    if key == "7z":
        return NA.have_7z_writer() is not None
    return False


def stub_kind(pfmt: str) -> str:
    info = AF.STUB_FORMATS.get(pfmt)
    if info and info.get("kind") == "tar" and AF.tar_mode(pfmt):
        return "tar"
    return "ext"


# ---------------------------------------------------------------------------
# Stub building / self-check
# ---------------------------------------------------------------------------
def build_stub(name, layout, comp, sha, sys_dir="", pfmt="tar.gz",
               force_install=False, platform_guard=True):
    import re as _re
    s = STUB_TEMPLATE
    pfmt_disp = stub_kind(pfmt)
    _i = AF.STUB_FORMATS.get(pfmt, AF.STUB_FORMATS[AF.STUB_DEFAULT])
    untar_flag, untar_ext = (_i["flag"], "") if _i.get("kind") == "tar" else ("", _i.get("cmd", ""))
    s = s.replace('MARKER="XCUR_PAYLOAD_BELOW"', 'MARKER_LITERAL=XCUR_PAYLOAD_BELOW')
    if not platform_guard:
        s = _re.sub(r"GUARD_BEGIN.*?GUARD_END", ":", s, flags=_re.S)
    for k, v in [("__XCUR_THEME_NAME__", name), ("__XCUR_LAYOUT__", layout),
                 ("__XCUR_SHA256__", sha), ("__XCUR_MARKER__", MARKER),
                 ("__XCUR_COMP__", str(comp)), ("__XCUR_SYS_DIR__", sys_dir or "/usr/local/share/icons"),
                 ("__XCUR_PAYLOAD_FMT__", pfmt_disp),
                 ("__XCUR_FORCE_INSTALL__", "1" if force_install else "0"),
                 ("__XCUR_UNTAR_FLAG__", untar_flag), ("__XCUR_UNTAR_EXT__", untar_ext)]:
        s = s.replace(k, v)
    return s.encode("utf-8")


def payload_offset(out: Path):
    raw = Path(out).read_bytes()
    lines = raw.splitlines(True)
    hits = [i for i, l in enumerate(lines)
            if l.rstrip(b"\r\n").startswith(b"XCUR_EXIT_BARRIER=")]
    if not hits:
        return None
    k = hits[-1]
    return sum(len(lines[t]) for t in range(k + 1))


def self_check(out, sha, comp, pfmt="tar.gz"):
    out = Path(out)
    off = payload_offset(out)
    if off is None:
        die("自检失败：找不到 payload 标记行")
    tmp = out.with_suffix(".selftest")
    try:
        with out.open("rb") as fi, tmp.open("wb") as fo:
            fi.seek(off)
            shutil.copyfileobj(fi, fo)
        if sha256_file(tmp) != sha:
            die(f"自检失败：payload sha256 不一致（偏移 {off}）")
        if AF.tar_mode(pfmt):
            with tarfile.open(tmp, "r:*"):
                pass
        elif pfmt == "zip":
            with zipfile.ZipFile(tmp):
                pass
        elif pfmt in ("ar", "cpio", "7z"):
            if tmp.stat().st_size < 8:
                die(f"自检失败：{pfmt} payload 过小")
    finally:
        tmp.unlink(missing_ok=True)
    return off


# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
def _sudo_cmd_prompt(argv_preview):
    if shutil.which("sudo"):
        return "sudo " + " ".join(shlex_quote(p) for p in argv_preview)
    return None


def shlex_quote(s):
    import shlex
    return shlex.quote(s)


def resolve_dest(src, layout, install_path, system_install, sys_dir):
    name = Path(src).name
    if install_path:
        return Path(install_path) / name
    if system_install:
        return Path(sys_dir) / name
    if layout == "bare":
        return Path.home() / ".icons" / name
    return Path.home() / ".local/share/icons" / name


def check_writable(dest, system_install, install_path, argv_preview):
    parent = Path(dest).parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except (PermissionError, OSError):
        pass
    try:
        writable = parent.exists() and os.access(parent, os.W_OK)
    except OSError:
        writable = False
    if writable:
        return
    eprint(f"{C_RED}xcur-gen:{C_RESET} 无权限写入 {parent}（需要 root 或目录写权限）")
    if system_install or install_path:
        sc = _sudo_cmd_prompt(argv_preview)
        if sc:
            eprint(f"  {C_DIM}可尝试:{C_RESET} {C_CYAN}{sc}{C_RESET}")
        else:
            eprint(f"  {C_DIM}请用 root 重试，或对目录授权后重试:{C_RESET} {parent}")
    else:
        eprint(f"  {C_DIM}提示:{C_RESET} 可改用 --system-install 或 --install-path DIR（需相应权限）")
    sys.exit(13)


def copy_tree_report(src, dest, p):
    src = Path(src)
    dest = Path(dest)
    files = []
    total = 0
    for root, _dirs, names in os.walk(src):
        for n in names:
            fp = Path(root) / n
            if fp.is_symlink():
                files.append(fp)
                continue
            try:
                total += fp.stat().st_size
                files.append(fp)
            except OSError:
                files.append(fp)
    p.set_total(total)
    for fp in files:
        if _is_interrupted():
            return
        rel = fp.relative_to(src)
        target = dest / rel
        p.touch(str(rel))
        target.parent.mkdir(parents=True, exist_ok=True)
        if fp.is_symlink():
            if target.exists() or target.is_symlink():
                target.unlink()
            os.symlink(os.readlink(fp), target)
            p.completed(str(rel), 0)
            continue
        shutil.copy2(fp, target)
        try:
            sz = fp.stat().st_size
        except OSError:
            sz = 0
        p.completed(str(rel), sz)
    try:
        shutil.copystat(src, dest)
    except (OSError, PermissionError):
        # 沙盒/特殊文件系统上 utime/chmod 可能失败，不影响安装结果
        pass


def check_platform_install(install_path, system_install, force_install):
    if IS_LINUX:
        return install_path
    need = []
    if not force_install:
        need.append("--force-install")
    if not install_path:
        need.append("--install-path DIR")
    if need:
        if IS_WINDOWS:
            hint = ("Windows 上安装必须同时指定: "
                    "--install --force-install --install-path=C:/路径")
        else:
            hint = (f"当前系统为 {PLATFORM}（非 Linux）；非 Linux Unix 上安装需同时指定: "
                    "--force-install --install-path DIR")
        emit_json({"event": "error", "message": hint, "platform": PLATFORM})
        eprint(f"{C_RED}xcur-gen:{C_RESET} {hint}")
        sys.exit(13)
    return install_path


def python_install(src, layout, install_path, system_install, sys_dir, argv_preview,
                   force_install=False):
    from . import errors as _err
    check_platform_install(install_path, system_install, force_install)
    if _is_archive(src):
        from .wincur import unpack_and_locate_theme
        src, _name = unpack_and_locate_theme(src)
    validate_theme(src)
    dest = resolve_dest(src, layout, install_path, system_install, sys_dir)
    check_writable(dest, system_install, install_path, argv_preview)
    p = Progress(tty_interactive())
    _err.PROGRESS = p
    try:
        if Path(dest).exists():
            shutil.rmtree(dest)
        Path(dest).mkdir(parents=True, exist_ok=True)
        copy_tree_report(src, dest, p)
        p.finish()
    finally:
        _err.PROGRESS = None
    if _err.INTERRUPTED:
        shutil.rmtree(dest, ignore_errors=True)
        return 130
    emit_json({"event": "installed", "theme": Path(src).name, "dest": str(dest),
               "system_install": bool(system_install),
               "install_path": install_path})
    eprint(f"{C_GREEN}已安装:{C_RESET} {dest}")
    scope = "所有用户" if (system_install or install_path) else "当前用户"
    eprint(f"  {C_DIM}作用范围:{C_RESET} {scope}")
    return 0


# ---------------------------------------------------------------------------
# Package
# ---------------------------------------------------------------------------
def _is_archive(p) -> bool:
    s = str(p).lower()
    if any(s.endswith(suf) for suf in ARCHIVE_SUFFIXES):
        return True
    try:
        with open(p, "rb") as f:
            head = f.read(512)
        if len(head) >= 4 and head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
            return True
        if len(head) >= 262 and head[257:262] == b"ustar":
            return True
        if len(head) >= 6 and head[:6] == b"7z" + bytes([0xBC, 0xAF, 0x27, 0x1C]):
            return True
        if len(head) >= 8 and head[:7] == b"!<arch>\n":
            return True
        if len(head) >= 6 and head[:6] in (b"070701", b"070702", b"070707"):
            return True
        if len(head) >= 2 and head[:2] not in (b"PK",):
            try:
                with tarfile.open(p, "r:*"):
                    return True
            except Exception:
                pass
    except OSError:
        pass
    return False


def _write_out_archive(src_file, spec):
    if is_meta_name(spec):
        kind, val = parse_output_meta(spec)
        if kind != "fd":
            die(f"--out-archive 的元名 {spec} 不是单文件输出（需 @stdout/@stderr/@fd:N）")
        fp, mc, disp = open_output_fd("fd", val, None)
        try:
            fp.write(Path(src_file).read_bytes())
            fp.flush()
        finally:
            if mc:
                fp.close()
        return disp
    t = Path(spec)
    t.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(src_file), t)
    return str(t)


def package_theme(src, package_dir, comp=True, out_opt=None, pfmt=None, level=None):
    src = Path(src).resolve()
    validate_theme(src)
    name = src.name
    if pfmt:
        key, info = AF.pick_format(pfmt)
        if not key:
            die(info)
        is_tar = (info.get("kind") == "tar")
        if not (info.get("writable") if is_tar else info.get("ok")):
            die(f"系统不支持格式 {pfmt}（缺少对应工具/模块）")
        if not is_tar and not stream_accepts(key):
            die(f"--package 暂不支持 {pfmt}（Python 无法直接写该格式；可用 tar/zip）")
        suffix = info.get("suffix") or AF.suffix_of(key)
    else:
        key = "tar.gz" if comp else "tar"
        suffix = ".tar.gz" if comp else ".tar"

    if is_meta_name(out_opt):
        out_kind, out_val = parse_output_meta(out_opt)
        out = None
    else:
        out_kind = "path"
        out_val = None
        if out_opt:
            cand = Path(out_opt)
            looks_dir = cand.is_dir() or str(out_opt).endswith(("/", "\\"))
            if looks_dir:
                cand.mkdir(parents=True, exist_ok=True)
                out = cand / f"{name}{suffix}"
            else:
                cand.parent.mkdir(parents=True, exist_ok=True)
                out = cand
        else:
            pdir = Path(package_dir).resolve()
            pdir.mkdir(parents=True, exist_ok=True)
            out = pdir / f"{name}{suffix}"

    p = Progress(tty_interactive())
    _err.PROGRESS = p
    total = _scan_total_bytes(src)
    p.set_total(total)
    _tmp_pack = None
    if out_kind == "fd":
        _tmp_pack = Path(tempfile.mkdtemp(prefix="xcur_pack_"))
        register_cleanup_dir(_tmp_pack)
        real = _tmp_pack / f"{name}{suffix}"
    else:
        real = out
    try:
        try:
            stream_archive(src, real, key, level, p)
        except UnsupportedFormat as e:
            die(f"打包格式不支持: {e}")
        p.finish()
    finally:
        _err.PROGRESS = None
    if _is_interrupted():
        Path(real).unlink(missing_ok=True)
        return 130
    try:
        if AF.tar_mode(key):
            with tarfile.open(real, "r:*") as tf:
                tops = {_top_level_name(m.name) for m in tf.getmembers()}
                tops = {t for t in tops if t}
                if len(tops) != 1 or name not in tops:
                    die(f"打包自检失败：顶层目录应为唯一 {name}，实际 {tops}")
        elif key == "zip":
            with zipfile.ZipFile(real) as zf:
                tops = {_top_level_name(n) for n in zf.namelist()}
                tops = {t for t in tops if t}
                if len(tops) != 1 or name not in tops:
                    die(f"打包自检失败：顶层目录应为唯一 {name}，实际 {tops}")
    except (tarfile.TarError, OSError, zipfile.BadZipFile) as e:
        die(f"打包自检失败：无法读取归档 {real} ({e})")
    size = Path(real).stat().st_size
    if out_kind == "fd":
        with Path(real).open("rb") as fi:
            fp, must_close, disp = open_output_fd("fd", out_val, None)
            try:
                shutil.copyfileobj(fi, fp)
                fp.flush()
            finally:
                if must_close:
                    fp.close()
        display = disp
    else:
        display = str(real)
    emit_json({"event": "package", "output": display, "theme": name,
               "compressed": bool(comp), "format": key, "size": size,
               "top_level": name, "selfcheck": "ok",
               "stub_syntax": "ok" if STUB_SYNTAX_OK else "skipped"})
    eprint(f"{C_GREEN}已打包:{C_RESET} {display}")
    eprint(f"  {C_DIM}主题名:{C_RESET} {name}")
    eprint(f"  {C_DIM}格式  :{C_RESET} {key}")
    eprint(f"  {C_DIM}大小  :{C_RESET} {size} bytes")
    eprint(f"  {C_DIM}自检  :{C_RESET} {C_GREEN}通过{C_RESET}")
    return 0


# ---------------------------------------------------------------------------
# Generate installer
# ---------------------------------------------------------------------------
def generate(src, out, layout, comp, sys_dir, pfmt="tar.gz", level=None,
             force_install=False):
    validate_theme(src)
    out_kind, out_val = ("path", out) if isinstance(out, Path) else (out[0], out[1])
    tmp = Path(tempfile.mkdtemp())
    register_cleanup_dir(tmp)
    payload = tmp / "payload"
    p = Progress(tty_interactive())
    _err.PROGRESS = p
    used_fmt = stream_archive(src, payload, pfmt, level, p)
    p.finish()
    if _is_interrupted():
        return 130
    sha = sha256_file(payload)
    if out_kind == "path":
        real = out_val
        Path(real).parent.mkdir(parents=True, exist_ok=True)
    else:
        real = tmp / "installer.sh"
    Path(real).write_bytes(build_stub(Path(src).name, layout, comp, sha, sys_dir,
                                      force_install=force_install, pfmt=used_fmt))
    with Path(real).open("ab") as f:
        f.write(MARKER.encode() + b"\n")
        f.write(b"XCUR_EXIT_BARRIER=1; exit 0  # payload-barrier\n")
        with payload.open("rb") as pf:
            shutil.copyfileobj(pf, f)
    Path(real).chmod(0o755)
    off = self_check(real, sha, bool(comp), pfmt=used_fmt)
    global STUB_SYNTAX_OK
    if shutil.which("bash"):
        try:
            hdr = Path(real).read_bytes()[:off].decode("utf-8", "replace")
            snip = Path(real).with_suffix(".stubcheck.sh")
            snip.write_bytes(hdr.encode("utf-8"))
            r = subprocess.run(["bash", "-n", str(snip)], capture_output=True, text=True)
            snip.unlink(missing_ok=True)
            if r.returncode != 0:
                eprint(f"{C_YELLOW}警告:{C_RESET} stub 正文 bash -n 有问题: "
                       f"{(r.stderr or '').strip().splitlines()[:1]}")
            else:
                STUB_SYNTAX_OK = True
        except Exception:
            pass
    size = Path(real).stat().st_size
    if out_kind == "fd":
        with Path(real).open("rb") as fi:
            fp, must_close, disp = open_output_fd("fd", out_val, None)
            try:
                shutil.copyfileobj(fi, fp)
                fp.flush()
            finally:
                if must_close:
                    fp.close()
        display = disp
    else:
        display = str(real)
    _err.PROGRESS = None
    emit_json({"event": "result", "output": display, "theme": Path(src).name,
               "layout": layout, "compressed": bool(comp),
               "payload_format": used_fmt, "sha256": sha, "size": size,
               "offset": off, "selfcheck": "ok",
               "stub_syntax": "ok" if STUB_SYNTAX_OK else "skipped",
               "sys_dir": sys_dir})
    eprint(f"{C_GREEN}已生成:{C_RESET} {display}")
    eprint(f"  {C_DIM}主题名:{C_RESET} {Path(src).name}")
    eprint(f"  {C_DIM}SHA256:{C_RESET} {C_CYAN}{sha}{C_RESET}")
    eprint(f"  {C_DIM}大小  :{C_RESET} {size} bytes")
    return 0


__all__ = [
    "MARKER", "SYSTEM_ICONS_DIR", "ARCHIVE_SUFFIXES", "STUB_TEMPLATE",
    "PLATFORM", "IS_LINUX", "IS_WINDOWS", "IS_UNIX_NONLINUX",
    "sha256_file", "validate_theme", "stream_archive", "stream_accepts",
    "UnsupportedFormat", "build_stub", "payload_offset", "self_check",
    "resolve_dest", "check_writable", "copy_tree_report",
    "check_platform_install", "python_install", "package_theme", "generate",
    "_is_archive", "_write_out_archive",
]
