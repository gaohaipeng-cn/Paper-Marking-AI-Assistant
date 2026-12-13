# -*- coding: utf-8 -*-
"""答卷批注识别流程编排（本地 CV + 可选 AI 整页识别）。"""
import difflib
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, List, Optional

from . import ai_client, cv_engine, db
from .config import default_deduct
from .imageio_utils import imread, template_page_path, to_jpeg_bytes
from .prompts import MARK_PROMPT_TEXT, effective_prompt

_DB_WRITE_LOCK = threading.Lock()


def _template_for(exam: dict, page_no: int = 1) -> Optional[str]:
    """取该页对应的空白卷模板；多页模板按页码取，缺失时退回首页。"""
    count = int(exam.get("template_page_count") or 1)
    if count > 1:
        p = template_page_path(exam["id"], page_no)
        if p.exists():
            return str(p)
        p1 = template_page_path(exam["id"], 1)
        if p1.exists():
            return str(p1)
    return (exam.get("template_path") or "").strip() or None


def align_sheet(exam: dict, image_path: str, page_no: int = 1,
                max_side: int = 0) -> dict:
    """预处理 + 与该页空白卷配准，返回对齐后的图像。

    max_side=0 保留原分辨率（识别用）；界面预览可传较小值，只影响显示速度。
    """
    sheet = imread(image_path)
    if sheet is None:
        raise RuntimeError("图像读取失败")
    sheet = cv_engine.preprocess(sheet, max_side=max_side)
    tpl_path = _template_for(exam, page_no)
    if tpl_path and not max_side:
        # 识别使用原分辨率，可直接复用按文件缓存的模板特征点。
        aligned, ok, msg = cv_engine.register_cached(tpl_path, sheet)
    elif tpl_path:
        template = imread(tpl_path)
        if template is not None:
            template = cv_engine.resize_max(template, max_side)
            aligned, ok, msg = cv_engine.register(template, sheet)
        else:
            aligned, ok, msg = sheet, False, "未绑定该页空白卷模板，按原图方向校正"
    else:
        aligned, ok, msg = sheet, False, "未绑定该页空白卷模板，按原图方向校正"
    return {"aligned": aligned, "register_ok": ok, "register_msg": msg,
            "quality": cv_engine.quality_hint(aligned)}














def _qno_key(value) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[（）()\[\]【】]", "", text)
    text = re.sub(r"[\s、，,。．/|＞>\-－—]+", ".", text)
    return text.strip(".").lower()


def _text_key(value) -> str:
    return re.sub(r"[\W_]+", "", str(value or "")).lower()


def _match_question(item: dict, questions: List[dict], by_qno: dict) -> Optional[dict]:
    """先按题号精确匹配，再按题干文字相似度匹配；不依赖任何坐标。"""
    qno = _qno_key(item.get("qno") or item.get("question_no"))
    if qno and qno in by_qno:
        return by_qno[qno]
    anchor = _text_key(item.get("anchor") or item.get("question_text") or item.get("text"))
    if len(anchor) < 5:
        return None
    best, best_ratio = None, 0.0
    for q in questions:
        text = _text_key(q.get("question_text"))
        if not text:
            continue
        if anchor in text or (len(text) >= 10 and text[:30] in anchor):
            return q
        ratio = difflib.SequenceMatcher(None, anchor, text).ratio()
        if ratio > best_ratio:
            best, best_ratio = q, ratio
    return best if best_ratio >= 0.55 else None


def recognize_sheet_text(exam: dict, student_id: int, image_path: str,
                         cfg: Optional[dict] = None,
                         progress: Optional[Callable[[str], None]] = None,
                         page_no: int = 1, save: bool = False) -> dict:
    """按“题号/题干文字 + 整页红笔符号”识别一页，不使用版面坐标。"""
    cfg = cfg or db.get_ai_config()
    ctx = align_sheet(exam, image_path, page_no)
    aligned = ctx["aligned"]
    all_questions = db.list_questions(exam["id"])
    questions = [q for q in all_questions if int(q.get("page") or 1) == int(page_no or 1)]
    if not questions:
        questions = all_questions
    by_qno = {}
    for q in questions:
        key = _qno_key(q.get("qno"))
        if key:
            by_qno.setdefault(key, q)

    if progress:
        progress(f"第 {page_no} 页：按题号/文字识别红笔符号（{len(questions)} 题）…")
    ai_ready = ai_client.is_ready(cfg)
    ai_error = ""
    page_raw = ""
    ai_items: List[dict] = []
    if ai_ready and questions:
        try:
            # 黑字淡化、红笔高亮：模型只看到红笔，不容易按“答案对错”脑补批阅。
            mark_img = cv_engine.red_emphasis(aligned)
            side = max(800, min(2400, int(cfg.get("image_side") or 1200)))
            page_bytes = to_jpeg_bytes(mark_img, side, 85)
            prompt_used = effective_prompt(cfg.get("prompt_mark", ""), MARK_PROMPT_TEXT)
            key = ai_client.make_cache_key(
                page_bytes, f"{cfg.get('model')}|mark_text|{prompt_used}")
            cached = db.cache_get(key)
            if cached:
                ai_items = cached.get("items") or []
                page_raw = cached.get("raw", "")
            else:
                res = ai_client.recognize_marks_text(cfg, page_bytes, cfg.get("prompt_mark", ""))
                ai_items = res.get("marks") or []
                page_raw = res.get("raw", "")
                db.cache_put(key, "mark_text", {"items": ai_items, "raw": page_raw})
        except ai_client.AIError as e:
            ai_error = str(e)
        except Exception as e:
            ai_error = f"{e}"

    symbols = cv_engine.detect_annotations(aligned, int(cfg.get("sensitivity") or 5))
    has_red = bool(symbols)

    matched: dict = {}
    orphans: List[dict] = []
    for item in ai_items:
        q = _match_question(item, questions, by_qno)
        if q is None:
            orphans.append(item)
            continue
        matched[q["id"]] = item

    unmatched_items = len(orphans)
    items = []
    for q in questions:
        ai_item = matched.get(q["id"]) or {}
        mark = str(ai_item.get("mark_type") or "").lower().strip()
        note = str(ai_item.get("note") or "").strip()
        conf = float(ai_item.get("confidence") or 0)
        has_symbol = bool(ai_item)
        if not mark:
            if has_red and (ai_error or not ai_items):
                mark = "unknown"
                note = note or ("AI 未返回可匹配的批阅结果，但有红笔痕迹，请复核"
                                if not ai_error else f"AI 调用失败：{ai_error}")
            else:
                mark = "none"
                note = note or "未检出红笔批注"
        if mark == "unknown":
            note = (note + "；待复核，暂按满分").strip("；")
            deduct = 0.0
        else:
            deduct = default_deduct(mark, float(q["score"] or 0))
        base = {
            "question_id": q["id"], "qno": q["qno"],
            "full_score": float(q["score"] or 0), "knowledge": q["knowledge"],
            "question_text": q["question_text"], "has_symbol": has_symbol,
            "mark_type": mark, "note": note,
            "confidence": max(0.0, min(1.0, conf)),
            "crop": "", "ai_raw": page_raw[:1200] if mark not in ("none", "unknown") else "",
            "red_ratio": 0.0, "local_symbols": 0,
            "deduct": deduct, "obtain": round(float(q["score"] or 0) - deduct, 2),
        }
        items.append(base)

    marked = sum(1 for it in items if it["mark_type"] not in ("none", "unknown"))
    return {
        "items": items, "aligned": aligned,
        "register_ok": ctx["register_ok"], "register_msg": ctx["register_msg"],
        "quality": ctx["quality"], "symbol_count": len(symbols),
        "unmatched": unmatched_items, "ai_ready": ai_ready, "page_no": page_no,
        "marked_count": marked,
        "review_count": sum(1 for it in items if it["mark_type"] == "unknown"),
        "giant_group_count": 0, "giant_changed": 0,
        "ai_error": ai_error, "page_mark_raw": page_raw, "questions": questions,
    }


def recognize_student_text(exam: dict, student_id: int, images: List[dict],
                           cfg: Optional[dict] = None,
                           progress: Optional[Callable[[str], None]] = None,
                           save: bool = True) -> dict:
    """多页答卷文字识别：逐逻辑页识别，按题号/题干文字汇总。"""
    cfg = cfg or db.get_ai_config()
    with _DB_WRITE_LOCK:
        db.ensure_student_sheet(exam["id"], student_id)
    images = sorted(images, key=lambda x: (x.get("page_no") or 1))

    def _one_page(im):
        page_no = int(im.get("page_no") or 1)
        if progress:
            progress(f"正在识别第 {page_no} 页…")
        res = recognize_sheet_text(exam, student_id, im["path"], cfg, progress, page_no=page_no)
        return page_no, res

    page_results = []
    if images:
        workers = min(4, len(images)) if progress is None else 1
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_one_page, im) for im in images]
                for fut in as_completed(futures):
                    page_results.append(fut.result())
        else:
            for im in images:
                page_results.append(_one_page(im))
    page_results.sort(key=lambda x: x[0])

    merged = {}
    page_stats = []
    first_aligned = None
    first_msg = ""
    first_quality = ""
    symbol_count = 0
    unmatched = 0
    review_count = 0
    marked_count = 0
    ai_errors = []
    for page_no, res in page_results:
        for it in res["items"]:
            merged[it["question_id"]] = it
        page_stats.append(f"第{page_no}页 {res.get('marked_count', 0)}题有符号")
        if res.get("ai_error"):
            ai_errors.append(f"第{page_no}页：{res['ai_error']}")
        symbol_count += res["symbol_count"]
        unmatched += res["unmatched"]
        review_count += int(res.get("review_count") or 0)
        marked_count += int(res.get("marked_count") or 0)
        if first_aligned is None:
            first_aligned = res["aligned"]
            first_msg = res["register_msg"]
            first_quality = res["quality"]
        if save:
            with _DB_WRITE_LOCK:
                for it in res["items"]:
                    db.update_score(exam["id"], student_id, it["question_id"],
                                    obtain_score=it["obtain"], deduct_score=it["deduct"],
                                    mark_type=it["mark_type"], knowledge=it["knowledge"],
                                    source="ai" if res.get("ai_ready") and not res.get("ai_error") else "cv",
                                    ai_raw=it.get("ai_raw", ""), is_edited=0)

    ordered = []
    all_questions = db.list_questions(exam["id"])
    for q in all_questions:
        it = merged.get(q["id"])
        if it is None:
            it = {
                "question_id": q["id"], "qno": q["qno"], "full_score": float(q["score"] or 0),
                "knowledge": q["knowledge"], "question_text": q["question_text"],
                "has_symbol": False, "mark_type": "unknown",
                "note": "未识别到该页/该题，请复核", "confidence": 0.0, "crop": "",
                "ai_raw": "", "red_ratio": 0.0, "local_symbols": 0,
                "deduct": 0.0, "obtain": round(float(q["score"] or 0), 2),
            }
            review_count += 1
            if save:
                with _DB_WRITE_LOCK:
                    db.update_score(exam["id"], student_id, q["id"],
                                    obtain_score=it["obtain"], deduct_score=0.0,
                                    mark_type="unknown", knowledge=q["knowledge"],
                                    source="cv", ai_raw="", is_edited=0)
        it["knowledge"] = it.get("knowledge") or ""
        ordered.append(it)
    if save:
        with _DB_WRITE_LOCK:
            db.set_reviewed(exam["id"], student_id, 0)

    return {
        "items": ordered, "aligned": first_aligned,
        "register_ok": True, "register_msg": first_msg, "quality": first_quality,
        "symbol_count": symbol_count, "unmatched": unmatched,
        "ai_ready": ai_client.is_ready(cfg), "page_no": 1,
        "marked_count": marked_count, "review_count": review_count,
        "giant_group_count": 0, "giant_changed": 0,
        "ai_error": "；".join(ai_errors), "ai_errors": ai_errors,
        "page_mark_raw": "\n".join(page_stats), "questions": all_questions,
        "text_mode": True,
    }


