# -*- coding: utf-8 -*-
"""全局路径与基础配置。所有数据保存在程序目录下的 data 文件夹，完全本地。"""
import json
import os
import sys
from pathlib import Path


def app_base_dir() -> Path:
    """源码运行时为项目根目录；打包成 EXE 后为 EXE 所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = app_base_dir()
# 可用环境变量 ZBYJ_DATA_DIR 指定数据目录（便携部署或多套数据切换）
_env_data = os.environ.get("ZBYJ_DATA_DIR", "").strip()
DATA_DIR = Path(_env_data) if _env_data else BASE_DIR / "data"
DB_PATH = DATA_DIR / "assistant.db"
IMAGE_DIR = DATA_DIR / "images"          # 原始试卷图像归档
TEMPLATE_DIR = DATA_DIR / "templates"    # 空白卷模板
CROP_DIR = DATA_DIR / "crops"            # 批注局部小图
EXPORT_DIR = DATA_DIR / "exports"
SETTING_PATH = DATA_DIR / "settings.json"   # 仅保存窗口位置等界面状态
CONFIG_PATH = BASE_DIR / "config.ini"       # 用户可编辑的全部设置

APP_NAME = "纸笔阅卷AI分析助手"
APP_VERSION = "1.0"


def ensure_dirs() -> None:
    for p in (DATA_DIR, IMAGE_DIR, TEMPLATE_DIR, CROP_DIR, EXPORT_DIR):
        p.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict:
    try:
        if SETTING_PATH.exists():
            return json.loads(SETTING_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def save_settings(data: dict) -> None:
    ensure_dirs()
    try:
        SETTING_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


# 批阅符号规则（写入程序，AI 只负责识别符号类型）
MARK_TYPES = [
    ("check", "对号（得分）"),
    ("half_check", "半对号（部分失分）"),
    ("cross", "叉号（失分）"),
    ("circle", "红圈（失分）"),
    ("line", "横线（失分）"),
    ("question", "问号（失分）"),
    ("wave", "波浪线（失分）"),
    ("double_line", "双横线（失分）"),
    ("star", "星号/标记（失分）"),
    ("dot", "点号（失分）"),
    ("exclamation", "感叹号（失分）"),
    ("triangle", "三角/框选（失分）"),
    ("text_note", "红字批语（失分）"),
    ("stamp", "印章/等级（失分）"),
    ("other", "其他红笔符号（失分）"),
    ("none", "无批注（得分）"),
    ("unknown", "有批注待复核"),
    ("manual", "手动判定"),
]

MARK_TYPE_LABEL = dict(MARK_TYPES)


def default_deduct(mark_type: str, full_score: float) -> float:
    """依据固定规则给出默认扣分预判，教师复核时可任意修改。"""
    if mark_type in ("check", "none"):
        return 0.0
    if mark_type == "half_check":
        return round(full_score / 2, 2)
    return float(full_score)
