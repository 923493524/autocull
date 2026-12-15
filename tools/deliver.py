# -*- coding: utf-8 -*-
"""交付层：把打分变成两份清单（reject / bill），并跑交付前自检。

设计（D-001/D-007）：
  · reject = 只删"明显不能要"的尾巴（尾部门一票否决 + 极低分），必须可解释；
  · bill   = 剩下的排好序，交给人复核；不做"★5=直接可用"的承诺；
  · atmos  = 无脸/主体极小的舞台片单独一条清单，不混进人脸排序；
  · 自检   = 不许整段清零、覆盖不许有大洞；不过就不许交付。

用法：
  python tools/deliver.py foshan_full --top 400 --reject-floor 25
  python tools/deliver.py foshan_full --dry        # 只出清单，不写任何 XMP
"""
import argparse
import csv
import numpy as np
import json
import os
import re
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 输出目录可由环境变量指定（autocull.cli 会把每个批次的产物放进 <批次>/_cull_out/autocull/）
OUT = os.environ.get("AUTOCULL_OUT") or os.path.join(ROOT, "out")
sys.path.insert(0, ROOT)

from autocull import components as C
from autocull import facerank
from autocull import tierrank
from autocull import clusters
from autocull import penalty as PEN
from autocull import identity
from autocull import config as CFG      # ★ 模块属性访问：场景档案会原地改写这些对象

GAP = 50          # 连续多少帧没有入选 = 一段黑洞（用户口径）


def frame_no(fn):
    m = re.findall(r"(\d+)", os.path.splitext(fn)[0])
    return int(m[-1]) if m else -1


def load(tag):
    # 批次化：autocull.cli 用 AUTOCULL_FEAT 直接指向 <批次>/_cull_out/autocull/feat.jsonl
    fp = os.environ.get("AUTOCULL_FEAT") or os.path.join(OUT, "feat_%s.jsonl" % tag)
    if not os.path.exists(fp):
        sys.exit("缺少特征文件：%s" % fp)
    d = {}
    for line in open(fp, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("filename") and not r.get("error"):
            d[r["filename"]] = r
    return d


def reason(sc, f, floor):
    """给 reject 一个可解释的理由（只报第一个命中的）。"""
    if sc.get("channel") == "atmos":
        return ""
    R = CFG.RULES
    if not R.get("reject_enabled", True):
        return ""       # 未校准档案：只排序，绝不删（G3）
    for k, cond, txt in (
        ("S1", sc["S1"] < R["reject_s1"], "无可用主体"),
        ("S2", sc["S2"] < R["reject_s2"], "主体不可用（虚焦/拖影/没有一处清楚）"),
        ("S4", sc["S4"] < R["reject_s4"], "光不可用（死黑/死白/剪影/屏幕洗光）"),
        ("E", sc["E"] < max(floor, R["reject_floor"]), "综合分过低"),
    ):
        if cond:
            return txt
    return ""


# ---------------- 人话理由（纯呈现层，不改任何阈值/打分） ----------------
def _g(v, d=1, unit=""):
    if v is None:
        return "—"
    return ("%." + str(d) + "f" + unit) % v


def _pc(v, d=1):
    if v is None:
        return "—"
    return ("%." + str(d) + "f%%") % (100.0 * v)


def _worst(sub, order):
    cand = [(k, sub.get(k)) for k in order if isinstance(sub.get(k), (int, float))]
    if not cand:
        return None
    return min(cand, key=lambda kv: kv[1])[0]


def _why_s1(sc, f):
    """主体为什么不够用：只报最痛的那一项。"""
    k = _worst((sc.get("_detail") or {}).get("S1", {}), ("det", "size", "iod", "view", "lm"))
    if k is None:
        return "没有任何人脸量测（检测失败 / 太小）"
    txt = {"det": "检出置信只有 %s" % _g(f.get("f_det"), 2),
           "size": "脸只占 %s" % _pc(f.get("f_area"), 2),
           "iod": ("几乎没有人脸（眼距 %s px）" % _g(f.get("f_iod"), 0)
                   if (f.get("f_iod") or 0) < 20 else
                   "主体太远（眼距 %s px）" % _g(f.get("f_iod"), 0)),
           "view": "侧/背身（yaw %s）" % _g(f.get("f_yaw_p"), 2),
           "lm": "五官出框（在框内 %s）" % _pc(f.get("f_lm_inside"), 0)}[k]
    return txt + "（S1 %s）" % _g(sc.get("S1"), 0)


def _why_s2(sc, f):
    k = _worst((sc.get("_detail") or {}).get("S2", {}), ("cons", "aniso", "eacut", "ctx"))
    if k is None:
        return "没有任何锐度量测（脸区/眼区都没取到）"
    txt = {"cons": "只有局部一小块在焦（对焦比 %s）" % _g(f.get("fc_blk_ratio")),
           "aniso": "拖影（各向异性 %s）" % _g(f.get("fc_aniso"), 2),
           "eacut": "眼区糊（眼区对焦 %s）" % _g(f.get("e_acut_min"), 3),
           "ctx": "整张发虚（脸区对焦 %s）" % _g(f.get("f_acut"), 3)}[k]
    return txt + "（S2 %s）" % _g(sc.get("S2"), 0)


def _why_s4(sc, f):
    k = _worst((sc.get("_detail") or {}).get("S4", {}), ("silhouette", "luma", "hot", "dark", "grid"))
    if k is None:
        return "没有任何光的量测"
    txt = {"silhouette": "逆光剪影（脸区亮度只有 %s）" % _g(f.get("fc_x_luma", f.get("f_x_luma")), 0),
           "luma": ("过曝（脸区亮度 %s）" % _g(f.get("fc_x_luma", f.get("f_x_luma")), 0)
                    if (f.get("fc_x_luma", f.get("f_x_luma")) or 0) > 118 else
                    "过暗（脸区亮度 %s）" % _g(f.get("fc_x_luma", f.get("f_x_luma")), 0)),
           "hot": "高光炸了 %s" % _pc(f.get("fc_x_hot_pct", f.get("f_x_hot_pct")), 1),
           "dark": "死黑 %s" % _pc(f.get("fc_x_dark_pct", f.get("f_x_dark_pct")), 1),
           "grid": "屏幕洗光（屏格 %s）" % _g(f.get("x_grid"), 0)}[k]
    return txt + "（S4 %s）" % _g(sc.get("S4"), 0)


def why_text(sc, f, rej_reason=None):
    """一句话说清'为什么被删'或'好在哪'。**只读已有量，不参与任何决策**。

    分支顺序与 reason() 完全一致，保证理由列和这一列不自相矛盾。
    """
    if sc.get("channel") == "atmos":
        bits = ["整体锐度 " + _g(f.get("g_lapvar"), 4), "对比 " + _g(f.get("g_contrast"), 2)]
        if f.get("x_grid") is not None:
            bits.append("屏格 " + _g(f.get("x_grid"), 0))
        return "氛围片｜" + "｜".join(bits)

    if rej_reason:
        if "无可用主体" in rej_reason:
            return _why_s1(sc, f)
        if "主体不可用" in rej_reason:
            return _why_s2(sc, f)
        if "光不可用" in rej_reason:
            return _why_s4(sc, f)
        return "综合分低：S1 %s / S2 %s / S4 %s（E %s）" % (
            _g(sc.get("S1"), 0), _g(sc.get("S2"), 0), _g(sc.get("S4"), 0), _g(sc.get("E"), 0))

    # 账单行：先说好在哪，再点名需要注意的轴
    bits = ["对焦比 " + _g(f.get("fc_blk_ratio")), "眼距 " + _g(f.get("f_iod"), 0) + "px"]
    if f.get("f_frontal") is not None:
        bits.append("正脸 " + _g(f.get("f_frontal"), 2))
    if sc.get("S3", 100) < 45:
        bits.append("表情弱")
    weak = []
    if sc.get("S4", 100) < 55:
        weak.append("光偏弱")
    if sc.get("S2", 100) < 55:
        weak.append("清晰度勉强")
    if sc.get("S1", 100) < 55:
        weak.append("主体偏小/偏侧")
    return "｜".join(bits) + ("　⚠ " + "/".join(weak) if weak else "")


# ---------------- 路线 A：全批 6 档星级（D-030） ----------------
TIER_OF_RATING = {5: "pick", 4: "top5", 3: "p5_15", 2: "p15_30", 1: "reject", 0: "tail"}


def emit_tiers(a, feats, sc, face, atmos):
    """把全批切成 6 档，输出 out/tiers_<tag>.csv（每张一行，包含全部照片）。

    分档依据（实测，见 docs/GRILL_A.md）：
      0–5% 手选密度 3.10x ｜ 5–15% 2.84x ｜ 15–30% 1.63x ｜ 30%+ 0.63x（低于随机）
    → 30% 是"值得看"的下界，再往后翻没有意义。
    """
    picks = set()
    if a.picks:
        picks = {r["filename"].strip() for r in csv.DictReader(open(a.picks, encoding="utf-8-sig"))}
        picks &= set(sc)
    # 1) 硬门 → reject
    rej = {n: reason(sc[n], feats[n], a.reject_floor) for n in face}
    rej = {n: r for n, r in rej.items() if r}
    # 2) 氛围通道补光闸门（D-030）：高光炸了的不算氛围片
    hot, atm = {}, []
    for n in atmos:
        # 三种过曝证据（任一命中）：整幅高光像素 >2%、脸区亮度 >150、脸区高光 >2%
        # 只用 x_hot_pct 会漏掉 4152（它整幅 0.85%，但脸区亮度 178、脸区高光 4.6%）
        xh = feats[n].get("x_hot_pct") or 0.0
        fl = feats[n].get("fc_x_luma") or 0.0
        fh = feats[n].get("fc_x_hot_pct") or 0.0
        ht = CFG.RULES.get("atmos_hot") or {}
        # 未校准档案（ht 为空）不做这条闸门：光规则是演唱会标定的，别处会误伤
        if ht and (xh > ht["xh"] or fl > ht["fl"] or fh > ht["fh"]):
            hot[n] = "光不可用（过曝：整幅高光 %.1f%%／脸区亮度 %.0f）" % (100.0 * xh, fl)
        else:
            atm.append(n)
    rej.update(hot)
    # 3) 手标必留：从 reject 里拿回
    _rescue = sorted(set(rej) & picks)
    for n in _rescue:
        rej.pop(n, None)
    # 4) 排序池 = 人脸通道里既没被删也不是手选的（手选直接 5★，不该占 4★ 名额）
    # 风景档案（ATMOS_STARS）：氛围通道也进排序池——它本来就没有人脸通道
    _cand = face + (atmos if CFG.ATMOS_STARS else [])
    pool = [n for n in _cand if n not in rej and n not in picks]
    # P0″（D-053）：尾罚。只把「明确不合格」的往下压，不给清晰度加分。
    # 必须在这里做：百分位要用**本批排序池**的分布，score_row 单张算不出。
    _pen, _pinfo = PEN.penalize(pool, feats, CFG.PEN)
    # D-085：排序分掺入"脸好不好看"（眼睛大小 + 脸区锐度 + 全图锐度，池内百分位）。
    # 用户实测"3★绿 比 4★ 更好看"——E_rank 五官权重压过清晰度，这里给它 30% 的席位。
    _er = {n: float(sc[n].get("E_rank", sc[n]["E"])) for n in pool}
    # --face-w：单批把脸尺子权重调高（用户要"眼睛越大越好"的批次用）
    _fw = float(getattr(a, "face_w", 0) or 0) or float(CFG.FACE.get("w", 0.30))
    _mix = facerank.blend(feats, pool, _er, _fw)
    if CFG.FACE.get("enabled", True):
        print("  [排序] E_rank 与脸尺子按 %.0f:%.0f 混合" % (100 * (1 - _fw), 100 * _fw))
    for n in pool:
        sc[n]["E_mix"] = round(_mix[n], 3)
    def _key(n):
        return -(_mix[n] + _pen.get(n, 0.0))
    pool.sort(key=_key)
    # 分簇：既给限流用，也给"簇内次序"用（必须先于分档）
    lab, cstats = clusters.build(feats, gap_s=CFG.CLUSTER.get("gap_s", 2.0),
                                 cos=CFG.CLUSTER.get("cos", 0.75), shoot=a.shoot)
    # D-058：簇间用 E_rank+尾罚（不动），簇内换「眼睛尺寸 + 全图锐度」。
    # 做法是把每个簇的成员在**自己占据的那些槽位**里重排 —— 一档的总张数一张都不变。
    pool, _moved = clusters.reorder_slots(pool, lab, feats, CFG.BURST.get("enabled", True))
    if _moved:
        print("  [簇内次序] %d 个簇内部重排（不动档位总数）" % _moved)
    N = len(pool)
    # 目录切点（D-064）：用户翻目录定"从第几张开始不要"，线上按分层层级给星，
    # 线下直接 1★（建议删除，tag AutoCull:cutoff 与规则 reject 区分）。
    _cut = int(round(N * a.cut_at)) if getattr(a, "cut_at", 0.0) else 0
    _kept = _cut if _cut else N
    # 比例按**保留区内部**算：4★/3★/2★ 仍是最值得看的前 5%/15%/30%，只是基数变小
    # --visible-pct P：把"可见 30%"整体缩放成 P%（三档按 5:10:15 等比缩放，D-074）
    _T = dict(CFG.TIERS)
    _pv = float(getattr(a, "visible_pct", 0) or 0)
    _simple = bool((getattr(CFG, "SIMPLE", None) or {}).get("enabled", False))
    if _pv and not _simple:
        _base = sum(_T.values()) or 0.30
        _k = (_pv / 100.0) / _base
        _T = {kk: vv * _k for kk, vv in _T.items()}
        print("  [可见比例] %.0f%% → 4★ 前 %.1f%% ｜ 3★ %.1f–%.1f%% ｜ 2★ %.1f–%.1f%%" % (
            _pv, _T["top5"] * 100, _T["top5"] * 100, (_T["top5"] + _T["p5_15"]) * 100,
            (_T["top5"] + _T["p5_15"]) * 100, (_T["top5"] + _T["p5_15"] + _T["p15_30"]) * 100))
    n4 = int(round(_kept * _T["top5"]))
    n3 = n4 + int(round(_kept * _T["p5_15"]))
    n2 = n3 + int(round(_kept * _T["p15_30"]))
    band = {}
    _caps = {} if a.no_cluster_cap else dict(CFG.CLUSTER.get("cap") or {})
    _tkey = {4: "top5", 3: "p5_15", 2: "p15_30"}
    _cnt, capped, cidx, nat = {}, {}, {}, {}
    _prom = set()
    if _simple:
        # D-088：档位 = **全批的百分比**，且每簇名额与簇大小相称（autocull/simple.py）
        from autocull import simple as _simplemod
        _cfg = CFG.SIMPLE
        _tot = max(1, _kept)
        _p4 = float(getattr(a, "top4_pct", None) or _cfg.get("top4", 0.20) or 0.0)
        _p3 = float(_cfg.get("band3", 0.20) or 0.0)
        if _pv and (_p4 + _p3) > 0:
            # --visible-pct 在四档模式下也必须真的生效（D-092）：
            # 按 4★:3★ 原比例缩放，使 4★+3★ = 可见比例（40% → 原样 20%+20%）
            _ks = (_pv / 100.0) / (_p4 + _p3)
            _p4, _p3 = _p4 * _ks, _p3 * _ks
            print("  [简化·可见比例] %.0f%% → 4★ 前 %.1f%% ｜ 3★ %.1f–%.1f%%" % (
                _pv, 100 * _p4, 100 * _p4, 100 * (_p4 + _p3)))
        _n4 = int(round(_tot * _p4)) if _p4 else n4
        _n3end = _n4 + (int(round(_tot * _p3)) if _p3 else (n3 - n4))
        _q = dict(_cfg.get("quota") or {})
        _qon = bool(_q.get("enabled", True)) and not a.no_cluster_cap
        band, _bi = _simplemod.bands(pool, lab, _n4, _n3end, _q, enabled=_qon)
        for n in pool:
            nat[n] = band[n]
            cidx[n] = _bi["cidx"].get(n, 0)
        n4, n3 = _bi["got4"], _bi["got4"] + _bi["got3"]
        print("  [简化] 目标 4★ = 全批 %.0f%% ≈ %d 张 ｜ 3★ = %.0f–%.0f%% ｜ 实得 4★ %d ｜ 3★ %d"
              % (100 * _p4, _n4, 100 * _p4, 100 * (_p4 + _p3), _bi["got4"], _bi["got3"]))
        if _qon:
            print("  [连拍名额] 每簇上限 = 簇张数 × %.2f（下限 %d、上限 %d）→ 大簇多给、小簇少给"
                  "（配额补位 %d 张）"
                  % (float(_q.get("frac", 0.35)), int(_q.get("lo", 1)), int(_q.get("hi", 8)),
                     _bi["fill4"] + _bi["fill3"]))
    else:
        _caps = {} if a.no_cluster_cap else dict(CFG.CLUSTER.get("cap") or {})
        for i_, n in enumerate(pool):
            t = 4 if i_ < n4 else (3 if i_ < n3 else (2 if i_ < n2 else 0))
            nat[n] = t
            c = lab.get(n)
            j = _cnt.get(("idx", c), 0) + 1
            _cnt[("idx", c)] = j
            cidx[n] = j
            while t >= 2:
                k = _caps.get(_tkey[t])
                if not k or _cnt.get((c, t), 0) < k:
                    break
                t -= 1
                capped[n] = True
            if t < 2:
                t = 0
            else:
                _cnt[(c, t)] = _cnt.get((c, t), 0) + 1
            band[n] = t
    if _cut:
        for n in pool[_cut:]:
            band[n] = "cut"
        print("  [目录切点] 排序池 %d 张，第 %d 张（%.1f%%）以下判 1★ 不要" % (N, _cut, 100.0 * _cut / N))
    # 尾段精选（D-067）：用户要求"一切在 C1 里搞定，不另起文件夹"，所以不建目录，
    # 改成把尾段里最值得看的 10% 提到 2★ 并标蓝色（C1 里筛「2★+蓝」= 深水区）。
    _dpct = getattr(a, "deep_pct", None)
    if getattr(a, "no_deep", False):
        _dpct = 0.0
    if _dpct is None:
        _dpct = CFG.DEEP.get("pct", 0.0) if CFG.DEEP.get("enabled", True) else 0.0
    if _simple:
        _dpct = 0.0          # 简单模式不要深水区（那会多出「2★+蓝」这一组）
    deep = set()
    _tailc = [n for n in pool[_cut or 0:] if band.get(n) == 0]
    if _dpct > 0 and _tailc:
        _dsc = tierrank.score(feats, _tailc)
        _dk = int(round(len(_tailc) * _dpct))
        deep = set(sorted(_tailc, key=lambda n: (-_dsc.get(n, 0.0), n))[:_dk])
        for n in deep:
            band[n] = CFG.DEEP.get("rating", 2)
        print("  [尾段精选] 尾段 %d 张取前 %.0f%% = %d 张提到 2★ 并标%s（C1 里筛「2★+%s」看深水区）"
              % (len(_tailc), 100.0 * _dpct, len(deep), CFG.DEEP.get("label", "蓝色"), CFG.DEEP.get("label", "蓝色")))
    # 档内次序（D-061）：档位不动，只在每一档内部再排一次，给"先看哪几张"打标
    if _simple:
        _tm, _tsc, _tinfo = {}, {}, {}
    else:
        _tm, _tsc, _tinfo = tierrank.marks(
            feats, {k: v for k, v in band.items() if v != "cut" and k not in deep}, CFG.TIERMARK)
    rows = []
    for n in sc:
        if n in picks:
            r, tier = 5, "pick"
        elif n in rej:
            r, tier = 1, "reject"
        elif n in band:
            if band[n] == "cut":
                r, tier = 1, "cutoff"
            elif n in deep:
                r, tier = CFG.DEEP.get("rating", 2), "deep"
            else:
                r, tier = band[n], TIER_OF_RATING[band[n]]
        else:
            r, tier = 0, "atmos"
        rows.append((n, r, tier))
    rankof_pre = {n: i + 1 for i, n in enumerate(pool)}
    # 理由：pick/atm 单独说，reject 说原因，排序档说好在哪
    whyof = {}
    for n, r, tier in rows:
        if tier == "reject":
            whyof[n] = why_text(sc[n], feats[n], rej.get(n))
        elif tier == "atmos":
            whyof[n] = why_text(sc[n], feats[n])
        elif tier == "cutoff":
            whyof[n] = "目录切点以下（池内第 %d/%d，%.0f%%）：你翻目录时判定这条线往后不要" % (
                rankof_pre.get(n, 0), N, 100.0 * rankof_pre.get(n, 0) / max(1, N))
        elif tier == "pick":
            whyof[n] = "你的手选（工具分 E_rank %.1f，池内第 %d）" % (
                sc[n].get("E_rank", 0), (pool.index(n) + 1) if n in set(pool) else -1)
        else:
            whyof[n] = why_text(sc[n], feats[n])
            if capped.get(n):
                whyof[n] += "｜同簇第 %d 张，本簇在 %d★ 档已满 %s 张，降一档" % (
                    cidx[n], {4: 4, 3: 3, 2: 2}.get(nat.get(n, 0), nat.get(n, 0)),
                    _caps.get(_tkey.get(nat.get(n, 0), "")) or "-")
    for n in _pinfo:
        if n in whyof and not capped.get(n):
            whyof[n] += PEN.why_suffix(n, sc[n].get("E_rank", 0.0), _pinfo, CFG.PEN)
    rankof = {n: i + 1 for i, n in enumerate(pool)}

    # ---- 不变量 ----
    bad = []
    if len(rows) != len(sc):
        bad.append("行数 %d ≠ 特征数 %d" % (len(rows), len(sc)))
    if len({n for n, _, _ in rows}) != len(sc):
        bad.append("有重复文件名")
    if picks and any(dict((n, r) for n, r, _ in rows)[n] != 5 for n in picks):
        bad.append("手选里有人不是 5★")
    if picks:
        got = sum(1 for _, r, _ in rows if r == 5 and _ == "pick")
        print("  手选 %d 张，全部落 5★：%s" % (len(picks), "是" if got == len(picks) else "否"))
    for t in ("reject", "atmos"):
        sset = {n for n, _, tt in rows if tt == t}
        if sset & picks:
            bad.append("%s 与手选重叠" % t)
    for b in bad:
        print("  ⚠ " + b)
    if bad and not a.dry:
        sys.exit("分层不变量被破坏，已中止（--dry 可查看问题）")

    p = a.out_tiers or os.path.join(OUT, "tiers_%s.csv" % a.tag)
    order = {"pick": 0, "top5": 1, "p5_15": 2, "p15_30": 3, "deep": 4, "cutoff": 5, "reject": 6, "atmos": 7, "tail": 8}
    with open(p, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["filename", "rating", "tier", "rank", "pct", "E_rank", "why", "cluster", "cidx", "pen",
                    "t_score", "green", "blue", "E_mix"])
        for n, r, tier in sorted(rows, key=lambda x: (order[x[2]], -(sc[x[0]].get("E_mix", sc[x[0]].get("E_rank", 0))) if x[2] in ("top5", "p5_15", "p15_30") else 0, x[0])):
            rk = rankof.get(n, -1)
            w.writerow([n, r, tier, rk, round(100.0 * rk / max(1, N), 2) if rk > 0 else "",
                        round(sc[n].get("E_rank", sc[n]["E"]), 1), whyof[n],
                        lab.get(n) or "", cidx.get(n) or "",
                        round(_pen.get(n, 0.0), 1) if _pen.get(n, 0.0) else "",
                        round(_tsc[n], 3) if n in _tsc else "", _tm.get(n, ""),
                        1 if n in deep else "", round(sc[n].get("E_mix", 0), 3)])

    # ---- 报告 ----
    import collections
    print("")
    print("品味版本 %s ｜ 排序池 %d（人脸 %d）｜ 手选 %d ｜ 光闸门移出氛围 %d 张"
          % (__import__("autocull.config", fromlist=["x"]).TASTE_VERSION, N, len(face), len(picks), len(hot)))
    if _rescue:
        print("（%d 张手选原本在 reject，已标 5★：%s）" % (len(_rescue), _rescue[:6]))
    if _pen and any(v < 0 for v in _pen.values()):
        _np_ = sum(1 for v in _pen.values() if v < 0.0)
        print("  尾罚 %d 张（全图偏虚/拖影，只扣分不加分）｜ 最重 %.1f 分" % (_np_, -min(_pen.values())))
    if _tinfo:
        print("  [档内次序] " + " ｜ ".join(
            "%d★ 档 %d 张里标前 %d 张优先看" % (r, tot, k) for r, (tot, k) in sorted(_tinfo.items())))
    cnt = collections.Counter(t for _, _, t in rows)
    if cstats:
        print("  连拍簇 %d（%s 模式，多张簇 %d，最大 %d）｜ 限流降档 %d 张｜上限 %s"
              % (cstats["n_clusters"], {"time": "拍摄时间", "mtime": "文件时间(mtime 兜底)"}.get(cstats["mode"], "帧号+脸嵌入"),
                 cstats["n_multi"], cstats["max_size"], len(capped),
                 "/".join(str(_caps.get(k, "-")) for k in ("top5", "p5_15", "p15_30"))))
    cum = 0
    for t, lab, n in (("pick", "5★ 手选", cnt["pick"]), ("top5", "4★ 前 5%", cnt["top5"]),
                      ("p5_15", "3★ 5–15%", cnt["p5_15"]), ("p15_30", "2★ 15–30%", cnt["p15_30"]),
                      ("deep", "2★ 尾段精选(蓝)", cnt["deep"]),
                      ("reject", "1★ reject", cnt["reject"]), ("atmos", "0★ 氛围", cnt["atmos"]),
                      ("tail", "0★ 尾段", cnt["tail"])):
        if _simple:
            lab = {"top5": "4★ 先看", "p5_15": "3★ 接着看", "p15_30": "2★",
                   "deep": "2★ 深水", "reject": "1★ 建议删", "atmos": "0★ 氛围", "tail": "0★ 其余"}.get(t, lab)
        cum += n
        print("  %-12s %5d 张   累计 %5d" % (lab, n, cum))
    if picks:
        # 诊断（不参与决策）：如果把"你的手选"也当成普通照片参与排序，它们会落在哪一档。
        # 这个数说明"工具的推荐与你的人工选择重合多少"，比覆盖率更能反映排序质量。
        allord = [n for n in face if n not in rej]
        allord.sort(key=lambda n: -sc[n].get("E_rank", sc[n]["E"]))
        M = len(allord)
        pos = {n: i + 1 for i, n in enumerate(allord)}
        b5, b15, b30 = M * CFG.TIERS["top5"], M * CFG.TIERS["p5_15"], M * CFG.TIERS["p15_30"]
        c5 = sum(1 for n in picks if pos.get(n, M + 1) <= b5)
        c15 = sum(1 for n in picks if b5 < pos.get(n, M + 1) <= b15)
        c30 = sum(1 for n in picks if b15 < pos.get(n, M + 1) <= b30)
        print("  （若手选参与排序会落在：4★ %d / 3★ %d / 2★ %d / 30%%以下 %d 张）"
              % (c5, c15, c30, len(picks) - c5 - c15 - c30))
    print("")
    print("→ %s" % p)
    if a.dry:
        print("（--dry：未写任何 XMP）")


def selfcheck(sel, allf):
    fr = sorted(frame_no(n) for n in sel)
    gaps = [(fr[i], fr[i + 1], fr[i + 1] - fr[i]) for i in range(len(fr) - 1)
            if fr[i + 1] - fr[i] > GAP]
    lo, hi = min(fr), max(fr)
    bins = range(lo // 100, hi // 100 + 1)
    cnt = Counter(x // 100 for x in fr)
    empty = [b * 100 for b in bins if cnt.get(b, 0) == 0]
    return gaps, empty


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tag")
    ap.add_argument("--top", type=int, default=0, help="账单取前 N（0=全部）")
    ap.add_argument("--pct", type=float, default=0, help="账单取前 N%%（批内相对，优先于 --top）")
    ap.add_argument("--perbin", type=int, default=0, help="每 100 帧取前 K 张（**保证时间线覆盖**，推荐）")
    ap.add_argument("--union-picks", default="", help="手选清单 CSV（手标必留，D-019）")
    ap.add_argument("--add", default="", help="额外必收清单 CSV（用户圈中的批次边际片）")
    ap.add_argument("--atmos-cap", type=int, default=2, help="氛围通道每个连拍相似组最多留几张（默认 2）")
    ap.add_argument("--face-w", type=float, default=0.0, dest="face_w",
                    help="脸尺子权重（0=用 config，用户要\"眼睛越大越好\"时调高，如 0.5）")
    ap.add_argument("--top4-pct", type=float, default=None, dest="top4_pct",
                    help="简单模式 4★ 占全批比例（0.20 = 前 20%%）")
    ap.add_argument("--cut-at", type=float, default=0.0,
                    help="目录切点（占排序池比例，0–1）：此线以下直接判 1★ 不要，线上按分层结构分星（D-064）")
    ap.add_argument("--deep-pct", type=float, default=None,
                    help="尾段精选比例（0–1）：尾段质量最好的这一成提到 2★ 并标蓝，C1 里筛「2★+蓝」看深水区（D-067）")
    ap.add_argument("--no-deep", action="store_true", help="不做尾段精选（蓝色标记）")
    ap.add_argument("--atmos-bin-cap", type=int, default=1, help="氛围通道每 100 帧最多留几张（默认 2，1=更严格）")
    ap.add_argument("--reject-floor", type=float, default=25.0)
    ap.add_argument("--shoot", help="批次目录，用于判断特征是否覆盖全批（缺省则跳过整段检查）")
    ap.add_argument("--tiers", action="store_true", help="路线 A：输出全批 6 档星级表（D-030）")
    ap.add_argument("--picks", default="", help="手选清单 CSV（--tiers 时手标必留 = 5★）")
    ap.add_argument("--out-tiers", default="", help="tiers CSV 的输出路径（缺省 out/tiers_<tag>.csv）")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--scene", default="", help="场景档案（concert/portrait/event/...，缺省=现役 concert）")
    ap.add_argument("--visible-pct", type=float, default=0.0,
                    help="可见比例（%）：把 30%% 三档按 5:10:15 等比缩放，如 10/20/30/50（D-074）")
    ap.add_argument("--no-cluster-cap", action="store_true",
                    help="关掉连拍簇限流（M5）：默认一个瞬间在同一档最多 top5/p5_15/p15_30 张")
    a = ap.parse_args()

    feats = load(a.tag)
    if a.scene:
        from autocull import profiles
        name = a.scene
        if name.lower() == "auto":
            name, why, st = profiles.infer(feats.values())
            print("场景自动判断 → %s（%s）｜ 样本 %d，检出脸 %.0f%%，可用主体 %.0f%%"
                  % (name, "；".join(why), st["n"], st["face_ratio"] * 100,
                     st["usable_ratio"] * 100))
        p = profiles.apply(name)
        print("场景档案：%s（%s）｜ 面积门 %.4f ｜ reject %s"
              % (p["name"], "已校准" if p["calibrated"] else "未校准-不删片",
                 p["atmos_area"], "开" if p["rules"]["reject_enabled"] else "关"))
    _meta = identity.add_lead(feats)
    print("主唱相似度：%d/%d 张就位（簇 %d，main_frac %.3f）"
          % (len([1 for f in feats.values() if "lead_sim" in f]), len(feats),
             _meta.get("n_clusters", 0), _meta.get("main_frac", 0.0)))
    sc = {n: C.score_row(f) for n, f in feats.items()}
    face = [n for n in sc if sc[n].get("channel") == "face"]
    atmos = [n for n in sc if sc[n].get("channel") == "atmos"]
    print("批次 %s：样本 %d（face %d / atmos %d）" % (a.tag, len(sc), len(face), len(atmos)))
    if a.tiers:
        emit_tiers(a, feats, sc, face, atmos)
        return

    rej = {n: reason(sc[n], feats[n], a.reject_floor) for n in face}
    rej = {n: r for n, r in rej.items() if r}
    keep = [n for n in face if n not in rej]
    # 账单按 **E_rank**（二轮排序分）排；E_gate 只用于门
    keep.sort(key=lambda n: -sc[n].get("E_rank", sc[n]["E"]))
    if a.perbin > 0:
        bybin = {}
        for n in keep:
            bybin.setdefault(frame_no(n) // 100, []).append(n)
        bill = []
        for b in sorted(bybin):
            bill += sorted(bybin[b], key=lambda n: -sc[n].get("E_rank", sc[n]["E"]))[:a.perbin]
        bill.sort(key=lambda n: -sc[n].get("E_rank", sc[n]["E"]))
        print("（账单 = 每 100 帧前 %d 张 → %d 张，覆盖 %d 格）" % (a.perbin, len(bill), len(bybin)))
    elif a.pct > 0:
        k = max(1, int(round(len(keep) * a.pct / 100.0)))
        bill = keep[:k]
        print("（账单按批内分位前 %.1f%% 截断 = %d 张 / 共 %d 张）" % (a.pct, k, len(keep)))
    else:
        bill = keep[:a.top] if a.top else keep
    # 近重复：只在账单内标 dup（不删，供你在 C1 里过滤）
    import re as _re
    def _fr(n):
        m = _re.findall(r"(\d+)", os.path.splitext(n)[0]); return int(m[-1]) if m else -1
    def _vec(n):
        e = feats[n].get("emb")
        if not e:
            return None
        v = np.array(e, np.float32); return v / (np.linalg.norm(v) + 1e-9)
    dup = {}
    seen = []
    for n in bill:
        v = _vec(n); is_dup = False
        for m in seen:
            if abs(_fr(n) - _fr(m)) > 6:
                continue
            w = _vec(m)
            if v is not None and w is not None and float(v @ w) > 0.93:
                is_dup = True; break
        if not is_dup:
            seen.append(n)
        dup[n] = is_dup
    print("账单内近重复（cos>0.93 且帧距≤6）：%d 张" % sum(1 for v in dup.values() if v))
    added = []
    if a.union_picks:
        picks = {r["filename"] for r in csv.DictReader(open(a.union_picks, encoding="utf-8"))}
        added = [n for n in picks if n in sc and n not in set(bill)]
        added.sort(key=lambda n: -sc[n].get("E_rank", 0))
        for n in added:
            dup.setdefault(n, False)
        bill = bill + added
        print("并入你的手选：+%d 张 → 交付合计 %d 张（手标必留，D-019）" % (len(added), len(bill)))
        _dup_rej = set(bill) & set(rej)
        if _dup_rej:
            for _n in _dup_rej:
                rej.pop(_n, None)
            print("（%d 张手选原本落在 reject，已从 reject 移除：手标必留优先）" % len(_dup_rej))

    if a.add:
        extra = {r["filename"] for r in csv.DictReader(open(a.add, encoding="utf-8"))}
        extra = sorted([n for n in extra if n in sc and n not in set(bill)],
                       key=lambda n: -sc[n].get("E_rank", 0))
        for n in extra:
            dup.setdefault(n, False)
        added += extra
        bill = bill + extra
        print("并入你圈中的边际片：+%d 张 → 交付合计 %d 张" % (len(extra), len(bill)))
        _dup_rej = set(bill) & set(rej)
        if _dup_rej:
            for _n in _dup_rej:
                rej.pop(_n, None)
            print("（%d 张额外片原本落在 reject，已从 reject 移除）" % len(_dup_rej))

    # 氛围通道：按"相邻帧相似组"限流（用户口径：类似的出现 1–2 张就够）
    if a.atmos_cap > 0 and atmos:
        def _fa(n):
            m = _re.findall(r"(\d+)", os.path.splitext(n)[0])
            return int(m[-1]) if m else -1
        atm_sorted = sorted(atmos, key=lambda n: _fa(n))        # 按帧号排，才能正确分"相似组"
        groups = []
        for n in atm_sorted:
            if groups and abs(_fa(n) - _fa(groups[-1][-1])) <= 10:
                groups[-1].append(n)
            else:
                groups.append([n])
        kept = []
        for g in groups:
            kept += sorted(g, key=lambda n: -sc[n].get("E_atm", 0))[:a.atmos_cap]
        # 再加一层"每 100 帧最多 2 张"，防止同一段时间里相似的连成一片
        bybin2 = {}
        for n in sorted(kept, key=lambda n: -sc[n].get("E_atm", 0)):
            b = _fa(n) // 100
            bybin2.setdefault(b, [])
            if len(bybin2[b]) < a.atmos_bin_cap:
                bybin2[b].append(n)
        kept = sorted([n for v in bybin2.values() for n in v], key=lambda n: -sc[n].get("E_atm", 0))
        print("氛围通道 %d → %d（每相似组最多 %d 张，共 %d 组）"
              % (len(atmos), len(kept), a.atmos_cap, len(groups)))
        atmos = kept

    print("reject %d（%.1f%%）｜bill %d｜atmos %d"
          % (len(rej), 100.0 * len(rej) / max(1, len(face)), len(bill), len(atmos)))
    why = Counter(rej.values())
    for k, v in why.most_common():
        print("   %-22s %d" % (k, v))

    full = True
    if a.shoot:
        import glob as _g
        n_arw = len(_g.glob(os.path.join(a.shoot, "*.ARW")))
        full = len(feats) >= 0.8 * n_arw
        print("\n特征覆盖：%d / %d ARW（%s）"
              % (len(feats), n_arw, "全批" if full else "仅抽样 → 整段检查无意义，跳过"))
    gaps, empty = selfcheck(bill, feats)
    if not full:
        gaps, empty = [], []
    # 不变量（D-025）：手标必留 / reject 与 bill 不重叠
    _bad = []
    if a.union_picks:
        _miss = sorted(set(picks) - set(bill))
        print("\n手标覆盖：%d / %d%s" % (len(set(picks) & set(bill)), len(set(picks)),
                                        "" if not _miss else "  ⚠ 缺 %d 张" % len(_miss)))
        if _miss:
            _bad.append("手选未入交付：%s" % _miss[:8])
    _ov = set(bill) & set(rej)
    if _ov:
        _bad.append("同时出现在 reject 和 bill：%s" % sorted(_ov)[:8])
    for _b in _bad:
        print("  ⚠ " + _b)
    if _bad and not a.dry:
        sys.exit("交付不变量被破坏，已中止（--dry 可查看问题）")

    print("\n交付前自检：")
    # 空档只提示、不阻断（D-013：现场确实会有整段都是废片）
    print("  连续 %d 帧无入选：%d 处（仅提示）" % (GAP, len(gaps)))
    for g in gaps[:8]:
        print("     帧 %d → %d（空 %d）" % g)
    print("  每 100 帧空格：%d 个（仅提示）" % len(empty))
    if empty:
        print("     ", ", ".join(str(x) for x in empty[:12]))

    p1 = os.path.join(OUT, "deliver_%s_reject.csv" % a.tag)
    with open(p1, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh); w.writerow(["filename", "reason", "why", "E", "S1", "S2", "S4"])
        for n in sorted(rej, key=lambda x: sc[x]["E"]):
            w.writerow([n, rej[n], why_text(sc[n], feats[n], rej[n]), round(sc[n]["E"], 1),
                        round(sc[n]["S1"], 1), round(sc[n]["S2"], 1), round(sc[n]["S4"], 1)])
    p2 = os.path.join(OUT, "deliver_%s_bill.csv" % a.tag)
    with open(p2, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh); w.writerow(["rank", "filename", "dup", "src", "E_rank", "E_gate", "S1", "S2", "S3", "S4", "S5", "why"])
        for i, n in enumerate(bill, 1):
            src = "pick" if n in added else "bill"
            w.writerow([i, n, 1 if dup.get(n) else 0, src, round(sc[n].get("E_rank", 0), 1), round(sc[n]["E"], 1),
                        round(sc[n]["S1"], 1), round(sc[n]["S2"], 1),
                        round(sc[n]["S3"], 1), round(sc[n]["S4"], 1), round(sc[n]["S5"], 1),
                        why_text(sc[n], feats[n])])
    p3 = os.path.join(OUT, "deliver_%s_atmos.csv" % a.tag)
    with open(p3, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh); w.writerow(["rank", "filename", "E_atm", "why"])
        for i, n in enumerate(sorted(atmos, key=lambda x: -sc[x].get("E_atm", 0)), 1):
            w.writerow([i, n, round(sc[n].get("E_atm", 0), 1), why_text(sc[n], feats[n])])
    print("\n→ %s\n→ %s\n→ %s" % (p1, p2, p3))
    if not a.dry:
        print("（本版仍不写 XMP；确认清单后再接交付层）")


if __name__ == "__main__":
    main()
