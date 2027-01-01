# xcur-gen

生成自包含 Xcursor（光标主题）安装脚本、直接安装主题、打包主题、转换 Windows 光标包。

## 安装

```bash
pip install xcur-gen            # 核心功能（仅标准库）
pip install "xcur-gen[gui]"    # 附带 PySide6 图形界面
pip install "xcur-gen[wincur]" # 附带 win2xcur（Windows .cur/.ani 转换）
```

安装后可用命令：

* `xcur-gen` — 命令行
* `xcur-gen --gui` — 图形界面（需 `[gui]`）
* `python -m xcur_gen` — 等价 `xcur-gen`

## 命令行用法

```bash
# 生成自包含 bash 安装器
xcur-gen <主题目录> -o install.sh --layout local|bare --archive tar.gz

# 直接安装（目录或已打包归档均可）
xcur-gen --install <主题目录|归档> [--install-path DIR | --system-install]

# 打包为桌面可识别的图标主题归档
xcur-gen <主题目录> --package -o Demo.tar.gz

# 转换 Windows 光标包（需 win2xcur）
xcur-gen --wincur pack.zip --install-mode
```

## Python API（GUI / 嵌入调用，无需子进程）

```python
from xcur_gen import generate, python_install, package_theme

package_theme("Demo", ".", out_opt="Demo.tar.gz")
generate("Demo", "install.sh")
python_install("Demo", "local", None, False, "/usr/local/share/icons", ["xcur-gen"])
```

进度通过 `xcur_gen.progress` 的 `emit_json` / `eprint` / `Progress` 输出；
设置 `xcur_gen.progress.set_output_flags(True, True)` 可重定向到自定义回调。
取消时设置 `xcur_gen.errors.INTERRUPTED = True`。

## 图形界面

```bash
xcur-gen --gui
```

侧边三栏：打包 / 生成脚本 / 安装。GUI 直接调用包内函数，不启动子进程。

## 许可

MIT
