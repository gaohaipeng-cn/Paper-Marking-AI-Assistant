# -*- coding: utf-8 -*-
"""批阅标记识别与人工复核（教师确认后的数据才用于统计）。"""
import math
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

from PySide6.QtCore import Qt, QEventLoop, QTimer, QEvent
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFrame,
                              QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                              QMessageBox, QProgressDialog, QPushButton, QTableWidget,
                              QTableWidgetItem, QVBoxLayout, QWidget)

from .. import ai_client, db, recognizer
from . import common
from .widgets import ImageView, MARK_COLORS

STATUS_COLORS = {
    "已复核": "#16a34a",
    "已保存待复核": "#f59e0b",
    "已采集待识别": "#2563eb",
    "未采集": "#94a3b8",
}

_CONCURRENCY_ERROR_KEYS = ("429", "503", "超时", "timeout", "限流", "rate limit",
                           "too many", "请求过于频繁", "请求太频繁")


def _looks_like_concurrency_error(msg: str) -> bool:
    low = (msg or "").lower()
    return any(k in low for k in _CONCURRENCY_ERROR_KEYS)

MARK_TEXT = {
    "check": "对号",
    "half_check": "半对",
    "cross": "叉号",
    "circle": "红圈",
    "line": "横线",
    "question": "问号",
    "wave": "波浪线",
    "double_line": "双横线",
    "star": "星号",
    "dot": "点号",
    "exclamation": "感叹号",
    "triangle": "三角",
    "text_note": "批语",
    "stamp": "印章",
    "other": "其他",
    "none": "无批注",
    "unknown": "待复核",
    "manual": "手动",
}


class ReviewPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.aligned = None
        self.aligned_path = None
        self.images = []
        self.page_no = 1
        self._exam_id = None
        self._img_shown = False
        self.qmeta = {}
        self.rows = []
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(10)
        root.addWidget(common.page_title(
            "试卷识别", "整页识别批阅符号（支持跨题大对号/大叉）→ 本地红笔兜底 → 教师逐题确认；"
            "教师确认结果才是统计数据源"))

        top = common.card()
        row = QHBoxLayout()
        row.addWidget(common.card_title("考试"))
        self.exam_combo = QComboBox()
        self.exam_combo.setMinimumWidth(300)
        row.addWidget(self.exam_combo)
        self.ai_state = common.hint("")
        row.addWidget(self.ai_state)
        row.addStretch(1)
        self.btn_batch_all = common.primary("批量识别全部学生")
        self.btn_recognize = common.button("识别当前学生")
        for b in (self.btn_batch_all, self.btn_recognize):
            row.addWidget(b)
        top.layout().addLayout(row)
        root.addWidget(top)

        body = QHBoxLayout()
        body.setSpacing(10)
        left = common.card()
        left.setFixedWidth(225)
        lhead = QHBoxLayout()
        lhead.addWidget(common.card_title("学生"))
        lhead.addStretch(1)
        self.stu_summary = common.hint("")
        lhead.addWidget(self.stu_summary)
        left.layout().addLayout(lhead)
        self.stu_table = QTableWidget(0, 3)
        self.stu_table.setHorizontalHeaderLabels(["姓名", "状态", "得分"])
        self.stu_table.verticalHeader().setVisible(False)
        self.stu_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.stu_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.stu_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.stu_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.stu_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        left.layout().addWidget(self.stu_table, 1)
        body.addWidget(left)

        center = common.card()
        chead = QHBoxLayout()
        chead.addWidget(common.card_title("答卷（逻辑页）"))
        chead.addStretch(1)
        self.page_combo = QComboBox()
        self.page_combo.setMinimumWidth(88)
        self.page_combo.setToolTip("多页答卷：切换要查看的页面")
        chead.addWidget(self.page_combo)
        self.legend = common.hint("绿色=得分  红色=失分  橙色=待判定（暂按满分）  灰色=无批注")
        chead.addWidget(self.legend)
        center.layout().addLayout(chead)

        cnav = QHBoxLayout()
        self.page_label = common.hint("第 1 / 1 页")
        cnav.addWidget(self.page_label)
        cnav.addStretch(1)
        cnav.addWidget(common.hint_line("滚轮缩放 · 图片左右内侧箭头翻页"))
        center.layout().addLayout(cnav)
        self.op_hint = common.hint(
            "操作：单击右侧题目行选中并弹出浮动栏；也可直接输入数字作为得分，"
            "↑/→ 加 1 分，↓/← 减 1 分，Shift+方向键每次 0.5 分；"
            "Enter 确认输入，Esc 取消。")
        center.layout().addWidget(self.op_hint)
        self.view = ImageView()
        self.view.setFocusPolicy(Qt.StrongFocus)
        self.view.installEventFilter(self)
        center.layout().addWidget(self.view, 1)
        self.recog_hint = common.hint("")
        center.layout().addWidget(self.recog_hint)
        body.addWidget(center, 1)

        # 浮动评分栏：跟随当前题目行，放在答卷视图底部
        self.score_bar = QFrame(self.view)
        self.score_bar.setObjectName("ScoreBar")
        self.score_bar.setStyleSheet(
            "QFrame#ScoreBar{background:#ffffff;border:1px solid #f59e0b;"
            "border-radius:9px;}"
            "QFrame#ScoreBar QPushButton{min-height:26px;padding:2px 10px;}")
        sb = QHBoxLayout(self.score_bar)
        sb.setContentsMargins(10, 5, 10, 5)
        sb.setSpacing(6)
        self.score_bar_title = QLabel("第 1 题")
        self.score_bar_title.setStyleSheet("font-weight:bold;color:#b45309;")
        sb.addWidget(self.score_bar_title)
        self.score_bar_score = QLabel("当前 0/0")
        self.score_bar_score.setStyleSheet("font-weight:bold;color:#1e293b;")
        sb.addWidget(self.score_bar_score)
        self.score_full = QPushButton("满分")
        self.score_zero = QPushButton("全扣")
        self.score_up = QPushButton("↑")
        self.score_up.setToolTip("加 1 分")
        self.score_down = QPushButton("↓")
        self.score_down.setToolTip("减 1 分")
        self.score_input = QLineEdit()
        self.score_input.setPlaceholderText("得分 / -扣分")
        self.score_input.setFixedWidth(92)
        self.score_input.setToolTip("正数为得分，负数为扣分；如 8 得 8 分，-2 扣 2 分。")
        for w in (self.score_full, self.score_zero, self.score_up, self.score_down,
                  self.score_input):
            sb.addWidget(w)
        self.score_bar.hide()
        self.score_full.clicked.connect(lambda: self._score_bar_set("full"))
        self.score_zero.clicked.connect(lambda: self._score_bar_set("zero"))
        self.score_up.clicked.connect(lambda: self._step_score(self.table.currentRow(), 1.0))
        self.score_down.clicked.connect(lambda: self._step_score(self.table.currentRow(), -1.0))
        self.score_input.returnPressed.connect(self._score_bar_input)

        right = common.card()
        right.setFixedWidth(340)
        rhead = QHBoxLayout()
        rhead.addWidget(common.card_title("逐题结果"))
        rhead.addStretch(1)
        self.btn_delete = common.button("删除本页结果")
        self.btn_delete_all = common.button("删除全部结果")
        self.btn_delete_all.setObjectName("Danger")
        for b in (self.btn_delete, self.btn_delete_all):
            rhead.addWidget(b)
        right.layout().addLayout(rhead)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["题号", "分值", "得分", "扣分", "批注符号"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        # 逐题表使用像素级滚动，滚轮经过批注下拉框时也不会按“整行”跳动。
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalScrollBar().setSingleStep(20)
        self.table.setToolTip("单击行同步选中并显示浮动评分栏；可直接输入得分，或用方向键增减。"
                              "批注符号列只显示识别结果，不能在此修改。")
        for c in range(4):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        right.layout().addWidget(self.table, 1)

        self.detail = QWidget()
        dl = QHBoxLayout(self.detail)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(8)
        dl.addWidget(QLabel("知识点"))
        self.know = QLineEdit()
        self.know.setPlaceholderText("本题对应知识点（用于失分分析）")
        dl.addWidget(self.know, 1)
        right.layout().addWidget(self.detail)
        self.save_hint = common.hint("修改扣分、符号、知识点后点击“保存并确认”，该生数据才进入统计。")
        right.layout().addWidget(self.save_hint)
        self.btn_save = common.primary("保存并确认")
        self.btn_save.setToolTip("保存当前学生的逐题结果并标记为已复核；确认后数据才进入统计。")
        right.layout().addWidget(self.btn_save)
        body.addWidget(right)
        root.addLayout(body, 1)

        self.exam_combo.currentIndexChanged.connect(self.on_exam_changed)
        self.stu_table.itemSelectionChanged.connect(self.on_student_changed)
        self.page_combo.currentIndexChanged.connect(self.on_page_changed)
        self.view.pageStep.connect(self.on_page_step)
        self.btn_batch_all.clicked.connect(self.batch_recognize)
        self.btn_recognize.clicked.connect(self.recognize_current)
        self.btn_save.clicked.connect(self.save_sheet)
        self.btn_delete.clicked.connect(self.delete_page_result)
        self.btn_delete_all.clicked.connect(self.delete_all_results)
        self.table.itemChanged.connect(self.on_cell_changed)
        self.table.currentCellChanged.connect(self.on_cell_selected)
        self.know.textEdited.connect(self.store_detail)
        self._score_buffer = ""
        self._score_timer = QTimer(self)
        self._score_timer.setSingleShot(True)
        self._score_timer.setInterval(1200)
        self._score_timer.timeout.connect(self._commit_score_buffer)
        self._loading = False
        self.refresh_exams()

    # ---------- 刷新 ----------
    def refresh_exams(self):
        keep = self.exam_combo.currentData()
        common.fill_exams(self.exam_combo, empty_text="请选择考试", keep=keep)
        self.on_exam_changed()

    def refresh_ai_state(self):
        cfg = db.get_ai_config()
        ready = ai_client.is_ready(cfg)
        self.ai_state.setText(
            f"AI：已启用（{cfg.get('model')}）· 按题号/文字识别红笔" if ready
            else "AI：未启用 → 只能人工评分（不消耗 Token）")
        # 离线也可批量做本地批注检测；点击时会先说明限制。
        self.btn_batch_all.setEnabled(True)

    def on_exam_changed(self):
        self._cancel_score_input()
        exam = self.current_exam()
        eid = self.exam_combo.currentData()
        if eid != self._exam_id:
            self.aligned = None
            self.aligned_path = None
            self.images = []
            self.page_no = 1
            self.page_combo.blockSignals(True)
            self.page_combo.clear()
            self.page_combo.blockSignals(False)
            self._img_shown = False
            self.view.set_image(None)
            self._exam_id = eid
        self.table.setRowCount(0)
        self._update_score_bar(-1)
        self.refresh_ai_state()
        if not exam:
            self.stu_table.setRowCount(0)
            return
        self.qmeta = {}
        for q in db.list_questions(exam["id"]):
            self.qmeta[q["id"]] = q
        students = db.list_students(exam.get("class_id"))
        images = {}
        for im in db.list_images(exam["id"]):
            images.setdefault(im["student_id"], 0)
            images[im["student_id"]] += 1
        reviewed = db.reviewed_map(exam["id"])
        scores = {}
        for r in db.all_scores(exam["id"]):
            scores[r["student_id"]] = scores.get(r["student_id"], 0) + float(r["obtain_score"] or 0)
        self.stu_table.blockSignals(True)
        self.stu_table.setRowCount(len(students))
        for i, s in enumerate(students):
            it = QTableWidgetItem(s["name"])
            it.setData(Qt.UserRole, s["id"])
            self.stu_table.setItem(i, 0, it)
            if reviewed.get(s["id"]) and s["id"] in scores:
                status = "已复核"
            elif s["id"] in scores:
                status = "已保存待复核"
            elif images.get(s["id"]):
                status = "已采集待识别"
            else:
                status = "未采集"
            st = QTableWidgetItem(status)
            st.setForeground(Qt.GlobalColor.black)
            st.setForeground(QColor(STATUS_COLORS[status]))
            self.stu_table.setItem(i, 1, st)
            self.stu_table.setItem(i, 2, QTableWidgetItem(
                f"{scores[s['id']]:g}" if s["id"] in scores else "—"))
        self.stu_table.blockSignals(False)
        done = sum(1 for s in students if reviewed.get(s["id"]))
        self.stu_summary.setText(f"{done}/{len(students)}")
        if students:
            self.stu_table.selectRow(0)
            self.on_student_changed()
        self.recog_hint.setText("请选择左侧学生；若已采集图像，可点“识别当前学生”或“批量识别全部学生”。")

    def current_exam(self):
        eid = self.exam_combo.currentData()
        return db.get_exam(eid) if eid else None

    def current_student(self):
        row = self.stu_table.currentRow()
        if row < 0:
            return None
        return self.stu_table.item(row, 0).data(Qt.UserRole)

    def on_student_changed(self):
        self._cancel_score_input()
        exam, sid = self.current_exam(), self.current_student()
        if not exam or not sid:
            self._update_score_bar(-1)
            return
        self.images = db.list_images(exam["id"], sid)
        self.page_combo.blockSignals(True)
        self.page_combo.clear()
        for im in self.images:
            self.page_combo.addItem(f"第 {im['page_no']} 页", im["page_no"])
        if not self.images:
            self.page_combo.addItem("无图像", None)
        self.page_combo.blockSignals(False)
        self.page_combo.setEnabled(len(self.images) > 1)
        self.page_no = self.images[0]["page_no"] if self.images else 1
        self.load_page(exam, sid, self.page_no)
        scores = db.get_scores(exam["id"], sid)
        self.fill_table([
            {"question_id": s["question_id"], "qno": s["qno"], "full_score": s["full_score"],
             "obtain": s["obtain_score"], "deduct": s["deduct_score"], "mark_type": s["mark_type"],
             "error_reason": s["error_reason"],
             "knowledge": s["knowledge"] or "",
             "crop": "", "ai_raw": s["ai_raw"], "source": s["source"]}
            for s in scores], source="db")
        self.refresh_overlay()
        if scores:
            reviewed = db.is_reviewed(exam["id"], sid)
            self.recog_hint.setText(f"已保存 {len(scores)} 题结果（{'已复核' if reviewed else '尚未复核'}）。"
                                    f"可修改后再次保存确认。")
        else:
            self.recog_hint.setText("该生尚未评分：可点“识别当前学生”或“批量识别全部学生”。")
        self.update_page_controls()

    def update_page_controls(self):
        total = len(self.images) if self.images else 1
        index = self.page_combo.currentIndex()
        text = f"第 {index + 1} / {total} 页" if self.images else "无图像"
        self.page_label.setText(text)
        self.view.set_page_count(total if self.images else 1)

    def goto_page_index(self, index: int):
        if not self.images:
            return
        index = max(0, min(len(self.images) - 1, int(index)))
        if index == self.page_combo.currentIndex():
            self.update_page_controls()
            return
        self.page_combo.setCurrentIndex(index)

    def on_page_step(self, delta: int):
        self.goto_page_index(self.page_combo.currentIndex() + int(delta))

    def delete_page_result(self):
        """删除当前学生当前页的评分结果，图像和题模板保留。"""
        exam, sid = self.current_exam(), self.current_student()
        if not exam or not sid:
            common.warn(self, "请先选择考试与学生")
            return
        page = int(self.page_no or 1)
        if not common.confirm(
                self, f"删除 {self.name_of(sid)} 第 {page} 页的全部评分结果？\n"
                      "只删除分数和批注结果，答卷图像与题目模板不会删除。"):
            return
        n = db.delete_page_scores(exam["id"], sid, page)
        if not n:
            common.info(self, f"第 {page} 页没有可删除的评分结果。")
            return
        keep = page
        self.on_student_changed()
        self.refresh_student_row(sid)
        for i in range(self.page_combo.count()):
            if int(self.page_combo.itemData(i) or 0) == keep:
                self.page_combo.setCurrentIndex(i)
                break
        self.recog_hint.setText(f"已删除第 {page} 页 {n} 条评分结果，状态和得分已重置，可重新识别。")
        self.win.mark_dirty()

    def delete_all_results(self):
        """删除当前学生的全部评分结果（所有页），保留答卷图像和题目模板。"""
        exam, sid = self.current_exam(), self.current_student()
        if not exam or not sid:
            common.warn(self, "请先选择考试与学生")
            return
        if not common.confirm(
                self, f"删除 {self.name_of(sid)} 的全部评分结果？\n"
                      "所有页的分数和批注结果都会删除，答卷图像与题目模板保留。"):
            return
        n = db.delete_student_scores(exam["id"], sid)
        self._cancel_score_input()
        self.on_student_changed()
        self.refresh_student_row(sid)
        self.recog_hint.setText(
            f"已删除 {n} 条评分结果，该生状态和得分已重置，可重新识别。")
        self.win.mark_dirty()
    def on_page_changed(self, index: int):
        if index < 0 or index >= len(self.images):
            self.update_page_controls()
            return
        exam, sid = self.current_exam(), self.current_student()
        if not exam or not sid:
            return
        self.page_no = self.images[index]["page_no"]
        self.load_page(exam, sid, self.page_no)
        self.refresh_overlay()
        self.update_page_controls()

    def load_page(self, exam, sid, page_no: int):
        """加载该生指定页答卷并按该页模板配准。"""
        im = next((x for x in self.images if int(x["page_no"]) == int(page_no)), None)
        if not im:
            self.aligned = None
            self.aligned_path = None
            self._img_shown = False
            self.view.placeholder = "该生这一页尚未采集图像"
            self.view.set_image(None)
            return
        path = im["path"]
        if self.aligned_path == path and self.aligned is not None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ctx = recognizer.align_sheet(exam, path, page_no=int(page_no), max_side=1200)
            self.aligned = ctx["aligned"]
            self.aligned_path = path
            self.view.set_image(self.aligned)
            self._img_shown = True
        except Exception as e:
            self.aligned = None
            self._img_shown = False
            self.view.placeholder = "图像读取失败"
            self.view.set_image(path)
            self.recog_hint.setText(f"配准失败，按原图显示：{e}")
        finally:
            QApplication.restoreOverrideCursor()

    # ---------- 表格 --------------
    def fill_table(self, items, source="ai"):
        self._loading = True
        self.rows = items
        self.table.setRowCount(len(items))
        for i, it in enumerate(items):
            qno_item = QTableWidgetItem(str(it.get("qno", "")))
            qno_item.setData(Qt.UserRole, it)
            qno_item.setFlags(qno_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, qno_item)
            full_item = QTableWidgetItem(f"{float(it.get('full_score') or 0):g}")
            full_item.setFlags(full_item.flags() & ~Qt.ItemIsEditable)
            full_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, 1, full_item)
            obtain_item = QTableWidgetItem(f"{float(it.get('obtain') or 0):g}")
            obtain_item.setFlags(obtain_item.flags() | Qt.ItemIsEditable)
            obtain_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, 2, obtain_item)
            deduct_item = QTableWidgetItem("0")
            deduct_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, 3, deduct_item)
            self._set_deduct_text(i, float(it.get("deduct") or 0))
            mark_item = QTableWidgetItem("")
            mark_item.setFlags(mark_item.flags() & ~Qt.ItemIsEditable)
            mark_item.setTextAlignment(Qt.AlignCenter)
            mark_item.setToolTip("识别出的批注结果，只读；得分/扣分请用上方浮动栏修改")
            self.table.setItem(i, 4, mark_item)
            self._set_mark_display(i, it.get("mark_type") or "none")
        self._loading = False
        self.update_total()
        if items:
            self.table.selectRow(0)
            self._update_score_bar(0)
        else:
            self._update_score_bar(-1)

    def on_cell_selected(self, row: int, col: int, _prev_row: int, _prev_col: int):
        self._update_score_bar(row)
        self.load_detail(row)
        if self._loading or row < 0 or row >= len(self.rows):
            return
        qid = (self.rows[row] or {}).get("question_id")
        q = self.qmeta.get(qid) or {}
        page = int(q.get("page") or 1)
        if page == self.page_no or not self.images:
            return
        for i in range(self.page_combo.count()):
            if int(self.page_combo.itemData(i) or 1) == page:
                self.page_combo.setCurrentIndex(i)
                break

    def load_detail(self, row: int):
        if self._loading or row < 0 or row >= len(self.rows):
            return
        it = self.rows[row]
        self._loading = True
        self.know.setText(it.get("knowledge") or "")
        self._loading = False

    def store_detail(self, *_):
        if self._loading:
            return
        row = self.table.currentRow()
        if row < 0 or row >= len(self.rows):
            return
        self.rows[row]["knowledge"] = self.know.text().strip()

    def update_total(self):
        total = 0.0
        for r in range(self.table.rowCount()):
            try:
                total += float(self.table.item(r, 2).text() or 0)
            except Exception:
                pass
        if total or self.table.rowCount():
            self.save_hint.setText(f"当前合计 {total:g} 分。修改后点“保存并确认”，该生数据才进入统计。")

    def _select_row(self, row: int):
        if 0 <= row < self.table.rowCount():
            # 已经是当前行时不要重复 setCurrentCell：
            # 否则用户把列表滚到下面后，再改分会被强行拉回当前行，手感很跳。
            if self.table.currentRow() == row:
                return
            self.table.selectRow(row)
            self.table.setCurrentCell(row, 2)

    def _set_mark_display(self, row: int, mark: str):
        it = self.table.item(row, 4)
        if it is None:
            return
        mark = mark or "none"
        it.setText(MARK_TEXT.get(mark, str(mark)))
        it.setData(Qt.UserRole, mark)
        it.setForeground(QColor(MARK_COLORS.get(mark, "#475569")))
        it.setTextAlignment(Qt.AlignCenter)

    def _set_deduct_text(self, row: int, deduct: float):
        it = self.table.item(row, 3)
        if it is None:
            return
        deduct = max(0.0, abs(float(deduct or 0)))
        it.setText(f"-{deduct:g}" if deduct > 1e-9 else "0")
        it.setForeground(QColor("#dc2626" if deduct > 1e-9 else "#475569"))
        it.setTextAlignment(Qt.AlignCenter)

    def _apply_score(self, row: int, obtain: float, mark: str = ""):
        full = float(self.table.item(row, 1).text() or 0)
        obtain = max(0.0, min(full, float(obtain)))
        deduct = round(full - obtain, 2)
        if not mark:
            mark = "none" if deduct <= 0 else ("cross" if deduct >= full else "half_check")
        self._loading = True
        try:
            self.table.item(row, 2).setText(f"{obtain:g}")
            self._set_deduct_text(row, deduct)
            self._set_mark_display(row, mark)
            if row < len(self.rows):
                self.rows[row]["obtain"] = obtain
                self.rows[row]["deduct"] = deduct
                self.rows[row]["mark_type"] = mark
        finally:
            self._loading = False
        self._sync_score_bar_score(row)
        self._select_row(row)
        self.update_total()
        QTimer.singleShot(0, self.refresh_overlay)

    def on_cell_changed(self, item):
        if self._loading:
            return
        row = item.row()
        if item.column() not in (2, 3):
            return
        full = float(self.table.item(row, 1).text() or 0)
        try:
            value = float(item.text() or 0)
        except Exception:
            common.warn(self, "得分/扣分必须是数字")
            self._loading = True
            try:
                if item.column() == 3:
                    other = float(self.table.item(row, 2).text() or 0)
                    self._set_deduct_text(row, max(0.0, full - other))
                else:
                    other = float(self.table.item(row, 3).text() or 0)
                    item.setText(f"{max(0.0, full - abs(other)):g}")
            finally:
                self._loading = False
            return
        if item.column() == 3:  # 扣分（显示为负数，输入正负都可）
            deduct = max(0.0, min(full, abs(value)))
            mark = "none" if deduct <= 0 else ("cross" if deduct >= full else "half_check")
            self._apply_score(row, full - deduct, mark)
        else:  # 得分
            obtain = max(0.0, min(full, value))
            mark = "none" if obtain >= full else ("cross" if obtain <= 0 else "half_check")
            self._apply_score(row, obtain, mark)

    def select_question_box(self, row: int):
        """单击题目行只负责选中，不直接改分。"""
        if row < 0 or row >= self.table.rowCount():
            return
        if self._score_buffer:
            self._commit_score_buffer()
        else:
            self._score_timer.stop()
            self._restore_op_hint()
        self._select_row(row)
        self._update_score_bar(row)
        self.view.setFocus(Qt.MouseFocusReason)

    def _cancel_score_input(self):
        self._score_buffer = ""
        if hasattr(self, "_score_timer"):
            self._score_timer.stop()
        if hasattr(self, "op_hint"):
            self._restore_op_hint()

    def _row_title(self, row: int) -> str:
        item = self.table.item(row, 0)
        return f"第 {item.text()} 题" if item is not None else f"第 {row + 1} 行"

    def set_question_score(self, row: int, obtain: float, mark: str = ""):
        if row < 0 or row >= self.table.rowCount():
            return
        self._apply_score(row, obtain, mark)

    def deduct_points(self, row: int, amount: float):
        if row < 0 or row >= self.table.rowCount():
            return
        full = float(self.table.item(row, 1).text() or 0)
        try:
            cur = abs(float(self.table.item(row, 3).text() or 0))
        except Exception:
            cur = 0.0
        new_deduct = min(full, cur + max(0.0, float(amount)))
        self._apply_score(row, full - new_deduct, "")
        self.recog_hint.setText(
            f"{self._row_title(row)}：扣 {new_deduct:g} 分，得 {full - new_deduct:g} 分。")

    def _update_score_bar(self, row: int):
        if row < 0 or row >= self.table.rowCount():
            self.score_bar.hide()
            return
        it = self.table.item(row, 0)
        self.score_bar_title.setText(
            f"第 {it.text()} 题" if it is not None else f"第 {row + 1} 题")
        self._sync_score_bar_score(row)
        self.score_input.clear()
        self.score_bar.adjustSize()
        self.score_bar.show()
        self.score_bar.raise_()
        self._position_score_bar()

    def _sync_score_bar_score(self, row: int = -1):
        if row < 0:
            row = self.table.currentRow()
        if row < 0 or row >= self.table.rowCount():
            return
        try:
            full = float(self.table.item(row, 1).text() or 0)
            obtain = float(self.table.item(row, 2).text() or 0)
        except Exception:
            return
        self.score_bar_score.setText(f"当前 {obtain:g}/{full:g}")

    def _position_score_bar(self):
        if not hasattr(self, "score_bar") or not self.score_bar.isVisible():
            return
        self.score_bar.adjustSize()
        bar_w, bar_h = self.score_bar.width(), self.score_bar.height()
        x = (self.view.width() - bar_w) // 2
        y = self.view.height() - bar_h - 12
        x = max(8, min(self.view.width() - bar_w - 8, x))
        y = max(8, min(self.view.height() - bar_h - 8, y))
        self.score_bar.move(x, y)
        self.score_bar.raise_()

    def _score_bar_set(self, kind: str):
        row = self.table.currentRow()
        if row < 0 or row >= self.table.rowCount():
            return
        full = float(self.table.item(row, 1).text() or 0)
        if kind == "full":
            self.set_question_score(row, full, "none")
        else:
            self.set_question_score(row, 0, "cross")

    def _score_bar_input(self):
        row = self.table.currentRow()
        text = self.score_input.text().strip()
        if row < 0 or not text:
            return
        deduct_mode = text.startswith(("-", "扣", "减"))
        number = text[1:] if deduct_mode and text[:1] in "-扣减" else text
        try:
            value = float(number)
        except Exception:
            common.warn(self, "输入框里必须是数字，例如 8 或 -2")
            return
        full = float(self.table.item(row, 1).text() or 0)
        if deduct_mode:
            deduct = max(0.0, min(full, abs(value)))
            obtain = full - deduct
            msg = f"{self._row_title(row)}：扣 {deduct:g} 分，得 {obtain:g} 分。"
        else:
            obtain = max(0.0, min(full, value))
            msg = f"{self._row_title(row)}：得分设为 {obtain:g} 分。"
        self.score_input.clear()
        self._apply_score(row, obtain, "")
        self.recog_hint.setText(msg)
        self.view.setFocus(Qt.OtherFocusReason)

    def _handle_view_key(self, event) -> bool:
        row = self.table.currentRow()
        if row < 0 or row >= self.table.rowCount():
            return False
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._commit_score_buffer()
            return True
        if key == Qt.Key_Escape:
            self._score_buffer = ""
            self._score_timer.stop()
            self._restore_op_hint()
            return True
        if key == Qt.Key_Backspace:
            if self._score_buffer:
                self._score_buffer = self._score_buffer[:-1]
                self._show_score_buffer(row)
            return True
        text = event.text()
        if len(text) == 1 and (text.isdigit() or text == "."):
            if text == "." and "." in self._score_buffer:
                return True
            if text == "." and not self._score_buffer:
                self._score_buffer = "0."
            else:
                self._score_buffer += text
            if len(self._score_buffer) > 6:
                self._score_buffer = self._score_buffer[:6]
            self._show_score_buffer(row)
            self._score_timer.start()
            return True
        if key in (Qt.Key_Up, Qt.Key_Right, Qt.Key_Down, Qt.Key_Left):
            self._commit_score_buffer()
            step = 0.5 if event.modifiers() & Qt.ShiftModifier else 1.0
            direction = 1.0 if key in (Qt.Key_Up, Qt.Key_Right) else -1.0
            self._step_score(row, direction * step)
            return True
        return False

    def _show_score_buffer(self, row: int):
        if not self._score_buffer:
            self._restore_op_hint()
            return
        self.op_hint.setText(
            f"{self._row_title(row)}输入得分：{self._score_buffer}"
            "（Enter 确认，Esc 取消，Backspace 删除）")

    def _restore_op_hint(self):
        self.op_hint.setText(
            "操作：单击题目行选中并弹出浮动栏；也可直接输入数字作为得分，"
            "↑/→ 加 1 分，↓/← 减 1 分，Shift+方向键每次 0.5 分；"
            "Enter 确认输入，Esc 取消。")

    def _commit_score_buffer(self):
        self._score_timer.stop()
        buf = self._score_buffer
        self._score_buffer = ""
        self._restore_op_hint()
        if not buf:
            return
        row = self.table.currentRow()
        if row < 0 or row >= self.table.rowCount():
            return
        try:
            value = float(buf)
        except Exception:
            self.recog_hint.setText("输入不是有效数字，已取消。")
            return
        full = float(self.table.item(row, 1).text() or 0)
        if value > full:
            value = full
            self.recog_hint.setText(f"输入超过本题满分，已按 {full:g} 分处理。")
        self._apply_score(row, value, "")
        self.recog_hint.setText(f"{self._row_title(row)}：得分设为 {value:g} 分。")

    def _step_score(self, row: int, delta: float):
        if row < 0 or row >= self.table.rowCount():
            return
        try:
            cur = float(self.table.item(row, 2).text() or 0)
        except Exception:
            cur = 0.0
        full = float(self.table.item(row, 1).text() or 0)
        new = max(0.0, min(full, cur + float(delta)))
        if abs(new - cur) < 1e-9:
            self.recog_hint.setText(
                f"{self._row_title(row)}已经是{('满分' if cur >= full else '0 分')}，无法继续。")
            return
        self._apply_score(row, new, "")
        self.recog_hint.setText(f"{self._row_title(row)}：当前得分 {new:g} 分。")

    def eventFilter(self, obj, event):
        if obj is self.view:
            if event.type() in (QEvent.Resize, QEvent.Wheel, QEvent.MouseButtonRelease):
                QTimer.singleShot(0, self._position_score_bar)
            if event.type() == QEvent.KeyPress and self._handle_view_key(event):
                return True
        return super().eventFilter(obj, event)

    # ---------- 图像叠加 ----------
    def refresh_overlay(self):
        """按题号/文字识别，不使用版面坐标；只保留教师改分后的浮动栏。"""
        if self.aligned is None:
            return
        if not self._img_shown:
            self.view.set_image(self.aligned)
            self._img_shown = True
        self._update_score_bar(self.table.currentRow())

    # ---------- 识别 ----------
    def recognize_current(self):
        exam, sid = self.current_exam(), self.current_student()
        if not exam or not sid:
            common.warn(self, "请先选择考试与学生")
            return
        if not self.images:
            common.warn(self, "该生还没有答卷图像，请先到“试卷录入”页采集")
            return
        if not exam.get("template_path") or not self.qmeta:
            common.warn(self, "该考试还没有题库（题号/分值/题干）。请先到“考试设置”页建立题库。")
            return
        cfg = db.get_ai_config()
        if not ai_client.is_ready(cfg) and not common.confirm(
                self, "AI 未启用：无法读取题号和红笔符号，只能人工评分。是否继续？"):
            return
        self._run_recognition(exam, sid, cfg, save=True, mark_reviewed=False)

    def _run_recognition(self, exam, sid, cfg, save=True, mark_reviewed=False,
                         progress=None) -> dict:
        dlg = common.WaitDialog(
            self, f"正在识别 {self.name_of(sid)} 的答卷…\n模型：{cfg.get('model') or 'AI 未启用'}")
        holder = {}
        worker = common.Worker(
            lambda: recognizer.recognize_student_text(exam, sid, self.images, cfg, progress, save=save), self)
        loop = QEventLoop()

        def on_done(res):
            holder["res"] = res
            loop.quit()

        def on_failed(msg):
            holder["err"] = msg
            loop.quit()

        worker.done.connect(on_done)
        worker.failed.connect(on_failed)
        if progress:
            worker.note.connect(dlg.setLabelText)
        dlg.canceled.connect(loop.quit)
        worker.start()
        dlg.show()
        loop.exec()
        dlg.close()
        worker.wait(5000)
        if holder.get("err"):
            common.ai_error(self, holder['err'], "答卷识别",
                            "本地批注检测结果不受影响，修正 软件设置后可重新识别。")
            return {}
        res = holder.get("res")
        if not res:
            if dlg.wasCanceled():
                self.recog_hint.setText("已取消识别。")
            return {}
        self.aligned = res.get("aligned")
        self.aligned_path = ""
        self._img_shown = False
        self.recog_hint.setText(
            f"{res.get('register_msg', '')}｜{res.get('quality', '')}｜"
            f"有红笔符号 {res.get('marked_count', 0)} 题"
            f"｜未匹配题号/文字 {res.get('unmatched', 0)} 项"
            f"｜待人工确认 {res.get('review_count', 0)} 题"
            + (f"｜AI失败 {len(res.get('ai_errors') or [])} 页"
               if res.get("ai_errors") else ""))
        items = res["items"]
        for it in items:
            it["knowledge"] = it.get("knowledge") or ""
        if save:
            db.set_reviewed(exam["id"], sid, 1 if mark_reviewed else 0)
            self.win.mark_dirty()
            self.refresh_student_row(sid)
        if self.images:
            self.page_no = int(self.images[0]["page_no"])
            self.page_combo.blockSignals(True)
            self.page_combo.setCurrentIndex(0)
            self.page_combo.blockSignals(False)
            self.load_page(exam, sid, self.page_no)
        self.fill_table(items, source="ai")
        self.refresh_overlay()
        self.update_page_controls()
        if self.table.rowCount():
            self._select_row(0)
        page_errors = res.get("ai_errors") or []
        if page_errors and progress is None:
            common.ai_error(self, "；".join(page_errors[:3]), "答卷识别（部分页面）",
                            f"共有 {len(page_errors)} 页识别失败，已成功的页面仍可正常复核；"
                            "修正 软件设置后可重新识别。")
        return res

    def name_of(self, sid):
        for r in range(self.stu_table.rowCount()):
            if self.stu_table.item(r, 0).data(Qt.UserRole) == sid:
                return self.stu_table.item(r, 0).text()
        return "该生"

    def refresh_student_row(self, sid):
        exam = self.current_exam()
        if not exam:
            return
        scores = db.get_scores(exam["id"], sid)
        images = db.list_images(exam["id"], sid)
        total = sum(float(s["obtain_score"] or 0) for s in scores)
        reviewed = db.is_reviewed(exam["id"], sid)
        for r in range(self.stu_table.rowCount()):
            if self.stu_table.item(r, 0).data(Qt.UserRole) == sid:
                if reviewed and scores:
                    status = "已复核"
                elif scores:
                    status = "已保存待复核"
                elif images:
                    status = "已采集待识别"
                else:
                    status = "未采集"
                it = self.stu_table.item(r, 1)
                it.setText(status)
                it.setForeground(QColor(STATUS_COLORS[status]))
                self.stu_table.item(r, 2).setText(f"{total:g}" if scores else "—")
                break
        done = sum(1 for r in range(self.stu_table.rowCount())
                   if self.stu_table.item(r, 1) and self.stu_table.item(r, 1).text() == "已复核")
        self.stu_summary.setText(f"{done}/{self.stu_table.rowCount()}")

    def batch_recognize(self, _checked=False):
        exam = self.current_exam()
        if not exam:
            common.warn(self, "请先选择考试")
            return
        if not exam.get("template_path") or not self.qmeta:
            common.warn(self, "该考试还没有题库，无法按题号/题干匹配")
            return
        cfg = db.get_ai_config()
        ai_ready = ai_client.is_ready(cfg)
        if not ai_ready and not common.confirm(
                self, "AI 未启用：无法读取题号和红笔符号，批量识别会把有红笔的题标为待复核。"
                      "是否继续批量处理所有学生？"):
            return
        reviewed = db.reviewed_map(exam["id"])
        images = {}
        for im in db.list_images(exam["id"]):
            images.setdefault(im["student_id"], []).append(im)
        sids = []
        for r in range(self.stu_table.rowCount()):
            sid = self.stu_table.item(r, 0).data(Qt.UserRole)
            if images.get(sid):
                sids.append(sid)
        if not sids:
            common.info(self, "没有可识别的学生：请先为考试采集学生答卷图像。")
            return
        reviewed_count = sum(1 for sid in sids if reviewed.get(sid))
        include_reviewed = True
        if reviewed_count:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Question)
            box.setWindowTitle("批量识别全部学生")
            box.setText(f"检测到 {reviewed_count} 名已复核学生。")
            box.setInformativeText(
                "重新识别：覆盖这些学生的现有成绩，并重置为待复核。\n"
                "保留原结果：跳过已复核学生，只识别其余学生。")
            re_btn = box.addButton("重新识别", QMessageBox.AcceptRole)
            keep_btn = box.addButton("保留原结果", QMessageBox.ActionRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.setDefaultButton(keep_btn)
            box.exec()
            clicked = box.clickedButton()
            if clicked not in (re_btn, keep_btn):
                return
            include_reviewed = clicked is re_btn
        targets = [(sid, images[sid]) for sid in sids
                   if include_reviewed or not reviewed.get(sid)]
        if not targets:
            common.info(self, "已复核学生的原结果已全部保留，没有需要识别的学生。")
            return
        progress = QProgressDialog("准备中…", "停止", 0, len(targets), self)
        progress.setWindowTitle("批量识别全部学生")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        errors = []
        ai_errors = []
        processed = 0
        canceled = False
        page_limit = max(1, min(30, int(cfg.get("ai_concurrency") or 8)))
        # 每名学生内部最多 4 页并行；按本次实际平均页数反推可并行的学生数。
        # 4 页/人、8 页上限 → 2 名学生并行；1 页/人、30 页上限 → 最多 30 名学生。
        # 模型请求层还有统一闸门，不会超过用户设置的总页数。
        avg_pages = sum(len(imgs) for _, imgs in targets) / max(1, len(targets))
        student_workers = min(len(targets), max(1, math.ceil(page_limit / max(1.0, avg_pages))))
        workers = student_workers if ai_ready else min(3, len(targets))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(recognizer.recognize_student_text, exam, sid, imgs, cfg, save=True): sid
                for sid, imgs in targets
            }
            pending = set(futures)
            while pending:
                if progress.wasCanceled():
                    canceled = True
                    break
                done, pending = wait(pending, timeout=0.25,
                                     return_when=FIRST_COMPLETED)
                for fut in done:
                    sid = futures[fut]
                    processed += 1
                    try:
                        res = fut.result() or {}
                        for msg in res.get("ai_errors") or []:
                            ai_errors.append(f"{self.name_of(sid)}：{msg}")
                    except Exception as e:
                        errors.append(f"{self.name_of(sid)}：{e}")
                progress.setValue(processed)
                if pending:
                    progress.setLabelText(
                        f"正在识别（{processed + 1}/{len(targets)}）…")
                QApplication.processEvents()
        if not canceled:
            progress.setValue(len(targets))
        # 刷新列表
        self.on_exam_changed()
        self.win.mark_dirty()
        if canceled:
            msg = f"批量识别已停止：已处理 {processed} 人，{processed - len(errors)} 人成功。"
        elif not ai_ready:
            msg = f"批量本地批注检测完成：{processed - len(errors)} 人成功，请逐一复核符号与得分。"
        else:
            msg = f"批量识别完成：{processed - len(errors)} 人成功，请逐一复核。"
        if not include_reviewed and reviewed_count:
            msg += f"（已保留 {reviewed_count} 名已复核学生的原结果）"
        if errors:
            msg += "\n失败：" + "；".join(errors[:5])
        if ai_errors:
            conc_errors = [e for e in ai_errors if _looks_like_concurrency_error(e)]
            if conc_errors and page_limit > 4:
                suggested = max(1, page_limit // 2)
                if suggested >= page_limit:
                    suggested = max(1, page_limit - 1)
                msg += (f"\n注意：有 {len(ai_errors)} 页 AI 识别失败，其中 {len(conc_errors)} 页"
                        f"是超时/限流类错误，当前“AI 同时识别页数”为 {page_limit} 页。"
                        f"建议先降到 {suggested} 页后重试这些学生；降并发后仍失败，再检查网络、额度或模型。")
            elif conc_errors:
                msg += (f"\n注意：有 {len(ai_errors)} 页 AI 识别失败（超时/限流），"
                        f"当前并发已较低（{page_limit} 页），优先检查网络、服务商额度或模型是否可用。")
            else:
                msg += (f"\n注意：有 {len(ai_errors)} 页 AI 识别失败，错误不像并发限流；"
                        f"请检查模型名称、API 地址或服务商状态。")
        common.info(self, msg)

    def save_sheet(self):
        exam, sid = self.current_exam(), self.current_student()
        if not exam or not sid:
            common.warn(self, "请先选择考试与学生")
            return
        if not self.table.rowCount():
            common.warn(self, "没有可保存的题目结果")
            return
        self.store_detail()
        for r in range(self.table.rowCount()):
            meta = self.table.item(r, 0).data(Qt.UserRole) or {}
            qid = meta.get("question_id")
            try:
                full = float(self.table.item(r, 1).text() or 0)
                obtain = max(0.0, min(full, float(self.table.item(r, 2).text() or 0)))
                deduct = max(0.0, round(full - obtain, 2))
            except Exception:
                common.warn(self, f"第 {r + 1} 行得分/扣分不是数字")
                return
            mark_item = self.table.item(r, 4)
            mark = (mark_item.data(Qt.UserRole) if mark_item is not None else "none") or "none"
            meta = self.rows[r] if r < len(self.rows) else {}
            db.update_score(exam["id"], sid, qid,
                            obtain_score=obtain, deduct_score=deduct, mark_type=mark,
                            error_reason=(meta.get("error_reason") or "").strip(),
                            knowledge=(meta.get("knowledge") or "").strip(),
                            is_edited=1)
        db.set_reviewed(exam["id"], sid, 1)
        total = sum(float(self.table.item(r, 2).text() or 0) for r in range(self.table.rowCount()))
        self.recog_hint.setText(f"已保存并确认：{self.table.rowCount()} 题，总分 {total:g} 分。")
        self.refresh_student_row(sid)
        self.win.mark_dirty()
