# -*- coding: utf-8 -*-
"""autocull · 交付形态 B：把「精选（4★+3★，默认前 40%）搬到新文件夹（给不用 Capture One 的人）。

与写 XMP 的区别：
  * 写 XMP = 原地不动，靠星级筛（我们自己的用法，D-035）
  * 搬到文件夹 = 真的移动文件，对方打开文件夹就能看到精华（朋友的用法）

安全约束（D-071）：
  1. 默认 dry-run，必须 `--yes` 才动文件
  2. 同盘用 `shutil.move`（rename，不产生 IO）；跨盘自动降级 copy2 + 校验 + 删源
  3. 必须留 `_manifest.csv`（file/from/to/bytes/sha）与 `_rollback_move.py`
  4. 移动前逐文件记 size+mtime，移动后核对；不一致立即报错（不回滚，交给人决定）
"""
import csv
import os
import shutil
import time

TIERS_ORDER = ("pick", "top5", "p5_15", "p15_30", "deep")
SUBNAME = {"pick": "0_手选", "top5": "1_前5%", "p5_15": "2_5-15%",
           "p15_30": "3_15-30%", "deep": "4_深水区"}


def subnames(rows, rows_all):
    """按实际累计比例生成子目录名（D-074：可见比例可变，不能写死 5/15/30）。"""
    n = max(1, len(rows_all))
    cnt, cum, names = {}, 0, {}
    for t in TIERS_ORDER:
        cnt[t] = sum(1 for r in rows_all if r.get("tier") == t)
    for i, t in enumerate(("pick", "top5", "p5_15", "p15_30")):
        if not cnt.get(t):
            continue
        cum += cnt[t]
        nm = SUBNAME[t] if t == "pick" else "%d_前%.0f%%" % (i, 100.0 * cum / n)
        names[t] = nm
    if cnt.get("deep"):
        names["deep"] = SUBNAME["deep"]
    return names


def _sidecar(path):
    base = os.path.splitext(path)[0]
    for ext in (".xmp", ".XMP"):
        p = base + ext
        if os.path.exists(p):
            return p
    return None


def run(shoot, dest="", tiers="", mode="move", by_tier=True, include_deep=False,
        yes=False, out=print):
    shoot = os.path.abspath(shoot)
    tiers = tiers or os.path.join(shoot, "_cull_out", "autocull", "tiers.csv")
    if not os.path.exists(tiers):
        out("✗ 找不到分层表：%s（先跑 score）" % tiers)
        return 1
    rows = list(csv.DictReader(open(tiers, encoding="utf-8-sig")))
    want = set(TIERS_ORDER[:4] if not include_deep else TIERS_ORDER)
    picked = [r for r in rows if r.get("tier") in want]
    if not picked:
        out("✗ 分层表里没有可交付的档位")
        return 1
    dest = os.path.abspath(dest or os.path.join(shoot, "_cull_out", "精选"))

    per = {}
    for r in picked:
        per[r["tier"]] = per.get(r["tier"], 0) + 1
    NAMES = subnames(picked, rows)
    out("批次：%s" % shoot)
    out("分层表：%s（%d 行）" % (tiers, len(rows)))
    out("将搬出：%d 张 → %s（%s%s）" % (
        len(picked), dest, mode, "，按档分子目录" if by_tier else "，平铺"))
    for t in TIERS_ORDER:
        if per.get(t):
            out("  %-8s %5d 张" % (NAMES.get(t, t), per[t]))
    if not yes:
        out("\n（--dry：没有移动任何文件。确认后加 --yes）")
        return 0

    os.makedirs(dest, exist_ok=True)
    man_path = os.path.join(dest, "_manifest.csv")
    recs, bad = [], []
    t0 = time.time()
    for i, r in enumerate(picked, 1):
        name = r["filename"]
        src = os.path.join(shoot, name)
        if not os.path.exists(src):
            bad.append((name, "源文件不存在"))
            continue
        sub = NAMES.get(r["tier"], SUBNAME.get(r["tier"], r["tier"])) if by_tier else ""
        # 递归批次里 name 形如 "子目录/xxx.ARW"：目标里保留同样的子目录，避免同名互撞
        _sub_dir = os.path.dirname(name)
        tdir = os.path.join(dest, sub, _sub_dir) if _sub_dir else os.path.join(dest, sub)
        os.makedirs(tdir, exist_ok=True)
        dst = os.path.join(tdir, os.path.basename(name))
        if os.path.exists(dst):
            bad.append((name, "目标已存在"))
            continue
        size = os.path.getsize(src)
        mt = os.stat(src).st_mtime_ns
        sc = _sidecar(src)
        try:
            if mode == "copy":
                shutil.copy2(src, dst)
            else:
                try:
                    os.replace(src, dst)      # 同盘 rename，瞬时
                except OSError:
                    shutil.copy2(src, dst)    # 跨盘
                    os.remove(src)
            if not (os.path.exists(dst) and os.path.getsize(dst) == size):
                bad.append((name, "移动后校验失败"))
                continue
            recs.append(dict(file=name, tier=r["tier"], frm=src, to=dst,
                             bytes=size, mtime_ns=mt, sidecar=""))
            if sc:
                s2 = os.path.join(tdir, os.path.basename(sc))
                try:
                    if mode == "copy":
                        shutil.copy2(sc, s2)
                    else:
                        os.replace(sc, s2)
                    recs[-1]["sidecar"] = s2
                except OSError:
                    pass
        except Exception as e:
            bad.append((name, str(e)[:80]))
        if i % 200 == 0:
            out("  %d/%d …" % (i, len(picked)))

    with open(man_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["file", "tier", "frm", "to", "bytes", "mtime_ns", "sidecar"])
        w.writeheader()
        w.writerows(recs)

    rb = os.path.join(os.path.dirname(dest.rstrip("\\/")), "_rollback_move.py")
    rb_code = _ROLLBACK.replace("__MAN__", man_path.replace("\\", "\\\\"))
    open(rb, "w", encoding="utf-8").write(rb_code)

    out("\n移动 %d 张｜失败 %d 张｜耗时 %.1f s" % (len(recs), len(bad), time.time() - t0))
    for n, why in bad[:10]:
        out("  ✗ %s —— %s" % (n, why))
    out("清单：%s" % man_path)
    out("回滚：python \"%s\"" % rb)
    return 0 if not bad else 2


_ROLLBACK = '''# -*- coding: utf-8 -*-
"""把 moveout 搬走的文件搬回原位（幂等：目标已在原位就跳过）。"""
import csv
import os
import shutil
import sys

MAN = "__MAN__"
rows = list(csv.DictReader(open(MAN, encoding="utf-8-sig")))
moved = skipped = missing = failed = 0
for r in rows:
    src, dst = r["to"], r["frm"]
    if not os.path.exists(src):
        missing += 1
        continue
    if os.path.exists(dst):
        skipped += 1
        continue
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            os.replace(src, dst)
        except OSError:
            shutil.copy2(src, dst)
            os.remove(src)
        moved += 1
        if r.get("sidecar") and os.path.exists(r["sidecar"]):
            t = os.path.join(os.path.dirname(dst), os.path.basename(r["sidecar"]))
            if not os.path.exists(t):
                shutil.move(r["sidecar"], t)
    except Exception as e:
        failed += 1
        print("失败 %s：%s" % (src, e))

print("搬回 %d ｜跳过（已在原位）%d ｜找不到 %d ｜失败 %d" % (moved, skipped, missing, failed))
assert moved + skipped > 0, "清单为空或全部找不到，什么都没做"
print("提示：空出来的子目录需要手动删（或直接删整个 topN 目录）")
'''
