#!/bin/sh
# xcur-gen 自包含 Xcursor 主题安装器（Rust 版生成）
# 载荷格式：本脚本 + XCUR_PAYLOAD_BELOW 标记行 + 屏障行 + 归档载荷
set -eu

MARKER="XCUR_PAYLOAD_BELOW"
SYSTEM_ICONS_DIR="/usr/local/share/icons"

# ---- GUARD_BEGIN（生成时按平台替换为 ":"） ----
case "$(uname -s 2>/dev/null || echo Unknown)" in
    Linux|GNU|GNU/*) ;;
    *)
        echo "xcur-gen: 该安装器针对 Linux/Xcursor 构建，当前平台为 $(uname -s 2>/dev/null || echo Unknown)" >&2
        if [ "${XCUR_GEN_FORCE:-0}" != "1" ] && [ -z "${XCUR_GEN_INSTALL_PATH:-}" ]; then
            echo "xcur-gen: 设置 XCUR_GEN_FORCE=1 或 XCUR_GEN_INSTALL_PATH 以强制安装" >&2
            exit 13
        fi
        ;;
esac
# ---- GUARD_END ----

die() { echo "xcur-gen: $1" >&2; exit "${2:-1}"; }

payload_offset() {
    # 取最后一个以 XCUR_EXIT_BARRIER= 开头的行的下一字节位置
    awk '
        /^XCUR_EXIT_BARRIER=/ { off = NR; next }
        END { print off }
    ' "$0" >/dev/null 2>&1 || true
    # 用 grep -n 找最后一个屏障行的行号，再用 tail 跳过它
    n=$(grep -n '^XCUR_EXIT_BARRIER=' "$0" | tail -n 1 | cut -d: -n1)
    [ -n "$n" ] || die "找不到载荷屏障（文件被截断？）" 2
    tail -n "+$((n + 1))" "$0" | wc -c
}

EXTRACT_DIR=""

cleanup() {
    if [ -n "$EXTRACT_DIR" ] && [ -d "$EXTRACT_DIR" ]; then
        rm -rf "$EXTRACT_DIR"
    fi
}
trap cleanup EXIT INT TERM

sha256_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d' ' -f1
    elif command -v openssl >/dev/null 2>&1; then
        openssl dgst -sha256 "$1" | awk '{print $NF}'
    else
        echo ""
    fi
}

stream_archive() {
    fmt="$1"; src="$2"; dst="$3"
    mkdir -p "$dst"
    case "$fmt" in
        tar|tar.gz|tgz|tar.bz2|tbz2|tbz|tar.xz|txz|tar.zst|tzst)
            tar "-x${TAR_FLAG:-}f" "$src" -C "$dst" ;;
        zip)  unzip -q "$src" -d "$dst" ;;
        7z)   7z x -y -o"$dst" "$src" >/dev/null ;;
        ar)   ( cd "$dst" && ar x "$src" ) ;;
        cpio) ( cd "$dst" && cpio -idmu --quiet < "$src" ) ;;
        *)    die "不支持的载荷格式: $fmt" 2 ;;
    esac
}

validate_theme() {
    d="$1"
    [ -d "$d/cursors" ] || die "主题缺少 cursors/ 目录: $d" 1
    [ -n "$(ls -A "$d/cursors" 2>/dev/null | head -n 1)" ] || die "cursors/ 为空: $d" 1
    if [ -f "$d/index.theme" ] || [ -f "$d/cursor.theme" ]; then
        grep -q '^\[Icon Theme\]' "$d/index.theme" 2>/dev/null || \
        grep -q '^\[Icon Theme\]' "$d/cursor.theme" 2>/dev/null || \
        echo "xcur-gen: 警告：index.theme 缺少 [Icon Theme] 段" >&2
    fi
}

resolve_dest() {
    layout="$1"; name="$2"
    if [ -n "${XCUR_GEN_INSTALL_PATH:-}" ]; then
        case "$layout" in
            local) echo "${XCUR_GEN_INSTALL_PATH}/$name" ;;
            bare)  echo "${XCUR_GEN_INSTALL_PATH}" ;;
        esac
        return
    fi
    case "$layout" in
        local) echo "${HOME:-/tmp}/.local/share/icons/$name" ;;
        bare)  echo "${HOME:-/tmp}/.local/share/icons" ;;
    esac
}

check_writable() {
    d="$1"
    mkdir -p "$d" 2>/dev/null || die "无法创建目录 $d（权限不足）" 13
    [ -w "$d" ] || die "目录不可写: $d" 13
}

copy_tree() {
    src="$1"; dst="$2"
    mkdir -p "$dst"
    if command -v cp >/dev/null 2>&1; then
        cp -a "$src/." "$dst/"
    else
        ( cd "$src" && tar cf - . ) | ( cd "$dst" && tar xf - )
    fi
}

# ---------- 主流程 ----------
MAIN() {
    off=$(payload_offset)
    total=$(wc -c < "$0")
    if [ "$off" -ge "$total" ]; then
        die "找不到载荷（$0 不含嵌入归档）" 2
    fi
    fmt="${XCUR_GEN_FORMAT:-tar.gz}"
    TAR_FLAG="${XCUR_GEN_TAR_FLAG:-z}"
    EXP_SHA="${XCUR_GEN_SHA256:-}"
    THEME_NAME="${XCUR_GEN_NAME:-}"
    LAYOUT="${XCUR_GEN_LAYOUT:-local}"
    SYSTEM_DIR="${XCUR_GEN_SYS_DIR:-$SYSTEM_ICONS_DIR}"

    EXTRACT_DIR=$(mktemp -d "${TMPDIR:-/tmp}/xcur_payload.XXXXXX")
    payload="$EXTRACT_DIR/payload.bin"
    tail -c "+$((off + 1))" "$0" > "$payload"

    if [ -n "$EXP_SHA" ]; then
        got=$(sha256_file "$payload")
        if [ -n "$got" ] && [ "$got" != "$EXP_SHA" ]; then
            die "载荷 sha256 校验失败（期望 $EXP_SHA，实际 $got）" 1
        fi
    fi

    stream_archive "$fmt" "$payload" "$EXTRACT_DIR/tree"

    # 定位主题目录
    src="$EXTRACT_DIR/tree"
    if [ -z "$THEME_NAME" ] && [ -d "$src/$THEME_NAME" ]; then
        :
    fi
    if [ -n "$THEME_NAME" ] && [ -d "$src/$THEME_NAME" ]; then
        src="$src/$THEME_NAME"
    elif [ -d "$src/cursors" ]; then
        :
    else
        # 唯一子目录
        cnt=$(ls -1 "$src" 2>/dev/null | wc -l)
        if [ "$cnt" -eq 1 ]; then
            sub=$(ls -1 "$src" | head -n 1)
            if [ -d "$src/$sub" ]; then src="$src/$sub"; fi
        fi
    fi
    validate_theme "$src"
    [ -n "$THEME_NAME" ] || THEME_NAME=$(basename "$src")

    if [ "${XCUR_GEN_SYSTEM:-0}" = "1" ]; then
        case "$LAYOUT" in
            local) dest="$SYSTEM_DIR/$THEME_NAME" ;;
            bare)  dest="$SYSTEM_DIR" ;;
        esac
    else
        dest=$(resolve_dest "$LAYOUT" "$THEME_NAME")
    fi
    check_writable "$dest"
    copy_tree "$src" "$dest"
    echo "已安装主题到: $dest"
    if command -v update-icon-caches >/dev/null 2>&1; then
        update-icon-caches "$dest" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t "$dest" >/dev/null 2>&1 || true
    fi
    echo "完成。可在光标主题设置中选择 “$THEME_NAME”。"
}

# 屏障位于函数定义之后、载荷之前：sh 自上而下执行完 MAIN 即 exit 0，
# 不会把后续二进制归档当脚本解析。payload_offset() 用屏障行定位载荷起点。
MAIN "$@"

XCUR_EXIT_BARRIER=1; exit 0  # payload-barrier
# 以下为 XCUR_PAYLOAD_BELOW 归档载荷（二进制）