# -*- coding: utf-8 -*-
"""把你在 Capture One 里的改星，自动变成标签 + 自动出同批 A/B（F3 / D-075）。

为什么要有它：在这之前，"你在 C1 里改过哪些星"是我手工去比对 LastImporterState.json
和目录库算出来的。这意味着一离开我，闭环就断了 —— 而这个闭环是这个工具唯一能自我变好的途径。

三个数据源（都只读，绝不改 C1 任何文件）：
  1. sidecar  `<批次>/<stem>.xmp` 的 xmp:Rating —— C1「同步元数据」后写回
  2. 目录库   `*.cocatalogdb` 的 ZVARIANTMETADATA.ZBASIC_RATING —— C1 里改星立刻落库
  3. 导入窗口 `%LOCALAPPDATA%\\CaptureOne\\LastImporterState.json` —— 导入时打的星

**为什么必须有快照**：目录库里躺着几个月前的旧评级（批次A那张 300 张 5★ 是旧体系选出来
导入的老数据，不是你的新判断）。没有"改之前"的底片，任何一次读库都会把旧账当新账。
所以 `learn` 第一次跑只做一件事：把当前值冻成快照；之后每次跑都跟最近一份快照比，
只把**变化**当标签。

判方向（与 compare 同一口径，D-060）：星级不是有序偏好刻度 ——
  · 我们给 2★及以上、你改成 4★/5★  → y=1「该往上」（我们埋没了）
  · 我们给 2★及以上、你改成 0★/1★  → y=0「该往下」（我们抬高了）
  · 我们给 0★/1★ 你仍给低星 —— 一致，没信息，跳过
  · 2★↔3★、3★↔2★ 这类中段挪动 —— 是档内偏好，不是档位判断，跳过（会干扰 AUC）

用法：
  python -m autocull learn "D:/PHOTO/批次B"                # 有快照就比对，没有就建快照
  python -m autocull learn "D:/PHOTO/批次B" --snapshot      # 强制重拍快照（覆盖）
  python -m autocull learn "D:/PHOTO/批次B" --baseline <json>
"""
import csv
import glob
import json
import os
import re
import sqlite3
import time

# ---------------------------------------------------------------- 三个数据源
RE_ATTR = re.compile(r'<xmp:Rating\s*=\s*"(-?\d+)"')
RE_ELEM = re.compile(r"<xmp:Rating>\s*(-?\d+)\s*</xmp:Rating>")


def read_sidecars(shoot):
    """{filename: rating}；只读 sidecar，不碰 ARW。"""
    out = {}
    for p in glob.glob(os.path.join(shoot, "*.xmp")):
        stem = os.path.splitext(os.path.basename(p))[0]
        try:
            t = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        m = RE_ATTR.search(t) or RE_ELEM.search(t)
        out[stem + ".ARW"] = int(m.group(1)) if m else 0
    return out


def _rel_tail(shoot):
    """D:/PHOTO/批次B → 'PHOTO\\批次B'（目录库的 ZRELATIVEPATH 就是这个口径）。"""
    p = os.path.abspath(shoot).replace("/", "\\")
    drive, rest = os.path.splitdrive(p)
    return rest.lstrip("\\")


def _norm(s):
    return (s or "").replace("/", "\\").strip("\\").lower()


def catalogs():
    """找出这台机器上全部目录库（排除备份/自动修理副本）。"""
    found = []
    for root in (r"D:/PHOTO", r"C:/Users", r"D:/"):
        if not os.path.isdir(root):
            continue
        try:
            for p in glob.glob(os.path.join(root, "**", "*.cocatalogdb"), recursive=True):
                low = p.lower()
                if "\\备份\\" in low or "_c1_autofix" in low:
                    continue
                found.append(os.path.abspath(p))
        except OSError:
            continue
        if found:          # 找到就不再往更大范围扫
            break
    return sorted(set(found), key=lambda p: -os.path.getmtime(p))


def read_catalogs(shoot, out=print):
    """{filename: rating}，只取与本批次路径对得上的行。"""
    tail = _norm(_rel_tail(shoot))
    hit = {}
    mapped = unmapped = 0
    for db in catalogs():
        try:
            c = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
            q = """select p.ZRELATIVEPATH, i.ZIMAGEFILENAME, m.ZBASIC_RATING
                   from ZVARIANTMETADATA m
                   join ZVARIANT v on m.ZLAYER = v.ZDEFAULTLAYER
                   join ZIMAGE i on v.ZIMAGE = i.Z_PK
                   left join ZPATHLOCATION p on i.ZIMAGELOCATION = p.Z_PK"""
            for rel, fn, rating in c.execute(q):
                if rating is None or not fn:
                    continue
                if tail and tail in _norm(rel):
                    hit[fn] = int(rating)
                    mapped += 1
                else:
                    unmapped += 1
        except sqlite3.Error:
            continue
    if mapped:
        out("  目录库：%d 张有评级（另有 %d 行属于别的文件夹，跳过）" % (mapped, unmapped))
    else:
        out("  目录库：本批次没有评级（%d 行其他文件夹）" % unmapped)
    return hit


def read_importer(shoot):
    """导入窗口里打的星：{'AdjustedVariants': {'<id>@D:\\PHOTO\\<批次>\\x.ARW': {...}}}"""
    p = os.path.join(os.environ.get("LOCALAPPDATA", ""), "CaptureOne", "LastImporterState.json")
    if not os.path.exists(p):
        return {}
    try:
        d = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    tail = _norm(_rel_tail(shoot))
    hit = {}
    for k, v in (d.get("AdjustedVariants") or {}).items():
        path = k.split("@", 1)[1] if "@" in k else ""
        if tail not in _norm(path):
            continue
        fn = os.path.splitext(os.path.basename(path))[0] + ".ARW"
        r = (v or {}).get("Rating")
        if r is not None:
            hit[fn] = int(r)
    return hit


def collect(shoot, out=print):
    """合并三源：sidecar < 目录库 < 导入窗口（越靠后越接近"你最后一次动手"）。"""
    snap = read_sidecars(shoot)
    n_side = len(snap)
    cat = read_catalogs(shoot, out)
    imp = read_importer(shoot)
    snap.update(cat)
    snap.update(imp)
    if imp:
        out("  导入窗口：%d 张有评级" % len(imp))
    return snap, dict(sidecar=n_side, catalog=len(cat), importer=len(imp))


# ---------------------------------------------------------------- 快照
def snap_dir(shoot):
    d = os.path.join(shoot, "_cull_out", "autocull", "learn")
    os.makedirs(d, exist_ok=True)
    return d


def latest_snapshot(shoot):
    c = sorted(glob.glob(os.path.join(snap_dir(shoot), "snap_*.json")))
    return c[-1] if c else ""


def channels(shoot, out=print):
    """三个来源分开读（不合并）—— 快照按通道各自存，比对时各通道自己跟自己比。

    为什么要分通道：目录库里可能躺着几个月前的旧评级（批次A那 300 张 5★ 是旧体系
    导入的）。如果快照先把三源合并成一份"当前星级"，那 300 张的旧值会把我们写进
    sidecar 的新值盖掉，日后任何动作都按 5★ 去比 → 造出假标签。
    分通道存以后，没动过的行在 base 和 now 里一模一样，天然等于"没变化"。
    """
    side = read_sidecars(shoot)
    cat = read_catalogs(shoot, out)
    imp = read_importer(shoot)
    return dict(sidecar=side, catalog=cat, importer=imp)


def take_snapshot(shoot, out=print):
    ch = channels(shoot, out)
    if not any(ch.values()):
        out("✗ 一张评级都没读到，快照没有意义")
        return ""
    p = os.path.join(snap_dir(shoot), "snap_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
    merged = {}
    for name in ("catalog", "importer", "sidecar"):
        merged.update(ch[name])
    json.dump(dict(ts=time.strftime("%Y-%m-%d %H:%M:%S"), shoot=os.path.abspath(shoot),
                   info={k: len(v) for k, v in ch.items()},
                   channels=ch, ratings=merged),
              open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    out("✓ 快照已存：%s" % p)
    for name, cn in (("sidecar 照片旁边的 .xmp", "sidecar"), ("目录库 Capture One", "catalog"),
                     ("导入窗口", "importer")):
        d = ch[cn]
        if not d:
            out("  %s：0 张" % name)
            continue
        dist = {}
        for r in d.values():
            dist[r] = dist.get(r, 0) + 1
        out("  %s：%d 张 ｜ %s" % (name, len(d), " ｜ ".join(
            "%d★ %d" % (k, dist[k]) for k in sorted(dist, reverse=True))))
    return p


# ---------------------------------------------------------------- 比对 → 标签
def baseline_from_tiers(shoot):
    """没有快照时的"改之前"：tiers.csv 里我们写进去的星级（比读盘更准 —— 盘上可能已经是改后的）。"""
    p = os.path.join(shoot, "_cull_out", "autocull", "tiers.csv")
    if not os.path.exists(p):
        return {}
    out = {}
    for r in csv.DictReader(open(p, encoding="utf-8-sig")):
        try:
            out[r["filename"]] = int(r["rating"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def classify(old, now):
    """(up, down, same, skip) —— 只有"方向明确"的变化算标签，见文件头。"""
    return _cmp_channel("sidecar", old, now, set())


def _cmp_channel(name, old_ch, now_ch, taken):
    """单个通道内部比：返回 (up, down, same, skip)，并登记已认领的文件名。"""
    up, down, same, skip = [], [], 0, 0
    for fn, r in now_ch.items():
        o = old_ch.get(fn)
        if o is None or fn in taken:
            skip += 1
            continue
        if r == o:
            same += 1
            continue
        if r >= 4:                      # 升：你把它抬到"要"的档（含 0★/1★ 里捞回来 —— 那是误埋/误删）
            up.append((fn, o, r))
            taken.add(fn)
        elif r <= 1 and o >= 2:
            down.append((fn, o, r))
            taken.add(fn)
        else:
            skip += 1
    return up, down, same, skip


def diff(shoot, baseline="", out=print):
    base_path = baseline or latest_snapshot(shoot)
    have_snap = bool(base_path and os.path.exists(base_path))
    base = json.load(open(base_path, encoding="utf-8")) if have_snap else {}
    base_ch = base.get("channels")
    if have_snap and base_ch:
        stamp = "快照 %s（%s）三通道各自比" % (os.path.basename(base_path), base.get("ts", "?"))
    elif have_snap:
        base_ch = dict(sidecar=base.get("ratings") or {})
        stamp = "快照 %s（%s，旧格式只存合并值）" % (os.path.basename(base_path), base.get("ts", "?"))
    else:
        base_ch = dict(sidecar=baseline_from_tiers(shoot))
        stamp = "tiers.csv 里我们写进去的星级（还没有快照，只看 sidecar）"
        if not base_ch["sidecar"]:
            out("✗ 既没有快照也没有 tiers.csv —— 先跑一次 run/score")
            return 1

    now_ch = channels(shoot, out) if have_snap else dict(sidecar=read_sidecars(shoot))
    if not have_snap:
        cat = read_catalogs(shoot, out)
        imp = read_importer(shoot)
        if cat or imp:
            out("  ⚠ 本次只采信 sidecar（%d 张）—— 目录库 %d 张、导入窗口 %d 张的外部评级先不当作改判。"
                % (len(now_ch["sidecar"]), len(cat), len(imp)))
            out("    想连它们一起算：先 `learn --snapshot` 建立基线，之后你改完星再跑一次。")

    # 通道优先级：sidecar（C1 同步写回，最像"刚改的"）> 导入窗口 > 目录库
    taken = set()
    up, down, same, skip = [], [], 0, 0
    per_ch = []
    for name in ("sidecar", "importer", "catalog"):
        o_ch = base_ch.get(name) or {}
        n_ch = now_ch.get(name) or {}
        if not o_ch and not n_ch:
            continue
        u, d, sm, sk = _cmp_channel(name, o_ch, n_ch, taken)
        up += u; down += d; same += sm; skip += sk
        per_ch.append((name, len(n_ch), len(u), len(d), sm))
    now_n = len(set().union(*[set(v) for v in now_ch.values()])) if now_ch else 0

    out("")
    out("=" * 66)
    out("C1 改星 → 标签 ｜ %s" % shoot)
    out("  改之前：%s" % stamp)
    out("  读到 %d 张 ｜ 没变 %d ｜ 有方向的变化 %d（升 %d / 降 %d）｜ 无效变化 %d"
        % (now_n, same, len(up) + len(down), len(up), len(down), skip))
    for name, n, u, d, sm in per_ch:
        tag = {"sidecar": "sidecar", "catalog": "目录库", "importer": "导入窗口"}.get(name, name)
        out("    %-6s %4d 张 ｜ 升 %d ｜ 降 %d ｜ 没变 %d" % (tag, n, u, d, sm))
    out("=" * 66)
    if not up and not down:
        out("   这次没有可比的变化。你在 C1 里改完星记得保存（目录库会自动落库，")
        out("   或者「图像 → 同步元数据」把星级写回 sidecar）。")
        out("")
        return 0

    tpath = os.path.join(shoot, "_cull_out", "autocull", "tiers.csv")
    tier = {}
    if os.path.exists(tpath):
        for r in csv.DictReader(open(tpath, encoding="utf-8-sig")):
            tier[r["filename"]] = r

    lab = os.path.join(shoot, "_cull_out", "autocull", "learn",
                       "labels_%s.csv" % time.strftime("%Y%m%d_%H%M%S"))
    with open(lab, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["filename", "old_star", "new_star", "y_user", "tier", "rank", "pct", "E_rank"])
        for grp, y in ((up, 1), (down, 0)):
            for fn, o, r in sorted(grp):
                t = tier.get(fn, {})
                w.writerow([fn, o, r, y, t.get("tier", ""), t.get("rank", ""),
                            t.get("pct", ""), t.get("E_rank", "")])
    out("✓ 标签已存：%s（%d 条）" % (lab, len(up) + len(down)))

    # 摆在同一张表上看：你升的片子我们放在第几档
    for name, grp in (("你升的（我们埋没了）", up), ("你降的（我们抬高了）", down)):
        if not grp:
            continue
        cnt = {}
        for fn, _o, _r in grp:
            t = (tier.get(fn) or {}).get("tier", "（不在分层表）")
            cnt[t] = cnt.get(t, 0) + 1
        out("")
        out("  %s —— %d 张 ｜ 我们当时给的档位：%s" % (name, len(grp), " ｜ ".join(
            "%s %d" % (k, v) for k, v in sorted(cnt.items(), key=lambda kv: -kv[1]))))

    from . import compare
    compare.run(shoot, lab, out=out)
    return 0


def run(shoot, baseline="", snapshot=False, out=print):
    out("")
    out("C1 反馈闭环 ｜ %s" % shoot)
    if snapshot:
        return 0 if take_snapshot(shoot, out) else 1
    return diff(shoot, baseline, out)
