# -*- coding: utf-8 -*-
"""autocull · 回归测试（M7）：改完代码/品味，怎么知道"没把已经对的结果改坏"。

为什么必须有：这套系统的数字是**实测标定**出来的（见 docs/DECISIONS.md），
改一处锚点很可能悄悄毁掉别处的判断。以前每次都要人工比对 tiers.csv 的 md5，
只能发现"变了"，看不出"变在哪、算不算错"。这里把真实的期望值冻结成 JSON，
跑一遍就能回答"哪些张换了档、换了几张"。

用法：
  python -m autocull regress                 # 全部跑
  python -m autocull regress --only 批次A      # 只跑某个集合
  python -m autocull regress --update        # 把当前结果写回期望值（确认这次改动是有意的）

期望文件的形状（bench/regress/sets.json）：
  [{"name": "...", "shoot": "D:/PHOTO/...", "scene": "concert",
    "counts": {"top5": 425, ...},          # 必须完全相等
    "tier": {"_LMQ4182.ARW": "reject",     # 单张必须落在这一档
             "_LMQ0294.ARW": "!atmos"},    # 或者必须**不**落在这一档
    "note": "..."}]

判分：每个集合逐项打印 ✓/✗，最后汇总；有任何 ✗ → 退出码 1。
照片本身不会被改动（只读特征 + 写临时 CSV）。
"""
import csv
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
SETS = os.path.join(ROOT, "bench", "regress", "sets.json")
KEYS = ("pick", "top5", "p5_15", "p15_30", "reject", "atmos", "tail")


def load_sets():
    if not os.path.exists(SETS):
        return []
    try:
        return json.load(open(SETS, encoding="utf-8"))
    except Exception as e:
        print("✗ 期望文件读不了：%s（%s）" % (SETS, e))
        return []


def save_sets(sets):
    os.makedirs(os.path.dirname(SETS), exist_ok=True)
    with open(SETS, "w", encoding="utf-8") as f:
        json.dump(sets, f, ensure_ascii=False, indent=2)
    print("→ 已写回期望值：%s" % SETS)


def run_set(s, verbose=False):
    """跑一个集合，返回 (tiers_dict, counts_dict, err)。"""
    shoot = s["shoot"]
    feat = os.path.join(shoot, "_cull_out", "autocull", "feat.jsonl")
    if not os.path.exists(feat):
        return None, None, "没有特征文件（先跑 extract）：%s" % feat
    tmpd = tempfile.mkdtemp(prefix="autocull_regress_")
    outp = os.path.join(tmpd, "tiers.csv")
    cmd = [PY, os.path.join(ROOT, "tools", "deliver.py"), "batch", "--tiers", "--dry",
           "--out-tiers", outp, "--shoot", shoot, "--scene", s.get("scene", "concert")]
    env = dict(os.environ)
    env.update(AUTOCULL_FEAT=feat, AUTOCULL_OUT=tmpd, PYTHONIOENCODING="utf-8")
    p = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0 or not os.path.exists(outp):
        tail = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()[-3:]
        return None, None, "deliver 失败 rc=%d：%s" % (p.returncode, " / ".join(tail))
    if verbose:
        for ln in (p.stdout or "").splitlines():
            if "场景档案" in ln or "样本" in ln or "★" in ln:
                print("    " + ln)
    tiers, counts = {}, {k: 0 for k in KEYS}
    for r in csv.DictReader(open(outp, encoding="utf-8-sig")):
        t = r["tier"]
        tiers[r["filename"]] = t
        counts[t] = counts.get(t, 0) + 1
    return tiers, counts, ""


def check(s, tiers, counts):
    bad = []
    exp_counts = s.get("counts") or {}
    for k, v in exp_counts.items():
        got = counts.get(k, 0)
        if got != v:
            bad.append("档 %s：期望 %d，实际 %d（差 %+d）" % (k, v, got, got - v))
    exp_tier = s.get("tier") or {}
    for fn, want in exp_tier.items():
        got = tiers.get(fn)
        if got is None:
            bad.append("%s 不在分层表里（文件改名了？）" % fn)
            continue
        if want.startswith("!"):
            if got == want[1:]:
                bad.append("%s 落进了 %s（要求**不**在这一档）" % (fn, got))
        elif got != want:
            bad.append("%s 在 %s（期望 %s）" % (fn, got, want))
    return bad


def main(only="", update=False, verbose=False):
    sets = load_sets()
    if not sets:
        print("没有期望集合：%s" % SETS)
        return 1
    if only:
        sets = [s for s in sets if only in s.get("name", "")]
        if not sets:
            print("没有名字含 %r 的集合" % only)
            return 1
    print("autocull 回归测试：%d 个集合\n" % len(sets))
    nfail, npass, changed = 0, 0, []
    for s in sets:
        print("== %s（scene=%s）" % (s["name"], s.get("scene", "concert")))
        tiers, counts, err = run_set(s, verbose=verbose)
        if err:
            print("  ✗ %s\n" % err)
            nfail += 1
            continue
        if update:
            s["counts"] = {k: counts.get(k, 0) for k in KEYS if counts.get(k, 0)}
            # 单张断言只要这次还对得上就保留（它记的是"业务上必须成立"的事）；
            # 对不上的说明这次改动**有意**动了它 → 打印出来再删，不许静默丢。
            keep = {}
            for fn, want in (s.get("tier") or {}).items():
                got = tiers.get(fn)
                ok = (got != want[1:]) if want.startswith("!") else (got == want)
                if ok:
                    keep[fn] = want
                else:
                    print("     ! 删除旧断言 %s=%s（现在在 %s）" % (fn, want, got))
            if keep:
                s["tier"] = keep
            else:
                s.pop("tier", None)
            changed.append(s)
            print("  → 已采集：%s" % " ｜ ".join("%s %d" % (k, counts.get(k, 0))
                                               for k in KEYS if counts.get(k, 0)))
            npass += 1
            continue
        bad = check(s, tiers, counts)
        if bad:
            nfail += 1
            print("  ✗ %d 项不一致" % len(bad))
            for b in bad[:12]:
                print("     - " + b)
            if len(bad) > 12:
                print("     …还有 %d 项" % (len(bad) - 12))
        else:
            npass += 1
            print("  ✓ 通过（%s）" % " ｜ ".join("%s %d" % (k, counts[k]) for k in KEYS if counts[k]))
    if update:
        # 只更新跑过的集合，没跑的必须原样保留（--only + --update 曾把其余集合整体删掉）
        merged = {s["name"]: s for s in load_sets()}
        for s in changed:
            merged[s["name"]] = s
        save_sets(list(merged.values()))
    print("\n结果：通过 %d ｜ 失败 %d" % (npass, nfail))
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    raise SystemExit(main(only=a.only, update=a.update, verbose=a.verbose))
