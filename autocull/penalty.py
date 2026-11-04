# -*- coding: utf-8 -*-
"""尾罚（P0″，D-053/D-054）：只惩罚「明确不合格」，**不给清晰度加分**。

为什么不做「加锐度权重」：
  批次B 180 张人工校准标签实测，把全图锐度按线性权重加进 E_rank，
  批次B这边好一点，**批次A 364 张手选 vs 排序池的 AUC 从 0.721 掉到 0.682**。
  原因很具体：演唱会手选里大量是动作瞬间 / 拖影 / 故意虚化的审美片，
  「全图清晰」在批次A单独用只有 0.552（≈随机）。加权重 = 拆东墙补西墙。

为什么用「批内分位」而不是绝对阈值：
  三批排序池的绝对锐度中位：批次B 0.00277 / 批次A 0.00286 / 批次C 0.00565（批次C高 2 倍）。
  一条固定的绝对线，在批次C会把几乎所有片判过关、在批次B把大半判不过。

为什么还要「按预览尺寸分层」（D-054）：
  特征层量锐度不缩放，直接在原生预览尺寸上算；不同机身的内嵌预览尺寸不同
  （4608 / 7008 / 3072），批次B实测同批三组的锐度中位是 0.00272 / 0.00193 / 0.00581，差近 2 倍。
  不分层时降档率 4608 组 28%、7008 组 41%、3072 组 0%——同一台机器换机身就被系统性误杀。
  分层后 29% / 12% / 6%。这是旧系统「指标层尺度绑死」的同一类坑。
  各向异性（f_aniso）是比值，三组中位 0.240/0.228/0.210，稳定，故不分层。

实测（批次B 180 张真标签，对半重采样 400 次）：
  降档判别 AUC 0.587（基线）→ 0.239，90% 区间 [0.185, 0.294]
  74 张该降的片里 59 张（80%）落到 2★ 及以下
  批次A手选 0.721 → 0.719（无损）｜批次B 315 0.660 → 0.661｜批次C 961 0.666 → 0.683

注意：百分位在**本批排序池**内算（同批相对），只在排序层用，不参与 reject 闸门
（闸门仍是绝对量纲，见 D-002）。
"""


def _num(rec, key):
    v = rec.get(key)
    return float(v) if isinstance(v, (int, float)) else 0.0


def sharp_of(feat):
    """全图绝对锐度复合量：Tenengrad 占 0.6、Laplacian 占 0.4。

    两个都是原始量，不是对比度归一化后的（归一化会把又灰又糊的舞台算成正常，
    这是旧系统 tex_c 的老坑，见 D-012）。
    """
    return 0.6 * _num(feat, "g_ten") + 0.4 * _num(feat, "g_lapvar")


def _size_group(feat):
    """预览宽度分档（4608 / 7008 / 3072 …），用来消除机身/预览尺寸带来的整体偏移。"""
    w = _num(feat, "w")
    if not w:
        return 0
    return int(round(w / 512.0)) * 512


def _pct(vals):
    """百分位（0=最差，1=最好）。**并列取平均秩**——否则同分照片会被随机分到两头，
    一张全批最清晰的照片可能因为并列被扔进"后 30%"（这是 T9 自测抓出来的真 bug）。"""
    n = len(vals)
    if n <= 1:
        return [0.5] * n
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2.0 / (n - 1)          # 平均秩 → 0..1
        for k in range(i, j + 1):
            out[order[k]] = avg
        i = j + 1
    return out


def _strat_pct(pool, feats, vals, min_group=12):
    """按预览尺寸分组算百分位；组太小（<12 张）退回全池百分位。

    理由：一个组只有三五张时，组内排名没有意义（最差的一张也未必真差）。
    """
    groups = {}
    for i, n in enumerate(pool):
        groups.setdefault(_size_group(feats.get(n) or {}), []).append(i)
    out = [0.0] * len(pool)
    pooled = _pct(vals)
    for g, idx in groups.items():
        if len(idx) >= min_group:
            sub = _pct([vals[i] for i in idx])
            for k, i in enumerate(idx):
                out[i] = sub[k]
        else:
            for i in idx:
                out[i] = pooled[i]
    return out


def penalize(pool, feats, cfg):
    """给排序池里的每张算扣分（<= 0，0 表示不罚）。

    pool : 文件名列表（已排除手选 5★ 与 reject 的照片）
    feats: {filename: 特征记录}
    cfg  : CFG.PEN

    返回 (pen, info)：pen = {name: 扣分}；info = {name: dict(ps=…, pa=…)} 只含被罚的。
    """
    if not cfg or not cfg.get("enabled") or not pool:
        return {}, {}
    sh = [sharp_of(feats.get(n) or {}) for n in pool]
    an = [_num(feats.get(n) or {}, "f_aniso") for n in pool]
    ps = _strat_pct(pool, feats, sh)      # 锐度：按机身分层
    pa = _pct(an)                          # 拖影：比值，不分层
    lo = float(cfg.get("sharp_lo", 0.30))
    ks = float(cfg.get("sharp_k", 20.0))
    hi = float(cfg.get("aniso_hi", 0.80))
    ka = float(cfg.get("aniso_k", 8.0))
    pen, info = {}, {}
    for i, n in enumerate(pool):
        p = 0.0
        if ps[i] < lo:
            p -= ks * (lo - ps[i]) / lo
        if pa[i] > hi:
            p -= ka * (pa[i] - hi) / (1.0 - hi)
        pen[n] = p
        if p < 0.0:
            info[n] = dict(ps=ps[i], pa=pa[i])
    return pen, info


def why_suffix(name, score_wo_pen, info, cfg):
    """被尾罚的照片在 tiers.csv 的 why 后面补一句人话。"""
    it = info.get(name)
    if not it:
        return ""
    bits = []
    if it["ps"] < float(cfg.get("sharp_lo", 0.30)):
        bits.append("全图偏虚（同机身内后 %.0f%%）" % (100.0 * (1.0 - it["ps"])))
    if it["pa"] > float(cfg.get("aniso_hi", 0.80)):
        bits.append("拖影/方向性模糊（各向异性 %.2f）" % it["pa"])
    return "｜尾罚：%s，本档排位后移" % "、".join(bits)
