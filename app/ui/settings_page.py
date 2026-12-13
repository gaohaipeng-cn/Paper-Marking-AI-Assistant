# -*- coding: utf-8 -*-
"""软件设置：模型接入、识别参数、提示词与本地数据。"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame,
                              QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                              QScrollArea, QSlider, QSpinBox, QTextEdit, QVBoxLayout, QWidget)

from .. import ai_client, db
from ..config import APP_VERSION, CONFIG_PATH, DATA_DIR
from ..prompts import (BLANK_PROMPT_TEXT, LONGTERM_PROMPT, MARK_PROMPT_TEXT,
                       STUDENT_PROMPT, SUMMARY_PROMPT, effective_prompt)
from . import common

PRESETS = [
    ("请选择常用服务（可选）", "", ""),
    ("硅基流动 · 高速视觉（推荐）", "https://api.siliconflow.cn/v1", "Qwen/Qwen3-VL-8B-Instruct"),
    ("硅基流动 · 高精度视觉", "https://api.siliconflow.cn/v1", "Qwen/Qwen3-VL-32B-Instruct"),
    ("硅基流动 · 低价（较慢）", "https://api.siliconflow.cn/v1", "zai-org/GLM-5.3-Flash"),
    ("OpenAI / 兼容网关", "https://api.openai.com/v1", "gpt-4o-mini"),
    ("DeepSeek（文本/视觉）", "https://api.deepseek.com", "deepseek-v4-pro"),
    ("阿里百炼（通义千问 VL）", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-vl-max"),
    ("智谱 GLM-4V", "https://open.bigmodel.cn/api/paas/v4", "glm-4v-plus"),
    ("火山方舟（豆包视觉）", "https://ark.cn-beijing.volces.com/api/v3", "doubao-1.5-vision-pro"),
    ("本地 Ollama", "http://127.0.0.1:11434/v1", "llava"),
]

# 本软件的识别任务只依赖“视觉 + 结构化 JSON”，不需要生图/视频/语音/嵌入/重排序。
MODEL_GUIDE = ("模型类型选“对话”，并确认带“视觉/多模态理解”能力；优先选 Instruct / 非 Thinking 版本。"
               "不要选生图、视频、嵌入、重排序、语音或纯文本模型。"
               "整班批量优先 Qwen3-VL-8B-Instruct（实测约 11–15 秒/页）；"
               "对判读准确率要求更高时再换 Qwen3-VL-32B-Instruct（约 21–28 秒/页）。")
IMAGE_SIDES = [(2000, "2000 px（最清晰，Token 消耗最高）"),
               (1600, "1600 px（清晰，较省 Token）"),
               (1200, "1200 px（默认，均衡）"),
               (800, "800 px（省 Token，笔迹可能看不清）"),
               (None, "自定义")]
RECOMMENDED_MODELS = (
    "Qwen/Qwen3-VL-8B-Instruct",
    "Qwen/Qwen3-VL-32B-Instruct",
    "zai-org/GLM-5.3-Flash",
    "zai-org/GLM-4.5V",
    "deepseek-ai/DeepSeek-V4.1-Flash",
    "Qwen/Qwen2.5-VL-32B-Instruct",
)


class SettingsPage(QWidget):
    changed = Signal()

    def __init__(self, win):
        super().__init__()
        self.win = win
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
        root.addWidget(common.page_title(
            "软件设置", "模型、识别参数与提示词统一保存在 config.ini；也可直接用记事本编辑该文件"))

        basic = common.card()
        h = QHBoxLayout()
        h.addWidget(common.card_title("模型接入"))
        h.addStretch(1)
        self.preset = QComboBox()
        for name, _, _ in PRESETS:
            self.preset.addItem(name)
        h.addWidget(self.preset)
        self.btn_test = common.button("测试连接")
        h.addWidget(self.btn_test)
        basic.layout().addLayout(h)
        form = QFormLayout()
        self.api_base = QLineEdit()
        self.api_base.setPlaceholderText("如 https://api.openai.com/v1（按服务商文档填写）")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("仅保存在本机数据库")
        key_row = QHBoxLayout()
        key_row.addWidget(self.api_key, 1)
        self.btn_show_key = common.button("显示")
        self.btn_show_key.setCheckable(True)
        key_row.addWidget(self.btn_show_key)
        key_wrap = QWidget()
        key_wrap.setLayout(key_row)
        self.model = QComboBox()
        self.model.setEditable(False)
        self.model.setMinimumWidth(360)
        self.model.setMaxVisibleItems(16)
        self.model.setToolTip("点右侧箭头展开模型列表；列表中没有时可点“手动输入”")
        self.btn_models = common.button("读取模型列表")
        self.btn_models.setToolTip("从 API 的 /models 接口读取可用模型；不支持时可直接手动输入")
        self.btn_manual_model = common.button("手动输入")
        self.btn_manual_model.setToolTip("供应商未开放模型列表时，手动填写完整模型 ID")
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.btn_models)
        model_row.addWidget(self.btn_manual_model)
        model_wrap = QWidget()
        model_wrap.setLayout(model_row)
        self.temp = QDoubleSpinBox()
        self.temp.setRange(0, 1.5)
        self.temp.setSingleStep(0.1)
        self.temp.setValue(0.2)
        self.concurrency = QSpinBox()
        self.concurrency.setRange(1, 30)
        self.concurrency.setValue(8)
        self.concurrency.setSuffix(" 页")
        self.concurrency.setToolTip("同时送 AI 识别的试卷页数。1–4 最稳；6–8 推荐；10–16 较快；20 以上容易限流或超时。")
        self.image_side = QComboBox()
        for value, label in IMAGE_SIDES:
            self.image_side.addItem(label, value)
        self.image_side.setToolTip(
            "视觉模型按像素计 Token，不是按 JPG 体积计费；长边越小越省 Token。"
            "默认 1200，只限制送 AI 的图；采集归档保留处理后的原分辨率，"
            "不随这个设置改变。")
        self.image_custom = QSpinBox()
        self.image_custom.setRange(400, 2400)
        self.image_custom.setSingleStep(100)
        self.image_custom.setSuffix(" px")
        self.image_custom.setValue(1000)
        self.image_custom.setToolTip("自定义 400–2400 px；小幅面试卷可试 600–800 px")
        image_side_row = QHBoxLayout()
        image_side_row.setContentsMargins(0, 0, 0, 0)
        image_side_row.addWidget(self.image_side)
        image_side_row.addWidget(self.image_custom)
        image_side_row.addStretch(1)
        image_side_wrap = QWidget()
        image_side_wrap.setLayout(image_side_row)
        self.enabled = QCheckBox("启用 AI 功能（关闭后不调用云端 AI；识别页只能人工评分）")
        form.addRow("API 地址", self.api_base)
        form.addRow("API Key", key_wrap)
        form.addRow("模型", model_wrap)
        form.addRow("上传图像长边", image_side_wrap)
        form.addRow("AI 同时识别页数", self.concurrency)
        form.addRow("温度", self.temp)
        form.addRow("", self.enabled)
        basic.layout().addLayout(form)
        basic.layout().addWidget(common.hint(MODEL_GUIDE))
        basic.layout().addWidget(common.hint(
            "硅基流动当前免费对话模型中，PaddleOCR-VL-1.5 可看图但偏 OCR，不能稳定判断红笔勾叉，"
            "不建议作为主模型。整班批量优先 Qwen3-VL-8B-Instruct；GLM-5.3-Flash 单页易触发 90 秒超时，"
            "不建议用于整班批量。"))
        basic.layout().addWidget(common.hint(
            "图像长边越小越省 Token；1200 px 通常已够清晰，小幅面试卷可自定义到 600–800 px。"
            "这个值只约束上传 AI 的图，归档图保留原分辨率；JPG 质量只影响上传体积，不影响视觉 Token。"))
        basic.layout().addWidget(common.hint(
            "“AI 同时识别页数”指同一时间最多送多少页试卷给模型，不是同时处理多少名学生。"
            "1–4 页最稳但最慢；6–8 页适合多数网络；10–16 页速度较快，要求网络和服务商额度较好；"
            "20–30 页只建议在专线、付费高额度且连续测试不超时的情况下使用。"
            "并发越高越容易出现 429 限流或 90 秒超时，失败页会变成“待复核”。"))
        self.test_result = common.hint("")
        basic.layout().addWidget(self.test_result)
        root.addWidget(basic)

        cv = common.card()
        cv.layout().addWidget(common.card_title("识别灵敏度（本地 OpenCV）"))
        srow = QHBoxLayout()
        self.sens = QSlider(Qt.Horizontal)
        self.sens.setRange(1, 10)
        self.sens.setValue(5)
        self.sens_label = QLabel("5")
        self.sens_label.setMinimumWidth(90)
        srow.addWidget(self.sens, 1)
        srow.addWidget(self.sens_label)
        cv.layout().addLayout(srow)
        cv.layout().addWidget(common.hint(
            "数值越大越灵敏（浅色红笔、细笔画也能检出），但可能把红色印刷内容误当批注；建议先保持 5，"
            "漏检时调到 7-8。该参数只影响本地检测，不改动 AI 结果。"))
        crow = QHBoxLayout()
        self.btn_cache = common.button("清理识别缓存")
        self.cache_label = common.hint("")
        crow.addWidget(self.btn_cache)
        crow.addWidget(self.cache_label)
        crow.addStretch(1)
        cv.layout().addLayout(crow)
        root.addWidget(cv)

        prompts = common.card()
        ph = QHBoxLayout()
        ph.addWidget(common.card_title("提示词（可自定义，越简短越省 Token）"))
        ph.addStretch(1)
        self.btn_reset_prompt = common.button("恢复默认")
        ph.addWidget(self.btn_reset_prompt)
        prompts.layout().addLayout(ph)
        prompts.layout().addWidget(common.hint("空白卷识别提示词（按题号/文字，不要求版面位置）"))
        self.p_blank = QTextEdit()
        self.p_blank.setMaximumHeight(150)
        self.p_blank.setMinimumHeight(140)
        prompts.layout().addWidget(self.p_blank)
        prompts.layout().addWidget(common.hint("整页批阅符号识别提示词（印刷题号/题干文字；允许大符号跨多题）"))
        self.p_mark = QTextEdit()
        self.p_mark.setMaximumHeight(150)
        self.p_mark.setMinimumHeight(140)
        prompts.layout().addWidget(self.p_mark)
        prompts.layout().addWidget(common.hint("学情分析提示词（班级总结，可按自己的分析口径改写）"))
        self.p_summary = QTextEdit()
        self.p_summary.setMaximumHeight(120)
        self.p_summary.setMinimumHeight(100)
        prompts.layout().addWidget(self.p_summary)
        prompts.layout().addWidget(common.hint("学生评语提示词（单个学生，可按班主任口径改写）"))
        self.p_student = QTextEdit()
        self.p_student.setMaximumHeight(100)
        self.p_student.setMinimumHeight(80)
        prompts.layout().addWidget(self.p_student)
        prompts.layout().addWidget(common.hint("长期汇总提示词（多场考试/学期总结，可按教研口径改写）"))
        self.p_longterm = QTextEdit()
        self.p_longterm.setMaximumHeight(120)
        self.p_longterm.setMinimumHeight(100)
        prompts.layout().addWidget(self.p_longterm)
        root.addWidget(prompts, 1)

        bottom = QHBoxLayout()
        self.save_btn = common.primary("保存设置")
        self.btn_reload_config = common.button("重新读取配置")
        self.btn_open_config = common.button("打开配置文件")
        self.btn_open_data = common.button("打开数据目录")
        bottom.addWidget(self.save_btn)
        bottom.addWidget(self.btn_reload_config)
        bottom.addWidget(self.btn_open_config)
        bottom.addWidget(self.btn_open_data)
        bottom.addStretch(1)
        bottom.addWidget(common.hint(f"配置：{CONFIG_PATH}　版本 {APP_VERSION}"))
        root.addLayout(bottom)

        self.btn_test.clicked.connect(self.test_connection)
        self.btn_models.clicked.connect(self.load_models)
        self.btn_manual_model.clicked.connect(self.manual_model)
        self.btn_cache.clicked.connect(self.clear_cache)
        self.btn_reset_prompt.clicked.connect(self.reset_prompts)
        self.save_btn.clicked.connect(self.save)
        self.btn_open_config.clicked.connect(self.open_config)
        self.btn_reload_config.clicked.connect(self.reload_config)
        self.btn_show_key.toggled.connect(self.toggle_key)
        self.preset.currentIndexChanged.connect(self.apply_preset)
        self.image_side.currentIndexChanged.connect(self._sync_image_side)
        self.btn_open_data.clicked.connect(self.open_data)
        self.sens.valueChanged.connect(lambda v: self.sens_label.setText(
            f"{v}（{'保守' if v <= 3 else '标准' if v <= 7 else '灵敏'}）"))
        self.reload()

    def _sync_image_side(self):
        self.image_custom.setVisible(self.image_side.currentData() is None)

    def _set_model(self, text: str):
        text = (text or "").strip()
        idx = self.model.findText(text) if text else -1
        if text and idx < 0:
            self.model.addItem(text)
            idx = self.model.count() - 1
        self.model.setCurrentIndex(idx if idx >= 0 else -1)

    def manual_model(self):
        text, ok = QInputDialog.getText(self, "手动输入模型", "完整模型 ID：",
                                        text=self.model.currentText())
        if ok and text.strip():
            self._set_model(text.strip())
            self.test_result.setText(f"已选择手动输入的模型：{text.strip()}")

    def reload(self):
        cfg = db.get_ai_config()
        self.api_base.setText(cfg.get("api_base") or "")
        self.api_key.setText(cfg.get("api_key") or "")
        self._set_model(cfg.get("model") or "")
        side = max(400, min(2400, int(cfg.get("image_side") or 1200)))
        idx = self.image_side.findData(side)
        if idx >= 0:
            self.image_side.setCurrentIndex(idx)
        else:
            self.image_side.setCurrentIndex(self.image_side.findData(None))
            self.image_custom.setValue(side)
        self._sync_image_side()
        self.temp.setValue(float(cfg.get("temperature") or 0.2))
        self.concurrency.setValue(max(1, min(30, int(cfg.get("ai_concurrency") or 8))))
        self.enabled.setChecked(bool(cfg.get("enabled")))
        sens = int(cfg.get("sensitivity") or 5)
        self.sens.setValue(sens)
        self.sens_label.setText(f"{sens}（{'保守' if sens <= 3 else '标准' if sens <= 7 else '灵敏'}）")
        self.p_blank.setPlainText(effective_prompt(cfg.get("prompt_blank"), BLANK_PROMPT_TEXT))
        self.p_mark.setPlainText(effective_prompt(cfg.get("prompt_mark"), MARK_PROMPT_TEXT))
        self.p_summary.setPlainText(effective_prompt(cfg.get("prompt_summary"), SUMMARY_PROMPT))
        self.p_student.setPlainText(effective_prompt(cfg.get("prompt_student"), STUDENT_PROMPT))
        self.p_longterm.setPlainText(effective_prompt(cfg.get("prompt_longterm"), LONGTERM_PROMPT))
        try:
            n = len(db.list_reports())  # 仅作为轻量刷新
        except Exception:
            n = 0
        self.cache_label.setText(f"报告库 {n} 条；清理缓存不会删除成绩与报告。")

    def toggle_key(self, on: bool):
        self.api_key.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)
        self.btn_show_key.setText("隐藏" if on else "显示")

    def apply_preset(self, idx: int):
        if idx <= 0:
            return
        _, base, model = PRESETS[idx]
        self.api_base.setText(base)
        self._set_model(model)
        self.preset.setCurrentIndex(0)

    def collect(self) -> dict:
        side_data = self.image_side.currentData()
        side = int(self.image_custom.value() if side_data is None else side_data)
        return {
            "api_base": self.api_base.text().strip(),
            "api_key": self.api_key.text().strip(),
            "model": self.model.currentText().strip(),
            "temperature": self.temp.value(),
            "image_side": side,
            "ai_concurrency": self.concurrency.value(),
            "enabled": 1 if self.enabled.isChecked() else 0,
            "sensitivity": self.sens.value(),
            "prompt_blank": self.p_blank.toPlainText().strip(),
            "prompt_mark": self.p_mark.toPlainText().strip(),
            "prompt_summary": self.p_summary.toPlainText().strip(),
            "prompt_student": self.p_student.toPlainText().strip(),
            "prompt_longterm": self.p_longterm.toPlainText().strip(),
        }

    def save(self):
        data = self.collect()
        if data["enabled"] and not (data["api_base"] and data["api_key"] and data["model"]):
            common.warn(self, "启用 AI 前请完整填写 API 地址、Key 与模型名称")
            return
        db.save_ai_config(data)
        self.test_result.setText(f"设置已保存到 {CONFIG_PATH.name}。")
        self.changed.emit()
        self.win.mark_dirty()

    def reload_config(self):
        self.reload()
        self.test_result.setText(f"已重新读取 {CONFIG_PATH.name}。")

    def open_config(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if not CONFIG_PATH.exists():
            try:
                db.save_ai_config(self.collect())
            except Exception:
                pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONFIG_PATH)))

    def test_connection(self):
        data = self.collect()
        if not data["api_key"] or not data["api_base"]:
            common.warn(self, "请先填写 API 地址与 Key")
            return
        data["enabled"] = 1
        result, err, canceled = common.run_blocking(
            self, "正在测试连接…", lambda: ai_client.test_connection(data))
        msg = err or result or "已取消"
        self.test_result.setText(msg)
        if canceled:
            return
        if err or msg.startswith("连接失败"):
            common.ai_error(self, msg, "连接测试",
                            "按上面的原因修改设置后，再点“测试连接”验证。")
        else:
            common.info(self, msg, "连接测试成功")

    def load_models(self):
        data = self.collect()
        if not data["api_base"]:
            common.warn(self, "请先填写 API 地址")
            return
        data["enabled"] = 1
        result, err, canceled = common.run_blocking(
            self, "正在读取模型列表…", lambda: ai_client.list_models(data))
        if canceled:
            return
        if err:
            common.ai_error(self, err, "读取模型列表",
                            "也可以先手动填入完整模型 ID，保存后再点“测试连接”。")
            return
        models = result or []
        # 推荐模型置顶，避免 100+ 个模型里翻找；其余保持接口返回的顺序。
        def rank(name: str):
            for i, rec in enumerate(RECOMMENDED_MODELS):
                if name == rec:
                    return i
            low = name.lower()
            if "vl" in low or "vision" in low or "4.1v" in low:
                return 20
            if any(x in low for x in ("embed", "bge", "rerank", "image", "video", "audio", "speech")):
                return 90
            return 40
        models = sorted(models, key=lambda n: (rank(n), n.lower()))
        current = self.model.currentText().strip()
        self.model.blockSignals(True)
        self.model.clear()
        self.model.addItems(models)
        if current and current in models:
            self._set_model(current)
        elif models:
            self.model.setCurrentIndex(0)
        self.model.blockSignals(False)
        self.test_result.setText(
            f"已读取 {len(models)} 个模型；带视觉能力的已置顶，点下拉箭头选择。")
        common.info(self, f"已读取 {len(models)} 个可用模型。\n"
                          "如果供应商未开放模型列表接口，可直接手动输入模型名称。", "读取模型成功")

    def clear_cache(self):
        try:
            n = db.cache_clear()
            self.cache_label.setText(f"已清理 {n} 条识别缓存。")
        except Exception as e:
            common.error(self, f"清理失败：{e}")

    def reset_prompts(self):
        self.p_blank.setPlainText(BLANK_PROMPT_TEXT)
        self.p_mark.setPlainText(MARK_PROMPT_TEXT)
        self.p_summary.setPlainText(SUMMARY_PROMPT)
        self.p_student.setPlainText(STUDENT_PROMPT)
        self.p_longterm.setPlainText(LONGTERM_PROMPT)

    def open_data(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA_DIR)))
