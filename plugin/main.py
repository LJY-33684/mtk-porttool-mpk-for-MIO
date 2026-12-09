# -*- coding: utf-8 -*-
"""MTK 移植工具 —— MIO-KITCHEN 插件入口

只包含移植功能：不加载 LK 去警告、OPPO 固件解密。
新版 MIO（Qt）使用 qt_ui.py；老版 Tkinter 构建回退 porttool/ui.py。
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def _ensure_executable():
    """Linux 下 MPK 解压通常不保留可执行位，这里补一次。"""
    if os.name != "posix":
        return
    bin_root = os.path.join(_HERE, "bin", "linux")
    for base, _dirs, files in os.walk(bin_root):
        for name in files:
            try:
                os.chmod(os.path.join(base, name), 0o755)
            except OSError:
                pass


def _workdir():
    """优先用 MIO 当前项目目录，避免把 out/tmp/base 写到 MIO 安装目录。"""
    for key in ("project", "PROJECT"):
        path = os.environ.get(key)
        if path and os.path.isdir(path):
            return path
    return _HERE


def _run_gui():
    import tkinter as tk

    from porttool.__main__ import _setup_high_dpi, _warn_config_degraded
    from porttool.ui import MyUI

    try:
        scaling = _setup_high_dpi()
    except Exception:
        scaling = 1.0

    root = tk._default_root
    if root is None:
        root = tk.Tk()
        root.title("MTK 移植工具")
        root.geometry("1000x700")
        if scaling != 1.0:
            root.tk.call("tk", "scaling", scaling)
        app = MyUI(root)
        app.pack(side="top", fill="both", padx=6, pady=6, expand=True)
        root.update()
        _warn_config_degraded(root)
        root.mainloop()
        return

    # MIO 本身是 Tkinter 程序时，挂一个模态子窗口，不另起 mainloop。
    win = tk.Toplevel(root)
    win.title("MTK 移植工具")
    win.geometry("1000x700")
    win.transient(root)
    app = MyUI(win)
    app.pack(side="top", fill="both", padx=6, pady=6, expand=True)
    win.update_idletasks()
    try:
        win.grab_set()
    except Exception:
        pass
    win.wait_window()


def _inside_tk_app():
    """MIO 4.x 的 Tkinter 发行版里，插件运行时已有 Tk root。"""
    try:
        import tkinter
        return tkinter._default_root is not None
    except Exception:
        return False


def _run_qt():
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    parent = app.activeWindow()
    if parent is None:
        # MessageBoxBase 需要宿主窗口做遮罩定位；独立运行时自己造一个
        parent = QWidget()
        parent.resize(1100, 800)
        parent.show()
        parent._dlg = None

    from qt_ui import PortToolDialog

    dialog = PortToolDialog(parent)
    dialog.exec()


def main(*_args, **_kwargs):
    """MIO 插件入口：Tkinter 版 MIO 走 Tk，Qt 版 MIO 走 Qt。"""
    _ensure_executable()
    try:
        os.chdir(_workdir())
    except OSError:
        pass

    if _inside_tk_app():
        return _run_gui()

    try:
        import PySide6.QtWidgets  # noqa: F401
    except Exception:
        return _run_gui()
    return _run_qt()


if __name__ == "__main__":
    main()
