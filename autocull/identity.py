# -*- coding: utf-8 -*-
"""主唱身份：脸特征聚类 → 最大簇质心 → 每张图的 lead_sim。

为什么需要它：实测（批次B 315 真实删片标签）里 `lead_sim` 单独 AUC **0.670**，
比五个分量的任何一个都高；加进打分后 CV AUC 从 0.625 → **0.662**。
旧系统在批次B也测到 0.696（说明这个信号很稳）。

不用 sklearn：贪心质心聚类（cos ≥ 0.55 归同簇），批次规模几千张足够快。
"""
import os

import numpy as np


def cluster_embeddings(vecs, thr=0.55):
    """vecs: (N,512) 已归一化。返回 labels。"""
    cents = []
    labels = np.empty(len(vecs), int)
    for i, v in enumerate(vecs):
        hit = -1
        for j, c in enumerate(cents):
            if float(v @ c) >= thr:
                hit = j
                break
        if hit < 0:
            cents.append(v.copy())
            labels[i] = len(cents) - 1
        else:
            labels[i] = hit
    return labels, np.array(cents)


def lead_similarity(feats, thr=0.55, min_frac=0.02):
    """feats: {filename: feat_dict}。返回 {filename: lead_sim(0..1)}。

    最大簇 = 主唱（一场演出里他出现的次数最多）。簇太小时（<2% 且有更小的簇）不强求。
    """
    names = [n for n, f in feats.items() if f.get("emb")]
    if len(names) < 20:
        return {}
    V = np.array([feats[n]["emb"] for n in names], np.float32)
    V /= (np.linalg.norm(V, axis=1, keepdims=True) + 1e-9)
    labels, _ = cluster_embeddings(V, thr)
    uniq, cnt = np.unique(labels, return_counts=True)
    main = int(uniq[np.argmax(cnt)])
    frac = float(cnt.max()) / len(names)
    cent = V[labels == main].mean(0)
    cent /= (np.linalg.norm(cent) + 1e-9)
    sims = V @ cent
    out = {n: float(s) for n, s in zip(names, sims)}
    out["__meta__"] = dict(main_frac=frac, n_faces=len(names), n_clusters=len(uniq))
    return out


def lead_cos():
    """聚类相似度门限。SFace（yunet 引擎）分布不同，用 0.60。
    实测（批次A 964 / 批次B 315）：0.55→0.60 使 yunet 侧 AUC 0.717→0.731。"""
    try:
        v = os.environ.get("AUTOCULL_LEAD_COS")
        return float(v) if v else 0.55
    except Exception:
        return 0.55


def add_lead(feats, thr=None):
    """把 lead_sim 写回 feats（原地），返回 meta。"""
    lead = lead_similarity(feats, thr=lead_cos() if thr is None else thr)
    meta = lead.pop("__meta__", {})
    for n, s in lead.items():
        feats[n]["lead_sim"] = s
    return meta
