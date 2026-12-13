# -*- coding: utf-8 -*-
"""OpenAI 兼容大模型接口封装：只负责识别批阅符号/识别空白卷/生成文字，不判断答案对错。"""
import base64
import hashlib
import json
import re
import threading
from typing import List, Optional

import requests

from . import db
from .prompts import BLANK_PROMPT_TEXT, MARK_PROMPT_TEXT, effective_prompt

TIMEOUT = 90
_CACHE_LOCK = threading.Lock()


class _DynamicLimiter:
    """可运行时调整上限的并发闸门；设置页保存后立即生效。"""

    def __init__(self, limit: int = 8):
        self._limit = max(1, min(30, int(limit or 8)))
        self._active = 0
        self._cond = threading.Condition()

    def set_limit(self, limit: int) -> None:
        limit = max(1, min(30, int(limit or 8)))
        with self._cond:
            if limit != self._limit:
                self._limit = limit
            self._cond.notify_all()

    def __enter__(self):
        with self._cond:
            while self._active >= self._limit:
                self._cond.wait()
            self._active += 1
        return self

    def __exit__(self, *_exc_info):
        with self._cond:
            self._active -= 1
            self._cond.notify()


_AI_LIMITER = _DynamicLimiter(8)


class AIError(Exception):
    pass


def _service_base(api_base: str) -> str:
    """归一化服务根地址：兼容直接粘贴完整接口地址，不猜测是否补 /v1。"""
    base = (api_base or "").strip().rstrip("/")
    if not base:
        raise AIError("未配置 API 地址")
    for suffix in ("/chat/completions", "/models"):
        if base.endswith(suffix):
            base = base[:-len(suffix)].rstrip("/")
            break
    return base


def _endpoint(api_base: str) -> str:
    base = (api_base or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return _service_base(base) + "/chat/completions"


def is_ready(cfg: Optional[dict] = None) -> bool:
    cfg = cfg or db.get_ai_config()
    return bool(cfg.get("enabled")) and bool(cfg.get("api_key")) and bool(cfg.get("api_base"))


def _models_endpoint(api_base: str) -> str:
    base = (api_base or "").strip().rstrip("/")
    if not base:
        raise AIError("未配置 API 地址")
    if base.endswith("/models"):
        return base
    return _service_base(base) + "/models"


def list_models(cfg: dict) -> List[str]:
    """读取 OpenAI 兼容服务的模型列表；不支持该接口的服务会给出明确提示。"""
    headers = {"Accept": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg.get('api_key')}"
    try:
        resp = requests.get(_models_endpoint(cfg.get("api_base", "")), headers=headers, timeout=30)
    except requests.Timeout:
        raise AIError("读取模型列表超时，请检查网络或 API 地址")
    except Exception as e:
        raise AIError(f"读取模型列表失败：{e}")
    if resp.status_code == 404:
        raise AIError("该服务未开放 /models 接口，请手动输入模型名称")
    if resp.status_code != 200:
        raise AIError(f"读取模型列表返回 {resp.status_code}：{resp.text[:200]}")
    try:
        data = resp.json()
    except Exception:
        raise AIError(f"模型列表无法解析：{resp.text[:200]}")
    items = data.get("data") if isinstance(data, dict) else data
    if isinstance(data, dict) and not items:
        items = data.get("models") or []
    names = []
    for item in items or []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict):
            name = item.get("id") or item.get("name") or item.get("model")
            if name:
                names.append(str(name))
    names = sorted({n.strip() for n in names if n and n.strip()})
    if not names:
        raise AIError("接口没有返回可用模型，请手动输入模型名称")
    return names


def _post(cfg: dict, messages: List[dict], temperature: Optional[float] = None) -> str:
    if not cfg.get("api_key"):
        raise AIError("未填写 API Key")
    payload = {
        "model": cfg.get("model") or "gpt-4o-mini",
        "messages": messages,
        "temperature": float(cfg.get("temperature", 0.2) if temperature is None else temperature),
        "stream": False,
    }
    headers = {
        "Authorization": f"Bearer {cfg.get('api_key')}",
        "Content-Type": "application/json",
    }
    try:
        _AI_LIMITER.set_limit(int(cfg.get("ai_concurrency") or 8))
        with _AI_LIMITER:
            resp = requests.post(_endpoint(cfg.get("api_base", "")), headers=headers,
                                 data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 timeout=TIMEOUT)
    except requests.Timeout:
        raise AIError("请求超时，请检查网络或 API 地址")
    except Exception as e:
        raise AIError(f"网络请求失败：{e}")
    if resp.status_code != 200:
        snippet = resp.text[:300]
        if "20012" in snippet or "Model does not exist" in snippet:
            raise AIError("模型名不存在：请点“读取模型列表”，从下拉框选择完整模型 ID；"
                          "部分模型需要带 Pro/ 前缀，大小写和斜杠都要一致")
        raise AIError(f"接口返回 {resp.status_code}：{snippet}")
    try:
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
    except Exception:
        raise AIError(f"返回内容无法解析：{resp.text[:300]}")
    if isinstance(content, list):  # 少数供应商返回分段结构
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "").strip()


def _image_message(prompt: str, image_bytes: bytes, mime: str = "image/jpeg") -> dict:
    b64 = base64.b64encode(image_bytes).decode("ascii")
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ],
    }


def parse_json(text: str):
    """从模型输出中稳健地取出 JSON。"""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    for pattern in (r"\{[\s\S]*\}", r"\[[\s\S]*\]"):
        m = re.search(pattern, text)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                continue
    return None


def _qno_norm(value) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[（）()\[\]【】]", "", text)
    text = re.sub(r"[\s、，,。．/|＞>\-－—]+", ".", text)
    return text.strip(".").lower()


def _normalize_marks_keys(marks: dict) -> dict:
    """缓存 JSON 会把整型 question_id 变成字符串，取回时恢复成整数键。"""
    out = {}
    for key, value in (marks or {}).items():
        try:
            out[int(key)] = value
        except Exception:
            out[key] = value
    return out


# ---------------- 具体任务 ----------------
def _count_blanks(text: str) -> int:
    """粗数题干里的作答空：括号、下划线、连续横线都算一个空。"""
    text = text or ""
    count = len(re.findall(r"（\s*）|\(\s*\)", text))
    count += len(re.findall(r"[_＿]{2,}", text))
    circles = len(re.findall(r"○|\\bigcirc", text))
    # “在○里填上>、<或=”中的○是作答说明，不是填空，不计分。
    for tip in ("在○里", "在○中", "在○内"):
        circles -= text.count(tip)
    count += max(0, circles)
    return max(1, count)


def recognize_blank_text(cfg: dict, image_bytes: bytes, prompt: str = "",
                         page_no: int = 0, page_count: int = 0,
                         prev_qno: str = "") -> List[dict]:
    """按文字识别空白卷题目，不依赖任何坐标。

    返回 [{qno, score, knowledge, question_text}]；题号是后续学生卷匹配的主键。
    page_no/page_count/prev_qno 用于把“本页从上一页继续”的上下文交给模型，
    避免换页后从“一.1”重新起号。
    """
    prompt = effective_prompt(prompt or cfg.get("prompt_blank"), BLANK_PROMPT_TEXT)
    context = ""
    if page_no:
        context = (f"\n【页序上下文】这是第 {page_no}"
                   f"{'/' + str(page_count) if page_count else ''} 页；"
                   f"上一页最后题号：{prev_qno or '无'}。"
                   "如果本页页首没有大题号（例如只印“10.”或“（1）”），"
                   "请按上一页最后题号补全，不要从“一.1”重新开始。")
    raw = _post(cfg, [{"role": "user", "content": prompt},
                      _image_message("请按题号逐题输出完整题干和选项。" + context,
                                     image_bytes)],
                temperature=0.0)
    data = parse_json(raw)
    if isinstance(data, dict):
        data = data.get("questions") or data.get("items") or data.get("data") or []
    if not isinstance(data, list):
        raise AIError("模型未返回题目列表，请检查 Prompt 或更换模型")

    out: List[dict] = []
    seen = set()
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        qno = str(item.get("qno") or item.get("question_no") or "").strip()
        if not qno:
            qno = str(i + 1)
        key = _qno_norm(qno)
        if key in seen:
            continue
        seen.add(key)
        text = str(item.get("question_text") or item.get("text") or "").strip()
        # 默认每空 1 分：不采信模型估的分值，按题干里实际可见的空重算。
        score = float(_count_blanks(text))
        knowledge = str(item.get("knowledge") or "").strip() or "未分类"
        out.append({
            "qno": qno,
            "score": score,
            "knowledge": knowledge,
            "question_text": text,
        })
    return out


def recognize_marks_text(cfg: dict, image_bytes: bytes, prompt: str = "") -> dict:
    """按印刷题号/题干文字识别整页红笔符号，不依赖版面坐标。

    返回 {"marks": [item...], "raw": raw, "count": n}；每项含 qno、anchor、
    mark_type、confidence、note，由上层按题号或文字匹配到题库。
    """
    prompt = effective_prompt(prompt or cfg.get("prompt_mark"), MARK_PROMPT_TEXT)
    raw = _post(cfg, [{"role": "user", "content": prompt},
                      _image_message("请读取本页印刷题号和红笔批阅符号，按题输出 JSON。",
                                     image_bytes)],
                temperature=0.0)
    data = parse_json(raw)
    if isinstance(data, dict):
        data = data.get("marks") or data.get("questions") or data.get("items") or data.get("data") or []
    if not isinstance(data, list):
        raise AIError("模型未返回可解析的整页批阅结果")

    valid = {"check", "half_check", "cross", "circle", "line", "question",
             "wave", "double_line", "star", "dot", "exclamation", "triangle",
             "text_note", "stamp", "other", "none", "unknown"}
    marks: List[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        mark = str(item.get("mark_type") or item.get("mark") or "").lower().strip()
        if mark not in valid:
            mark = "unknown"
        try:
            conf = float(item.get("confidence") or 0)
        except Exception:
            conf = 0.0
        note = str(item.get("note") or item.get("reason") or "").strip()
        # 模型常把“无批注”也补成 check；这类占位结果不能当批阅结论。
        if mark == "check" and any(t in note for t in
                                   ("无批注", "没有批注", "未见红笔", "无红笔", "没有红笔", "无痕迹")):
            continue
        marks.append({
            "qno": str(item.get("qno") or item.get("question_no") or "").strip(),
            "anchor": str(item.get("anchor") or item.get("question_text") or
                          item.get("text") or "").strip(),
            "mark_type": mark,
            "confidence": max(0.0, min(1.0, conf)),
            "note": note,
        })
    return {"marks": marks, "raw": raw[:4000], "count": len(marks)}


def generate_text(cfg: dict, system_prompt: str, user_content: str, temperature: float = 0.5) -> str:
    raw = _post(cfg, [{"role": "system", "content": system_prompt},
                      {"role": "user", "content": user_content}], temperature=temperature)
    return raw.strip()


def test_connection(cfg: dict) -> str:
    try:
        out = _post(cfg, [{"role": "user", "content": "只回复两个字：正常"}], temperature=0)
        return f"连接成功，模型返回：{out[:40]}"
    except AIError as e:
        return f"连接失败：{e}"


def make_cache_key(image_bytes: bytes, extra: str = "") -> str:
    h = hashlib.sha1()
    h.update(image_bytes)
    h.update(extra.encode("utf-8"))
    return h.hexdigest()
