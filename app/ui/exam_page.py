# -*- coding: utf-8 -*-
"""考试与试卷模板管理（手动录入题模板 / 空白卷识别 + 教师审核）。"""
import re

from PySide6.QtCore import Qt, QDate, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDateEdit, QDialog,
                              QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                              QHBoxLayout, QHeaderView, QLineEdit, QSpinBox, QTableWidget,
                              QTableWidgetItem, QVBoxLayout, QWidget)

from .. import ai_client, cv_engine, db, imageio_utils as iu
from . import common
from .widgets import ImageView


_QNO_SEP = re.compile(r"[.、,，/|＞>\-－—]+")
_CN_DIGITS = "零一二三四五六七八九"


def split_qno(qno) -> list:
    """把题号拆成 大题 / 小题 / 子题 三级，兼容 1.1.1 与 一、1、（1）。"""
    text = str(qno or "").strip()
    if not text:
        return ["", "", ""]
    parts = [p.strip() for p in _QNO_SEP.split(text) if p.strip()]
    parts = parts[:3]
    return parts + [""] * (3 - len(parts))


def join_qno(levels) -> str:
    """三级题号合并为一个题号字符串，空层级自动省略。"""
    return ".".join([str(v or "").strip() for v in levels[:3] if str(v or "").strip()])


_CN_MAJOR = re.compile(r"^[一二三四五六七八九十百]+$")


def fill_continuation_qno(qno, prev_qno: str, seq: int = 0, first: bool = False) -> str:
    """补全跨页题号：页首只印“10.”“(1)”时，沿用上一页的大题号并续号。

    模型仍可能把页首识别成“一.1”重新起号；若同一大题号且小题号没有前进，
    在第一题位置纠正为上一页小题号 +1。只在页首做这种纠正，避免把同页
    正常的独立题号改动。
    """
    parts = split_qno(qno)
    prev = split_qno(prev_qno)
    explicit_major = bool(parts[0] and _CN_MAJOR.fullmatch(parts[0]))
    if explicit_major:
        if prev[0] == parts[0] and parts[1].isdigit() and prev[1].isdigit():
            if int(parts[1]) <= int(prev[1]):
                if parts[1] == prev[1] and parts[2] and prev[2]:
                    # 同一小题下的 (1)(2) 子题，不能把小题号当成重号递增。
                    return join_qno(parts)
                parts[1] = str(int(prev[1]) + 1)
                parts[2] = ""
        return join_qno(parts) if any(parts) else str(seq + 1)
    if not prev[0]:
        return join_qno(parts) if any(parts) else str(seq + 1)
    major = prev[0]
    if not parts[0]:
        if prev[1].isdigit():
            return join_qno([major, str(int(prev[1]) + 1)])
        return join_qno([major]) or str(seq + 1)
    if parts[0].isdigit():
        n = int(parts[0])
        prev_sub = int(prev[1]) if prev[1].isdigit() else 0
        if n <= prev_sub:
            n = prev_sub + 1
        return join_qno([major, str(n)] + parts[1:])
    if parts[0].startswith(("(", "（")):
        if prev[1]:
            return join_qno([major, prev[1], parts[0]])
        return join_qno([major, parts[0]])
    return qno or str(seq + 1)


def cn_number(n: int) -> str:
    """1-99 转中文数字，用于大题号。"""
    if n <= 10:
        return "十" if n == 10 else _CN_DIGITS[n]
    if n < 20:
        return "十" + (_CN_DIGITS[n % 10] if n % 10 else "")
    if n < 100:
        return _CN_DIGITS[n // 10] + "十" + (_CN_DIGITS[n % 10] if n % 10 else "")
    return str(n)


def _cn_value(text: str) -> int:
    if text in _CN_DIGITS:
        return _CN_DIGITS.index(text)
    if "十" in text:
        a, b = text.split("十", 1)
        tens = _CN_DIGITS.index(a) if a else 1
        ones = _CN_DIGITS.index(b) if b else 0
        return tens * 10 + ones
    return 0


def _inc_part(part: str) -> str:
    """递增题号末段，保留括号等前后缀：1→2、(1)→(2)、一→二。"""
    text = str(part or "")
    m = re.match(r"^(\D*)(\d+)(\D*)$", text)
    if m:
        return f"{m.group(1)}{int(m.group(2)) + 1}{m.group(3)}"
    if text and all(c in _CN_DIGITS + "十" for c in text):
        return cn_number(_cn_value(text) + 1)
    return ""


class BatchQuestionDialog(QDialog):
    """批量生成题目：支持大题、小题、子题三级编号。"""

    def __init__(self, parent=None, default_score: float = 5):
        super().__init__(parent)
        self.setWindowTitle("批量生成题目")
        self.setMinimumWidth(390)
        self.big = QSpinBox()
        self.big.setRange(1, 50)
        self.big.setValue(3)
        self.mid = QSpinBox()
        self.mid.setRange(1, 50)
        self.mid.setValue(5)
        self.sub = QSpinBox()
        self.sub.setRange(0, 20)
        self.sub.setValue(0)
        self.score = QDoubleSpinBox()
        self.score.setRange(0.1, 100)
        self.score.setDecimals(1)
        self.score.setValue(float(default_score or 5))
        form = QFormLayout()
        form.addRow("大题数量", self.big)
        form.addRow("每大题小题数量", self.mid)
        form.addRow("每道小题子题数量", self.sub)
        form.addRow("每题分值", self.score)
        hint = common.hint("题号按“大题.小题.子题”生成：子题填 1 时示例为 一.1.(1)；"
                           "填 0 时只生成到大题.小题（如 一.1）。")
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(hint)
        lay.addWidget(btns)

    def value(self) -> dict:
        return {"big": self.big.value(), "mid": self.mid.value(),
                "sub": self.sub.value(), "score": self.score.value()}


class ExamDialog(QDialog):
    def __init__(self, parent=None, data: dict = None):
        super().__init__(parent)
        self.setWindowTitle("考试信息")
        self.setMinimumWidth(430)
        self.name = QLineEdit((data or {}).get("name", ""))
        self.name.setPlaceholderText("如：五年级数学第三单元测试")
        self.subject = QLineEdit((data or {}).get("subject", ""))
        self.subject.setPlaceholderText("如：数学")
        self.date = QDateEdit()
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("yyyy-MM-dd")
        raw = (data or {}).get("exam_date") or QDate.currentDate().toString("yyyy-MM-dd")
        d = QDate.fromString(raw, "yyyy-MM-dd")
        self.date.setDate(d if d.isValid() else QDate.currentDate())
        self.class_combo = QComboBox()
        common.fill_classes(self.class_combo, empty_text="")
        if (data or {}).get("class_id"):
            idx = self.class_combo.findData(data["class_id"])
            if idx >= 0:
                self.class_combo.setCurrentIndex(idx)
        self.remark = QLineEdit((data or {}).get("remark", ""))
        form = QFormLayout()
        form.addRow("考试名称*", self.name)
        form.addRow("科目", self.subject)
        form.addRow("考试日期", self.date)
        form.addRow("所属班级*", self.class_combo)
        form.addRow("备注", self.remark)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._ok)
        btns.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(btns)

    def _ok(self):
        if not self.name.text().strip():
            common.warn(self, "请填写考试名称")
            return
        if self.class_combo.currentData() is None:
            common.warn(self, "请选择班级（可先在“学生信息”页创建）")
            return
        self.accept()

    def value(self) -> dict:
        return {"name": self.name.text().strip(), "subject": self.subject.text().strip(),
                "exam_date": self.date.date().toString("yyyy-MM-dd"),
                "class_id": self.class_combo.currentData(), "remark": self.remark.text().strip()}


class QuestionDialog(QDialog):
    """题目模板编辑：手动录入 + 空白卷 AI 识别 + 只读空白卷预览。"""

    def __init__(self, parent, exam: dict):
        super().__init__(parent)
        self.exam = exam
        self.exam_id = exam["id"]
        self.template_path = (exam.get("template_path") or "").strip()
        self.page_count = max(1, int(exam.get("template_page_count") or 1))
        self.page = 1
        self._loading = False
        self.setWindowTitle(f"题目模板 · {exam['name']}")
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else None
        if avail:
            w = max(900, min(1260, avail.width() - 40))
            h = max(620, min(720, avail.height() - 80))
            self.setMinimumSize(min(900, w), min(620, h))
            self.resize(w, h)
        else:
            self.resize(1260, 720)
            self.setMinimumSize(900, 620)
        # 对话框显示后再按可用屏幕区域居中，避免标题栏被挤出屏幕。
        QTimer.singleShot(0, self._clamp_to_screen)

        root = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(common.card_title("题目清单"))
        self.total_label = common.hint("合计 0 分")
        head.addWidget(self.total_label)
        head.addStretch(1)
        self.btn_batch = common.button("批量生成")
        self.btn_add = common.button("新增题目")
        self.btn_del = common.button("删除")
        self.btn_up = common.button("上移")
        self.btn_down = common.button("下移")
        for b in (self.btn_batch, self.btn_add, self.btn_del, self.btn_up, self.btn_down):
            head.addWidget(b)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(12)
        left = QVBoxLayout()
        self.table = QTableWidget(0, 7)
        self.table.setObjectName("QuestionTable")
        self.table.setHorizontalHeaderLabels(
            ["题号·大题", "题号·小题", "题号·子题", "分值", "知识点", "原题（题干+选项）", "页"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(False)
        for c in (0, 1, 2, 3, 4, 6):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.setToolTip("题号按三级录入：大题（一、二 / 1、2）、小题（1、2）、子题（(1)、(2)）。"
                              "空层级可留空，保存时自动合并。")
        left.addWidget(self.table, 1)
        left.addWidget(common.hint(
            "题号分大题、小题、子题三级，可留空；双击单元格直接修改。"
            "右侧空白卷为只读预览，用图片左右内侧箭头翻页，滚轮缩放。"))
        body.addLayout(left, 4)

        right_card = common.card()
        rhead = QHBoxLayout()
        rhead.addWidget(common.card_title("空白卷（只读）"))
        rhead.addStretch(1)
        self.page_combo = QComboBox()
        self.page_combo.setMinimumWidth(96)
        self.page_combo.setToolTip("多页空白卷：选择查看/识别页面")
        rhead.addWidget(self.page_combo)
        self.btn_pick = common.button("选择空白卷")
        self.btn_ai = common.primary("AI 识别题目")
        rhead.addWidget(self.btn_pick)
        rhead.addWidget(self.btn_ai)
        right_card.layout().addLayout(rhead)
        self.ai_hint = common.hint("")
        right_card.layout().addWidget(self.ai_hint)

        nav = QHBoxLayout()
        self.page_label = common.hint("第 1 / 1 页")
        self.btn_fit = common.button("适应窗口")
        nav.addWidget(self.page_label)
        nav.addStretch(1)
        nav.addWidget(common.hint_line("滚轮缩放；图片左右内侧箭头翻页"))
        nav.addWidget(self.btn_fit)
        right_card.layout().addLayout(nav)

        self.viewer = ImageView()
        self.viewer.placeholder = "请选择空白试卷图片"
        self.viewer.setMinimumSize(420, 380)
        right_card.layout().addWidget(self.viewer, 1)
        right_card.layout().addWidget(common.hint(
            "只读预览：滚轮缩放，图片左右内侧箭头翻页。题目按题号/题干文字匹配。"))
        body.addWidget(right_card, 4)
        root.addLayout(body, 1)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Save).setText("保存题目模板")
        btns.accepted.connect(self.save)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

        self.btn_add.clicked.connect(self.add_row)
        self.btn_del.clicked.connect(self.del_row)
        self.btn_up.clicked.connect(lambda: self.move_row(-1))
        self.btn_down.clicked.connect(lambda: self.move_row(1))
        self.btn_batch.clicked.connect(self.batch_generate)
        self.btn_pick.clicked.connect(self.choose_blank)
        self.btn_ai.clicked.connect(self.ai_recognize)
        self.table.itemChanged.connect(self.on_item_changed)
        self.table.itemSelectionChanged.connect(self.on_row_selected)
        self.viewer.pageStep.connect(self.on_page_step)
        self.page_combo.currentIndexChanged.connect(self.on_page_changed)
        self.btn_fit.clicked.connect(self.viewer.fit_view)

        self.refresh_page_combo()
        self.load_questions()
        self.load_template_image()
        self.refresh_ai_state()

    # ---------- 初始化 ----------
    def _clamp_to_screen(self):
        """把窗口完整放进当前屏幕可用区域，标题栏和底部按钮都可见。"""
        scr = self.screen() or QApplication.primaryScreen()
        if scr is None:
            return
        avail = scr.availableGeometry()
        fg = self.frameGeometry()
        if fg.width() > avail.width() or fg.height() > avail.height():
            dw = fg.width() - self.width()
            dh = fg.height() - self.height()
            self.resize(max(self.minimumWidth(), avail.width() - dw),
                        max(self.minimumHeight(), avail.height() - dh))
            fg = self.frameGeometry()
        x = avail.x() + max(0, (avail.width() - fg.width()) // 2)
        y = avail.y() + max(0, (avail.height() - fg.height()) // 2)
        self.move(x, y)

    def load_questions(self):
        self._loading = True
        qs = db.list_questions(self.exam_id)
        self.table.setRowCount(len(qs))
        for i, q in enumerate(qs):
            self._set_row(i, q)
        self._loading = False
        self.update_total()
        if self.table.rowCount():
            self.table.setCurrentCell(0, 0)
            self.table.selectRow(0)

    def _set_row(self, i, q: dict):
        levels = q.get("levels") or split_qno(q.get("qno", ""))
        no_item = QTableWidgetItem(str(levels[0] or ""))
        no_item.setData(Qt.UserRole, {"id": q.get("id"),
                                      "page": int(q.get("page") or 1)})
        no_item.setTextAlignment(Qt.AlignCenter)
        self.table.setItem(i, 0, no_item)
        for c in (1, 2):
            it = QTableWidgetItem(str(levels[c] or ""))
            it.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, c, it)
        score_item = QTableWidgetItem(f"{float(q.get('score') or 0):g}")
        score_item.setTextAlignment(Qt.AlignCenter)
        self.table.setItem(i, 3, score_item)
        self.table.setItem(i, 4, QTableWidgetItem(q.get("knowledge", "")))
        text_item = QTableWidgetItem(q.get("question_text", ""))
        text_item.setToolTip(q.get("question_text", ""))
        self.table.setItem(i, 5, text_item)
        page_item = QTableWidgetItem(f"第{int(q.get('page') or 1)}页")
        page_item.setFlags(page_item.flags() & ~Qt.ItemIsEditable)
        page_item.setTextAlignment(Qt.AlignCenter)
        self.table.setItem(i, 6, page_item)

    def _row_qno(self, row: int) -> str:
        levels = []
        for c in range(3):
            item = self.table.item(row, c)
            levels.append(item.text().strip() if item else "")
        return join_qno(levels)

    def refresh_page_combo(self):
        self.page_combo.blockSignals(True)
        self.page_combo.clear()
        for i in range(1, self.page_count + 1):
            self.page_combo.addItem(f"第 {i} 页", i)
        idx = max(0, min(self.page - 1, self.page_count - 1))
        self.page_combo.setCurrentIndex(idx)
        self.page_combo.setEnabled(self.page_count > 1)
        self.page_combo.blockSignals(False)
        self.page = idx + 1
        self.viewer.set_page_count(self.page_count)
        self.update_page_controls()

    def update_page_controls(self):
        self.page_label.setText(f"第 {self.page} / {self.page_count} 页")

    def goto_page(self, page: int):
        page = max(1, min(self.page_count, int(page)))
        if page == self.page:
            self.update_page_controls()
            return
        self.page_combo.setCurrentIndex(page - 1)

    def on_page_step(self, delta: int):
        self.goto_page(self.page + int(delta))

    def on_page_changed(self, index: int):
        if index < 0:
            return
        self.page = index + 1
        self.load_template_image()
        self.update_page_controls()
        self.viewer.setFocus()

    def on_row_selected(self):
        if self._loading:
            return
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 0)
        data = item.data(Qt.UserRole) if item else {}
        page = int((data or {}).get("page") or 1)
        if page != self.page:
            self.goto_page(page)

    def template_page_file(self, page: int):
        p = iu.template_page_path(self.exam_id, page)
        return p if p.exists() else None

    def load_template_image(self):
        target = self.template_page_file(self.page) if self.page_count > 1 else None
        if target is None and self.template_path:
            target = self.template_path
        if target:
            img = iu.imread(target)
            if img is not None:
                self.viewer.set_image(img)
                return True
        self.viewer.set_image(None)
        return False

    def refresh_ai_state(self):
        cfg = db.get_ai_config()
        ready = ai_client.is_ready(cfg)
        self.btn_ai.setEnabled(ready)
        self.ai_hint.setText(
            f"AI 已启用（模型：{cfg.get('model') or '未设置'}），可识别空白卷完整题干与题号；失败可手动录入。"
            if ready else
            "AI 未启用：可在“软件设置”页填写 API 后使用；当前可手动录入题目模板，功能完全可用。")

    # ---------- 表格操作 ----------
    def update_total(self):
        total = 0.0
        for r in range(self.table.rowCount()):
            try:
                total += float(self.table.item(r, 3).text() or 0)
            except Exception:
                pass
        self.total_label.setText(f"共 {self.table.rowCount()} 题，合计 {total:g} 分")

    def on_item_changed(self, item):
        self.update_total()

    def _next_qno(self) -> str:
        if self.table.rowCount() == 0:
            return "1.1.1"
        levels = split_qno(self._row_qno(self.table.rowCount() - 1))
        for idx in (2, 1, 0):
            if not levels[idx]:
                continue
            nxt = _inc_part(levels[idx])
            if nxt:
                levels[idx] = nxt
                return join_qno(levels)
        return str(self.table.rowCount() + 1)

    def add_row(self, qno=None, score=None):
        self._loading = True
        row = self.table.rowCount()
        n = qno if qno is not None else self._next_qno()
        self.table.insertRow(row)
        self._set_row(row, {"qno": n, "score": score if score is not None else 0,
                            "knowledge": "", "question_text": "", "page": self.page})
        self._loading = False
        self.update_total()
        self.table.setCurrentCell(row, 0)
        self.table.scrollToItem(self.table.item(row, 0))

    def del_row(self):
        row = self.table.currentRow()
        if row < 0:
            return
        self._loading = True
        self.table.removeRow(row)
        self._loading = False
        self.update_total()
        if self.table.rowCount():
            self.table.setCurrentCell(min(row, self.table.rowCount() - 1), 0)

    def move_row(self, delta: int):
        row = self.table.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self.table.rowCount():
            return
        self._loading = True
        vals = []
        for c in range(7):
            it = self.table.item(row, c)
            vals.append((it.text(), it.data(Qt.UserRole) if c == 0 else None))
        other = []
        for c in range(7):
            it = self.table.item(target, c)
            other.append((it.text(), it.data(Qt.UserRole) if c == 0 else None))
        for c in range(7):
            self.table.item(row, c).setText(other[c][0])
            self.table.item(target, c).setText(vals[c][0])
        self.table.item(row, 0).setData(Qt.UserRole, other[0][1])
        self.table.item(target, 0).setData(Qt.UserRole, vals[0][1])
        self._loading = False
        self.table.setCurrentCell(target, 0)

    def batch_generate(self):
        dlg = BatchQuestionDialog(self)
        if not dlg.exec():
            return
        opts = dlg.value()
        first = self.table.rowCount()
        self._loading = True
        for i in range(opts["big"]):
            big = cn_number(i + 1)
            for j in range(opts["mid"]):
                if opts["sub"] > 0:
                    for k in range(opts["sub"]):
                        qno = join_qno([big, str(j + 1), f"({k + 1})"])
                        self._append_generated(qno, opts["score"])
                else:
                    qno = join_qno([big, str(j + 1)])
                    self._append_generated(qno, opts["score"])
        self._loading = False
        self.update_total()
        if self.table.rowCount() > first:
            self.table.setCurrentCell(first, 0)
            self.table.scrollToItem(self.table.item(first, 0))

    def _append_generated(self, qno: str, score: float):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._set_row(row, {"qno": qno, "score": score, "knowledge": "",
                            "question_text": "", "page": self.page})

    # ---------- 空白卷 ----------
    def choose_blank(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择空白试卷（图片或 PDF，PDF 支持多页）", "",
            "图片或PDF (*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.pdf)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if path.lower().endswith(".pdf"):
                files = iu.pdf_to_images(path, dpi=150)
                imgs = [iu.imread(f) for f in files]
                imgs = [im for im in imgs if im is not None]
            else:
                img = iu.imread(path)
                imgs = [img] if img is not None else []
            if not imgs:
                common.error(self, "空白卷读取失败（PDF 可能加密或没有有效页面）")
                return
            # 空白卷也可能是一面拼 2/3 页；先按装订缝切成逻辑页，再保存模板。
            expanded = []
            for im in imgs:
                try:
                    expanded.extend(cv_engine.split_panels(cv_engine.crop_paper(im)))
                except Exception:
                    expanded.append(im)
            saved = iu.save_template_pages(self.exam_id, expanded, max_side=0)
            if not saved:
                common.error(self, "模板保存失败")
                return
            self.page_count = len(saved)
            self.page = 1
            self.template_path = saved[0]
            self.exam["template_path"] = self.template_path
            self.exam["template_page_count"] = self.page_count
            db.save_exam(self.exam, self.exam_id)
            self.refresh_page_combo()
            self.load_template_image()
            common.info(self, f"空白卷已导入，共 {self.page_count} 页。"
                              "识别后请逐页核对题号、分值和完整题干；题目按题号/题干匹配。")
        except Exception as e:
            common.error(self, f"空白卷导入失败：{e}")
        finally:
            QApplication.restoreOverrideCursor()

    def ai_recognize(self):
        cfg = db.get_ai_config()
        if not ai_client.is_ready(cfg):
            common.warn(self, "AI 未启用或未填写 API Key，请先到“软件设置”页配置。")
            return
        if not self.template_path:
            common.warn(self, "请先选择空白试卷图片或 PDF")
            return
        if self.table.rowCount() and not common.confirm(
                self, "识别结果将替换现有题目清单，是否继续？"):
            return
        pages = []
        for p in range(1, self.page_count + 1):
            f = self.template_page_file(p) or (self.template_path if p == 1 else None)
            img = iu.imread(f) if f else None
            if img is not None:
                pages.append((p, img))
        if not pages:
            common.error(self, "模板图片读取失败")
            return
        dlg = common.WaitDialog(self, f"正在识别空白卷题目（模型：{cfg.get('model') or '未设置'}）…")
        holder = {}

        def work():
            results = []
            prev_qno = ""
            for p, img in pages:
                # 文字识别不依赖版面位置；保留较高分辨率，避免题干/选项糊掉。
                data = iu.to_jpeg_bytes(img, 2200, 88)
                res = ai_client.recognize_blank_text(
                    cfg, data, cfg.get("prompt_blank", ""),
                    page_no=p, page_count=self.page_count, prev_qno=prev_qno)
                last_qno = prev_qno
                for idx, item in enumerate(res or []):
                    item["qno"] = fill_continuation_qno(
                        item.get("qno"), last_qno, idx, first=(idx == 0))
                    if item.get("qno"):
                        last_qno = item["qno"]
                    item["page"] = p
                results.extend(res or [])
                prev_qno = last_qno
            return results

        worker = common.Worker(work)
        worker.done.connect(lambda res: (holder.__setitem__("data", res), dlg.close()))
        worker.failed.connect(lambda msg: (dlg.close(), common.ai_error(self, msg, "空白卷识别")))
        worker.start()
        dlg.exec()
        worker.wait()
        res = holder.get("data")
        if not res:
            return
        self._loading = True
        self.table.setRowCount(0)
        for i, item in enumerate(res):
            row = self.table.rowCount()
            self.table.insertRow(row)
            page = int(item.get("page") or 1)
            page = max(1, min(self.page_count, page))
            self._set_row(row, {"qno": item.get("qno", str(i + 1)),
                                "score": item.get("score", 0),
                                "knowledge": item.get("knowledge", ""),
                                "question_text": item.get("question_text", ""),
                                "page": page})
        self._loading = False
        self.update_total()
        if self.table.rowCount():
            self.table.setCurrentCell(0, 0)
            self.table.selectRow(0)
        common.info(self,
                    f"共识别到 {len(res)} 道题（{self.page_count} 页）。\n"
                    f"本次模型：{cfg.get('model') or '未设置'}。\n"
                    "请逐页核对题号和完整题干；学生卷按题号/题干文字匹配。")

    # ---------- 保存 ----------
    def save(self):
        rows = []
        seen = set()
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            qno = self._row_qno(r)
            if not qno:
                common.warn(self, f"第 {r + 1} 行题号为空（至少填写大题号）")
                return
            if qno in seen:
                common.warn(self, f"题号「{qno}」重复，请修改后再保存")
                return
            seen.add(qno)
            try:
                score = float(self.table.item(r, 3).text() or 0)
            except Exception:
                common.warn(self, f"题号「{qno}」的分值不是数字")
                return
            data = item.data(Qt.UserRole) or {}
            page = max(1, min(self.page_count, int(data.get("page") or 1)))
            rows.append({"id": data.get("id"), "qno": qno, "score": score,
                         "knowledge": self.table.item(r, 4).text().strip(),
                         "question_text": self.table.item(r, 5).text().strip(),
                         "page": page})
        if not rows:
            common.warn(self, "至少需要一道题")
            return
        db.save_questions(self.exam_id, rows)
        exam = db.get_exam(self.exam_id) or self.exam
        exam["template_path"] = self.template_path
        exam["template_page_count"] = self.page_count
        db.save_exam(exam, self.exam_id)
        common.info(self, f"题目模板已保存：{len(rows)} 题。")
        self.accept()


class ExamPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(12)
        root.addWidget(common.page_title("考试设置", "新建考试后录入题库；题号、完整题干和分值用于学生卷按题号/文字匹配"))

        card = common.card()
        head = QHBoxLayout()
        head.addWidget(common.card_title("考试列表"))
        head.addStretch(1)
        self.class_filter = QComboBox()
        self.class_filter.setMinimumWidth(140)
        common.fill_classes(self.class_filter)
        head.addWidget(self.class_filter)
        self.btn_new = common.primary("新建考试")
        self.btn_edit = common.button("编辑")
        self.btn_q = common.button("题目模板")
        self.btn_del = common.button("删除")
        for b in (self.btn_new, self.btn_edit, self.btn_q, self.btn_del):
            head.addWidget(b)
        card.layout().addLayout(head)
        self.table = QTableWidget(0, 7)
        self.table.setObjectName("ExamTable")
        self.table.setHorizontalHeaderLabels(["考试名称", "班级", "科目", "日期", "题目数", "答卷数", "备注"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in range(1, 7):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        card.layout().addWidget(self.table, 1)
        card.layout().addWidget(common.hint(
            "建议流程：先建立题目模板（AI 识别空白卷后由教师核对），再采集学生答卷。题目模板可随时修改，已保存成绩不受影响。"))
        root.addWidget(card, 1)

        self.btn_new.clicked.connect(self.new_exam)
        self.btn_edit.clicked.connect(self.edit_exam)
        self.btn_q.clicked.connect(self.open_questions)
        self.btn_del.clicked.connect(self.del_exam)
        self.class_filter.currentIndexChanged.connect(self.refresh)
        self.table.doubleClicked.connect(lambda *_: self.open_questions())
        self.refresh()

    def refresh(self):
        exams = db.list_exams(self.class_filter.currentData())
        self.table.setRowCount(len(exams))
        for i, e in enumerate(exams):
            it = QTableWidgetItem(e["name"])
            it.setData(Qt.UserRole, e["id"])
            self.table.setItem(i, 0, it)
            self.table.setItem(i, 1, QTableWidgetItem(f"{e['grade'] or ''}{e['class_name'] or ''}"))
            self.table.setItem(i, 2, QTableWidgetItem(e["subject"] or ""))
            self.table.setItem(i, 3, QTableWidgetItem(e["exam_date"] or ""))
            self.table.setItem(i, 4, QTableWidgetItem(str(e["q_count"])))
            self.table.setItem(i, 5, QTableWidgetItem(str(e["img_count"])))
            self.table.setItem(i, 6, QTableWidgetItem(e["remark"] or ""))

    def current_exam(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        return db.get_exam(self.table.item(row, 0).data(Qt.UserRole))

    def new_exam(self):
        if not db.list_classes():
            common.warn(self, "请先在“学生信息”页创建班级")
            return
        dlg = ExamDialog(self)
        if dlg.exec():
            eid = db.save_exam(dlg.value())
            self.refresh()
            self.win.mark_dirty()
            if common.confirm(self, "考试已创建，是否立即录入题目模板？"):
                exam = db.get_exam(eid)
                QuestionDialog(self, exam).exec()
                self.refresh()

    def edit_exam(self):
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return
        dlg = ExamDialog(self, exam)
        if dlg.exec():
            data = dlg.value()
            db.save_exam(data, exam["id"])
            self.refresh()
            self.win.mark_dirty()

    def open_questions(self):
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return
        dlg = QuestionDialog(self, exam)
        if dlg.exec():
            self.refresh()
            self.win.mark_dirty()

    def del_exam(self):
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return
        if not common.confirm(self, f"删除考试「{exam['name']}」将同时删除其题目模板、成绩与图像归档记录。确定？"):
            return
        db.delete_exam(exam["id"])
        self.refresh()
        self.win.mark_dirty()
