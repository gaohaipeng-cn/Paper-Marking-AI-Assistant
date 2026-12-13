# -*- coding: utf-8 -*-
"""图像读写与多源文件导入（中文路径安全）。"""
import os
import shutil
import uuid
from pathlib import Path
from typing import List

import cv2
import numpy as np

from .config import CROP_DIR, IMAGE_DIR, TEMPLATE_DIR, ensure_dirs

IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}


def imread(path) -> np.ndarray:
    """支持中文路径读取；失败返回 None。"""
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def imwrite(path, img, quality: int = 95) -> bool:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        ext = Path(path).suffix.lower() or ".jpg"
        params = [cv2.IMWRITE_JPEG_QUALITY, int(max(50, min(100, quality)))] \
            if ext in (".jpg", ".jpeg") else []
        ok, buf = cv2.imencode(ext, img, params)
        if not ok:
            return False
        buf.tofile(str(path))
        return True
    except Exception:
        return False


def to_jpeg_bytes(img: np.ndarray, max_side: int = 1600, quality: int = 85) -> bytes:
    """转 JPEG；max_side>0 时只在长边超过该值时缩小，不放大、不强行统一。"""
    img = resize_max(img, max_side)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else b""


def resize_max(img: np.ndarray, max_side: int = 1600) -> np.ndarray:
    if img is None:
        return img
    if not max_side or int(max_side) <= 0:
        return img
    h, w = img.shape[:2]
    scale = max_side / float(max(h, w))
    if scale >= 1:
        return img
    return cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)


def _red_ink_mask(img: np.ndarray) -> np.ndarray:
    """提取教师红笔区域；用于色阶增强时保护红色不被提亮成粉色/灰色。"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m1 = cv2.inRange(hsv, np.array([0, 40, 30]), np.array([14, 255, 255]))
    m2 = cv2.inRange(hsv, np.array([165, 40, 30]), np.array([180, 255, 255]))
    return cv2.bitwise_or(m1, m2)


def enhance_levels(img: np.ndarray, clip_limit: float = 1.8) -> np.ndarray:
    """压平光照、拉伸色阶并做局部对比度增强，同时保护红笔颜色。

    只改 LAB 的亮度通道，a/b 色度不动；但整体提亮会降低红笔的 HSV
    饱和度，使红笔在后续红色掩膜里变成低饱和的灰粉色。这里先用红色
    掩膜把原图中的红笔区域贴回去，纸面与印刷字继续增强，红笔保持原色。
    不做全局二值化，避免浅红笔、细笔画和印刷文字被阈值切断。
    """
    img = ensure_rgb(img)
    red_mask = _red_ink_mask(img)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    h, w = l.shape[:2]
    sigma = max(9, min(h, w) // 20)
    bg = cv2.GaussianBlur(l, (0, 0), sigma)
    flat = cv2.divide(l, bg, scale=255)
    lo, hi = np.percentile(flat, (1, 99))
    if hi - lo > 15:
        flat = np.clip((flat.astype(np.float32) - lo) * 255.0 / (hi - lo), 0, 255).astype(np.uint8)
    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8))
    l2 = clahe.apply(flat)
    out = cv2.cvtColor(cv2.merge([l2, a, b]), cv2.COLOR_LAB2BGR)
    if cv2.countNonZero(red_mask) >= 20:
        # 掩膜内直接贴回原图，避免提亮后红笔饱和度下降；掩膜外保留增强结果。
        out = np.where(cv2.cvtColor(red_mask, cv2.COLOR_GRAY2BGR) > 0, img, out)
    return out


def prepare_student_image(img: np.ndarray, template_path=None,
                          long_edge: int = 0, pre_cropped: bool = False) -> np.ndarray:
    """学生照片入库前处理：裁纸、旋转/透视校正、色阶增强。

    归档图保留原始彩色，不再把非红笔区域转灰度。识别时再单独生成
    “黑字淡化、红笔高亮”的 AI 图，避免入库阶段因红色阈值漏检把红笔
    变成黑色，导致后续 AI 误判。
    long_edge<=0 时保留处理后的原始分辨率；只有需要省 Token 的上传环节
    才按任务单独缩小。扫描、归档和本地复核不再强行统一到某一种长边。
    pre_cropped=True 表示传入的面图已经裁过纸边，跳过重复裁边。
    """
    if img is None:
        return img
    img = ensure_rgb(img)
    try:
        from . import cv_engine
        if not pre_cropped:
            img = cv_engine.crop_paper(img)
        if template_path:
            aligned, ok, _ = cv_engine.register_cached(template_path, img)
            if ok and aligned is not None:
                img = aligned
            else:
                img = cv_engine.deskew(img)
        else:
            img = cv_engine.deskew(img)
    except Exception:
        try:
            from . import cv_engine
            img = cv_engine.deskew(img)
        except Exception:
            pass
    img = enhance_levels(img)
    if long_edge and int(long_edge) > 0:
        img = resize_max(img, int(long_edge))
    return img


def cleanup_runtime_temp() -> int:
    """启动/退出时清空 PDF 临时目录，并移除已空的采集收件箱目录。

    `_inbox` 是相机、扫描仪、手机扫码和剪贴板的正常收件箱，不能整目录删除；
    只在没有待处理文件时移除空目录，下次采集会自动重建。
    """
    removed = 0
    pdf_root = IMAGE_DIR / "_pdf_tmp"
    if pdf_root.exists():
        for p in pdf_root.rglob("*"):
            if p.is_file():
                removed += 1
        shutil.rmtree(pdf_root, ignore_errors=True)

    inbox = IMAGE_DIR / "_inbox"
    for d in (inbox / "phone", inbox / "scan", inbox):
        try:
            d.rmdir()  # 仅空目录可删；有未归档文件时保留
        except OSError:
            pass
    return removed


def cleanup_process_images(max_age_hours: int = 24) -> int:
    """清理 crops、PDF 临时页等过程性图像，返回删除文件数。"""
    import time
    removed = 0
    roots = [CROP_DIR, IMAGE_DIR / "_pdf_tmp"]
    cutoff = time.time() - max_age_hours * 3600
    for root in roots:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            try:
                if p.is_file() and p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
                    removed += 1
            except Exception:
                continue
        # 顺手删掉空目录
        for d in sorted(root.rglob("*"), key=lambda x: len(str(x)), reverse=True):
            if d.is_dir():
                try:
                    d.rmdir()
                except Exception:
                    pass
    return removed


def pdf_to_images(pdf_path, dpi: int = 200) -> List[str]:
    """PDF 按页转 PNG，返回图片路径列表（存入 data 临时目录）。

    多页 PDF 按页分块，用少量线程并行渲染；PyMuPDF 的 document 不跨线程，
    每个工作线程自己打开一份。页数少时自动退回单线程，避免线程开销。
    """
    ensure_dirs()
    out_dir = IMAGE_DIR / "_pdf_tmp" / uuid.uuid4().hex[:8]
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        import pymupdf as fitz  # type: ignore
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            raise RuntimeError("未安装 PyMuPDF，无法解析 PDF")
    try:
        doc = fitz.open(str(pdf_path))
    except Exception:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    try:
        page_count = len(doc)
        zoom = dpi / 72.0
        if page_count <= 8:
            ranges = [(0, page_count)]
        else:
            workers = min(4, max(1, (os.cpu_count() or 2)), max(1, page_count // 12))
            step = max(1, (page_count + workers - 1) // workers)
            ranges = [(i, min(page_count, i + step)) for i in range(0, page_count, step)]
    finally:
        doc.close()

    def render_range(start: int, end: int):
        d = fitz.open(str(pdf_path))
        made = []
        try:
            mat = fitz.Matrix(zoom, zoom)
            for i in range(start, end):
                page = d.load_page(i)
                pix = page.get_pixmap(matrix=mat, alpha=False)
                out = out_dir / f"p{i + 1}.png"
                pix.save(str(out))
                made.append((i, str(out)))
        finally:
            d.close()
        return made

    results = []
    try:
        if len(ranges) <= 1:
            results = render_range(*ranges[0])
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=len(ranges)) as ex:
                futures = [ex.submit(render_range, a, b) for a, b in ranges]
                for fut in futures:
                    results.extend(fut.result())
        results.sort(key=lambda item: item[0])
        if not results:
            shutil.rmtree(out_dir, ignore_errors=True)
            return []
        return [p for _i, p in results]
    except Exception:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise


def expand_sources(paths: List[str]) -> List[str]:
    """把 PDF/文件夹/图片混合列表展开成图片路径列表。"""
    result: List[str] = []
    for p in paths:
        path = Path(p)
        if path.is_dir():
            for f in sorted(path.iterdir()):
                if f.suffix.lower() in IMG_EXTS:
                    result.append(str(f))
                elif f.suffix.lower() == ".pdf":
                    result.extend(pdf_to_images(f))
        elif path.suffix.lower() == ".pdf":
            result.extend(pdf_to_images(path))
        elif path.suffix.lower() in IMG_EXTS:
            result.append(str(path))
    return result


def archive_path(exam_id: int, student_id: int, page_no: int = 1) -> Path:
    d = IMAGE_DIR / f"exam_{exam_id}" / f"student_{student_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"p{page_no}_{uuid.uuid4().hex[:6]}.jpg"


def template_path(exam_id: int) -> Path:
    d = TEMPLATE_DIR / f"exam_{exam_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"blank_{uuid.uuid4().hex[:6]}.png"


def template_page_path(exam_id: int, page_no: int) -> Path:
    """多页空白卷：按页固定命名，便于按页码定位与覆盖。"""
    d = TEMPLATE_DIR / f"exam_{exam_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"blank_p{max(1, int(page_no))}.png"


def clear_template_pages(exam_id: int) -> None:
    d = TEMPLATE_DIR / f"exam_{exam_id}"
    if not d.is_dir():
        return
    for f in d.glob("blank_*.png"):
        try:
            f.unlink()
        except Exception:
            pass


def save_template_pages(exam_id: int, images: List[np.ndarray], max_side: int = 2000) -> List[str]:
    """把空白卷各页写入模板目录，返回实际保存的路径列表（用于多页模板）。"""
    clear_template_pages(exam_id)
    out: List[str] = []
    for i, img in enumerate(images, start=1):
        img = resize_max(img, max_side)
        p = template_page_path(exam_id, i)
        if imwrite(p, img):
            out.append(str(p))
    return out


def crop_path(exam_id: int, student_id: int, qno: str) -> Path:
    d = CROP_DIR / f"exam_{exam_id}" / f"student_{student_id}"
    d.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in str(qno) if ch.isalnum()) or "q"
    return d / f"{safe}_{uuid.uuid4().hex[:4]}.jpg"


def make_thumb(src_path, max_side: int = 260) -> str:
    img = imread(src_path)
    if img is None:
        return ""
    img = resize_max(img, max_side)
    out = Path(src_path).with_name(Path(src_path).stem + "_thumb.jpg")
    return str(out) if imwrite(out, img) else ""


def ensure_rgb(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.shape[2] == 4:
        return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    return img


def bgr_to_qimage(img: np.ndarray):
    from PySide6.QtGui import QImage
    img = np.ascontiguousarray(ensure_rgb(img))
    h, w = img.shape[:2]
    return QImage(img.data, w, h, 3 * w, QImage.Format_BGR888).copy()
