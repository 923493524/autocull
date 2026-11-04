# -*- coding: utf-8 -*-
"""M5 连拍簇：把"同一个瞬间"的多张连拍归成一簇，用于"每档每簇最多 k 张"的限流。

★ 为什么不按簇选优（实测，批次A 330 个含手选的簇、平均 12.6 张同簇对手）：
    · 现有 E_rank 在簇内挑"最好那张"命中率 **18.8%**（随机 14.6%），前 2 名 **36.7%**（随机 14.7%）
    · 82 个单帧特征做逻辑回归（簇级 5 折）→ **18.2% / 36.1%，没有提升**
  → 单帧特征里没有"这一帧比隔壁那帧好"的信息（差别只在毫秒级的眼开合/微抖）。
    所以 M5 只做**限流**，不假装能判决哪张最好。

★ 但限流本身有效（同一份实测）：4★ 档 425 张只来自 145 个簇，**单簇最多 18 张**；
   3★ 档 851 张来自 339 个簇，单簇最多 27 张。用户翻 4★ 时看到的是一串几乎同一瞬间的照片。

分簇依据：
  · 有 `ex_dt`（v1.1.0 起抽的特征，EXIF DateTimeOriginal）→ 拍摄时间间隔 ≤ gap_s 秒算同一瞬间
  · 没有 `ex_dt`（v1.1.0 之前抽的老批次）→ 帧号相邻(差 ≤1) 且脸嵌入 cos ≥ 0.75
    实测相邻帧余弦 p50 0.844，取 0.75 保留 67% 的相邻对
  · 没有脸嵌入的照片（无主体/脸太糊）→ 自成簇；它们本来只在氛围通道，不参与限流
"""
import datetime as _dt
import re

import numpy as np

NUM = re.compile(r"(\d+)\.")


def _frame(name):
    m = NUM.search(name)
    return int(m.group(1)) if m else -1


def _ts(s):
    """'2026:10:31 19:23:45' → 秒（浮点）。解析失败返回 None。"""
    if not s:
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return _dt.datetime.strptime(str(s).strip(), fmt).timestamp()
        except ValueError:
            continue
    return None


def _mtime(shoot, name):
    """没有 EXIF 时间时的兜底：文件修改时间。实测批次A 9657 张的 mtime 间隔
    p50 0.17s、>2s 只占 6%（换歌/换姿势），**零解码成本**且没有倒序（D-049）。"""
    if not shoot:
        return None
    try:
        import os
        return os.path.getmtime(os.path.join(shoot, name))
    except OSError:
        return None


def build(feats, gap_s=2.0, cos=0.75, shoot=None):
    """feats: {filename: feat_dict}。返回 (labels{name: cid}, stats{...})。cid = 簇内第一张的文件名。

    时间来源优先级：ex_dt（EXIF 拍摄时间）→ 文件 mtime（给了 shoot 时）→ 帧号+脸嵌入。
    """
    names = list(feats)
    tss = {n: _ts(feats[n].get("ex_dt")) for n in names}
    if shoot and sum(1 for v in tss.values() if v is not None) < 0.8 * max(1, len(names)):
        mt = {n: _mtime(shoot, n) for n in names}
        if sum(1 for v in mt.values() if v is not None) >= 0.8 * max(1, len(names)):
            tss = mt
    have_t = sum(1 for v in tss.values() if v is not None)
    time_mode = have_t >= 0.8 * max(1, len(names))

    def _vec(n):
        e = feats[n].get("emb")
        if not e:
            return None
        v = np.array(e, np.float32)
        return v / (np.linalg.norm(v) + 1e-9)

    if time_mode:
        # 时间 + 外观**双条件**：只在时间间隔内还不够——批次A实测纯时间分簇只有 563 个簇、
        # 最大一个 159 张（连续跟拍时相邻间隔都 <2s），限流就变成了全局配额。
        # 同一个瞬间 = 拍得近 + 长得像（D-049）。
        order = sorted([n for n in names if tss[n] is not None], key=lambda n: tss[n])
        order += [n for n in names if tss[n] is None]          # 无时间的自成簇
        labels, cur, prev_t, prev_v = {}, None, None, None
        for n in order:
            t, v = tss[n], _vec(n)
            if t is None or prev_t is None:
                same = (t is not None and prev_t is not None and (t - prev_t) <= gap_s)
            else:
                same = (t - prev_t) <= gap_s
                if same and v is not None and prev_v is not None:
                    same = float(v @ prev_v) >= cos
            if cur is None or not same:
                cur = n
            labels[n] = cur
            prev_t, prev_v = t, v
    else:
        order = sorted(names, key=_frame)
        labels, cur, prev = {}, None, None
        for n in order:
            e = feats[n].get("emb")
            v = None
            if e:
                v = np.array(e, np.float32)
                v /= (np.linalg.norm(v) + 1e-9)
            same = (cur is not None and v is not None and prev is not None
                    and prev[1] is not None
                    and 0 < _frame(n) - prev[0] <= 1
                    and float(v @ prev[1]) >= cos)
            if not same:
                cur = n
            labels[n] = cur
            prev = (_frame(n), v)

    cnt = {}
    for n in labels:
        cnt[labels[n]] = cnt.get(labels[n], 0) + 1
    sizes = sorted(cnt.values(), reverse=True)
    _mode = "time" if time_mode else "frame"
    if time_mode and shoot and not any(_ts(feats[n].get("ex_dt")) for n in names):
        _mode = "mtime"
    stats = dict(mode=_mode,
                 n_clusters=len(cnt), n_single=sum(1 for s in sizes if s == 1),
                 n_multi=sum(1 for s in sizes if s > 1), max_size=sizes[0] if sizes else 0,
                 gap_s=gap_s, cos=cos)
    return labels, stats


# ---------- 簇内次序（v1.1.4 / D-058）----------
# 用户卷子实测（批次B 14 组 70 对 + 批次A 141 簇）：簇内"哪张最好"用现有 E_rank 只有
#   成对 57.1%、批次A夺冠 35.5%（随机 24.2%）；改用「眼睛尺寸 + 全图锐度」等权分位：
#   成对 76.5%、批次A夺冠 45.4%。跨簇仍用 E_rank（不动），只在**簇内部**换成这个次序。
BURST_EYE = ("f_eye_w_L", "f_eye_w_R", "f_eye_h_L", "f_eye_h_R", "f_eye_px")
BURST_SHARP = ("g_ten", "g_lapvar")


def burst_score(feats, labels, members=None):
    """每个簇内部 0..1：眼睛尺寸（5 个量）与全图锐度（2 个量）的等权分位均值。"""
    by = {}
    for name, cid in labels.items():
        if members is not None and name not in members:
            continue
        by.setdefault(cid, []).append(name)
    out = {}
    for cid, files in by.items():
        ok = [f for f in files if f in feats]
        if len(ok) < 2:
            for f in ok:
                out[f] = 0.5
            continue
        ranks = []
        for m in BURST_EYE + BURST_SHARP:
            vals = sorted((float(feats[f].get(m) or 0.0), f) for f in ok)
            n = len(vals)
            ranks.append({f: i / max(1, n - 1) for i, (_, f) in enumerate(vals)})
        for f in ok:
            out[f] = sum(r[f] for r in ranks) / len(ranks)
    return out

def reorder_slots(pool, labels, feats, enabled=True):
    """D-058：把每个连拍簇的成员在**它们自己占据的槽位**里按 burst_score 重排。

    只换「谁排在这个簇的第几个位置」，不换槽位本身 —— 所以每一档的总张数一张不变，
    全局（簇间）仍是 E_rank + 尾罚 的次序。
    返回 (新 pool 列表, 被重排的簇数)。
    """
    out = list(pool)
    if not enabled:
        return out, 0
    b = burst_score(feats, labels, set(out))
    slots = {}
    for i, n in enumerate(out):
        c = labels.get(n)
        if c is not None:
            slots.setdefault(c, []).append(i)
    moved = 0
    for c, idxs in slots.items():
        if len(idxs) < 2:
            continue
        grp = sorted((out[i] for i in idxs), key=lambda n: -b.get(n, 0.5))
        if grp != [out[i] for i in idxs]:
            moved += 1
        for slot, n in zip(idxs, grp):
            out[slot] = n
    return out, moved
