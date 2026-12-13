# -*- coding: utf-8 -*-
"""主窗口：左侧导航 + 页面堆栈，统一风格与状态提示。"""
from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
                              QListWidgetItem, QMainWindow, QStackedWidget, QTextBrowser,
                              QVBoxLayout, QWidget)

from .. import ai_client, db
from ..config import APP_NAME, APP_VERSION, DATA_DIR
from . import common
from .class_page import ClassPage
from .exam_page import ExamPage
from .capture_page import CapturePage
from .review_page import ReviewPage
from .stats_page import StatsPage
from .report_page import ReportPage
from .longterm_page import LongTermPage
from .settings_page import SettingsPage


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("使用流程")
        self.resize(720, 620)
        lay = QVBoxLayout(self)
        browser = QTextBrowser()
        browser.setHtml("""
        <h3>标准使用流程</h3>
        <ol>
          <li><b>学生信息</b>：新建班级，导入学生名单 Excel（学号/姓名/班级）。后续只在人员变动时维护。</li>
          <li><b>考试设置</b>：新建考试 → 录入题库（手动录入，或上传空白卷图片/PDF 由 AI 逐页识别后核对题号、分值、知识点、完整题干与页码）。题号支持大题/小题/子题三级。</li>
          <li><b>试卷录入</b>：拍照或扫描时每面拍一整面；下一步切分时再设置每面切成几页。手机扫码、摄像头、扫描仪均支持；单份图片/剪贴板绑定当前学生；文件夹/PDF 按文件名匹配，可在导入窗口逐行指定。</li>
          <li><b>试卷识别</b>：逐逻辑页把红笔高亮后送 AI 读取题号和符号 → 本地红笔位置校正题号 → 教师逐题修改扣分、知识点 → 点“保存并确认”。支持“识别当前学生”和“批量识别全部学生”；AI 未启用时红笔题会标为待复核。</li>
          <li><b>图表统计</b>：本地自动计算均分、及格率、优秀率、各题正确率、知识点失分率并绘图；统计结果按考试缓存并显示生成时间，点“更新统计”手动刷新。</li>
          <li><b>学情分析</b>：按需生成班级总结或学生评语（也可用内置模板），可编辑后保存到报告库；本场考试的 Excel/错题统计/PDF 导出都在这里。</li>
          <li><b>长期汇总</b>：多选考试，按知识点聚合，查看学生趋势、班级均分曲线、顽固失分点；学期/学年汇总导出也在这里。</li>
          <li><b>软件设置</b>：配置 AI、识别灵敏度、空白卷/批阅符号/学情分析提示词。</li>
        </ol>
        <h3>批阅符号规则（写入程序）</h3>
        <p>对号＝得分；叉号、红圈、横线、问号、半对号＝失分（含部分失分，默认扣一半）。教师可在复核时任意修改扣分。</p>
        <h3>数据与安全</h3>
        <p>所有数据保存在软件目录 <code>data</code> 文件夹，不上传互联网；手机拍照只在局域网临时服务中传输，关闭即销毁，并带一次性随机校验码。</p>
        <h3>建议</h3>
        <p>扫描或拍照时试卷平铺、光线均匀、正对页面；模糊或偏暗时软件会给出质量提示。识别是辅助手段，复核不可省略。</p>
        """)
        browser.setOpenExternalLinks(False)
        lay.addWidget(browser, 1)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        # 按当前屏幕可用区域（已扣除任务栏）决定尺寸，居中且绝不越界
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        if avail:
            w = max(720, min(1360, avail.width() - 40))
            h = max(560, min(860, avail.height() - 80))
            self.setMinimumSize(min(1180, w), min(700, h))
            self.resize(w, h)
            self.move(avail.x() + max(0, (avail.width() - w) // 2),
                      avail.y() + max(0, (avail.height() - h) // 2))
        else:
            self.resize(1360, 860)
            self.setMinimumSize(1180, 700)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(central)

        # 侧边栏
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(216)
        slay = QVBoxLayout(side)
        slay.setContentsMargins(0, 18, 0, 14)
        slay.setSpacing(6)
        brand = QLabel(APP_NAME)
        brand.setObjectName("Brand")
        brand.setWordWrap(False)
        brand.setContentsMargins(20, 0, 0, 0)
        slay.addWidget(brand)
        slay.addSpacing(10)
        self.nav = QListWidget()
        self.nav.setObjectName("Nav")
        self.nav.setFocusPolicy(Qt.NoFocus)
        slay.addWidget(self.nav, 1)
        self.help_btn = common.button("使用流程 / 帮助")
        self.help_btn.setStyleSheet("margin: 8px 12px; color:#e2e8f0; background:#1e3a8a; border-color:#2563eb;")
        self.help_btn.clicked.connect(lambda: HelpDialog(self).exec())
        slay.addWidget(self.help_btn)
        version = QLabel(f"v{APP_VERSION}　本地运行 · 数据不出电脑")
        version.setObjectName("BrandSub")
        version.setWordWrap(True)
        version.setContentsMargins(16, 8, 16, 0)
        slay.addWidget(version)
        root.addWidget(side)

        # 页面
        self.stack = QStackedWidget()
        content = QWidget()
        clay = QVBoxLayout(content)
        clay.setContentsMargins(18, 14, 18, 10)
        clay.addWidget(self.stack)
        root.addWidget(content, 1)

        self.pages = {}
        self._add_page("学生信息", ClassPage(self))
        self._add_page("考试设置", ExamPage(self))
        self._add_page("试卷录入", CapturePage(self))
        self._add_page("试卷识别", ReviewPage(self))
        self._add_page("图表统计", StatsPage(self))
        self._add_page("学情分析", ReportPage(self))
        self._add_page("长期汇总", LongTermPage(self))
        self._add_page("软件设置", SettingsPage(self))
        self.nav.currentRowChanged.connect(self.switch_page)

        # 状态栏
        self.ai_status = QLabel("")
        self.data_status = QLabel(f"数据目录：{DATA_DIR}")
        self.data_status.setToolTip(str(DATA_DIR))
        self.statusBar().addWidget(self.ai_status)
        self.statusBar().addPermanentWidget(self.data_status)
        self.refresh_ai_status()

        self.nav.setCurrentRow(0)

    def _add_page(self, name: str, page):
        self.pages[name] = page
        self.stack.addWidget(page)
        item = QListWidgetItem(name)
        item.setSizeHint(QSize(0, 40))
        self.nav.addItem(item)

    def refresh_ai_status(self):
        cfg = db.get_ai_config()
        if ai_client.is_ready(cfg):
            self.ai_status.setText(f"AI 已启用 · {cfg.get('model')} · 仅识别批注与生成文字")
        else:
            self.ai_status.setText("离线模式 · 手动录入/统计/图表/导出全部可用")

    def switch_page(self, index: int):
        self.stack.setCurrentIndex(index)
        name = self.nav.item(index).text() if index >= 0 else ""
        page = self.pages.get(name)
        self.refresh_ai_status()
        try:
            if name == "软件设置":
                page.reload()
            elif hasattr(page, "refresh_exams"):
                page.refresh_exams()
            elif hasattr(page, "refresh"):
                page.refresh()
        except Exception as e:
            common.error(self, f"页面刷新失败：{e}")

    def mark_dirty(self):
        self.refresh_ai_status()
