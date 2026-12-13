# -*- coding: utf-8 -*-
"""跨考试长期汇总分析（按知识点聚合，不要求题号一致）。"""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFrame,
                              QHBoxLayout, QHeaderView, QScrollArea, QTableWidget,
                              QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout,
                              QWidget)

from .. import ai_client, charts, db, exporter, stats
from ..prompts import LONGTERM_PROMPT, effective_prompt
from . import common
from .widgets import ChartView


def _digest(lt: dict) -> str:
    lines = [f"覆盖考试 {len(lt['exams'])} 场：" + "、".join(e["name"] for e in lt["exams"]),
             "班级均分变化：" + "；".join(
                 f"{c['exam_name']} 平均{c['avg']:g}分 得分率{c['rate']:.0f}% 及格率{c['pass_rate']:.0f}%"
                 for c in lt["class_avg"]),
             "跨场次知识点失分：" + "；".join(
                 f"{k['knowledge']} 覆盖{k['exam_count']}场 失分率{k['loss_rate']:.0f}%"
                 for k in lt["knowledge"][:8]),
             "顽固失分点：" + ("、".join(k["knowledge"] for k in lt["stubborn"][:5]) or "无"),
             "高频错题示例：" + "；".join(
                 f"{h['exam_name']} 第{h['qno']}题 正确率{h['correct_rate']:.0f}%" for h in lt["hot"][:5])]
    return "\n".join(lines)


class LongTermPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.lt = None
        self._auto = False
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(10)
        root.addWidget(common.page_title(
            "学期 / 学年长期汇总", "多选任意考试场次，按知识点标签聚合，追踪学生与班级的长期变化"))

        body = QHBoxLayout()
        body.setSpacing(10)
        sel_card = common.card()
        sel_card.setMaximumWidth(360)
        h1 = QHBoxLayout()
        h1.addWidget(common.card_title("选择考试场次"))
        h1.addStretch(1)
        self.btn_all = common.button("全选")
        self.btn_none = common.button("清空")
        h1.addWidget(self.btn_all)
        h1.addWidget(self.btn_none)
        sel_card.layout().addLayout(h1)
        self.exam_table = QTableWidget(0, 3)
        self.exam_table.setHorizontalHeaderLabels(["选择", "考试", "日期"])
        self.exam_table.verticalHeader().setVisible(False)
        self.exam_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.exam_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.exam_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.exam_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.exam_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        sel_card.layout().addWidget(self.exam_table, 1)
        self.btn_run = common.primary("汇总分析")
        sel_card.layout().addWidget(self.btn_run)
        sel_card.layout().addWidget(common.hint(
            "建议选择同一班级的多场考试；不同考试题号不一致不影响知识点聚合。"))
        body.addWidget(sel_card)

        right = QVBoxLayout()
        chart_row = QHBoxLayout()
        c1 = common.card()
        c1.layout().addWidget(common.card_title("班级平均得分率变化"))
        self.chart_class = ChartView(min_height=220)
        c1.layout().addWidget(self.chart_class, 1)
        chart_row.addWidget(c1, 1)
        c2 = common.card()
        h2 = QHBoxLayout()
        h2.addWidget(common.card_title("学生历次得分率"))
        h2.addStretch(1)
        h2.addWidget(common.hint("查看"))
        self.stu_combo = QComboBox()
        self.stu_combo.setMinimumWidth(140)
        h2.addWidget(self.stu_combo)
        c2.layout().addLayout(h2)
        self.chart_student = ChartView(min_height=220)
        c2.layout().addWidget(self.chart_student, 1)
        chart_row.addWidget(c2, 1)
        right.addLayout(chart_row, 3)

        self.tabs = QTabWidget()
        self.tabs.setMinimumHeight(300)
        self.avg_table = QTableWidget(0, 4)
        self.avg_table.setHorizontalHeaderLabels(["考试", "日期", "平均分", "得分率 / 及格率"])
        self.k_table = QTableWidget(0, 4)
        self.k_table.setHorizontalHeaderLabels(["知识点", "覆盖场次", "失分率", "判断"])
        self.stu_table = QTableWidget(0, 5)
        self.stu_table.setHorizontalHeaderLabels(["学号", "姓名", "平均得分率", "累计错题", "历次得分率"])
        self.stub_table = QTableWidget(0, 2)
        self.stub_table.setHorizontalHeaderLabels(["顽固失分知识点", "覆盖场次 / 失分率"])
        for t in (self.avg_table, self.k_table, self.stu_table, self.stub_table):
            t.verticalHeader().setVisible(False)
            t.setEditTriggers(QAbstractItemView.NoEditTriggers)
            t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tabs.addTab(self.avg_table, "班级趋势")
        self.tabs.addTab(self.k_table, "知识点累积")
        self.tabs.addTab(self.stu_table, "学生追踪")
        self.tabs.addTab(self.stub_table, "顽固失分")
        right.addWidget(self.tabs, 2)

        txt_card = common.card()
        h3 = QHBoxLayout()
        h3.addWidget(common.card_title("汇总分析文字"))
        self.ai_state = common.hint("")
        h3.addWidget(self.ai_state)
        h3.addStretch(1)
        self.btn_text = common.primary("AI生成")
        self.btn_template = common.button("用内置模板生成")
        self.btn_pdf = common.button("导出汇总 PDF")
        for b in (self.btn_text, self.btn_template, self.btn_pdf):
            h3.addWidget(b)
        txt_card.layout().addLayout(h3)
        self.text = QTextEdit()
        self.text.setMaximumHeight(140)
        self.text.setPlaceholderText("汇总后可点“AI生成”或“用内置模板生成”；文字可编辑。")
        txt_card.layout().addWidget(self.text)
        self.source = common.hint("")
        txt_card.layout().addWidget(self.source)
        right.addWidget(txt_card)
        body.addLayout(right, 1)

        # 页面内容较高时整体滚动，保证四个统计表都有足够高度，不再只显示一行。
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        container = QWidget()
        container.setMinimumHeight(760)
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.addLayout(body, 1)
        scroll.setWidget(container)
        root.addWidget(scroll, 1)

        self.btn_all.clicked.connect(lambda: self._check_all(True))
        self.btn_none.clicked.connect(lambda: self._check_all(False))
        self.btn_run.clicked.connect(self.run_summary)
        self.btn_text.clicked.connect(self.generate_text)
        self.btn_template.clicked.connect(self.generate_template)
        self.btn_pdf.clicked.connect(self.export_pdf)
        self.stu_combo.currentIndexChanged.connect(self.refresh_student_chart)
        self.refresh_exams()

    def showEvent(self, event):
        super().showEvent(event)
        cfg = db.get_ai_config()
        if ai_client.is_ready(cfg):
            self.ai_state.setText(f"AI 已启用（模型：{cfg.get('model') or '未设置'}）")
        else:
            self.ai_state.setText("AI 未启用：可使用“用内置模板生成”")
        if not self._auto:
            self._auto = True
            if self.exam_table.rowCount() and self.selected_ids():
                # 等页面显示完成后再汇总，避免在 showEvent 里嵌套事件循环导致界面卡死。
                QTimer.singleShot(0, self.run_summary)

    def refresh_exams(self):
        exams = db.list_exams()
        self.exam_table.setRowCount(len(exams))
        for i, e in enumerate(exams):
            it = QTableWidgetItem("")
            it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            it.setCheckState(Qt.Checked if i < 2 else Qt.Unchecked)
            it.setData(Qt.UserRole, e["id"])
            self.exam_table.setItem(i, 0, it)
            self.exam_table.setItem(i, 1, QTableWidgetItem(e["name"]))
            self.exam_table.setItem(i, 2, QTableWidgetItem(e["exam_date"] or ""))

    def _check_all(self, state: bool):
        for i in range(self.exam_table.rowCount()):
            self.exam_table.item(i, 0).setCheckState(Qt.Checked if state else Qt.Unchecked)

    def selected_ids(self):
        ids = []
        for i in range(self.exam_table.rowCount()):
            if self.exam_table.item(i, 0).checkState() == Qt.Checked:
                ids.append(self.exam_table.item(i, 0).data(Qt.UserRole))
        return ids

    def run_summary(self):
        ids = self.selected_ids()
        if not ids:
            common.warn(self, "请至少选择一场考试")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            self.lt = stats.longterm_summary(ids)
        except Exception as e:
            common.error(self, f"汇总失败：{e}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.render()

    def render(self):
        lt = self.lt
        self.chart_class.set_chart(charts.to_qpixmap(charts.fig_class_trend(lt, show_title=False)))
        self.stu_combo.blockSignals(True)
        self.stu_combo.clear()
        for s in lt["students"]:
            self.stu_combo.addItem(s["name"], s["student_id"])
        self.stu_combo.blockSignals(False)
        self.refresh_student_chart()

        self.avg_table.setRowCount(len(lt["class_avg"]))
        for i, c in enumerate(lt["class_avg"]):
            self.avg_table.setItem(i, 0, QTableWidgetItem(c["exam_name"]))
            self.avg_table.setItem(i, 1, QTableWidgetItem(c["date"] or ""))
            self.avg_table.setItem(i, 2, QTableWidgetItem(f"{c['avg']:g}"))
            self.avg_table.setItem(i, 3, QTableWidgetItem(f"{c['rate']:.1f}% / {c['pass_rate']:.1f}%"))

        self.k_table.setRowCount(len(lt["knowledge"]))
        for i, k in enumerate(lt["knowledge"]):
            self.k_table.setItem(i, 0, QTableWidgetItem(k["knowledge"]))
            self.k_table.setItem(i, 1, QTableWidgetItem(f"{k['exam_count']} 场"))
            self.k_table.setItem(i, 2, QTableWidgetItem(f"{k['loss_rate']:.1f}%"))
            self.k_table.setItem(i, 3, QTableWidgetItem(
                "顽固失分" if (k["exam_count"] >= 2 and k["loss_rate"] >= 20) else "—"))

        self.stu_table.setRowCount(len(lt["students"]))
        for i, s in enumerate(lt["students"]):
            self.stu_table.setItem(i, 0, QTableWidgetItem(s["sno"] or ""))
            self.stu_table.setItem(i, 1, QTableWidgetItem(s["name"]))
            self.stu_table.setItem(i, 2, QTableWidgetItem(f"{s['avg_rate']:.1f}%"))
            self.stu_table.setItem(i, 3, QTableWidgetItem(str(s["wrong"])))
            self.stu_table.setItem(i, 4, QTableWidgetItem(
                " → ".join(f"{p['rate']:.0f}%" for p in s["points"])))

        self.stub_table.setRowCount(len(lt["stubborn"]))
        for i, k in enumerate(lt["stubborn"]):
            self.stub_table.setItem(i, 0, QTableWidgetItem(k["knowledge"]))
            self.stub_table.setItem(i, 1, QTableWidgetItem(f"{k['exam_count']} 场 / {k['loss_rate']:.0f}%"))

    def refresh_student_chart(self):
        if not self.lt:
            return
        sid = self.stu_combo.currentData()
        self.chart_student.set_chart(charts.to_qpixmap(charts.fig_student_trend(self.lt, sid, show_title=False)))

    def generate_template(self):
        if not self.lt:
            common.warn(self, "请先点“汇总分析”")
            return
        self.text.setPlainText(stats.template_longterm(self.lt))
        self.source.setText("来源：内置模板（本地规则生成，未调用 AI）")

    def generate_text(self):
        if not self.lt:
            common.warn(self, "请先点“汇总分析”")
            return
        cfg = db.get_ai_config()
        if not ai_client.is_ready(cfg):
            common.warn(self, "AI 未启用，本次没有生成文字。"
                              "如需基础汇总，请点“用内置模板生成”；"
                              "如需 AI 分析，请先到“软件设置”页配置模型。")
            return
        result, err, canceled = common.run_blocking(
            self, "正在生成长期汇总分析…",
            lambda: ai_client.generate_text(
                cfg, effective_prompt(cfg.get("prompt_longterm"), LONGTERM_PROMPT), _digest(self.lt)))
        if err:
            common.ai_error(self, err, "长期汇总生成",
                            "也可以点“用内置模板生成”继续生成，不必等 AI 恢复。")
            return
        if result:
            self.text.setPlainText(result)
            self.source.setText(f"来源：AI 生成（{cfg.get('model') or '未设置模型'}）")

    def export_pdf(self):
        if not self.lt:
            common.warn(self, "请先点“汇总分析”")
            return
        ids = self.selected_ids()
        text = self.text.toPlainText().strip() or stats.template_longterm(self.lt)
        try:
            path = exporter.export_longterm_pdf(ids, self.lt, text)
            common.open_folder(Path(path).parent)
            common.info(self, f"汇总 PDF 已导出：{path}")
        except Exception as e:
            common.error(self, f"导出失败：{e}")
