# -*- coding: utf-8 -*-
"""把账单写成 alongside XMP（**默认不执行**；必须显式 --yes）。

安全设计（踩过的坑都在这里）：
  · 只写 alongside sidecar，**不动照片、不移动**；
  · 写前把已有 .xmp 备份到 `_cull_out/xmp_backup_before_v18/`（同名不覆盖）；
  · **保留**所有非 AutoCull 的历史标签（XCull15/16/17、XCull4…）；
  · 生成 `_rollback.py`，一键把本批 XMP 恢复到写前状态；
  · 星级：账单内 = 3★（你能用 C1 的 ★3 过滤），reject = 1★，atmos = 0★ 只给标签。

用法（确认后再跑）：
  python tools/write_xmp.py --shoot "D:/PHOTO/<批次>" \
      --bill out/final_bill.csv --reject out/deliver_foshan_full_reject.csv --yes
"""
import argparse
import csv
import json
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ.get("AUTOCULL_OUT") or os.path.join(ROOT, "out")
sys.path.insert(0, ROOT)
from autocull import xmp  # noqa: E402

TPL = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
       '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="autocull">\n'
       '  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
       '    <rdf:Description rdf:about=""\n        xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
       '        xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
       '      <xmp:Rating>{rating}</xmp:Rating>\n      <xmp:Label>{label}</xmp:Label>\n'
       '      <dc:subject><rdf:Bag>\n          <rdf:li>{tag}</rdf:li>{extra}\n'
       '      </rdf:Bag></dc:subject>\n    </rdf:Description>\n  </rdf:RDF>\n</x:xmpmeta>\n'
       '<?xpacket end="w"?>')

# 颜色只有一个含义（D-067）：**不再**按星级复读颜色（4★ 蓝会和"尾段精选蓝"撞车）。
# 绿 = 这一档先看这些（D-061）；蓝 = 尾段精选/深水区。其余一律无色。
LBL = {5: "", 4: "", 3: "", 2: "", 1: "", 0: ""}


def read_list(path, col="filename"):
    if not path or not os.path.exists(path):
        return []
    return [r[col].replace("  [dup]", "").strip()
            for r in csv.DictReader(open(path, encoding="utf-8-sig"))]


def _write(plan, S, bak, a):
    made, backed, adj = [], [], 0
    for fn, _v in plan.items():
        rating, tag = _v[0], _v[1]
        stem = os.path.splitext(fn)[0]
        xp = os.path.join(S, stem + ".xmp")
        old = ""
        if os.path.exists(xp):
            d = os.path.join(bak, stem + ".xmp")   # 备份镜像子目录结构
            if not os.path.exists(d):
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copy2(xp, d)
            # 重要：无论本次是否新备份，只要 backup 里有，就要登记进 restore 列表。
            # 否则重跑一次（backup 已存在）会生成"只删不还原"的回滚脚本。
            _rel = os.path.relpath(d, bak).replace(os.sep, "/")
            if os.path.exists(d) and _rel not in backed:
                backed.append(_rel)
            old = open(xp, encoding="utf-8", errors="ignore", newline="").read()
            if xmp.has_adjustments(old):
                adj += 1
        # 手术式改星：只换 Rating/Label/AutoCull 标签，crs 调整与历史标签原样保留（D-028）
        # strip_old=True 时顺带清掉旧体系留在 dc:subject 里的 XCull15/16/17/4 标签（D-036）
        lbl = _v[2] if len(_v) > 2 else LBL.get(rating, "")
        new = xmp.merge(old, rating, lbl, tag,
                        strip_old=bool(getattr(a, "strip_old", False)))
        with open(xp, "w", encoding="utf-8", newline="") as f:
            f.write(new)
        made.append(os.path.relpath(xp, S).replace(os.sep, "/"))

    # 回滚脚本
    CO = os.path.join(S, "_cull_out")
    os.makedirs(CO, exist_ok=True)
    rb = os.path.join(CO, "_rollback_v18.py")
    tpl = '''# -*- coding: utf-8 -*-
"""把本批 XMP 恢复到写前状态（autocull 生成）。"""
import os, shutil
S = __S__
BAK = __BAK__
MADE = __MADE__
BACKED = __BACKED__
# 1) 删掉本次新建的
n = 0
for r in MADE:
    p = os.path.join(S, r)
    if os.path.exists(p):
        os.remove(p); n += 1
print('删除 ' + str(n))
# 2) 还原备份的
m = 0
for r in BACKED:
    d = os.path.join(BAK, r)
    t = os.path.join(S, r)
    if os.path.dirname(t):
        os.makedirs(os.path.dirname(t), exist_ok=True)
    shutil.copy2(d, t); m += 1
print('还原 ' + str(m))
# 不变量（D-027）：备份目录里实际可还原的文件数，必须等于登记的备份数，否则就是"只删不还原"
expect = sum(1 for r in MADE if os.path.exists(os.path.join(BAK, r)))
assert expect == len(BACKED), (
    '备份目录里有 %d 个可还原文件，却只登记了 %d 个——拒绝回滚' % (expect, len(BACKED)))
assert n + m > 0, '什么都没做：既没删除也没还原，检查参数'
print('已回滚')
'''
    txt = (tpl.replace("__S__", repr(S)).replace("__BAK__", repr(bak))
              .replace("__MADE__", repr(made)).replace("__BACKED__", repr(backed)))
    with open(rb, "w", encoding="utf-8", newline="") as f:
        f.write(txt)
    from collections import Counter
    dist = Counter(v[0] for v in plan.values())
    print("星级分布：" + " ｜ ".join("%d★ %d 张" % (k, dist[k]) for k in sorted(dist, reverse=True)))
    print("写入 %d 个 XMP ｜ 备份 %d 个 ｜ 其中带 C1 调整的 %d 个（调整必须原样保留）→ %s"
          % (len(made), len(backed), adj, bak))
    print("回滚脚本：", rb)



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shoot", required=True)
    ap.add_argument("--bill", default="")
    ap.add_argument("--reject", default="")
    ap.add_argument("--atmos", default="")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--rating-bill", type=int, default=3)
    ap.add_argument("--rating-pick", type=int, default=5, help="手选（bill CSV 里 src=pick）的星级")
    ap.add_argument("--hold", default="", help="未入选未删的片（hold 清单，默认不给）")
    ap.add_argument("--tiers", default="", help="路线 A：tiers_<批次>.csv（filename/rating/tier），全批覆盖写")
    ap.add_argument("--backup-dir", default="", help="备份目录（缺省 _cull_out/xmp_backup_before_v18）")
    ap.add_argument("--rating-hold", type=int, default=2, help="hold 的星级（默认 2）")
    ap.add_argument("--strip-old", action="store_true",
                    help="清掉旧体系（XCull15/16/17/4…）在 dc:subject 里的标签，只留本次 AutoCull")
    a = ap.parse_args()
    if not a.yes:
        sys.exit("拒绝执行：这是写盘操作，必须显式加 --yes（先确认清单再看一遍）")

    S = os.path.abspath(a.shoot)
    CO = os.path.join(S, "_cull_out")
    bak = os.path.abspath(a.backup_dir) if a.backup_dir else os.path.join(CO, "xmp_backup_before_v18")
    os.makedirs(bak, exist_ok=True)

    if a.tiers:
        plan = {}
        for r in csv.DictReader(open(a.tiers, encoding="utf-8-sig")):
            f = r["filename"].strip()
            lbl = ("蓝色" if str(r.get("blue", "")).strip() == "1"
                   else ("绿色" if str(r.get("green", "")).strip() == "1" else ""))
            plan[f] = (int(r["rating"]), "AutoCull:" + r["tier"].strip(), lbl)
        _write(plan, S, bak, a)
        return

    # 读 bill 时区分 src=pick（用户手选）与账单自选，星级不同
    pick = []
    if os.path.exists(a.bill):
        for r in csv.DictReader(open(a.bill, encoding="utf-8-sig")):
            if r.get("src", "").strip() == "pick":
                pick.append(r["filename"].strip())
    bill_all = read_list(a.bill)
    bill = [n for n in bill_all if n not in set(pick)]
    rej = read_list(a.reject)
    atm = read_list(a.atmos)
    hold = read_list(a.hold)
    plan = {}
    for n in pick:
        plan[n] = (a.rating_pick, "AutoCull:pick")
    for n in bill:
        plan[n] = (a.rating_bill, "AutoCull:bill")
    for n in rej:
        plan.setdefault(n, (1, "AutoCull:reject"))
    for n in atm:
        plan.setdefault(n, (0, "AutoCull:atmos"))
    for n in hold:
        plan.setdefault(n, (a.rating_hold, "AutoCull:hold"))
    _write(plan, S, bak, a)


if __name__ == "__main__":
    main()
