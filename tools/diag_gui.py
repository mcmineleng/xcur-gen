#!/usr/bin/env python3
"""GUI 诊断探针 —— 不改代码，只在你的真实桌面把真相打印出来。

跑法（仓库根，别加 QT_QPA_PLATFORM=offscreen）:
    uv run python tools/diag_gui.py

它会告诉你：
  ① 运行中的 xcur_gen 到底从哪个路径加载（确认补丁代码真被用上）
  ② Qt 认到的平台主题 / 风格（是不是 breeze、能不能原生）
  ③ 主窗口各控件有没有残留 QSS（>0 就是“看着手搓”的真凶）
  ④ 弹 3 个对话框：静态方法原生存根 vs 实例自绘，肉眼看差别
  ⑤ Ctrl+C 计时：起窗口你按 Ctrl+C，秒退=OK，卡住要点一下=没修好
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


def main():
    import xcur_gen
    print("=" * 60)
    print("① xcur_gen 加载自:", os.path.dirname(xcur_gen.__file__))
    print("   若不是你改的那个 src/，说明跑的不是你的代码（pip 装的是旧副本）")
    print("=" * 60)

    from PySide6.QtWidgets import (QApplication, QFileDialog,
                                   QStyleFactory, QPushButton)
    from PySide6.QtCore import Qt
    from xcur_gen import theme

    app = QApplication.instance() or QApplication(sys.argv)
    theme.apply_app_style(app)

    print("\n② 平台/主题探测")
    print("   is_native_platform():", theme.is_native_platform())
    print("   当前 style 名:", app.style().objectName() if app.style() else None)
    print("   可用 styles:", list(QStyleFactory.keys()))
    print("   AA_DontUseNativeDialogs:",
          app.testAttribute(Qt.AA_DontUseNativeDialogs), "(False=允许原生)")
    print("   XDG_CURRENT_DESKTOP:", os.environ.get("XDG_CURRENT_DESKTOP"))
    print("   XDG_SESSION_TYPE:", os.environ.get("XDG_SESSION_TYPE"))
    print("   app 级 styleSheet 长度:", len(app.styleSheet() or ""),
          "(>0 会强制对话框自绘)")

    # ③ 主窗口控件 QSS 残留
    print("\n③ 构建主窗口，检查控件级 QSS 残留（>0 就是手搓感的来源）")
    from xcur_gen.gui import MainWindow
    w = MainWindow()
    w.show()
    bad = []
    for name, widget in [("nav.package", w.nav.get("package")),
                         ("run_btn", w.run_btn),
                         ("progress", w.progress),
                         ("log_view", w.log_view)]:
        if widget is not None:
            n = len(widget.styleSheet() or "")
            print(f"   {name:16s} styleSheet 长度={n}")
            if n > 0:
                bad.append(name)
    # 扫所有子控件
    total = 0
    styled = 0
    for c in w.findChildren(QPushButton):
        total += 1
        if (c.styleSheet() or "").strip():
            styled += 1
    print(f"   QPushButton 总数={total}, 带QSS的={styled}")
    if bad or styled:
        print("   ⚠ 有控件带 QSS → 原生平台本不该铺，这些是“手搓感”来源")
    else:
        print("   ✓ 无明显控件级 QSS 残留")

    # ④ 对话框对比
    print("\n④ 弹 3 个对话框，肉眼看谁原生谁自绘：")
    input("   [回车] A: 静态方法(应原生) getExistingDirectory")
    print("   →", repr(theme.native_file_dialog("dir", w, "A:封装(dir)", "/tmp")))
    input("   [回车] B: 实例+setFileMode+exec(易自绘)")
    dlg = QFileDialog(w, "B:实例自绘")
    dlg.setFileMode(QFileDialog.Directory)
    dlg.setOption(QFileDialog.ShowDirsOnly, True)
    print("   →", "accepted" if dlg.exec() else "cancel")
    input("   [回车] C: 强制 DontUseNativeDialog=True(纯Qt自绘,对照)")
    d2 = QFileDialog(w, "C:强制自绘")
    d2.setOption(QFileDialog.DontUseNativeDialog, True)
    print("   →", "accepted" if d2.exec() else "cancel")
    print("   → 若 A 和 C 长得一样 = A 没走原生（真凶在别处）")

    w.close()
    # ⑤ Ctrl+C 计时
    print("\n⑤ 重新起窗口，请按 Ctrl+C，看是否【秒退】：")
    from xcur_gen.gui import run_gui
    t0 = time.time()
    rc = run_gui([])
    print(f"   run_gui 返回={rc} 耗时={time.time()-t0:.1f}s")
    print("   秒退(<1s)=✓修好；卡住要点一下=✗没生效")


if __name__ == "__main__":
    main()
