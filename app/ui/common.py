# -*- coding: utf-8 -*-
"""界面通用工具与统一样式。"""
from typing import Optional

from PySide6.QtCore import Qt, Signal, QThread, QEventLoop
from PySide6.QtWidgets import (QComboBox, QFrame, QLabel, QMessageBox,
                              QProgressDialog, QPushButton, QVBoxLayout, QWidget)
from .. import db

STYLE = """
QWidget { font-family: "Microsoft YaHei", "Segoe UI"; font-size: 13px; color: #1e293b; }
QMainWindow, QDialog { background: #f5f7fb; }
QFrame#Sidebar { background: #0f2544; border: none; }
QLabel#Brand { color: #ffffff; font-size: 15px; font-weight: bold; }
QLabel#BrandSub { color: #93c7ff; font-size: 11px; }
QListWidget#Nav { background: transparent; border: none; color: #dbeafe; outline: none; }
QListWidget#Nav::item { padding: 11px 16px; border: none; border-radius: 8px; margin: 2px 8px; }
QListWidget#Nav::item:selected { background: #2563eb; color: white; }
QListWidget#Nav::item:hover { background: #1e3a8a; }
QFrame#Card { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; }
QLabel#PageTitle { font-size: 19px; font-weight: bold; color: #0f172a; }
QLabel#PageSub { font-size: 12px; color: #64748b; }
QLabel#CardTitle { font-size: 13px; font-weight: bold; color: #1e3a8a; }
QLabel#Hint { color: #64748b; font-size: 11px; }
QLabel#Kpi { font-size: 22px; font-weight: bold; color: #2563eb; }
QLabel#KpiLabel { font-size: 11px; color: #64748b; }
QPushButton { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 6px 14px; }
QPushButton:hover { background: #eff6ff; border-color: #93c5fd; }
QPushButton:pressed { background: #dbeafe; }
QPushButton:disabled { color: #94a3b8; background: #f1f5f9; }
QPushButton#Primary { background: #2563eb; color: white; border: none; font-weight: bold; }
QPushButton#Primary:hover { background: #1d4ed8; }
QPushButton#Primary:disabled { background: #93c5fd; color: #eff6ff; }
QPushButton#Danger { color: #b91c1c; border-color: #fca5a5; }
QTableWidget, QTableView { background: white; border: 1px solid #e2e8f0; border-radius: 8px;
    gridline-color: #eef2f7; selection-background-color: #2563eb; selection-color: #ffffff; }
QTableWidget::item:selected, QTableView::item:selected {
    background: #2563eb; color: #ffffff; font-weight: bold; }
QTableWidget::item:selected:!active, QTableView::item:selected:!active {
    background: #1e40af; color: #ffffff; font-weight: bold; }
QTableWidget#ExamTable::item:selected { background: #2563eb; color: #ffffff; font-weight: bold; }
QTableWidget#ExamTable::item:selected:!active { background: #1e40af; color: #ffffff; }
QTableWidget#QuestionTable::item:selected { background: #2563eb; color: #ffffff; font-weight: bold; }
QTableWidget#QuestionTable::item:selected:!active { background: #1e40af; color: #ffffff; }
QHeaderView::section { background: #f8fafc; color: #475569; border: none; border-bottom: 1px solid #e2e8f0;
    padding: 6px; font-weight: bold; }
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QDateEdit {
    background: white; border: 1px solid #cbd5e1; border-radius: 7px; padding: 5px 8px; }
QComboBox:disabled, QLineEdit:disabled, QTextEdit:disabled { background: #f1f5f9; color: #94a3b8; border-color: #e2e8f0; }
QCheckBox { spacing: 6px; }
QListWidget#PlainList { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; outline: none; color: #1e293b; }
QListWidget#PlainList::item { padding: 9px 10px; border: none; border-bottom: 1px solid #eef2f7; color: #1e293b; }
QListWidget#PlainList::item:selected { background: #2563eb; color: #ffffff; font-weight: bold; }
QListWidget#PlainList::item:selected:!active { background: #1e40af; color: #ffffff; font-weight: bold; }
QListWidget#PlainList::item:hover { background: #dbeafe; color: #0f172a; }
QListWidget#PlainList::item:selected:hover { background: #1d4ed8; color: #ffffff; font-weight: bold; }
QComboBox QAbstractItemView { background: #ffffff; color: #1e293b; border: 1px solid #cbd5e1;
    selection-background-color: #2563eb; selection-color: #ffffff; outline: none; }
QMenu { background: #ffffff; color: #1e293b; border: 1px solid #cbd5e1; }
QScrollBar:vertical { background: #f1f5f9; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #cbd5e1; border-radius: 5px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: #f1f5f9; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: #cbd5e1; border-radius: 5px; min-width: 24px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollArea, QScrollArea > QWidget > QWidget { background: #f5f7fb; border: none; }
QTabWidget::pane { border: 1px solid #e2e8f0; border-radius: 8px; background: white; }
QTabBar::tab { background: #f1f5f9; padding: 7px 16px; border-top-left-radius: 7px; border-top-right-radius: 7px; }
QTabBar::tab:selected { background: white; font-weight: bold; }
QStatusBar { background: #ffffff; color: #64748b; border-top: 1px solid #e2e8f0; }
QMessageBox, QProgressDialog, QInputDialog { background: #ffffff; }
QMessageBox QLabel, QProgressDialog QLabel { color: #1e293b; }
QToolTip { background: #ffffff; color: #1e293b; border: 1px solid #cbd5e1; }
"""


def card(widget: Optional[QWidget] = None) -> QFrame:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(8)
    if widget is not None:
        lay.addWidget(widget)
    return f


def page_title(text: str, sub: str = "") -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 4)
    lay.setSpacing(2)
    t = QLabel(text)
    t.setObjectName("PageTitle")
    lay.addWidget(t)
    if sub:
        s = QLabel(sub)
        s.setObjectName("PageSub")
        lay.addWidget(s)
    return w


def card_title(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("CardTitle")
    return lab


def hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("Hint")
    lab.setWordWrap(True)
    return lab


def hint_line(text: str) -> QLabel:
    """单行提示：不自动换行，避免在窄栏里被拆得莫名其妙。"""
    lab = hint(text)
    lab.setWordWrap(False)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lab


def open_folder(path) -> None:
    from pathlib import Path
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    target = Path(path)
    if target.is_file():
        target = target.parent
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))


def primary(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("Primary")
    b.setMinimumHeight(32)
    return b


def button(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setMinimumHeight(30)
    return b


def info(parent, text: str, title: str = "提示"):
    QMessageBox.information(parent, title, text)


def warn(parent, text: str, title: str = "提示"):
    QMessageBox.warning(parent, title, text)


def error(parent, text: str, title: str = "出错了"):
    QMessageBox.critical(parent, title, text)


def _ai_error_advice(detail: str):
    """按错误关键字给出可能原因和处理步骤。"""
    low = detail.lower()
    if any(k in low for k in ("未填写 api key", "未配置 api 地址", "401", "403",
                              "unauthorized", "鉴权", "未授权", "api key 无效")):
        reason = "API Key 不正确、已过期，或这个 Key 没有调用当前模型的权限。"
        tips = [
            "到“软件设置”重新粘贴 API Key，前后不要带空格，也不要带“Bearer”字样。",
            "确认 API Key 与 API 地址属于同一家服务商，不要混用不同平台的配置。",
            "登录服务商控制台，确认 Key 未停用、账户已开通该模型权限。",
            "保存后点“测试连接”，成功后再开始识别。",
        ]
    elif any(k in low for k in ("429", "rate limit", "too many requests", "quota",
                                 "balance", "insufficient", "余额", "额度", "402", "并发")):
        reason = "账户余额或调用额度不足，或者请求太频繁、超过了服务商的并发限制。"
        tips = [
            "登录服务商控制台查看余额、免费额度或账单状态，欠费时先充值。",
            "到“软件设置”把“AI 同时识别页数”降到 1–4，再分批重试。",
            "等待 1–2 分钟后再试，避免连续批量识别同一批学生。",
            "如果额度充足仍频繁报 429，换一个模型或服务商。",
        ]
    elif any(k in low for k in ("404", "model does not exist", "model not found",
                                 "模型不存在", "模型名", "20012", "not found")):
        reason = "API 地址或模型 ID 不正确，服务端找不到对应的接口或模型。"
        tips = [
            "到“软件设置”点“读取模型列表”，从下拉框选择完整模型 ID，不要手填简称。",
            "确认 API 地址按服务商文档原样填写：有的要带 /v1，有的根地址直接可用，程序不会自动补 /v1。",
            "确认所选模型支持图片输入；纯文本模型无法识别试卷图像。",
            "如果报 404，先确认服务地址可访问，再检查模型 ID 的字母大小写和斜杠。",
        ]
    elif any(k in low for k in ("timeout", "timed out", "超时", "connection", "连接失败",
                                 "网络", "proxy", "代理", "ssl", "dns", "max retries")):
        reason = "网络没有连上服务，或被代理、防火墙拦截；也可能是服务端响应过慢。"
        tips = [
            "用浏览器打开 API 地址或服务商控制台，确认这台电脑能正常访问。",
            "临时关闭 VPN、代理或安全软件后重试，检查防火墙是否拦截了程序。",
            "到“软件设置”把“AI 同时识别页数”降到 1–4，减少超时。",
            "稍等几分钟再试；持续超时则换服务地址或服务商。",
        ]
    elif any(k in low for k in ("无法解析", "未返回", "json", "parse", "内容为空", "返回内容")):
        reason = "模型返回的不是可解析的结构化结果，或返回为空；常见于模型不支持图片、提示词不匹配或输出被截断。"
        tips = [
            "换用支持图片输入的视觉模型（如 Qwen VL 系列），不要用纯文本模型。",
            "到“软件设置”把图片边长从 1200 降到 1000 左右，减少单次输入。",
            "恢复默认识题/批阅提示词，避免自定义格式与程序要求冲突。",
            "重试一次；仍为空时换模型或服务商。",
        ]
    elif any(k in low for k in ("500", "502", "503", "504", "server error", "服务端", "overload")):
        reason = "服务商临时故障或负载过高，请求没有被正常处理。"
        tips = [
            "等待几分钟后重试，先查看服务商状态页或公告。",
            "降低“AI 同时识别页数”，避免高峰期集中请求。",
            "切换同平台的另一个视觉模型，或换服务商。",
            "已经识别出的页面可以保留，稍后只补失败页。",
        ]
    else:
        reason = "配置、网络、账户额度或模型能力问题都可能导致调用失败。"
        tips = [
            "到“软件设置”检查 API 地址、API Key 和模型名，点“测试连接”。",
            "点“读取模型列表”重新选择完整模型 ID，并确认模型支持图片输入。",
            "检查账户余额和额度，把“AI 同时识别页数”降到 1–4 后重试。",
            "换网络或稍后重试；仍失败可先用本地检测或内置模板。",
        ]
    return reason, tips


def ai_error(parent, detail: str, context: str = "AI 调用", extra_tip: str = ""):
    """AI 调用失败弹窗：显示原始错误、可能原因和处理步骤。"""
    detail = str(detail or "未知错误").strip()
    if len(detail) > 600:
        detail = detail[:600] + "…"
    reason, tips = _ai_error_advice(detail)
    lines = [f"错误信息：{detail}", "", "可能原因：", reason, "", "建议按顺序处理："]
    for i, tip in enumerate(tips, 1):
        lines.append(f"{i}. {tip}")
    if extra_tip:
        lines += ["", f"补充：{extra_tip}"]
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Critical)
    box.setTextFormat(Qt.PlainText)
    box.setWindowTitle(f"AI 调用失败 - {context}")
    box.setText(f"{context}未完成。")
    box.setInformativeText("\n".join(lines))
    box.setStandardButtons(QMessageBox.Ok)
    box.setDefaultButton(QMessageBox.Ok)
    for label in box.findChildren(QLabel):
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    box.exec()


def confirm(parent, text: str, title: str = "请确认") -> bool:
    return QMessageBox.question(parent, title, text,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes


def fill_classes(combo: QComboBox, empty_text: str = "全部分班级") -> None:
    combo.blockSignals(True)
    combo.clear()
    if empty_text:
        combo.addItem(empty_text, None)
    for c in db.list_classes():
        label = f"{c['grade'] or ''}{c['name']}".strip()
        combo.addItem(label, c["id"])
    combo.blockSignals(False)


def fill_exams(combo: QComboBox, empty_text: str = "请选择考试", class_id=None, keep=None,
               auto_first: bool = True) -> None:
    combo.blockSignals(True)
    combo.clear()
    if empty_text:
        combo.addItem(empty_text, None)
    for e in db.list_exams(class_id):
        label = f"{e['name']}｜{e['class_name'] or '未分班'}｜{e['exam_date'] or ''}"
        combo.addItem(label, e["id"])
    if keep:
        idx = combo.findData(keep)
        if idx >= 0:
            combo.setCurrentIndex(idx)
    elif auto_first and combo.count() > 1:
        combo.setCurrentIndex(1)
    combo.blockSignals(False)


class Worker(QThread):
    """后台执行耗时任务（AI 调用、批量识别），避免界面卡死。"""
    done = Signal(object)
    failed = Signal(str)
    note = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            result = self.fn()
            self.done.emit(result)
        except Exception as e:
            self.failed.emit(str(e))


class WaitDialog(QProgressDialog):
    def __init__(self, parent, text: str = "请稍候…"):
        super().__init__(text, "取消", 0, 0, parent)
        self.setWindowTitle("正在处理")
        self.setWindowModality(Qt.WindowModal)
        self.setMinimumDuration(0)
        self.setValue(0)


def run_blocking(parent, title: str, fn):
    """在后台线程执行 fn，显示模态进度框并等待结束。返回 (结果, 错误信息, 是否取消)。"""
    dlg = WaitDialog(parent, title)
    holder = {}
    worker = Worker(fn, parent)
    loop = QEventLoop()

    def done(result):
        holder["result"] = result
        loop.quit()

    def failed(msg):
        holder["error"] = msg
        loop.quit()

    worker.done.connect(done)
    worker.failed.connect(failed)
    dlg.canceled.connect(loop.quit)
    worker.start()
    dlg.show()
    loop.exec()
    canceled = dlg.wasCanceled()   # close() 会把 wasCanceled 置为 True，必须先取值
    dlg.close()
    worker.wait(5000)
    return holder.get("result"), holder.get("error"), canceled
