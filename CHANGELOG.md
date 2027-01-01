# Changelog

## [0.2.0] - 2027-01-01
### 重写
- 全量 Rust 重写（无 C++ 代码）：CLI/核心/安装器/打包/Windows 光标转换。
- GUI 由 qfluentwidgets 换为 egui/eframe，去掉 Qt/PySide 依赖。
- 动画升级为每帧驱动的活贝塞尔内核（solve_t 牛顿+二分、SplineTrack 弧长、弹簧随动、光标帧补间）。
- 新增 Xcursor 解析/生成与帧间贝塞尔补间模块 core/cursors.rs。

# Changelog

## 1.0.0

* 首次打包发布：src layout，发行名 `xcur-gen`，导入名 `xcur_gen`
* 功能：生成自包含安装脚本 / 直接安装 / 打包主题 / Windows 光标包转换
* 核心零第三方依赖（仅标准库）
* 可选 extras：`gui`（PySide6）、`wincur`（win2xcur）
* 控制台脚本：`xcur-gen`、`xcur-gen --gui`
