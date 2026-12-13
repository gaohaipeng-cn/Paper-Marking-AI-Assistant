# -*- coding: utf-8 -*-
"""多源试卷采集：文件、文件夹、PDF、摄像头、扫描仪、手机扫码、剪贴板和拖拽。"""
import os
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
from PySide6.QtCore import Qt, QTimer, Signal, QSize
from PySide6.QtGui import QIcon, QImage, QPixmap, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                              QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                              QListWidget, QListWidgetItem, QMenu, QProgressDialog, QSpinBox,
                              QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import db, imageio_utils as iu, scanner
from .. import cv_engine
from ..config import IMAGE_DIR
from ..lan_server import PhoneCaptureServer
from . import common
from .widgets import ImageView


def temp_dir() -> Path:
    d = IMAGE_DIR / "_inbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clean_pdf_temp(pages) -> None:
    """删除 pdf_to_images 产生的临时目录，避免 _pdf_tmp 越积越多。"""
    dirs = set()
    for p in pages or []:
        parent = Path(p).parent
        if parent.parent.name == "_pdf_tmp":
            dirs.add(parent)
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)


def _prepare_archive_page(panel, dest, template_path, long_edge: int):
    """线程工作：配准、增强、写归档图、生成缩略图。"""
    try:
        img = iu.prepare_student_image(panel, template_path, long_edge=long_edge,
                                       pre_cropped=True)
        if not iu.imwrite(dest, img, quality=80):
            return False, "", ""
        thumb_path = Path(dest).with_name(Path(dest).stem + "_thumb.jpg")
        iu.imwrite(thumb_path, iu.resize_max(img, 260), quality=80)
        return True, str(dest), str(thumb_path)
    except Exception:
        return False, "", ""





class CameraDialog(QDialog):
    """USB 摄像头拍摄；批量模式下一面一页、保持窗口连续拍摄。"""
    page_captured = Signal(str)

    def __init__(self, parent=None, batch_mode=False, batch_text="", window_title=""):
        super().__init__(parent)
        self.setWindowTitle(window_title or ("摄像头批量拍摄" if batch_mode else "摄像头拍摄"))
        self.resize(760, 660)
        self.cap = None
        self.last_frame = None
        self.batch_mode = batch_mode
        self.last_paths = []
        lay = QVBoxLayout(self)
        self.batch_label = common.hint(batch_text)
        if batch_mode:
            lay.addWidget(self.batch_label)
        self.preview = QLabel("正在打开摄像头…")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(640, 460)
        self.preview.setStyleSheet("background:#0f172a;color:#e2e8f0;border-radius:8px;")
        lay.addWidget(self.preview, 1)
        row = QHBoxLayout()
        self.btn_capture = common.primary("拍摄一页" if batch_mode else "拍摄并保存")
        self.btn_close = common.button("完成" if batch_mode else "关闭")
        row.addStretch(1)
        row.addWidget(self.btn_capture)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.grab)
        self.btn_close.clicked.connect(self.reject)
        self.btn_capture.clicked.connect(self.capture)
        self.open_camera()

    def set_batch_status(self, text: str):
        self.batch_label.setText(text)

    def open_camera(self):
        for idx in (0, 1):
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            if cap.isOpened():
                self.cap = cap
                break
            cap.release()
        if self.cap is None:
            self.preview.setText("未检测到摄像头。可改用手机扫码拍照或导入图片。")
            self.btn_capture.setEnabled(False)
            return
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
        self.timer.start(40)

    def grab(self):
        if not self.cap:
            return
        ok, frame = self.cap.read()
        if not ok:
            return
        self.last_frame = frame
        h, w = frame.shape[:2]
        img = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        qimg = QImage(img.data, w, h, 3 * w, QImage.Format_RGB888).copy()
        self.preview.setPixmap(QPixmap.fromImage(qimg).scaled(
            self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def capture(self):
        if self.last_frame is None:
            common.warn(self, "尚未获取到画面")
            return
        path = temp_dir() / f"cam_{time.strftime('%H%M%S')}_{uuid.uuid4().hex[:5]}.jpg"
        if not iu.imwrite(path, self.last_frame):
            common.error(self, "拍摄画面保存失败")
            return
        if self.batch_mode:
            self.last_paths.append(str(path))
            self.page_captured.emit(str(path))
            return
        self.accept()

    def closeEvent(self, e):
        self.timer.stop()
        if self.cap:
            self.cap.release()
        super().closeEvent(e)

    def reject(self):
        self.timer.stop()
        if self.cap:
            self.cap.release()
            self.cap = None
        super().reject()


def _auto_match_student(stem: str, students) -> int | None:
    """按文件名中的学号/姓名匹配学生，返回学生 ID 或 None。"""
    import re
    text = Path(stem).stem.lower().replace(" ", "")
    # 学号优先，按长度从长到短，且要求数字前后不是其它数字，避免 1 命中 11
    for s in sorted(students, key=lambda x: len(str(x.get("sno") or "")), reverse=True):
        sno = str(s.get("sno") or "").strip().lower()
        if not sno:
            continue
        if sno.isdigit():
            if re.search(rf"(?<!\d){re.escape(sno)}(?!\d)", text):
                return s["id"]
        elif sno in text:
            return s["id"]
    for s in sorted(students, key=lambda x: len(x.get("name") or ""), reverse=True):
        name = (s.get("name") or "").strip()
        if name and name in text:
            return s["id"]
    return None


class StudentPickerDialog(QDialog):
    """单份采集前明确选择学生，避免拍到别人的卷子后才发现。"""

    def __init__(self, parent, exam: dict, title: str = "选择学生",
                 action_text: str = "开始采集", current_id=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(460, 240)
        self.exam = exam
        self._students = db.list_students(exam.get("class_id"))
        lay = QVBoxLayout(self)
        title_lab = QLabel(title)
        title_lab.setObjectName("CardTitle")
        lay.addWidget(title_lab)
        lay.addWidget(common.hint("先确认这份答卷属于哪名学生；拍错后勾选页面，点“不是该生试卷？”整批转移。"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索姓名或学号…")
        self.search.setClearButtonEnabled(True)
        lay.addWidget(self.search)
        self.combo = QComboBox()
        self.combo.setMinimumHeight(32)
        lay.addWidget(self.combo)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = common.button("取消")
        self.btn_ok = common.primary(action_text)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_ok)
        lay.addLayout(row)
        self.search.textChanged.connect(self._fill)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self.accept)
        self._fill()
        if current_id is not None:
            idx = self.combo.findData(current_id)
            if idx >= 0:
                self.combo.setCurrentIndex(idx)

    def _fill(self):
        keep = self.combo.currentData()
        keyword = self.search.text().strip()
        self.combo.blockSignals(True)
        self.combo.clear()
        for s in self._students:
            text = f"{s['name']}（{s['sno'] or '无学号'}）"
            if keyword and keyword.lower() not in text.lower():
                continue
            self.combo.addItem(text, s["id"])
        if keep is not None:
            idx = self.combo.findData(keep)
            if idx >= 0:
                self.combo.setCurrentIndex(idx)
        self.combo.blockSignals(False)
        self.btn_ok.setEnabled(self.combo.count() > 0)

    def selected_id(self):
        return self.combo.currentData()


class BatchSetupDialog(QDialog):
    """批量采集设置：整面拍摄，按名单分组，并统一设置每面切成几页。"""

    def __init__(self, parent, exam: dict, source: str, current_id=None):
        super().__init__(parent)
        self.setWindowTitle(f"{source} · 采集与切分设置")
        self.resize(640, 430)
        self.exam = exam
        self.students = db.list_students(exam.get("class_id"))
        self._with_images = {s["id"] for s in self.students
                             if db.list_images(exam["id"], s["id"])}
        lay = QVBoxLayout(self)
        title = QLabel(f"{source}：整面采集，自动按学生分组")
        title.setObjectName("CardTitle")
        lay.addWidget(title)
        lay.addWidget(common.hint(
            "拍摄或扫描时，每面请拍一整面（包含这一面的全部内容），不要只拍半页。"
            "拍完后再按下面“每面切成几页”统一切分；达到每位学生的页数后自动归给下一名学生。"))

        form = QHBoxLayout()
        form.addWidget(QLabel("起始学生"))
        self.start_combo = QComboBox()
        self.start_combo.setMinimumWidth(240)
        for s in self.students:
            self.start_combo.addItem(f"{s['name']}（{s['sno'] or '无学号'}）", s["id"])
        form.addWidget(self.start_combo)
        form.addSpacing(16)
        form.addWidget(QLabel("每位学生页数"))
        self.pages = QSpinBox()
        self.pages.setRange(1, 50)
        self.pages.setValue(max(1, int(exam.get("template_page_count") or 1)))
        self.pages.setSuffix(" 页")
        self.pages.setToolTip("按本次试卷实际页数设置；例如 4 页，则第 1–4 页归学生 1，第 5–8 页归学生 2。")
        form.addWidget(self.pages)
        form.addStretch(1)
        lay.addLayout(form)

        panel_row = QHBoxLayout()
        panel_row.addWidget(QLabel("每面切成几页"))
        self.panel_combo = QComboBox()
        self.panel_combo.addItem("自动检测（推荐）", 0)
        self.panel_combo.addItem("每面 1 页（不切分）", 1)
        self.panel_combo.addItem("每面 2 页", 2)
        self.panel_combo.addItem("每面 3 页", 3)
        self.panel_combo.setMinimumWidth(240)
        self.panel_combo.setToolTip(
            "拍照/扫描时一面拼了几页就选几页；整批版面一致时建议直接指定 2 或 3，"
            "避免个别面自动判断不同导致切分不一致。")
        panel_row.addWidget(self.panel_combo)
        panel_row.addStretch(1)
        lay.addLayout(panel_row)

        self.preview = common.hint("")
        lay.addWidget(self.preview)
        lay.addWidget(common.hint(
            "程序按“每面切成几页”把整面切成逻辑页，再按“每位学生页数”分组归档。"))
        lay.addWidget(common.hint(
            "提示：采集时请勿漏面、重拍或跳页，否则后续学生整体错位；"
            "拍错时可在图像列表勾选并“不是该生试卷？”转移，或删除后重拍。"))
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_cancel = common.button("取消")
        self.btn_start = common.primary("开始采集")
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_start)
        lay.addLayout(btns)
        self.start_combo.currentIndexChanged.connect(self.update_preview)
        self.pages.valueChanged.connect(self.update_preview)
        self.panel_combo.currentIndexChanged.connect(self.update_preview)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_start.clicked.connect(self.accept)
        self._select_default(current_id)
        self.update_preview()

    def _select_default(self, current_id):
        if current_id is not None:
            idx = self.start_combo.findData(current_id)
            if idx >= 0:
                self.start_combo.setCurrentIndex(idx)
                return
        # 优先从还没有采集图像的学生开始，避免接在旧页后面。
        for i, s in enumerate(self.students):
            if s["id"] not in self._with_images:
                self.start_combo.setCurrentIndex(i)
                return

    def update_preview(self, *_):
        if not self.students:
            self.preview.setText("名单里没有可采集的学生。")
            self.btn_start.setEnabled(False)
            return
        count = max(0, len(self.students) - self.start_combo.currentIndex())
        pp = self.pages.value()
        panel = int(self.panel_combo.currentData() or 0)
        if count <= 0:
            self.preview.setText("名单里没有可采集的学生。")
            self.btn_start.setEnabled(False)
            return
        samples = []
        for k in range(min(3, count)):
            idx = self.start_combo.currentIndex() + k
            name = self.students[idx]["name"]
            samples.append(f"第 {k * pp + 1}–{(k + 1) * pp} 页 → {name}")
        text = "；".join(samples)
        if count > 3:
            text += "；……"
        last = self.students[self.start_combo.currentIndex() + count - 1]["name"]
        cut = "自动检测每面页数" if not panel else f"每面切成 {panel} 页"
        self.preview.setText(
            f"{cut}；{text}。名单内共 {count} 人，预计 {count * pp} 页，最后到 {last}。")
        existing = sum(1 for s in self.students[self.start_combo.currentIndex():]
                       if s["id"] in self._with_images)
        if existing:
            self.preview.setText(
                self.preview.text() +
                f"\n注意：起始范围有 {existing} 人已有图像，本次会在原有页之后继续追加页码。")
        self.btn_start.setEnabled(True)

    def start_index(self):
        return self.start_combo.currentIndex()

    def pages_per_student(self):
        return self.pages.value()

    def panel_mode(self) -> int:
        return int(self.panel_combo.currentData() or 0)


class BatchSession:
    """按“每人固定页数”把连续拍摄/扫描的文件切成学生组。"""

    def __init__(self, exam: dict, students: list, start_index: int, pages_per_student: int,
                 source: str, panel_mode: int = 0):
        self.exam = exam
        self.students = students
        self.index = start_index
        self.pages_per_student = pages_per_student
        self.source = source
        self.panel_mode = int(panel_mode or 0)
        self.buffer = []
        self.buffer_pages = []
        self.archived_pages = 0
        self.archived_students = 0

    @property
    def current_student(self):
        if 0 <= self.index < len(self.students):
            return self.students[self.index]
        return None

    @property
    def finished(self):
        return self.index >= len(self.students)

    @staticmethod
    def _page_weight(path, panel_mode: int = 0) -> int:
        """一面按实际逻辑页数计数：指定切分页数时按设置，自动时检测 1/2/3 页。"""
        if panel_mode:
            return max(1, int(panel_mode))
        try:
            img = iu.imread(path)
            if img is None:
                return 1
            return max(1, len(cv_engine.split_panels(cv_engine.crop_paper(img))))
        except Exception:
            return 1

    def take(self, paths):
        """接收新面，返回已经满组的 (sid, pages, name) 列表。"""
        for p in paths:
            self.buffer.append(str(p))
            self.buffer_pages.append(self._page_weight(p, self.panel_mode))
        groups = []
        while not self.finished:
            total, n = 0, 0
            while n < len(self.buffer) and total < self.pages_per_student:
                weight = self.buffer_pages[n]
                if total > 0 and total + weight > self.pages_per_student:
                    break
                total += weight
                n += 1
            if total < self.pages_per_student:
                break
            chunk = self.buffer[:n]
            del self.buffer[:n]
            del self.buffer_pages[:n]
            s = self.current_student
            groups.append((s["id"], chunk, s["name"]))
            self.index += 1
        return groups

    def status_text(self):
        buffered = sum(self.buffer_pages)
        sheets = len(self.buffer)
        done = f"已归档 {self.archived_students} 人 / {self.archived_pages} 页"
        if self.finished:
            extra = f"；名单已拍完，另余 {sheets} 面未归档" if self.buffer else ""
            return f"名单已全部拍完。{done}{extra}"
        s = self.current_student
        return (f"当前：{s['name']}，已接收 {sheets} 面（折合 {buffered}/{self.pages_per_student} 页）；"
                f"{done}，后续还有 {len(self.students) - self.index - 1} 人")


class PanelChoiceDialog(QDialog):
    """文件夹等整面源图的切分设置：每一面切成几页。"""

    def __init__(self, parent, face_count: int, title: str = "切分设置"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(460, 210)
        lay = QVBoxLayout(self)
        head = QLabel("每面切成几页")
        head.setObjectName("CardTitle")
        lay.addWidget(head)
        lay.addWidget(common.hint(
            "导入的是整面图片时，请选择这一面实际拼了几页；整批版面一致时直接指定 1/2/3，"
            "不确定时用自动检测。"))
        self.panel_combo = QComboBox()
        self.panel_combo.addItem("自动检测（推荐）", 0)
        self.panel_combo.addItem("每面 1 页（不切分）", 1)
        self.panel_combo.addItem("每面 2 页", 2)
        self.panel_combo.addItem("每面 3 页", 3)
        lay.addWidget(self.panel_combo)
        self.info = common.hint(f"本次共 {face_count} 面源图。")
        lay.addWidget(self.info)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        btn_cancel = common.button("取消")
        btn_ok = common.primary("继续导入")
        row.addWidget(btn_cancel)
        row.addWidget(btn_ok)
        lay.addLayout(row)
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self.accept)

    def panel_mode(self) -> int:
        return int(self.panel_combo.currentData() or 0)


class PdfImportDialog(QDialog):
    """PDF 批量导入设置：一个 PDF 通常包含全班试卷，按每人页数连续分组。"""

    def __init__(self, parent, exam: dict, file_count: int, page_count: int):
        super().__init__(parent)
        self.setWindowTitle("PDF 批量导入设置")
        self.resize(640, 380)
        self.exam = exam
        self.file_count = file_count
        self.page_count = page_count
        self.students = db.list_students(exam.get("class_id"))

        lay = QVBoxLayout(self)
        title = QLabel("PDF 批量导入：按全班名单连续分组")
        title.setObjectName("CardTitle")
        lay.addWidget(title)
        lay.addWidget(common.hint(
            "一份 PDF 里的页面会按“学生 1 全部页 → 学生 2 全部页”的顺序连续分配，"
            "默认覆盖名单中的全部学生；不需要给整份 PDF 只指定一名学生。"))

        form = QHBoxLayout()
        form.addWidget(QLabel("起始学生"))
        self.start_combo = QComboBox()
        self.start_combo.setMinimumWidth(220)
        for s in self.students:
            self.start_combo.addItem(f"{s['name']}（{s['sno'] or '无学号'}）", s["id"])
        form.addWidget(self.start_combo)
        form.addSpacing(12)
        form.addWidget(QLabel("每位学生页数"))
        self.pages = QSpinBox()
        self.pages.setRange(1, 50)
        self.pages.setValue(max(1, int(exam.get("template_page_count") or 1)))
        self.pages.setSuffix(" 页")
        self.pages.setToolTip("按本次试卷实际页数设置；6 页表示第 1–6 页归学生 1，第 7–12 页归学生 2。")
        form.addWidget(self.pages)
        lay.addLayout(form)

        panel_row = QHBoxLayout()
        panel_row.addWidget(QLabel("每面 PDF 切成几页"))
        self.panel_combo = QComboBox()
        self.panel_combo.addItem("自动检测（推荐）", 0)
        self.panel_combo.addItem("每面 1 页（不切分）", 1)
        self.panel_combo.addItem("每面 2 页", 2)
        self.panel_combo.addItem("每面 3 页", 3)
        self.panel_combo.setMinimumWidth(220)
        self.panel_combo.setToolTip(
            "扫描时一面拼了几页就选几页。整批 PDF 版面一致时建议直接指定 2 或 3，"
            "避免个别面自动判断不同导致切分不一致。")
        panel_row.addWidget(self.panel_combo)
        panel_row.addStretch(1)
        lay.addLayout(panel_row)

        self.preview = common.hint("")
        lay.addWidget(self.preview)
        lay.addStretch(1)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_cancel = common.button("取消")
        self.btn_start = common.primary("开始导入")
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_start)
        lay.addLayout(btns)
        self.start_combo.currentIndexChanged.connect(self.update_preview)
        self.pages.valueChanged.connect(self.update_preview)
        self.panel_combo.currentIndexChanged.connect(self.update_preview)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_start.clicked.connect(self.accept)
        self._select_default()
        self.update_preview()

    def _select_default(self):
        # PDF 通常从全班第一人开始扫描，默认从名单第一位连续分配；
        # 若从中间开始，可在下拉框里改。
        if self.students:
            self.start_combo.setCurrentIndex(0)

    def update_preview(self, *_):
        if not self.students:
            self.preview.setText("该班级还没有学生，请先在“学生名单”添加。")
            self.btn_start.setEnabled(False)
            return
        remain = len(self.students) - self.start_combo.currentIndex()
        pp = self.pages.value()
        panel = self.panel_combo.currentData()
        if panel:
            logical = self.page_count * int(panel)
            panel_text = f"共 {self.page_count} 面 PDF，按每面 {panel} 页切分，约 {logical} 个逻辑页。"
        else:
            panel_text = f"共 {self.page_count} 面 PDF，将自动识别每面包含 1/2/3 页。"
        need = remain * pp
        text = (f"{self.file_count} 个 PDF，{panel_text}\n"
                f"从「{self.start_combo.currentText()}」起共 {remain} 人，每人 {pp} 页，"
                f"需要 {need} 个逻辑页。")
        if panel and logical < need:
            text += f"\n注意：页数不足，最后 {need - logical} 页对应不到学生，将只导入完整分组。"
        elif panel and logical > need:
            text += f"\n注意：页数多出 {logical - need} 页，超出的页面不会自动归档。"
        existing = 0
        for s in self.students[self.start_combo.currentIndex():]:
            if db.list_images(self.exam["id"], s["id"]):
                existing += 1
        if existing:
            text += (f"\n注意：从起始学生起有 {existing} 人已有图像。导入不会删除旧图，"
                     "会从旧页之后追加页码，可能与模板页序错位；建议先清理这些学生的旧图像。")
        self.preview.setText(text)
        self.btn_start.setEnabled(True)

    def start_index(self) -> int:
        return self.start_combo.currentIndex()

    def pages_per_student(self) -> int:
        return self.pages.value()

    def panel_mode(self) -> int:
        return int(self.panel_combo.currentData() or 0)


class BatchImportDialog(QDialog):
    """批量导入：文件夹/PDF。文件夹一行对应一名学生/一份 PDF，PDF 批量导入按学生页序预分配。"""

    def __init__(self, parent, exam: dict, entries: list, title: str = "批量导入",
                 hint: str = "", unit: str = "页"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 560)
        self.exam = exam
        self.entries = entries
        self.students = db.list_students(exam.get("class_id"))
        self.result_groups = []
        self.unit = unit
        self._auto = {}

        lay = QVBoxLayout(self)
        title_lab = QLabel(title)
        title_lab.setObjectName("CardTitle")
        lay.addWidget(title_lab)
        lay.addWidget(common.hint(
            hint or "按文件名自动匹配学号/姓名；未匹配的行请在“归属学生”列手动选择，或在下方统一指派。"
            "导入时同一学生的多页会按顺序编号。"))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["文件 / 来源", f"{unit}数", "归属学生"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        lay.addWidget(self.table, 1)

        assign_row = QHBoxLayout()
        assign_row.addWidget(QLabel("未匹配的行统一指派给："))
        self.bulk_combo = QComboBox()
        self.bulk_combo.setMinimumWidth(220)
        self.bulk_combo.addItem("（不指派）", None)
        for s in self.students:
            self.bulk_combo.addItem(f"{s['name']}（{s['sno'] or '无学号'}）", s["id"])
        assign_row.addWidget(self.bulk_combo)
        self.btn_bulk = common.button("应用到未匹配行")
        assign_row.addWidget(self.btn_bulk)
        assign_row.addStretch(1)
        lay.addLayout(assign_row)

        self.summary = common.hint("")
        lay.addWidget(self.summary)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_ok = common.primary("开始导入")
        self.btn_cancel = common.button("取消")
        btns.addWidget(self.btn_ok)
        btns.addWidget(self.btn_cancel)
        lay.addLayout(btns)
        self.btn_ok.clicked.connect(self._ok)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_bulk.clicked.connect(self.apply_bulk)
        self._build()

    def _build(self):
        self.table.setRowCount(len(self.entries))
        for i, e in enumerate(self.entries):
            it = QTableWidgetItem(e["label"])
            it.setToolTip(e.get("tip", ""))
            self.table.setItem(i, 0, it)
            self.table.setItem(i, 1, QTableWidgetItem(str(len(e["pages"]))))
            combo = QComboBox()
            combo.addItem("（跳过）", None)
            for s in self.students:
                combo.addItem(f"{s['name']}（{s['sno'] or '无学号'}）", s["id"])
            # PDF 连续页分组已经预先算好归属，直接选中；文件夹导入仍按文件名匹配。
            sid = e.get("student_id")
            if sid:
                idx = combo.findData(sid)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            else:
                matched = _auto_match_student(e.get("match_key") or e["label"], self.students)
                if matched:
                    idx = combo.findData(matched)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
            self.table.setCellWidget(i, 2, combo)
            combo.currentIndexChanged.connect(self.refresh_summary)
        self.refresh_summary()

    def apply_bulk(self):
        sid = self.bulk_combo.currentData()
        if sid is None:
            common.warn(self, "请先在“统一指派”里选择学生")
            return
        for i in range(self.table.rowCount()):
            combo = self.table.cellWidget(i, 2)
            if combo and combo.currentData() is None:
                idx = combo.findData(sid)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
        self.refresh_summary()

    def refresh_summary(self, *_):
        chosen = sum(1 for i in range(self.table.rowCount())
                     if self.table.cellWidget(i, 2) and self.table.cellWidget(i, 2).currentData())
        pages = sum(len(self.entries[i]["pages"]) for i in range(self.table.rowCount())
                    if self.table.cellWidget(i, 2) and self.table.cellWidget(i, 2).currentData())
        self.summary.setText(f"已指定 {chosen}/{self.table.rowCount()} 份来源，共 {pages} {self.unit}；"
                             "未指定的行将跳过。")

    def _ok(self):
        self.result_groups = []
        for i, e in enumerate(self.entries):
            combo = self.table.cellWidget(i, 2)
            sid = combo.currentData() if combo else None
            if sid:
                self.result_groups.append((sid, e["pages"], e["label"]))
        if not self.result_groups:
            common.warn(self, "请至少指定一份来源归属的学生")
            return
        self.accept()


class BatchDeleteDialog(QDialog):
    """批量删除答卷图像：列出本场考试所有学生的已归档页面，可多选删除。"""

    def __init__(self, parent, exam: dict, preselect_ids=None):
        super().__init__(parent)
        self.exam = exam
        self.setWindowTitle("批量删除答卷图像")
        self.resize(620, 540)
        lay = QVBoxLayout(self)
        title = QLabel("批量删除答卷图像")
        title.setObjectName("CardTitle")
        lay.addWidget(title)
        lay.addWidget(common.hint(
            "可按住 Ctrl/Shift 多选；删除会同时删除归档图像、缩略图和对应页的评分记录，不可恢复。"
            "导入错误的整批试卷可先“全选”再删除。"))
        self.list = QListWidget()
        self.list.setObjectName("PlainList")
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lay.addWidget(self.list, 1)
        self.total_count = 0
        wanted = set(preselect_ids or [])
        first_selected = None
        for s in db.list_students(exam.get("class_id")):
            for img in db.list_images(exam["id"], s["id"]):
                item = QListWidgetItem(
                    f"{s['name']}　第 {img['page_no']} 页　{img.get('created_at', '')}")
                item.setData(Qt.UserRole, {**img, "student_name": s["name"]})
                self.list.addItem(item)
                self.total_count += 1
                if img["id"] in wanted:
                    item.setSelected(True)
                    if first_selected is None:
                        first_selected = item
        if not self.total_count:
            self.list.addItem(QListWidgetItem("本场考试还没有已归档的答卷图像"))
        if first_selected is not None:
            self.list.scrollToItem(first_selected)
        self.summary = common.hint("")
        lay.addWidget(self.summary)
        btns = QHBoxLayout()
        self.btn_all = common.button("全选")
        self.btn_clear = common.button("取消选择")
        btns.addWidget(self.btn_all)
        btns.addWidget(self.btn_clear)
        btns.addStretch(1)
        self.btn_cancel = common.button("取消")
        self.btn_del = common.primary("删除选中")
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_del)
        lay.addLayout(btns)
        self.btn_all.clicked.connect(self.list.selectAll)
        self.btn_clear.clicked.connect(self.list.clearSelection)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_del.clicked.connect(self._ok)
        self.list.itemSelectionChanged.connect(self._update_summary)
        self._update_summary()

    def _update_summary(self, *_):
        n = len(self.list.selectedItems())
        self.summary.setText(f"共 {self.total_count} 页，已选 {n} 页。")
        self.btn_del.setEnabled(n > 0)

    def _ok(self):
        if not self.selected_images():
            common.warn(self, "请先选择要删除的页面")
            return
        self.accept()

    def selected_images(self) -> list:
        return [item.data(Qt.UserRole) for item in self.list.selectedItems()
                if isinstance(item.data(Qt.UserRole), dict)]


class PhoneDialog(QDialog):
    """手机扫码批量拍照：只扫一次码，连续上传，全部学生按页数自动分组。"""
    files_ready = Signal(list)

    def __init__(self, parent=None, pages_per_student=1, start_name="", student_count=0):
        super().__init__(parent)
        self.setWindowTitle("手机扫码批量拍照（同一 Wi-Fi）")
        self.resize(540, 690)
        self.server = PhoneCaptureServer(temp_dir() / "phone")
        self.pages_per_student = pages_per_student
        self.student_count = student_count
        self.received_count = 0
        lay = QVBoxLayout(self)
        title = QLabel("扫描一次二维码，连续拍完所有学生")
        title.setObjectName("CardTitle")
        lay.addWidget(title)
        lay.addWidget(common.hint(
            f"从 {start_name or '第一名学生'} 开始，每 {pages_per_student} 个逻辑页自动归一名学生；"
            f"名单共 {student_count} 人。手机端每次拍一整面，拍完由电脑端统一切分；"
            "也可从相册一次性选多面。"))
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.qr, 1)
        self.url_edit = QLineEdit()
        self.url_edit.setReadOnly(True)
        lay.addWidget(self.url_edit)
        row = QHBoxLayout()
        self.btn_copy = common.button("复制地址")
        self.btn_stop = common.button("结束接收")
        row.addStretch(1)
        row.addWidget(self.btn_copy)
        row.addWidget(self.btn_stop)
        lay.addLayout(row)
        self.batch_status = common.hint("")
        lay.addWidget(self.batch_status)
        self.auto_clean = QCheckBox("归档成功后自动删除手机原图（推荐）")
        self.auto_clean.setChecked(True)
        self.auto_clean.setToolTip(
            "手机原图只在接收/分组时使用；归档到学生答卷后删除原图和缩略图，不影响已保存的答卷。"
            "如需保留手机原始大图，请取消勾选。")
        lay.addWidget(self.auto_clean)
        self.status = common.hint("")
        lay.addWidget(self.status)
        lay.addWidget(common.hint(
            "提示：手机与电脑需在同一局域网，请只用一台手机按顺序上传；"
            "软件关闭或点“结束接收”后服务立即停止；仅本次随机地址可上传。"))
        self.btn_copy.clicked.connect(self.copy_url)
        self.btn_stop.clicked.connect(self.stop)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.start()

    def start(self):
        try:
            url = self.server.start(0)
        except Exception as e:
            common.error(self, f"启动拍照服务失败：{e}")
            self.qr.setText("服务启动失败")
            return
        self.url_edit.setText(url)
        try:
            import qrcode
            img = qrcode.make(url)
            img_path = temp_dir() / "qr.png"
            img.save(img_path)
            self.qr.setPixmap(QPixmap(str(img_path)).scaled(300, 300, Qt.KeepAspectRatio,
                                                           Qt.SmoothTransformation))
        except Exception:
            self.qr.setText("二维码生成失败，请手动输入地址")
        self.status.setText("服务已启动，等待手机上传第 1 面…")
        self.timer.start(1000)

    def poll(self):
        files = self.server.pop_received()
        if files:
            self.received_count += len(files)
            self.status.setText(f"本次已接收 {self.received_count} 面，正在归档…")
            self.files_ready.emit(files)

    def set_batch_status(self, text: str):
        self.batch_status.setText(text)
        self.status.setText(f"本次已接收 {self.received_count} 面。")

    def copy_url(self):
        QGuiApplication.clipboard().setText(self.url_edit.text())
        self.status.setText("地址已复制，可发送到手机浏览器打开")

    def stop(self):
        self.timer.stop()
        self.server.stop()
        self.status.setText("接收服务已停止")
        self.accept()

    def closeEvent(self, e):
        self.timer.stop()
        self.server.stop()
        super().closeEvent(e)


class CapturePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setAcceptDrops(True)
        self._batch = None
        self._batch_status_cb = None
        self._batch_cleanup = False
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(12)
        root.addWidget(common.page_title(
            "试卷录入", "拍照/扫描：每面拍一整面，按面连续采集；切分页数在采集设置中统一选定。"
            "单份图片绑定当前学生；文件夹/PDF 按名单分组"))

        card = common.card()
        top = QHBoxLayout()
        top.addWidget(common.card_title("采集对象"))
        self.exam_combo = QComboBox()
        self.exam_combo.setMinimumWidth(260)
        top.addWidget(self.exam_combo)
        self.student_search = QLineEdit()
        self.student_search.setPlaceholderText("搜索姓名或学号…")
        self.student_search.setClearButtonEnabled(True)
        self.student_search.setMinimumWidth(150)
        self.student_search.setMaximumWidth(210)
        top.addWidget(self.student_search)
        self.student_combo = QComboBox()
        self.student_combo.setMinimumWidth(180)
        top.addWidget(self.student_combo)
        top.addStretch(1)
        card.layout().addLayout(top)

        btns = QHBoxLayout()
        self.btn_phone = common.primary("手机扫码拍照")
        self.btn_camera = common.button("摄像头拍照")
        self.btn_scan = common.button("扫描仪扫描")
        self.btn_files = common.button("导入图片")
        self.btn_paste = common.button("粘贴剪贴板")
        self.btn_batch = common.button("批量导入 ▾")
        self.btn_phone.setToolTip("整面连续拍照；拍完在切分设置里选择每面几页")
        self.btn_camera.setToolTip("整面连续拍摄；单页补拍请用“导入图片”")
        self.btn_scan.setToolTip("整面连续扫描；按名单自动分组")
        self.btn_files.setToolTip("单份导入：可一次选同一学生的多面，导入前确认学生")
        self.btn_paste.setToolTip("单份：粘贴截图后选择归属学生")
        self.btn_batch.setToolTip("“从文件夹”按文件名匹配学生；“从 PDF”按全班页序连续分组")
        for b in (self.btn_phone, self.btn_camera, self.btn_scan,
                  self.btn_files, self.btn_paste, self.btn_batch):
            btns.addWidget(b)
        btns.addStretch(1)
        card.layout().addLayout(btns)

        self.batch_menu = QMenu(self)
        self.batch_menu.setMinimumWidth(240)
        self.batch_menu.setStyleSheet("QMenu::item { padding: 6px 26px 6px 16px; }")
        self.act_folder = self.batch_menu.addAction("从文件夹批量导入")
        self.act_pdf = self.batch_menu.addAction("从 PDF 批量导入")
        self.btn_batch.setMenu(self.batch_menu)

        body = QHBoxLayout()
        body.setSpacing(12)
        list_card = common.card()
        list_card.setMaximumWidth(340)
        lhead = QHBoxLayout()
        lhead.addWidget(common.card_title("该生答卷图像"))
        lhead.addStretch(1)
        list_card.layout().addLayout(lhead)
        self.img_list = QListWidget()
        self.img_list.setObjectName("PlainList")
        self.img_list.setIconSize(QSize(64, 90))
        self.img_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.img_list.setToolTip("可按住 Ctrl/Shift 多选，再转移或批量删除")
        list_card.layout().addWidget(self.img_list, 1)
        actions = QHBoxLayout()
        self.btn_transfer = common.button("转给其他学生")
        self.btn_transfer.setToolTip("选中一页或多页，一起转到另一名学生")
        self.btn_del_batch = common.button("批量删除")
        self.btn_del_batch.setToolTip("打开全考试图像列表，可多选后删除导入错误的试卷")
        self.btn_delimg = common.button("删除本页")
        self.btn_delimg.setToolTip("删除列表中当前选中的这一页")
        actions.addWidget(self.btn_transfer)
        actions.addWidget(self.btn_del_batch)
        actions.addWidget(self.btn_delimg)
        list_card.layout().addLayout(actions)
        self.quality = common.hint("")
        list_card.layout().addWidget(self.quality)
        body.addWidget(list_card)

        view_card = common.card()
        vhead = QHBoxLayout()
        vhead.addWidget(common.card_title("预览"))
        vhead.addStretch(1)
        vhead.addWidget(common.hint("滚轮缩放 · 拖拽平移"))
        view_card.layout().addLayout(vhead)
        self.view = ImageView()
        view_card.layout().addWidget(self.view, 1)
        body.addWidget(view_card, 1)
        card.layout().addLayout(body, 1)
        root.addWidget(card, 1)
        self.info = common.hint("")
        bottom = QHBoxLayout()
        bottom.addWidget(self.info, 1)
        self.btn_clean_phone = common.button("清理手机原图")
        self.btn_clean_phone.setToolTip(
            "删除 data/images/_inbox/phone 中尚未清理的手机原图与缩略图；"
            "已归档到学生答卷的图像不受影响。")
        bottom.addWidget(self.btn_clean_phone)
        root.addLayout(bottom)

        self.exam_combo.currentIndexChanged.connect(self.on_exam_changed)
        self.student_search.textChanged.connect(self.filter_students)
        self.student_combo.currentIndexChanged.connect(self.refresh_images)
        self.img_list.currentRowChanged.connect(self.show_selected)
        self.btn_files.clicked.connect(self.import_files)
        self.act_folder.triggered.connect(self.import_folder)
        self.act_pdf.triggered.connect(self.import_pdf)
        self.btn_phone.clicked.connect(self.import_phone)
        self.btn_camera.clicked.connect(self.import_camera)
        self.btn_scan.clicked.connect(self.import_scan)
        self.btn_paste.clicked.connect(self.import_clipboard)
        self.btn_delimg.clicked.connect(self.delete_image)
        self.btn_del_batch.clicked.connect(self.delete_images_batch)
        self.btn_transfer.clicked.connect(self.transfer_current)
        self.btn_clean_phone.clicked.connect(self.clean_phone_inbox)
        self._update_phone_clean_tip()
        self.refresh_exams()

    # ---------- 状态刷新 ----------
    def refresh_exams(self):
        keep = self.exam_combo.currentData()
        common.fill_exams(self.exam_combo, empty_text="请选择考试", keep=keep)
        self.on_exam_changed()

    def on_exam_changed(self):
        self.student_search.blockSignals(True)
        self.student_search.clear()
        self.student_search.blockSignals(False)
        self.filter_students()

    def filter_students(self):
        exam = self.current_exam()
        keep = self.student_combo.currentData()
        keyword = self.student_search.text().strip()
        self.student_combo.blockSignals(True)
        self.student_combo.clear()
        if exam:
            students = db.list_students(exam.get("class_id"), keyword=keyword)
            for s in students:
                self.student_combo.addItem(f"{s['name']}（{s['sno'] or '无学号'}）", s["id"])
            if keep is not None:
                idx = self.student_combo.findData(keep)
                if idx >= 0:
                    self.student_combo.setCurrentIndex(idx)
                elif self.student_combo.count() > 0:
                    self.student_combo.setCurrentIndex(0)
            elif self.student_combo.count() > 0:
                self.student_combo.setCurrentIndex(0)
        self.student_combo.blockSignals(False)
        self.refresh_images()
        if keyword and self.student_combo.count() == 0:
            self.info.setText(f"没有匹配「{keyword}」的学生，请检查姓名或学号。")

    def current_exam(self):
        eid = self.exam_combo.currentData()
        return db.get_exam(eid) if eid else None

    def current_student(self):
        return self.student_combo.currentData()

    def refresh_images(self):
        self.img_list.clear()
        exam, sid = self.current_exam(), self.current_student()
        if not exam or not sid:
            self.view.set_image(None)
            self.info.setText("请先选择考试与学生，再采集答卷图像（每次采集自动绑定到该生）。")
            return
        images = db.list_images(exam["id"], sid)
        for img in images:
            item = QListWidgetItem(f"第 {img['page_no']} 页　{img['created_at']}")
            item.setData(Qt.UserRole, img)
            thumb = img.get("thumb_path") or ""
            if thumb and Path(thumb).exists():
                item.setIcon(QIcon(thumb))
            self.img_list.addItem(item)
        self.info.setText(f"已绑定 {len(images)} 页图像；多页答卷识别时按页码逐页处理，所有页都会参与评分。")
        if images:
            self.img_list.setCurrentRow(0)
        else:
            self.view.set_image(None)
            self.quality.setText("")

    def show_selected(self):
        row = self.img_list.currentRow()
        if row < 0:
            return
        path = self.img_list.item(row).data(Qt.UserRole)
        if isinstance(path, dict):
            path = path.get("path", "")
        self.view.set_image(path)
        img = iu.imread(path)
        if img is not None:
            from ..cv_engine import quality_hint
            self.quality.setText(quality_hint(img))

    # ---------- 采集入库 ----------
    def _archive_long_edge(self) -> int:
        """归档保留处理后的原始分辨率；只有上传 AI 时才按任务缩小。"""
        return 0

    def _make_progress(self, total: int, title: str, label: str):
        """切分/归档进度框；不提供取消，避免半批归档后页码错位。"""
        if total <= 1:
            return None
        dlg = QProgressDialog(label, "", 0, int(total), self)
        dlg.setWindowTitle(title)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setCancelButton(None)
        dlg.setValue(0)
        dlg.show()
        QApplication.processEvents()
        return dlg

    def _archive_pages(self, exam: dict, sid: int, image_paths, source_text: str = "",
                       archived_sources: list | None = None, panels: int = 0,
                       progress_cb=None) -> int:
        """把若干面源图归档到指定学生，返回新增逻辑页数。

        每个 image_path 是一面源图；先读入/裁纸，再按幅面切成逻辑页归档。
        配准、色阶增强、JPG 编码和缩略图是整条流程里最耗时的部分，按逻辑页
        并行处理；页码预分配、数据库写入仍在主线程按顺序完成，避免错页。
        progress_cb(phase, index, total)：phase=0 表示开始处理第 index 面，
        phase=1 表示已处理完 index 面；用于外部统一进度条。
        """
        existing = db.list_images(exam["id"], sid)
        page = max([i["page_no"] for i in existing], default=0)
        long_edge = self._archive_long_edge()
        total = len(image_paths)
        workers = min(8, max(2, os.cpu_count() or 4))
        pending = []           # (face_idx, page_no, dest, future)
        tasks_per_face = {}
        done_faces = 0
        bad_faces = set()
        added_pages = 0

        def finish_one():
            nonlocal done_faces, added_pages
            face_idx, page_no, dest, fut = pending.pop(0)
            ok, dest2, thumb = fut.result()
            if ok:
                db.add_image(exam["id"], sid, dest2, page_no, thumb)
                added_pages += 1
            else:
                bad_faces.add(face_idx)
            tasks_per_face[face_idx] = tasks_per_face.get(face_idx, 0) - 1
            if tasks_per_face[face_idx] <= 0:
                done_faces += 1
                if progress_cb:
                    progress_cb(1, done_faces, total)

        def drain(limit: int):
            while len(pending) > limit:
                finish_one()

        ex = ThreadPoolExecutor(max_workers=workers)
        try:
            for idx, f in enumerate(image_paths):
                if progress_cb:
                    progress_cb(0, idx, total)
                raw = iu.imread(f)
                if raw is None:
                    tasks_per_face[idx] = 0
                    done_faces += 1
                    if progress_cb:
                        progress_cb(1, done_faces, total)
                    continue
                try:
                    base = cv_engine.crop_paper(raw)
                    parts = cv_engine.split_panels(base, panels=panels)
                except Exception:
                    parts = [raw]
                tasks_per_face[idx] = len(parts)
                if not parts:
                    done_faces += 1
                    if progress_cb:
                        progress_cb(1, done_faces, total)
                    continue
                for panel in parts:
                    page += 1
                    tpl = iu.template_page_path(exam["id"], page)
                    dest = iu.archive_path(exam["id"], sid, page)
                    tpl_path = str(tpl) if tpl.exists() else None
                    fut = ex.submit(_prepare_archive_page, panel, dest, tpl_path, long_edge)
                    pending.append((idx, page, dest, fut))
                    # 限制同时占用的面图内存，约 3 名学生的页数。
                    drain(max(workers * 3, 12))
            drain(0)
        finally:
            ex.shutdown(wait=True)
        if archived_sources is not None:
            for idx, f in enumerate(image_paths):
                if idx not in bad_faces and tasks_per_face.get(idx, 0) == 0:
                    archived_sources.append(str(f))
        return added_pages

    def _phone_inbox_dir(self) -> Path:
        return temp_dir() / "phone"

    def _phone_inbox_files(self) -> list[Path]:
        # 只检查，不创建目录：避免程序一启动就留下空的 _inbox。
        d = IMAGE_DIR / "_inbox" / "phone"
        return [p for p in d.iterdir() if p.is_file()] if d.exists() else []

    def _clean_phone_files(self, paths) -> None:
        """只删除 phone 收件箱内、已成功归档的源图和缩略图。"""
        inbox = self._phone_inbox_dir().resolve()
        for raw in paths:
            path = Path(raw)
            try:
                if path.parent.resolve() != inbox:
                    continue
                path.unlink(missing_ok=True)
                path.with_name(path.stem + "_thumb.jpg").unlink(missing_ok=True)
            except OSError:
                pass
        self._update_phone_clean_tip()

    def _update_phone_clean_tip(self) -> None:
        files = self._phone_inbox_files()
        size_mb = sum(p.stat().st_size for p in files) / (1024 * 1024)
        self.btn_clean_phone.setToolTip(
            f"当前手机收件箱：{len(files)} 个文件，约 {size_mb:.1f} MB。\n"
            "删除后不影响已归档到学生答卷的图像。")

    def clean_phone_inbox(self):
        files = self._phone_inbox_files()
        if not files:
            common.info(self, "手机原图收件箱已经是空的。")
            self._update_phone_clean_tip()
            return
        size_mb = sum(p.stat().st_size for p in files) / (1024 * 1024)
        if not common.confirm(
                self,
                f"将删除 {len(files)} 个手机原图/缩略图，约 {size_mb:.1f} MB。\n"
                "已归档到学生答卷的图像不受影响。继续吗？",
                "清理手机原图"):
            return
        failed = 0
        for p in files:
            try:
                p.unlink()
            except OSError:
                failed += 1
        self._update_phone_clean_tip()
        common.info(self, f"已清理 {len(files) - failed} 个文件，释放约 {size_mb:.1f} MB。"
                          + (f"\n{failed} 个文件被占用，未能删除。" if failed else ""))

    def _pick_student(self, action_text: str = "开始采集"):
        """单份采集前明确选择学生；返回学生 ID，取消返回 None。"""
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return None
        if not db.list_students(exam.get("class_id")):
            common.warn(self, "该班级还没有学生，请先在“学生名单”添加")
            return None
        dlg = StudentPickerDialog(self, exam, f"{action_text}前选择学生",
                                  action_text, self.current_student())
        if not dlg.exec():
            return None
        sid = dlg.selected_id()
        if sid:
            idx = self.student_combo.findData(sid)
            if idx >= 0:
                self.student_combo.setCurrentIndex(idx)
        return sid

    def _set_student_by_id(self, sid):
        idx = self.student_combo.findData(sid)
        if idx >= 0 and self.student_combo.currentIndex() != idx:
            self.student_combo.setCurrentIndex(idx)

    def _start_batch(self, source: str):
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return None
        students = db.list_students(exam.get("class_id"))
        if not students:
            common.warn(self, "该班级还没有学生，请先在“学生名单”添加")
            return None
        dlg = BatchSetupDialog(self, exam, source, self.current_student())
        if not dlg.exec():
            return None
        if dlg.start_index() < 0:
            common.warn(self, "请先添加学生并选择起始学生")
            return None
        session = BatchSession(exam, students, dlg.start_index(),
                               dlg.pages_per_student(), source, dlg.panel_mode())
        self._batch = session
        self._batch_status_cb = None
        self._set_student_by_id(session.current_student["id"])
        self.info.setText(
            f"批量采集已开始：从 {session.current_student['name']} 起，"
            f"每位学生 {session.pages_per_student} 页；每面{'自动检测' if not session.panel_mode else '切 ' + str(session.panel_mode) + ' 页'}。")
        return session

    def _batch_add_files(self, files, source: str = "", status_cb=None,
                         cleanup_phone: bool = False) -> int:
        """批量采集：接收连续页面，满一组就自动归档到当前学生。"""
        if self._batch is None:
            return self._add_files(files, source)
        if status_cb is not None:
            self._batch_status_cb = status_cb
        b = self._batch
        groups = b.take(files)
        added_total = 0
        for sid, pages, _name in groups:
            archived = []
            added = self._archive_pages(b.exam, sid, pages, source, archived_sources=archived,
                                        panels=b.panel_mode)
            if cleanup_phone and archived:
                self._clean_phone_files(archived)
            added_total += added
            b.archived_pages += added
            if added:
                b.archived_students += 1
        if groups:
            if b.current_student:
                self._set_student_by_id(b.current_student["id"])
            else:
                self.refresh_images()
            if added_total:
                self.win.mark_dirty()
        text = b.status_text()
        self.info.setText(f"{source}：{text}")
        if self._batch_status_cb:
            self._batch_status_cb(text)
        return added_total

    def _batch_finish(self):
        b = self._batch
        if b is None:
            return
        if b.finished:
            if b.buffer:
                common.warn(self, f"名单已全部拍完，还剩 {sum(b.buffer_pages)} 页没有对应学生，"
                                  "这些页不会归档；如需保留，请检查后改用单份导入。")
            b.buffer.clear()
            b.buffer_pages.clear()
        elif b.buffer:
            s = b.current_student
            n, pp = sum(b.buffer_pages), b.pages_per_student
            if common.confirm(
                    self,
                    f"当前学生 {s['name']} 只拍了 {n}/{pp} 页，还差 {pp - n} 页。\n"
                    f"是否先把这 {n} 页归档给该生？未拍满时后续识别可能缺页。"):
                archived = []
                added = self._archive_pages(b.exam, s["id"], b.buffer, b.source,
                                            archived_sources=archived, panels=b.panel_mode)
                if self._batch_cleanup and archived:
                    self._clean_phone_files(archived)
                b.archived_pages += added
                if added:
                    b.archived_students += 1
                    self.win.mark_dirty()
            b.buffer.clear()
            b.buffer_pages.clear()
        summary = f"批量采集结束：已归档 {b.archived_students} 人，共 {b.archived_pages} 页。"
        self._batch = None
        self._batch_status_cb = None
        self._batch_cleanup = False
        self._update_phone_clean_tip()
        self.refresh_images()
        self.info.setText(summary)

    def _add_files(self, paths, source_text: str = "", sid=None, cleanup_phone=False):
        """单份导入：绑定明确指定的学生（未传 sid 时用下拉框当前学生）。"""
        exam = self.current_exam()
        sid = sid or self.current_student()
        if not exam or not sid:
            common.warn(self, "请先选择考试与学生")
            return 0
        if not exam.get("template_path"):
            common.info(self, "提示：该考试尚未绑定空白卷模板，后续自动识别需要先建立题目模板。")
        try:
            files = iu.expand_sources(paths)
        except Exception as e:
            common.error(self, f"读取失败：{e}")
            return 0
        if not files:
            return 0
        total_sheets = len(files)
        self.info.setText(f"已导入 {total_sheets} 面图片，正在切分…")
        QApplication.processEvents()
        progress = self._make_progress(
            total_sheets, "正在切分图片", f"正在切分第 1/{total_sheets} 面…")

        def on_progress(phase, idx, total):
            if progress is None:
                return
            if phase == 0:
                progress.setLabelText(f"正在切分第 {idx + 1}/{total} 面…")
            else:
                progress.setValue(idx)
            QApplication.processEvents()

        archived = []
        try:
            added = self._archive_pages(exam, sid, files, source_text,
                                        archived_sources=archived if cleanup_phone else None,
                                        progress_cb=on_progress if progress else None)
        finally:
            _clean_pdf_temp(files)
        if progress is not None:
            progress.setValue(total_sheets)
            progress.close()
        if cleanup_phone and archived:
            self._clean_phone_files(archived)
        self.refresh_images()
        if added:
            self.win.mark_dirty()
            self.info.setText(
                f"{source_text}：已导入 {total_sheets} 面，切分后归档 {added} 页，绑定当前学生。")
        return added

    def _import_groups(self, exam: dict, groups, source_text: str, panels: int = 0) -> int:
        total_sheets = sum(len(pages) for _sid, pages, _label in groups)
        action = "归档" if panels == 1 else "切分"
        unit = "页" if panels == 1 else "面"
        progress = self._make_progress(
            total_sheets, f"正在{action}答卷",
            f"正在{action}第 1/{total_sheets} {unit}…")
        state = {"done": 0}

        def on_progress(phase, idx, total):
            if progress is None:
                return
            if phase == 0:
                progress.setLabelText(
                    f"正在{action}第 {state['done'] + 1}/{total_sheets} {unit}…")
            else:
                state["done"] += 1
                progress.setValue(state["done"])
            QApplication.processEvents()

        total = 0
        for sid, pages, label in groups:
            total += self._archive_pages(exam, sid, pages, source_text, panels=panels,
                                         progress_cb=on_progress if progress else None)
        if progress is not None:
            progress.setValue(total_sheets)
            progress.close()
        self.refresh_images()
        if total:
            self.win.mark_dirty()
            if panels == 1:
                self.info.setText(f"{source_text}：{len(groups)} 名学生，已归档 {total} 页。")
            else:
                self.info.setText(
                    f"{source_text}：已导入/接收 {total_sheets} 面，"
                    f"{len(groups)} 名学生，切分后归档 {total} 页。")
        return total

    def import_files(self):
        sid = self._pick_student("导入图片")
        if not sid:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择试卷图片（同一学生的单份/多页）", "",
            "图像 (*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp)")
        if paths:
            self._add_files(paths, "图片导入", sid=sid)

    def import_folder(self):
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return
        folder = QFileDialog.getExistingDirectory(self, "选择图片文件夹（可含子文件夹）")
        if not folder:
            return
        root = Path(folder)
        files = sorted([f for f in root.rglob("*") if f.is_file() and f.suffix.lower() in iu.IMG_EXTS])
        pdfs = sorted([f for f in root.rglob("*") if f.is_file() and f.suffix.lower() == ".pdf"])
        if not files and not pdfs:
            common.warn(self, "该文件夹里没有可导入的图片或 PDF")
            return
        entries = []
        pdf_pages = []
        for f in files:
            try:
                rel = str(f.relative_to(root))
            except Exception:
                rel = f.name
            entries.append({"label": rel, "match_key": rel, "pages": [str(f)], "tip": str(f)})
        if pdfs:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for f in pdfs:
                    try:
                        pages = iu.pdf_to_images(f, dpi=150)
                    except Exception as e:
                        common.error(self, f"{f.name} 解析失败：{e}")
                        continue
                    try:
                        rel = str(f.relative_to(root))
                    except Exception:
                        rel = f.name
                    if pages:
                        pdf_pages.extend(pages)
                        entries.append({"label": rel, "match_key": rel, "pages": pages,
                                        "tip": f"PDF，共 {len(pages)} 页"})
            finally:
                QApplication.restoreOverrideCursor()
        panel_dlg = PanelChoiceDialog(self, len(entries), "文件夹切分设置")
        if not panel_dlg.exec():
            _clean_pdf_temp(pdf_pages)
            return
        panels = panel_dlg.panel_mode()
        dlg = BatchImportDialog(self, exam, entries, "批量导入文件夹", unit="面")
        try:
            if dlg.exec():
                self._import_groups(exam, dlg.result_groups, "文件夹批量导入", panels=panels)
        finally:
            _clean_pdf_temp(pdf_pages)

    def import_pdf(self):
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return
        students = db.list_students(exam.get("class_id"))
        if not students:
            common.warn(self, "该班级还没有学生，请先在“学生名单”添加")
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择 PDF 试卷（一份 PDF 可包含全班学生，按页顺序连续分组）",
            "", "PDF (*.pdf)")
        if not paths:
            return
        paths = sorted(paths, key=lambda p: Path(p).name)

        QApplication.setOverrideCursor(Qt.WaitCursor)
        loaded_pages = []
        try:
            for p in paths:
                try:
                    pages = iu.pdf_to_images(p, dpi=150)
                except Exception as e:
                    common.error(self, f"{Path(p).name} 解析失败：{e}")
                    continue
                loaded_pages.extend(pages)
        finally:
            QApplication.restoreOverrideCursor()
        if not loaded_pages:
            common.error(self, "PDF 没有可用页面")
            return

        dlg = PdfImportDialog(self, exam, len(paths), len(loaded_pages))
        if not dlg.exec():
            _clean_pdf_temp(loaded_pages)
            return
        pp = dlg.pages_per_student()

        # 导入阶段只读取 PDF 页，不在设置窗口前切分；用户确认后再按选定幅面
        # 逐面切分，并显示进度。
        self.info.setText(f"已读取 {len(loaded_pages)} 面 PDF，正在按设置切分…")
        QApplication.processEvents()
        progress = self._make_progress(
            len(loaded_pages), "正在切分 PDF 幅面",
            f"正在切分第 1/{len(loaded_pages)} 面…")
        split_root = IMAGE_DIR / "_pdf_tmp" / f"split_{uuid.uuid4().hex[:8]}"
        split_root.mkdir(parents=True, exist_ok=True)
        logical = []
        try:
            for i, p in enumerate(loaded_pages):
                if progress is not None:
                    progress.setLabelText(
                        f"正在切分第 {i + 1}/{len(loaded_pages)} 面，已生成 {len(logical)} 页…")
                    progress.setValue(i)
                    QApplication.processEvents()
                img = iu.imread(p)
                if img is None:
                    continue
                try:
                    parts = cv_engine.split_panels(cv_engine.crop_paper(img),
                                                   panels=dlg.panel_mode())
                except Exception:
                    parts = [img]
                for j, part in enumerate(parts):
                    dest = split_root / f"p{i + 1:03d}_{j + 1}.jpg"
                    if iu.imwrite(dest, part, quality=90):
                        logical.append(str(dest))
        finally:
            if progress is not None:
                progress.setValue(len(loaded_pages))
                progress.close()
        _clean_pdf_temp(loaded_pages)
        if not logical:
            shutil.rmtree(split_root, ignore_errors=True)
            common.error(self, "PDF 页面切分失败")
            return
        self.info.setText(
            f"PDF 切分完成：{len(loaded_pages)} 面 → {len(logical)} 页，正在分组…")
        QApplication.processEvents()
        start = dlg.start_index()
        entries, leftover, overflow = [], 0, 0
        for offset in range(0, len(logical), pp):
            chunk = logical[offset:offset + pp]
            idx = start + offset // pp
            if idx >= len(students):
                overflow += len(chunk)
                continue
            if len(chunk) < pp:
                leftover += len(chunk)
                continue
            s = students[idx]
            entries.append({
                "label": f"{s['name']}（第 {offset + 1}–{offset + len(chunk)} 页）",
                "match_key": s["name"],
                "student_id": s["id"],
                "pages": chunk,
                "tip": f"{len(chunk)} 个逻辑页",
            })
        if not entries:
            shutil.rmtree(split_root, ignore_errors=True)
            common.error(self,
                         f"共切出 {len(logical)} 个逻辑页，不足以按每人 {pp} 页分组。\n"
                         "请检查“每面 PDF 切成几页”和“每位学生页数”。")
            return

        hint = (f"已按连续页预分配：第 1–{pp} 页→第一位学生，"
                f"第 {pp + 1}–{pp * 2} 页→第二位，依此类推。可逐行改归属或跳过。")
        if leftover or overflow:
            hint += f"\n注意：{leftover} 页不足一组，{overflow} 页超出名单范围，这些页未加入导入表。"
        dlg2 = BatchImportDialog(self, exam, entries, "PDF 批量导入", hint=hint)
        if not dlg2.exec():
            shutil.rmtree(split_root, ignore_errors=True)
            return
        total = self._import_groups(exam, dlg2.result_groups, "PDF 批量导入", panels=1)
        shutil.rmtree(split_root, ignore_errors=True)
        if total:
            common.info(self,
                        f"PDF 批量导入完成：{len(dlg2.result_groups)} 名学生，共归档 {total} 页。"
                        + (f"\n另有 {leftover + overflow} 个逻辑页因不足一组或超出名单未导入。"
                           if leftover or overflow else ""))

    def import_phone(self):
        session = self._start_batch("手机扫码批量拍照")
        if not session:
            return
        dlg = PhoneDialog(self, session.pages_per_student,
                          session.current_student["name"], len(session.students))
        self._batch_cleanup = dlg.auto_clean.isChecked()
        dlg.files_ready.connect(
            lambda files: self._batch_add_files(
                files, "手机拍照", dlg.set_batch_status,
                cleanup_phone=dlg.auto_clean.isChecked()))
        dlg.set_batch_status(session.status_text())
        dlg.exec()
        self._batch_cleanup = dlg.auto_clean.isChecked()
        self._batch_finish()

    def import_camera(self):
        session = self._start_batch("摄像头批量拍摄")
        if not session:
            return
        dlg = CameraDialog(self, batch_mode=True, batch_text=session.status_text())
        dlg.page_captured.connect(
            lambda path: self._batch_add_files([path], "摄像头连续拍摄",
                                               dlg.set_batch_status))
        dlg.exec()
        self._batch_finish()

    def import_scan(self):
        session = self._start_batch("扫描仪批量扫描")
        if not session:
            return
        while not session.finished:
            try:
                paths = scanner.scan_one_page(temp_dir() / "scan")
            except Exception as e:
                common.error(self, f"扫描失败：{e}\n\n请确认扫描仪已连接并安装了 WIA 驱动，或改用手机拍照。")
                break
            self._batch_add_files(paths, "扫描仪连续扫描")
            if session.finished:
                break
            if not common.confirm(
                    self, f"{session.status_text()}\n\n继续扫描下一面？（选择“是”继续，“否”结束批量扫描）",
                    "继续批量扫描"):
                break
        self._batch_finish()

    def import_clipboard(self):
        img = QApplication.clipboard().image()
        if img.isNull():
            common.warn(self, "剪贴板中没有图片。可先截图（Win+Shift+S）再点此按钮。")
            return
        sid = self._pick_student("粘贴剪贴板")
        if not sid:
            return
        path = temp_dir() / f"clip_{time.strftime('%H%M%S')}.png"
        img.save(str(path))
        self._add_files([str(path)], "剪贴板粘贴", sid=sid)

    def transfer_current(self):
        """把选中的一页或多页转到另一名学生，用于“不是该生试卷”的纠正。"""
        exam, sid = self.current_exam(), self.current_student()
        if not exam or not sid:
            common.warn(self, "请先选择考试与学生")
            return
        images = db.list_images(exam["id"], sid)
        rows = sorted({self.img_list.row(it) for it in self.img_list.selectedItems()
                       if self.img_list.row(it) >= 0})
        if not rows and self.img_list.currentRow() >= 0:
            rows = [self.img_list.currentRow()]
        rows = [r for r in rows if r < len(images)]
        if not rows:
            common.warn(self, "请先在图像列表选择要转移的页面")
            return
        picked = [images[r] for r in rows]
        dlg = StudentPickerDialog(
            self, exam,
            f"选中的 {len(picked)} 页不是该生试卷？请选择正确学生",
            "转移", sid)
        if not dlg.exec():
            return
        target = dlg.selected_id()
        if not target or target == sid:
            common.warn(self, "目标学生与当前学生相同，未转移")
            return
        target_imgs = db.list_images(exam["id"], target)
        next_page = max([i["page_no"] for i in target_imgs], default=0) + 1
        moved = 0
        for img in picked:
            dest = iu.archive_path(exam["id"], target, next_page)
            old = Path(img["path"])
            try:
                if old.exists():
                    old.replace(dest)
                else:
                    common.warn(self, "有原图像文件不存在，仅转移数据库记录")
            except Exception:
                try:
                    import shutil
                    shutil.copy2(old, dest)
                    old.unlink(missing_ok=True)
                except Exception as e:
                    common.error(self, f"转移第 {img['page_no']} 页失败：{e}")
                    continue
            thumb = iu.make_thumb(dest, 260)
            db.transfer_image(img["id"], target, next_page, str(dest), thumb)
            next_page += 1
            moved += 1
        target_info = next((s for s in db.list_students(exam.get("class_id"))
                            if s["id"] == target), {})
        self.refresh_images()
        self.win.mark_dirty()
        self.info.setText(
            f"已把 {moved} 页转给 {target_info.get('name', '目标学生')}，"
            f"接在该生原有图像之后。")

    def delete_image(self):
        row = self.img_list.currentRow()
        exam, sid = self.current_exam(), self.current_student()
        if row < 0 or not exam:
            return
        images = db.list_images(exam["id"], sid)
        if row >= len(images):
            return
        img = images[row]
        if not common.confirm(self, f"删除该生第 {img['page_no']} 页图像？归档文件同时删除。"):
            return
        try:
            Path(img["path"]).unlink(missing_ok=True)
            thumb = img.get("thumb_path") or ""
            if thumb:
                Path(thumb).unlink(missing_ok=True)
        except Exception:
            pass
        db.delete_image(img["id"])
        self.refresh_images()
        self.win.mark_dirty()

    def delete_images_batch(self):
        """打开全考试图像列表，多选后批量删除导入错误的答卷。"""
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return
        preselect = []
        for item in self.img_list.selectedItems():
            data = item.data(Qt.UserRole)
            if isinstance(data, dict) and data.get("id"):
                preselect.append(data["id"])
        dlg = BatchDeleteDialog(self, exam, preselect_ids=preselect)
        if dlg.total_count == 0:
            common.info(self, "本场考试还没有已归档的答卷图像。")
            return
        if not dlg.exec():
            return
        picked = dlg.selected_images()
        if not picked:
            return
        students = len({img.get("student_id") for img in picked})
        size_mb = 0.0
        for img in picked:
            try:
                size_mb += Path(img["path"]).stat().st_size / (1024 * 1024)
            except OSError:
                pass
        if not common.confirm(
                self,
                f"将删除 {len(picked)} 页答卷图像，涉及 {students} 名学生，约 {size_mb:.1f} MB。\n"
                "归档图像、缩略图和对应页评分会一起删除，不可恢复。继续吗？",
                "批量删除答卷"):
            return
        removed, failed = 0, 0
        for img in picked:
            try:
                if img.get("path"):
                    Path(img["path"]).unlink(missing_ok=True)
                thumb = img.get("thumb_path") or ""
                if thumb:
                    Path(thumb).unlink(missing_ok=True)
            except Exception:
                pass
            try:
                db.delete_image(img["id"])
                removed += 1
            except Exception:
                failed += 1
        self.refresh_images()
        if removed:
            self.win.mark_dirty()
        self.info.setText(f"批量删除完成：已删除 {removed} 页，涉及 {students} 名学生。"
                          + (f"\n{failed} 页删除失败，请重试。" if failed else ""))

    # ---------- 拖拽 ----------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls()]
        if paths:
            self._add_files(paths, "拖拽导入")
