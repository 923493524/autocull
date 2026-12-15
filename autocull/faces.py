# -*- coding: utf-8 -*-
"""autocull · 人脸层（insightface buffalo_l）。

只返回**绝对量纲**的几何量，不做任何"好坏"判断——判断在 components.py 里。
"""
import math
import os

import numpy as np

_APP = None
_FORCE_CPU = False


def reset():
    """丢掉当前会话，下次 get_app 重建（CUDA 上下文崩了只能靠重建恢复）。"""
    global _APP
    _APP = None
    try:
        import gc
        gc.collect()
    except Exception:
        pass


def use_cpu():
    """降级成纯 CPU 跑完剩余（GPU 反复 illegal memory access 时的兜底）。"""
    global _FORCE_CPU
    _FORCE_CPU = True
    reset()


def engine():
    """当前人脸引擎：buffalo（更强，权重非商业）/ yunet（开源许可，可分发）。

    没显式指定时**自动探测**：装了 insightface 就用 buffalo，否则退回 YuNet+SFace。
    否则干净环境（requirements.txt 不带 insightface）第一批照片会全部报
    "No module named 'insightface'" 然后落进 failed.csv（D-075）。
    """
    v = (os.environ.get("AUTOCULL_FACE") or "").strip().lower()
    if v:
        return v
    cached = os.environ.get("AUTOCULL_FACE_AUTO")
    if cached:
        return cached
    try:
        import insightface  # noqa: F401
        os.environ["AUTOCULL_FACE_AUTO"] = "buffalo"
    except Exception:
        os.environ["AUTOCULL_FACE_AUTO"] = "yunet"
    return os.environ["AUTOCULL_FACE_AUTO"]


def get_app(det=640, providers=None):
    """buffalo_l（insightface）。权重仅限非商业研究，分发请用 --face-engine yunet。"""
    global _APP
    if _APP is not None:
        return _APP
    from . import gpu
    gpu.register()          # 必须在 import onnxruntime 之前挂 DLL 目录，否则静默退 CPU
    from insightface.app import FaceAnalysis
    root = os.path.expanduser("~/.insightface")
    if providers is None:
        providers = (["CPUExecutionProvider"] if _FORCE_CPU
                     else ["CUDAExecutionProvider", "CPUExecutionProvider"])
    app = FaceAnalysis(name="buffalo_l", root=root, providers=providers,
                       allowed_modules=["detection", "landmark_2d_106", "recognition"])
    app.prepare(ctx_id=0, det_size=(det, det))
    _APP = app
    return app


def detect(rgb_small, scale=1.0):
    """rgb_small: uint8 RGB，已缩放到检测尺度。scale = 检测尺度 / 原生尺度。
    返回 list[dict]，坐标已换算回原生像素。"""
    if engine() in ("yunet", "sface", "oss"):
        from . import faces_yunet
        return faces_yunet.detect(rgb_small, scale)
    app = get_app()
    # 必须 ascontiguousarray：负步长数组会让 cv2/onnx 静默出垃圾（踩过）
    bgr = np.ascontiguousarray(rgb_small[:, :, ::-1])
    faces = app.get(bgr)
    out = []
    for f in faces:
        bb = np.asarray(f.bbox, float) / max(scale, 1e-9)
        kps = np.asarray(f.kps, float) / max(scale, 1e-9) if f.kps is not None else None
        lm = None
        try:
            if getattr(f, "landmark_2d_106", None) is not None:
                lm = np.asarray(f.landmark_2d_106, float) / max(scale, 1e-9)
        except Exception:
            lm = None
        out.append(dict(
            bbox=bb, kps=kps, lm=lm,
            det=float(f.det_score),
            emb=(None if getattr(f, "normed_embedding", None) is None
                 else np.asarray(f.normed_embedding, np.float32).tolist()),
        ))
    return out


def geometry(face, W, H):
    """由 5 点 + 106 点算几何量。没有任何阈值。"""
    kps = face["kps"]
    x1, y1, x2, y2 = face["bbox"]
    g = dict(det=face["det"],
             bw=max(1e-6, x2 - x1), bh=max(1e-6, y2 - y1),
             area=float((x2 - x1) * (y2 - y1) / (W * H)),
             cx=float((x1 + x2) / 2.0), cy=float((y1 + y2) / 2.0))
    # 构图：人脸框到四边的最小留白（占画幅比例）
    g["m_l"], g["m_r"] = float(x1 / W), float((W - x2) / W)
    g["m_t"], g["m_b"] = float(y1 / H), float((H - y2) / H)
    if kps is None or len(kps) < 5:
        g.update(frontal=float("nan"), yaw_p=float("nan"), roll=float("nan"),
                 pitch_p=float("nan"), iod=float("nan"))
        return g
    le, re, nose, ml, mr = kps[0], kps[1], kps[2], kps[3], kps[4]
    iod = float(math.hypot(*(re - le)))
    g["iod"] = iod
    g["roll"] = float(math.degrees(math.atan2(re[1] - le[1], re[0] - le[0])))
    mid = (le + re) / 2.0
    # yaw 代理：鼻子相对双眼中点的横向偏移 / 眼距。0=正对，±0.5≈侧脸
    g["yaw_p"] = float((nose[0] - mid[0]) / (iod + 1e-9))
    # pitch 代理：口到眼中点距离 / 眼距，再和"正对时应有值"比
    g["pitch_p"] = float((ml[1] + mr[1]) / 2.0 - mid[1]) / (iod + 1e-9)
    # frontal：由 yaw/pitch 代理合成的 0–1（不设门槛，只给分）
    g["frontal"] = float(max(0.0, 1.0 - min(1.0, abs(g["yaw_p"]) / 0.55)))
    # 眼睛/嘴的像素尺寸（决定"能不能看清"）
    g["eye_px"] = float(iod * 0.42)
    g["mouth_px"] = float(math.hypot(*(mr - ml)))
    lm = face.get("lm")
    if lm is not None and len(lm) >= 66:
        # 可见性代理：106 点里落在 bbox 内的比例（侧背/遮挡时掉点）
        inside = np.mean((lm[:, 0] > x1 - 0.15 * g["bw"]) & (lm[:, 0] < x2 + 0.15 * g["bw"]) &
                         (lm[:, 1] > y1 - 0.25 * g["bh"]) & (lm[:, 1] < y2 + 0.25 * g["bh"]))
        g["lm_inside"] = float(inside)
        # 眼开合：以双眼 kps 为中心取半径内的点，算纵向/横向展布
        r = max(4.0, iod * 0.22)
        for tag, c in (("L", le), ("R", re)):
            d = np.linalg.norm(lm - c, axis=1)
            sel = lm[d < r]
            if len(sel) >= 3:
                g["eye_h_" + tag] = float(sel[:, 1].max() - sel[:, 1].min())
                g["eye_w_" + tag] = float(sel[:, 0].max() - sel[:, 0].min())
                g["ear_" + tag] = float(g["eye_h_" + tag] / (g["eye_w_" + tag] + 1e-6))
            else:
                g["eye_h_" + tag] = g["eye_w_" + tag] = g["ear_" + tag] = float("nan")
        # 嘴开合：以嘴中心为圆心
        mc = (ml + mr) / 2.0
        d = np.linalg.norm(lm - mc, axis=1)
        sel = lm[d < max(6.0, iod * 0.42)]
        if len(sel) >= 4:
            g["mouth_h"] = float(sel[:, 1].max() - sel[:, 1].min())
            g["mouth_open_px"] = float(g["mouth_h"] / (g["mouth_px"] + 1e-6))
    return g
