# -*- coding: utf-8 -*-
"""autocull · 评测指标（不依赖 sklearn，纯 numpy）。"""
import numpy as np


def auc(pos, neg):
    """AUC = P(正样本分 > 负样本分)，含 ties 的 Mann-Whitney。"""
    pos = np.asarray([x for x in pos if x is not None and np.isfinite(x)], float)
    neg = np.asarray([x for x in neg if x is not None and np.isfinite(x)], float)
    if len(pos) < 3 or len(neg) < 3:
        return float("nan"), len(pos), len(neg)
    a = np.concatenate([pos, neg])
    r = np.argsort(np.argsort(a, kind="mergesort"), kind="mergesort") + 1.0
    # 平均秩处理 ties
    _, inv, cnt = np.unique(a, return_inverse=True, return_counts=True)
    sums = np.zeros(len(cnt)); np.add.at(sums, inv, r)
    r = (sums / cnt)[inv]
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))), len(pos), len(neg)


def spearman(x, y):
    x = np.asarray(x, float); y = np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 5:
        return float("nan")
    rx = np.argsort(np.argsort(x)) + 1.0
    ry = np.argsort(np.argsort(y)) + 1.0
    return float(np.corrcoef(rx, ry)[0, 1])


def ndcg_at(score, rel, k):
    """rel 为 0/1 相关性；返回 NDCG@k。"""
    s = np.asarray(score, float); r = np.asarray(rel, float)
    ok = np.isfinite(s)
    s, r = s[ok], r[ok]
    order = np.argsort(-s)[:k]
    gains = 2 ** r[order] - 1
    disc = 1.0 / np.log2(np.arange(2, len(order) + 2))
    dcg = float((gains * disc).sum())
    ideal = np.sort(r)[::-1][:k]
    idcg = float(((2 ** ideal - 1) / np.log2(np.arange(2, len(ideal) + 2))).sum())
    return dcg / idcg if idcg > 0 else float("nan")


def rec_at(score, rel, k):
    s = np.asarray(score, float); r = np.asarray(rel, float)
    ok = np.isfinite(s); s, r = s[ok], r[ok]
    order = np.argsort(-s)[:k]
    return float(r[order].sum() / max(1, r.sum()))


def lift_at_k(score, rel, k):
    """Lift@K = 前 K 张里的好片浓度 ÷ 全体好片浓度。1.0 = 没用，3.0 = 好片浓度 3 倍。"""
    s = np.asarray(score, float); r = np.asarray(rel, float)
    ok = np.isfinite(s); s, r = s[ok], r[ok]
    base = float(r.mean()) if len(r) else 0.0
    if base <= 0:
        return float("nan")
    order = np.argsort(-s)[:k]
    return float(r[order].mean() / base)


def pr_at(score, rel, k):
    s = np.asarray(score, float); r = np.asarray(rel, float)
    ok = np.isfinite(s); s, r = s[ok], r[ok]
    order = np.argsort(-s)[:k]
    return float(np.mean(r[order]))
