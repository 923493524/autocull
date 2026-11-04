# -*- coding: utf-8 -*-
"""档内次序（D-061）：同一档内部再排一次，让用户不必把整档翻完。

为什么单独做一层
----------------
全局排序分 `E_rank` 在**同一档内部**几乎没有分辨力：
批次C 2★ 档 365 张里，用户点过的 83 张好片 vs 其余 286 张，
`E_rank` 档内 AUC 0.532（等于瞎猜），而"眼睛尺寸 5 量 + 全图锐度 2 量"
的等权分位在档内 AUC **0.699**，前 40%（146 张）就覆盖 66% 的好片。

档内换尺子是安全的：**档位一张不动**，只回答"这一档里先看哪几张"，
所以它不会改变任何星级、也不会把好片推进更低的档。

尺子为什么是这 7 个量
--------------------
来自 14 组 49 张同簇卷子（`out/quiz_result.json`）与批次A独立复核：
`f_eye_w_L` 70.0%、`g_ten`/`g_lapvar` 65.7% 是单指标里最强的，
组合（5 眼睛 + 2 锐度等权）在批次A单选手簇命中 45.4%，随机 24.2%。
3D 姿态、构图网格、对比度归一化在卷子上都低于 60%，不进这把尺子。
"""
from autocull.clusters import BURST_EYE, BURST_SHARP

MEASURES = BURST_EYE + BURST_SHARP


def score(feats, members):
    """一组成员（同一档）内部的 0..1 分：7 个量各自的百分位均值。

    只用成员自己作参照 → 天然是"档内相对"，不受批次/机身尺度影响。
    """
    members = [m for m in dict.fromkeys(members) if m in feats]
    n = len(members)
    if n == 0:
        return {}
    if n == 1:
        return {members[0]: 0.5}
    acc = {m: 0.0 for m in members}
    for key in MEASURES:
        vals = sorted((float(feats[m].get(key) or 0.0), m) for m in members)
        for i, (_, m) in enumerate(vals):
            acc[m] += i / (n - 1)
    return {m: v / len(MEASURES) for m, v in acc.items()}


def marks(feats, band, cfg=None):
    """给每张照片打"档内优先看"标记。

    band: {filename: 星级}（只用到 0..5 的整数）
    返回: (mark, score, info)
      mark  : {filename: 1/0}  —— 1 = 这一档里排前 pct 的，写 C1 绿色标签
      score : {filename: 0..1} —— 档内分（写进 tiers.csv 便于复查）
      info  : {rating: (档内张数, 标记张数)}
    """
    cfg = cfg or {}
    if not cfg.get("enabled", True):
        return {}, {}, {}
    pct = float(cfg.get("pct", 0.40))
    ratings = tuple(cfg.get("ratings", (2,)))
    groups = {}
    for f, r in band.items():
        if r in ratings:
            groups.setdefault(r, []).append(f)
    mark, sc, info = {}, {}, {}
    for r, members in groups.items():
        s = score(feats, members)
        sc.update(s)
        n = len(s)
        k = int(round(n * pct))
        # 并列时按文件名兜底，保证结果可复现
        order = sorted(s, key=lambda f: (-s[f], f))
        for i, f in enumerate(order):
            mark[f] = 1 if i < k else 0
        info[r] = (n, min(k, n))
    return mark, sc, info
