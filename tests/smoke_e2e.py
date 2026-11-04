# -*- coding: utf-8 -*-
"""端到端冒烟：合成一批 JPEG → run → apply → verify → rollback。

跑法：python tests/smoke_e2e.py
不依赖任何真实照片或标签，十几秒跑完。断言的是"流程能不能走通 + 产物自洽"，
不是"分得准不准"（那是 bench/ 上做的事，不在公开仓库里）。
"""
import os
import random
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
PASS, FAIL = [], []


def ok(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  ✓ " if cond else "  ✗ ") + name + ("" if cond else "  " + str(extra)[:400]))


def run(args, **kw):
    return subprocess.run([PY, "-m", "autocull"] + args, cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def make_batch(d, n=12):
    from PIL import Image, ImageDraw, ImageFilter
    os.makedirs(d, exist_ok=True)
    rnd = random.Random(7)
    for i in range(n):
        img = Image.new("RGB", (1200, 800), (18, 18, 24))
        dr = ImageDraw.Draw(img)
        # 一半画"高对比条纹"，一半糊成一片，制造出明显不同的锐度
        if i % 2 == 0:
            for x in range(0, 1200, 6):
                dr.line([(x, 0), (x, 800)], fill=(230, 230, 235), width=2)
        else:
            for y in range(0, 800, 40):
                dr.rectangle([0, y, 1200, y + 40], fill=(40 + y // 20, 30, 60))
            img = img.filter(ImageFilter.GaussianBlur(6))
        for _ in range(30):
            x, y = rnd.randrange(1200), rnd.randrange(800)
            dr.ellipse([x, y, x + 12, y + 12], fill=(255, 200, 120))
        img.save(os.path.join(d, "IMG_%04d.JPG" % i), quality=88)


def main():
    td = tempfile.mkdtemp(prefix="autocull_e2e_")
    batch = os.path.join(td, "shoot")
    try:
        make_batch(batch)
        print("[1/5] run（含 12 张合成 JPEG）")
        r = run(["run", batch, "--scene", "concert"])
        ok("run 退出码 0", r.returncode == 0, (r.stdout or "")[-600:] + (r.stderr or "")[-600:])
        tiers = os.path.join(batch, "_cull_out", "autocull", "tiers.csv")
        ok("产出 tiers.csv", os.path.isfile(tiers))
        if not os.path.isfile(tiers):
            return finish()
        import csv
        rows = list(csv.DictReader(open(tiers, encoding="utf-8")))
        ok("行数 = 12", len(rows) == 12, len(rows))
        ok("星级 0..5", all(0 <= int(x["rating"]) <= 5 for x in rows), [x["rating"] for x in rows])
        ok("每行有档位", all(x.get("tier") for x in rows))

        print("[2/5] apply（无脸批次需要 --force-nonhuman）")
        r = run(["apply", batch, "--yes"])
        ok("无 face 时拒写（保护）", r.returncode != 0)
        r = run(["apply", batch, "--yes", "--force-nonhuman"])
        ok("apply 退出码 0", r.returncode == 0, (r.stdout or "")[-600:] + (r.stderr or "")[-600:])
        xmps = [f for f in os.listdir(batch) if f.lower().endswith(".xmp")]
        ok("写了 12 个 sidecar", len(xmps) == 12, len(xmps))

        print("[3/5] verify")
        r = run(["verify", batch])
        ok("verify 通过", r.returncode == 0 and "✓" in (r.stdout or ""),
           (r.stdout or "")[-800:] + (r.stderr or "")[-400:])

        print("[4/5] 重跑不重复劳动")
        r = run(["run", batch, "--scene", "concert"])
        ok("二次 run 复用", "已完成" in (r.stdout or "") or "跳过" in (r.stdout or ""), (r.stdout or "")[-400:])

        print("[5/5] rollback")
        rb = os.path.join(batch, "_cull_out", "_rollback_v18.py")
        ok("有回滚脚本", os.path.isfile(rb))
        if os.path.isfile(rb):
            r2 = subprocess.run([PY, rb], capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
            ok("回滚退出码 0", r2.returncode == 0, (r2.stdout or "")[-400:] + (r2.stderr or "")[-400:])
            left = [f for f in os.listdir(batch) if f.lower().endswith(".xmp")]
            ok("回滚后没有残留 sidecar（写前本来就没有）", len(left) == 0, left)
    finally:
        shutil.rmtree(td, ignore_errors=True)
    return finish()


def finish():
    print()
    print("通过 %d ｜ 失败 %d" % (len(PASS), len(FAIL)))
    if FAIL:
        for f in FAIL:
            print("  失败：", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
