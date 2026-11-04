# -*- coding: utf-8 -*-
"""autocull · 原生分辨率读写层。

原则：所有像素量测都在 **原生预览分辨率**（Sony A7M4 = 4608x3072）上做，
        不再在 2344 宽的降采样图上量（旧管线所有 px 阈值都绑在那个尺度上）。
"""
import io
import os

import numpy as np
import rawpy
from PIL import Image, ImageOps

# M6：除了 RAW，也吃普通图片（JPG/PNG/TIFF/HEIC）。
# 为什么重要：不是每次都拿相机出门——手机拍的、导出的小样、截图都要能进同一条流水线。
RAW_EXT = {".arw", ".x3f", ".cr2", ".cr3", ".nef", ".raf", ".dng", ".orf", ".rw2", ".srw", ".pef"}
IMG_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".heic", ".heif"}
ALL_EXT = RAW_EXT | IMG_EXT
HEIF_EXT = {".heic", ".heif"}

SUB_IFD = 0x8769
PREVIEW_SIDE = 4608      # 与 RAW 内嵌预览的最长边一致，保证像素阈值共用一套锚点
_EXIF_WANT = ((33434, "shutter"), (33437, "fnum"), (34855, "iso"), (37386, "focal"))


def is_raw(path):
    return os.path.splitext(path)[1].lower() in RAW_EXT


def is_photo(path):
    return os.path.splitext(path)[1].lower() in ALL_EXT


def read_exif(im):
    """从**已经打开的图**读快门/光圈/ISO/焦距/机身/拍摄时间，零额外解码。

    用途（实测）：这些量在**批内**对留删几乎零区分力（AUC 0.47–0.55），
    所以不参与打分；但它们是判断"这是什么场景"的关键先验（长焦+高感=舞台，
    广角+低感+白天=风光）。详见 docs/GRILL_GENERAL.md §3。
    """
    d = dict(shutter=None, fnum=None, iso=None, focal=None, model=None, dt=None)
    try:
        ex = im.getexif()
        sub = {}
        try:
            sub = ex.get_ifd(SUB_IFD) or {}
        except Exception:
            sub = {}
        for tag, name in _EXIF_WANT:
            v = sub.get(tag, ex.get(tag))
            if isinstance(v, tuple):
                v = float(v[0]) / float(v[1]) if v[1] else None
            try:
                d[name] = float(v) if v is not None else None
            except Exception:
                d[name] = None
        d["model"] = ex.get(272) or sub.get(272)
        # DateTimeOriginal(36867) 优先；Sony 的内嵌预览经常**只有 IFD0 的 306(ModifyDate)**，
        # 批次A 9657 张全部如此 —— 不退到 306 就等于没有时间（D-049）。
        d["dt"] = ex.get(36867) or sub.get(36867) or ex.get(306) or sub.get(306)
    except Exception:
        pass
    return d


def _register_heif():
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
        return True
    except Exception:
        return False


def _load_image(path):
    """普通图片（JPG/PNG/TIFF/HEIC）：PIL 直接读，按 EXIF 转正。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in HEIF_EXT and not _register_heif():
        raise RuntimeError("%s: 读 HEIC 需要 pillow_heif（pip install pillow-heif）"
                           % os.path.basename(path))
    try:
        im = Image.open(path)
        ex = read_exif(im)
        orient = im.getexif().get(274)
        ow, oh = im.size
        # 尺度必须和 RAW 路径一致（RAW 用相机内嵌预览，4608×3072）。
        # JPG 原生 7008×4672，直接算会让眼距/块大小这些**像素阈值**整体放大 1.5×，
        # 锚点全部失配（老项目踩过这个坑：2344×3514 上标定的阈值用到 4608 上）。
        # draft() 让 libjpeg 按 1/2、1/4、1/8 直接解码，比先解满再缩快 5–10 倍。
        try:
            im.draft("RGB", (PREVIEW_SIDE, PREVIEW_SIDE))
        except Exception:
            pass
        im = ImageOps.exif_transpose(im).convert("RGB")
        if max(im.size) > PREVIEW_SIDE:
            k = PREVIEW_SIDE / float(max(im.size))
            im = im.resize((max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k))),
                           Image.LANCZOS)
        return im, dict(src="image", w=im.size[0], h=im.size[1],
                        thumb_w=im.size[0], thumb_h=im.size[1],
                        orig_w=ow, orig_h=oh, orient=orient, exif=ex)
    except Exception as e:
        raise RuntimeError("%s: %s" % (os.path.basename(path), e))


def load_preview(path, fallback_max=2400):
    """返回 (PIL.Image RGB, meta)。优先内嵌全尺寸预览，失败才解 RAW；非 RAW 直接读。

    meta = {src: 'thumb'|'raw_half'|'image', w, h, thumb_w, thumb_h, exif}
    """
    if not is_raw(path):
        return _load_image(path)
    try:
        with rawpy.imread(path) as raw:
            try:
                th = raw.extract_thumb()
            except Exception:
                th = None
            if th is not None and th.format == rawpy.ThumbFormat.JPEG:
                _tim = Image.open(io.BytesIO(th.data))
                ex = read_exif(_tim)              # 预览 JPEG 自带完整 EXIF 子 IFD
                im = _tim.convert("RGB")
                # ★ 内嵌预览是传感器方向（横幅），必须按 EXIF 转正，否则竖拍片检测不到脸
                orient = im.getexif().get(274)
                im = ImageOps.exif_transpose(im)
                tw, thh = im.size
                if max(im.size) >= 3000:                 # 全尺寸预览，直接用
                    return im, dict(src="thumb", w=tw, h=thh, thumb_w=tw, thumb_h=thh,
                                    orient=orient, exif=ex)
                # 小预览：退回解 RAW（半尺寸）
                rgb = raw.postprocess(half_size=True, use_camera_wb=True,
                                      no_auto_bright=True, output_bps=8)
                return Image.fromarray(rgb), dict(src="raw_half", w=rgb.shape[1], h=rgb.shape[0],
                                                  thumb_w=tw, thumb_h=thh, exif=ex)
            rgb = raw.postprocess(half_size=True, use_camera_wb=True,
                                  no_auto_bright=True, output_bps=8)
            return Image.fromarray(rgb), dict(src="raw_half", w=rgb.shape[1], h=rgb.shape[0],
                                              thumb_w=None, thumb_h=None, exif={})
    except Exception as e:
        raise RuntimeError("%s: %s" % (os.path.basename(path), e))


def to_gray(im):
    return np.asarray(im.convert("L"), np.float32) / 255.0


def to_rgb(im):
    return np.asarray(im.convert("RGB"), np.uint8)


def lap(a):
    """4-邻域 Laplacian（和 plt.imshow 风格一致），返回 (h-2, w-2)。"""
    return (a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:] - 4 * a[1:-1, 1:-1])


def tensor_stats(g):
    """结构张量：返回 (各向异性, 梯度能量)。拖影 → 单方向强 → aniso 高。"""
    gx = np.diff(g, axis=1)[:-1, :]
    gy = np.diff(g, axis=0)[:, :-1]
    Jxx, Jyy, Jxy = float((gx * gx).mean()), float((gy * gy).mean()), float((gx * gy).mean())
    tr, det = Jxx + Jyy, Jxx * Jyy - Jxy * Jxy
    disc = max(0.0, tr * tr / 4.0 - det)
    l1 = tr / 2.0 + np.sqrt(disc)
    l2 = tr / 2.0 - np.sqrt(disc)
    aniso = float((l1 - l2) / (l1 + l2 + 1e-9))
    return aniso, tr


def block_sharp(g, bs=64, stride=None):
    """局部块锐度：返回 (最大块 lapvar, 中位块 lapvar, 最大/中位比)。
    大光圈虚化时"只有主体在焦"→ 最大/中位比 高，这是正常的；
    整张都虚 → 最大块也低。两个数都留。"""
    if stride is None:
        stride = max(8, bs // 2)
    h, w = g.shape
    if h < bs + 2 or w < bs + 2:
        bs = max(16, min(h, w) // 2)
        stride = max(4, bs // 2)
    vals = []
    for y in range(0, max(1, h - bs + 1), stride):
        for x in range(0, max(1, w - bs + 1), stride):
            p = g[y:y + bs, x:x + bs]
            vals.append(float(lap(p).var()))
    if not vals:
        return 0.0, 0.0, 1.0
    v = np.array(vals)
    mx, md = float(v.max()), float(np.median(v) + 1e-9)
    return mx, md, float(mx / (md + 1e-9))


def sharp_metrics(gray):
    """一组锐度量测。输入灰度 [0,1]。所有量都与对比度近似解耦。"""
    a = gray
    contrast = float(a.std() + 1e-6)
    lv = float(lap(a).var())
    aniso, ten = tensor_stats(a)
    best, med, ratio = block_sharp(a)
    return dict(
        contrast=contrast,
        lapvar=lv,
        acut=lv / (contrast ** 2),          # 对比度归一化锐度（跨曝光可比）
        aniso=aniso,
        ten=ten,
        blk_best=best,
        blk_med=med,
        blk_ratio=ratio,
        acut_best=best / (contrast ** 2),
    )


def exposure_stats(gray):
    a = gray
    return dict(
        luma=float(a.mean() * 255),
        p5=float(np.percentile(a, 5) * 255),
        p50=float(np.percentile(a, 50) * 255),
        p95=float(np.percentile(a, 95) * 255),
        dark_pct=float((a < 0.05).mean()),
        hot_pct=float((a > 0.97).mean()),
        contrast=float(a.std() * 255),
    )


def grid_strength(gray):
    """屏幕摩尔纹/像素格强度：高通后做自相关，找 2–10px 的周期性峰。
    返回 (峰值得分, 最优周期px)。屏幕主导的画面这个值高。"""
    a = gray - gray.mean()
    # 只在中频带找：先做 3x3 均值去掉极低频
    k = np.ones((3, 3), np.float32) / 9.0
    from numpy.lib.stride_tricks import sliding_window_view
    if min(a.shape) < 40:
        return 0.0, 0.0
    sm = sliding_window_view(a, (3, 3)).mean((-1, -2))
    hp = a[1:-1, 1:-1] - sm
    f = np.fft.rfft2(hp)
    mag = np.abs(f)
    h, w = hp.shape
    # 中心十字附近的孤立峰（排除 DC 与极低频）
    mag[:3, :3] = 0
    mag[-3:, :3] = 0
    top = np.sort(mag.ravel())[-50:]
    base = np.median(mag) + 1e-9
    score = float(top.mean() / base)
    return score, 0.0
