# -*- coding: utf-8 -*-
"""autocull · 人脸层·开源许可替代引擎（YuNet 检测 + SFace 嵌入）。

为什么存在：`buffalo_l` 权重是「仅限非商业研究」，不能随程序分发。
本引擎的两个模型许可干净、体积小、不需要 onnxruntime/GPU：

    assets/face_detection_yunet_2023mar.onnx      MIT      233 KB
    assets/face_recognition_sface_2021dec.onnx    Apache-2.0  37 MB

能力差异（实测，见 docs/DECISIONS.md D-070）：
  * 只有 5 点关键点，没有 106 点 → eye_w/eye_h/ear/mouth 系列特征缺失（S3 掉 0.01–0.05）
  * embedding 用 SFace（128 维），聚类相似度分布与 ArcFace 不同 → LEAD_COS 用 0.60
  * 检测召回与 buffalo_l 一致度 98.4%，眼距相关 0.93
"""
import os

import cv2
import numpy as np

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
YUNET = os.environ.get("AUTOCULL_YUNET") or os.path.join(
    _HERE, "assets", "face_detection_yunet_2023mar.onnx")
SFACE = os.environ.get("AUTOCULL_SFACE") or os.path.join(
    _HERE, "assets", "face_recognition_sface_2021dec.onnx")

DET_THR = 0.6      # 检测分门限（buffalo 侧 det 门是 0.45/0.70，这里给足召回）
NMS_THR = 0.3
TOP_K = 5000

_D = None
_S = None


def _det():
    global _D
    if _D is None:
        if not os.path.exists(YUNET):
            raise RuntimeError("缺 YuNet 模型：%s" % YUNET)
        _D = cv2.FaceDetectorYN.create(YUNET, "", (320, 320), DET_THR, NMS_THR, TOP_K)
    return _D


def _sf():
    global _S
    if _S is None:
        if not os.path.exists(SFACE):
            raise RuntimeError("缺 SFace 模型：%s" % SFACE)
        _S = cv2.FaceRecognizerSF.create(SFACE, "")
    return _S


def detect(rgb_small, scale=1.0):
    """签名与 faces.detect 完全一致：返回 list[dict](bbox/kps/lm/det/emb)，坐标已换算回原生。"""
    h, w = rgb_small.shape[:2]
    d = _det()
    d.setInputSize((w, h))
    bgr = np.ascontiguousarray(rgb_small[:, :, ::-1])
    _, faces = d.detect(bgr)
    if faces is None:
        return []
    inv = 1.0 / max(scale, 1e-9)
    sf = _sf()
    out = []
    for r in faces:
        x, y, bw, bh = r[0], r[1], r[2], r[3]
        # YuNet 列顺序：右眼 左眼 鼻尖 右嘴角 左嘴角 → 换回 insightface 的 左眼 右眼 鼻 左嘴 右嘴
        kp = np.array([[r[6], r[7]], [r[4], r[5]], [r[8], r[9]],
                       [r[10], r[11]], [r[12], r[13]]], float)
        try:
            v = sf.feature(sf.alignCrop(bgr, r)).ravel().astype(np.float32)
            emb = (v / (float(np.linalg.norm(v)) + 1e-9)).tolist()
        except Exception:
            emb = None
        out.append(dict(
            bbox=np.array([x, y, x + bw, y + bh], float) * inv,
            kps=kp * inv,
            lm=None,                 # 没有 106 点
            det=float(r[14]),
            emb=emb,
        ))
    return out
