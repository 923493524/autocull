# -*- coding: utf-8 -*-
"""autocull · 单张特征提取（Tier A + Tier B）。

所有量测在原生预览分辨率上做；全局量测在 1024 长边的灰度图上做（够用且快）。
产出扁平 dict，键名带前缀：g_ = 全局、f_ = 主体脸、e_ = 眼部、x_ = 曝光/屏幕。
"""
import json
import os
import time

import numpy as np
from PIL import Image

from . import faces as FACES
from . import imaging as IM

DET_LONG = 1280


def _clause(d):
    return {k: (None if (isinstance(v, float) and not np.isfinite(v)) else v) for k, v in d.items()}


# ---------------------------------------------------------------- 主脸选择
# 602 背景：原来"框最大的那张脸就是主体"，在批次B TJT09754 上选错——检出一张
# 560×432 的假脸（det 0.52、眼距只有 79px，脸框宽得离谱），面积比真脸
# （307×417、det 0.80、眼距 145px）大，于是主体被判成假脸 → S1 31 / S3 0 → 0★，
# 而真脸明显清晰可用。规则改成：先剔除"框宽与眼距严重不成比例且置信度不高"的伪脸，
# 再在剩下的里面取面积最大；一个都不剩时退回全部（宁可选错也不能没有主体）。
def _iod(d):
    k = d.get("kps")
    try:
        return float(np.linalg.norm(np.asarray(k[0], float) - np.asarray(k[1], float)))
    except Exception:
        return 0.0


def _plausible(d):
    b = d.get("bbox")
    try:
        b = np.asarray(b, float).ravel()
        bw = max(1.0, float(b[2]) - float(b[0]))
    except Exception:
        bw = 1.0
    # 真脸眼距通常 ≥ 0.18×脸框宽（正脸 0.4–0.5，侧脸 0.2 左右）；
    # 伪脸常见"框很大但五官几乎重合"。置信度高的（≥0.70）一律放行，避免误杀侧脸。
    return (_iod(d) / bw >= 0.18) or (d.get("det", 0.0) >= 0.70)


def _pick_main(det):
    cand = [d for d in det if d.get("det", 0.0) >= 0.45] or det
    pool = [d for d in cand if _plausible(d)] or cand
    return max(pool, key=lambda f: (f["bbox"][2] - f["bbox"][0]) * (f["bbox"][3] - f["bbox"][1]))


def extract_one(path, base=None):
    t0 = time.time()
    _name = (os.path.relpath(path, base).replace(os.sep, "/") if base
             else os.path.basename(path))
    out = dict(filename=_name)
    im, meta = IM.load_preview(path)
    W, H = im.size
    out.update(w=W, h=H, src=meta["src"])
    # EXIF（零额外成本，从预览的 EXIF 子 IFD 读）：**不参与打分**，
    # 只给场景自动判断用（profiles.infer）。实测批内留删区分力 0.47–0.55。
    _ex = meta.get("exif") or {}
    for _k in ("shutter", "fnum", "iso", "focal"):
        out["ex_" + _k] = _ex.get(_k)
    out["ex_model"] = _ex.get("model")
    out["ex_dt"] = _ex.get("dt")

    # ---------- 全局（1024 长边）----------
    sc = DET_LONG / max(W, H)
    small = im.resize((max(1, int(W * sc)), max(1, int(H * sc))), Image.LANCZOS) if sc < 1 else im
    gs = IM.to_gray(small)
    for k, v in IM.sharp_metrics(gs).items():
        out["g_" + k] = v
    for k, v in IM.exposure_stats(gs).items():
        out["x_" + k] = v
    out["x_grid"], _ = IM.grid_strength(gs)

    # ---------- 人脸 ----------
    rgb_small = IM.to_rgb(small)
    det = FACES.detect(rgb_small, scale=(small.size[0] / float(W)))
    out["n_faces"] = len(det)
    if not det:
        out["elapsed_s"] = time.time() - t0
        return _clause(out)
    main = _pick_main(det)
    geom = FACES.geometry(main, W, H)
    for k, v in geom.items():
        out["f_" + k] = v
    out["f_n_others"] = len(det) - 1
    if main.get("emb"):
        out["emb"] = main["emb"]

    # ---------- 原生分辨率：脸框内锐度（含背景，作上下文）----------
    x1, y1, x2, y2 = main["bbox"]
    bw, bh = x2 - x1, y2 - y1
    px = max(8, int(0.18 * max(bw, bh)))
    cx1, cy1 = int(max(0, x1 - px)), int(max(0, y1 - px))
    cx2, cy2 = int(min(W, x2 + px)), int(min(H, y2 + px))
    if cx2 - cx1 >= 24 and cy2 - cy1 >= 24:
        crop = im.crop((cx1, cy1, cx2, cy2))
        fc = IM.to_gray(crop)
        for k, v in IM.sharp_metrics(fc).items():
            out["f_" + k] = v
        for k, v in IM.exposure_stats(fc).items():
            out["f_x_" + k] = v
        out["f_crop_px"] = int(min(crop.size))

        # ---------- 原生分辨率：**脸部核心区**锐度（不含背景）----------
        # 关键：18% padding 的框会把 LED 屏/摩尔纹带进来，屏幕纹理一高 acut 反而假高。
        # 核心区只用 5 点 kps 围出的眉眼–嘴区域，杜绝背景污染。
        kps0 = main.get("kps")
        iod0 = geom.get("iod") or 0.0
        if kps0 is not None and iod0 > 6:
            le, re_, nose, ml, mr = kps0[0], kps0[1], kps0[2], kps0[3], kps0[4]
            cx1c = int(max(0, min(le[0], re_[0]) - 0.55 * iod0))
            cx2c = int(min(W, max(le[0], re_[0]) + 0.55 * iod0))
            cy1c = int(max(0, min(le[1], re_[1]) - 0.55 * iod0))
            cy2c = int(min(H, max(ml[1], mr[1]) + 0.35 * iod0))
            if cx2c - cx1c >= 20 and cy2c - cy1c >= 20:
                ccrop = IM.to_gray(im.crop((cx1c, cy1c, cx2c, cy2c)))
                smc = IM.sharp_metrics(ccrop)
                for k, v in smc.items():
                    out["fc_" + k] = v
                outc = IM.exposure_stats(ccrop)
                out["fc_x_hot_pct"] = outc["hot_pct"]
                out["fc_x_dark_pct"] = outc["dark_pct"]
                out["fc_x_luma"] = outc["luma"]

        # ---------- 原生分辨率：双眼区锐度（景深最敏感的地方）----------
        kps = main.get("kps")
        iod = geom.get("iod") or 0.0
        if kps is not None and iod > 6:
            r = int(max(6, iod * 0.42))
            for tag, c in (("L", kps[0]), ("R", kps[1])):
                ex1, ey1 = int(max(0, c[0] - r)), int(max(0, c[1] - r))
                ex2, ey2 = int(min(W, c[0] + r)), int(min(H, c[1] + r))
                if ex2 - ex1 >= 10 and ey2 - ey1 >= 10:
                    ec = IM.to_gray(im.crop((ex1, ey1, ex2, ey2)))
                    sm = IM.sharp_metrics(ec)
                    out["e_acut_" + tag] = sm["acut"]
                    out["e_lapvar_" + tag] = sm["lapvar"]
                    out["e_contrast_" + tag] = sm["contrast"]
                else:
                    out["e_acut_" + tag] = None
            if out.get("e_acut_L") is not None and out.get("e_acut_R") is not None:
                # 双眼较差者：构图/对焦没过眼时时这个低
                out["e_acut_min"] = min(out["e_acut_L"], out["e_acut_R"])
                out["e_acut_ratio"] = (min(out["e_acut_L"], out["e_acut_R"]) /
                                       (max(out["e_acut_L"], out["e_acut_R"]) + 1e-9))

    out["elapsed_s"] = time.time() - t0
    return _clause(out)


def _done_names(out_path):
    """已完成的文件名（**失败行不算**，否则续跑永远跳过它 —— D-089 北京批 1451 张）。"""
    done = set()
    if not os.path.exists(out_path):
        return done
    for line in open(out_path, encoding="utf-8"):
        try:
            r = json.loads(line)
            if r.get("error"):
                continue
            done.add(r["filename"])
        except Exception:
            pass
    return done


def run(paths, out_path, resume=True, base=None):
    done = _done_names(out_path) if resume else set()
    def _nm(p):
        return (os.path.relpath(p, base).replace(os.sep, "/") if base
                else os.path.basename(p))
    todo = [p for p in paths if _nm(p) not in done]
    print("extract: 总 %d，已做 %d，待做 %d" % (len(paths), len(done), len(todo)), flush=True)
    n_err = 0
    consec = 0
    t0 = time.time()
    with open(out_path, "a", encoding="utf-8") as f:
        for i, p in enumerate(todo, 1):
            r = None
            for attempt in (1, 2, 3):
                try:
                    r = extract_one(p, base=base)
                    consec = 0
                    break
                except Exception as e:
                    msg = str(e)
                    # 北京批 1451 张连续 CUDA 700（illegal memory access）：
                    # 上下文一崩，后面每张都报同样的错，不重建会话就一路空转到结束（D-089）。
                    hard = ("CUDA failure" in msg) or ("cudaError" in msg) or ("onnxruntime" in msg.lower())
                    if hard and attempt == 1:
                        print("  ⚠ 引擎异常，重建会话后重试 %s：%s" % (os.path.basename(p), msg[:80]), flush=True)
                        FACES.reset()
                        continue
                    if hard and attempt == 2:
                        print("  ⚠ GPU 仍失败 → 本张起改用 CPU 跑完剩余", flush=True)
                        FACES.use_cpu()
                        continue
                    n_err += 1
                    consec += 1
                    r = dict(filename=_nm(p), error=msg[:200])
                    print("  ERR", os.path.basename(p), msg[:120], flush=True)
                    break
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            if consec >= 20:
                raise RuntimeError(
                    "连续 %d 张失败（%s）——已保留进度，修好后重跑即可续跑" % (consec, (r.get("error") or "")[:100]))
            if i % 25 == 0 or i == len(todo):
                el = time.time() - t0
                print("  %d/%d  %.2f s/张  预计剩余 %.1f min"
                      % (i, len(todo), el / i, (len(todo) - i) * el / i / 60), flush=True)
    print("extract 完成：%d 张，失败 %d，用时 %.1f min"
          % (len(todo), n_err, (time.time() - t0) / 60), flush=True)
    return out_path
