# -*- coding: utf-8 -*-
"""autocull 打包版入口（给不用 Capture One 的人）。

两种用法：
  * 双击 = 图形界面：选照片文件夹 → 选「移动/复制前 30%」→ 开始
  * 命令行：autocull-tool.exe <照片文件夹> [--dest D] [--copy] [--flat] [--deep]

界面版内部就是 "run --face-engine yunet" + "moveout --yes"：
  抽取特征 → 打分分档（前 5% / 5–15% / 15–30%）→ 把这几档搬进新文件夹。
"""
import os
import queue
import sys
import threading
import traceback

# 冻结后 Windows 控制台默认 GBK，autocull 的日志里有 ⚠ → 直接崩；这里统一成 UTF-8 且不抛异常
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


def pipeline(shoot, dest="", mode="move", flat=False, deep=False, q=None,
             xmp=False, strip_old=False, pct=30, recurse=False):
    """跑完整流程，返回 0/1。q 给了就把日志塞队列。

    xmp=True  自用形态：就地写 XMP 星级（Capture One 读），不动照片
    xmp=False 给别人：把前 30% 搬进新文件夹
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
    ap.add_argument("--pct", type=int, default=30, help="可见比例（%%）：10/20/30/40/50，默认 30")
    ap.add_argument("--recurse", action="store_true", help="连子文件夹一起选")
    a = ap.parse_args([shoot] + rest)
    if a.xmp:
        return pipeline(a.shoot, a.dest, "move", a.flat, a.deep,
                        xmp=True, strip_old=a.strip_old, pct=a.pct, recurse=a.recurse)
    return pipeline(a.shoot, a.dest, "copy" if a.copy else "move", a.flat, a.deep,
                    pct=a.pct, recurse=a.recurse)


def _help_text():
    """使用说明页的文本（(tag, 内容) 列表；tag 决定字号/颜色）。"""
    return [
        ("h2", "一分钟上手"),
        ("", "1. 在「① 照片文件夹」选这一场照片所在的目录 —— 只看这一层，不进子文件夹。"),
        ("", "2. 在「② 输出方式」选一种："),
        ("dim", "      · 移动出来：最常用。选中的照片搬到 <照片夹>\\_cull_out\\top30，原文件夹剩下的是没选的。"),
        ("dim", "      · 复制一份：原文件夹完全不动，但占双倍空间。"),
        ("dim", "      · 只写星级 XMP：给 Capture One 用，照片一个字节不动，只改旁边的 .xmp。"),
        ("", "3. 选「可见比例」（默认 30%），点「开始」，等进度条走完。"),

        ("h2", "结果怎么看（先看什么，再看什么）"),
        ("", "· 打开结果文件夹，里面按档分子目录：1_前5%、2_前15%、3_前30%（比例改成 10%/50% 时目录名跟着变）。"),
        ("", "· 顺序：先看 1（最好的），挑完再看 2，还有余力再看 3。挑够了就停，后面的不用看。"),
        ("", "· 想看更细：勾上「深水区精选」，从没进前 30% 的照片里再捞 10%，质量略低但常有惊喜。"),
        ("", "· 只写 XMP 时：在 Capture One 里按星级降序看，5★/4★ → 3★ → 2★。"),
        ("", "· 分档是「排序」，不是「判决」：越往后越可能漏掉你要的片，但不会替你删任何东西。"),
        ("", "· 想补片：没进前三档的照片还在原文件夹里（移动模式），可以自己再翻一遍；"),
        ("dim", "      或者勾「深水区精选」、把可见比例调到 50% 再跑一次（只重算分档，几秒）。"),

        ("h2", "可见比例怎么选"),
        ("", "· 10%：最快，几千张里先扫一眼，漏得多。"),
        ("", "· 30%：常用。1 万张约看 3000 张，约 1 小时看完。"),
        ("", "· 50%：基本不漏，但要多花一倍时间。"),
        ("", "· 拿不准就先用 30%；看完觉得还有好片没出来，改成 50% 再跑一次（只重算分档，几秒钟，不会重新读照片）。"),

        ("h2", "重要注意事项"),
        ("warn", "· 本工具不删除任何照片。移动模式只是搬运；清单 _manifest.csv 与回滚脚本 _rollback_move.py 都在 _cull_out 里。"),
        ("warn", "· 同一个文件夹重复跑是安全的：已经抽过的特征和分档结果会自动复用，不会重复计算。"),
        ("warn", "· 只在同一个窗口里跑一件活；中途关窗口会中断，但重跑会从断点继续。"),
        ("", "· 只写 XMP 模式需要照片目录可写；Capture One 需重新「读取元数据」才看得到星级。"),
        ("", "· 移动模式在同盘内几乎是瞬间改名，不额外占空间；跨盘复制需要约 1 倍照片体积的空闲空间。"),
        ("", "· 速度约 0.4 秒/张（普通 CPU，不装显卡驱动也能跑）：1 万张约 1 小时，主要花在读 RAW 里的小预览。"),
        ("", "· 手上有卡片读得慢的移动硬盘时，先把照片拷到本地盘再跑，会快很多。"),

        ("h2", "常见问题"),
        ("", "· 提示「几乎没有人脸」：这批不像人像/演唱会（风景、产品、远景）。本工具只为人像场景调过，遇到这种会拒写星级，避免整批判错。"),
        ("", "· 提示「缺模型文件」：安装包不完整，重新解压整个 zip（assets 目录要一起）。"),
        ("", "· 日志里「⚠ 有失败照片」：个别文件读不出来，明细在 _cull_out\\autocull\\failed.csv，其余照片照常处理。"),
        ("", "· 结果里没有 0_手选 目录：那是命令行版用 --picks 指定手选清单时才有的档，界面版不涉及。"),
        ("", "· 想撤销移动：运行 _cull_out\\_rollback_move.py（双击或用 python 运行），会把照片按清单搬回原处。"),
    ]


def gui():
    """界面：两个页签 —— 选片（三个输入 + 动作 + 日志）／使用说明。"""
    import re
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    q = queue.Queue()
    root = tk.Tk()
    root.title("AutoCull · 大批量选片")
    _w, _h = 1060, 740
    try:
        _sw, _sh = root.winfo_screenwidth(), root.winfo_screenheight()
        _x, _y = max(0, (_sw - _w) // 2), max(0, (_sh - _h) // 3)
        root.geometry("%dx%d+%d+%d" % (_w, _h, _x, _y))
    except Exception:
        root.geometry("%dx%d" % (_w, _h))
    root.minsize(920, 640)
    if os.environ.get("AUTOCULL_GUI_SIZE"):
        root.geometry(os.environ["AUTOCULL_GUI_SIZE"])

    BG = "#f4f5f7"
    root.configure(bg=BG)
    st = ttk.Style(root)
    for _theme in ("vista", "clam"):
        try:
            st.theme_use(_theme)
            break
        except Exception:
            continue
    st.configure("Title.TLabel", font=("Microsoft YaHei UI", 15, "bold"), background=BG)
    st.configure("Sub.TLabel", font=("Microsoft YaHei UI", 9), foreground="#6b7280", background=BG)
    st.configure("Sec.TLabel", font=("Microsoft YaHei UI", 10, "bold"), background=BG)
    st.configure("Hint.TLabel", font=("Microsoft YaHei UI", 8), foreground="#8a8f98", background=BG)
    st.configure("Stat.TLabel", font=("Microsoft YaHei UI", 9), foreground="#374151", background=BG)
    st.configure("Go.TButton", font=("Microsoft YaHei UI", 11, "bold"))
    st.configure("TRadiobutton", background=BG, font=("Microsoft YaHei UI", 10))
    st.configure("TCheckbutton", background=BG, font=("Microsoft YaHei UI", 10))
    st.configure("Card.TFrame", background=BG)
    st.configure("TFrame", background=BG)
    st.configure("TLabel", background=BG)
    st.configure("TNotebook", background=BG)
    st.configure("TNotebook.Tab", font=("Microsoft YaHei UI", 10), padding=(16, 6))

    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    nb = ttk.Notebook(root)
    nb.grid(row=0, column=0, sticky="nsew", padx=10, pady=8)
    p1 = ttk.Frame(nb, style="Card.TFrame")
    p2 = ttk.Frame(nb, style="Card.TFrame")
    nb.add(p1, text="  选片  ")
    nb.add(p2, text="  使用说明  ")
    for c in range(3):
        p1.columnconfigure(c, weight=1 if c == 0 else 0)
    p1.rowconfigure(11, weight=1)

    # ---------- 标题 ----------
    box = ttk.Frame(p1, style="Card.TFrame")
    box.grid(row=0, column=0, columnspan=3, sticky="ew", padx=18, pady=(16, 4))
    box.columnconfigure(0, weight=1)
    v_title = tk.StringVar(value="挑出这一场最可能出片的 30%")
    ttk.Label(box, textvariable=v_title, style="Title.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Label(box, text="只读照片、按主体质量排序，切成三档；不删除任何照片。第一次用请先看「使用说明」页。",
              style="Sub.TLabel").grid(row=1, column=0, sticky="w", pady=(3, 0))

    def entry_row(parent, row, var, title):
        b = ttk.Frame(parent, style="Card.TFrame")
        b.grid(row=row, column=0, columnspan=3, sticky="ew", padx=18)
        b.columnconfigure(0, weight=1)
        ttk.Entry(b, textvariable=var).grid(row=0, column=0, sticky="ew", ipady=4)
        ttk.Button(b, text="选择…", width=8,
                   command=lambda: var.set(filedialog.askdirectory(title=title) or var.get())
                   ).grid(row=0, column=1, padx=(8, 0))
        return b

    # ---------- ① 照片文件夹 ----------
    ttk.Label(p1, text="① 照片文件夹", style="Sec.TLabel").grid(
        row=1, column=0, columnspan=3, sticky="w", padx=18, pady=(12, 0))
    ttk.Label(p1, text="这一场所有 ARW / JPG 所在目录（默认只看这一层；子文件夹里的照片要勾上右边「含子文件夹」）",
              style="Hint.TLabel").grid(row=2, column=0, columnspan=3, sticky="w", padx=18)
    v_shoot = tk.StringVar(value=os.environ.get("AUTOCULL_GUI_PRE", ""))
    _srow = entry_row(p1, 3, v_shoot, "选照片所在文件夹")
    v_rec = tk.BooleanVar(value=False)
    ttk.Checkbutton(_srow, text="含子文件夹", variable=v_rec).grid(
        row=0, column=2, padx=(10, 0))

    # ---------- ② 输出方式 ----------
    ttk.Label(p1, text="② 输出方式", style="Sec.TLabel").grid(
        row=4, column=0, columnspan=3, sticky="w", padx=18, pady=(14, 0))
    modes = ttk.Frame(p1, style="Card.TFrame")
    modes.grid(row=5, column=0, columnspan=3, sticky="ew", padx=18, pady=(4, 0))
    modes.columnconfigure(0, weight=1)
    v_mode = tk.StringVar(value="move")
    ttk.Radiobutton(modes, text="把选中的移动出来 —— 原文件夹会少掉这些，打开新文件夹就是精华",
                    variable=v_mode, value="move").grid(row=0, column=0, sticky="w")
    ttk.Radiobutton(modes, text="复制一份 —— 原文件夹不动，但占双倍空间",
                    variable=v_mode, value="copy").grid(row=1, column=0, sticky="w", pady=(3, 0))
    ttk.Radiobutton(modes, text="只写星级 XMP —— 给 Capture One 用，照片一个字节都不动",
                    variable=v_mode, value="xmp").grid(row=2, column=0, sticky="w", pady=(3, 0))
    v_deep = tk.BooleanVar(value=False)
    ttk.Checkbutton(modes, text="连「深水区精选」一起（多约 7% 张数，质量略低但常有惊喜）",
                    variable=v_deep).grid(row=3, column=0, sticky="w", pady=(8, 0))

    # ---------- 可见比例 ----------
    prow = ttk.Frame(p1, style="Card.TFrame")
    prow.grid(row=6, column=0, columnspan=3, sticky="ew", padx=18, pady=(12, 0))
    prow.columnconfigure(3, weight=1)
    ttk.Label(prow, text="可见比例", style="Sec.TLabel").grid(row=0, column=0, sticky="w")
    v_pct = tk.StringVar(value="30%")
    cb_pct = ttk.Combobox(prow, textvariable=v_pct, width=6, state="readonly",
                          values=["10%", "20%", "30%", "40%", "50%"])
    cb_pct.grid(row=0, column=1, padx=(10, 10))
    ttk.Label(prow, text="10% 看得最快、漏得多；30% 常用；50% 基本不漏但要多花一倍时间",
              style="Hint.TLabel").grid(row=0, column=2, sticky="w")
    ttk.Label(prow, text="", style="Hint.TLabel").grid(row=0, column=3, sticky="e")

    # ---------- ③ 结果放哪 ----------
    ttk.Label(p1, text="③ 选出结果放哪", style="Sec.TLabel").grid(
        row=7, column=0, columnspan=3, sticky="w", padx=18, pady=(14, 0))
    ttk.Label(p1, text="留空 = 照片文件夹下的 _cull_out\\top30；只写星级模式不需要填",
              style="Hint.TLabel").grid(row=8, column=0, columnspan=3, sticky="w", padx=18)
    v_dest = tk.StringVar()
    fd = entry_row(p1, 9, v_dest, "选输出文件夹")
    ent_dest, bt_dest = fd.winfo_children()

    v_status = tk.StringVar(value="等开始")

    def on_mode(*_):
        xmp = v_mode.get() == "xmp"
        state = "disabled" if xmp else "normal"
        ent_dest.configure(state=state)
        bt_dest.configure(state=state)
        v_status.set("等开始（只写星级模式：直接改照片旁边的 .xmp）" if xmp else "等开始")

    def on_pct(*_):
        v_title.set("挑出这一场最可能出片的 %s" % v_pct.get())

    v_mode.trace_add("write", on_mode)
    v_pct.trace_add("write", on_pct)

    # ---------- 动作条 ----------
    bar = ttk.Frame(p1, style="Card.TFrame")
    bar.grid(row=10, column=0, columnspan=3, sticky="ew", padx=18, pady=(16, 0))
    bar.columnconfigure(2, weight=1)
    b_run = ttk.Button(bar, text="开始", width=11, style="Go.TButton")
    b_run.grid(row=0, column=0)
    b_open = ttk.Button(bar, text="打开结果文件夹", width=15)
    b_open.grid(row=0, column=1, padx=(8, 0))
    pb = ttk.Progressbar(bar, mode="determinate", maximum=100)
    pb.grid(row=0, column=2, sticky="ew", padx=(16, 12))
    ttk.Label(bar, textvariable=v_status, style="Stat.TLabel", anchor="e", width=26
              ).grid(row=0, column=3, sticky="e")

    # ---------- 日志 ----------
    logbox = ttk.Frame(p1, style="Card.TFrame")
    logbox.grid(row=11, column=0, columnspan=3, sticky="nsew", padx=18, pady=(10, 14))
    logbox.columnconfigure(0, weight=1)
    logbox.rowconfigure(0, weight=1)
    log = tk.Text(logbox, height=8, wrap="none", font=("Consolas", 9), bg="#ffffff",
                  fg="#1f2937", relief="solid", borderwidth=1, padx=8, pady=6)
    log.grid(row=0, column=0, sticky="nsew")
    sb = ttk.Scrollbar(logbox, orient="vertical", command=log.yview)
    sb.grid(row=0, column=1, sticky="ns")
    log.configure(yscrollcommand=sb.set)
    if os.environ.get("AUTOCULL_GUI_LOG"):  # 截图/演示用：预填日志
        log.insert("end", os.environ["AUTOCULL_GUI_LOG"].replace("\\n", "\n"))

    # ---------- 使用说明页 ----------
    HELP = _help_text()
    hb = ttk.Frame(p2, style="Card.TFrame")
    hb.grid(row=0, column=0, sticky="nsew", padx=14, pady=12)
    p2.columnconfigure(0, weight=1)
    p2.rowconfigure(0, weight=1)
    hb.columnconfigure(0, weight=1)
    hb.rowconfigure(0, weight=1)
    tx = tk.Text(hb, wrap="word", font=("Microsoft YaHei UI", 10), bg="#ffffff", fg="#1f2937",
                 relief="solid", borderwidth=1, padx=18, pady=14, spacing1=2, spacing3=4)
    tx.grid(row=0, column=0, sticky="nsew")
    ts = ttk.Scrollbar(hb, orient="vertical", command=tx.yview)
    ts.grid(row=0, column=1, sticky="ns")
    tx.configure(yscrollcommand=ts.set)
    tx.tag_configure("h1", font=("Microsoft YaHei UI", 13, "bold"), foreground="#111827",
                     spacing1=10, spacing3=6)
    tx.tag_configure("h2", font=("Microsoft YaHei UI", 10, "bold"), foreground="#1f2937",
                     spacing1=10, spacing3=3)
    tx.tag_configure("warn", foreground="#b45309")
    tx.tag_configure("dim", foreground="#6b7280")
    tx.insert("end", "autocull 使用说明\n", "h1")
    for kind, txt in HELP:
        tx.insert("end", txt + "\n", kind)
    tx.configure(state="disabled")

    state = {"dest": "", "running": False}

    def _dest_now():
        d = v_dest.get().strip()
        if d:
            return d
        s0 = v_shoot.get().strip()
        return os.path.join(s0, "_cull_out", "top30") if s0 else ""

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
            messagebox.showerror("缺模型文件", "assets 下没有 YuNet 模型，安装包不完整")
            return
        if state["running"]:
            return
        state["dest"] = _dest_now()
        state["running"] = True
        b_run.configure(state="disabled", text="运行中…")
        b_open.configure(state="disabled")
        pb.configure(value=0)
        v_status.set("正在读照片…")
        log.delete("1.0", "end")
        mode = v_mode.get()
        pct = int(str(v_pct.get()).replace("%", "") or 30)

        def worker():
            old = sys.stdout, sys.stderr
            sys.stdout = sys.stderr = _Tee(q)
            try:
                rc = pipeline(shoot, v_dest.get().strip(), mode, False, v_deep.get(), q,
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
                    b_run.configure(state="normal", text="开始")
                    b_open.configure(state="normal")
                    if val == 0:
                        pb.configure(value=100)
                        v_status.set("完成")
                        messagebox.showinfo("完成", "跑完了。结果在：\n" + (state["dest"] or "原文件夹"))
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
                               "TCheckbutton", "Text", "TProgressbar"):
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
