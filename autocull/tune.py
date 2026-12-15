# -*- coding: utf-8 -*-
"""autocull · 用一批"手选"标签，量一量当前排序/分档的效率（D-090）。

用法：
    python -m autocull tune <批次目录> --labels bench/set_bj_picks81.csv

它只读 tiers.csv + feat.jsonl，不写任何 XMP、不改 tiers。
输出：
  1. 当前分档（4★/3★）覆盖了多少手选、平均每命中要看几张
  2. 不同脸权重 w 下「看前 K 张能捞回多少」的曲线（挑最佳 w）
  3. 建议：把 4★/3★ 边界放在哪，能把"每命中要看几张"压到最低
"""
import csv
import json
import os

from . import facerank, metrics


def read_labels(path):
    """labels csv：第一列/ filename 列 = 文件名，y_keep/y_user/y_good/y/y_bad = 1/0。"""
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    pos, neg = set(), set()
    for r in rows:
        fn = (r.get("filename") or r.get("Filename") or r.get("file") or "").strip()
        if not fn:
            continue
        y = None
        for k in ("y_keep", "y_user", "y_good", "y", "y_bad"):
            if k in r and str(r[k]).strip() != "":
                y = str(r[k]).strip().lower()
                break
        if y is None:
            continue
        if y in ("1", "true", "yes", "y"):
            pos.add(fn)
        elif y in ("0", "false", "no", "n"):
            neg.add(fn)
    return pos, neg


def load(shoot):
    b = os.path.join(shoot, "_cull_out", "autocull")
    feats = {}
    for line in open(os.path.join(b, "feat.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if not r.get("error"):
            feats[r["filename"]] = r
    rows = list(csv.DictReader(open(os.path.join(b, "tiers.csv"), encoding="utf-8-sig")))
    return feats, rows


def _pct_rank(pool, val):
    """≥ 某值的比例（1 = 最高）。用平均秩处理并列。"""
    order = sorted(pool, key=lambda n: -val[n])
    out = {}
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and val[order[j + 1]] == val[order[i]]:
            j += 1
        r = 1.0 - (i + j) / 2.0 / max(1, len(order) - 1)
        for k in range(i, j + 1):
            out[order[k]] = r
        i = j + 1
    return out


def run(shoot, labels_path, out=print, ks=None, ws=(0.0, 0.3, 0.5, 0.7, 1.0)):
    feats, rows = load(shoot)
    pos, _neg = read_labels(labels_path)
    pool = [r["filename"] for r in rows if r["tier"] not in ("reject", "atmos", "pick")]
    tier_of = {r["filename"]: r["tier"] for r in rows}
    er = {r["filename"]: float(r["E_rank"] or 0) for r in rows}
    N = len(pool)
    P = pos & set(pool)
    if not P:
        out("✗ 标签里没有一张落在排序池里（标签与文件名对不上？）")
        return 1
    out("批次 %s ｜ 池 %d 张 ｜ 手选 %d 张（其中池内 %d）" % (shoot, N, len(pos), len(P)))

    # 1) 当前分档
    out("\n[当前分档]")
    for t, name in (("top5", "4★"), ("p5_15", "3★")):
        ns = [n for n in pool if tier_of.get(n) == t]
        hit = len(set(ns) & P)
        out("  %s %5d 张 → 命中 %2d/%d = %5.1f%% ｜ 密度 %.2f%% ｜ 每命中 %.1f 张"
            % (name, len(ns), hit, len(P), 100.0 * hit / len(P),
               100.0 * hit / max(1, len(ns)), len(ns) / max(1, hit)))
    both = [n for n in pool if tier_of.get(n) in ("top5", "p5_15")]
    hb = len(set(both) & P)
    out("  4★+3★ %5d 张 → 命中 %2d/%d = %5.1f%% ｜ 密度 %.2f%% ｜ 每命中 %.1f 张"
        % (len(both), hb, len(P), 100.0 * hb / len(P),
           100.0 * hb / max(1, len(both)), len(both) / max(1, hb)))

    # 2) 脸权重 w：看前 K 张能捞回多少
    fr = facerank.score(feats, pool)
    if ks is None:
        ks = sorted({int(round(N * x)) for x in (0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40)})
    out("\n[看前 K 张的捞回率]  （行=脸权重 w，列=K / 命中 / 每命中要看几张）")
    hdr = "  w    AUC    " + "  ".join("K=%-5d" % k for k in ks)
    out(hdr)
    best = None
    for w in ws:
        val = {n: (1 - w) * er.get(n, 0) + w * 100 * fr.get(n, 0.5) for n in pool}
        a = metrics.auc([val[n] for n in P], [val[n] for n in pool if n not in P])[0]
        order = sorted(pool, key=lambda n: -val[n])
        cells = []
        for k in ks:
            hit = sum(1 for n in order[:k] if n in P)
            cells.append("%2d/%4.1f%%" % (hit, 100.0 * hit / len(P)))
        out("  %.1f  %.4f  " % (w, a) + "  ".join(cells))
        if best is None or a > best[0]:
            best = (a, w, val)
    out("  → 最佳脸权重 w=%.1f（AUC %.4f）" % (best[1], best[0]))

    # 3) 建议边界：给定每命中可接受的张数，看 K 放哪
    order = sorted(pool, key=lambda n: -best[2][n])
    out("\n[建议 4★ 边界]（按最佳 w 排序，看前 K 张的命中）")
    for frac in (0.10, 0.125, 0.15, 0.175, 0.20, 0.25, 0.30, 0.35, 0.40):
        k = int(round(N * frac))
        hit = sum(1 for n in order[:k] if n in P)
        out("  4★ 取池内前 %5.1f%%（%4d 张）→ 捞到 %2d/%d = %5.1f%% ｜ 每命中 %.1f 张"
            % (100.0 * frac, k, hit, len(P), 100.0 * hit / len(P), k / max(1, hit)))
    return 0
