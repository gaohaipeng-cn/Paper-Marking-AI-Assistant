# -*- coding: utf-8 -*-
"""程序入口：初始化数据库、应用样式、启动主窗口。"""
import sys
import traceback

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import db
from .config import APP_NAME, app_base_dir, ensure_dirs, load_settings, save_settings
from .imageio_utils import cleanup_process_images, cleanup_runtime_temp
from .ui import common
from .ui.input_guard import ImeGuard, WheelGuard
from .ui.main_window import MainWindow


def _icon_path():
    """源码运行取项目根，打包后取 PyInstaller 解包目录/exe 同目录。"""
    from pathlib import Path
    for base in (getattr(sys, "_MEIPASS", None), app_base_dir()):
        if not base:
            continue
        p = Path(base) / "app_icon.ico"
        if p.exists():
            return str(p)
    return ""



def _excepthook(exc_type, exc_value, exc_tb):
    msg = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    try:
        QMessageBox.critical(None, "程序异常", msg[-1500:])
    except Exception:
        pass
    print(msg, file=sys.stderr)


def main() -> int:
    ensure_dirs()
    try:
        cleanup_process_images(24)
        cleanup_runtime_temp()
    except Exception:
        pass
    db.init_db()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    icon = _icon_path()
    if icon:
        app.setWindowIcon(QIcon(icon))
    app.setFont(QFont("Microsoft YaHei", 9))
    app.setStyleSheet(common.STYLE)
    # 全局防止滚轮误改下拉框/数值框；输入框获得焦点时尽力刷新输入法候选框位置。
    app._wheel_guard = WheelGuard(app)
    app._ime_guard = ImeGuard(app)
    app.installEventFilter(app._wheel_guard)
    app.installEventFilter(app._ime_guard)
    sys.excepthook = _excepthook

    win = MainWindow()
    if icon:
        win.setWindowIcon(QIcon(icon))
    settings = load_settings()
    geo = settings.get("geometry")
    if geo:
        try:
            win.setGeometry(*geo)
        except Exception:
            pass
    win.show()
    code = app.exec()
    try:
        cleanup_runtime_temp()
    except Exception:
        pass
    save_settings({"geometry": win.geometry().getRect()})
    return code


if __name__ == "__main__":
    sys.exit(main())
