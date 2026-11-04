"""同批 A/B（D-057）：把「你的改判 / 旧分层 / 新分层」摆在一张表上。

为什么需要它：跨批比较没有意义（D-057），唯一准绳是同一批照片在你改过星之后，
算法前后两次给它排的位置有没有更贴近你的判断。这个子命令把那套手工比对固化成一条命令。

用法：
  python -m autocull compare "D:/PHOTO/批次B" --labels bench/set_sz_user_20261103.csv
  python -m autocull compare "D:/PHOTO/批次B" --labels xxx.csv --old-tiers out/tiers_old.csv

标签文件列（任一组合都支持）：
  filename + old_star/new_star   —— 你在 C1 里改星的记录（推荐）
  filename + y_user              —— 1=要好片 / 0=不要
"""
import csv
import os

from . import metrics

# 档位 → 粗粒度位置（0 最低，5 最高）。5★ 手选永远最高。
_RANK = {"top5": 4, "p5_15": 3, "p15_30": 2, "reject": 1, "atmos": 0, "tail": 0}
_LOW = ("tail", "reject", "atmos")        # 我们认为「看不太到」的档
_HIGH = ("top5", "p5_15", "p15_30")       # 「一定会看到」的档


def _load_tiers(path):
    rows = {}
    with open(path, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            rows[r["filename"]] = r
    return rows


def _load_labels(path):
    rows = []
    with open(path, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            fn = (r.get("filename") or "").strip()
            if not fn:
                continue
            o = (r.get("old_star") or "").strip()
            n = (r.get("new_star") or "").strip()
            y = (r.get("y_user") or r.get("y_keep") or "").strip()
            # 优先用 y_user：C1 星级不是有序的偏好刻度（0→1 是"标成废片"，0→5 才是"捞回"），
            # 直接拿星级差会把 81 张糊片当成"升档"（实测 AUC 会算成 0.032）。
            if y != "":
                d = 1 if float(y) >= 1 else -1
            elif o and n:
                d = int(n) - int(o)
            else:
                continue
            if d == 0:
                continue
            rows.append(dict(filename=fn, delta=d, old_star=o, new_star=n, y=y))
    return rows


def _pos(row):
    """档位的位置分；5★ 记 5。"""
    if str(row.get("rating", "")).strip() == "5":
        return 5
    return _RANK.get(row.get("tier", ""), 0)


def _tier_of(row):
    if str(row.get("rating", "")).strip() == "5":
        return "5star"
    return row.get("tier", "?")


def _dist(rows, tiers):
    c = {}
    for r in rows:
        t = _tier_of(tiers[r["filename"]])
        c[t] = c.get(t, 0) + 1
    return c


def _pct(a, b):
    return 0.0 if not b else 100.0 * a / b


def _fmt_dist(d, n):
    order = ("5star", "top5", "p5_15", "p15_30", "reject", "atmos", "tail")
    return " ｜ ".join("%s %d(%.0f%%)" % (k, d.get(k, 0), _pct(d.get(k, 0), n))
                       for k in order if d.get(k, 0))


def run(shoot, labels_path, old_tiers="", out=print):
    new_path = os.path.join(shoot, "_cull_out", "autocull", "tiers.csv")
    if not os.path.exists(new_path):
        out("✗ 没有当前分层表：%s" % new_path)
        return 1
    if not old_tiers:
        cand = os.path.join(shoot, "_cull_out", "autocull", "tiers_prev.csv")
        old_tiers = cand if os.path.exists(cand) else ""
    new = _load_tiers(new_path)
    old = _load_tiers(old_tiers) if old_tiers and os.path.exists(old_tiers) else new
    labels = _load_labels(labels_path)

    out("")
    out("=" * 66)
    out("同批 A/B ｜ %s" % shoot)
    out("  标签：%s（%d 条改判）" % (os.path.basename(labels_path), len(labels)))
    out("  旧分层：%s" % (old_tiers if old is not new else "（无 tiers_prev.csv，旧=新，只作对照）"))
    out("  新分层：%s" % new_path)
    out("=" * 66)

    miss = [r["filename"] for r in labels if r["filename"] not in new]
    if miss:
        out("⚠ %d 条标签在分层表里找不到（文件名对不上？前 3 个：%s）"
            % (len(miss), ", ".join(miss[:3])))
    rows = [r for r in labels if r["filename"] in new]
    if not rows:
        out("✗ 没有可对比的标签")
        return 1

    down = [r for r in rows if r["delta"] < 0]
    up = [r for r in rows if r["delta"] > 0]

    for name, grp, want_low in (("你降档的（该沉下去）", down, True),
                                ("你升档的（该浮上来）", up, False)):
        if not grp:
            continue
        out("")
        out("%s —— %d 张" % (name, len(grp)))
        for tag, tiers in (("旧", old), ("新", new)):
            if tiers is old and old is new:
                continue
            d = _dist(grp, tiers)
            low = sum(d.get(k, 0) for k in _LOW)
            high = sum(d.get(k, 0) for k in _HIGH)
            out("  %s：%s" % (tag, _fmt_dist(d, len(grp))))
            out("     → 落在「一定会看到」的档 %d（%.0f%%）｜落在「看不到」的档 %d（%.0f%%）"
                % (high, _pct(high, len(grp)), low, _pct(low, len(grp))))
        # 位置分变化（+ = 往上走）
        if old is not new:
            mv = [_pos(new[r["filename"]]) - _pos(old[r["filename"]]) for r in grp]
            good = sum(1 for m in mv if (m < 0 if want_low else m > 0))
            bad = sum(1 for m in mv if (m > 0 if want_low else m < 0))
            out("  方向：按你的判断方向移动 %d 张 ｜ 反方向 %d 张 ｜ 没动 %d 张"
                % (good, bad, len(mv) - good - bad))

    # 全局：新旧换档总数与方向
    if old is not new:
        changed = [f for f in new if f in old and _pos(new[f]) != _pos(old[f])]
        out("")
        out("全批换档：%d / %d（%.1f%%）" % (len(changed), len(new), _pct(len(changed), len(new))))

    # E_rank 对「你要/不要」的判别力（同批口径，不跨批比较）
    pos = [float(new[r["filename"]].get("E_rank") or 0) for r in up]
    neg = [float(new[r["filename"]].get("E_rank") or 0) for r in down]
    if pos and neg:
        auc, npos, nneg = metrics.auc(pos, neg)
        out("")
        out("排序分 E_rank 判别（升 %d vs 降 %d）：AUC %.3f" % (npos, nneg, auc))
        out("  读法：0.5=瞎猜；这是「同一批内你的改判」上的判别力，不能与其他批次比较（D-057）。")
    out("")
    return 0
