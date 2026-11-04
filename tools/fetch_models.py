# -*- coding: utf-8 -*-
"""下载开源许可的人脸模型（YuNet / SFace），放进 assets/。

为什么需要它：这两个模型是「可分发包」的全部模型依赖（MIT + Apache-2.0），
不进 git（38 MB），首次运行 `autocull run --face-engine yunet` 前跑一次即可。

用法：python tools/fetch_models.py
"""
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(HERE, "assets")
# 多源回退：优先官方 HuggingFace，其次国内镜像；可用 AUTOCULL_MODEL_BASE 覆盖
BASES = [
    os.environ.get("AUTOCULL_MODEL_BASE", ""),
    "https://huggingface.co/{repo}/resolve/main/{name}",
    "https://hf-mirror.com/{repo}/resolve/main/{name}",
]
BASES = [b for b in BASES if b]

FILES = [
    ("opencv/face_detection_yunet", "face_detection_yunet_2023mar.onnx", 232589),
    ("opencv/face_recognition_sface", "face_recognition_sface_2021dec.onnx", 38696353),
    ("opencv/face_detection_yunet", "LICENSE", 1085),
    ("opencv/face_recognition_sface", "LICENSE", 11358),
]


def get_multi(repo, name, dst, size):
    for base in BASES:
        if get(base.format(repo=repo, name=name), dst, size):
            return True
    return False


def get(url, dst, size):
    if os.path.exists(dst) and os.path.getsize(dst) == size:
        print("已存在 %s" % os.path.basename(dst))
        return True
    tmp = dst + ".part"
    print("下载 %s ..." % os.path.basename(dst), flush=True)
    try:
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
            f.write(r.read())
    except Exception as e:
        print("  失败：%s" % e)
        return False
    if os.path.getsize(tmp) != size:
        print("  大小不符（%d != %d）" % (os.path.getsize(tmp), size))
        os.remove(tmp)
        return False
    os.replace(tmp, dst)
    return True


def main():
    os.makedirs(ASSETS, exist_ok=True)
    ok = 0
    for repo, name, size in FILES:
        dst = os.path.join(ASSETS, "SFACE_LICENSE" if "sface" in repo and name == "LICENSE" else name)
        if get_multi(repo, name, dst, size):
            ok += 1
    print("\n%d/%d 就绪 → %s" % (ok, len(FILES), ASSETS))
    return 0 if ok == len(FILES) else 1


if __name__ == "__main__":
    sys.exit(main())
