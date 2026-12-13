# -*- coding: utf-8 -*-
"""SQLite 数据层。全部数据本地存储，结构严格对齐设计方案第六节。"""
import json
import sqlite3
from datetime import datetime
from typing import List, Optional

from .config import DB_PATH, ensure_dirs
from . import user_config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS class (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    grade TEXT DEFAULT '',
    name TEXT NOT NULL,
    remark TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS student (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sno TEXT DEFAULT '',
    name TEXT NOT NULL,
    class_id INTEGER,
    active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS exam (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    subject TEXT DEFAULT '',
    exam_date TEXT DEFAULT '',
    class_id INTEGER,
    remark TEXT DEFAULT '',
    template_path TEXT DEFAULT '',
    template_page_count INTEGER DEFAULT 1,
    created_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS exam_question (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL,
    qno TEXT NOT NULL,
    score REAL DEFAULT 0,
    knowledge TEXT DEFAULT '',
    question_text TEXT DEFAULT '',
    page INTEGER DEFAULT 1,
    sort_order INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS student_score (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    obtain_score REAL DEFAULT 0,
    deduct_score REAL DEFAULT 0,
    mark_type TEXT DEFAULT 'manual',
    error_reason TEXT DEFAULT '',
    knowledge TEXT DEFAULT '',
    source TEXT DEFAULT 'manual',
    ai_raw TEXT DEFAULT '',
    is_edited INTEGER DEFAULT 0,
    UNIQUE(exam_id, student_id, question_id)
);

CREATE TABLE IF NOT EXISTS ai_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    api_base TEXT DEFAULT 'https://api.openai.com/v1',
    api_key TEXT DEFAULT '',
    model TEXT DEFAULT 'gpt-4o-mini',
    temperature REAL DEFAULT 0.2,
    enabled INTEGER DEFAULT 0,
    sensitivity INTEGER DEFAULT 5,
    prompt_blank TEXT DEFAULT '',
    prompt_mark TEXT DEFAULT '',
    prompt_summary TEXT DEFAULT '',
    prompt_student TEXT DEFAULT '',
    prompt_longterm TEXT DEFAULT '',
    image_side INTEGER DEFAULT 1200,
    ai_concurrency INTEGER DEFAULT 8
);

CREATE TABLE IF NOT EXISTS image_archive (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    path TEXT NOT NULL,
    page_no INTEGER DEFAULT 1,
    thumb_path TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS ai_cache (
    key TEXT PRIMARY KEY,
    kind TEXT,
    result TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS report (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER,
    scope TEXT,
    target_id INTEGER,
    content TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS sheet_status (
    exam_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    reviewed INTEGER DEFAULT 0,
    updated_at TEXT,
    PRIMARY KEY (exam_id, student_id)
);
"""


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(_SCHEMA)
        # 兼容旧库：补齐扩展字段
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(exam)")}
        if "template_path" not in cols:
            conn.execute("ALTER TABLE exam ADD COLUMN template_path TEXT DEFAULT ''")
        if "template_page_count" not in cols:
            conn.execute("ALTER TABLE exam ADD COLUMN template_page_count INTEGER DEFAULT 1")
        qcols = {r["name"] for r in conn.execute("PRAGMA table_info(exam_question)")}
        if "page" not in qcols:
            conn.execute("ALTER TABLE exam_question ADD COLUMN page INTEGER DEFAULT 1")
        acols = {r["name"] for r in conn.execute("PRAGMA table_info(ai_config)")}
        if "image_side" not in acols:
            conn.execute("ALTER TABLE ai_config ADD COLUMN image_side INTEGER DEFAULT 1200")
        if "ai_concurrency" not in acols:
            conn.execute("ALTER TABLE ai_config ADD COLUMN ai_concurrency INTEGER DEFAULT 8")
        if "prompt_summary" not in acols:
            conn.execute("ALTER TABLE ai_config ADD COLUMN prompt_summary TEXT DEFAULT ''")
        if "prompt_student" not in acols:
            conn.execute("ALTER TABLE ai_config ADD COLUMN prompt_student TEXT DEFAULT ''")
        if "prompt_longterm" not in acols:
            conn.execute("ALTER TABLE ai_config ADD COLUMN prompt_longterm TEXT DEFAULT ''")
        conn.execute(
            "INSERT OR IGNORE INTO ai_config (id, enabled) VALUES (1, 0)"
        )
        # 清理旧版内置 Prompt（含旧版版面/坐标提示）；教师自己改写的文本不受影响。
        row = conn.execute(
            "SELECT prompt_blank, prompt_mark FROM ai_config WHERE id=1").fetchone()
        if row:
            blank, mark = (row["prompt_blank"] or ""), (row["prompt_mark"] or "")
            if any(k in blank for k in ("bbox", "0-1000", "题框", "坐标网格")):
                conn.execute("UPDATE ai_config SET prompt_blank='' WHERE id=1")
            if any(k in mark for k in ("bbox", "0-1000", "题框", "坐标网格", "蓝色题框")):
                conn.execute("UPDATE ai_config SET prompt_mark='' WHERE id=1")
        conn.commit()
        # 首次启动或 config.ini 被删除时，把数据库中的现有设置导出为可编辑配置。
        if not user_config.exists():
            row = conn.execute("SELECT * FROM ai_config WHERE id=1").fetchone()
            if row:
                user_config.save(dict(row))
        else:
            user_config.ensure_defaults()
    finally:
        conn.close()


def _rows(cur) -> List[dict]:
    return [dict(r) for r in cur.fetchall()]


# ---------------- 班级 ----------------
def list_classes() -> List[dict]:
    conn = get_conn()
    try:
        return _rows(conn.execute("SELECT * FROM class ORDER BY grade, name"))
    finally:
        conn.close()


def save_class(data: dict, class_id: Optional[int] = None) -> int:
    conn = get_conn()
    try:
        if class_id:
            conn.execute(
                "UPDATE class SET grade=?, name=?, remark=? WHERE id=?",
                (data.get("grade", ""), data.get("name", ""), data.get("remark", ""), class_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO class (grade, name, remark) VALUES (?,?,?)",
                (data.get("grade", ""), data.get("name", ""), data.get("remark", "")),
            )
            class_id = cur.lastrowid
        conn.commit()
        return class_id
    finally:
        conn.close()


def delete_class(class_id: int) -> None:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM class WHERE id=?", (class_id,))
        conn.commit()
    finally:
        conn.close()


def class_name(class_id) -> str:
    conn = get_conn()
    try:
        r = conn.execute("SELECT grade, name FROM class WHERE id=?", (class_id,)).fetchone()
        if not r:
            return "未分班"
        return f"{r['grade'] or ''}{r['name'] or ''}".strip() or "未分班"
    finally:
        conn.close()


# ---------------- 学生 ----------------
def list_students(class_id: Optional[int] = None, keyword: str = "") -> List[dict]:
    sql = "SELECT s.*, c.grade AS grade, c.name AS class_name FROM student s LEFT JOIN class c ON c.id=s.class_id WHERE 1=1"
    args = []
    if class_id:
        sql += " AND s.class_id=?"
        args.append(class_id)
    if keyword:
        sql += " AND (s.name LIKE ? OR s.sno LIKE ?)"
        args += [f"%{keyword}%", f"%{keyword}%"]
    sql += " ORDER BY s.sno, s.name"
    conn = get_conn()
    try:
        return _rows(conn.execute(sql, args))
    finally:
        conn.close()


def save_student(data: dict, student_id: Optional[int] = None) -> int:
    conn = get_conn()
    try:
        if student_id:
            conn.execute(
                "UPDATE student SET sno=?, name=?, class_id=?, active=? WHERE id=?",
                (data.get("sno", ""), data.get("name", ""), data.get("class_id"), data.get("active", 1), student_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO student (sno, name, class_id, active) VALUES (?,?,?,?)",
                (data.get("sno", ""), data.get("name", ""), data.get("class_id"), data.get("active", 1)),
            )
            student_id = cur.lastrowid
        conn.commit()
        return student_id
    finally:
        conn.close()


def delete_student(student_id: int) -> None:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM student WHERE id=?", (student_id,))
        conn.commit()
    finally:
        conn.close()


def student_map() -> dict:
    conn = get_conn()
    try:
        return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM student")}
    finally:
        conn.close()


# ---------------- 考试 ----------------
def list_exams(class_id: Optional[int] = None) -> List[dict]:
    sql = """SELECT e.*, c.grade AS grade, c.name AS class_name,
             (SELECT COUNT(*) FROM exam_question q WHERE q.exam_id=e.id) AS q_count,
             (SELECT COUNT(*) FROM image_archive i WHERE i.exam_id=e.id) AS img_count
             FROM exam e LEFT JOIN class c ON c.id=e.class_id"""
    args = []
    if class_id:
        sql += " WHERE e.class_id=?"
        args.append(class_id)
    sql += " ORDER BY e.exam_date DESC, e.id DESC"
    conn = get_conn()
    try:
        return _rows(conn.execute(sql, args))
    finally:
        conn.close()


def get_exam(exam_id: int) -> Optional[dict]:
    conn = get_conn()
    try:
        r = conn.execute(
            """SELECT e.*, c.grade AS grade, c.name AS class_name FROM exam e
               LEFT JOIN class c ON c.id=e.class_id WHERE e.id=?""", (exam_id,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def save_exam(data: dict, exam_id: Optional[int] = None) -> int:
    conn = get_conn()
    try:
        if exam_id:
            old = conn.execute("SELECT * FROM exam WHERE id=?", (exam_id,)).fetchone()
            old = dict(old) if old else {}
            tpl = data.get("template_path", old.get("template_path", ""))
            tpl_n = data.get("template_page_count", old.get("template_page_count", 1) or 1)
            conn.execute(
                "UPDATE exam SET name=?, subject=?, exam_date=?, class_id=?, remark=?, "
                "template_path=?, template_page_count=? WHERE id=?",
                (data["name"], data.get("subject", ""), data.get("exam_date", ""), data.get("class_id"),
                 data.get("remark", ""), tpl, int(tpl_n or 1), exam_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO exam (name, subject, exam_date, class_id, remark, template_path, "
                "template_page_count, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (data["name"], data.get("subject", ""), data.get("exam_date", ""), data.get("class_id"),
                 data.get("remark", ""), data.get("template_path", ""),
                 int(data.get("template_page_count", 1) or 1), now()),
            )
            exam_id = cur.lastrowid
        conn.commit()
        return exam_id
    finally:
        conn.close()


def delete_exam(exam_id: int) -> None:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM student_score WHERE exam_id=?", (exam_id,))
        conn.execute("DELETE FROM exam_question WHERE exam_id=?", (exam_id,))
        conn.execute("DELETE FROM image_archive WHERE exam_id=?", (exam_id,))
        conn.execute("DELETE FROM report WHERE exam_id=?", (exam_id,))
        conn.execute("DELETE FROM sheet_status WHERE exam_id=?", (exam_id,))
        conn.execute("DELETE FROM exam WHERE id=?", (exam_id,))
        conn.commit()
    finally:
        conn.close()


# ---------------- 题目 ----------------
def list_questions(exam_id: int) -> List[dict]:
    conn = get_conn()
    try:
        return _rows(conn.execute(
            "SELECT * FROM exam_question WHERE exam_id=? ORDER BY sort_order, id", (exam_id,)))
    finally:
        conn.close()


def save_questions(exam_id: int, questions: List[dict]) -> None:
    """整体重写题模板；题号不变时保留已有得分记录的关联。"""
    conn = get_conn()
    try:
        old = {r["id"]: dict(r) for r in conn.execute(
            "SELECT * FROM exam_question WHERE exam_id=?", (exam_id,))}
        old_by_qno = {}
        for r in old.values():
            old_by_qno.setdefault(str(r["qno"]), r["id"])
        conn.execute("DELETE FROM exam_question WHERE exam_id=?", (exam_id,))
        for i, q in enumerate(questions):
            # 重新识别空白卷时前端行不带 id，用题号找回旧记录，避免误删该题历史得分
            keep_id = q.get("id") if q.get("id") in old else old_by_qno.get(str(q.get("qno", "")))
            conn.execute(
                """INSERT INTO exam_question (id, exam_id, qno, score, knowledge, question_text, page, sort_order)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (keep_id, exam_id, str(q.get("qno", "")), float(q.get("score", 0) or 0),
                 q.get("knowledge", ""), q.get("question_text", ""),
                 int(q.get("page", 1) or 1), i),
            )
        # 清理已不存在题目的历史得分，避免脏数据进入统计
        conn.execute(
            """DELETE FROM student_score WHERE exam_id=?
               AND question_id NOT IN (SELECT id FROM exam_question WHERE exam_id=?)""",
            (exam_id, exam_id))
        conn.commit()
    finally:
        conn.close()


# ---------------- 得分明细 ----------------
def ensure_student_sheet(exam_id: int, student_id: int) -> None:
    """为某学生建立全套题目记录，默认全对，等待识别或手动修改。"""
    conn = get_conn()
    try:
        qs = _rows(conn.execute(
            "SELECT id, score, knowledge FROM exam_question WHERE exam_id=? ORDER BY sort_order, id", (exam_id,)))
        for q in qs:
            conn.execute(
                """INSERT OR IGNORE INTO student_score
                   (exam_id, student_id, question_id, obtain_score, deduct_score, mark_type,
                    error_reason, knowledge, source)
                   VALUES (?,?,?,?,0,'none','',?,'manual')""",
                (exam_id, student_id, q["id"], float(q["score"] or 0), q["knowledge"] or ""),
            )
        conn.commit()
    finally:
        conn.close()


def get_scores(exam_id: int, student_id: int) -> List[dict]:
    conn = get_conn()
    try:
        return _rows(conn.execute(
            """SELECT s.*, q.qno, q.score AS full_score, q.question_text, q.sort_order
               FROM student_score s JOIN exam_question q ON q.id=s.question_id
               WHERE s.exam_id=? AND s.student_id=? ORDER BY q.sort_order, q.id""",
            (exam_id, student_id)))
    finally:
        conn.close()


def update_score(exam_id: int, student_id: int, question_id: int, **kw) -> None:
    fields = ["obtain_score", "deduct_score", "mark_type", "error_reason", "knowledge",
              "source", "ai_raw", "is_edited"]
    sets, args = [], []
    for f in fields:
        if f in kw:
            sets.append(f"{f}=?")
            args.append(kw[f])
    if not sets:
        return
    args += [exam_id, student_id, question_id]
    conn = get_conn()
    try:
        conn.execute(
            f"UPDATE student_score SET {', '.join(sets)} WHERE exam_id=? AND student_id=? AND question_id=?",
            args)
        conn.commit()
    finally:
        conn.close()


def _reset_reviewed_conn(conn, exam_id: int, student_id: int) -> None:
    conn.execute(
        "UPDATE sheet_status SET reviewed=0, updated_at=? WHERE exam_id=? AND student_id=?",
        (now(), exam_id, student_id))


def _delete_page_scores_conn(conn, exam_id: int, student_id: int, page: int) -> int:
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM exam_question WHERE exam_id=? AND page=?",
        (exam_id, int(page or 1))).fetchall()]
    if not ids:
        _reset_reviewed_conn(conn, exam_id, student_id)
        return 0
    placeholders = ",".join("?" for _ in ids)
    cur = conn.execute(
        f"DELETE FROM student_score WHERE exam_id=? AND student_id=? "
        f"AND question_id IN ({placeholders})",
        [exam_id, student_id] + ids)
    _reset_reviewed_conn(conn, exam_id, student_id)
    return int(cur.rowcount or 0)


def delete_page_scores(exam_id: int, student_id: int, page: int) -> int:
    """删除该生某一页的全部评分结果，保留图像与题目模板。"""
    conn = get_conn()
    try:
        n = _delete_page_scores_conn(conn, exam_id, student_id, page)
        conn.commit()
        return n
    finally:
        conn.close()


def delete_student_scores(exam_id: int, student_id: int) -> int:
    """删除该生在该场考试全部页的评分结果，并把复核状态重置为未复核。"""
    conn = get_conn()
    try:
        cur = conn.execute(
            "DELETE FROM student_score WHERE exam_id=? AND student_id=?",
            (exam_id, student_id))
        n = int(cur.rowcount or 0)
        _reset_reviewed_conn(conn, exam_id, student_id)
        conn.commit()
        return n
    finally:
        conn.close()


def all_scores(exam_id: int) -> List[dict]:
    conn = get_conn()
    try:
        return _rows(conn.execute(
            """SELECT s.*, q.qno, q.score AS full_score, q.knowledge AS q_knowledge, q.question_text,
                      st.name, st.sno, st.class_id
               FROM student_score s
               JOIN exam_question q ON q.id=s.question_id
               JOIN student st ON st.id=s.student_id
               WHERE s.exam_id=?
               ORDER BY st.sno, st.name, q.sort_order""", (exam_id,)))
    finally:
        conn.close()


# ---------------- 图像归档 ----------------
def add_image(exam_id: int, student_id: int, path: str, page_no: int = 1, thumb_path: str = "") -> int:
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO image_archive (exam_id, student_id, path, page_no, thumb_path, created_at) VALUES (?,?,?,?,?,?)",
            (exam_id, student_id, path, page_no, thumb_path, now()))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def list_images(exam_id: int, student_id: Optional[int] = None) -> List[dict]:
    sql = "SELECT * FROM image_archive WHERE exam_id=?"
    args = [exam_id]
    if student_id:
        sql += " AND student_id=?"
        args.append(student_id)
    sql += " ORDER BY page_no, id"
    conn = get_conn()
    try:
        return _rows(conn.execute(sql, args))
    finally:
        conn.close()


def delete_image(image_id: int) -> None:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT exam_id, student_id, page_no FROM image_archive WHERE id=?",
            (image_id,)).fetchone()
        if not row:
            return
        exam_id, student_id, page_no = row["exam_id"], row["student_id"], int(row["page_no"] or 1)
        conn.execute("DELETE FROM image_archive WHERE id=?", (image_id,))
        remain = conn.execute(
            "SELECT COUNT(*) FROM image_archive WHERE exam_id=? AND student_id=? AND page_no=?",
            (exam_id, student_id, page_no)).fetchone()[0]
        if remain:
            _reset_reviewed_conn(conn, exam_id, student_id)
        else:
            _delete_page_scores_conn(conn, exam_id, student_id, page_no)
        conn.commit()
    finally:
        conn.close()


def transfer_image(image_id: int, student_id: int, page_no: int,
                   path: str, thumb_path: str = "") -> None:
    """把一页答卷转到另一名学生（拍错学生后的快捷纠正）。"""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT exam_id, student_id, page_no FROM image_archive WHERE id=?",
            (image_id,)).fetchone()
        if not row:
            return
        exam_id, old_sid, old_page = row["exam_id"], row["student_id"], int(row["page_no"] or 1)
        conn.execute(
            "UPDATE image_archive SET student_id=?, page_no=?, path=?, thumb_path=? WHERE id=?",
            (student_id, page_no, path, thumb_path, image_id))
        remain = conn.execute(
            "SELECT COUNT(*) FROM image_archive WHERE exam_id=? AND student_id=? AND page_no=?",
            (exam_id, old_sid, old_page)).fetchone()[0]
        if remain:
            _reset_reviewed_conn(conn, exam_id, old_sid)
        else:
            _delete_page_scores_conn(conn, exam_id, old_sid, old_page)
        _reset_reviewed_conn(conn, exam_id, student_id)
        conn.commit()
    finally:
        conn.close()


# ---------------- 复核状态 ----------------
def set_reviewed(exam_id: int, student_id: int, reviewed: int = 1) -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO sheet_status (exam_id, student_id, reviewed, updated_at) VALUES (?,?,?,?)",
            (exam_id, student_id, reviewed, now()))
        conn.commit()
    finally:
        conn.close()


def is_reviewed(exam_id: int, student_id: int) -> bool:
    conn = get_conn()
    try:
        r = conn.execute(
            "SELECT reviewed FROM sheet_status WHERE exam_id=? AND student_id=?",
            (exam_id, student_id)).fetchone()
        return bool(r and r["reviewed"])
    finally:
        conn.close()


def reviewed_map(exam_id: int) -> dict:
    conn = get_conn()
    try:
        return {r["student_id"]: r["reviewed"] for r in conn.execute(
            "SELECT student_id, reviewed FROM sheet_status WHERE exam_id=?", (exam_id,))}
    finally:
        conn.close()


# ---------------- AI 配置 ----------------
def get_ai_config() -> dict:
    cfg = user_config.load()
    if cfg is not None:
        return cfg
    # 配置文件不存在或格式损坏时，回落到数据库并立即补回配置文件。
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM ai_config WHERE id=1").fetchone()
        cfg = user_config.normalize(dict(r) if r else {})
    finally:
        conn.close()
    try:
        user_config.save(cfg)
    except Exception:
        pass
    return cfg


def save_ai_config(data: dict) -> None:
    cfg = user_config.normalize(data)
    try:
        user_config.save(cfg)
    except Exception:
        pass
    conn = get_conn()
    try:
        conn.execute(
            """UPDATE ai_config SET api_base=?, api_key=?, model=?, temperature=?, enabled=?,
               sensitivity=?, prompt_blank=?, prompt_mark=?, prompt_summary=?, prompt_student=?,
               prompt_longterm=?, image_side=?, ai_concurrency=? WHERE id=1""",
            (cfg["api_base"], cfg["api_key"], cfg["model"], cfg["temperature"], cfg["enabled"],
             cfg["sensitivity"], cfg["prompt_blank"], cfg["prompt_mark"],
             cfg["prompt_summary"], cfg["prompt_student"], cfg["prompt_longterm"],
             cfg["image_side"], cfg["ai_concurrency"]))
        conn.commit()
    finally:
        conn.close()


def cache_get(key: str):
    conn = get_conn()
    try:
        r = conn.execute("SELECT result FROM ai_cache WHERE key=?", (key,)).fetchone()
        return json.loads(r["result"]) if r else None
    except Exception:
        return None
    finally:
        conn.close()


def cache_put(key: str, kind: str, result) -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO ai_cache (key, kind, result, created_at) VALUES (?,?,?,?)",
            (key, kind, json.dumps(result, ensure_ascii=False), now()))
        conn.commit()
    finally:
        conn.close()


def cache_clear() -> int:
    conn = get_conn()
    try:
        n = conn.execute("SELECT COUNT(*) AS n FROM ai_cache").fetchone()["n"]
        conn.execute("DELETE FROM ai_cache")
        conn.commit()
        return n
    finally:
        conn.close()


# ---------------- 报告 ----------------
def save_report(exam_id, scope: str, target_id, content: str) -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO report (exam_id, scope, target_id, content, created_at) VALUES (?,?,?,?,?)",
            (exam_id, scope, target_id, content, now()))
        conn.commit()
    finally:
        conn.close()


def list_reports(exam_id=None) -> List[dict]:
    conn = get_conn()
    try:
        if exam_id:
            return _rows(conn.execute(
                "SELECT * FROM report WHERE exam_id=? ORDER BY id DESC", (exam_id,)))
        return _rows(conn.execute("SELECT * FROM report ORDER BY id DESC"))
    finally:
        conn.close()


def delete_report(report_id: int) -> None:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM report WHERE id=?", (report_id,))
        conn.commit()
    finally:
        conn.close()
