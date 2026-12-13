# -*- coding: utf-8 -*-
"""用户配置文件（config.ini）的读写。

所有教师可调项集中在一个 INI 文件里：API 接入、识别参数、
提示词。软件设置页保存时同步写回本文件，也可以直接用记事本编辑。
"""
import configparser
from pathlib import Path

from .config import CONFIG_PATH
from .prompts import (BLANK_PROMPT_TEXT, LONGTERM_PROMPT, MARK_PROMPT_TEXT,
                      STUDENT_PROMPT, SUMMARY_PROMPT)


DEFAULTS = {
    "api_base": "",
    "api_key": "",
    "model": "",
    "temperature": 0.2,
    "enabled": 0,
    "sensitivity": 5,
    "image_side": 1200,
    "ai_concurrency": 8,
    "prompt_blank": BLANK_PROMPT_TEXT,
    "prompt_mark": MARK_PROMPT_TEXT,
    "prompt_summary": SUMMARY_PROMPT,
    "prompt_student": STUDENT_PROMPT,
    "prompt_longterm": LONGTERM_PROMPT,
}

_AI_KEYS = ("api_base", "api_key", "model", "temperature", "enabled",
            "image_side", "ai_concurrency")
_PROMPT_KEYS = ("prompt_blank", "prompt_mark", "prompt_summary",
                "prompt_student", "prompt_longterm")

_HEADER = """# 纸笔阅卷AI分析助手 配置文件
# 修改后保存；重启软件，或在“软件设置”页点“重新读取”即可生效。
# 提示词可以写多行，从第二行起请保留行首 4 个空格缩进。
# API Key 在本文件中是明文，请勿把本文件发给他人。
"""


def exists() -> bool:
    return CONFIG_PATH.exists()


def ensure_defaults() -> None:
    """旧版 config.ini 缺少新增键时，补写一次，保留已有值。"""
    if not exists():
        return
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(CONFIG_PATH, encoding="utf-8")
    except Exception:
        return
    names = {
        "prompt_blank": ("提示词", "blank"),
        "prompt_mark": ("提示词", "mark"),
        "prompt_summary": ("提示词", "summary"),
        "prompt_student": ("提示词", "student"),
        "prompt_longterm": ("提示词", "longterm"),
    }
    missing = any(not parser.has_option("AI", key) for key in _AI_KEYS)
    missing = missing or not parser.has_option("识别", "sensitivity")
    missing = missing or any(not parser.has_option(*sec) for sec in names.values())
    if missing:
        cfg = load()
        if cfg is not None:
            save(cfg)


def normalize(data: dict | None) -> dict:
    """把字典补齐默认值并做类型转换；空提示词回落到内置提示词。"""
    data = dict(data or {})
    out = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in data and data[key] is not None:
            out[key] = data[key]
    for key in _PROMPT_KEYS:
        if not str(out.get(key) or "").strip():
            out[key] = DEFAULTS[key]
    try:
        out["temperature"] = float(out.get("temperature") or 0.2)
    except Exception:
        out["temperature"] = 0.2
    for key in ("enabled", "sensitivity", "image_side", "ai_concurrency"):
        try:
            out[key] = int(out.get(key) or DEFAULTS[key])
        except Exception:
            out[key] = DEFAULTS[key]
    out["sensitivity"] = max(1, min(10, out["sensitivity"]))
    out["image_side"] = max(400, min(2400, out["image_side"]))
    out["ai_concurrency"] = max(1, min(30, out["ai_concurrency"]))
    return out


def load() -> dict | None:
    """读取 config.ini；文件不存在或无法解析时返回 None。"""
    if not CONFIG_PATH.exists():
        return None
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(CONFIG_PATH, encoding="utf-8")
    except Exception:
        return None

    def get(section: str, key: str, default):
        try:
            value = parser.get(section, key)
        except Exception:
            return default
        return value

    data = {}
    for key in _AI_KEYS:
        data[key] = get("AI", key, DEFAULTS[key])
    data["sensitivity"] = get("识别", "sensitivity", DEFAULTS["sensitivity"])
    prompt_names = {
        "prompt_blank": ("提示词", "blank"),
        "prompt_mark": ("提示词", "mark"),
        "prompt_summary": ("提示词", "summary"),
        "prompt_student": ("提示词", "student"),
        "prompt_longterm": ("提示词", "longterm"),
    }
    for key, (section, name) in prompt_names.items():
        data[key] = get(section, name, DEFAULTS[key])
    return normalize(data)


def _fmt_value(value) -> str:
    text = str(value if value is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if len(lines) == 1:
        return lines[0]
    return lines[0] + "".join("\n    " + line for line in lines[1:])


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def save(data: dict) -> None:
    """把设置写回 config.ini，保留 prompt 的多行格式。"""
    cfg = normalize(data)
    lines = [_HEADER, "[AI]"]
    for key in _AI_KEYS:
        lines.append(f"{key} = {_fmt_value(cfg[key])}")
    lines += ["", "[识别]", f"sensitivity = {cfg['sensitivity']}", "", "[提示词]"]
    names = {
        "prompt_blank": "blank",
        "prompt_mark": "mark",
        "prompt_summary": "summary",
        "prompt_student": "student",
        "prompt_longterm": "longterm",
    }
    for key, name in names.items():
        lines.append(f"{name} = {_fmt_value(cfg[key])}")
    _write(CONFIG_PATH, "\n".join(lines).rstrip() + "\n")
