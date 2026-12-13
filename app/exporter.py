# -*- coding: utf-8 -*-
"""导出：Excel 明细、学情 PDF 报告、错题清单。全部本地生成。"""
import re
import textwrap
from pathlib import Path
from typing import List

import pandas as pd
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure

from . import charts, db, stats
from .config import EXPORT_DIR


def _safe_name(text: str) -> str:
    for ch in '\\/:*?"<>|':
        text = text.replace(ch, "_")
    return text.strip() or "未命名"


def _plain_question(text: str) -> str:
    """把题库里的 LaTeX 简写转成可读文本，避免 PDF/Excel 里出现反斜杠命令。"""
    text = str(text or "").replace("\n", " ")
    text = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"\1/\2", text)
    for old, new in (("\\times", "×"), ("\\div", "÷"), ("\\bigcirc", "○"),
                     ("\\le", "≤"), ("\\ge", "≥"), ("\\neq", "≠"),
                     ("\\cdot", "·"), ("\\left", ""), ("\\right", "")):
        text = text.replace(old, new)
    text = text.replace("$", "").replace("\\", "")
    return re.sub(r"\s+", " ", text).strip()


# ---------------- Excel ----------------
def export_exam_excel(exam_id: int, summary: dict, path=None) -> str:
    exam = summary["exam"]
    name = exam.get("name", "考试")
    path = Path(path) if path else EXPORT_DIR / f"{_safe_name(name)}_成绩明细.xlsx"
    questions = db.list_questions(exam_id)
    rows = db.all_scores(exam_id)

    # 明细矩阵：学生 × 题目
    mat = {}
    for r in rows:
        d = mat.setdefault(r["student_id"], {"学号": r["sno"], "姓名": r["name"]})
        d[f"第{r['qno']}题"] = r["obtain_score"]
        d["_total"] = d.get("_total", 0) + float(r["obtain_score"] or 0)
        d["_deduct"] = d.get("_deduct", 0) + stats.effective_deduct(r)
    total_full = sum(float(q["score"] or 0) for q in questions)
    detail = []
    rank_list = sorted(mat.items(), key=lambda kv: -kv[1]["_total"])
    rank_map = {sid: i + 1 for i, (sid, _) in enumerate(rank_list)}
    for sid, d in mat.items():
        row = {"学号": d["学号"], "姓名": d["姓名"]}
        for q in questions:
            row[f"第{q['qno']}题({q['score']:g}分)"] = d.get(f"第{q['qno']}题", 0)
        row["总分"] = d["_total"]
        row["扣分合计"] = d["_deduct"]
        row["得分率(%)"] = round(d["_total"] / total_full * 100, 1) if total_full else 0
        row["班级名次"] = rank_map.get(sid, "")
        detail.append(row)
    detail_df = pd.DataFrame(detail)

    # 成绩明细工作簿只保留一个工作表：班级统计、题目统计、知识点、错题清单、
    # 班级错题本各自通过单独的导出入口生成，避免同一份数据在两个文件里重复。
    _write_sheet(path, detail_df, "成绩明细")
    return str(path)


def _autofit_columns(writer):
    """按内容粗略自适应列宽，保证导出的表打开就能读。"""
    for sheet in writer.book.worksheets:
        sheet.freeze_panes = "A2"
        for col in sheet.columns:
            width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
            sheet.column_dimensions[col[0].column_letter].width = min(max(width * 1.6, 9), 40)


def _write_sheet(path, df, sheet_name: str):
    """一个工作簿只写一个统计表；其余统计表由各自的导出入口单独生成。"""
    with pd.ExcelWriter(path, engine="openpyxl", mode="w") as writer:
        df.to_excel(writer, sheet_name=sheet_name, index=False)
        _autofit_columns(writer)
    # 防止旧文件或模板残留多张表：写完后只保留本次指定的工作表。
    from openpyxl import load_workbook
    wb = load_workbook(path)
    for name in list(wb.sheetnames):
        if name != sheet_name:
            del wb[name]
    wb.active = wb.sheetnames.index(sheet_name)
    wb.save(path)
    wb.close()


def _question_df(summary: dict):
    return pd.DataFrame([{
        "题号": q["qno"], "分值": q["full"], "平均得分": round(q["avg"], 2),
        "正确率(%)": round(q["correct_rate"], 1), "失分人数": q["wrong_n"],
        "知识点": q["knowledge"], "高频错因": q["top_reason"], "原题": q["question_text"],
    } for q in summary["questions"]])


def _knowledge_df(summary: dict):
    return pd.DataFrame([{
        "知识点": k["knowledge"], "总分值": k["full"], "实得分": k["obtain"],
        "失分率(%)": round(k["loss_rate"], 1), "涉及题号": k["qnos"],
    } for k in summary["knowledge"]])


def _class_df(summary: dict):
    return pd.DataFrame([{
        "参加人数": summary["student_count"], "卷面总分": summary["total_full"],
        "平均分": round(summary["avg"], 2), "最高分": summary["max"], "最低分": summary["min"],
        "标准差": round(summary["std"], 2), "及格人数": summary["pass_n"],
        "及格率(%)": round(summary["pass_rate"], 1), "优秀人数": summary["good_n"],
        "优秀率(%)": round(summary["good_rate"], 1),
    }])


def export_class_excel(exam_id: int, summary: dict, path=None) -> str:
    path = Path(path) if path else EXPORT_DIR / f"{_safe_name(summary['exam'].get('name', '考试'))}_班级统计.xlsx"
    _write_sheet(path, _class_df(summary), "班级统计")
    return str(path)


def export_question_excel(exam_id: int, summary: dict, path=None) -> str:
    path = Path(path) if path else EXPORT_DIR / f"{_safe_name(summary['exam'].get('name', '考试'))}_题目统计.xlsx"
    _write_sheet(path, _question_df(summary), "题目统计")
    return str(path)


def export_knowledge_excel(exam_id: int, summary: dict, path=None) -> str:
    path = Path(path) if path else EXPORT_DIR / f"{_safe_name(summary['exam'].get('name', '考试'))}_知识点统计.xlsx"
    _write_sheet(path, _knowledge_df(summary), "知识点")
    return str(path)


def export_wrong_list(exam_id: int, summary: dict, path=None) -> str:
    exam = summary["exam"]
    path = Path(path) if path else EXPORT_DIR / f"{_safe_name(exam.get('name', '考试'))}_错题清单.xlsx"
    w = summary["wrong_list"]
    df = pd.DataFrame(w)
    if df.empty:
        df = pd.DataFrame([{"提示": "本场考试暂无失分记录"}])
    else:
        df.columns = ["姓名", "学号", "题号", "扣分", "得分", "批阅符号", "错因", "知识点", "原题"]
        df["原题"] = df["原题"].map(_plain_question)
    _write_sheet(path, df, "错题清单")
    return str(path)


def export_wrong_book(exam_id: int, summary: dict, path=None) -> str:
    """导出班级错题本：按题统计全错、部分出错人数。"""
    exam = summary["exam"]
    path = Path(path) if path else EXPORT_DIR / f"{_safe_name(exam.get('name', '考试'))}_班级错题本.xlsx"
    rows = summary.get("wrong_book") or []
    df = pd.DataFrame([{
        "题号": w["qno"], "错题原题": w["question_text"], "知识点": w["knowledge"],
        "出错人数": w["wrong_n"], "全错人数": w["all_wrong"], "部分出错人数": w["partial"],
    } for w in rows])
    if df.empty:
        df = pd.DataFrame(columns=["题号", "错题原题", "知识点", "出错人数", "全错人数", "部分出错人数"])
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="班级错题本", index=False)
        sheet = writer.book["班级错题本"]
        sheet.freeze_panes = "A2"
        widths = {"A": 10, "B": 62, "C": 20, "D": 12, "E": 12, "F": 14}
        for col, width in widths.items():
            sheet.column_dimensions[col].width = width
        for row in sheet.iter_rows(min_row=2):
            sheet.row_dimensions[row[0].row].height = 42
            for cell in row:
                cell.alignment = cell.alignment.copy(wrapText=True, vertical="center")
    return str(path)


# ---------------- PDF ----------------
A4 = (8.27, 11.69)


def _new_page():
    fig = Figure(figsize=A4, dpi=120, facecolor="white")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.axis("off")
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    return fig, ax


def _wrap(text: str, width: int = 46) -> List[str]:
    out = []
    for para in str(text).split("\n"):
        if not para.strip():
            out.append("")
            continue
        out.extend(textwrap.wrap(para, width=width, break_long_words=True) or [""])
    return out


def _title(ax, main: str, sub: str = ""):
    ax.text(50, 95, main, ha="center", va="top", fontsize=17, fontweight="bold", color="#1e293b")
    if sub:
        ax.text(50, 90.5, sub, ha="center", va="top", fontsize=10, color="#64748b")
    ax.plot([8, 92], [89, 89], color="#cbd5e1", linewidth=1)


def _paragraph(ax, y: float, text: str, size: int = 10, width: int = 44, color="#1e293b"):
    for line in _wrap(text, width):
        if y < 6:
            return y
        ax.text(8, y, line, ha="left", va="top", fontsize=size, color=color)
        y -= 2.05 if size >= 10 else 1.8
    return y


def _table_page(pdf: PdfPages, title: str, headers: List[str], rows: List[List[str]],
                col_widths: List[float], sub: str = "", font_size: float = 8.5):
    fig, ax = _new_page()
    _title(ax, title, sub)
    left, right = 6, 94
    total = sum(col_widths)
    widths = [(w / total) * (right - left) for w in col_widths]
    y = 85

    def draw_header(yy: float) -> float:
        ax.add_patch(plt_rect(left, yy - 3.2, right - left, 3.6, "#eef2ff"))
        x = left
        for i, h in enumerate(headers):
            ax.text(x + 0.6, yy - 1.4, h, fontsize=font_size, color="#1e3a8a", va="center")
            x += widths[i]
        return yy - 4.2

    y = draw_header(y)
    for ri, row in enumerate(rows):
        # 按列宽估算每行可容纳的字符数，题干等长文本自动换行，避免压到下一列。
        wrapped = []
        max_lines = 1
        for i, cell in enumerate(row):
            text = str(cell)
            per_line = max(4, int(widths[i] / (font_size * 0.165)))
            if len(text) <= per_line + 2:
                lines = [text]
            else:
                lines = textwrap.wrap(text, width=per_line, break_long_words=True) or [""]
            wrapped.append("\n".join(lines))
            max_lines = max(max_lines, len(lines))
        row_h = max(3.1, 2.05 * max_lines + 0.7)
        if y - row_h < 6:
            pdf.savefig(fig)
            fig, ax = _new_page()
            _title(ax, title, sub)
            y = draw_header(85)
        if ri % 2 == 1:
            ax.add_patch(plt_rect(left, y - row_h + 0.3, right - left, row_h, "#f8fafc"))
        x = left
        for i, cell in enumerate(wrapped):
            ax.text(x + 0.6, y - 0.9, cell, fontsize=font_size, color="#0f172a",
                    va="top", linespacing=1.35)
            x += widths[i]
        y -= row_h
    pdf.savefig(fig)
    return fig


def plt_rect(x, y, w, h, color, alpha=0.9):
    from matplotlib.patches import Rectangle
    return Rectangle((x, y), w, h, facecolor=color, edgecolor="none", alpha=alpha)


def _plain_ai_text(text: str) -> str:
    """去掉 AI 输出里常见的 markdown 记号，避免 PDF 里出现 ** 和 ###。"""
    t = str(text or "").strip()
    if not t:
        return ""
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)
    for token in ("**", "__", "`"):
        t = t.replace(token, "")
    return t


def _flow_text(pdf, fig, ax, text: str, y: float, title: str, sub: str,
               size: int = 10, width: int = 44, gap: float = 2.05):
    """逐行排版正文；一页放满就自动续页。长文本不再被截断。"""
    for line in _wrap(text, width):
        if y - gap < 12:
            pdf.savefig(fig)
            fig, ax = _new_page()
            _title(ax, title, sub)
            y = 86
        if line:
            ax.text(8, y, line, ha="left", va="top", fontsize=size, color="#1e293b")
        y -= gap
    return fig, ax, y


def export_exam_pdf(exam_id: int, summary: dict, analysis_text: str, path=None) -> str:
    exam = summary["exam"]
    cls = summary["exam"].get("class_name") or summary["exam"].get("grade") or ""
    path = Path(path) if path else EXPORT_DIR / f"{_safe_name(exam.get('name', '考试'))}_学情分析报告.pdf"
    title = f"{exam.get('name', '考试')} 学情分析报告"
    sub = f"班级：{cls or '—'}    科目：{exam.get('subject') or '—'}    考试日期：{exam.get('exam_date') or '—'}"
    analysis = _plain_ai_text(analysis_text) or "（未生成文字分析）"
    figs = {
        "dist": charts.fig_score_distribution(summary),
        "q": charts.fig_question_rate(summary),
        "k": charts.fig_knowledge_loss(summary),
        "pie": charts.fig_pass_pie(summary),
    }

    with PdfPages(path) as pdf:
        # 第 1 页：概览 + 文字分析
        fig, ax = _new_page()
        _title(ax, title, sub)
        y = 84
        ax.text(8, y, "一、总体情况", fontsize=12, fontweight="bold", color="#1e3a8a")
        y -= 4
        kpi = [
            ("参加人数", f"{summary['student_count']} 人"),
            ("卷面总分", f"{summary['total_full']:g} 分"),
            ("平均分", f"{summary['avg']:.1f} 分"),
            ("最高 / 最低", f"{summary['max']:g} / {summary['min']:g} 分"),
            ("及格率", f"{summary['pass_rate']:.1f}%（{summary['pass_n']} 人）"),
            ("优秀率", f"{summary['good_rate']:.1f}%（{summary['good_n']} 人）"),
            ("标准差", f"{summary['std']:.2f}"),
            ("待评分答卷", f"{summary['pending_count']} 份"),
        ]
        for i, (k, v) in enumerate(kpi):
            col = i % 2
            row = i // 2
            x = 9 + col * 44
            yy = y - row * 4.2
            ax.text(x, yy, f"{k}", fontsize=9.5, color="#64748b")
            ax.text(x + 20, yy, v, fontsize=10, color="#0f172a")
        y -= 4 * 4.2 + 2
        ax.text(8, y, "二、学情分析", fontsize=12, fontweight="bold", color="#1e3a8a")
        y -= 4
        fig, ax, y = _flow_text(pdf, fig, ax, analysis, y, title, sub)
        pdf.savefig(fig)

        # 第 2 页：图表页
        fig = Figure(figsize=A4, dpi=120, facecolor="white")
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.set_xlim(0, 100)
        ax.set_ylim(0, 100)
        _title(ax, title, sub)
        ax.text(8, 84, "三、图表", fontsize=12, fontweight="bold", color="#1e3a8a")
        for key, pos in (("dist", [0.08, 0.64, 0.84, 0.22]),
                         ("q", [0.08, 0.42, 0.84, 0.21]),
                         ("k", [0.08, 0.20, 0.84, 0.21]),
                         ("pie", [0.28, 0.01, 0.44, 0.17])):
            img = _fig_to_image(figs[key])
            sub_ax = fig.add_axes(pos)
            sub_ax.axis("off")
            sub_ax.imshow(img)
        pdf.savefig(fig)

        # 只保留“总体情况、学情分析、图表”三部分，明细类表格改由 Excel 单独导出
    return str(path)


def _fig_to_image(fig):
    from io import BytesIO
    import matplotlib.image as mpimg
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    buf.seek(0)
    return mpimg.imread(buf)


def export_longterm_pdf(exam_ids: List[int], longterm: dict, analysis_text: str, path=None) -> str:
    if not exam_ids:
        raise ValueError("请先选择考试场次")
    path = Path(path) if path else EXPORT_DIR / "学期学年学情汇总报告.pdf"
    names = "、".join(e["name"] for e in longterm["exams"])
    with PdfPages(path) as pdf:
        fig, ax = _new_page()
        _title(ax, "学期 / 学年学情汇总报告", f"覆盖 {len(exam_ids)} 场考试：{names[:60]}")
        y = 84
        ax.text(8, y, "一、总体趋势", fontsize=12, fontweight="bold", color="#1e3a8a")
        y -= 4
        for c in longterm["class_avg"]:
            ax.text(10, y, f"{c['date'] or '—'}  {c['exam_name']}：平均 {c['avg']:g} 分，"
                           f"得分率 {c['rate']:.1f}%，及格率 {c['pass_rate']:.1f}%",
                    fontsize=9.5, color="#0f172a")
            y -= 3.4
        y -= 2
        ax.text(8, y, "二、汇总分析", fontsize=12, fontweight="bold", color="#1e3a8a")
        y -= 4
        y = _paragraph(ax, y, analysis_text or "（未生成文字分析）", 10, 44)
        y -= 2
        ax.text(8, y, "三、班级平均得分率曲线", fontsize=12, fontweight="bold", color="#1e3a8a")
        img = _fig_to_image(charts.fig_class_trend(longterm))
        axi = fig.add_axes([0.08, 0.08, 0.86, 0.22])
        axi.axis("off")
        axi.imshow(img)
        pdf.savefig(fig)

        headers = ["知识点", "覆盖场次", "失分率", "是否顽固失分"]
        rows = [[k["knowledge"], f"{k['exam_count']} 场", f"{k['loss_rate']:.0f}%",
                 "是" if (k["exam_count"] >= 2 and k["loss_rate"] >= 20) else "—"]
                for k in longterm["knowledge"][:30]]
        _table_page(pdf, "跨考试知识点累积", headers, rows, [3.4, 1.0, 1.0, 1.2])

        headers = ["学号", "姓名", "均得分率", "累计失分题次", "历次得分率"]
        rows = []
        for s in longterm["students"]:
            pts = " → ".join(f"{p['rate']:.0f}%" for p in s["points"])
            rows.append([s["sno"], s["name"], f"{s['avg_rate']:.0f}%", str(s["wrong"]), pts])
        _table_page(pdf, "学生长期成绩追踪", headers, rows, [1.0, 1.2, 1.0, 1.2, 4.2])
    return str(path)


def open_dir(path: str) -> None:
    import subprocess
    subprocess.Popen(["explorer", str(Path(path))])
