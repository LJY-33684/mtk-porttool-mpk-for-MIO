# -*- coding: utf-8 -*-
"""MTK 移植工具 —— MIO-KITCHEN 插件入口

只包含移植功能：不加载 LK 去警告、OPPO 固件解密。
界面与工作线程见 qt_ui.py（MIO 5.x Qt 插件）。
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
    """MIO 插件入口：启动 Qt 界面。"""
    _ensure_executable()
    try:
        os.chdir(_workdir())
    except OSError:
        pass
    return _run_qt()


if __name__ == "__main__":
    main()
