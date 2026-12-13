# -*- coding: utf-8 -*-
"""本地图表统计与可视化（全部本地计算，不调用 AI）。"""
import time
from collections import OrderedDict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFrame, QGridLayout,
                              QHBoxLayout, QHeaderView, QLabel, QScrollArea, QTableWidget,
                              QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .. import charts, stats
from ..config import MARK_TYPE_LABEL
from . import common
from .widgets import ChartView


class StudentDetailDialog(QDialog):
    def __init__(self, parent, stat: dict, full: float):
        super().__init__(parent)
        self.setWindowTitle(f"{stat['name']} · 成绩明细")
        self.resize(720, 620)
        lay = QVBoxLayout(self)
        head = QLabel(f"{stat['name']}　总分 {stat['obtain']:g} / {full:g}　"
                      f"得分率 {stat['rate']:.1f}%　班级第 {stat['rank'] or '—'} 名")
        head.setObjectName("CardTitle")
        lay.addWidget(head)
        table = QTableWidget(len(stat["questions"]), 6)
        table.setHorizontalHeaderLabels(["题号", "得分", "满分", "扣分", "批注符号", "知识点"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for i, r in enumerate(stat["questions"]):
            table.setItem(i, 0, QTableWidgetItem(str(r["qno"])))
            table.setItem(i, 1, QTableWidgetItem(f"{float(r['obtain_score'] or 0):g}"))
            table.setItem(i, 2, QTableWidgetItem(f"{float(r['full_score'] or 0):g}"))
            table.setItem(i, 3, QTableWidgetItem(f"{abs(float(r['deduct_score'] or 0)):g}"))
            table.setItem(i, 4, QTableWidgetItem(MARK_TYPE_LABEL.get(r["mark_type"], r["mark_type"])))
            table.setItem(i, 5, QTableWidgetItem(r["knowledge"] or ""))
        lay.addWidget(table, 1)
        if stat["knowledge_loss"]:
            lay.addWidget(common.card_title("失分知识点"))
            txt = "　".join(f"{k}（扣 {v:g} 分）" for k, v in stat["knowledge_loss"][:6])
            lay.addWidget(common.hint(txt))
        if stat["wrongs"]:
            lay.addWidget(common.card_title("错题与错因"))
            reasons = []
            for w in stat["wrongs"][:8]:
                reasons.append(f"第{w['qno']}题 {w['error_reason'] or '未填写错因'}")
            lay.addWidget(common.hint("；".join(reasons)))


class StatsPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.summary = None
        self._cache = OrderedDict()
        self._cache_limit = 4
        self._suppress_combo = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        root = QVBoxLayout(inner)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(10)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        root.addWidget(common.page_title("图表统计", "分数、正确率、知识点全部本地计算；不消耗任何 Token"))

        top = common.card()
        row = QHBoxLayout()
        row.addWidget(common.card_title("考试"))
        self.exam_combo = QComboBox()
        self.exam_combo.setMinimumWidth(320)
        row.addWidget(self.exam_combo)
        self.tip = common.hint("")
        row.addWidget(self.tip)
        row.addStretch(1)
        self.time_label = common.hint("")
        self.time_label.setMaximumWidth(300)
        row.addWidget(self.time_label)
        self.btn_refresh = common.button("更新统计")
        self.btn_refresh.setToolTip("重新计算并重绘全部图表；平时页面使用已生成缓存")
        row.addWidget(self.btn_refresh)
        top.layout().addLayout(row)
        root.addWidget(top)

        self.kpi_grid = QGridLayout()
        self.kpi_grid.setSpacing(10)
        self.kpi_labels = {}
        kpis = [("num", "参加人数"), ("avg", "平均分"), ("range", "最高 / 最低"),
                ("pass", "及格率"), ("good", "优秀率"), ("review", "复核进度")]
        for i, (key, label) in enumerate(kpis):
            card = common.card()
            v = QLabel("—")
            v.setObjectName("Kpi")
            t = QLabel(label)
            t.setObjectName("KpiLabel")
            card.layout().addWidget(v)
            card.layout().addWidget(t)
            self.kpi_grid.addWidget(card, 0, i)
            self.kpi_labels[key] = v
        root.addLayout(self.kpi_grid)

        self.chart_box = QWidget()
        grid = QGridLayout(self.chart_box)
        grid.setSpacing(10)
        self.chart_labels = {}
        for i, (key, title) in enumerate([("dist", "分数段分布"), ("q", "各题正确率"),
                                          ("k", "知识点失分率"), ("pie", "及格率占比")]):
            card = common.card()
            card.setFixedHeight(205)
            card.layout().addWidget(common.card_title(title))
            lab = ChartView(min_height=168)
            card.layout().addWidget(lab, 1)
            grid.addWidget(card, i // 2, i % 2)
            self.chart_labels[key] = lab
        self.chart_box.setFixedHeight(420)
        root.addWidget(self.chart_box)

        self.tabs = QTabWidget()
        self.stu_table = QTableWidget(0, 5)
        self.stu_table.setHorizontalHeaderLabels(["姓名", "总分", "得分率", "班级名次", "错题数"])
        self.q_table = QTableWidget(0, 7)
        self.q_table.setHorizontalHeaderLabels(["题号", "分值", "平均得分", "正确率", "失分人数", "知识点", "高频错因"])
        self.k_table = QTableWidget(0, 4)
        self.k_table.setHorizontalHeaderLabels(["知识点", "总分值", "实得分", "失分率"])
        for t in (self.stu_table, self.q_table, self.k_table):
            t.verticalHeader().setVisible(False)
            t.setEditTriggers(QAbstractItemView.NoEditTriggers)
            t.setSelectionBehavior(QAbstractItemView.SelectRows)
            t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tabs.addTab(self.stu_table, "学生成绩")
        self.tabs.addTab(self.q_table, "题目正确率")
        self.tabs.addTab(self.k_table, "知识点掌握")
        self.tabs.setMinimumHeight(280)
        root.addWidget(self.tabs, 1)

        self.exam_combo.currentIndexChanged.connect(self.on_exam_changed)
        self.btn_refresh.clicked.connect(lambda: self.refresh(force=True))
        self.stu_table.doubleClicked.connect(self.open_student)
        self.chart_labels["dist"].setText("选择考试后显示图表")
        self.stu_table.doubleClicked.connect(self.open_student)
        self.refresh_exams()

    def refresh_exams(self):
        keep = self.exam_combo.currentData()
        # 填充期间屏蔽信号，避免补发 currentIndexChanged 导致重复计算。
        self._suppress_combo = True
        try:
            common.fill_exams(self.exam_combo, empty_text="请选择考试", keep=keep)
        finally:
            self._suppress_combo = False
        self.refresh()

    def on_exam_changed(self, *_):
        if self._suppress_combo:
            return
        self.refresh()

    def refresh(self, force=False):
        eid = self.exam_combo.currentData()
        if not eid:
            self.summary = None
            self.time_label.setText("")
            for v in self.kpi_labels.values():
                v.setText("—")
            for lab in self.chart_labels.values():
                lab.set_chart(charts.to_qpixmap(charts.fig_pass_pie({"students": []})))
            self.stu_table.setRowCount(0)
            self.q_table.setRowCount(0)
            self.k_table.setRowCount(0)
            self.tip.setText("请选择一场考试查看统计")
            return
        cached = self._cache.get(eid)
        if cached is not None and not force:
            self._cache.move_to_end(eid)
            self.render(cached["summary"], cached["pixmaps"], cached["generated"], cached=True)
            return
        summary = stats.exam_summary(eid)
        pixmaps = {
            "dist": charts.to_qpixmap(charts.fig_score_distribution(summary, show_title=False)),
            "q": charts.to_qpixmap(charts.fig_question_rate(summary, show_title=False)),
            "k": charts.to_qpixmap(charts.fig_knowledge_loss(summary, show_title=False)),
            "pie": charts.to_qpixmap(charts.fig_pass_pie(summary, show_title=False)),
        }
        generated = time.strftime("%Y-%m-%d %H:%M:%S")
        self._cache[eid] = {"summary": summary, "pixmaps": pixmaps, "generated": generated}
        self._cache.move_to_end(eid)
        while len(self._cache) > self._cache_limit:
            self._cache.popitem(last=False)
        self.render(summary, pixmaps, generated, cached=False)

    def render(self, s: dict, pixmaps=None, generated="", cached=False):
        self.summary = s
        if s["student_count"] == 0:
            self.tip.setText("本场考试尚无已确认成绩，先到“试卷识别”页完成评分。")
        else:
            self.tip.setText(f"共 {s['question_count']} 题，卷面 {s['total_full']:g} 分；"
                             f"已复核 {s['reviewed_count']}/{s['student_count']} 人；"
                             f"待评分答卷 {s['pending_count']} 份")
        if generated:
            text = f"生成 {generated}" + ("（缓存）" if cached else "")
            self.time_label.setText(text)
            self.time_label.setToolTip(
                "当前显示的是上次生成结果；数据有变化时请点“更新统计”重新计算。" if cached else
                "已按最新数据重新计算并生成图表。")
        self.kpi_labels["num"].setText(f"{s['student_count']} 人")
        self.kpi_labels["avg"].setText(f"{s['avg']:.1f}")
        self.kpi_labels["range"].setText(f"{s['max']:g} / {s['min']:g}")
        self.kpi_labels["pass"].setText(f"{s['pass_rate']:.1f}%")
        self.kpi_labels["good"].setText(f"{s['good_rate']:.1f}%")
        self.kpi_labels["review"].setText(f"{s['reviewed_count']}/{s['student_count']}")

        if pixmaps:
            for key, lab in self.chart_labels.items():
                lab.set_chart(pixmaps[key])

        ranked = sorted(s["students"], key=lambda x: -x["obtain"])
        self.stu_table.setRowCount(len(ranked))
        for i, st in enumerate(ranked):
            rate = st["obtain"] / s["total_full"] * 100 if s["total_full"] else 0
            it = QTableWidgetItem(st["name"])
            it.setData(Qt.UserRole, st["student_id"])
            self.stu_table.setItem(i, 0, it)
            self.stu_table.setItem(i, 1, QTableWidgetItem(f"{st['obtain']:g}"))
            self.stu_table.setItem(i, 2, QTableWidgetItem(f"{rate:.1f}%"))
            self.stu_table.setItem(i, 3, QTableWidgetItem(str(i + 1)))
            self.stu_table.setItem(i, 4, QTableWidgetItem(str(st["wrong"])))

        qs = s["questions"]
        self.q_table.setRowCount(len(qs))
        for i, q in enumerate(qs):
            self.q_table.setItem(i, 0, QTableWidgetItem(str(q["qno"])))
            self.q_table.setItem(i, 1, QTableWidgetItem(f"{q['full']:g}"))
            self.q_table.setItem(i, 2, QTableWidgetItem(f"{q['avg']:.1f}"))
            self.q_table.setItem(i, 3, QTableWidgetItem(f"{q['correct_rate']:.1f}%"))
            self.q_table.setItem(i, 4, QTableWidgetItem(str(q["wrong_n"])))
            self.q_table.setItem(i, 5, QTableWidgetItem(q["knowledge"] or ""))
            self.q_table.setItem(i, 6, QTableWidgetItem(q["top_reason"] or ""))

        ks = s["knowledge"]
        self.k_table.setRowCount(len(ks))
        for i, k in enumerate(ks):
            self.k_table.setItem(i, 0, QTableWidgetItem(k["knowledge"]))
            self.k_table.setItem(i, 1, QTableWidgetItem(f"{k['full']:g}"))
            self.k_table.setItem(i, 2, QTableWidgetItem(f"{k['obtain']:g}"))
            self.k_table.setItem(i, 3, QTableWidgetItem(f"{k['loss_rate']:.1f}%"))

    def open_student(self):
        row = self.stu_table.currentRow()
        if row < 0 or not self.summary:
            return
        sid = self.stu_table.item(row, 0).data(Qt.UserRole)
        stat = stats.student_stat(self.summary["exam"]["id"], sid)
        if not stat:
            common.warn(self, "该生暂无成绩")
            return
        StudentDetailDialog(self, stat, self.summary["total_full"]).exec()
