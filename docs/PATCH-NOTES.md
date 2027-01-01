# xcur-gen Rust 重写补丁说明
- 删除全部 Python 源码（src/xcur_gen、tests、tools、pyproject.toml、uv.lock、MANIFEST.in），git 历史未动；LICENSE 保留。
- 新增 Cargo 工程（Cargo.toml + src/），CLI 行为/参数、安装器 stub.sh、归档格式表、@元名、进度 JSON 事件与 Python 版对齐。
- GUI：egui/eframe 复刻三页布局 + 底部状态栏 + 模态进度弹窗；动画为每帧驱动的贝塞尔（bezier.rs），另增 core/cursors.rs 光标帧补间。
- 无 C++ 代码、无胶水。未构建/未测试（无工具链），存在编译错误需本地 cargo check 修正。
