# -*- coding: utf-8 -*-
"""autocull · 场景档案（M1）：换场景只换一个档案，不改代码。

为什么要有这一层（docs/GRILL_GENERAL.md G1）：
  现在的权重/锚点/门槛全部是**为演唱会标定的**。拿它跑日出（31 张全进 atmos）、
  主题乐园（reject 15.7%）、花园（reject 22.4%）就是把规则用错了地方。
  档案 = 一组已命名的数字；换场景 = 换档案。

规矩（用户拍板的口径）：
  · **已校准**的档案（concert / portrait）才允许删片（reject）；
  · **未校准**的档案一律 `reject_enabled=False` + `atmos_stars=True` —— 只排序、
    不删、也不把"无主体"藏进 0★，宁可让你多看一眼，也不能按错误规则删掉
    或埋掉你要的片子（G3）。只有已校准的 concert/portrait 才敢把无主体片压到 0★。
  · 面积门槛 `atmos_area` 决定"人算不算主体"：太大的人像门槛会把远景/小人
    整批扔进 0★（主题乐园 131 张检到脸、只有 50 张够大），所以非演唱会档案
    把它放得很低。

用法：
  python -m autocull run <批次> --scene auto        # 自动判断（默认）
  python -m autocull run <批次> --scene event       # 人工指定
  python -m autocull scenes                         # 看所有档案
"""
import csv
import json
import os

from . import config as CFG

# ---------------------------------------------------------------- 档案定义
# 说明：concert / portrait 的数字就是现役 config.py 的数字（已用 3 批 15,796 张
# + 批次B 315 / 批次C 961 真实留删标签验证过）。其余档案**未校准**，只做"别误删 +
# 别把照片扔进 0★"两件事，等有了那个场景的标样再用 calibrate（M3）收紧。

_BASE_W_GATE = {"S1": 0.16, "S2": 0.44, "S3": 0.16, "S4": 0.16, "S5": 0.08}
_BASE_W_RANK = {"S1": 0.00, "S2": 0.10, "S3": 0.25, "S4": 0.00, "S5": 0.10}
_BASE_TIERS = {"top5": 0.05, "p5_15": 0.10, "p15_30": 0.15}
_STRICT_HOT = {"xh": 0.02, "fl": 150.0, "fh": 0.02}


def _p(name, desc, scene_class, calibrated, atmos_area, **kw):
    d = dict(name=name, desc=desc, scene_class=scene_class, calibrated=calibrated,
             atmos_area=atmos_area,
             w_gate=dict(_BASE_W_GATE), w_rank=dict(_BASE_W_RANK), w_lead=0.10,
             anchors={}, atm={}, tiers=dict(_BASE_TIERS),
             rules=dict(reject_enabled=bool(calibrated),
                        reject_s1=25.0, reject_s2=18.0, reject_s4=20.0, reject_floor=25.0,
                        atmos_hot=dict(_STRICT_HOT) if calibrated else None),
             # 未校准的场景连"无主体"都不许藏进 0★（0★ = 永远不看）：
             # 只排序、不删、不隐藏，这是 G3 的完整含义。
             atmos_stars=not calibrated,
             # M5 连拍簇限流：未校准场景放宽一档（3/4/6），校准过的演唱会/人像用实测值 2/3/4
             cluster=dict(cos=0.75, gap_s=1.0, cap=dict(top5=3, p5_15=4, p15_30=6)),
             # P0″ 尾罚（D-053）：只在**校准过**的档案上开——阈值是在批次B/批次A真标签上验的，
             # 未校准场景没有标签可验，宁可不罚。
             pen=dict(enabled=bool(calibrated), sharp_lo=0.30, sharp_k=20.0,
                      aniso_hi=0.80, aniso_k=8.0))
    d.update(kw)
    return d


PROFILES = {
    "concert": _p("concert", "演唱会/舞台：主体是人、强光+大屏、远距离长焦", "people", True, 0.002,
                  # M5 实测（批次A）：4★ 425 张来自 145 簇、单簇最多 18 张 → 限 2/3/4 后 4★ 约减半，
                  # 手选 5★ 不受影响（手选不进排序池）
                  cluster=dict(cos=0.75, gap_s=1.0, cap=dict(top5=2, p5_15=3, p15_30=4))),

    # 数字与 concert 相同：批次B 315 张真实留删标签验证的就是这套权重/锚点（AUC 0.660），
    # 所以先如实继承，不凭感觉改。等有了人像专用标样再用 calibrate（M3）收紧。
    "portrait": _p("portrait", "人像/外景写真：脸大、可控光", "people", True, 0.002,
                   # 光闸门（D-031）专门抓"拍到大屏/屏幕洗光"，那是舞台特有产物：
                   # 人像批里 hot>2% 只是天空/逆光，套上去会把 44/79 张正常片推进 1★。
                   rules=dict(reject_enabled=True, reject_s1=25.0, reject_s2=18.0,
                              reject_s4=20.0, reject_floor=25.0, atmos_hot=None),
                   cluster=dict(cos=0.75, gap_s=1.0, cap=dict(top5=2, p5_15=3, p15_30=4))),

    "event": _p("event", "活动/聚会/旅行记录：人可大可小、光不可控", "people", False, 0.0006,
                rules=dict(reject_enabled=False, reject_s1=0.0, reject_s2=0.0,
                           reject_s4=0.0, reject_floor=0.0, atmos_hot=None),
                tiers=dict(top5=0.10, p5_15=0.25, p15_30=0.45)),

    "wedding": _p("wedding", "婚礼/仪式：人像 + 大量连拍，需要同簇选优", "people", False, 0.0010,
                  rules=dict(reject_enabled=False, reject_s1=0.0, reject_s2=0.0,
                             reject_s4=0.0, reject_floor=0.0, atmos_hot=None),
                  tiers=dict(top5=0.08, p5_15=0.20, p15_30=0.40)),

    "sports": _p("sports", "体育/运动：高速快门、连拍成群", "people", False, 0.0008,
                 rules=dict(reject_enabled=False, reject_s1=0.0, reject_s2=0.0,
                            reject_s4=0.0, reject_floor=0.0, atmos_hot=None),
                 tiers=dict(top5=0.08, p5_15=0.20, p15_30=0.40)),

    "landscape": _p("landscape", "风景/建筑/静物：没有主体，评整体画质", "scenery", False, 1.0,
                    rules=dict(reject_enabled=False, reject_s1=0.0, reject_s2=0.0,
                               reject_s4=0.0, reject_floor=0.0, atmos_hot=None),
                    atmos_stars=True,
                    tiers=dict(top5=0.10, p5_15=0.25, p15_30=0.45)),

    "generic": _p("generic", "不知道是什么场景时的兜底：只排序、绝不删", "any", False, 0.0006,
                  rules=dict(reject_enabled=False, reject_s1=0.0, reject_s2=0.0,
                             reject_s4=0.0, reject_floor=0.0, atmos_hot=None),
                  tiers=dict(top5=0.10, p5_15=0.25, p15_30=0.45)),
}

ORDER = ["concert", "portrait", "event", "wedding", "sports", "landscape", "generic"]
ALIASES = {"auto": "auto", "gig": "concert", "stage": "concert", "live": "concert",
           "people": "event", "party": "event", "travel": "event",
           "scenery": "landscape", "architecture": "landscape", "product": "landscape",
           "sport": "sports"}

_CURRENT = "concert"


def get(name):
    n = ALIASES.get((name or "").strip().lower(), name)
    if n not in PROFILES:
        raise KeyError("没有这个场景档案：%s（可选：%s）" % (name, " / ".join(ORDER)))
    return PROFILES[n]


def current():
    return _CURRENT


def apply(name):
    """把档案数字**原地写进 config**（components / deliver 都读 config 的活对象）。

    为什么要原地改：`from .config import ANCHORS` 在模块导入时就把引用绑死了，
    换新字典对象不生效；`ANCHORS.clear(); ANCHORS.update(...)` 则所有引用同时看到。
    """
    global _CURRENT
    p = get(name)
    # 先把 config 复位到出厂值（防止上一次 apply 的数字残留）
    CFG.reset_defaults()
    CFG.ANCHORS.update(p["anchors"])
    CFG.ATM.update(p["atm"])
    CFG.W_GATE.clear()
    CFG.W_GATE.update(p["w_gate"])
    CFG.W_RANK.clear()
    CFG.W_RANK.update(p["w_rank"])
    CFG.W_LEAD_RANK = p["w_lead"]
    CFG.TIERS.clear()
    CFG.TIERS.update(p["tiers"])
    CFG.ATMOS_AREA = p["atmos_area"]
    CFG.ATMOS_STARS = p["atmos_stars"]
    CFG.RULES.clear()
    CFG.RULES.update(p["rules"])
    CFG.CLUSTER.clear()
    CFG.CLUSTER.update(p.get("cluster") or {})
    CFG.PEN.clear()
    CFG.PEN.update(p.get("pen") or {})
    CFG.PROFILE = p["name"]
    _CURRENT = p["name"]
    return p


# ---------------------------------------------------------------- 自动判断
def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return xs[len(xs) // 2]


def infer_stats(feats):
    """从特征行算场景判断要用的几个数（不需要重新解码照片）。"""
    rows = [f for f in feats if f.get("filename") and not f.get("error")]
    n = len(rows)
    if not n:
        return None
    has_face = [f for f in rows if (f.get("n_faces") or 0) > 0 or f.get("f_det") is not None]
    usable = [f for f in rows if (f.get("f_area") or 0.0) >= 0.002]
    return dict(
        n=n,
        face_ratio=len(has_face) / float(n),
        usable_ratio=len(usable) / float(n),
        med_area=_median([f.get("f_area") for f in usable]),
        med_iod=_median([f.get("f_iod") for f in usable]),
        med_luma=_median([f.get("x_luma") for f in rows]),
        med_fnum=_median([f.get("ex_fnum") for f in rows]),
        mean_faces=(sum(min(int(f.get("n_faces") or 0), 8) for f in rows) / float(n)),
        med_focal=_median([f.get("ex_focal") for f in rows]),
        med_iso=_median([f.get("ex_iso") for f in rows]),
        med_shutter=_median([f.get("ex_shutter") for f in rows]),
        hot_ratio=sum(1 for f in rows if (f.get("x_hot_pct") or 0) > 0.02) / float(n),
        grid_med=_median([f.get("x_grid") for f in rows]),
    )


def infer(feats, has_exif=None):
    """返回 (档案名, 理由列表, stats)。**只是建议**，跑之前会打印出来让人确认。"""
    s = infer_stats(feats)
    why = []
    if s is None:
        return "generic", ["没有可用特征"], s
    has_exif = (s["med_focal"] is not None) if has_exif is None else has_exif
    if not has_exif:
        why.append("特征里没有 EXIF（老批次）→ 只用画面统计判断")
    # 1) 几乎没人脸 → 风景/建筑/静物
    if s["usable_ratio"] < 0.12 and s["face_ratio"] < 0.25:
        why.append("可用主体占 %.0f%%、检出脸占 %.0f%% → 基本没有人"
                   % (100 * s["usable_ratio"], 100 * s["face_ratio"]))
        return "landscape", why, s
    # 2) 人脸为主：靠焦段 + 快门 + ISO 分演唱会/人像/活动
    focal, iso, shut = s["med_focal"], s["med_iso"], s["med_shutter"]
    # 主体在画面里占多大：这是演唱会 vs 人像最硬的分界（实测 med_area）
    #   批次A 0.012 / 批次B 0.011 / 批次C 0.007（都是舞台）｜ 花园 0.016（人像）
    # 批次C就是因为缺这条，被"平均 1.4 张脸"误判成 portrait（D-048）。
    small = (s["med_area"] is not None and s["med_area"] <= 0.013)
    if s["face_ratio"] >= 0.60:
        if small and focal is not None and focal >= 90 and (iso or 0) >= 400:
            why.append("人脸占 %.0f%%、中位焦距 %.0fmm、ISO %.0f → 远距离长焦高感（舞台/演出）"
                       % (100 * s["face_ratio"], focal, iso or 0))
            return "concert", why, s
        if small and s["med_luma"] is not None and s["med_luma"] < 85 and s["hot_ratio"] > 0.02:
            why.append("人脸占 %.0f%%、脸只占画面 %.1f%%、整体偏暗（%.0f）且 %.0f%% 的片子有大面积高光"
                       " → 典型舞台光比"
                       % (100 * s["face_ratio"], 100 * (s["med_area"] or 0), s["med_luma"],
                          100 * s["hot_ratio"]))
            return "concert", why, s
        # 判 portrait 要**人像证据**，不能只看"脸占多数"：花园那种花园里的
        # 家庭照也是脸占多数，但它是活动记录。没有证据就退回 event（未校准、
        # 不删片）——宁可少判一个场景，也不能拿演唱会规则删别人的家庭照。
        # D-048：光有"每张 1.4 张脸"不够（演唱会也是单人为主），必须**脸够大**。
        big = (not small) or (s["med_iod"] or 0) >= 200
        ev = []
        if focal is not None and 30 <= focal <= 200 and (s["med_fnum"] or 9) <= 4.5:
            ev.append("中位焦距 %.0fmm / f%.1f → 常规人像焦段"
                      % (focal, s["med_fnum"] or 0))
        if s["mean_faces"] is not None and s["mean_faces"] <= 1.6:
            ev.append("平均每张 %.1f 张脸 → 单人/双人为主" % s["mean_faces"])
        if ev and big:
            if s["med_area"] is not None:
                ev.append("脸占画面 %.1f%% → 近景人像" % (100 * s["med_area"]))
            why.append("人脸占 %.0f%%、%s" % (100 * s["face_ratio"], "；".join(ev)))
            return "portrait", why, s
        why.append("脸占 %.0f%% 但没有人像证据（每张 %.1f 脸 / 脸占画面 %s / 焦距 %s / 光圈 %s）"
                   "→ 按活动档案（未校准、不删片）"
                   % (100 * s["face_ratio"], s["mean_faces"] or 0,
                      ("%.1f%%" % (100 * s["med_area"])) if s["med_area"] is not None else "未知",
                      ("%.0fmm" % focal) if focal else "未知",
                      ("f%.1f" % s["med_fnum"]) if s["med_fnum"] else "未知"))
        return "event", why, s
    # 3) 有人但不占多数 → 活动记录
    if s["face_ratio"] >= 0.25:
        why.append("检出脸占 %.0f%%、可用主体占 %.0f%% → 人物是画面一部分，不是唯一主体"
                   % (100 * s["face_ratio"], 100 * s["usable_ratio"]))
        return "event", why, s
    why.append("人脸占 %.0f%%、可用主体占 %.0f%% → 判断不出明确场景，按兜底档案（只排序不删）"
               % (100 * s["face_ratio"], 100 * s["usable_ratio"]))
    return "generic", why, s


def resolve(scene, feats):
    """把 `--scene auto` 解析成具体档案，返回 (档案名, 理由列表, stats, 是否自动)。"""
    if (scene or "").lower() not in ("", "auto"):
        return get(scene)["name"], [], infer_stats(feats), False
    name, why, s = infer(feats)
    return name, why, s, True


# ---------------------------------------------------------------- 展示
def describe(rows_only=False):
    out = []
    for n in ORDER:
        p = PROFILES[n]
        out.append(dict(name=n, 校准="已校准" if p["calibrated"] else "未校准(不删片)",
                        atmos_area=p["atmos_area"], reject="开" if p["rules"]["reject_enabled"] else "关",
                        atmos_stars="给星" if p["atmos_stars"] else "不给星",
                        tiers="%d/%d/%d%%" % (100 * p["tiers"]["top5"], 100 * p["tiers"]["p5_15"],
                                              100 * p["tiers"]["p15_30"]),
                        desc=p["desc"]))
    return out


def main(argv=None):        # `python -m autocull.profiles` 也能看
    for r in describe():
        print("%-10s %-14s 面积门 %.4f ｜ reject %s ｜ 氛围 %s ｜ 档位 %-12s ｜ %s"
              % (r["name"], r["校准"], r["atmos_area"], r["reject"], r["atmos_stars"],
                 r["tiers"], r["desc"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
