# -*- coding: utf-8 -*-
"""XMP 手术测试：改星不能吃掉 Capture One 的调整，也不能叠加/丢失历史标签。

跑法：python tests/test_xmp.py
fixtures 是**合成**的两类 sidecar（不含任何真实照片路径）：
  ① tests/fixtures/c1_adjusted.xmp —— C1 写过调整的：Rating 属性写法 + crs:* 属性 + 曲线列表 + 别的 Bag
  ② tests/fixtures/plain.xmp      —— 最小文件：无 Rating、无 subject（新批次第一次写的形态）
"""
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from autocull import xmp  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
NS = {"xmp": "http://ns.adobe.com/xap/1.0/", "dc": "http://purl.org/dc/elements/1.1/"}
PASS = []
FAIL = []


def ok(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    if not cond:
        print("  ✗ %s %s" % (name, extra))


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


C1 = read(os.path.join(FIX, "c1_adjusted.xmp"))
PLAIN = read(os.path.join(FIX, "plain.xmp"))


def rating_of(txt):
    root = ET.fromstring(txt)
    for el in root.iter("{http://ns.adobe.com/xap/1.0/}Rating"):
        return el.text
    d = root.find(".//rdf:Description", {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#"})
    return d.get("{http://ns.adobe.com/xap/1.0/}Rating")


def labels_of(txt):
    root = ET.fromstring(txt)
    out = []
    for el in root.iter("{http://ns.adobe.com/xap/1.0/}Label"):
        out.append((el.text or "").strip())
    d = root.find(".//rdf:Description", {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#"})
    v = d.get("{http://ns.adobe.com/xap/1.0/}Label")
    if v:
        out.append(v.strip())
    return [x for x in out if x]


print("[A] 改星后 XML 仍可解析，星级读得回来")
out5 = xmp.merge(C1, 5, "", "AutoCull:pick")
ok("A1 解析", bool(ET.fromstring(out5)))
ok("A2 星=5", rating_of(out5) == "5", rating_of(out5))

print("[B] crs 调整逐字不变（含 ToneCurvePV2012 与别的 Bag）")
crs_in = [l for l in C1.splitlines() if "crs:" in l]
crs_out = [l for l in out5.splitlines() if "crs:" in l]
ok("B1 crs 行数不变", len(crs_in) == len(crs_out), "%d→%d" % (len(crs_in), len(crs_out)))
ok("B2 crs 行内容不变", crs_in == crs_out)
ok("B3 曲线列表还在", "<crs:ToneCurvePV2012>" in out5 and "192, 198" in out5)

print("[C] 历史标签原样保留")
for tag in ("XCull15:bill", "XCull16:bill", "XCull4:top", "my-own-tag"):
    ok("C %s" % tag, tag in out5)

print("[D] 本工具的标签是替换而不是叠加")
out3 = xmp.merge(out5, 3, "绿色", "AutoCull:top5")
ok("D1 只有一个", len(re.findall(r"AutoCull:\w+", out3)) == 1, re.findall(r"AutoCull:\w+", out3))
ok("D2 是新值", "AutoCull:top5" in out3 and "AutoCull:pick" not in out3)

print("[E] 幂等：同参数再跑一次逐字节相同")
ok("E1 幂等", xmp.merge(out3, 3, "绿色", "AutoCull:top5") == out3)

print("[F] strip_old 只清 dc:subject 里的旧体系标签")
out_s = xmp.merge(C1, 1, "", "AutoCull:reject", strip_old=True)
ok("F1 旧标签清光", not re.search(r"XCull(?!AutoCull)\w*:", out_s), re.findall(r"XCull\w*:", out_s))
ok("F2 自定义标签保留", "my-own-tag" in out_s)
ok("F3 crs 不动", [l for l in out_s.splitlines() if "crs:" in l] == crs_in)
ok("F4 别的 Bag 不动", "0.0 0.5 0.5" in out_s)

print("[G] 全新文件（模板分支）不会把星级复读成颜色")
for r in (1, 2, 3, 4, 5):
    t = xmp.merge(PLAIN, r, "", "AutoCull:tail")
    ok("G%d 星=%d 且无颜色" % (r, r), rating_of(t) == str(r) and labels_of(t) == [], labels_of(t))
ok("G6 无调整时 has_adjustments=False", not xmp.has_adjustments(PLAIN))
ok("G7 有调整时 has_adjustments=True", xmp.has_adjustments(C1))

print("[H] 0★ 会清掉颜色标签")
t0 = xmp.merge(out3, 0, "", "AutoCull:tail")
ok("H1 颜色被清", labels_of(t0) == [], labels_of(t0))

print("[I] 真实写盘 + 回滚（临时目录，不碰任何照片）")
with tempfile.TemporaryDirectory() as td:
    p = os.path.join(td, "a.xmp")
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(C1)
    before = read(p)
    src = {"deliver": None}
    import subprocess
    real = os.path.join(td, "shot")
    os.makedirs(real)
    for i in range(3):
        with open(os.path.join(real, "IMG_%04d.ARW" % i), "wb") as f:
            f.write(b"\0" * 64)
        with open(os.path.join(real, "IMG_%04d.xmp" % i), "w", encoding="utf-8", newline="") as f:
            f.write(C1)
    tiers = os.path.join(td, "tiers.csv")
    with open(tiers, "w", encoding="utf-8", newline="") as f:
        f.write("filename,rating,tier,green,blue\n")
        for i, r in enumerate((1, 3, 0)):
            f.write("IMG_%04d.ARW,%d,%s,0,0\n" % (i, r, {0: "tail", 1: "reject", 3: "p5_15"}[r]))
    py = sys.executable
    w = os.path.join(ROOT, "tools", "write_xmp.py")
    r1 = subprocess.run([py, w, "--shoot", real, "--tiers", tiers, "--yes"],
                        capture_output=True, text=True)
    ok("I1 写入成功", r1.returncode == 0, r1.stdout[-300:] + r1.stderr[-300:])
    got = [rating_of(read(os.path.join(real, "IMG_%04d.xmp" % i))) for i in range(3)]
    ok("I2 星级正确", got == ["1", "3", "0"], got)
    ok("I3 crs 未被吃", [l for l in read(os.path.join(real, "IMG_0001.xmp")).splitlines()
                        if "crs:" in l] == crs_in)
    rb = os.path.join(real, "_cull_out", "_rollback_v18.py")
    ok("I4 生成了回滚脚本", os.path.isfile(rb))
    if os.path.isfile(rb):
        r2 = subprocess.run([py, rb], capture_output=True, text=True)
        ok("I5 回滚成功", r2.returncode == 0, r2.stderr[-300:])
        ok("I6 回滚后逐字节还原", read(os.path.join(real, "IMG_0001.xmp")) == before)

print()
print("通过 %d ｜ 失败 %d" % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print("  失败：", f)
sys.exit(1 if FAIL else 0)
