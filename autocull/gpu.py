# -*- coding: utf-8 -*-
"""把 pip 装的 CUDA 运行库目录挂进 Windows DLL 搜索路径。

背景：`.venv-gpu` 里已经装了 onnxruntime-gpu 1.29 + nvidia-cublas-cu13 + cudnn-cu13，
但 Windows 默认不搜 `site-packages/nvidia/*/bin`，于是 onnxruntime 报
"cublasLt64_13.dll ... missing" 并静默退回 CPU（9657 张要多花 2–3 小时）。

`os.add_dll_directory()` 必须在 **import onnxruntime 之前** 调用。
"""
import glob
import os
import site
import sys

_DONE = False


def register():
    """把所有 nvidia 的 dll 目录加进搜索路径；幂等。返回加进去的目录数。"""
    global _DONE
    if _DONE or not sys.platform.startswith("win"):
        return 0
    _DONE = True
    roots = []
    try:
        roots += [p for p in site.getsitepackages() if os.path.isdir(p)]
    except Exception:
        pass
    try:
        import sysconfig
        roots.append(sysconfig.get_paths().get("purelib", ""))
    except Exception:
        pass
    n = 0
    seen = set()
    for root in roots:
        if not root:
            continue
        for d in glob.glob(os.path.join(root, "nvidia", "*", "bin*")):
            for cand in (d, os.path.join(d, "x86_64")):
                if os.path.isdir(cand) and cand not in seen:
                    seen.add(cand)
                    try:
                        os.add_dll_directory(cand)
                        os.environ["PATH"] = cand + os.pathsep + os.environ.get("PATH", "")
                        n += 1
                    except Exception:
                        pass
    return n
