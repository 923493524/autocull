# -*- coding: utf-8 -*-
"""脸好不好看（D-085）：把"眼睛够大够清、脸区够锐"做成一条排序尺子。

为什么需要
----------
D-061 的档内尺子（眼 5 量 + 全图锐度）在用户实测里"3★绿 比 4★ 更好看"，
量出来也对：3★绿 的眼像素 59.1 / 眼距 141 / g_lapvar 0.0067 全面高于 4★ 的
51.9 / 124 / 0.0050 —— 只有 E_rank 更高。
根因：E_rank 的最大权重是 S3 五官 0.25（正脸度/眼开合/嘴型），
而用户判"好看"用的是**脸够不够大、够不够清**。两把尺子不同。

这条尺子怎么来的（`out/face_ruler_probe{,2,3}.py`，三批真实标签）
-------------------------------------------------------------
候选 7 组，在 厦门（424 手选）/ 批次B 315（留 151）/ 批次A（355 手选）上比 AUC：

    尺子                                    厦门     批次B     批次A
    只有眼 5 量                             0.617    0.613    0.700
    只有脸区锐度                            0.560    0.664    0.570
    眼5 + 脸区锐度 − 两逆                   0.661    0.685    0.740
    眼5 + 脸区锐度 − 两逆 + 全图锐度(本尺子) 0.660    0.715    0.729

与 E_rank 按 0.7:0.3 混合后（带 lead，见 config.FACE["w"]）：
    厦门 0.6411 → 0.6616 ｜ 批次B 0.6426 → 0.6827 ｜ 批次A 0.7381 → 0.7524
覆盖（前 280 张里捞到的正样本比例）：批次A 10.7% → 13.2%、批次B 23.0% → 31.8%；
厦门略有下降（9.6% → 8.8%），但看前 585 张基本持平（16.2% → 15.9%）。

为什么不是"只用这把尺子"
------------------------
w=1.0 时批次B 0.715/批次A 0.729 更高、厦门 0.660 略低，但三批覆盖都变差
（厦门 4.4%、批次A 9.6%），说明 E_rank 里"是不是他想要的瞬间"仍有独立信息。
0.3 是三批都不亏的点，多调一格收益就消失。
"""
from . import config as CFG

# 越大越好的量
UP = ("f_eye_w_L", "f_eye_w_R", "f_eye_h_L", "f_eye_h_R", "f_eye_px",
      "fc_ten", "fc_lapvar", "g_ten", "g_lapvar")
# 越小越好的量
DOWN = ("fc_blk_ratio", "fc_aniso")


def _cfg():
    fc = getattr(CFG, "FACE", None) or {}
    return {
        "w": float(fc.get("w", 0.30)),
        "up": tuple(fc.get("up") or UP),
        "down": tuple(fc.get("down") or DOWN),
        "enabled": bool(fc.get("enabled", True)),
    }


def score(feats, pool, up=None, down=None):
    """池内百分位均值（0..1，越大越好看）。并列用平均秩，结果可复现。

    feats: {filename: feat_dict}；pool: 参与排序的成员列表。
    缺失的量自动跳过；缺一半以上仍给出值（用已算的量平均），避免整张归零。
    """
    c = _cfg()
    up = tuple(up or c["up"])
    down = tuple(down or c["down"])
    pool = [n for n in dict.fromkeys(pool) if n in feats]
    if not pool:
        return {}
    acc = {n: 0.0 for n in pool}
    used = 0
    for key in up + down:
        vals = [(float(feats[n][key]), n) for n in pool
                if isinstance(feats[n].get(key), (int, float))]
        if len(vals) < 2:
            continue
        used += 1
        vals.sort()
        m = len(vals)
        i = 0
        while i < m:
            j = i
            while j + 1 < m and vals[j + 1][0] == vals[i][0]:
                j += 1
            rank = (i + j) / 2.0 / (m - 1)
            if key in down:
                rank = 1.0 - rank
            for t in range(i, j + 1):
                acc[vals[t][1]] += rank
            i = j + 1
    if not used:
        return {n: 0.5 for n in pool}
    return {n: acc[n] / used for n in pool}


def blend(feats, pool, erank, w=None):
    """把脸尺子按 w 混进 E_rank（0..100 同量纲）。erank 缺失的成员按 0 处理。"""
    c = _cfg()
    if not c["enabled"]:
        return {n: float(erank.get(n, 0.0)) for n in pool}
    w = c["w"] if w is None else float(w)
    fr = score(feats, pool)
    return {n: (1.0 - w) * float(erank.get(n, 0.0)) + w * 100.0 * fr.get(n, 0.5)
            for n in pool}
