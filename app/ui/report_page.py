# -*- coding: utf-8 -*-
"""学情分析与报告生成（内置模板为本地规则，不调用 AI）。"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QListWidget, QListWidgetItem,
                              QMenu, QTextEdit, QVBoxLayout, QWidget)

from .. import ai_client, db, exporter, stats
from ..prompts import STUDENT_PROMPT, SUMMARY_PROMPT, effective_prompt
from . import common


def _class_digest(summary: dict) -> str:
    s = summary
    lines = [
        f"考试：{s['exam'].get('name')}；班级：{s['exam'].get('class_name') or '未分班'}；"
        f"日期：{s['exam'].get('exam_date') or '未填'}；科目：{s['exam'].get('subject') or '未填'}",
        f"卷面总分 {s['total_full']:g} 分；参加 {s['student_count']} 人；平均 {s['avg']:.1f} 分；"
        f"最高 {s['max']:g}；最低 {s['min']:g}；及格率 {s['pass_rate']:.1f}%；优秀率 {s['good_rate']:.1f}%；"
        f"标准差 {s['std']:.1f}",
        "各题正确率：" + "；".join(f"第{q['qno']}题 {q['correct_rate']:.0f}%（知识点：{q['knowledge'] or '未标注'}）"
                              for q in s["questions"]),
        "薄弱知识点：" + "；".join(f"{k['knowledge']} 失分率 {k['loss_rate']:.0f}%" for k in s["knowledge"][:5]),
        "高频错题：" + "；".join(f"第{q['qno']}题 正确率 {q['correct_rate']:.0f}%，原题：{q['question_text'][:30]}"
                              for q in s["top_wrong"][:5]),
        "分数段：" + "，".join(f"{d['label']} {d['count']}人" for d in s["distribution"]),
    ]
    return "\n".join(lines)


def _student_digest(stat: dict) -> str:
    return "\n".join([
        f"学生：{stat['name']}；本次总分 {stat['obtain']:g}/{stat['total_full']:g}，"
        f"得分率 {stat['rate']:.1f}%，班级第 {stat['rank']}/{stat['count']} 名",
        "错题：" + ("；".join(f"第{w['qno']}题 扣{w['deduct_score']:g}分 错因：{w['error_reason'] or '未填写'} "
                             f"知识点：{w['knowledge'] or '未标注'}" for w in stat["wrongs"][:8]) or "无"),
        "失分知识点：" + ("、".join(f"{k}（{v:g}分）" for k, v in stat["knowledge_loss"][:4]) or "无"),
    ])


class ReportPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.summary = None
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(10)
        root.addWidget(common.page_title(
            "学情分析", "表格与图表本地生成；自然语言分析按需手动触发，只上传精简文本，不传图片"))

        top = common.card()
        select_row = QHBoxLayout()
        select_row.addWidget(common.card_title("考试"))
        self.exam_combo = QComboBox()
        self.exam_combo.setMinimumWidth(300)
        select_row.addWidget(self.exam_combo)
        select_row.addWidget(common.card_title("类型"))
        self.scope = QComboBox()
        self.scope.addItem("班级整体学情总结", "class")
        self.scope.addItem("学生个性化评语", "student")
        select_row.addWidget(self.scope)
        self.student_combo = QComboBox()
        self.student_combo.setMinimumWidth(180)
        select_row.addWidget(self.student_combo)
        select_row.addStretch(1)
        top.layout().addLayout(select_row)

        action_row = QHBoxLayout()
        self.btn_generate = common.primary("AI生成")
        self.btn_template = common.button("用内置模板生成")
        self.btn_save = common.button("保存到报告库")
        self.btn_exports = common.button("导出本场 ▾")
        action_row.addWidget(self.btn_generate)
        action_row.addWidget(self.btn_template)
        action_row.addStretch(1)
        action_row.addWidget(self.btn_save)
        action_row.addWidget(self.btn_exports)
        for b in (self.btn_generate, self.btn_template, self.btn_save, self.btn_exports):
            b.setFixedHeight(34)
        top.layout().addLayout(action_row)
        self.export_menu = QMenu(self)
        self.act_excel = self.export_menu.addAction("成绩明细 Excel（单表）")
        self.act_class = self.export_menu.addAction("班级统计 Excel")
        self.act_q = self.export_menu.addAction("题目统计 Excel")
        self.act_k = self.export_menu.addAction("知识点统计 Excel")
        self.act_wrong = self.export_menu.addAction("错题清单 Excel")
        self.act_wrong_book = self.export_menu.addAction("班级错题本 Excel")
        self.export_menu.addSeparator()
        self.act_pdf = self.export_menu.addAction("学情分析 PDF")
        self.btn_exports.setMenu(self.export_menu)
        self.state = common.hint("")
        top.layout().addWidget(self.state)
        root.addWidget(top)

        body = QHBoxLayout()
        body.setSpacing(10)
        edit_card = common.card()
        chead = QHBoxLayout()
        chead.addWidget(common.card_title("分析文字（可自由编辑后再导出）"))
        chead.addStretch(1)
        edit_card.layout().addLayout(chead)
        self.text = QTextEdit()
        self.text.setPlaceholderText("点击“AI生成”或“用内置模板生成”，生成后可自行修改。")
        edit_card.layout().addWidget(self.text, 1)
        self.source = common.hint("")
        edit_card.layout().addWidget(self.source)
        body.addWidget(edit_card, 1)

        lib_card = common.card()
        lib_card.setMaximumWidth(320)
        lhead = QHBoxLayout()
        lhead.addWidget(common.card_title("报告库"))
        lhead.addStretch(1)
        self.btn_del = common.button("删除")
        lhead.addWidget(self.btn_del)
        lib_card.layout().addLayout(lhead)
        self.lib = QListWidget()
        self.lib.setObjectName("PlainList")
        self.lib.setMouseTracking(True)
        lib_card.layout().addWidget(self.lib, 1)
        body.addWidget(lib_card)
        root.addLayout(body, 1)

        self.exam_combo.currentIndexChanged.connect(self.on_exam_changed)
        self.scope.currentIndexChanged.connect(self.on_scope_changed)
        self.btn_generate.clicked.connect(self.generate)
        self.btn_template.clicked.connect(self.generate_template)
        self.btn_save.clicked.connect(self.save_report)
        self.act_excel.triggered.connect(self.export_excel)
        self.act_class.triggered.connect(self.export_class)
        self.act_q.triggered.connect(self.export_question)
        self.act_k.triggered.connect(self.export_knowledge)
        self.act_wrong.triggered.connect(self.export_wrong_list)
        self.act_wrong_book.triggered.connect(self.export_wrong_book)
        self.act_pdf.triggered.connect(self.export_pdf)
        self.btn_del.clicked.connect(self.delete_report)
        self.lib.itemClicked.connect(self.load_report)
        self.refresh_exams()

    def refresh_exams(self):
        keep = self.exam_combo.currentData()
        common.fill_exams(self.exam_combo, empty_text="请选择考试", keep=keep)
        self.on_exam_changed()

    def on_exam_changed(self):
        eid = self.exam_combo.currentData()
        self.summary = stats.exam_summary(eid) if eid else None
        self.student_combo.clear()
        if self.summary:
            for s in self.summary["students"]:
                self.student_combo.addItem(s["name"], s["student_id"])
        self.on_scope_changed()
        self.refresh_library()

    def on_scope_changed(self):
        is_student = self.scope.currentData() == "student"
        self.student_combo.setEnabled(is_student)
        cfg = db.get_ai_config()
        if ai_client.is_ready(cfg):
            self.state.setText(f"AI 已启用（{cfg.get('model')}）：点“AI生成”约需一次对话调用，也可改用“用内置模板生成”。")
        else:
            self.state.setText("AI 未启用：可使用“用内置模板生成”获得基础评语，功能不受影响。")
        self.text.clear()
        self.source.clear()

    def _ensure_summary(self):
        if not self.summary or not self.summary["student_count"]:
            common.warn(self, "该场考试尚无已确认成绩")
            return False
        return True

    # ---------- 生成 ----------
    def generate(self):
        if not self._ensure_summary():
            return
        cfg = db.get_ai_config()
        if not ai_client.is_ready(cfg):
            common.warn(self, "AI 未启用，本次没有生成文字。"
                              "如需基础文字，请点“用内置模板生成”；"
                              "如需 AI 分析，请先到“软件设置”页配置模型。")
            return
        if self.scope.currentData() == "student":
            sid = self.student_combo.currentData()
            stat = stats.student_stat(self.summary["exam"]["id"], sid)
            if not stat:
                common.warn(self, "该生没有成绩")
                return
            digest = _student_digest(stat)
            prompt = effective_prompt(cfg.get("prompt_student"), STUDENT_PROMPT)
            title = "正在生成学生评语…"
        else:
            digest = _class_digest(self.summary)
            prompt = effective_prompt(cfg.get("prompt_summary"), SUMMARY_PROMPT)
            title = "正在生成班级学情总结…"
        result, err, canceled = common.run_blocking(
            self, title, lambda: ai_client.generate_text(cfg, prompt, digest))
        if err:
            common.ai_error(self, err, "学情分析生成",
                            "也可以点“用内置模板生成”继续生成，不必等 AI 恢复。")
            return
        if canceled or not result:
            return
        self.text.setPlainText(result)
        self.source.setText(f"来源：AI 生成（{cfg.get('model') or '未设置模型'}）")

    def generate_template(self):
        if not self._ensure_summary():
            return
        if self.scope.currentData() == "student":
            sid = self.student_combo.currentData()
            stat = stats.student_stat(self.summary["exam"]["id"], sid)
            self.text.setPlainText(stats.template_student_comment(stat))
        else:
            self.text.setPlainText(stats.template_class_summary(self.summary))
        self.source.setText("来源：内置模板（本地规则生成，未调用 AI）")

    def save_report(self):
        if not self.summary:
            common.warn(self, "请先选择考试")
        content = self.text.toPlainText().strip()
        if not content:
            common.warn(self, "报告内容为空")
            return
        scope = self.scope.currentData()
        target = self.student_combo.currentData() if scope == "student" else None
        db.save_report(self.summary["exam"]["id"], scope, target, content)
        self.refresh_library()
        common.info(self, "已保存到报告库。")

    def refresh_library(self):
        self.lib.clear()
        eid = self.exam_combo.currentData()
        scope_names = {"class": "班级总结", "student": "学生评语"}
        for r in db.list_reports(eid):
            item = QListWidgetItem(f"{r['created_at'][5:16]}｜{scope_names.get(r['scope'], r['scope'])}")
            item.setData(Qt.UserRole, r["content"])
            self.lib.addItem(item)

    def load_report(self, item):
        self.text.setPlainText(item.data(Qt.UserRole) or "")
        self.source.setText("来源：报告库保存的文本")

    def delete_report(self):
        row = self.lib.currentRow()
        if row < 0:
            return
        eid = self.exam_combo.currentData()
        reports = db.list_reports(eid)
        if row < len(reports):
            db.delete_report(reports[row]["id"])
            self.refresh_library()

    def export_pdf(self):
        if not self.summary:
            common.warn(self, "请先选择考试")
            return
        s = self.summary
        if s["student_count"] and s["reviewed_count"] < s["student_count"]:
            if not common.confirm(self, f"还有 {s['student_count'] - s['reviewed_count']} 人未复核，"
                                       f"是否仍导出？", "导出确认"):
                return
        text = self.text.toPlainText().strip() or stats.template_class_summary(s)
        try:
            path = exporter.export_exam_pdf(s["exam"]["id"], s, text)
            self._after_export(path)
        except Exception as e:
            common.error(self, f"导出失败：{e}")

    def _after_export(self, path: str):
        self.win.mark_dirty()
        common.open_folder(Path(path).parent)
        common.info(self, f"已导出：{path}")

    def export_excel(self):
        if not self._ensure_summary():
            return
        try:
            path = exporter.export_exam_excel(self.summary["exam"]["id"], self.summary)
            self._after_export(path)
        except Exception as e:
            common.error(self, f"导出失败：{e}")

    def export_class(self):
        if not self._ensure_summary():
            return
        try:
            path = exporter.export_class_excel(self.summary["exam"]["id"], self.summary)
            self._after_export(path)
        except Exception as e:
            common.error(self, f"导出失败：{e}")

    def export_question(self):
        if not self._ensure_summary():
            return
        try:
            path = exporter.export_question_excel(self.summary["exam"]["id"], self.summary)
            self._after_export(path)
        except Exception as e:
            common.error(self, f"导出失败：{e}")

    def export_knowledge(self):
        if not self._ensure_summary():
            return
        try:
            path = exporter.export_knowledge_excel(self.summary["exam"]["id"], self.summary)
            self._after_export(path)
        except Exception as e:
            common.error(self, f"导出失败：{e}")

    def export_wrong_list(self):
        if not self._ensure_summary():
            return
        try:
            path = exporter.export_wrong_list(self.summary["exam"]["id"], self.summary)
            self._after_export(path)
        except Exception as e:
            common.error(self, f"导出失败：{e}")

    def export_wrong_book(self):
        if not self._ensure_summary():
            return
        try:
            path = exporter.export_wrong_book(self.summary["exam"]["id"], self.summary)
            self._after_export(path)
        except Exception as e:
            common.error(self, f"导出失败：{e}")
