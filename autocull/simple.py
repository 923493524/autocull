"""简单四档（D-088）：按"全批百分比"数着选，且每个连拍簇拿到的名额与簇大小相称。

用户口径（m08184）：
  「更多的有眼神的照片……数量可以少一点，最好一档占全部的 20% 左右，还是要保证多样性，
    同时如果有大的连拍簇，可以多选几张，少的可以少选」

做法：池子按排序分从高到低走一遍，
  4★ 名额 n4、3★ 名额 n3end-n4；
  每个簇的上限 = clamp(round(簇张数 × frac), lo, hi) —— 20 张的簇给 7 张，2 张的簇给 1 张；
  走完还没填满（簇配额把它们挡完了）就按排序补满，保证档位占比不被配额吃掉。
"""


def caps_of(sizes, quota):
    """簇张数 → 每簇名额。quota = dict(frac=0.35, lo=1, hi=8)。"""
    q = dict(quota or {})
    fr = float(q.get("frac", 0.35))
    lo = int(q.get("lo", 1))
    hi = int(q.get("hi", 8))
    return {c: max(lo, min(hi, int(round(n * fr)))) for c, n in sizes.items()}


def bands(pool, labels, n4, n3end, quota=None, enabled=True):
    """返回 (band, info)。band[name] ∈ {4, 3, 0}；info 里有目标/实得/名额与补位张数。"""
    pool = list(pool)
    n4 = max(0, int(n4))
    n3end = max(n4, int(n3end))
    sizes = {}
    for n in pool:
        c = labels.get(n)
        sizes[c] = sizes.get(c, 0) + 1
    cap4 = caps_of(sizes, quota) if enabled else {}
    q = dict(quota or {})
    cap3 = {c: max(int(q.get("lo", 1)),
                   min(int(q.get("hi", 8)) * 2, int(round(v * 1.5))))
            for c, v in cap4.items()}
    band, c4, c3 = {}, {}, {}
    k4 = k3 = 0
    for n in pool:                                  # 4★：按排序、受簇配额
        if k4 >= n4:
            break
        c = labels.get(n)
        if not enabled or c4.get(c, 0) < cap4.get(c, 1):
            c4[c] = c4.get(c, 0) + 1
            band[n] = 4
            k4 += 1
    fill4 = 0
    if k4 < n4:                                      # 配额挡完了 → 按排序补满
        for n in pool:
            if k4 >= n4:
                break
            if n not in band:
                band[n] = 4
                k4 += 1
                fill4 += 1
    want3 = n3end - n4
    for n in pool:
        if k3 >= want3:
            break
        if n in band:
            continue
        c = labels.get(n)
        if not enabled or c3.get(c, 0) < cap3.get(c, 1):
            c3[c] = c3.get(c, 0) + 1
            band[n] = 3
            k3 += 1
    fill3 = 0
    if k3 < want3:
        for n in pool:
            if k3 >= want3:
                break
            if n not in band:
                band[n] = 3
                k3 += 1
                fill3 += 1
    for n in pool:
        band.setdefault(n, 0)
    info = dict(want4=n4, got4=k4, got3=k3, fill4=fill4, fill3=fill3,
                cap4=cap4, cidx={n: c4.get(labels.get(n), 0) + c3.get(labels.get(n), 0)
                                 for n in pool})
    return band, info


def cluster_mix(names, labels):
    """诊断：这些名字占了多少个簇、单簇最多几张。"""
    from collections import Counter
    c = Counter(labels.get(n) for n in names)
    return len(c), (max(c.values()) if c else 0), sum(1 for v in c.values() if v == 1)
