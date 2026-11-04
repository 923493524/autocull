# -*- coding: utf-8 -*-
"""「品味」的单一来源：所有权重、锚点、配额都在这里，并带版本号。

为什么要独立成文件（用户提的"版本化品味"）：
  · 摄影师的选片标准会变；改标准时应该能**一眼看出改了什么、能回滚**；
  · 以前这些数字散在 components.py 顶部，改完没有痕迹；
  · 现在 `TASTE_VERSION` 会写进每份报告，出问题能直接定位到"哪个品味版本产出的结果"。

★ 2026-11-03 起多了一层 `autocull/profiles.py`（场景档案，M1）：
  这里保留的是 **concert 档案的出厂值**；换场景由 profiles.apply() 原地改写这些**活对象**。
  所以 components.py / deliver.py 必须写 `CFG.ANCHORS`（模块属性），
  **不能**写 `from .config import ANCHORS`（那会把引用绑死，换档案不生效）。

改这里 = 改品味。改完必须：① 跑 tools/selftest.py ② 跑 python -m autocull regress。
"""
TASTE_VERSION = "taste_v3"          # 2026-11-03：加场景档案层（M1），concert 数字不变
PROFILE = "concert"                 # 当前生效的档案（profiles.apply 会改写）

# ---------------- 两套权重（一轮排除 / 二轮排序）----------------
# 依据：D-016（批次B 315 真实留删标签 + 5 折 CV）
W_GATE = {"S1": 0.16, "S2": 0.44, "S3": 0.16, "S4": 0.16, "S5": 0.08}
W_RANK = {"S1": 0.00, "S2": 0.10, "S3": 0.25, "S4": 0.00, "S5": 0.10}
W_LIGHT = 0.0        # D-076：光感当排序加分——**实测否决**，见 D-076（0=关闭）
W_LEAD_RANK = 0.10   # D-029：set_C 上 0.10 与 0.20 的 AUC 完全相同（0.7489），但 0.10 对"非主唱/侧脸"
                     # 的压制小得多（你点名的 4163/4167 从 89%/87% 提到 82%/81%）。取更小的那个。

# ---------------- 绝对锚点（人脸通道）----------------
ANCHORS = dict(
    det_lo=0.55, det_hi=0.90,
    area_lo=0.002, area_hi=0.020,
    iod_lo=40.0, iod_hi=150.0,
    yaw_lo=0.55,
    blkratio_ok=12.0, blkratio_bad=40.0,
    aniso_ok=0.30, aniso_bad=0.60,
    eacut_lo=0.030, eacut_hi=0.110,
    acut_lo=0.025, acut_hi=0.110,
    lumaratio_bad=0.85, lumaratio_ok=1.50,
    darkdelta_ok=-0.35, darkdelta_bad=0.05,
    grid_free=12.0, grid_wash=60.0,
    hot_ok=0.0005, hot_bad=0.008,
    ear_lo=0.18, ear_hi=0.38,
    mouth_lo=0.30, mouth_hi=0.70,
    luma_lo=18.0, luma_hi=70.0,
)

# 氛围通道锚点 v2：按用户 36 张标注重标（19 好 / 17 坏）
# 实测单特征 AUC：g_lapvar 0.879、g_contrast 0.867、x_p95 0.833、g_aniso 0.201、x_grid 0.303
# ★ 教训：氛围片要看**原始**全局锐度，不能用对比度归一化的 acut ——
#   归一化会把"又灰又糊的舞台"算成"正常"（和旧 tex_c 一个坑）。
ATM = dict(lapvar_ok=0.0060, lapvar_bad=0.0010,
           contrast_ok=0.21, contrast_bad=0.12,
           p95_ok=190.0, p95_bad=140.0,
           aniso_ok=0.20, aniso_bad=0.35,
           grid_free=10.0, grid_wash=40.0)

TIERS = dict(top5=0.05, p5_15=0.10, p15_30=0.15)
"""路线 A 的分层线（D-030）：按排序分位切成 4★/3★/2★，其余 0★。
依据：批次A手选密度 0–5% 3.10x ｜ 5–15% 2.84x ｜ 15–30% 1.63x ｜ 30–50% 0.63x（低于随机）。
30% 以下再往后翻没有意义，所以 30% 是"值得看"的下界。"""

# ---------------- 交付规则（会被档案改写）----------------
RULES = dict(
    reject_enabled=True,        # 未校准场景一律 False：只排序、不删片（G3）
    reject_s1=25.0, reject_s2=18.0, reject_s4=20.0, reject_floor=25.0,
    # 氛围片过曝证据（任一命中就算"过曝"而非"氛围"，D-031）
    atmos_hot=dict(xh=0.02, fl=150.0, fh=0.02),
)

# ---------------- 通道阈值 ----------------
ATMOS_AREA = 0.002       # 主脸面积 < 0.2% 走氛围通道
ATMOS_STARS = False      # 风景档案：氛围通道也参与排序给星（不再一律 0★）

# ---------------- 连拍簇限流（M5，D-047）----------------
# 一个瞬间（同一簇）在同一档最多出现 k 张；手选（5★）不参与限流，永远不会被削。
# 依据：4★ 档 425 张只来自 145 个簇、单簇最多 18 张；簇内"哪张最好"测不出（命中率 18.8% ≈ 随机），
# 所以只限流不选优。cap=None 表示该档不限。
CLUSTER = dict(cos=0.75, gap_s=1.0, cap=dict(top5=2, p5_15=3, p15_30=4))  # gap_s 必须与 profiles 一致（曾 2.0 vs 1.0 → 不带 --scene 时多分 158 簇、15 张换档）

# ---------------- 簇内次序（D-058）----------------
# 簇间照旧用 E_rank+尾罚；只有**同一瞬间内部**换成「眼睛尺寸 + 全图锐度」等权分位。
# 实测（批次B 14 组 70 对）：簇内成对一致 57.1% → 76.5%；批次A 141 簇手选夺冠 35.5% → 45.4%（随机 24.2%）。
# 只重排簇内成员的档位归属，不改任何一档的总张数（置换）。
BURST = dict(enabled=True)

# ---------------- 档内次序（D-061）----------------
# 全局分在**同一档内部**近乎无效（批次C 2★ 档 365 张，E_rank 档内 AUC 0.532 = 瞎猜），
# 改成档内换尺子（眼睛 5 量 + 全图锐度 2 量等权分位）→ 档内 AUC 0.699，
# 前 40% 覆盖 66% 的好片。档位一张不动，只给"先看哪几张"打 C1 绿标签。
# 3★ 与 2★ 都标：批次C新分层 3★ 档内 0.751（E_rank 0.729）、2★ 档内 0.633（E_rank 0.334）。
# 4★ 档不标：只有 100–425 张，用户整档会看完；1★/0★ 不看。
TIERMARK = dict(enabled=True, pct=0.40, ratings=(3, 2), label="绿色")

# ---------------- 尾段精选 = 蓝色（D-067）----------------
# 用户要求"一切在 C1 里用星级/标色搞定，不要另起文件夹"。
# 尾段（排序池 30% 以后）按档内同一把尺子（眼睛 5 量 + 全图锐度 2 量）取前 10%，
# 提到 2★ 档、标蓝色：在 C1 里筛「2★ + 蓝色」就是深水区，不筛就只是普通 2★。
# 批次A实测：尾段 6332 张取 633 张 → 命中用户手选 42 张（密度 6.6% = 随机 2.5 倍）。
# 每分钟捞回 2.6 张，和"把主单从 30% 加到 50%"（2.0 张/分钟）同档但只花 16 分钟。
DEEP = dict(enabled=True, pct=0.10, rating=2, label="蓝色")

# ---------------- 尾罚（P0″，D-053）----------------
# 只惩罚「明确不合格」，不给清晰度加分。
# 依据（批次B 180 张人工校准标签）：线性加锐度权重会把批次A 364 张手选的 AUC 从 0.721 砸到 0.682，
# 因为演唱会手选里大量是动作瞬间/拖影的审美片；改成「只罚尾巴」后批次A 0.719（无损），
# 批次B降档判别 0.587→0.239、74 张该降的里 57 张落到 2★ 及以下。
# 百分位在**本批排序池内**算：三批绝对锐度中位 批次B 0.00277 / 批次A 0.00286 / 批次C 0.00565（差 2 倍）。
PEN = dict(
    enabled=True,
    sharp_lo=0.30,     # 全图锐度落批内后 30% 才开始罚
    sharp_k=20.0,      # 最差那张最多罚 20 分（E_rank 标准差 8.57 → 约 2.3σ）
    aniso_hi=0.80,     # 各向异性拖影批内后 20% 才开始罚
    aniso_k=8.0,       # 最多罚 8 分
)

# ---------------- 交付配额 ----------------
QUOTA = dict(
    perbin_k=3,          # 账单：每 100 帧取前 K 张（D-018）
    atmos_group=2,       # 氛围：每个连拍相似组最多几张
    atmos_bin=1,         # 氛围：每 100 帧最多几张
)

# 出厂值快照：profiles.apply() 每次都先复位到这份，避免上一次档案的数字残留
_FACTORY = dict(
    ANCHORS=dict(ANCHORS), ATM=dict(ATM), W_GATE=dict(W_GATE), W_RANK=dict(W_RANK),
    W_LEAD_RANK=W_LEAD_RANK, W_LIGHT=W_LIGHT, TIERS=dict(TIERS), RULES=dict(RULES, atmos_hot=dict(RULES["atmos_hot"])),
    ATMOS_AREA=ATMOS_AREA, ATMOS_STARS=ATMOS_STARS, QUOTA=dict(QUOTA), PEN=dict(PEN), BURST=dict(BURST), TIERMARK=dict(TIERMARK), DEEP=dict(DEEP),
    CLUSTER=dict(CLUSTER, cap=dict(CLUSTER["cap"])),
)


def reset_defaults():
    """复位到出厂（concert 档案）数字。原地改，保持引用有效。"""
    def _set(name, val):
        cur = globals()[name]
        if isinstance(cur, dict):
            cur.clear()
            cur.update(val)
        else:
            globals()[name] = val
    for k, v in _FACTORY.items():
        _set(k, v)
    globals()["PROFILE"] = "concert"
    return True


def snapshot():
    """给报告用：一份自描述的品味快照。"""
    return dict(version=TASTE_VERSION, profile=PROFILE, w_gate=W_GATE, w_rank=W_RANK,
                w_lead=W_LEAD_RANK, w_light=W_LIGHT, quota=QUOTA, atmos_area=ATMOS_AREA,
                atmos_stars=ATMOS_STARS, rules=RULES, tiers=TIERS, cluster=CLUSTER, pen=PEN, tiermark=TIERMARK, deep=DEEP)
