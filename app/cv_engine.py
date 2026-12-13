# -*- coding: utf-8 -*-
"""批阅标记本地检测引擎：预处理、配准、红色批注提取与形状统计。

设计原则：AI 不做对错判断，本地 CV 只负责“页面上有没有红笔批注”，符号类型交给大模型/教师。
"""
from typing import List, Tuple
import os
import threading

import cv2
import numpy as np

from .imageio_utils import ensure_rgb, resize_max


# ---------------- 预处理 ----------------
def deskew(img: np.ndarray, max_angle: float = 12.0) -> np.ndarray:
    """基于墨迹最小外接矩形做小角度倾斜矫正。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    # 只取中部区域，避开边框装订线干扰
    h, w = gray.shape
    roi = gray[int(h * 0.05):int(h * 0.95), int(w * 0.05):int(w * 0.95)]
    blur = cv2.GaussianBlur(roi, (3, 3), 0)
    _, bw = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    coords = cv2.findNonZero(bw)
    if coords is None or len(coords) < 50:
        return img
    rect = cv2.minAreaRect(coords)
    angle = rect[2]
    if angle < -45:
        angle = 90 + angle
    if abs(angle) < 0.4 or abs(angle) > max_angle:
        return img
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE)


def _order_quad(points: np.ndarray) -> np.ndarray:
    """把四个角点排成 左上、右上、右下、左下。"""
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).reshape(-1)
    out = np.zeros((4, 2), dtype=np.float32)
    out[0] = pts[np.argmin(s)]
    out[2] = pts[np.argmax(s)]
    out[1] = pts[np.argmin(d)]
    out[3] = pts[np.argmax(d)]
    return out


def _warp_quad(img: np.ndarray, pts: np.ndarray) -> np.ndarray:
    tl, tr, br, bl = _order_quad(pts)
    width_a = float(np.linalg.norm(br - bl))
    width_b = float(np.linalg.norm(tr - tl))
    height_a = float(np.linalg.norm(tr - br))
    height_b = float(np.linalg.norm(tl - bl))
    max_w = int(round(max(width_a, width_b)))
    max_h = int(round(max(height_a, height_b)))
    if max_w < 100 or max_h < 100:
        return img
    dst = np.array([[0, 0], [max_w - 1, 0],
                    [max_w - 1, max_h - 1], [0, max_h - 1]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl], dtype=np.float32), dst)
    return cv2.warpPerspective(img, m, (max_w, max_h), flags=cv2.INTER_CUBIC)


def crop_paper(img: np.ndarray) -> np.ndarray:
    """裁掉试卷外围桌面/背景，并对四角做透视校正。

    只接受占画面 45%–96%、四角不贴边、近似矩形的最大四边形；找不到时
    原样返回，避免把整页扫描件或试卷正文误裁掉。
    """
    h, w = img.shape[:2]
    if min(h, w) < 160:
        return img
    scale = min(1.0, 1000.0 / max(h, w))
    small = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    sh, sw = small.shape[:2]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.dilate(cv2.Canny(blur, 45, 140),
                       cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    _, white = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    white = cv2.morphologyEx(white, cv2.MORPH_CLOSE,
                             cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)))
    min_area = sh * sw * 0.45
    max_area = sh * sw * 0.96
    best = None
    for mask in (edges, white):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            area = cv2.contourArea(c)
            if area < min_area or area > max_area:
                continue
            peri = cv2.arcLength(c, True)
            approx = cv2.approxPolyDP(c, 0.02 * peri, True)
            if len(approx) != 4 or not cv2.isContourConvex(approx):
                continue
            pts = approx.reshape(4, 2).astype(np.float32)
            mx, my = max(2.0, sw * 0.01), max(2.0, sh * 0.01)
            if (pts[:, 0].min() <= mx or pts[:, 0].max() >= sw - mx or
                    pts[:, 1].min() <= my or pts[:, 1].max() >= sh - my):
                continue
            rect = cv2.minAreaRect(approx)
            rw, rh = rect[1]
            if rw <= 0 or rh <= 0:
                continue
            ar = max(rw, rh) / min(rw, rh)
            if ar < 1.20 or ar > 2.8:  # A4 竖放/横放及其透视范围
                continue
            if best is None or area > best[0]:
                best = (area, pts / scale)
    if best is None:
        return img
    return _warp_quad(img, best[1])


def _vertical_ink_profile(img: np.ndarray) -> np.ndarray:
    """按列统计墨迹占比，用来寻找装订缝/页间空白带。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ink = (gray < 190).astype(np.float32).mean(axis=0)
    kern = max(3, int(img.shape[1] * 0.01) | 1)
    return cv2.blur(ink.reshape(1, -1), (kern, 1)).reshape(-1)


def _blank_runs(profile: np.ndarray, width: int, threshold: float = 0.012,
                min_ratio: float = 0.03) -> List[tuple]:
    """返回墨迹很低的连续列区间；过窄的空白不算页缝。"""
    low = profile < threshold
    runs, start = [], None
    for x, v in enumerate(low):
        if v and start is None:
            start = x
        elif not v and start is not None:
            runs.append((start, x - 1))
            start = None
    if start is not None:
        runs.append((start, width - 1))
    min_width = max(2, int(width * min_ratio))
    return [(a, b) for a, b in runs if b - a >= min_width]


def _pick_page_gutters(img: np.ndarray, max_panels: int = 3) -> List[int]:
    """按整列空白带判断一页里拼了几页，返回切分线。

    不能只看宽高比：一面拼 2 页和一面拼 3 页的扫描图，宽高比可能完全一样。
    这里找页面内部整列发白的装订缝，再用“每幅宽度接近、不能太窄”校验。
    """
    w = img.shape[1]
    profile = _vertical_ink_profile(img)
    runs = _blank_runs(profile, w)
    centers = []
    for a, b in runs:
        c = (a + b) // 2
        # 左右页边不算页缝，只看页面内部
        if a >= w * 0.03 and b <= w * 0.97:
            centers.append(c)
    if max_panels >= 3 and len(centers) >= 2:
        best = None
        for i in range(len(centers) - 1):
            for j in range(i + 1, len(centers)):
                c1, c2 = centers[i], centers[j]
                widths = (c1, c2 - c1, w - c2)
                if min(widths) < w * 0.18:
                    continue
                score = min(widths) / max(widths)
                if best is None or score > best[0]:
                    best = (score, [c1, c2])
        if best is not None:
            return best[1]
    if centers:
        c = min(centers, key=lambda v: abs(v - w / 2))
        if min(c, w - c) >= w * 0.18:
            return [c]
    return []


def _cut_near(profile: np.ndarray, width: int, target: int, radius: int) -> int:
    lo = max(2, int(target - radius))
    hi = min(width - 2, int(target + radius))
    if hi <= lo:
        return int(target)
    best = min(range(lo, hi + 1), key=lambda x: float(profile[x]))
    return best


def split_panels(img: np.ndarray, max_panels: int = 3, panels: int = 0) -> List[np.ndarray]:
    """把一张扫描图按空白装订缝切成 1/2/3 个逻辑页。

    panels=0 时自动判断：先找页面内部整列空白带，再要求各幅宽度接近。
    panels=2/3 时按指定幅面切分，适合同一批 PDF 版面一致的情况，避免
    部分页按 2 幅、部分页按 3 幅切分。
    """
    if img is None:
        return [img]
    h, w = img.shape[:2]
    if h <= 1 or w <= 1:
        return [img]
    if panels == 1:
        return [img]
    # 竖版单页不切；显式指定多幅时只排除明显竖长的图
    if w < h * (0.95 if panels else 1.05):
        return [img]

    profile = _vertical_ink_profile(img)
    if panels in (2, 3):
        cuts = []
        if panels == 3:
            auto = _pick_page_gutters(img, 3)
            if len(auto) == 2:
                cuts = auto
            else:
                cuts = [_cut_near(profile, w, int(w / 3), int(w * 0.12)),
                        _cut_near(profile, w, int(w * 2 / 3), int(w * 0.12))]
        else:
            auto = _pick_page_gutters(img, 2)
            if len(auto) == 1:
                cuts = auto
            else:
                cuts = [_cut_near(profile, w, int(w / 2), int(w * 0.15))]
    else:
        cuts = _pick_page_gutters(img, max_panels)
        if not cuts:
            return [img]
        # 三幅面里偶尔有一道装订缝被红笔/批语压住，只测到一条空白带。
        # 若这条缝在约 1/3 处，而不是页面正中，按三幅面补齐另一道缝。
        if len(cuts) == 1 and max_panels >= 3 and abs(cuts[0] - w / 3) <= w * 0.12:
            cuts = [_cut_near(profile, w, int(w / 3), int(w * 0.08)),
                    _cut_near(profile, w, int(w * 2 / 3), int(w * 0.12))]

    cuts = sorted(set(c for c in cuts if 0 < c < w))
    if len(cuts) not in (1, 2):
        return [img]
    widths = [cuts[0], w - cuts[-1]]
    if len(cuts) == 2:
        widths = [cuts[0], cuts[1] - cuts[0], w - cuts[1]]
    if min(widths) < w * 0.18:
        return [img]

    out: List[np.ndarray] = []
    left = 0
    for cut in cuts + [w]:
        part = img[:, left:cut]
        if part.shape[1] >= w * 0.18:
            out.append(part)
        left = cut
    return out if len(out) >= 2 else [img]


def preprocess(img: np.ndarray, max_side: int = 2000) -> np.ndarray:
    img = ensure_rgb(img)
    img = resize_max(img, max_side)
    img = deskew(img)
    return img


# ---------------- 配准 ----------------
_TEMPLATE_CACHE = {}
_TEMPLATE_CACHE_LOCK = threading.Lock()
_TEMPLATE_CACHE_MAX = 16


def _imread_unicode(path):
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
        return cv2.imdecode(data, cv2.IMREAD_COLOR)
    except Exception:
        return None


def _orb_features(img):
    orb = cv2.ORB_create(nfeatures=8000)
    return orb.detectAndCompute(cv2.cvtColor(ensure_rgb(img), cv2.COLOR_BGR2GRAY), None)


def _template_features(path):
    """缓存空白卷模板的 ORB 特征。

    归档一整班时同一页模板会被反复读取；原实现每页都重新读模板并计算
    8000 个特征点，是导入慢的主要原因之一。
    """
    try:
        stat = os.stat(str(path))
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except Exception:
        return None
    with _TEMPLATE_CACHE_LOCK:
        item = _TEMPLATE_CACHE.get(key)
    if item is not None:
        return item
    tpl = _imread_unicode(path)
    if tpl is None:
        return None
    shape = ensure_rgb(tpl).shape
    k1, d1 = _orb_features(tpl)
    item = (shape, k1, d1)
    with _TEMPLATE_CACHE_LOCK:
        if len(_TEMPLATE_CACHE) >= _TEMPLATE_CACHE_MAX:
            _TEMPLATE_CACHE.clear()
        _TEMPLATE_CACHE[key] = item
    return item


def _register_features(tpl_shape, k1, d1, sheet):
    sh = ensure_rgb(sheet)
    k2, d2 = _orb_features(sh)
    if d1 is None or d2 is None or len(k1) < 20 or len(k2) < 20:
        return cv2.resize(sh, (tpl_shape[1], tpl_shape[0])), False, "特征点不足，已按尺寸拉伸"

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    knn = matcher.knnMatch(d2, d1, k=2)
    good = [m for m, n in (pair for pair in knn if len(pair) == 2) if m.distance < 0.75 * n.distance]
    if len(good) < 12:
        return cv2.resize(sh, (tpl_shape[1], tpl_shape[0])), False, "匹配点不足，已按尺寸拉伸"

    src = np.float32([k2[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([k1[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    model, inliers = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC,
                                                ransacReprojThreshold=4.0, maxIters=3000)
    if model is None:
        return cv2.resize(sh, (tpl_shape[1], tpl_shape[0])), False, "配准失败，已按尺寸拉伸"
    ratio = float(np.sum(inliers)) / len(good) if inliers is not None else 0.0
    aligned = cv2.warpAffine(sh, model, (tpl_shape[1], tpl_shape[0]),
                             flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    # 手机拍摄有透视变形时，相似变换不够；用单应性变换作为增强候选
    try:
        hmodel, hinliers = cv2.findHomography(src, dst, cv2.RANSAC, 4.0, maxIters=3000)
        hratio = float(np.sum(hinliers)) / len(good) if hinliers is not None else 0.0
        if hmodel is not None and hratio > max(0.35, ratio + 0.12):
            aligned = cv2.warpPerspective(sh, hmodel, (tpl_shape[1], tpl_shape[0]),
                                          flags=cv2.INTER_LINEAR,
                                          borderMode=cv2.BORDER_REPLICATE)
            ratio = hratio
            return aligned, True, f"透视配准完成（内点率 {ratio:.0%}）"
    except Exception:
        pass

    return aligned, True, f"特征配准完成（内点率 {ratio:.0%}）"


def register(template: np.ndarray, sheet: np.ndarray) -> Tuple[np.ndarray, bool, str]:
    """把答卷配准到空白卷模板坐标系。返回 (对齐后图像, 是否成功, 说明)。

    注意：模板与照片分辨率相同也不能直接返回。手机照片常与模板同为
    1800×2400，但纸张在画面中的位置有平移，直接返回会让整页内容偏移。
    """
    tpl = ensure_rgb(template)
    k1, d1 = _orb_features(tpl)
    return _register_features(tpl.shape, k1, d1, sheet)


def register_cached(template_path, sheet: np.ndarray) -> Tuple[np.ndarray, bool, str]:
    """与 register 相同，但按模板文件路径缓存特征点，适合整班批量归档。"""
    item = _template_features(template_path)
    if item is None:
        sh = ensure_rgb(sheet)
        return sh, False, "模板读取失败，保留原图"
    shape, k1, d1 = item
    return _register_features(shape, k1, d1, sheet)


# ---------------- 红色批注检测 ----------------
def annotation_mask(img: np.ndarray, sensitivity: int = 5) -> np.ndarray:
    """提取红笔批阅痕迹。sensitivity 1-10，越大越灵敏。"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    sens = max(1, min(10, int(sensitivity)))
    s_min = int(110 - sens * 8)      # 5->70
    v_min = int(85 - sens * 5)       # 5->60
    # 红笔可能偏橙、偏玫红，范围略放宽；同时保留低饱和浅红
    lower1 = np.array([0, s_min, v_min], dtype=np.uint8)
    upper1 = np.array([18, 255, 255], dtype=np.uint8)
    lower2 = np.array([155, s_min, v_min], dtype=np.uint8)
    upper2 = np.array([180, 255, 255], dtype=np.uint8)
    m = cv2.inRange(hsv, lower1, upper1) | cv2.inRange(hsv, lower2, upper2)
    # 排除极端深色（黑色印刷字常被误判）
    m &= (hsv[:, :, 2] > v_min).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    return m


def _is_giant(box, width: int, height: int) -> bool:
    """判断是否为“跨题/整页”级别的大符号。"""
    x, y, bw, bh = box
    page_area = max(1.0, width * height)
    return (bw * bh > page_area * 0.12) or (bw > width * 0.30 and bh > height * 0.08)


def red_emphasis(img: np.ndarray) -> np.ndarray:
    """生成“黑字淡化、红笔高亮”的识别图，抑制模型按答案对错猜批阅。"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m1 = cv2.inRange(hsv, np.array([0, 55, 40]), np.array([12, 255, 255]))
    m2 = cv2.inRange(hsv, np.array([168, 55, 40]), np.array([180, 255, 255]))
    mask = cv2.dilate(cv2.bitwise_or(m1, m2), np.ones((3, 3), np.uint8), iterations=1)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    out = cv2.addWeighted(out, 0.35, np.full_like(out, 255), 0.65, 0)
    out[mask > 0] = (0, 0, 255)
    return out




def detect_annotations(img: np.ndarray, sensitivity: int = 5) -> List[dict]:
    """返回红笔批注符号列表：[{rect:(x,y,w,h), center:(cx,cy), area, pixels, giant}]。

    关键：不丢弃超过页宽/页高 60% 的连通域。教师用一个大对号或大叉
    覆盖一整题、连续多题甚至整页时，它本来就是一个超大符号，必须保留，
    用于统计“本页有多少处红笔批注”。
    """
    mask = annotation_mask(img, sensitivity)
    h, w = mask.shape[:2]
    sens = max(1, min(10, int(sensitivity)))
    min_area = max(20, int((11 - sens) * 12 * (w / 1200.0) ** 2))
    # 把相邻笔画连成一个符号；大符号的笔画间距更大，用 17px 核
    group = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (17, 17)), iterations=1)
    contours, _ = cv2.findContours(group, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    symbols = []
    for c in contours:
        x, y, bw, bh = cv2.boundingRect(c)
        if bw * bh < min_area:
            continue
        # 回填真实红色像素范围
        sub = mask[y:y + bh, x:x + bw]
        ys, xs = np.nonzero(sub)
        if len(xs) < 8:
            continue
        rx, ry = x + int(xs.min()), y + int(ys.min())
        rw, rh = int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1
        box = (rx, ry, rw, rh)
        symbols.append({
            "rect": box,
            "center": (rx + rw / 2.0, ry + rh / 2.0),
            "area": int(cv2.countNonZero(sub)),
            "pixels": int(len(xs)),
            "giant": _is_giant(box, w, h),
        })
    symbols.sort(key=lambda s: (s["rect"][1], s["rect"][0]))
    return symbols



# ---------------- 页面质量 ----------------
















def quality_hint(img: np.ndarray) -> str:
    """扫描质量提示，帮助教师判断是否需要重新采集。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.Laplacian(gray, cv2.CV_64F).var()
    if blur < 40:
        return "图像偏模糊，建议重新扫描或拍照"
    if gray.mean() < 90:
        return "图像偏暗，可能影响批注识别"
    return "图像质量正常"
