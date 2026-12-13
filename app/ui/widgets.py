# -*- coding: utf-8 -*-
"""通用图像控件：整页预览、缩放与翻页查看。"""
from typing import Optional

import numpy as np
from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
                               QLabel, QPushButton, QSizePolicy)

from ..imageio_utils import bgr_to_qimage, imread


def qimage_from_path(path) -> QImage:
    img = imread(path)
    if img is None:
        return QImage()
    return bgr_to_qimage(img)


def _edge_button(parent, text: str, tooltip: str, callback) -> QPushButton:
    btn = QPushButton(text, parent)
    btn.setToolTip(tooltip)
    btn.setFixedSize(34, 76)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setStyleSheet(
        "QPushButton{background:rgba(15,23,42,150);color:#fff;border:none;"
        "font-size:24px;font-weight:bold;border-radius:6px;}"
        "QPushButton:hover{background:rgba(37,99,235,190);}")
    btn.clicked.connect(callback)
    btn.hide()
    btn.raise_()
    return btn


class ImageView(QGraphicsView):
    """只读查看：自适应窗口 + 滚轮缩放/翻页 + 拖拽平移。"""

    pageStep = Signal(int)  # +1 下一页，-1 上一页

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(QColor("#f1f5f9")))
        self._pix_item: Optional[QGraphicsPixmapItem] = None
        self._auto_fit = True
        self._page_count = 1
        self.placeholder = "暂无图像"
        self._nav_prev = _edge_button(self, "‹", "上一页", lambda: self.pageStep.emit(-1))
        self._nav_next = _edge_button(self, "›", "下一页", lambda: self.pageStep.emit(1))

    def set_page_count(self, count: int) -> None:
        self._page_count = max(1, int(count or 1))
        visible = self._page_count > 1
        self._nav_prev.setVisible(visible)
        self._nav_next.setVisible(visible)
        self._position_nav()

    def _position_nav(self) -> None:
        h = max(60, min(96, self.viewport().height() // 3))
        self._nav_prev.resize(34, h)
        self._nav_next.resize(34, h)
        y = max(8, (self.viewport().height() - h) // 2)
        self._nav_prev.move(8, y)
        self._nav_next.move(max(8, self.viewport().width() - 42), y)
        self._nav_prev.raise_()
        self._nav_next.raise_()

    def set_image(self, image) -> None:
        self._scene.clear()
        self._pix_item = None
        qimg = None
        if isinstance(image, QImage):
            qimg = image
        elif isinstance(image, np.ndarray):
            qimg = bgr_to_qimage(image)
        elif image:
            qimg = qimage_from_path(image)
        if qimg is None or qimg.isNull():
            self._scene.setSceneRect(0, 0, 800, 560)
            txt = self._scene.addSimpleText(self.placeholder)
            txt.setBrush(QBrush(QColor("#94a3b8")))
            txt.setPos(300, 260)
            self.resetTransform()
            self.fitInView(self._scene.sceneRect(), Qt.KeepAspectRatio)
            return
        pm = QPixmap.fromImage(qimg)
        self._pix_item = QGraphicsPixmapItem(pm)
        self._scene.addItem(self._pix_item)
        self._scene.setSceneRect(QRectF(pm.rect()))
        self._auto_fit = True
        self.fit_view()

    def fit_view(self) -> None:
        if self._scene.sceneRect().isEmpty():
            return
        self.resetTransform()
        self.fitInView(self._scene.sceneRect(), Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_nav()
        if self._auto_fit:
            self.fit_view()

    def wheelEvent(self, event):
        # 滚轮始终缩放；翻页交给图片左右内侧的箭头按钮。
        if self._pix_item is None or self._page_count <= 0:
            return
        self._auto_fit = False
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)
        event.accept()


MARK_COLORS = {
    "check": "#16a34a", "half_check": "#f59e0b", "cross": "#dc2626", "circle": "#dc2626",
    "line": "#dc2626", "question": "#dc2626", "wave": "#dc2626", "double_line": "#dc2626",
    "star": "#dc2626", "dot": "#dc2626", "exclamation": "#dc2626", "triangle": "#dc2626",
    "text_note": "#b91c1c", "stamp": "#b91c1c", "other": "#dc2626",
    "none": "#94a3b8", "unknown": "#f97316", "manual": "#2563eb",
}


class ChartView(QLabel):
    """自适应缩放的图表容器；未出图时显示占位文字。"""

    def __init__(self, min_height: int = 180, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(min_height)
        # QLabel 设置 pixmap 后 sizeHint 会跟着图片尺寸走；放在可滚动页面里会形成
        # “缩放→sizeHint 变大→再缩放”的正反馈。忽略 sizeHint，图表只服从布局分配。
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setStyleSheet(
            "QLabel{background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;"
            "color:#94a3b8;padding:8px;}")
        self._pixmap = None

    def set_chart(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap if pixmap and not pixmap.isNull() else None
        if self._pixmap is None:
            super().setText("暂无图表")
            return
        super().setText("")
        self._render()

    def setText(self, text: str) -> None:
        self._pixmap = None
        super().setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._render()

    def _render(self) -> None:
        if self._pixmap is None or self.width() <= 4 or self.height() <= 4:
            return
        super().setPixmap(self._pixmap.scaled(
            self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

