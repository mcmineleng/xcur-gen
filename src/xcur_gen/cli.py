"""Command-line entry point (``xcur-gen`` / ``python -m xcur_gen``)."""
from __future__ import annotations

import sys
from pathlib import Path

from . import archive_formats as AF
from .core import (SYSTEM_ICONS_DIR, UnsupportedFormat, generate,
                   is_meta_name, package_theme, parse_output_meta,
                   python_install, resolve_input_meta, _write_out_archive)
from .errors import INTERRUPTED, install_signal_handlers
from .progress import C_RESET, C_YELLOW, eprint

__all__ = ["main", "run"]


def _build_parser():
    import argparse
    ap = argparse.ArgumentParser(
        prog="xcur-gen",
        description="生成自包含 xcur 光标主题安装脚本 / 直接安装 / 打包主题",
        add_help=False)
    ap.add_argument("src", nargs="?")
    ap.add_argument("-o", "--output")
    ap.add_argument("--layout", choices=["bare", "local"], default="local")
    ap.add_argument("--no-comp", action="store_true", help="等价 --archive tar（旧参数）")
    ap.add_argument("--archive", metavar="FMT",
                    help="归档/压缩格式，默认 tar.gz")
    ap.add_argument("--level", metavar="0-9", type=int, help="压缩级别 0~9")
    ap.add_argument("--json", action="store_true", help="stdout 每行一个 JSON 事件")
    ap.add_argument("--force-log", action="store_true", help="配合 --json 保留人读输出")
    ap.add_argument("--install-mode", action="store_true")
    ap.add_argument("--install", metavar="THEME_DIR_OR_ARCHIVE")
    ap.add_argument("--install-path", metavar="DIR")
    ap.add_argument("--system-install", action="store_true")
    ap.add_argument("--force-install", action="store_true")
    ap.add_argument("--sys-dir", default=SYSTEM_ICONS_DIR)
    ap.add_argument("--wincur", metavar="PATH")
    ap.add_argument("--name", metavar="THEME_NAME")
    ap.add_argument("--package", action="store_true")
    ap.add_argument("--package-dir", metavar="DIR", default=".")
    ap.add_argument("--out-archive", metavar="FILE")
    ap.add_argument("-h", "--help", action="store_true")
    return ap


USAGE = """\
用法:
  生成安装器: xcur-gen <主题目录> -o <输出脚本> [选项]
               --layout bare|local  --no-comp  --sys-dir DIR
               --install-path DIR   --system-install
  直接安装  : xcur-gen --install <主题目录|归档> [--install-path DIR | --system-install]
  Win光标转 : xcur-gen --wincur <zip/tar/目录> [--name 主题名] \\
                        (--install-mode | --install-path DIR | --system-install | -o 脚本 | --package)
  打主题包  : xcur-gen <主题目录> --package [-o 输出.tar.gz]
  图形界面  : xcur-gen --gui (需 pip install xcur-gen[gui])
  @元名     : 输入支持 @fd:N @stdin @http(s):// ; 单文件输出支持 @stdout @stderr @fd:N"""


def run(argv=None):
    """程序化入口，返回退出码（不调用 sys.exit）。"""
    from .progress import set_output_flags
    from . import errors as _err
    _err.reset_state()
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = _build_parser()
    a = ap.parse_args(argv)

    set_output_flags(a.json, a.force_log)
    if a.level is not None and not (0 <= a.level <= 9):
        eprint("xcur-gen: --level 需在 0~9")
        return 2
    level = a.level

    if a.archive:
        k, info = AF.pick_format(a.archive)
        if not k:
            eprint(f"xcur-gen: {info}")
            return 2
        if not AF.stream_accepts(k):
            eprint(f"xcur-gen: Python 暂不能写出格式 {a.archive}")
            return 2
        pfmt = k
        if not AF.cli_ok(k):
            eprint(f"{C_YELLOW}警告:{C_RESET} 生成的脚本在缺 "
                   f"{info.get('cmd') or '--' + info.get('flag', '')} 的机器上无法解开 {k}")
    elif a.no_comp:
        pfmt = "tar"
    else:
        pfmt = "tar.gz"

    # ---- --wincur ----
    if a.wincur:
        from .wincur import convert_wincur_to_theme
        wincur_resolved = resolve_input_meta(a.wincur)
        if a.name:
            theme_name = a.name
        else:
            base = Path(wincur_resolved).name
            for suf in (".tar.gz", ".tar.bz2", ".tar.xz", ".tar"):
                if base.lower().endswith(suf):
                    base = base[: -len(suf)]
                    break
            else:
                base = Path(base).stem
            theme_name = base or "wincur-theme"
        try:
            theme_dir, theme_name = convert_wincur_to_theme(wincur_resolved, theme_name)
        except SystemExit as e:
            return e.code or 1
        if a.install:
            eprint("xcur-gen: --install 与 --wincur 同用时请改用 --install-mode / --install-path")
            return 2
        if a.install_mode or a.install_path or a.system_install:
            argv_preview = [sys.argv[0], "--install", str(theme_dir)]
            if a.system_install:
                argv_preview.append("--system-install")
            if a.install_path:
                argv_preview += ["--install-path", str(a.install_path)]
            return python_install(theme_dir, a.layout, a.install_path,
                                  a.system_install, a.sys_dir, argv_preview,
                                  force_install=a.force_install)
        if a.package:
            return package_theme(theme_dir, a.package_dir, comp=not a.no_comp,
                                 out_opt=a.output, pfmt=pfmt, level=level)
        if not a.output:
            eprint("xcur-gen: --wincur 未指定 -o，且未要求安装/打包")
            return 1
        out = ("fd", parse_output_meta(a.output)[1]) \
            if is_meta_name(a.output) and parse_output_meta(a.output)[0] == "fd" \
            else Path(a.output).resolve()
        return generate(theme_dir, out, a.layout, not a.no_comp, a.sys_dir,
                        pfmt=pfmt, level=level, force_install=a.force_install)

    # ---- --package ----
    if a.package:
        if not a.src:
            eprint("xcur-gen: --package 需要 <主题目录>")
            return 1
        return package_theme(resolve_input_meta(a.src), a.package_dir,
                             comp=not a.no_comp, out_opt=a.output,
                             pfmt=pfmt, level=level)

    # ---- --install ----
    if a.install:
        src = resolve_input_meta(a.install)
        argv_preview = [sys.argv[0], "--install", str(src)]
        if a.system_install:
            argv_preview.append("--system-install")
        if a.install_path:
            argv_preview += ["--install-path", str(a.install_path)]
        if a.layout != "local":
            argv_preview += ["--layout", a.layout]
        return python_install(src, a.layout, a.install_path, a.system_install,
                              a.sys_dir, argv_preview, force_install=a.force_install)

    # ---- 生成脚本 ----
    if a.help or not a.src or (not a.output and not a.package):
        eprint(USAGE)
        return 0 if a.help else 1

    src = resolve_input_meta(a.src)
    if is_meta_name(a.output):
        kind, val = parse_output_meta(a.output)
        if kind != "fd":
            eprint(f"xcur-gen: -o 输出元名 {a.output} 不适用于生成脚本")
            return 2
        out = (kind, val)
    else:
        out = Path(a.output).resolve()
    if a.out_archive and not a.output:
        eprint("xcur-gen: --out-archive 仅在生成脚本模式（-o）下有意义")
        return 2
    rc = generate(src, out, a.layout, not a.no_comp, a.sys_dir,
                  pfmt=pfmt, level=level, force_install=a.force_install)
    if a.out_archive and not INTERRUPTED:
        try:
            disp = _write_out_archive(out, a.out_archive)
            eprint(f"已抠出归档: {disp}")
        except Exception as e:
            eprint(f"xcur-gen: 抠出归档失败: {e}")
    return rc


def main():
    # --gui：同进程前台拉起 GUI（不起任何子进程），关窗后才返回
    argv = sys.argv[1:]
    if "--gui" in argv:
        from .gui import run_gui
        return run_gui([a for a in argv if a != "--gui"])
    install_signal_handlers()
    try:
        rc = run()
    except KeyboardInterrupt:
        return 130
    return rc if isinstance(rc, int) else 0
