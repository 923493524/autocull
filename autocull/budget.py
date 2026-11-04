"""budget —— "你愿意看多少张" → "能覆盖到多少要的片"（D-063）。

尾段救不回来（D-063：换尺子实测 0.670 vs 0.675），所以唯一的真杠杆是
**可见档放多大**。这个模块只做算术，不改任何打分：

  C1 里按星级降序看 → 先 4★ 整档、再 3★ 整档、再 2★……
  所以"看前 N 张"= 4★ 全部 + 3★ 全部 + 2★ 按 rank 取前若干张。
  （注意：簇内次序重排后 rank 不再与档位单调，必须按 档→rank 两级排序，不能直接取 rank 前 N。）

给定 N 就能算出：要看几档、每档几张、能捞回多少你真正要的片。
"""
import csv
import os

# C1 里按星降序翻页的可见顺序（5★ 本批为空，见 D-039）
VISIBLE = ("top5", "p5_15", "p15_30")
_STAR = {"top5": 4, "p5_15": 3, "p15_30": 2, "tail": 0, "reject": 1, "atmos": 0}
HIDDEN = ("tail", "atmos", "reject")


def _rows(tiers_csv):
    """读 tiers.csv，按 档位顺序 → rank 排序（这是 C1 里的实际翻阅顺序）。"""
    order = {t: i for i, t in enumerate(VISIBLE + HIDDEN)}
    out = []
    with open(tiers_csv, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            try:
                r["rank"] = int(float(r.get("rank") or 0))
            except ValueError:
                r["rank"] = 0
            out.append(r)
    out.sort(key=lambda r: (order.get(r["tier"], 9), r["rank"]))
    return out


def read_picks(path):
    """标签 CSV → 要的片文件名集合。支持 y_keep / y_user / y_bad 列。"""
    if not path or not os.path.isfile(path):
        return set()
    with open(path, encoding="utf-8-sig") as fh:
        rd = csv.DictReader(fh)
        cols = rd.fieldnames or []
        key = "filename" if "filename" in cols else (cols[0] if cols else "")
        pos = None
        for c in ("y_keep", "y_user", "y_good", "y"):
            if c in cols:
                pos = c
                break
        neg = "y_bad" if "y_bad" in cols else None
        got = set()
        for r in rd:
            ok = True
            if pos and str(r.get(pos, "")).strip() not in ("1", "1.0", "True", "true"):
                ok = False
            if neg and str(r.get(neg, "")).strip() in ("1", "1.0"):
                ok = False
            if ok:
                got.add(os.path.basename(str(r.get(key, "")).strip()))
    return got


def _prefix(rows, n):
    """前 n 张（按 C1 翻阅顺序）→ [(tier, 实际看几张, 该档共几张)]。"""
    cuts, left = [], n
    for t in VISIBLE:
        csize = sum(1 for r in rows if r["tier"] == t)
        take = min(csize, max(0, left))
        if take:
            cuts.append((t, take, csize))
        left -= take
    return cuts


def _seen(rows, n):
    """前 n 张的文件名集合。"""
    got, left = set(), n
    for t in VISIBLE:
        seg = [r["filename"] for r in rows if r["tier"] == t]
        got |= set(seg[:max(0, left)])
        left -= len(seg)
        if left <= 0:
            break
    return got


def run(shoot, n=None, picks="", cover=None, out=print):
    tiers = os.path.join(shoot, "_cull_out", "autocull", "tiers.csv")
    if not os.path.isfile(tiers):  # 兼容旧位置
        tiers = os.path.join(shoot, "_cull_out", "tiers.csv")
    if not os.path.isfile(tiers):
        out("找不到 tiers.csv：先跑 python -m autocull score %r" % shoot)
        return 2
    rows = _rows(tiers)
    total = len(rows)
    pk = read_picks(picks)
    sizes = {t: sum(1 for r in rows if r["tier"] == t) for t in _STAR}
    vis = sum(sizes[t] for t in VISIBLE)
    vis_names = {r["filename"] for r in rows if r["tier"] in VISIBLE}
    out("批次 %s ｜ 共 %d 张" % (shoot, total))
    out("  可见（C1 里 4★/3★/2★）：%d 张（%.1f%%）｜ 4★ %d ｜ 3★ %d ｜ 2★ %d"
        % (vis, 100.0 * vis / max(1, total), sizes["top5"], sizes["p5_15"], sizes["p15_30"]))
    out("  不可见：0★ 尾段 %d + 氛围 %d ｜ 1★ 建议删除 %d"
        % (sizes["tail"], sizes["atmos"], sizes["reject"]))
    if not pk:
        out("  （没给 --picks 标签，只能报张数，不能报覆盖率）")
    else:
        inside = len(pk & vis_names)
        out("  你标为要的 %d 张：可见档内 %d（%.0f%%）｜ 埋在下半段 %d"
            % (len(pk), inside, 100.0 * inside / max(1, len(pk)), len(pk) - inside))
    out("")
    out("  愿意看多少张 → 要看几档 → 捞回多少" if pk else "  愿意看多少张 → 要看几档")
    cand = [x for x in (300, 500, 800, 1000, 1200, 1500, 2000, 3000) if x <= vis]
    if n:
        cand.append(int(n))
    if cover and pk:
        for x in range(100, vis + 1, 100):
            if len(pk & _seen(rows, x)) >= cover * len(pk):
                cand.append(x)
                out("  （目标覆盖 %.0f%% 需要看到 %d 张）" % (100 * cover, x))
                break
    seen = set()
    for x in sorted(cand):
        if x in seen:
            continue
        seen.add(x)
        cuts = " + ".join("%d★ %d/%d" % (_STAR[t], k, c) for t, k, c in _prefix(rows, x))
        line = "  %6d 张（≈%3.0f 分钟）｜ %s" % (x, x * 1.5 / 60, cuts)
        if pk:
            hit = len(pk & _seen(rows, x))
            line += " ｜ 覆盖 %d/%d = %.0f%%" % (hit, len(pk), 100.0 * hit / max(1, len(pk)))
        out(line)
    out("")
    out("  注：耗时按 C1 网格翻页 1.5 s/张 估；能看到的片上界 = %d 张（全部可见档）；再往后就是尾段，D-063 证明排序在那里失效。" % vis)
    return 0
