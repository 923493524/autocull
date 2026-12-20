# -*- coding: utf-8 -*-
"""AutoCull 打包版入口（给不用 Capture One 的人）。

两种用法：
  * 双击 = 图形界面：选照片文件夹 → 选交付方式 → 开始
  * 命令行：autocull-tool.exe <照片文件夹> [--dest D] [--copy] [--flat]
            [--xmp] [--strip-old] [--pct 40] [--recurse]

界面版内部就是 "run --face-engine yunet" + （"apply" 或 "moveout --yes"）：
  抽取特征 → 打分分档（4★ 前 20% / 3★ 20–40% / 1★ 建议删 / 0★ 不用看）
  → 写 XMP 星级，或把精选搬进新文件夹。
"""
import os
import queue
import sys
import threading
import traceback

# 冻结后 Windows 控制台默认 GBK，日志里有 ⚠ → 直接崩；这里统一成 UTF-8 且不抛异常
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if os.name == "nt" and sys.stdout is not None and sys.stdout.isatty():
    try:
        os.system("chcp 65001 >nul 2>&1")
    except Exception:
        pass


def _root():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


ROOT = _root()
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 冻结后被 `_run_py` 转发过来的脚本（deliver.py / write_xmp.py / 回滚脚本）
_RUNPY = os.environ.pop("AUTOCULL_RUNPY", "")
if _RUNPY:
    import runpy
    sys.argv = [_RUNPY] + sys.argv[1:]
    runpy.run_path(_RUNPY, run_name="__main__")
    sys.exit(0)


class _Tee(object):
    """把 autocull 的 print 送进队列，界面线程再取出来显示。"""

    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(("log", s))

    def flush(self):
        pass


FACE = os.environ.get("AUTOCULL_PACK_FACE", "yunet")  # 自用包里可以改成 buffalo


def _version():
    try:
        from autocull import cli
        return str(cli.VERSION)
    except Exception:
        return ""


def pipeline(shoot, dest="", mode="move", flat=False, deep=False, q=None,
             xmp=False, strip_old=False, pct=40, recurse=False):
    """跑完整流程，返回 0/1。q 给了就把日志塞队列。

    xmp=True  自用形态：就地写 XMP 星级（Capture One 读），不动照片
    xmp=False 给别人：把精选（4★+3★）搬/复制进新文件夹
    """
    os.environ["AUTOCULL_FACE"] = FACE
    if FACE != "buffalo":
        os.environ.setdefault("AUTOCULL_LEAD_COS", "0.60")
    from autocull import cli

    argv = ["run", shoot, "--face-engine", FACE]
    if pct:
        argv += ["--visible-pct", str(int(pct))]
    if recurse:
        argv.append("--recurse")
    rc = cli.main(argv)
    if rc not in (0, None):
        return rc
    if xmp:
        ap = ["apply", shoot, "--yes"]
        if strip_old:
            ap.append("--strip-old")
        return cli.main(ap) or 0
    mv = ["moveout", shoot, "--yes"]
    if dest:
        mv += ["--dest", dest]
    if mode == "copy":
        mv.append("--copy")
    if flat:
        mv.append("--flat")
    if deep:
        mv.append("--deep")
    return cli.main(mv) or 0


def run_cli(args):
    from autocull import cli
    if not args:
        return 2
    if args[0] in ("-V", "--version"):
        _exe = os.path.basename(sys.executable).rsplit(".", 1)[0]
        print("%s %s" % (_exe or "autocull-tool", cli.VERSION))
        return 0
    shoot = args[0]
    rest = args[1:]
    import argparse
    ap = argparse.ArgumentParser(prog="autocull-tool")
    ap.add_argument("shoot")
    ap.add_argument("--dest", default="")
    ap.add_argument("--copy", action="store_true")
    ap.add_argument("--flat", action="store_true")
    ap.add_argument("--deep", action="store_true")
    ap.add_argument("--xmp", action="store_true", help="就地写 XMP 星级（自己用 C1），不搬照片")
    ap.add_argument("--strip-old", action="store_true", help="同时清掉旧体系标签（配合 --xmp）")
    ap.add_argument("--pct", type=int, default=40,
                    help="审阅范围（%%）：20/30/40/50，默认 40（4★ 前 20%% + 3★ 20–40%%）")
    ap.add_argument("--recurse", action="store_true", help="连子文件夹一起选")
    a = ap.parse_args([shoot] + rest)
    if a.xmp:
        return pipeline(a.shoot, a.dest, "move", a.flat, a.deep,
                        xmp=True, strip_old=a.strip_old, pct=a.pct, recurse=a.recurse)
    return pipeline(a.shoot, a.dest, "copy" if a.copy else "move", a.flat, a.deep,
                    pct=a.pct, recurse=a.recurse)


def _tier_counts(shoot):
    """跑完从 tiers.csv 数一下各档张数（给完成提示用）。返回 (dict, 总数) 或 (None, 0)。"""
    import csv
    p = os.path.join(shoot, "_cull_out", "autocull", "tiers.csv")
    if not os.path.exists(p):
        return None, 0
    cnt = {}
    try:
        with open(p, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                rt = r.get("rating") or ""
                cnt[rt] = cnt.get(rt, 0) + 1
    except Exception:
        return None, 0
    return cnt, sum(cnt.values())


# ======================================================================
#  使用说明页文本
# ======================================================================
def _help_text():
    """使用说明页的文本（(tag, 内容) 列表；tag 决定字号/颜色）。"""
    return [
        ("h2", "三步用起来"),
        ("", "1. 「照片文件夹」选这一场照片所在的目录（ARW 或 JPG）。默认只读这一层，子文件夹要勾「含子文件夹」。"),
        ("", "2. 「交付方式」选一种：写星级 / 移到新文件夹 / 复制到新文件夹。"),
        ("", "3. 「看多少」选 40%（推荐），点「开始」，等进度条走完。"),
        ("dim", "    第一次跑 1 万张约 70 分钟；同一个文件夹再跑只重算分档，几秒钟。"),

        ("h2", "四档是什么意思"),
        ("", "4★　最好的约 20%：先看这一档。"),
        ("", "3★　20%–40%：4★ 看完还有余力，接着看这一档。"),
        ("", "1★　明显不行的（虚焦、侧背身、过曝、大屏洗光等）：建议删，看一眼再动手。"),
        ("", "0★　其余 60%：默认不用看，留在原处等你随时翻。"),

        ("h2", "交付方式怎么选"),
        ("", "· 写星级（给 Capture One）：照片一个字节都不动，只在旁边写 .xmp。"),
        ("dim", "    在 C1 里按星级降序看：5★/4★ → 3★ → 1★。C1 记得先「读取元数据」。"),
        ("", "· 移到新文件夹：原文件夹会少掉选中的照片，结果在 照片夹\\_cull_out\\精选\\。"),
        ("dim", "    里面按档分子目录「1_前20%」「2_前40%」，按顺序看即可。"),
        ("", "· 复制到新文件夹：原文件夹不动，但要多占一份空间（照片小可以这么用）。"),

        ("h2", "看多少合适"),
        ("", "· 20%：最快（1 万张约看 2000 张 / 50 分钟），漏得多。"),
        ("", "· 40%：推荐（1 万张约看 4000 张 / 100 分钟），4★ 全看 + 3★ 兜底。"),
        ("", "· 50%：基本不漏，时间再多 25%。"),
        ("dim", "  拿不准就先用 40%；嫌慢就改 30% 再跑一次（只重算分档，不会重新读照片）。"),

        ("h2", "它是怎么排的"),
        ("", "· 只读 RAW 里自带的小预览图，不解 RAW、不改照片。"),
        ("", "· 先筛掉明显不行的（没有人脸、糊了、侧背身、曝光极端、被大屏洗光）。"),
        ("", "· 剩下的按「脸好不好看」打分：眼睛大小、五官、脸部清晰度 → 再切成 4★ / 3★。"),
        ("", "· 同一段连拍（几乎是同一瞬间的几张）有名额上限：拍得多的大簇多给几个名额，"),
        ("dim", "  少的少给，避免一整段都是同一个表情。"),

        ("h2", "注意事项"),
        ("warn", "· 本工具不删除任何照片。移动只是搬运，清单与回滚脚本都在 _cull_out 里。"),
        ("warn", "· 同一个文件夹可以放心重复跑：已经算过的特征会自动复用。"),
        ("warn", "· 它只对「以人物为主」的照片调过（演唱会 / 活动 / 人像）。风景、产品、远景批会被拒绝写星，"),
        ("dim", "    避免整批判错 —— 命令行加 --force-nonhuman 可以强行跑。"),
        ("", "· 速度约 0.4 秒/张（普通 CPU 即可，不装显卡驱动）：1 万张约 1 小时，主要在读预览。"),
        ("", "· 照片放在慢速移动硬盘上时，先拷到本地盘再跑会快很多。"),

        ("h2", "出了问题怎么办"),
        ("", "· 想撤销移动：运行 照片夹\\_cull_out\\_rollback_move.py，会按清单把照片搬回原处。"),
        ("", "· 想撤销写星级：运行 照片夹\\_cull_out\\_rollback_v18.py，会还原写入前的 .xmp。"),
        ("", "· 提示「几乎没有人脸」：这批不像人像照片，本工具不适合，会拒绝写星级。"),
        ("", "· 提示「缺模型文件」：解压不完整，重新解压整个 zip（assets 目录要一起）。"),
        ("", "· 日志里「⚠ 有失败照片」：个别文件读不出来，明细在 _cull_out\\autocull\\failed.csv，其余照常。"),
    ]


def gui():
    """界面：两个页签 —— 选片 / 使用说明。"""
    import re
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    q = queue.Queue()
    root = tk.Tk()
    root.title("AutoCull · 大批量选片")
    _w, _h = 1100, 840
    try:
        _sw, _sh = root.winfo_screenwidth(), root.winfo_screenheight()
        _x, _y = max(0, (_sw - _w) // 2), max(0, (_sh - _h) // 3)
        root.geometry("%dx%d+%d+%d" % (_w, _h, _x, _y))
    except Exception:
        root.geometry("%dx%d" % (_w, _h))
    root.minsize(960, 700)
    if os.environ.get("AUTOCULL_GUI_SIZE"):
        root.geometry(os.environ["AUTOCULL_GUI_SIZE"])

    BG = "#eef1f5"
    CARD = "#ffffff"
    LINE = "#dfe4ea"
    INK = "#111827"
    MUTE = "#6b7280"
    ACCENT = "#2563eb"
    ACCENT_H = "#1d4ed8"
    FONT = "Microsoft YaHei UI"
    root.configure(bg=BG)
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except Exception:
        pass
    st.configure("Page.TFrame", background=BG)
    st.configure("Card.TFrame", background=CARD)
    st.configure("Card.TLabel", background=CARD, foreground=INK, font=(FONT, 9))
    st.configure("Step.TLabel", background=CARD, foreground=ACCENT, font=(FONT, 9, "bold"))
    st.configure("Sec.TLabel", background=CARD, foreground=INK, font=(FONT, 11, "bold"))
    st.configure("Hint.TLabel", background=CARD, foreground=MUTE, font=(FONT, 9))
    st.configure("Stat.TLabel", background=BG, foreground="#374151", font=(FONT, 9))
    st.configure("Card.TRadiobutton", background=CARD, foreground=INK, font=(FONT, 10))
    st.map("Card.TRadiobutton", background=[("active", CARD)])
    st.configure("Card.TCheckbutton", background=CARD, foreground="#374151", font=(FONT, 9))
    st.map("Card.TCheckbutton", background=[("active", CARD)])
    st.configure("Card.TEntry", fieldbackground="#ffffff", bordercolor=LINE, lightcolor=LINE,
                 darkcolor=LINE, padding=6)
    st.configure("Soft.TButton", background="#ffffff", foreground="#374151", bordercolor=LINE,
                 lightcolor="#ffffff", darkcolor="#ffffff", padding=(12, 6), font=(FONT, 9))
    st.map("Soft.TButton", background=[("active", "#f3f4f6")], bordercolor=[("active", "#c7d2fe")])
    st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(6, 4, 0, 0))
    st.configure("TNotebook.Tab", background="#e2e7ee", foreground="#4b5563", padding=(18, 7),
                 font=(FONT, 10))
    st.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", ACCENT)])
    st.configure("Bar.Horizontal.TProgressbar", background=ACCENT, troughcolor="#dbe3ef",
                 bordercolor="#dbe3ef", lightcolor=ACCENT, darkcolor=ACCENT)

    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    nb = ttk.Notebook(root)
    nb.grid(row=0, column=0, sticky="nsew", padx=8, pady=(6, 8))
    p1 = ttk.Frame(nb, style="Page.TFrame")
    p2 = ttk.Frame(nb, style="Page.TFrame")
    nb.add(p1, text="  选片  ")
    nb.add(p2, text="  使用说明  ")
    p1.columnconfigure(0, weight=1)
    p1.rowconfigure(6, weight=1)

    # ---------------- 顶部标题条 ----------------
    hd = tk.Frame(p1, bg=BG)
    hd.grid(row=0, column=0, sticky="ew", padx=6, pady=(8, 4))
    hd.columnconfigure(0, weight=1)
    tk.Label(hd, text="AutoCull", bg=BG, fg=INK, font=(FONT, 18, "bold")).grid(row=0, column=0, sticky="w")
    _ver = _version()
    tk.Label(hd, text=("v" + _ver) if _ver else "", bg=BG, fg=MUTE, font=(FONT, 9)
             ).grid(row=0, column=1, sticky="e")
    v_title = tk.StringVar(value="把这一场最可能出片的 40% 挑出来")
    tk.Label(hd, textvariable=v_title, bg=BG, fg="#374151", font=(FONT, 10)
             ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

    def card(row, weight=0):
        f = tk.Frame(p1, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        f.grid(row=row, column=0, sticky="nsew" if weight else "ew", padx=6, pady=5)
        f.columnconfigure(0, weight=1)
        return f

    # ---------------- ① 照片文件夹 ----------------
    c1 = card(1)
    c1.columnconfigure(0, weight=0)
    c1.columnconfigure(1, weight=1)
    ttk.Label(c1, text="第 1 步", style="Step.TLabel").grid(row=0, column=0, sticky="w", padx=(16, 8), pady=(12, 0))
    ttk.Label(c1, text="照片文件夹", style="Sec.TLabel").grid(row=0, column=1, sticky="w", pady=(12, 0))
    v_shoot = tk.StringVar(value=os.environ.get("AUTOCULL_GUI_PRE", ""))
    ttk.Entry(c1, textvariable=v_shoot, style="Card.TEntry").grid(
        row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(8, 0))
    bt = ttk.Button(c1, text="选择…", style="Soft.TButton", width=8,
                    command=lambda: v_shoot.set(filedialog.askdirectory(title="选照片所在文件夹") or v_shoot.get()))
    bt.grid(row=1, column=2, padx=(8, 6), pady=(8, 0), sticky="e")
    v_rec = tk.BooleanVar(value=False)
    ttk.Checkbutton(c1, text="含子文件夹", variable=v_rec, style="Card.TCheckbutton").grid(
        row=1, column=3, padx=(4, 14), pady=(8, 0), sticky="e")
    ttk.Label(c1, text="这一场照片（ARW / JPG）所在的文件夹；默认只读这一层。",
              style="Hint.TLabel").grid(row=2, column=0, columnspan=4, sticky="w", padx=16, pady=(6, 12))

    # ---------------- ② 交付方式 ----------------
    c2 = card(2)
    c2.columnconfigure(0, weight=0)
    c2.columnconfigure(1, weight=1)
    ttk.Label(c2, text="第 2 步", style="Step.TLabel").grid(row=0, column=0, sticky="nw", padx=(16, 8), pady=(12, 0))
    ttk.Label(c2, text="交付方式", style="Sec.TLabel").grid(row=0, column=1, sticky="w", pady=(12, 0))
    v_mode = tk.StringVar(value=os.environ.get("AUTOCULL_GUI_MODE", "xmp"))
    m1 = ttk.Radiobutton(c2, text="写进照片旁边的星级 —— 给 Capture One 用，照片一字节不动",
                         variable=v_mode, value="xmp", style="Card.TRadiobutton")
    m1.grid(row=1, column=1, sticky="w", pady=(8, 0))
    m2 = ttk.Radiobutton(c2, text="把精选移到新文件夹 —— 原文件夹会少掉这些照片",
                         variable=v_mode, value="move", style="Card.TRadiobutton")
    m2.grid(row=2, column=1, sticky="w", pady=(4, 0))
    m3 = ttk.Radiobutton(c2, text="把精选复制到新文件夹 —— 原文件夹不动，占双倍空间",
                         variable=v_mode, value="copy", style="Card.TRadiobutton")
    m3.grid(row=3, column=1, sticky="w", pady=(4, 0))
    v_mdesc = tk.StringVar()
    ttk.Label(c2, textvariable=v_mdesc, style="Hint.TLabel").grid(
        row=4, column=1, sticky="w", pady=(6, 0), padx=(22, 14))

    v_dest = tk.StringVar()
    dest_row = tk.Frame(c2, bg=CARD)
    dest_row.grid(row=5, column=1, sticky="ew", padx=(22, 14), pady=(8, 0))
    dest_row.columnconfigure(0, weight=1)
    ent_dest = ttk.Entry(dest_row, textvariable=v_dest, style="Card.TEntry")
    ent_dest.grid(row=0, column=0, sticky="ew")
    bt_dest = ttk.Button(dest_row, text="选择…", style="Soft.TButton", width=8,
                         command=lambda: v_dest.set(filedialog.askdirectory(title="选输出文件夹") or v_dest.get()))
    bt_dest.grid(row=0, column=1, padx=(8, 0))
    v_desthint = tk.StringVar()
    lbl_desthint = ttk.Label(c2, textvariable=v_desthint, style="Hint.TLabel")
    lbl_desthint.grid(row=6, column=1, sticky="w", padx=(22, 14), pady=(4, 12))

    # ---------------- ③ 看多少 ----------------
    c3 = card(3)
    c3.columnconfigure(0, weight=0)
    c3.columnconfigure(1, weight=1)
    ttk.Label(c3, text="第 3 步", style="Step.TLabel").grid(row=0, column=0, sticky="nw", padx=(16, 8), pady=(12, 0))
    ttk.Label(c3, text="看多少", style="Sec.TLabel").grid(row=0, column=1, sticky="w", pady=(12, 0))
    prow = tk.Frame(c3, bg=CARD)
    prow.grid(row=1, column=1, sticky="w", pady=(8, 0))
    v_pct = tk.StringVar(value="40%")
    for i, opt in enumerate(("20%", "30%", "40%", "50%")):
        ttk.Radiobutton(prow, text=opt, variable=v_pct, value=opt,
                        style="Card.TRadiobutton").grid(row=0, column=i, padx=(0, 18))
    v_pdesc = tk.StringVar()
    ttk.Label(c3, textvariable=v_pdesc, style="Hint.TLabel").grid(
        row=2, column=1, sticky="w", pady=(6, 12), padx=(2, 14))

    # ---------------- 动作条 ----------------
    bar = tk.Frame(p1, bg=BG)
    bar.grid(row=4, column=0, sticky="ew", padx=6, pady=(4, 2))
    bar.columnconfigure(2, weight=1)
    b_run = tk.Button(bar, text="开始", width=10, bg=ACCENT, fg="#ffffff", activebackground=ACCENT_H,
                      activeforeground="#ffffff", relief="flat", bd=0, cursor="hand2",
                      font=(FONT, 11, "bold"), pady=7)
    b_run.grid(row=0, column=0)
    b_open = ttk.Button(bar, text="打开结果文件夹", style="Soft.TButton")
    b_open.grid(row=0, column=1, padx=(8, 0))
    pb = ttk.Progressbar(bar, mode="determinate", maximum=100,
                         style="Bar.Horizontal.TProgressbar")
    pb.grid(row=0, column=2, sticky="ew", padx=(16, 12))
    v_status = tk.StringVar(value="等开始")
    ttk.Label(bar, textvariable=v_status, style="Stat.TLabel", anchor="e", width=26
              ).grid(row=0, column=3, sticky="e")

    # ---------------- 日志 ----------------
    c6 = card(6, weight=1)
    c6.columnconfigure(0, weight=1)
    c6.rowconfigure(1, weight=1)
    ttk.Label(c6, text="运行日志", style="Hint.TLabel").grid(row=0, column=0, sticky="w", padx=14, pady=(8, 2))
    lf = tk.Frame(c6, bg=CARD)
    lf.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 12))
    lf.columnconfigure(0, weight=1)
    lf.rowconfigure(0, weight=1)
    log = tk.Text(lf, height=8, wrap="none", font=("Consolas", 9), bg="#fbfcfd",
                  fg="#1f2937", relief="flat", highlightbackground=LINE, highlightthickness=1,
                  padx=8, pady=6)
    log.grid(row=0, column=0, sticky="nsew")
    sb = ttk.Scrollbar(lf, orient="vertical", command=log.yview)
    sb.grid(row=0, column=1, sticky="ns")
    log.configure(yscrollcommand=sb.set)
    if os.environ.get("AUTOCULL_GUI_LOG"):  # 截图/演示用：预填日志
        log.insert("end", os.environ["AUTOCULL_GUI_LOG"].replace("\\n", "\n"))

    MODE_DESC = {
        "xmp": "不动照片，只改旁边的 .xmp：4★ 先看 → 3★ 接着看 → 1★ 建议删 → 0★ 不用看。C1 记得「读取元数据」。",
        "move": "结果放在 照片夹\\_cull_out\\精选\\，里面按档分子目录（1_前20% / 2_前40%）。原文件夹会少掉这些照片。",
        "copy": "结果放在 照片夹\\_cull_out\\精选\\，原文件夹完全不动；会多占一份照片空间。",
    }
    PCT_DESC = {
        "20%": "4★ 前 10% + 3★ 10–20%：1 万张约看 2000 张（约 50 分钟），漏得多。",
        "30%": "4★ 前 15% + 3★ 15–30%：1 万张约看 3000 张（约 75 分钟）。",
        "40%": "4★ 前 20% + 3★ 20–40%：1 万张约看 4000 张（约 100 分钟）。推荐。",
        "50%": "4★ 前 25% + 3★ 25–50%：1 万张约看 5000 张（约 125 分钟），基本不漏。",
    }

    def on_mode(*_):
        m = v_mode.get()
        v_mdesc.set("当前：" + MODE_DESC[m])
        xmp = m == "xmp"
        state = "disabled" if xmp else "normal"
        ent_dest.configure(state=state)
        bt_dest.configure(state=state)
        v_desthint.set("留空 = 照片夹\\_cull_out\\精选。")
        if xmp:
            dest_row.grid_remove()
            lbl_desthint.grid_remove()
        else:
            dest_row.grid()
            lbl_desthint.grid()
        v_title.set("把这一场最可能出片的 %s 写进星级" % v_pct.get() if xmp
                    else "把这一场最可能出片的 %s 挑出来" % v_pct.get())

    def on_pct(*_):
        v_pdesc.set(PCT_DESC.get(v_pct.get(), ""))
        v_title.set(("把这一场最可能出片的 %s 写进星级" % v_pct.get())
                    if v_mode.get() == "xmp" else ("把这一场最可能出片的 %s 挑出来" % v_pct.get()))

    v_mode.trace_add("write", on_mode)
    v_pct.trace_add("write", on_pct)

    # ---------------- 使用说明页 ----------------
    HELP = _help_text()
    hb = tk.Frame(p2, bg=CARD, highlightbackground=LINE, highlightthickness=1)
    hb.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
    p2.columnconfigure(0, weight=1)
    p2.rowconfigure(0, weight=1)
    hb.columnconfigure(0, weight=1)
    hb.rowconfigure(0, weight=1)
    tx = tk.Text(hb, wrap="word", font=(FONT, 10), bg=CARD, fg="#1f2937", relief="flat",
                 padx=22, pady=16, spacing1=2, spacing3=4, highlightthickness=0)
    tx.grid(row=0, column=0, sticky="nsew")
    ts = ttk.Scrollbar(hb, orient="vertical", command=tx.yview)
    ts.grid(row=0, column=1, sticky="ns")
    tx.configure(yscrollcommand=ts.set)
    tx.tag_configure("h1", font=(FONT, 15, "bold"), foreground=INK, spacing1=6, spacing3=10)
    tx.tag_configure("h2", font=(FONT, 11, "bold"), foreground=ACCENT, spacing1=14, spacing3=4)
    tx.tag_configure("warn", foreground="#b45309")
    tx.tag_configure("dim", foreground=MUTE)
    tx.insert("end", "使用说明\n", "h1")
    for kind, txt in HELP:
        tx.insert("end", txt + "\n", kind)
    tx.configure(state="disabled")

    state = {"dest": "", "running": False}

    def _dest_now():
        d = v_dest.get().strip()
        if d:
            return d
        s0 = v_shoot.get().strip()
        return os.path.join(s0, "_cull_out", "精选") if s0 else ""

    def on_open():
        d = state["dest"] or _dest_now()
        target = d if (d and os.path.isdir(d)) else v_shoot.get().strip()
        if target and os.path.isdir(target):
            try:
                os.startfile(target)
                return
            except Exception:
                pass
        messagebox.showinfo("还没有结果", "先跑一次，或者手动打开那个文件夹。")

    def on_run():
        shoot = v_shoot.get().strip()
        if not shoot or not os.path.isdir(shoot):
            messagebox.showerror("缺少照片文件夹", "先选一个里面有照片的文件夹")
            return
        if not os.path.exists(os.path.join(ROOT, "assets", "face_detection_yunet_2023mar.onnx")):
            messagebox.showerror("缺模型文件", "assets 下没有 YuNet 模型，安装包不完整，请重新解压整个 zip。")
            return
        if state["running"]:
            return
        mode = v_mode.get()
        state["dest"] = _dest_now() if mode != "xmp" else ""
        state["running"] = True
        b_run.configure(state="disabled", text="运行中…", bg="#9aa6b8")
        b_open.configure(state="disabled")
        pb.configure(value=0)
        v_status.set("正在读照片…")
        log.delete("1.0", "end")
        pct = int(str(v_pct.get()).replace("%", "") or 40)

        def worker():
            old = sys.stdout, sys.stderr
            sys.stdout = sys.stderr = _Tee(q)
            try:
                rc = pipeline(shoot, v_dest.get().strip(), mode, False, False, q,
                              xmp=(mode == "xmp"), pct=pct, recurse=v_rec.get())
                q.put(("done", rc))
            except Exception:
                q.put(("log", "\n出错了：\n" + traceback.format_exc()))
                q.put(("done", 1))
            finally:
                sys.stdout, sys.stderr = old

        threading.Thread(target=worker, daemon=True).start()

    PROG = re.compile(r"\b(\d+)\s*/\s*(\d+)\b")

    def poll():
        try:
            while True:
                kind, val = q.get_nowait()
                if kind == "log":
                    log.insert("end", val)
                    log.see("end")
                    lines = [x for x in val.strip().splitlines() if x.strip()]
                    if not lines:
                        continue
                    last = lines[-1].strip()
                    m = PROG.search(last)
                    if m and int(m.group(2)) > 0:
                        cur, tot = int(m.group(1)), int(m.group(2))
                        pb.configure(value=100.0 * cur / tot)
                        v_status.set("已处理 %d / %d 张" % (cur, tot))
                    elif last and not last.startswith("$"):
                        v_status.set(last[:34])
                elif kind == "done":
                    state["running"] = False
                    b_run.configure(state="normal", text="开始", bg=ACCENT)
                    b_open.configure(state="normal")
                    if val == 0:
                        pb.configure(value=100)
                        v_status.set("完成")
                        shoot = v_shoot.get().strip()
                        cnt, tot = _tier_counts(shoot)
                        extra = ""
                        if cnt is not None:
                            extra = ("\n\n共 %d 张：4★ %s ｜ 3★ %s ｜ 1★ %s ｜ 0★ %s"
                                     % (tot, cnt.get("4", 0), cnt.get("3", 0),
                                        cnt.get("1", 0), cnt.get("0", 0)))
                        where = state["dest"] or shoot
                        tip = ("\n\n在 Capture One 里按星级降序看：4★ → 3★（1★ 是建议删的）。"
                               if v_mode.get() == "xmp" else "\n\n结果在：" + where)
                        messagebox.showinfo("跑完了", "处理完成。" + extra + tip)
                    else:
                        pb.configure(value=0)
                        v_status.set("有错误，看下面日志")
                        messagebox.showwarning("有问题", "中途出错，请看下面的日志。")
        except queue.Empty:
            pass
        root.after(150, poll)

    b_run.configure(command=on_run)
    b_open.configure(command=on_open)
    on_mode()
    on_pct()

    if os.environ.get("AUTOCULL_GUI_DUMP"):
        if os.environ.get("AUTOCULL_GUI_TAB"):
            try:
                nb.select(int(os.environ["AUTOCULL_GUI_TAB"]))
            except Exception:
                pass

        def _dump():
            root.update_idletasks()
            bad, boxes = [], []

            def walk(w):
                try:
                    if not w.winfo_ismapped():
                        return
                    rq, aw = w.winfo_reqwidth(), w.winfo_width()
                    cls = w.winfo_class()
                    if rq > aw + 1 and cls in ("TLabel", "TButton", "TRadiobutton",
                                               "TCheckbutton", "Label", "Button"):
                        try:
                            _t = str(w.cget("text"))[:30]
                        except Exception:
                            _t = "?"
                        bad.append((cls, _t, rq, aw))
                    if cls in ("TLabel", "TButton", "TEntry", "TRadiobutton", "TCombobox",
                               "TCheckbutton", "Text", "TProgressbar", "Label"):
                        x, y = w.winfo_rootx(), w.winfo_rooty()
                        bx, by = root.winfo_rootx(), root.winfo_rooty()
                        try:
                            _t = str(w.cget("text"))[:18]
                        except Exception:
                            _t = "log"
                        boxes.append((cls, _t, x - bx, y - by, w.winfo_width(), w.winfo_height()))
                except Exception:
                    pass
                for c in w.winfo_children():
                    walk(c)

            walk(root)
            for b in boxes:
                print("BOX %-14s x=%3d y=%3d w=%3d h=%3d | %s" % (b[0], b[2], b[3], b[4], b[5], b[1]))
            ov = []
            for a in range(len(boxes)):
                for c in range(a + 1, len(boxes)):
                    A, C = boxes[a], boxes[c]
                    if (A[2] < C[2] + C[4] and C[2] < A[2] + A[4]
                            and A[3] < C[3] + C[5] and C[3] < A[3] + A[5]):
                        ov.append((A[1], C[1]))
            print("CLIPPED:", bad)
            print("OVERLAP:", ov)
            print("SIZE:", root.winfo_width(), root.winfo_height())
            shot = os.environ.get("AUTOCULL_GUI_SHOT")
            if shot:
                try:
                    from PIL import ImageGrab
                    x, y = root.winfo_rootx(), root.winfo_rooty()
                    ImageGrab.grab(bbox=(x, y, x + root.winfo_width(),
                                         y + root.winfo_height())).save(shot)
                    print("SHOT:", shot)
                except Exception as e:
                    print("SHOT FAIL:", e)
            root.destroy()

        root.after(int(os.environ.get("AUTOCULL_GUI_DELAY", "800")), _dump)

    root.after(150, poll)
    root.mainloop()
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(run_cli(sys.argv[1:]))
    sys.exit(gui())
