# -*- coding: utf-8 -*-
"""本地图表统计：全部在本地计算，不调用 AI，不消耗 Token。"""
from collections import Counter, defaultdict
from typing import Dict, List, Optional

from . import db
from .config import MARK_TYPE_LABEL


def _student_rows(exam_id: int) -> List[dict]:
    return db.all_scores(exam_id)


def effective_deduct(row: dict) -> float:
    """以“满分 - 得分”为准，兼容旧版本把扣分存成负数的数据。

    手工复核后 obtain_score 是最终口径，优先级高于 AI 返回的 deduct_score。
    """
    full = float(row.get("full_score") or 0)
    obtain = max(0.0, float(row.get("obtain_score") or 0))
    by_score = max(0.0, round(full - obtain, 2))
    if by_score > 1e-9:
        return by_score
    return abs(float(row.get("deduct_score") or 0))


def exam_summary(exam_id: int) -> dict:
    exam = db.get_exam(exam_id) or {}
    questions = db.list_questions(exam_id)
    total_full = sum(float(q["score"] or 0) for q in questions)
    rows = _student_rows(exam_id)

    by_student: Dict[int, dict] = {}
    for r in rows:
        s = by_student.setdefault(r["student_id"], {
            "student_id": r["student_id"], "name": r["name"], "sno": r["sno"],
            "obtain": 0.0, "deduct": 0.0, "wrong": 0, "rows": [],
        })
        s["obtain"] += float(r["obtain_score"] or 0)
        s["deduct"] += effective_deduct(r)
        if effective_deduct(r) > 0:
            s["wrong"] += 1
        s["rows"].append(r)

    # 模板新增题目但学生尚无记录时，视作“无批注=满分”，保证得分率口径一致
    for s in by_student.values():
        have = {r["question_id"] for r in s["rows"]}
        s["obtain"] += sum(float(q["score"] or 0) for q in questions if q["id"] not in have)

    students = sorted(by_student.values(), key=lambda x: (x["sno"] or "", x["name"]))
    scores = [s["obtain"] for s in students]
    n = len(students)
    avg = sum(scores) / n if n else 0.0
    mx = max(scores) if scores else 0.0
    mn = min(scores) if scores else 0.0
    pass_line = total_full * 0.6
    good_line = total_full * 0.85
    pass_n = sum(1 for v in scores if v >= pass_line)
    good_n = sum(1 for v in scores if v >= good_line)
    std = (sum((v - avg) ** 2 for v in scores) / n) ** 0.5 if n else 0.0

    # 分数段（按得分率）
    buckets = [("0-59%", 0, 60), ("60-69%", 60, 70), ("70-79%", 70, 80),
               ("80-89%", 80, 90), ("90-100%", 90, 100.01)]
    dist = []
    for label, lo, hi in buckets:
        cnt = 0
        if total_full > 0:
            for v in scores:
                rate = v / total_full * 100
                if lo <= rate < hi:
                    cnt += 1
        dist.append({"label": label, "count": cnt})

    # 题目统计
    q_stat = []
    q_rows: Dict[int, List[dict]] = defaultdict(list)
    for r in rows:
        q_rows[r["question_id"]].append(r)
    for q in questions:
        rs = q_rows.get(q["id"], [])
        full = float(q["score"] or 0)
        got = sum(float(x["obtain_score"] or 0) for x in rs)
        full_sum = full * len(rs)
        correct_n = sum(1 for x in rs if effective_deduct(x) <= 1e-9)
        reasons = [x["error_reason"] for x in rs if (x["error_reason"] or "").strip()]
        q_stat.append({
            "question_id": q["id"], "qno": q["qno"], "full": full,
            "avg": (got / len(rs)) if rs else 0.0,
            "correct_rate": (correct_n / len(rs) * 100) if rs else 0.0,
            "wrong_n": len(rs) - correct_n,
            "answered": len(rs),
            "knowledge": q["knowledge"],
            "top_reason": Counter(reasons).most_common(1)[0][0] if reasons else "",
            "question_text": q["question_text"],
            "obtain_sum": got, "full_sum": full_sum,
        })

    # 知识点统计
    k_stat: Dict[str, dict] = {}
    for r in rows:
        k = (r["q_knowledge"] or r["knowledge"] or "未标注知识点").strip() or "未标注知识点"
        d = k_stat.setdefault(k, {"knowledge": k, "full": 0.0, "obtain": 0.0, "wrong": 0, "questions": set()})
        d["full"] += float(r["full_score"] or 0)
        d["obtain"] += float(r["obtain_score"] or 0)
        if effective_deduct(r) > 0:
            d["wrong"] += 1
        d["questions"].add(r["qno"])
    knowledge = []
    for d in k_stat.values():
        loss = (d["full"] - d["obtain"]) / d["full"] * 100 if d["full"] else 0
        knowledge.append({
            "knowledge": d["knowledge"], "full": d["full"], "obtain": d["obtain"],
            "loss_rate": loss, "wrong": d["wrong"], "qnos": "、".join(sorted(d["questions"]))})
    knowledge.sort(key=lambda x: -x["loss_rate"])

    # 班级错题本：按题统计全错与部分出错人数
    wrong_book = []
    for q in q_stat:
        rs = q_rows.get(q["question_id"], [])
        full = q["full"]
        all_wrong = sum(1 for x in rs if float(x["obtain_score"] or 0) <= 1e-9)
        partial = sum(1 for x in rs if 0 < float(x["obtain_score"] or 0) < full - 1e-9)
        if full > 0 and (all_wrong or partial):
            wrong_book.append({
                "qno": q["qno"],
                "question_text": q["question_text"] or "",
                "knowledge": q["knowledge"] or "",
                "full": full,
                "all_wrong": all_wrong,
                "partial": partial,
                "wrong_n": all_wrong + partial,
            })

    # 高频错题（按失分率）
    top_wrong = sorted(
        [q for q in q_stat if q["full_sum"] > 0 and q["obtain_sum"] < q["full_sum"]],
        key=lambda q: (q["obtain_sum"] / q["full_sum"] if q["full_sum"] else 0))
    top_wrong = top_wrong[:10]

    wrong_list = []
    for r in rows:
        deduct = effective_deduct(r)
        if deduct > 1e-9:
            wrong_list.append({
                "name": r["name"], "sno": r["sno"], "qno": r["qno"],
                "deduct": deduct, "obtain": float(r["obtain_score"] or 0),
                "mark_type": MARK_TYPE_LABEL.get(r["mark_type"], r["mark_type"]),
                "error_reason": r["error_reason"] or "", "knowledge": r["q_knowledge"] or "",
                "question_text": r["question_text"] or "",
            })

    images = db.list_images(exam_id)
    pending_ids = {i["student_id"] for i in images} - set(by_student)
    reviewed = db.reviewed_map(exam_id)
    reviewed_n = sum(1 for sid in by_student if reviewed.get(sid))

    return {
        "exam": exam,
        "total_full": total_full,
        "student_count": n,
        "pending_count": len(pending_ids),
        "reviewed_count": reviewed_n,
        "avg": avg, "max": mx, "min": mn,
        "pass_line": pass_line, "pass_n": pass_n,
        "pass_rate": (pass_n / n * 100) if n else 0.0,
        "good_line": good_line, "good_n": good_n,
        "good_rate": (good_n / n * 100) if n else 0.0,
        "std": std,
        "students": students,
        "distribution": dist,
        "questions": q_stat,
        "knowledge": knowledge,
        "top_wrong": top_wrong,
        "wrong_list": wrong_list,
        "wrong_book": wrong_book,
        "question_count": len(questions),
    }


def student_stat(exam_id: int, student_id: int) -> Optional[dict]:
    summary = exam_summary(exam_id)
    rows = db.get_scores(exam_id, student_id)
    if not rows:
        return None
    questions = db.list_questions(exam_id)
    total_full = sum(float(q["score"] or 0) for q in questions)
    have = {r["question_id"] for r in rows}
    obtain = sum(float(r["obtain_score"] or 0) for r in rows)
    obtain += sum(float(q["score"] or 0) for q in questions if q["id"] not in have)
    wrongs = [r for r in rows if effective_deduct(r) > 1e-9]
    k_loss: Dict[str, float] = defaultdict(float)
    for r in wrongs:
        k = (r["knowledge"] or "未标注知识点").strip() or "未标注知识点"
        k_loss[k] += effective_deduct(r)
    rank = None
    for i, s in enumerate(sorted(summary["students"], key=lambda x: -x["obtain"]), 1):
        if s["student_id"] == student_id:
            rank = i
            break
    return {
        "student_id": student_id,
        "name": (db.student_map().get(student_id) or {}).get("name", ""),
        "sno": rows[0].get("sno", ""),
        "total_full": total_full, "obtain": obtain,
        "rate": (obtain / total_full * 100) if total_full else 0.0,
        "rank": rank, "count": len(summary["students"]),
        "questions": rows, "wrongs": wrongs,
        "knowledge_loss": sorted(k_loss.items(), key=lambda x: -x[1]),
    }


def longterm_summary(exam_ids: List[int]) -> dict:
    exams = []
    for eid in exam_ids:
        e = db.get_exam(eid)
        if e:
            exams.append(e)
    exams.sort(key=lambda e: (e.get("exam_date") or "", e["id"]))
    per_exam = {e["id"]: exam_summary(e["id"]) for e in exams}

    # 学生跨考试趋势（按得分率归一，避免不同总分不可比）
    series: Dict[int, dict] = {}
    for e in exams:
        s = per_exam[e["id"]]
        full = s["total_full"]
        for st in s["students"]:
            d = series.setdefault(st["student_id"], {
                "student_id": st["student_id"], "name": st["name"], "sno": st["sno"],
                "points": [], "total_obtain": 0.0, "total_full": 0.0, "wrong": 0})
            rate = (st["obtain"] / full * 100) if full else 0.0
            d["points"].append({"exam_id": e["id"], "exam_name": e["name"],
                                "date": e.get("exam_date", ""), "rate": round(rate, 1),
                                "obtain": st["obtain"], "full": full})
            d["total_obtain"] += st["obtain"]
            d["total_full"] += full
            d["wrong"] += st["wrong"]
    students = sorted(series.values(), key=lambda x: (x["sno"] or "", x["name"]))
    for d in students:
        d["avg_rate"] = (d["total_obtain"] / d["total_full"] * 100) if d["total_full"] else 0.0

    class_avg = []
    for e in exams:
        s = per_exam[e["id"]]
        class_avg.append({"exam_id": e["id"], "exam_name": e["name"],
                          "date": e.get("exam_date", ""),
                          "avg": round(s["avg"], 1),
                          "rate": round(s["avg"] / s["total_full"] * 100, 1) if s["total_full"] else 0.0,
                          "pass_rate": round(s["pass_rate"], 1)})

    # 跨考试知识点累积
    k_acc: Dict[str, dict] = {}
    for e in exams:
        for k in per_exam[e["id"]]["knowledge"]:
            d = k_acc.setdefault(k["knowledge"], {"knowledge": k["knowledge"], "full": 0.0,
                                                 "obtain": 0.0, "exam_ids": set(), "wrong": 0})
            d["full"] += k["full"]
            d["obtain"] += k["obtain"]
            d["wrong"] += k["wrong"]
            if k["full"] > 0:
                d["exam_ids"].add(e["id"])
    knowledge = []
    for d in k_acc.values():
        loss = (d["full"] - d["obtain"]) / d["full"] * 100 if d["full"] else 0
        knowledge.append({"knowledge": d["knowledge"], "full": d["full"], "obtain": d["obtain"],
                          "loss_rate": loss, "exam_count": len(d["exam_ids"]), "wrong": d["wrong"]})
    knowledge.sort(key=lambda x: (-x["exam_count"], -x["loss_rate"]))

    # 顽固性失分点：多场考试都出现失分的知识点
    stubborn = [k for k in knowledge if k["exam_count"] >= 2 and k["loss_rate"] >= 20]

    # 高频错题（跨场次题号不同，按知识点+题干归并不可靠，此处按场次罗列前 3）
    hot = []
    for e in exams:
        for q in per_exam[e["id"]]["top_wrong"][:3]:
            hot.append({"exam_name": e["name"], "qno": q["qno"], "correct_rate": q["correct_rate"],
                        "knowledge": q["knowledge"] or "未标注", "question_text": q["question_text"]})
    return {"exams": exams, "per_exam": per_exam, "students": students,
            "class_avg": class_avg, "knowledge": knowledge, "stubborn": stubborn, "hot": hot}


# ---------------- 无 AI 时的内置文字模板 ----------------
def template_class_summary(summary: dict) -> str:
    if not summary["students"]:
        return "本场考试尚无已确认的成绩数据，请先完成答卷识别与复核。"
    total = summary["total_full"]
    weak = [k for k in summary["knowledge"] if k["loss_rate"] >= 20][:3]
    weak_txt = "、".join(f"{k['knowledge']}（失分率 {k['loss_rate']:.0f}%）" for k in weak) or "暂无明显薄弱知识点"
    wq = summary["top_wrong"][:3]
    wq_txt = "、".join(f"第{q['qno']}题（正确率 {q['correct_rate']:.0f}%）" for q in wq) or "无明显高频错题"
    return "\n".join([
        "【成绩概况】" + (
            f"本场考试共 {summary['student_count']} 人参加，卷面总分 {total:g} 分，"
            f"平均分 {summary['avg']:.1f} 分，最高 {summary['max']:g} 分，最低 {summary['min']:g} 分；"
            f"及格 {summary['pass_n']} 人（及格率 {summary['pass_rate']:.1f}%），"
            f"优秀 {summary['good_n']} 人（优秀率 {summary['good_rate']:.1f}%）。"),
        "【主要失分点】" + f"从题目看，失分较集中的是{wq_txt}；从知识点看，{weak_txt}。",
        "【教学建议】① 针对高频错题安排变式练习，先补概念再练综合；"
        "② 讲评时重现典型错例的思维过程，让学生说清每一步；"
        "③ 对及格线附近学生做小组辅导，优先保住基础题得分。",
    ])


def template_student_comment(stat: dict) -> str:
    if not stat:
        return "暂无该生成绩数据。"
    name = stat["name"]
    rate = stat["rate"]
    if rate >= 85:
        head = f"{name}本次得分率 {rate:.0f}%，基础扎实、答题规范"
    elif rate >= 60:
        head = f"{name}本次得分率 {rate:.0f}%，基本达标但仍有提升空间"
    else:
        head = f"{name}本次得分率 {rate:.0f}%，基础题失分较多，需要重点帮扶"
    wrongs = stat["wrongs"]
    if wrongs:
        detail = "、".join(f"第{w['qno']}题" for w in wrongs[:3])
        kd = "、".join(k for k, _ in stat["knowledge_loss"][:2])
        tail = f"主要失分在{detail}，集中在{kd}。" if kd else f"主要失分在{detail}。"
    else:
        tail = "全卷无明显失分。"
    return "\n".join([
        f"【总体评价】{head}。",
        f"【主要失分】{tail}",
        "【改进建议】把错题按知识点归类，每天用 10 分钟做同类基础练习，"
        "做完后对照教师批注说清错在哪里，下次做题先圈出题目要求再动笔。",
    ])


def template_longterm(longterm: dict) -> str:
    if not longterm["exams"]:
        return "尚未选择考试场次。"
    names = "、".join(e["name"] for e in longterm["exams"])
    ca = longterm["class_avg"]
    if len(ca) >= 2:
        delta = ca[-1]["rate"] - ca[0]["rate"]
        trend = f"班级平均得分率从 {ca[0]['rate']:.1f}% 变化到 {ca[-1]['rate']:.1f}%（{delta:+.1f} 个百分点）"
    else:
        trend = f"当前仅 {len(ca)} 场考试数据，建议继续积累后再看趋势"
    stubborn = "、".join(k["knowledge"] for k in longterm["stubborn"][:3]) or "暂未发现跨场次顽固失分点"
    return (f"本次汇总覆盖 {len(longterm['exams'])} 场考试（{names}）。{trend}。"
            f"跨场次反复失分的知识点为：{stubborn}。建议将这些知识点纳入单元复习清单，"
            f"每月做一次小测验证掌握情况。")
