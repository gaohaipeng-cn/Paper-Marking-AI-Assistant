# -*- coding: utf-8 -*-
"""全局输入防护：滚轮防误改；输入法候选框刷新（尽力而为）。"""
from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QSizeF, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractScrollArea, QAbstractSpinBox, QApplication,
                              QComboBox, QDialog, QLineEdit, QPlainTextEdit,
                              QSlider, QTextEdit, QWidget)

_TEXT_WIDGETS = (QLineEdit, QTextEdit, QPlainTextEdit)
# 会随滚轮改变内容或焦点的控件；文本编辑框也属于滚动区，必须一起处理。
_WHEEL_WIDGETS = (QComboBox, QAbstractSpinBox, QSlider, QAbstractScrollArea)


class WheelGuard(QObject):
    """滚轮不抢焦点：未聚焦时只滚页面；单击或 Tab 聚焦后才允许滚轮调值。"""

    @staticmethod
    def _owner(obj):
        # 全局事件过滤器也会收到 QWindow 的事件；QWindow 没有 parentWidget()。
        if not isinstance(obj, QWidget):
            return None
        if isinstance(obj, _WHEEL_WIDGETS):
            return obj
        # 文本编辑框的滚轮事件落在 viewport 上；下拉框/数值框内部有 QLineEdit。
        parent = obj.parentWidget()
        while parent is not None:
            if isinstance(parent, _WHEEL_WIDGETS):
                return parent
            parent = parent.parentWidget()
        return None

    @staticmethod
    def _normalize_focus(widget):
        """去掉 WheelFocus，滚轮不再能把焦点抢到文本编辑框/下拉框/数值框上。"""
        if widget.focusPolicy() == Qt.WheelFocus:
            widget.setFocusPolicy(Qt.StrongFocus)

    @staticmethod
    def _scroll_area(widget):
        if not isinstance(widget, QWidget):
            return None
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QAbstractScrollArea):
                return parent
            parent = parent.parentWidget()
        return None

    def eventFilter(self, obj, event):
        et = event.type()
        if et in (QEvent.Polish, QEvent.Show):
            if isinstance(obj, _WHEEL_WIDGETS):
                self._normalize_focus(obj)
        elif et == QEvent.Wheel:
            owner = self._owner(obj)
            if owner is not None:
                self._normalize_focus(owner)
                if not owner.hasFocus():
                    # 未由单击/Tab 获得焦点：滚轮不改值、也不抢焦点，只把滚动交给页面。
                    area = self._scroll_area(owner)
                    if area is None:
                        # 本身就是最外层滚动区（例如设置页的滚动面板），
                        # 交回默认处理，否则整页会滚不动。
                        return False
                    QApplication.sendEvent(area.viewport(), event)
                    event.ignore()
                    return True
                # 已由单击或 Tab 聚焦：保留滚轮调值/内部滚动，方便键盘与鼠标操作。
        return False


class ImeGuard(QObject):
    """窗口显示和输入框获得焦点后刷新输入法锚点；部分输入法可借此跟随。"""

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.FocusIn and isinstance(obj, _TEXT_WIDGETS):
            self._refresh_later(obj, 0)
            self._refresh_later(obj, 150)
        elif et == QEvent.Show and isinstance(obj, QDialog):
            QTimer.singleShot(120, lambda: self._refresh(obj.focusWidget()))
        return False

    @staticmethod
    def _refresh_later(widget, delay):
        QTimer.singleShot(delay, lambda: ImeGuard._refresh(widget))

    @staticmethod
    def _refresh(widget):
        try:
            if widget is None or not widget.isVisible() or not widget.hasFocus():
                return
            if not isinstance(widget, _TEXT_WIDGETS):
                return
            im = QGuiApplication.inputMethod()
            # 让平台输入法重新查询光标、锚点和输入区，候选框才会贴住当前输入框。
            clip = QRectF(QPoint(widget.mapTo(widget.window(), QPoint(0, 0))),
                          QSizeF(widget.size()))
            im.setInputItemClipRectangle(clip)
            im.update(Qt.ImQueryInput | Qt.ImCursorRectangle
                      | Qt.ImAnchorRectangle | Qt.ImInputItemClipRectangle)
        except Exception:
            pass
