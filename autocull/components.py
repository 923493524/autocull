# -*- coding: utf-8 -*-
"""autocull · 分量打分（S1..S5 / M1 / M2）。

规矩：
  * 每个分值 0–100，**越大越好**；
  * 锚点是**绝对常数**（标定于批次A set_A 的好/烂片中位数，冻结在此），不是批内百分位；
  * 分量之间互相独立；
  * 锚点来源见 docs/SCORING_v1.md §3，改锚点必须重跑 tools/diag_features.py。

已知实测（2026-11-02，set_A 300 张 / 烂片 36）：
  - 几何量（det/area/iod/yaw_p/frontal）在 ★5 带内 **没有区分力**（AUC 0.45–0.52）
    → 它们只作"有没有主体"的地板，不进主权重；
  - 真正有区分力的是：局部对焦一致性 0.78、拖影各向异性 0.75、
    脸/全局亮度比 0.68（逆光剪影）、屏幕摩尔纹 0.66、脸部高光溢出 0.64。
"""
import math

# ★ 必须用模块属性访问（CFG.XXX），不能 `from .config import XXX`：
#   场景档案（profiles.apply）是原地改写 config 的活对象，绑死的引用看不到新数字。
from . import config as CFG

# ---------------- 绝对锚点（在 autocull/config.py，改品味去那里） ----------------


def _c(x, lo, hi):
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return None
    if hi == lo:
        return 0.0
    return float(min(1.0, max(0.0, (x - lo) / (hi - lo))))


def _fin(x):
    return x is not None and not (isinstance(x, float) and not math.isfinite(x))


def _lo_tail(x, ok, bad):
    """**越大越好**的量：x >= ok 给 1.0，降到 x <= bad 给 0。"""
    if not _fin(x):
        return None
    if x >= ok:
        return 1.0
    if x <= bad:
        return 0.0
    return float((x - bad) / max(1e-9, ok - bad))


def _hi_tail(x, ok, bad):
    """**越小越好**的量：x <= ok 给 1.0，升到 x >= bad 给 0。"""
    if not _fin(x):
        return None
    if x <= ok:
        return 1.0
    if x >= bad:
        return 0.0
    return float((bad - x) / max(1e-9, bad - ok))


def _band(x, lo_ok, hi_ok, lo_bad, hi_bad):
    """舒适带：在 [lo_ok, hi_ok] 内 1.0，两端各自线性掉到 0。"""
    if not _fin(x):
        return None
    if x < lo_ok:
        return _lo_tail(x, lo_ok, lo_bad)
    if x > hi_ok:
        return _hi_tail(x, hi_ok, hi_bad)
    return 1.0


def _c_rev(x, good, bad):
    v = _c(x, good, bad)
    return None if v is None else 1.0 - v


def _nanmean(vals, weights=None):
    ws = weights if weights is not None else [1.0] * len(vals)
    v = [(x, w) for x, w in zip(vals, ws) if x is not None]
    if not v:
        return None
    return float(sum(x * w for x, w in v) / sum(w for _, w in v))


def d_sharp_vs_bg(f):
    fc, g = f.get("fc_acut"), f.get("g_acut")
    return (fc / (g + 1e-9)) if (fc and g) else None


def d_luma_ratio(f):
    fl, gl = f.get("fc_x_luma"), f.get("x_luma")
    return (fl / (gl + 1e-9)) if (fl is not None and gl) else None


def d_dark_delta(f):
    fd, gd = f.get("fc_x_dark_pct"), f.get("x_dark_pct")
    return (fd - gd) if (fd is not None and gd is not None) else None


# ---------------- S1 主体存在性（地板，不是质量） ----------------
def s1_subject(f):
    """主体存在性 = **地板**。实测它在 ★5 带内没有区分力（AUC 0.462），
    所以正确用法是"合格就给满分，只在确实没有/太小/看不清时掉分"，
    不要拿它去排好坏（那会重复计权）。"""
    det = _lo_tail(f.get("f_det"), 0.55, 0.22)
    size = _lo_tail(f.get("f_area"), 0.0025, 0.0006)
    iod = _lo_tail(f.get("f_iod"), 45.0, 14.0)
    yaw = f.get("f_yaw_p")
    view = None if yaw is None else _hi_tail(abs(yaw), 0.65, 0.95)
    lm = _lo_tail(f.get("f_lm_inside"), 0.85, 0.30)
    parts = [p for p in (det, size, iod, view, lm) if p is not None]
    if not parts:
        return 0.0, {"reason": "no_face"}
    return 100.0 * (0.6 * min(parts) + 0.4 * (sum(parts) / len(parts))),         dict(det=det, size=size, iod=iod, view=view, lm=lm)


# ---------------- S2 锐度（实测最强） ----------------
def s2_sharp(f):
    a = CFG.ANCHORS
    # 局部对焦一致性：只有一小块在焦 = 虚焦/景深没对上主体（实测最强，AUC 0.78）
    ratio = f.get("fc_blk_ratio")
    cons = None if ratio is None else _c_rev(ratio, a["blkratio_ok"], a["blkratio_bad"])
    # 单向模糊/拖影
    an = f.get("fc_aniso")
    aniso = None if an is None else _c_rev(an, a["aniso_ok"], a["aniso_bad"])
    # 眼区（真正决定"能不能看清是谁"）
    eacut = _c(f.get("e_acut_min"), a["eacut_lo"], a["eacut_hi"])
    # 脸框（含背景）锐度，仅参考
    ctx = _c(f.get("f_acut"), a["acut_lo"], a["acut_hi"])
    parts = [x for x in (cons, aniso, eacut, ctx) if x is not None]
    if not parts:
        return 0.0, {"reason": "no_sharp"}
    # 加权平均（实测排序最好，AUC 0.213）；"最差项"另存 S2w 供诊断与门槛用
    s = _nanmean([cons, aniso, eacut, ctx], [0.35, 0.30, 0.22, 0.13])
    return 100.0 * s, dict(cons=cons, aniso=aniso, eacut=eacut, ctx=ctx, worst=min(parts))


# ---------------- S3 五官/表情（待验证，低权重） ----------------
def s3_face(f):
    a = CFG.ANCHORS
    front = _c(f.get("f_frontal"), 0.05, 0.90)
    ear = f.get("f_ear_L")
    ear_ok = None if ear is None else _c(ear, a["ear_lo"], a["ear_hi"])
    mouth = f.get("f_mouth_open_px")
    mouth_ok = None if mouth is None else _c(mouth, a["mouth_lo"], a["mouth_hi"])
    s = _nanmean([front, ear_ok, mouth_ok], [0.40, 0.35, 0.25])
    if s is None:
        return 0.0, {"reason": "no_geom"}
    return 100.0 * s, dict(front=front, ear=ear_ok, mouth=mouth_ok)


# ---------------- S4 光（实测第二强：逆光剪影 + 屏幕） ----------------
def s4_light(f):
    """光 = **尾部门**，不是加分项。
    实测教训（批次C跨批）：把"亮度"当正向分会让强打光的怪角度片通吃 ——
    而用户口径是"曝光只排除极端，不追求完美"。所以这里舒适区一律给 1.0。"""
    lr = d_luma_ratio(f)
    silhouette = None if lr is None else _lo_tail(lr, 0.90, 0.55)
    luma = f.get("fc_x_luma", f.get("f_x_luma"))
    luma_ok = _band(luma, 28.0, 118.0, 12.0, 190.0)
    hot = _hi_tail(f.get("fc_x_hot_pct", f.get("f_x_hot_pct")), 0.002, 0.040)
    dark = _hi_tail(f.get("fc_x_dark_pct", f.get("f_x_dark_pct")), 0.70, 0.96)
    grid = _hi_tail(f.get("x_grid"), 45.0, 95.0)
    parts = [p for p in (silhouette, luma_ok, hot, dark, grid) if p is not None]
    if not parts:
        return 0.0, {"reason": "no_light"}
    # 尾部门必须"一票否决"：死黑/死白/剪影/屏幕洗光任一踩到底 → 光就不合格
    s = 0.7 * min(parts) + 0.3 * (sum(parts) / len(parts))
    return 100.0 * s, dict(silhouette=silhouette, luma=luma_ok, hot=hot, dark=dark, grid=grid)


# ---------------- S5 构图/整体（无标签验证，最低权重） ----------------
def s5_comp(f):
    a = CFG.ANCHORS
    mt = f.get("f_m_t")
    head = None
    if mt is not None:
        head = min(_c(mt, 0.01, 0.06), _c_rev(mt, 0.55, 0.90))
    cx, w = f.get("f_cx"), (f.get("w") or 1)
    horiz = None if cx is None else 1.0 - min(1.0, abs(cx / w - 0.5) / 0.35)
    area = _c(f.get("f_area"), a["area_lo"], a["area_hi"] * 2.5)
    s = _nanmean([head, horiz, area], [0.45, 0.25, 0.30])
    if s is None:
        return 0.0, {"reason": "no_comp"}
    return 100.0 * s, dict(head=head, horiz=horiz, area=area)


# 氛围通道锚点（**临时**：取自批次A 76 张 atmos 样本的 p10/p90，只有 7 正/2 负，未验证）
# 氛围通道锚点 v2：按用户 36 张标注重标（19 好 / 17 坏）
# 实测单特征 AUC：g_lapvar 0.879、g_contrast 0.867、x_p95 0.833、g_aniso 0.201、x_grid 0.303
# ★ 教训：氛围片要看**原始**全局锐度，不能用对比度归一化的 acut ——
#   归一化会把"又灰又糊的舞台"算成"正常"（和旧 tex_c 一个坑）。
# 锚点本体在 config.ATM（原来这里还复制了一份同名 dict，会让换档案失效 → 已删）


# ---------------- S6 氛围（无脸通道：舞台/全景，不参与人脸打分） ----------------
def s6_atmos(f):
    """没有可交付人脸的片子：只评"这张整体画质能不能用"，绝不冒充"主体好"。
    有实测依据的量：全局锐度、拖影、屏幕摩尔纹、曝光尾部。"""
    a = CFG.ATM
    # 原始全局锐度（不做对比度归一化）—— 实测最强 0.879
    lap = _lo_tail(f.get("g_lapvar"), a["lapvar_ok"], a["lapvar_bad"])
    ctr = _lo_tail(f.get("g_contrast"), a["contrast_ok"], a["contrast_bad"])
    p95 = _lo_tail(f.get("x_p95"), a["p95_ok"], a["p95_bad"])
    an = f.get("g_aniso")
    aniso = None if an is None else _hi_tail(an, a["aniso_ok"], a["aniso_bad"])
    grid = _hi_tail(f.get("x_grid"), a["grid_free"], a["grid_wash"])
    parts = [p for p in (lap, ctr, p95, aniso, grid) if p is not None]
    if not parts:
        return 0.0, {"reason": "no_atmos"}
    s = 0.6 * min(parts) + 0.4 * (sum(parts) / len(parts))
    return 100.0 * s, dict(lap=lap, ctr=ctr, p95=p95, aniso=aniso, grid=grid)

COMPONENTS = [("S1", s1_subject), ("S2", s2_sharp), ("S3", s3_face),
              ("S4", s4_light), ("S5", s5_comp)]

# ---------------- 两套权重：一轮"排除" vs 二轮"排序" ----------------
# 依据：批次B _选片315 的真实删片标签（留 117 / 删 155，未参与标定）
#   一轮（池内 vs 池外）：清晰度/光是主力 → AUC 0.65–0.73
#   二轮（池内谁更好）：清晰度几乎无区分力（S2 0.531），身份相似度最强 → CV AUC 0.662
# 权重 ∝ 实测区分力（不是口味拍脑袋）：S2 0.35 / S4 0.28 / S1 0.15 / S3 0.14 / S5 0.08


def score_row(f):
    out = dict(filename=f.get("filename"))
    detail = {}
    no_face = f.get("f_det") is None
    for name, fn in COMPONENTS:
        try:
            v, d = fn(f)
        except Exception as e:
            v, d = 0.0, {"error": str(e)[:80]}
        if no_face and name in ("S1", "S2", "S3", "S5"):
            v = 0.0        # 无主体：锐度/五官/构图都无从评，禁止用全局量冒充
        out[name] = round(float(v), 3)
        detail[name] = d
    # 通道路由：主脸面积 < 0.2% 或没脸 → 氛围通道（只给 S6，不拿全局量冒充主体分）
    fa = f.get("f_area") or 0.0
    if no_face or fa < CFG.ATMOS_AREA:
        v6, d6 = s6_atmos(f)
        out["S6"] = round(float(v6), 3)
        out["channel"] = "atmos"
        # E 是"人脸通道的可交付分"；氛围片没有主体，给 0 以免它窜进 ★5 / top-N。
        # 氛围分单独放 E_atm，交付时走另一条清单（D-007）。
        out["E"] = 0.0
        out["E_gate"] = 0.0
        out["E_rank"] = 0.0
        out["E_atm"] = round(float(v6), 3)
        # 风景/静物档案：氛围通道也参与排序（不再一律 0★）。其他档案维持 D-007（0★ 另列）。
        if CFG.ATMOS_STARS:
            out["E_rank"] = round(float(v6), 3)
        detail["S6"] = d6
        need = ["x_luma", "x_grid", "g_acut", "g_aniso", "x_hot_pct", "x_dark_pct"]
        out["M2"] = round(100.0 * sum(1 for k in need if f.get(k) is not None) / len(need), 1)
        out["_detail"] = detail
        return out
    out["S6"] = 0.0
    out["channel"] = "face"
    d2 = detail.get("S2", {})
    out["S2w"] = round(100.0 * d2.get("worst", 0.0), 3) if d2.get("worst") is not None else 0.0
    out["E_gate"] = round(sum(out[k] * CFG.W_GATE[k] for k in CFG.W_GATE), 3)
    lead = f.get("lead_sim")
    r = sum(out[k] * CFG.W_RANK[k] for k in CFG.W_RANK)
    if lead is not None:
        r += CFG.W_LEAD_RANK * 100.0 * float(lead)
    out["E_rank"] = round(r, 3)
    out["E"] = out["E_gate"]        # 默认对外仍是 gate 分（向后兼容）
    need = ["f_det", "f_area", "f_iod", "fc_blk_ratio", "fc_aniso",
            "e_acut_min", "x_grid", "fc_x_luma"]
    have = sum(1 for k in need if f.get(k) is not None)
    out["M2"] = round(100.0 * have / len(need), 1)
    out["_detail"] = detail
    return out
