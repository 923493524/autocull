# -*- coding: utf-8 -*-
"""autocull 单一入口：给一个批次目录，出星级 CSV + alongside XMP。

设计目标（用户要求："成体系的系统，脱离了你的控制也能运行"）：
  · **产物跟着批次走**：全部落在 `<批次>/_cull_out/autocull/`，不在仓库里。
    换一台机器 / 换一批照片，只要有批次目录就能跑，不依赖本仓库的 out/。
  · **可中断**：每阶段写 `state.json`，重跑自动跳过已完成阶段（`--force` 强制重跑）。
    抽取阶段本身按文件名续跑，断电也不丢。
  · **单张失败不致命**：失败照片进 `failed.csv`，最后汇总；不静默跳过。
  · **写星可回滚**：写前备份、写后自动校验、`rollback` 一键恢复。
  · **先体检再干活**：`doctor` 把依赖 / GPU / 模型 / 磁盘 / 写权限的问题暴露在跑之前。

命令：
  python -m autocull doctor [--deep]
  python -m autocull run <批次目录> [--picks 手选.csv] [--apply --yes] [--force]
  python -m autocull extract <批次目录> [--force]
  python -m autocull score   <批次目录> [--picks 手选.csv] [--force]
  python -m autocull apply   <批次目录> [--yes]
  python -m autocull verify  <批次目录>
  python -m autocull rollback <批次目录> [--yes]
  python -m autocull state   <批次目录>
"""
import argparse
import csv
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
VERSION = "1.7.0"
# C1 中文界面认"绿色"，英文界面认 Green；verify 两种都算对（D-062）
GREEN_NAMES = ("绿色", "Green", "green")
BLUE_NAMES = ("蓝色", "Blue", "blue")


# ---------------------------------------------------------------- 基础
def shoot_abs(p):
    p = os.path.abspath(p)
    if not os.path.isdir(p):
        sys.exit("批次目录不存在：%s" % p)
    return p


def bdir(shoot):
    return os.path.join(shoot, "_cull_out", "autocull")


def f_feat(shoot):
    return os.path.join(bdir(shoot), "feat.jsonl")


def f_tiers(shoot):
    return os.path.join(bdir(shoot), "tiers.csv")


def f_state(shoot):
    return os.path.join(bdir(shoot), "state.json")


def f_log(shoot):
    d = os.path.join(bdir(shoot), "logs")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "run_%s.log" % time.strftime("%Y%m%d_%H%M%S"))


class Out(object):
    """同时打印和写日志。"""

    def __init__(self, path=None):
        self.fh = open(path, "a", encoding="utf-8") if path else None
        self.path = path

    def __call__(self, msg=""):
        s = str(msg)
        print(s, flush=True)
        if self.fh:
            self.fh.write(s + "\n")
            self.fh.flush()

    def close(self):
        if self.fh:
            self.fh.close()
            self.fh = None


def load_state(shoot):
    p = f_state(shoot)
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(shoot, st):
    os.makedirs(bdir(shoot), exist_ok=True)
    st["version"] = VERSION
    st["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(f_state(shoot), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


def _taste():
    try:
        from autocull import config
        return config.TASTE_VERSION
    except Exception:
        return "?"


def _n_xmp(d):
    """目录（含子目录）里 .xmp 的个数：递归批次里备份是镜像子目录的。"""
    return sum(1 for _, _, fs in os.walk(d) for f in fs if f.lower().endswith(".xmp"))


def state_recurse(st):
    """这批是不是按递归口径抽的特征：顶层优先，兼容只记在 steps.extract 里的旧 state。"""
    if "recurse" in st:
        return bool(st["recurse"])
    return bool(((st.get("steps") or {}).get("extract") or {}).get("recurse"))


def _stamp(shoot, step, ok=True, **kw):
    st = load_state(shoot)
    st.setdefault("shoot", shoot)
    st["taste"] = _taste()
    st.setdefault("steps", {})
    d = {"ok": ok, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    d.update(kw)
    st["steps"][step] = d
    if "recurse" in kw:              # 顶层也记一份：state/verify 要按同一口径找文件
        st["recurse"] = bool(kw["recurse"])
    save_state(shoot, st)
    return st


def _run_py(args, out, env_extra=None, tag=""):
    """跑一个子进程（真实流式输出），返回 returncode。

    冻结（PyInstaller）后 sys.executable 是 exe 本身，`[PY, 脚本.py, ...]` 这种写法会变成
    "把脚本参数喂给 exe" → 改成 `[PY, 参数...]` + 环境变量 AUTOCULL_RUNPY=<脚本>，
    由 pack/entry.py 开机时先看这个变量、用 runpy 跑脚本（D-071）。
    """
    env = dict(os.environ)
    env.update(env_extra or {})
    _args = list(args)
    if getattr(sys, "frozen", False) and len(_args) >= 2             and str(_args[0]) == PY and str(_args[1]).endswith(".py"):
        env["AUTOCULL_RUNPY"] = str(_args[1])
        _args = [PY] + [str(x) for x in _args[2:]]
    env["PYTHONIOENCODING"] = "utf-8"
    if tag:
        out("$ %s" % tag)
    p = subprocess.Popen(_args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         cwd=ROOT, env=env, text=True, encoding="utf-8",
                         errors="replace", bufsize=1)
    for line in p.stdout:
        out(line.rstrip())
    return p.wait()


_SKIP_DIRS = ("_cull_out", "review", "sparse", "index", "top30", "精选")


def _skip_dir(name):
    """递归时要跳过的子目录：我们自己的产物、隐藏目录、moveout 的分档目录（1_前5%…）。"""
    if name.startswith("."):
        return True
    if name in _SKIP_DIRS or name.startswith("_cull_out"):
        return True
    head = name.split("_")[0]
    return len(head) == 1 and head.isdigit()


def _walk_photos(shoot):
    for root, dirs, files in os.walk(shoot):
        dirs[:] = sorted(d for d in dirs if not _skip_dir(d))
        for fn in sorted(files):
            yield os.path.join(root, fn)


def photo_list(shoot, recurse=False):
    """批次里的照片：默认只看根目录一层；recurse=True 时递归子目录（--recurse）。

    RAW+JPEG 双拍（同名的 .ARW/.JPG）只保留 RAW：JPG 是相机生成的边车预览，
    对它再写一份星级只会在 C1 里多出一张重复照片。
    递归时 filename 用**相对路径**（子目录/文件名），否则不同子目录里的同名照片会互撞。
    """
    from autocull.imaging import ALL_EXT, RAW_EXT
    src = list(_walk_photos(shoot)) if recurse else glob.glob(os.path.join(shoot, "*"))
    fs = [p for p in src if os.path.splitext(p)[1].lower() in ALL_EXT]

    def _key(p):
        rel = os.path.relpath(p, shoot).replace(os.sep, "/")
        return (os.path.dirname(rel).lower(),
                os.path.splitext(os.path.basename(p))[0].lower())
    stems = {_key(p) for p in fs if os.path.splitext(p)[1].lower() in RAW_EXT}
    fs = [p for p in fs
          if os.path.splitext(p)[1].lower() in RAW_EXT or _key(p) not in stems]

    def fr(p):
        m = re.findall(r"(\d+)", os.path.splitext(os.path.basename(p))[0])
        rel = os.path.relpath(p, shoot).replace(os.sep, "/")
        return (int(m[-1]) if m else 10 ** 9, rel)
    return sorted(fs, key=fr)


arw_list = photo_list        # 兼容旧调用


# ---------------------------------------------------------------- scene
def resolve_scene(shoot, out, scene):
    """把 --scene 解析成具体档案；auto 时读特征算一遍并打印理由。返回档案名。"""
    from autocull import profiles
    if scene and scene.lower() not in ("", "auto"):
        p = profiles.apply(scene)
        out("场景档案：%s（人工指定）｜ %s｜面积门 %.4f ｜ reject %s"
            % (p["name"], "已校准" if p["calibrated"] else "未校准-不删片",
               p["atmos_area"], "开" if p["rules"]["reject_enabled"] else "关"))
        return p["name"]
    feats = []
    fp = f_feat(shoot)
    if os.path.exists(fp):
        for line in open(fp, encoding="utf-8"):
            try:
                feats.append(json.loads(line))
            except Exception:
                pass
    name, why, s, _auto = profiles.resolve("auto", feats)
    p = profiles.apply(name)
    out("场景自动判断 → %s（%s）" % (name, "已校准" if p["calibrated"] else "未校准-不删片"))
    for w in why:
        out("   · %s" % w)
    if s:
        out("   · 样本 %d 张｜检出脸 %.0f%%｜可用主体 %.0f%%｜中位亮度 %s"
            % (s["n"], 100 * s["face_ratio"], 100 * s["usable_ratio"],
               ("%.0f" % s["med_luma"]) if s["med_luma"] is not None else "—"))
    out("   （判断不对就加 --scene <档案名> 手工指定；python -m autocull scenes 看全部）")
    return name


# ---------------------------------------------------------------- doctor
def do_doctor(a):
    # 位置参数与 --shoot 两种写法都认（README 一直写的是位置参数）
    if getattr(a, "shoot_opt", "") and not a.shoot:
        a.shoot = a.shoot_opt
    ok = True
    print("autocull v%s · 体检\n" % VERSION)
    print("[解释器] %s" % sys.executable)
    print("[Python]  %s" % sys.version.split()[0])
    if sys.version_info < (3, 9):
        print("  ✗ 需要 3.9+")
        ok = False

    print("\n[依赖]")
    mods = ["numpy", "cv2", "rawpy", "PIL"]
    for m in mods:
        try:
            mod = __import__(m)
            print("  ✓ %-12s %s" % (m, getattr(mod, "__version__", "")))
        except Exception as e:
            print("  ✗ %-12s 缺失（%s）" % (m, str(e)[:60]))
            ok = False
    for m, why in (("insightface", "buffalo 引擎（可选，非商业许可）"),
                   ("onnxruntime", "buffalo 引擎（可选）"),
                   ("pillow_heif", "HEIC 输入（可选）")):
        try:
            mod = __import__(m)
            print("  ✓ %-12s %s（%s）" % (m, getattr(mod, "__version__", ""), why))
        except Exception:
            print("  – %-12s 未装（%s）" % (m, why))

    print("\n[GPU]")
    try:
        from autocull import gpu
        n = gpu.register()
        print("  已挂 CUDA 运行库目录：%d 个" % n)
        if n == 0:
            print("  ⚠ 没挂上（Windows 上会静默退回 CPU，约慢 3.4 倍）")
    except Exception as e:
        print("  ⚠ gpu.register 失败：%s" % str(e)[:80])
    try:
        import onnxruntime as ort
        prov = ort.get_available_providers()
        print("  onnxruntime 可用后端：%s" % ", ".join(prov))
        if "CUDAExecutionProvider" not in prov:
            print("  ⚠ 没有 CUDAExecutionProvider → 只能 CPU 跑")
    except Exception as e:
        print("  ⚠ 无法查询后端：%s" % str(e)[:80])

    print("\n[人脸模型]")
    from . import faces as _fm
    eng = _fm.engine()
    print("  引擎：%s（%s）" % (eng, "buffalo_l，权重非商业" if eng == "buffalo"
                              else "YuNet+SFace，MIT/Apache-2.0"))
    if eng == "buffalo":
        md = os.path.expanduser("~/.insightface/models/buffalo_l")
        if os.path.isdir(md):
            nf = len(glob.glob(os.path.join(md, "*.onnx")))
            print("  ✓ %s（%d 个 onnx）" % (md, nf))
        else:
            print("  ⚠ 首次运行会自动下载到 %s" % md)
            print("    国内建议先设：set HF_ENDPOINT=https://hf-mirror.com")
    else:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        miss = []
        for fn in ("face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx"):
            p = os.path.join(root, "assets", fn)
            print("  %s %s" % ("✓" if os.path.isfile(p) else "✗", p))
            if not os.path.isfile(p):
                miss.append(fn)
        if miss:
            print("  → 缺模型：python tools/fetch_models.py")
            ok = False

    print("\n[品味] %s" % _taste())

    if a.shoot:
        s = shoot_abs(a.shoot)
        print("\n[批次] %s" % s)
        print("  照片：%d 张" % len(photo_list(s)))
        try:
            bd = bdir(s)
            os.makedirs(bd, exist_ok=True)
            t = os.path.join(bd, ".wtest")
            open(t, "w").write("ok")
            os.remove(t)
            print("  ✓ 可写：%s" % bd)
        except Exception as e:
            print("  ✗ 不可写：%s" % str(e)[:80])
            ok = False
        try:
            free = shutil.disk_usage(s).free / 1e9
            need = len(photo_list(s)) * 12 / 1e6  # 每张特征约 12KB
            print("  磁盘剩余 %.1f GB（本批特征约需 %.0f MB）" % (free, need))
            if free < 0.5:
                print("  ⚠ 磁盘余量偏低")
        except Exception:
            pass

    if a.deep:
        print("\n[深度检查：真跑一张]")
        fs = arw_list(shoot_abs(a.shoot)) if a.shoot else []
        if not fs:
            print("  （需要 --shoot 指向一个有照片的目录）")
        else:
            try:
                from autocull import feat
                t0 = time.time()
                r = feat.extract_one(fs[0])
                print("  ✓ %s：%.2f s，人脸 %s 个，E=%.1f" % (
                    os.path.basename(fs[0]), time.time() - t0,
                    r.get("n_face"), _score(r)))
            except Exception as e:
                print("  ✗ 抽取失败：%s" % str(e)[:200])
                ok = False
    print("\n体检结果：%s" % ("通过" if ok else "有阻塞项，先按上面 ✗ 修"))
    return 0 if ok else 1


def _score(f):
    try:
        from autocull import components as C
        return C.score_row(f)["E"]
    except Exception:
        return -1.0


# ---------------------------------------------------------------- extract
def do_extract(shoot, out, force=False, recurse=False):
    from autocull import feat
    os.makedirs(bdir(shoot), exist_ok=True)
    fs = photo_list(shoot, recurse=recurse)
    if not fs:
        out("✗ 目录里没有照片（支持 RAW 与 JPG/PNG/TIFF/HEIC）：%s" % shoot)
        return 1
    fp = f_feat(shoot)
    if force and os.path.exists(fp):
        os.rename(fp, fp + ".bak_" + time.strftime("%H%M%S"))
        out("（--force：旧的 feat.jsonl 已改名为 .bak）")
    t0 = time.time()
    feat.run(fs, fp, resume=True, base=shoot if recurse else None)
    # 失败清单
    bad = []
    n = 0
    for line in open(fp, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        n += 1
        if r.get("error"):
            bad.append((r.get("filename", "?"), r["error"]))
    fcsv = os.path.join(bdir(shoot), "failed.csv")
    with open(fcsv, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["filename", "error"])
        w.writerows(bad)
    out("\n特征：%d/%d 张（失败 %d）→ %s" % (n - len(bad), len(fs), len(bad), fp))
    if bad:
        out("失败清单：%s（前 3 条：%s）" % (fcsv, "; ".join("%s %s" % b for b in bad[:3])))
    _stamp(shoot, "extract", ok=(len(bad) == 0), n=n, failed=len(bad),
           seconds=round(time.time() - t0, 1), recurse=bool(recurse))
    return 0 if n - len(bad) >= 0.99 * len(fs) else 2


# ---------------------------------------------------------------- 主体守卫（D-069）
SUBJ_WARN = 0.60    # 人脸占比低于此值：这批不算人像，星级只能当参考
SUBJ_REFUSE = 0.35  # 低于此值：默认拒绝写星（确实要写加 --force-nonhuman）


def subject_ratio(shoot):
    """返回 (够大的人脸占比, 总张数, face 张数)。

    "够大"沿用 ATMOS_AREA(0.002) 这条硬线，与特征层的 channel 判定同一口径，
    这样这里打印的 face 张数与 tiers 里 channel=face 的张数一定对得上。
    """
    from autocull import config
    fp = f_feat(shoot)
    n = face = 0
    if not os.path.exists(fp):
        return 0.0, 0, 0
    with open(fp, encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            n += 1
            if (row.get("n_faces") or 0) > 0 and (row.get("f_area") or 0.0) >= config.ATMOS_AREA:
                face += 1
    return (float(face) / n if n else 0.0), n, face


# ---------------------------------------------------------------- score
def do_score(shoot, out, picks="", force=False, scene="", no_cap=False, cut_at=0.0,
             visible_pct=0.0, face_w=0.0, top4_pct=0.0):
    fp = f_feat(shoot)
    if not os.path.exists(fp):
        out("✗ 还没有特征文件，先跑 extract")
        return 1
    if not picks:
        for cand in ("picks.csv", os.path.join(shoot, "_cull_out", "picks.csv")):
            if os.path.exists(cand):
                picks = cand
                break
    if not picks:
        out("⚠ 没给手选清单（--picks）→ 5★ 档会是空的，其余档正常")
    tp = f_tiers(shoot)
    # 保留上一版分层，供 compare 做同批 A/B（D-057）；只留一层，避免堆文件
    if os.path.exists(tp):
        try:
            prev = os.path.join(os.path.dirname(tp), "tiers_prev.csv")
            if not os.path.exists(prev) or os.path.getsize(prev) != os.path.getsize(tp):
                import shutil
                shutil.copy2(tp, prev)
        except OSError:
            pass
    args = [PY, os.path.join(ROOT, "tools", "deliver.py"), "batch",
            "--tiers", "--dry", "--out-tiers", tp, "--shoot", shoot]
    if picks:
        args += ["--picks", picks]
    if scene:
        args += ["--scene", scene]
    if no_cap:
        args += ["--no-cluster-cap"]
    if cut_at:
        args += ["--cut-at", "%.4f" % cut_at]
    if visible_pct:
        args += ["--visible-pct", "%.2f" % float(visible_pct)]
    if face_w:
        args += ["--face-w", "%.2f" % float(face_w)]
    if top4_pct:
        args += ["--top4-pct", "%.3f" % float(top4_pct)]
    t0 = time.time()
    rc = _run_py(args, out, env_extra={"AUTOCULL_FEAT": fp, "AUTOCULL_OUT": bdir(shoot)},
                 tag="deliver.py (分层)")
    if rc != 0 or not os.path.exists(tp):
        out("✗ 分层失败（rc=%d）" % rc)
        _stamp(shoot, "score", ok=False, rc=rc)
        return 1
    # 汇总
    cnt = {}
    for r in csv.DictReader(open(tp, encoding="utf-8-sig")):
        k = int(r["rating"])
        cnt[k] = cnt.get(k, 0) + 1
    out("\n星级分布：" + " ｜ ".join("%d★ %d" % (k, cnt[k]) for k in sorted(cnt, reverse=True)))
    ratio, ntot, nface = subject_ratio(shoot)
    out("主体：够大的人脸 %d/%d 张（%.1f%%）" % (nface, ntot, 100 * ratio))
    if ratio < SUBJ_WARN:
        out("⚠ 这批主体占比低 —— autocull 按人像设计，星级可能对你不准（D-069）")
    out("分层表：%s（%d 行，%.1f s）" % (tp, sum(cnt.values()), time.time() - t0))
    _stamp(shoot, "score", ok=True, counts=cnt, visible_pct=float(visible_pct or 0),
           picks=os.path.basename(picks) if picks else "",
           scene=scene or "concert", cut_at=cut_at or None, face_ratio=round(ratio, 4))
    return 0


# ---------------------------------------------------------------- apply
def do_apply(shoot, out, yes=False, strip_old=False, force_nonhuman=False):
    tp = f_tiers(shoot)
    if not os.path.exists(tp):
        out("✗ 还没有分层表，先跑 score")
        return 1
    # 主体守卫（D-069）：人脸占比太低说明这批不是人像，写星只会给你一堆错星
    ratio, ntot, nface = subject_ratio(shoot)
    if ratio < SUBJ_REFUSE and not force_nonhuman:
        out("✗ 只有 %.1f%% 的照片有足够大的人脸（%d/%d）—— 本工具按人像设计，"
            "现在写星大概率是错的。" % (100 * ratio, nface, ntot))
        out("  确实要写（自担风险，仍可 rollback）：加 --force-nonhuman")
        return 1
    # 预演：任何时候都先把"要写什么"说清楚
    cnt, tiers = {}, {}
    for r in csv.DictReader(open(tp, encoding="utf-8-sig")):
        k = int(r["rating"])
        cnt[k] = cnt.get(k, 0) + 1
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    out("将要写入（%d 张）：%s" % (sum(cnt.values()),
        " ｜ ".join("%d★ %d" % (k, cnt[k]) for k in sorted(cnt, reverse=True))))
    out("           分档：%s" % ", ".join("%s %d" % (k, tiers[k]) for k in sorted(tiers)))
    if strip_old:
        out("           旧体系标签：dc:subject 里的 XCull15/16/17/4 等**全部清除**（只留 AutoCull）")
    else:
        out("           旧体系标签：保留（只动 Rating 与 AutoCull 标签）")
    if not yes:
        out("\n（预演结束，什么都没写。确认无误后加 --yes 执行）")
        return 0
    # 备份目录选择：见 pick_bak()。必须继续用**v18 之前**那份全批备份，
    # 否则回滚只能回到"v18 已写"的状态，而不是写前原始状态。
    bak, note = new_bak(shoot)
    if note:
        out("（%s）" % note)
    args = [PY, os.path.join(ROOT, "tools", "write_xmp.py"),
            "--shoot", shoot, "--tiers", tp, "--backup-dir", bak, "--yes"]
    if strip_old:
        args.append("--strip-old")
    rc = _run_py(args, out, env_extra={"AUTOCULL_OUT": bdir(shoot)}, tag="write_xmp.py (写星)")
    if rc != 0:
        out("✗ 写入失败（rc=%d），没有生成回滚脚本就是没写成功" % rc)
        _stamp(shoot, "apply", ok=False, rc=rc)
        return 1
    _stamp(shoot, "apply", ok=True, backup=bak, strip_old=bool(strip_old))
    out("\n写入完成，正在校验……")
    return do_verify(shoot, out)


# ---------------------------------------------------------------- backup pick
def new_bak(shoot):
    """每次 apply 都用**新的**时间戳备份目录（D-059）。

    为什么不再沿用 state 里记的旧目录：那个目录装的是上一次写入之前的画面，
    再用它当本次备份 → 本次写坏的星级无法还原到"写之前"，只能还原到更早的版本
    （批次B实测：备份目录仍是 v15 时代的快照，v1.1.1 的星级直接丢了，没法做同批 A/B）。
    """
    base = os.path.join(bdir(shoot), "xmp_backup", time.strftime("%Y%m%d_%H%M%S"))
    d, i = base, 1
    while os.path.exists(d):          # 同一秒内连跑两次 → 加后缀，绝不共用目录
        i += 1
        d = "%s_%d" % (base, i)
    os.makedirs(d, exist_ok=True)
    return d, "本次备份目录：%s" % os.path.basename(d)


def pick_bak(shoot):
    """选 write_xmp 的备份目录，并返回 (路径, 提示语)。

    规则（顺序即优先级）：
      1. state.json 里记着上次 apply 用的备份目录，且目录里确实有文件 → 直接沿用
         （保证 state / verify / 回滚脚本三方看的是同一份）；
      2. 批次自己的 <batch>/_cull_out/autocull/xmp_backup（新布局）；
      3. 都没有 → 返回一个**新建的、带时间戳的干净目录**
         `xmp_backup_before_v18_<YYYYmmdd_HHMM>`，由 write_xmp 创建。
    为什么不再去猜历史备份目录：批次B有 before_v4/v5/v7/v8/v15 五份老体系快照，
    旧规则"没有 before_v18 就取覆盖最多者"会挑中 before_v15，把 v15 时代快照当成
    "写入前状态"覆盖掉（备份内容虽正确，但目录名误导人、且毁掉历史快照）。
    宁可每次新建一份自己命名的目录。
    """
    bk = ((load_state(shoot).get("steps") or {}).get("apply") or {}).get("backup") or ""
    if bk and os.path.isdir(bk) and _n_xmp(bk):
        return bk, ""
    bak = os.path.join(bdir(shoot), "xmp_backup")
    if os.path.isdir(bak):
        subs = sorted(d for d in glob.glob(os.path.join(bak, "*"))
                      if os.path.isdir(d) and _n_xmp(d))
        if subs:
            return subs[-1], "取最新的分次备份：%s" % os.path.basename(subs[-1])
        return bak, ""
    # 只有名字里明确含 before_v18 的旧目录才可能真的是"v18 写之前"的快照
    # （批次A before_v18_full 就是这样；批次B的 before_v4/v5/v7/v8/v15 不是）。
    v18 = [d for d in glob.glob(os.path.join(shoot, "_cull_out", "xmp_backup*"))
           if os.path.isdir(d) and "before_v18" in os.path.basename(d).lower()
           and _n_xmp(d)]
    if v18:
        best = max(sorted(v18), key=lambda d: _n_xmp(d))
        return best, "沿用 v18 备份：%s" % os.path.basename(best)
    fresh = os.path.join(shoot, "_cull_out",
                         "xmp_backup_before_v18_" + time.strftime("%Y%m%d_%H%M"))
    return fresh, "新建备份目录：%s" % os.path.basename(fresh)


# ---------------------------------------------------------------- verify
_NS = {"xmp": "http://ns.adobe.com/xap/1.0/"}
# 历史标签 = 除本工具(AutoCull)以外的所有 XCull 标签；必须原样保留
_HIST = re.compile(r"XCull(?!18\b)\d+:")


def do_verify(shoot, out=print):
    import xml.etree.ElementTree as ET
    tp = f_tiers(shoot)
    if not os.path.exists(tp):
        out("✗ 没有分层表，无从校验")
        return 1
    want, want_stem = {}, {}
    for r in csv.DictReader(open(tp, encoding="utf-8-sig")):
        fn = r["filename"].strip()
        want[fn] = (int(r["rating"]), r["tier"], str(r.get("green", "")).strip(),
                    str(r.get("blue", "")).strip())
        want_stem[os.path.splitext(fn)[0]] = fn
    _rec = state_recurse(load_state(shoot))
    if _rec:
        xmps = [p for p in _walk_photos(shoot) if p.lower().endswith(".xmp")]
    else:
        xmps = glob.glob(os.path.join(shoot, "*.xmp"))
    bak, _ = pick_bak(shoot)          # 与写入时同一套选择规则
    st = load_state(shoot)
    stripped = bool(st.get("steps", {}).get("apply", {}).get("strip_old"))
    n = 0
    bad_parse, bad_rating, bad_tag, no_row, dhist, dcrs = [], [], [], [], 0, 0
    n_green, bad_green = 0, []
    n_blue, bad_blue = 0, []
    for fn in xmps:
        if not os.path.exists(fn):
            continue
        n += 1
        rel = os.path.relpath(fn, shoot).replace(os.sep, "/")
        base = os.path.splitext(rel)[0]
        txt = open(fn, encoding="utf-8", errors="replace").read()
        try:
            root = ET.fromstring(txt)
        except Exception as e:
            bad_parse.append((base, str(e)[:40]))
            continue
        # Rating/Label 两种写法都要读：元素（autocull/旧模板）与属性（C1）
        # 只读元素会把"属性写法"读成 0 / 空 → 校验误报（实测 91 张假异常）
        def _xp(name, default=None):
            el = root.find(".//xmp:" + name, _NS)
            if el is not None and (el.text or "").strip() != "":
                return el.text.strip()
            ns = _NS.get("xmp")
            for d in root.iter():
                v = d.attrib.get("{%s}%s" % (ns, name))
                if v is not None and str(v).strip() != "":
                    return str(v).strip()
            return default
        got = int(float(_xp("Rating", 0) or 0))
        key = want_stem.get(base)
        if not key:
            no_row.append(base)
            continue
        rt, tier, gr, bl = want[key]
        if got != rt:
            bad_rating.append((base, got, rt))
        if len(re.findall(r"AutoCull:\w+", txt)) != 1 or ("AutoCull:" + tier) not in txt:
            bad_tag.append((base, tier))
        # 颜色只有一个含义（D-067）：绿色 = 这一档先看这些（D-061）；蓝色 = 尾段精选（深水区）。
        # 星级不再复读成颜色，否则 4★ 的蓝会和尾段精选的蓝撞车。
        gl = _xp("Label", "") or ""
        if bl == "1":
            n_blue += 1
            if gl not in BLUE_NAMES:
                bad_blue.append((base, gl))
        elif gr == "1":
            n_green += 1
            if gl in BLUE_NAMES or gl not in GREEN_NAMES:
                bad_green.append((base, gl))
        elif gl in GREEN_NAMES or gl in BLUE_NAMES:
            bad_green.append((base, "不该带色"))
        b = os.path.join(bak, rel)
        if os.path.exists(b):
            tb = open(b, encoding="utf-8", errors="replace").read()
            if stripped:
                # 写了 --strip-old：旧标签**应该**消失；还残留才算异常
                if _HIST.search(txt):
                    dhist += 1
            elif sorted(_HIST.findall(txt)) != sorted(_HIST.findall(tb)):
                dhist += 1
            if txt.count("crs:") != tb.count("crs:"):
                dcrs += 1
    rows = len(want)
    miss = [k for k in want if not os.path.exists(os.path.join(shoot, os.path.splitext(k)[0] + ".xmp"))]
    out("\n[A] sidecar %d 个 ｜ 分层表 %d 行 ｜ 缺 sidecar %d" % (n, rows, len(miss)))
    out("[B] XML 解析失败 %d ｜ 星级不符 %d ｜ 标签异常 %d ｜ 无对应行 %d"
        % (len(bad_parse), len(bad_rating), len(bad_tag), len(no_row)))
    if n_green or bad_green or n_blue or bad_blue:
        out("[D] 标色：应标绿 %d（不符 %d）｜ 应标蓝 %d（不符 %d）"
            % (n_green, len(bad_green), n_blue, len(bad_blue)))
    if os.path.isdir(bak):
        nb = _n_xmp(bak)
        if nb:
            out("[C] 与备份比对（%d 个）：%s ｜ crs 调整块变化 %d"
                % (nb, ("旧体系标签残留 %d" % dhist) if stripped
                   else ("历史标签变化 %d" % dhist), dcrs))
        else:
            out("[C] 全新批次（写前没有 sidecar），无历史标签/调整块可比对")
    else:
        out("[C] 无备份目录，跳过历史标签/调整块比对")
    for name, lst in (("解析", bad_parse), ("星级", bad_rating), ("标签", bad_tag),
                      ("无行", no_row), ("缺sidecar", miss), ("绿标", bad_green),
                      ("蓝标", bad_blue)):
        if lst:
            out("  %s 异常前 5 例：%s" % (name, lst[:5]))
    ok = not (bad_parse or bad_rating or bad_tag or no_row or miss or dhist or dcrs
              or bad_green or bad_blue)
    out("\n校验结果：%s" % ("✓ 通过" if ok else "✗ 有不一致，先别动 C1，把它们贴给我"))
    return 0 if ok else 1


# ---------------------------------------------------------------- rollback
def do_rollback(shoot, out, yes=False):
    cands = glob.glob(os.path.join(shoot, "_cull_out", "*rollback*.py"))
    if not cands:
        out("✗ 找不到回滚脚本（应该由 write_xmp.py 生成在 _cull_out/ 下）")
        return 1
    scr = sorted(cands, key=os.path.getmtime)[-1]
    out("回滚脚本：%s" % scr)
    if not yes:
        out("（没带 --yes：不动手。确认后加 --yes 执行）")
        return 0
    rc = _run_py([PY, scr], out, tag=os.path.basename(scr))
    out("回滚结束（rc=%d）" % rc)
    _stamp(shoot, "rollback", ok=(rc == 0))
    return rc


# ---------------------------------------------------------------- state
def do_state(shoot, out=print):
    st = load_state(shoot)
    out("批次：%s" % shoot)
    out("品味：%s ｜ 记录版本：%s" % (_taste(), st.get("version", "—")))
    _rec0 = state_recurse(st)
    out("照片：%d 张%s" % (len(photo_list(shoot, recurse=_rec0)),
                          "（含子文件夹）" if _rec0 else ""))

    # 备份：与写入/校验同一套选择规则（避免"显示无备份"或指错目录）
    bak, _note = pick_bak(shoot)
    bak_note = ("（%s）" % _note) if _note else ""

    for name, p in (("特征 feat.jsonl", f_feat(shoot)),
                    ("分层 tiers.csv", f_tiers(shoot)),
                    ("备份 xmp_backup", bak),
                    ("失败 failed.csv", os.path.join(bdir(shoot), "failed.csv"))):
        if os.path.isdir(p):
            out("  %-18s %d 个文件%s" % (name, _n_xmp(p), bak_note))
        elif os.path.exists(p):
            out("  %-18s 有（%.1f KB）" % (name, os.path.getsize(p) / 1024.0))
        else:
            out("  %-18s 无" % name)
    steps = st.get("steps", {})
    if steps:
        out("\n阶段：")
        for k in ("extract", "score", "apply", "rollback"):
            if k in steps:
                d = steps[k]
                out("  %-9s %s  %s  %s" % (k, "✓" if d.get("ok") else "✗", d.get("at", ""),
                                           {kk: vv for kk, vv in d.items()
                                            if kk not in ("ok", "at")}))
    else:
        out("\n（还没有阶段记录）")
    return 0


# ---------------------------------------------------------------- run
def do_run(shoot, out, picks="", apply_xmp=False, yes=False, force=False, strip_old=False,
           cut_at=0.0, force_nonhuman=False,
           scene="auto", no_cap=False, visible_pct=0.0, recurse=False,
           face_w=0.0, top4_pct=0.0):
    st = load_state(shoot)
    steps = st.get("steps", {})
    recurse = bool(recurse or state_recurse(st))
    out("=" * 60)
    out("autocull v%s ｜ 品味 %s" % (VERSION, _taste()))
    out("批次：%s" % shoot)
    out("产物：%s" % bdir(shoot))
    out("=" * 60)

    # 目录里的照片张数变了（加片/搬走）→ 即使记着"已完成"也要补抽（D-074）
    _ex0 = steps.get("extract", {})
    if not force and _ex0.get("ok"):
        try:
            _cur = len(photo_list(shoot, recurse=recurse))
        except Exception:
            _cur = -1
        if _cur >= 0 and _ex0.get("n") not in (None, _cur):
            out("（照片张数变了：记录 %s → 现在 %d，补抽新增的照片）" % (_ex0.get("n"), _cur))
            force = True
    if force or not (steps.get("extract", {}).get("ok")):
        out("\n[1/3] 抽取特征")
        rc = do_extract(shoot, out, force=force, recurse=recurse)
        if rc == 1:
            return 1
        if rc == 2:
            out("⚠ 有失败照片（见 failed.csv），继续后续步骤")
    else:
        _ex = steps.get("extract", {})
        out("\n[1/3] 抽取特征 —— 已完成（%s 张，%s），直接复用" % (
            _ex.get("n", "?"), _ex.get("at", "上一版")))

    # 可见比例变了 → 只需要重新分层，不必重抽特征（D-074）
    _old_pct = float(steps.get("score", {}).get("visible_pct", 0) or 0)
    if visible_pct and abs(_old_pct - float(visible_pct)) > 1e-6:
        out("  （可见比例 %.0f%% → %.0f%%，重算分层）" % (_old_pct or 30, float(visible_pct)))
        force = True

    out("\n[场景]")
    scene_name = resolve_scene(shoot, out, scene)

    if force or not steps.get("score", {}).get("ok"):
        out("\n[2/3] 打分与分层")
        rc = do_score(shoot, out, picks=picks, force=force, scene=scene_name, no_cap=no_cap,
                      cut_at=cut_at, visible_pct=visible_pct, face_w=face_w,
                      top4_pct=top4_pct)
        if rc != 0:
            return rc
    else:
        out("\n[2/3] 打分与分层 —— 已完成，跳过（改可见比例/--force 会重算）")

    if apply_xmp:
        out("\n[3/3] 写 alongside XMP")
        rc = do_apply(shoot, out, yes=yes, strip_old=strip_old, force_nonhuman=force_nonhuman)
        if rc != 0:
            return rc
    else:
        out("\n[3/3] 写 XMP —— 未要求（加 --apply --yes 才写）")
        out("     先看：%s" % f_tiers(shoot))
    out("\n完成。看进度用 `state`，改完想重来用 `--force`，写错了用 `rollback`。")
    return 0


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(prog="autocull", description="autocull 选片流水线")
    ap.add_argument("--version", action="version", version="autocull " + VERSION)
    sub = ap.add_subparsers(dest="cmd")

    d = sub.add_parser("doctor", help="环境体检")
    d.add_argument("shoot", nargs="?", default="", help="顺便检查这个批次目录")
    d.add_argument("--shoot", dest="shoot_opt", default="", help="同上（兼容旧写法）")
    d.add_argument("--deep", action="store_true", help="真跑一张照片（慢，5–10 s）")

    for name, hlp in (("run", "一条命令跑完"), ("extract", "只抽特征"),
                      ("score", "只打分分层"), ("apply", "只写 XMP"),
                      ("verify", "校验已写的 XMP"), ("rollback", "回滚 XMP"),
                      ("state", "看进度")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("shoot", help="批次目录（照片所在目录）")
        p.add_argument("--picks", default="", help="你的手选清单 CSV（filename 列）")
        p.add_argument("--force", action="store_true", help="忽略已完成阶段/旧特征，重跑")
        p.add_argument("--apply", action="store_true", help="run 时顺便写 XMP")
        p.add_argument("--yes", action="store_true", help="真的执行（写星/回滚必须带）")
        p.add_argument("--strip-old", action="store_true",
                       help="写星时清掉旧体系（XCull15/16/17/4…）标签，只留 AutoCull")
        p.add_argument("--scene", default="auto",
                       help="场景档案：auto（自动判断）/ concert / portrait / event / wedding / "
                            "sports / landscape / generic")
        p.add_argument("--no-cluster-cap", action="store_true",
                       help="关掉连拍簇限流（M5）：默认一个瞬间在同一档最多 2/3/4 张")
        p.add_argument("--visible-pct", type=float, default=0.0, dest="visible_pct",
                       help="可见比例（%%）：10/20/30/40/50，三档按 5:10:15 等比缩放（D-074）")
        p.add_argument("--face-w", type=float, default=0.0, dest="face_w",
                       help="脸尺子权重（0=用 config；\"眼睛越大越好\"的批次可用 0.5）")
        p.add_argument("--top4-pct", type=float, default=0.0, dest="top4_pct",
                       help="简单模式 4★ 占全批比例（0.20 = 前 20%%）")
        p.add_argument("--cut-at", type=float, default=0.0, dest="cut_at",
                       help="目录切点：占排序池比例（0–1），此线以下判 1★（D-064）")
        p.add_argument("--recurse", action="store_true",
                       help="连子文件夹一起选（默认只看照片所在这一层）；子目录照片按相对路径记录")
        p.add_argument("--force-nonhuman", action="store_true", dest="force_nonhuman",
                       help="人像占比过低时仍然写星（D-069；自担风险，仍可 rollback）")
        p.add_argument("--face-engine", default="", dest="face_engine",
                       choices=["", "buffalo", "yunet"],
                       help="人脸引擎：buffalo（默认，精度最好，权重仅限非商业）/ "
                            "yunet（MIT+Apache 许可，可分发，实测 AUC 低 0.01–0.02）")

    sub.add_parser("scenes", help="列出所有场景档案").add_argument(
        "--json", action="store_true", help="输出 JSON")

    mo = sub.add_parser("moveout", help="把前 30%% 搬进新文件夹（给不用 C1 的人，D-071）")
    mo.add_argument("shoot", help="批次目录（照片所在目录）")
    mo.add_argument("--dest", default="", help="目标文件夹（默认 <批次>/_cull_out/精选）")
    mo.add_argument("--tiers", default="", help="分层表（默认批次自带的 tiers.csv）")
    mo.add_argument("--copy", action="store_true", help="复制而不是移动（原片留在原地）")
    mo.add_argument("--flat", action="store_true", help="不按档分子目录，全部平铺")
    mo.add_argument("--deep", action="store_true", help="把深水区（尾段精选）也一并搬出")
    mo.add_argument("--yes", action="store_true", help="真的动文件（默认只预演）")

    c = sub.add_parser("compare", help="同批 A/B：你的改判 vs 旧分层 vs 新分层（D-057）")
    c.add_argument("shoot", help="批次目录（照片所在目录）")
    c.add_argument("--labels", required=True, help="你的改判标签 CSV（filename + old_star/new_star 或 y_user）")
    c.add_argument("--old-tiers", default="", help="旧分层表（缺省用 tiers_prev.csv）")

    tn = sub.add_parser("tune", help="用手选标签量一量排序/分档效率，并给出边界建议（D-090）")
    tn.add_argument("shoot", help="批次目录（照片所在目录）")
    tn.add_argument("--labels", required=True, help="手选标签 CSV（filename + y_keep/y_user/...）")
    tn.add_argument("--ks", default="", help="逗号分隔的 K（默认按池 5%%/10%%/15%%/20%%/25%%/30%%/40%%）")

    b = sub.add_parser("budget", help="你愿意看多少张 → 能覆盖多少要的片（D-063）")
    b.add_argument("shoot", help="批次目录（照片所在目录）")
    b.add_argument("--n", type=int, default=0, help="额外想试的张数（例如 --n 1200）")
    b.add_argument("--cover", type=float, default=0.0, help="反推：想覆盖 x%% 要的片要看多少张（例如 --cover 0.5）")
    b.add_argument("--picks", default="", help="你标为要的标签 CSV（filename + y_keep/y_user/y_bad）")

    lr = sub.add_parser("learn", help="读你在 C1 里的改星 → 自动出标签 + 同批 A/B（F3/D-075）")
    lr.add_argument("shoot", help="批次目录（照片所在目录）")
    lr.add_argument("--snapshot", action="store_true", help="只把当前星级冻成快照（覆盖旧的）")
    lr.add_argument("--baseline", default="", help="指定快照 JSON（缺省用最新一份）")

    r = sub.add_parser("regress", help="回归测试：用冻结的期望值检查改动有没有把结果改坏")
    r.add_argument("--only", default="", help="只跑某个集合（名字子串）")
    r.add_argument("--update", action="store_true", help="把当前结果写回期望值（确认改动是有意的）")
    r.add_argument("--verbose", action="store_true")

    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 0

    if a.cmd == "doctor":
        return do_doctor(a)
    if a.cmd == "scenes":
        from autocull import profiles
        if a.json:
            print(json.dumps(profiles.describe(), ensure_ascii=False, indent=2))
        else:
            profiles.main()
            print("\n当前生效：%s ｜ 品味 %s" % (profiles.current(), _taste()))
        return 0
    if a.cmd == "regress":
        from autocull import regress
        return regress.main(only=a.only, update=a.update, verbose=a.verbose)

    if a.cmd == "moveout":
        from autocull import moveout as _mv
        out = Out(f_log(shoot_abs(a.shoot)))
        return _mv.run(shoot_abs(a.shoot), dest=a.dest, tiers=a.tiers,
                       mode="copy" if a.copy else "move",
                       by_tier=not a.flat, include_deep=a.deep, yes=a.yes, out=out)

    if a.cmd == "compare":
        from autocull import compare as _cmp
        return _cmp.run(shoot_abs(a.shoot), a.labels, a.old_tiers)

    if a.cmd == "tune":
        from autocull import tune as _tune
        _ks = [int(x) for x in a.ks.split(",") if x.strip()] if a.ks else None
        return _tune.run(shoot_abs(a.shoot), a.labels, ks=_ks)

    if a.cmd == "budget":
        from autocull import budget as _bud
        return _bud.run(shoot_abs(a.shoot), n=a.n or None, picks=a.picks, cover=a.cover or None)

    if a.cmd == "learn":
        from autocull import learn as _learn
        out = Out(f_log(shoot_abs(a.shoot)))
        try:
            return _learn.run(shoot_abs(a.shoot), baseline=a.baseline,
                              snapshot=a.snapshot, out=out)
        finally:
            if out.path:
                print("\n日志：%s" % out.path, flush=True)
            out.close()

    _fe = (getattr(a, "face_engine", "") or "").strip().lower()
    if _fe:
        os.environ["AUTOCULL_FACE"] = _fe
    # 未指定引擎时自动探测（装了 insightface 才用 buffalo），两种引擎都要配好阈值
    if not os.environ.get("AUTOCULL_FACE"):
        from . import faces as _faces_mod
        _auto = _faces_mod.engine()
        if _auto != "buffalo":
            print("（没检测到 insightface，人脸引擎自动改用 YuNet+SFace：许可干净、0.40 s/张）", flush=True)
    if (os.environ.get("AUTOCULL_FACE") or "buffalo") != "buffalo" and not os.environ.get("AUTOCULL_LEAD_COS"):
        os.environ["AUTOCULL_LEAD_COS"] = "0.60"   # SFace 相似度分布不同（D-070）

    shoot = shoot_abs(a.shoot)
    out = Out(f_log(shoot))
    try:
        if a.cmd == "run":
            return do_run(shoot, out, picks=a.picks, apply_xmp=a.apply,
                          yes=a.yes, force=a.force, strip_old=a.strip_old, scene=a.scene,
                          no_cap=getattr(a, "no_cluster_cap", False),
                          force_nonhuman=getattr(a, "force_nonhuman", False),
                          cut_at=getattr(a, "cut_at", 0.0) or 0.0,
                          visible_pct=getattr(a, "visible_pct", 0.0) or 0.0,
                          recurse=getattr(a, "recurse", False))
        if a.cmd == "extract":
            return do_extract(shoot, out, force=a.force, recurse=getattr(a, "recurse", False))
        if a.cmd == "score":
            sc = a.scene
            if sc and sc.lower() == "auto":
                sc = resolve_scene(shoot, out, "auto")
            return do_score(shoot, out, picks=a.picks, force=a.force, scene=sc,
                            no_cap=getattr(a, "no_cluster_cap", False),
                            cut_at=getattr(a, "cut_at", 0.0) or 0.0,
                            visible_pct=getattr(a, "visible_pct", 0.0) or 0.0,
                            face_w=getattr(a, "face_w", 0.0) or 0.0,
                            top4_pct=getattr(a, "top4_pct", 0.0) or 0.0)
        if a.cmd == "apply":
            return do_apply(shoot, out, yes=a.yes, strip_old=a.strip_old,
                            force_nonhuman=getattr(a, "force_nonhuman", False))
        if a.cmd == "verify":
            return do_verify(shoot, out)
        if a.cmd == "rollback":
            return do_rollback(shoot, out, yes=a.yes)
        if a.cmd == "state":
            return do_state(shoot, out)
    finally:
        if out.path:
            print("\n日志：%s" % out.path, flush=True)
        out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
