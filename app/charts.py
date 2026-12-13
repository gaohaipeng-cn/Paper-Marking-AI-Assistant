# -*- coding: utf-8 -*-
"""本地图表：Matplotlib 直接出图，不联网、不调用 AI。"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.figure import Figure

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "SimSun", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

COLORS = ["#2f6fed", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#06b6d4", "#84cc16", "#f472b6"]


def _blank(msg: str) -> Figure:
    fig = Figure(figsize=(6, 3.2), dpi=110, facecolor="white")
    ax = fig.add_subplot(111)
    ax.axis("off")
    ax.text(0.5, 0.5, msg, ha="center", va="center", fontsize=13, color="#64748b")
    return fig


def _style(ax, title: str, xlabel: str = "", ylabel: str = "", show_title: bool = True):
    if show_title:
        ax.set_title(title, fontsize=13, color="#1e293b", pad=12)
    if xlabel:
        ax.set_xlabel(xlabel, fontsize=10, color="#475569")
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=10, color="#475569")
    ax.tick_params(labelsize=9, colors="#475569")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.grid(axis="y", color="#e2e8f0", linewidth=0.8)
    ax.set_axisbelow(True)


def fig_score_distribution(summary: dict, show_title: bool = True) -> Figure:
    if not summary.get("students"):
        return _blank("暂无成绩数据")
    fig = Figure(figsize=(6, 3.2), dpi=110, facecolor="white")
    ax = fig.add_subplot(111)
    labels = [d["label"] for d in summary["distribution"]]
    counts = [d["count"] for d in summary["distribution"]]
    bars = ax.bar(labels, counts, color=COLORS[:len(labels)], width=0.62)
    for b, c in zip(bars, counts):
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.2, str(c),
                ha="center", fontsize=10, color="#1e293b")
    _style(ax, "班级分数段分布", "得分率区间", "人数", show_title)
    ax.set_ylim(0, max(counts + [1]) * 1.18)
    fig.tight_layout()
    return fig


def fig_question_rate(summary: dict, show_title: bool = True) -> Figure:
    qs = summary.get("questions") or []
    if not qs:
        return _blank("暂无题目数据")
    fig = Figure(figsize=(6.4, 3.2), dpi=110, facecolor="white")
    ax = fig.add_subplot(111)
    labels = [str(q["qno"]) for q in qs]
    rates = [q["correct_rate"] for q in qs]
    ax.plot(labels, rates, marker="o", color="#2f6fed", linewidth=1.6, markersize=4)
    ax.axhline(80, color="#ef4444", linestyle="--", linewidth=0.9, alpha=0.7)
    ax.text(len(labels) - 0.5, 81.5, "80% 参考线", ha="right", fontsize=8, color="#ef4444")
    _style(ax, "各题正确率", "题号", "正确率（%）", show_title)
    ax.set_ylim(0, 105)
    if len(labels) > 12:
        step = max(1, len(labels) // 12)
        ax.set_xticks(range(0, len(labels), step))
        ax.set_xticklabels(labels[::step], rotation=0)
    fig.tight_layout()
    return fig


def fig_knowledge_loss(summary: dict, show_title: bool = True) -> Figure:
    ks = [k for k in (summary.get("knowledge") or []) if k["full"] > 0][:8]
    if not ks:
        return _blank("暂无知识点数据")
    fig = Figure(figsize=(6.4, 3.4), dpi=110, facecolor="white")
    ax = fig.add_subplot(111)
    names = [k["knowledge"] if len(k["knowledge"]) <= 10 else k["knowledge"][:9] + "…" for k in ks]
    losses = [k["loss_rate"] for k in ks]
    ax.barh(names[::-1], losses[::-1], color="#ef4444", height=0.55, alpha=0.85)
    for i, v in enumerate(losses[::-1]):
        ax.text(v + 0.8, i, f"{v:.0f}%", va="center", fontsize=9, color="#1e293b")
    _style(ax, "知识点失分率排行（前 8 项）", "失分率（%）", show_title)
    ax.set_xlim(0, max(losses + [10]) * 1.25)
    fig.tight_layout()
    return fig


def fig_pass_pie(summary: dict, show_title: bool = True) -> Figure:
    if not summary.get("students"):
        return _blank("暂无成绩数据")
    fig = Figure(figsize=(4.2, 3.4), dpi=110, facecolor="white")
    ax = fig.add_subplot(111)
    n = summary["student_count"]
    passing, failing = summary["pass_n"], n - summary["pass_n"]
    ax.pie([passing, failing], labels=[f"及格 {passing} 人", f"未及格 {failing} 人"],
           colors=["#10b981", "#ef4444"], startangle=90, counterclock=False,
           labeldistance=1.12, textprops={"fontsize": 9.5, "color": "#1e293b"},
           wedgeprops={"width": 0.42, "edgecolor": "white", "linewidth": 1.5})
    rate = summary.get("pass_rate") or 0.0
    ax.text(0, 0.05, f"{rate:.0f}%", ha="center", va="center", fontsize=17,
            fontweight="bold", color="#0f172a")
    ax.text(0, -0.2, "及格率", ha="center", va="center", fontsize=9, color="#64748b")
    ax.set_aspect("equal")
    if show_title:
        ax.set_title("及格率占比", fontsize=12, color="#1e293b")
    fig.tight_layout()
    return fig


def fig_class_trend(longterm: dict, show_title: bool = True) -> Figure:
    ca = longterm.get("class_avg") or []
    if not ca:
        return _blank("暂无跨考试数据")
    fig = Figure(figsize=(6.6, 3.2), dpi=110, facecolor="white")
    ax = fig.add_subplot(111)
    labels = [c["exam_name"] if len(c["exam_name"]) <= 11 else c["exam_name"][:10] + "…" for c in ca]
    rates = [c["rate"] for c in ca]
    ax.plot(range(len(labels)), rates, marker="s", color="#2f6fed", linewidth=1.8, markersize=5)
    for i, v in enumerate(rates):
        ax.annotate(f"{v:.0f}%", (i, v), textcoords="offset points", xytext=(0, 9),
                    ha="center", fontsize=8, color="#1e293b")
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, fontsize=9, rotation=8, ha="right")
    _style(ax, "班级平均得分率变化", "", "得分率（%）", show_title)
    ax.set_ylim(max(0, min(rates) - 8), min(100, max(rates) + 8))
    fig.tight_layout()
    return fig


def fig_student_trend(longterm: dict, student_id: int | None = None, show_title: bool = True) -> Figure:
    students = longterm.get("students") or []
    if not students:
        return _blank("暂无跨考试数据")
    target = None
    if student_id:
        target = next((s for s in students if s["student_id"] == student_id), None)
    fig = Figure(figsize=(6.6, 3.4), dpi=110, facecolor="white")
    ax = fig.add_subplot(111)
    if target:
        pts = target["points"]
        labels = [p["exam_name"] if len(p["exam_name"]) <= 11 else p["exam_name"][:10] + "…" for p in pts]
        rates = [p["rate"] for p in pts]
        ax.plot(range(len(labels)), rates, marker="o", color="#10b981", linewidth=1.8, markersize=5)
        for i, v in enumerate(rates):
            ax.annotate(f"{v:.0f}%", (i, v), textcoords="offset points", xytext=(0, 9),
                        ha="center", fontsize=8)
        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels(labels, fontsize=9, rotation=8, ha="right")
        title = f"{target['name']} 历次得分率"
    else:
        top = sorted(students, key=lambda s: -s["avg_rate"])[:5]
        for s in top:
            pts = s["points"]
            ax.plot(range(len(pts)), [p["rate"] for p in pts], marker="o", linewidth=1.4,
                    markersize=4, label=s["name"])
        ax.legend(fontsize=9, frameon=False)
        title = "部分学生历次得分率"
    _style(ax, title, "", "得分率（%）", show_title)
    ax.set_ylim(0, 105)
    fig.tight_layout()
    return fig


def save(fig: Figure, path) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(path), dpi=140, bbox_inches="tight", facecolor="white")
    return str(path)


def to_qpixmap(fig: Figure):
    from PySide6.QtGui import QPixmap
    from PySide6.QtCore import QByteArray
    from io import BytesIO
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=130, bbox_inches="tight", facecolor="white")
    data = QByteArray(buf.getvalue())
    pm = QPixmap()
    pm.loadFromData(data, "PNG")
    return pm
