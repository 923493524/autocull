# -*- coding: utf-8 -*-
"""不变量测试（无 pytest 依赖，直接跑：python tools/selftest.py）。

这些是被真事故逼出来的规则，任何一次改动都必须仍然成立：
  T1 无脸 → S1/S2/S3/S5 必须为 0，且 E 不得高于 30（不许靠背景细节冒充主体）
  T2 主体极小 → 必须走 atmos 通道，不与人脸通道比 E
  T3 _tail 单调：越靠近舒适区分数越高，且舒适区内恒为 1
  T4 AUC 实现正确（完全可分 = 1.0，随机 = 0.5，反向 = 0.0）
  T5 E 对 S2 单调：其它条件不变，锐度更高 → E 不得更低
  T6 屏幕/死黑/死白只在尾部扣分：舒适区拍平后分数不变
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from autocull import components as C
from autocull.metrics import auc, ndcg_at

FAIL = []


def check(name, cond, extra=""):
    if cond:
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s %s" % (name, extra))
        FAIL.append(name)


BASE = dict(f_det=0.85, f_area=0.012, f_iod=170.0, f_yaw_p=0.10, f_lm_inside=0.95,
            f_frontal=0.75, f_ear_L=0.35, f_mouth_open_px=0.6,
            fc_blk_ratio=12.0, fc_aniso=0.28, e_acut_min=0.060, f_acut=0.050,
            fc_acut=0.070, g_acut=0.30,
            fc_x_hot_pct=0.0005, fc_x_dark_pct=0.20, fc_x_luma=55.0,
            x_luma=45.0, x_dark_pct=0.25, x_hot_pct=0.0005, x_grid=20.0,
            f_m_t=0.10, f_m_b=0.15, f_cx=1536, w=3072, h=4608)


def row(**kw):
    f = dict(BASE); f.update(kw); f["filename"] = "t.ARW"
    return C.score_row(f)


print("T1 无脸不得冒充主体")
s = row(f_det=None, f_area=None, f_iod=None)
check("无脸 S1=S2=S3=S5=0", s["S1"] == 0 and s["S2"] == 0 and s["S3"] == 0 and s["S5"] == 0, s)
check("无脸 E=0（不参与人脸通道排序）", s["E"] == 0, "E=%.1f" % s["E"])
check("无脸 氛围分单独给出", s.get("E_atm") is not None, s.get("E_atm"))
check("两套分总是都在", s.get("E_gate") is not None and s.get("E_rank") is not None)
check("无脸 走 atmos 通道", s.get("channel") == "atmos", s.get("channel"))

print("T2 主体极小走 atmos")
s = row(f_area=0.0010)
check("area<0.2% → atmos", s.get("channel") == "atmos", s.get("channel"))

print("T3 _tail 形态")
check("舒适带内恒为 1", C._band(60, 28, 118, 12, 190) == 1.0)
check("越大越好：尾部掉到 0", C._lo_tail(10, 45, 14) < 0.05)
check("越小越好：舒适区为 1", C._hi_tail(6, 45, 95) == 1.0)
check("左端 0", abs(C._band(12, 28, 118, 12, 190)) < 1e-9)
check("右端 0", abs(C._band(190, 28, 118, 12, 190)) < 1e-9)
check("左端单调", C._band(18, 28, 118, 12, 190) < C._band(24, 28, 118, 12, 190))
check("None 安全", C._band(None, 28, 118, 12, 190) is None)

print("T4 AUC 实现")
check("完全可分 = 1", abs(auc([3, 4, 5], [0, 1, 2])[0] - 1.0) < 1e-9)
check("反向 = 0", abs(auc([0, 1, 2], [3, 4, 5])[0]) < 1e-9)
check("随机 ≈ 0.5", abs(auc([1, 2, 3], [1, 2, 3])[0] - 0.5) < 0.01)
check("样本不足返回 nan", auc([1], [2])[0] != auc([1], [2])[0])

print("T5 E 对锐度单调")
prev = -1
mono = True
for v in (30, 15, 8, 4, 2):
    e = row(fc_blk_ratio=v)["E"]
    if e < prev - 1e-9:
        mono = False
    prev = e
check("blk_ratio 越低 E 越高", mono)

print("T6 光只做尾部")
a = row(fc_x_luma=45, x_luma=40)["S4"]
b = row(fc_x_luma=95, x_luma=90)["S4"]
check("亮度在舒适区不加分", abs(a - b) < 1e-6, "%.1f vs %.1f" % (a, b))
check("死黑扣分", row(fc_x_luma=8, x_luma=6)["S4"] < 40)

print("T7 NDCG 基本正确")
check("完美排序 = 1", abs(ndcg_at([3, 2, 1], [1, 1, 0], 3) - 1.0) < 1e-9)

print("T8 连拍簇（M5）：时间模式与帧号模式")
from autocull import clusters as _CL

def _e(i):
    v = [0.0] * 8
    v[i % 8] = 1.0
    return v

# 时间模式：0s/1s 同簇，5s 断簇，10s 又是新簇
_tf = {}
for i, t in enumerate((0, 1, 5, 10)):
    _tf["a%d.ARW" % i] = dict(ex_dt="2026:10:31 19:00:%02d" % t, emb=_e(0))
_lab, _st = _CL.build(_tf)
check("时间模式判为 time", _st["mode"] == "time")
check("时间间隔 >2s 断簇", _lab["a0.ARW"] == _lab["a1.ARW"] and _lab["a2.ARW"] != _lab["a1.ARW"],
      str(_lab))
check("簇数 = 3", _st["n_clusters"] == 3, str(_st))

# 帧号模式（老批次没有 ex_dt）：相邻且同人 → 同簇；换人（余弦低）→ 断簇
_ff = {"_LMQ0001.ARW": dict(emb=_e(0)), "_LMQ0002.ARW": dict(emb=_e(0)),
       "_LMQ0003.ARW": dict(emb=_e(1)), "_LMQ0005.ARW": dict(emb=_e(1))}
_lab2, _st2 = _CL.build(_ff)
check("帧号模式判为 frame", _st2["mode"] == "frame")
check("相邻同人同簇", _lab2["_LMQ0001.ARW"] == _lab2["_LMQ0002.ARW"], str(_lab2))
check("换人断簇", _lab2["_LMQ0002.ARW"] != _lab2["_LMQ0003.ARW"], str(_lab2))
check("帧号跳号断簇", _lab2["_LMQ0003.ARW"] != _lab2["_LMQ0005.ARW"], str(_lab2))
check("无 emb 自成簇", _CL.build({"_LMQ0001.ARW": {}, "_LMQ0002.ARW": {}})[1]["n_clusters"] == 2)


# ---------------- T9 尾罚（P0″，D-053/D-054） ----------------
print("[T9] 尾罚（锐度尾 + 拖影尾，按预览尺寸分层）")
from autocull import penalty as _PEN

_cfg = dict(enabled=True, sharp_lo=0.30, sharp_k=20.0, aniso_hi=0.80, aniso_k=8.0)
# 同尺寸 12 张：锐度递增、无拖影 → 最虚那张罚最重、最清那张不罚
_pool = ["p%02d.ARW" % i for i in range(12)]
_pf = {n: dict(w=4608, g_ten=float(i), g_lapvar=0.0, f_aniso=0.10) for i, n in enumerate(_pool)}
_pen, _info = _PEN.penalize(_pool, _pf, _cfg)
check("最虚的一张被罚", _pen["p00.ARW"] < 0)
check("最清的一张不罚", _pen["p11.ARW"] == 0.0, str(_pen["p11.ARW"]))
check("越虚罚越重（单调）", _pen["p00.ARW"] < _pen["p02.ARW"] < 0.0)
check("落前 30% 之外不罚", _pen["p04.ARW"] == 0.0, str(_pen["p04.ARW"]))

# 拖影项：各向异性最高的一张要额外被罚
_pf2 = {n: dict(w=4608, g_ten=1.0, g_lapvar=0.0, f_aniso=(1.0 if n == "p05.ARW" else 0.10)) for n in _pool}
_pen2, _ = _PEN.penalize(_pool, _pf2, _cfg)
check("拖影最重的一张被罚", _pen2["p05.ARW"] < 0)
check("其余不罚", all(abs(_pen2[n]) < 1e-9 for n in _pool if n != "p05.ARW"), str(_pen2))

# 尺寸分层：两组机身，各自组内最差的排位应相同（消除机身整体偏移）
_pf3 = {}
for i in range(12):
    _pf3["s%02d.ARW" % i] = dict(w=3072, g_ten=100.0 + i, g_lapvar=0.0, f_aniso=0.10)
    _pf3["l%02d.ARW" % i] = dict(w=7008, g_ten=10.0 + i * 0.1, g_lapvar=0.0, f_aniso=0.10)
_pool3 = ["s%02d.ARW" % i for i in range(12)] + ["l%02d.ARW" % i for i in range(12)]
_pen3, _ = _PEN.penalize(_pool3, _pf3, _cfg)
check("两台机身的组内最差罚分相同（按尺寸分层）", abs(_pen3["s00.ARW"] - _pen3["l00.ARW"]) < 1e-6,
      "%.2f vs %.2f" % (_pen3["s00.ARW"], _pen3["l00.ARW"]))
check("组内最好都不罚", _pen3["s11.ARW"] == 0.0 and _pen3["l11.ARW"] == 0.0)

# 关掉就一分不扣
_pen4, _i4 = _PEN.penalize(_pool, _pf, dict(_cfg, enabled=False))
check("enabled=False 时不扣分", all(v == 0.0 for v in _pen4.values()) and not _i4)
check("空池不炸", _PEN.penalize([], {}, _cfg) == ({}, {}))

# ---------------- T10 簇内次序（D-058） ----------------
print("[T10] 簇内次序：只换槽位、不动档位总数")
_tf = {}
# 簇 A：a1 眼睛大/清晰但 E 排最后；簇 B：b1 眼睛小/虚但 E 排最前
_tf["a1.ARW"] = dict(f_eye_w_L=200, f_eye_w_R=200, f_eye_h_L=120, f_eye_h_R=120, f_eye_px=20000,
                     g_ten=1000.0, g_lapvar=1.0)
_tf["a2.ARW"] = dict(f_eye_w_L=60, f_eye_w_R=60, f_eye_h_L=40, f_eye_h_R=40, f_eye_px=2000,
                     g_ten=10.0, g_lapvar=0.01)
_tf["b1.ARW"] = dict(f_eye_w_L=40, f_eye_w_R=40, f_eye_h_L=30, f_eye_h_R=30, f_eye_px=1000,
                     g_ten=5.0, g_lapvar=0.01)
_tf["b2.ARW"] = dict(f_eye_w_L=150, f_eye_w_R=150, f_eye_h_L=90, f_eye_h_R=90, f_eye_px=12000,
                     g_ten=800.0, g_lapvar=1.0)
_pool = ["a2.ARW", "b1.ARW", "a1.ARW", "b2.ARW"]     # 假设 E 排序就是这样（坏的在前）
_lab = {"a1.ARW": 0, "a2.ARW": 0, "b1.ARW": 1, "b2.ARW": 1}
_out, _mv = _CL.reorder_slots(_pool, _lab, _tf)
check("重排簇数 = 2", _mv == 2, str(_mv))
check("槽位集合不变（一档张数守恒）", sorted(_out) == sorted(_pool) and len(_out) == len(_pool), str(_out))
check("簇 A 内好片升到该簇第 1 槽", _out[0] == "a1.ARW", str(_out))
check("簇 B 内好片升到该簇第 1 槽", _out[1] == "b2.ARW", str(_out))
check("簇 A 成员没跑到簇 B 的槽位",
      {_out[0], _out[2]} == {"a1.ARW", "a2.ARW"} and {_out[1], _out[3]} == {"b1.ARW", "b2.ARW"}, str(_out))
_out2, _mv2 = _CL.reorder_slots(_pool, _lab, _tf, enabled=False)
check("enabled=False 时原样返回", _out2 == _pool and _mv2 == 0)
_out3, _mv3 = _CL.reorder_slots(["x.ARW"], {}, {})
check("空/单张不炸", _out3 == ["x.ARW"] and _mv3 == 0)

# ---------------- T11 档内次序（D-061） ----------------
print("[T11] 档内次序：只排档内、不改档位、标记张数守恒")
from autocull import tierrank as _TR
_tm = {}
for i in range(10):
    _tm["g%02d.ARW" % i] = dict(f_eye_w_L=100 + i * 10, f_eye_w_R=100 + i * 10,
                                f_eye_h_L=60 + i * 6, f_eye_h_R=60 + i * 6,
                                f_eye_px=4000 + i * 400, g_ten=100.0 + i * 10,
                                g_lapvar=0.01 + i * 0.001)
_band = {f: 2 for f in _tm}
_band["g00.ARW"] = 4          # 4★ 不参与标记（配置只看 3/2★）
_mk, _sc, _info = _TR.marks(_tm, _band, dict(enabled=True, pct=0.40, ratings=(3, 2)))
check("分数只覆盖被标记的档位", set(_sc) == set(_tm) - {"g00.ARW"}, str(sorted(set(_sc))[:3]))
check("标记张数 = round(9*0.4) = 4", sum(_mk.values()) == 4, str(sum(_mk.values())))
check("最大分那张被标记", _mk["g09.ARW"] == 1, str(_mk.get("g09.ARW")))
check("最小分那张没被标记", _mk["g01.ARW"] == 0, str(_mk.get("g01.ARW")))
check("分数单调（g09 > g05 > g01）", _sc["g09.ARW"] > _sc["g05.ARW"] > _sc["g01.ARW"])
check("4★ 那张既无分也无标", "g00.ARW" not in _sc and "g00.ARW" not in _mk)
_mk2, _sc2, _info2 = _TR.marks(_tm, _band, dict(enabled=False))
check("enabled=False 返回空", _mk2 == {} and _sc2 == {} and _info2 == {})
_mk3, _sc3, _info3 = _TR.marks({}, {}, dict(enabled=True, pct=0.4, ratings=(2,)))
check("空输入不炸", _mk3 == {} and _info3 == {})
check("单张不炸", _TR.score({"a.ARW": {}}, ["a.ARW"]) == {"a.ARW": 0.5})

# ---------------- T12 XMP 双写法 + 色标写法（D-061/D-062） ----------------
print("[T12] XMP 改星：属性/元素都改、只留一份；色标只写元素+中文名")
from autocull import xmp as _X
_t1 = ('<x:xmpmeta><rdf:RDF><rdf:Description><xmp:Rating>3</xmp:Rating>\n'
       '<xmp:Label>Purple</xmp:Label>\n</rdf:Description></rdf:RDF></x:xmpmeta>')
_m1 = _X.merge(_t1, 2, "")
check("元素写法 Rating 改对", "<xmp:Rating>2</xmp:Rating>" in _m1)
check("元素写法 Label 被清掉", "Purple" not in _m1, _m1[-80:])
_t2 = '<x:xmpmeta><rdf:RDF><rdf:Description xmp:Rating="3" xmp:Label="Red"/></rdf:RDF></x:xmpmeta>'
_m2 = _X.merge(_t2, 2, "绿色")
check("属性写法 Rating 改对", 'xmp:Rating="2"' in _m2)
check("属性写法 Label 被删掉（C1 不认属性）", 'xmp:Label="' not in _m2 and "Red" not in _m2, _m2)
check("色标写成元素 + 中文绿色", "<xmp:Label>绿色</xmp:Label>" in _m2, _m2)
check("绿色附带 photoshop:Urgency 2 且声明命名空间",
      "<photoshop:Urgency>2</photoshop:Urgency>" in _m2
      and 'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/"' in _m2, _m2)
check("重复调用幂等（不叠加 Label/Urgency）", _X.merge(_m2, 2, "绿色") == _m2)
_t3 = ('<x:xmpmeta><rdf:RDF><rdf:Description xmp:Rating="3" xmp:Label="Red">'
       '<xmp:Rating>1</xmp:Rating><xmp:Label>Purple</xmp:Label></rdf:Description></rdf:RDF></x:xmpmeta>')
_m3 = _X.merge(_t3, 4, "")
check("两种写法同时存在时 Rating 都改成 4", '"3"' not in _m3 and "<xmp:Rating>1<" not in _m3
      and _m3.count("<xmp:Rating>4</xmp:Rating>") == 1, _m3[:200])
check("两种写法的旧 Label 都不残留", "Purple" not in _m3 and "Red" not in _m3)
check("crs 调整块不受影响",
      "crs:Exposure2012" in _X.merge('<x:xmpmeta><rdf:RDF><rdf:Description crs:Exposure2012="+0.35" xmp:Rating="1"/></rdf:RDF></x:xmpmeta>', 3, "绿色"))

print("[T13] C1 改星 → 标签：只认方向明确的变化")
from autocull import learn as _L
_o = {"a.ARW": 3, "b.ARW": 2, "c.ARW": 0, "d.ARW": 4, "e.ARW": 2}
_n = {"a.ARW": 5, "b.ARW": 1, "c.ARW": 1, "d.ARW": 4, "e.ARW": 3, "f.ARW": 5}
_up, _down, _same, _skip = _L.classify(_o, _n)
check("3★→5★ 算升", [x[0] for x in _up] == ["a.ARW"], _up)
check("2★→1★ 算降", [x[0] for x in _down] == ["b.ARW"], _down)
check("没变的不算", _same == 1, _same)
check("0★→1★ 不算标签（本来就在低位）｜2★→3★ 不算｜新文件不算", _skip == 3, _skip)
check("空基线不炸", _L.classify({}, {})[2:] == (0, 0))
_t = {"x.ARW": "4", "y.ARW": "0"}
check("tiers 基线按整数取", _L.classify({"x.ARW": 2}, {"x.ARW": 4})[0][0][0] == "x.ARW")
_u2, _d2, _s2, _k2 = _L.classify({"a.ARW": 0, "b.ARW": 1}, {"a.ARW": 5, "b.ARW": 4})
check("0★→5★ 算升（我们埋没了）", ("a.ARW", 0, 5) in _u2, _u2)
check("1★→4★ 算升（我们误删了）", ("b.ARW", 1, 4) in _u2, _u2)
check("0★→2★ 不算（0★ 是没给你看，不是判断）", _L.classify({"a.ARW": 0}, {"a.ARW": 2})[3] == 1)

print("[T14] 脸好不好看（facerank）：混合、方向、缺失量")
from autocull import facerank as _FR
_pool = ["a.ARW", "b.ARW", "c.ARW"]
_fx = {
    "a.ARW": {"f_eye_px": 90, "fc_ten": 0.002, "g_ten": 0.002, "fc_blk_ratio": 3, "fc_aniso": 0.2},
    "b.ARW": {"f_eye_px": 60, "fc_ten": 0.001, "g_ten": 0.001, "fc_blk_ratio": 8, "fc_aniso": 0.5},
    "c.ARW": {"f_eye_px": 30, "fc_ten": 0.0005, "g_ten": 0.0005, "fc_blk_ratio": 20, "fc_aniso": 0.9},
}
_sc = _FR.score(_fx, _pool)
check("眼大/脸锐/逆指标小的排第一", _sc["a.ARW"] > _sc["b.ARW"] > _sc["c.ARW"], _sc)
check("分值落在 0..1", all(0.0 <= v <= 1.0 for v in _sc.values()), _sc)
_bl = _FR.blend(_fx, _pool, {"a.ARW": 0, "b.ARW": 100, "c.ARW": 50}, w=0.0)
check("w=0 时退化成 E_rank", _bl["b.ARW"] == 100 and _bl["a.ARW"] == 0, _bl)
_bl2 = _FR.blend(_fx, _pool, {"a.ARW": 0, "b.ARW": 100, "c.ARW": 50}, w=1.0)
check("w=1 时只看脸尺子（a 反超 b）", _bl2["a.ARW"] > _bl2["b.ARW"], _bl2)
check("缺一半量仍给值", len(_FR.score({"a.ARW": {"f_eye_px": 50}, "b.ARW": {"f_eye_px": 10}}, ["a.ARW", "b.ARW"])) == 2)
check("空池不炸", _FR.score(_fx, []) == {})
from autocull import config as _CFG
check("配置默认 4★/3★/2★ 都标绿", tuple(_CFG.TIERMARK["ratings"]) == (4, 3, 2), _CFG.TIERMARK)
check("脸尺子默认权重 0.30", abs(float(_CFG.FACE["w"]) - 0.30) < 1e-9, _CFG.FACE)

print("[T16] 续跑的已完成集合（feat._done_names）：失败行不算完成")
import json
import tempfile as _tf
from autocull import feat as _FT
_d = _tf.mkdtemp()
_fp = os.path.join(_d, "f.jsonl")
_NL = chr(10)
with open(_fp, "w", encoding="utf-8") as _fh:
    _fh.write(json.dumps({"filename": "a.ARW", "g_ten": 0.001}) + _NL)
    _fh.write(json.dumps({"filename": "b.ARW", "error": "CUDA failure 700"}) + _NL)
    _fh.write("not json" + _NL)
_done = _FT._done_names(_fp)
check("成功行算已完成、失败行不算", _done == {"a.ARW"}, _done)
check("文件不存在时给空集", _FT._done_names(os.path.join(_d, "nope.jsonl")) == set())
check("faces 能重建会话（CUDA 崩了靠它恢复）", callable(_FR and __import__("autocull.faces", fromlist=["x"]).reset),
      "")
import shutil as _sh
_sh.rmtree(_d, ignore_errors=True)

print()
print("[T15] 简单四档（simple）：全批比例 + 每簇名额与簇大小相称")
from autocull import simple as _SM
# 池：A 簇 20 张、B 簇 2 张、C 簇 1 张，排序按池内顺序（越前越好）
_pool2 = ["A%02d.ARW" % i for i in range(20)] + ["B%02d.ARW" % i for i in range(2)] + ["C00.ARW"]
_lab2 = {n: n[0] for n in _pool2}
_bd, _bi = _SM.bands(_pool2, _lab2, n4=8, n3end=16, quota=dict(frac=0.35, lo=1, hi=8))
check("4★ 张数与目标一致", sum(1 for v in _bd.values() if v == 4) == 8, _bi["got4"])
check("3★ 张数与目标一致", sum(1 for v in _bd.values() if v == 3) == 8, _bi["got3"])
_cA = sum(1 for n in _pool2 if n[0] == "A" and _bd[n] == 4)
_cB = sum(1 for n in _pool2 if n[0] == "B" and _bd[n] == 4)
check("大簇 20 张拿到 7 个名额、2 张的小簇只给 1 个", _cA == 7 and _cB == 1, (_cA, _cB))
check("没进 4★/3★ 的都是 0（不能漏成 atmos）", all(_bd[n] in (4, 3, 0) for n in _pool2))
check("每个池成员都在 band 里", len(_bd) == len(_pool2))
_bd2, _bi2 = _SM.bands(_pool2, _lab2, n4=8, n3end=16, quota=None, enabled=False)
_cA2 = sum(1 for n in _pool2 if n[0] == "A" and _bd2[n] == 4)
check("关掉配额就按排序直取（同一簇可以占满）", _cA2 == 8, _cA2)
_bd3, _bi3 = _SM.bands([], {}, n4=5, n3end=9)
check("空池不炸", _bd3 == {} and _bi3["got4"] == 0)
_bd4, _bi4 = _SM.bands(_pool2, _lab2, n4=999, n3end=999, quota=dict(frac=0.35, lo=1, hi=8))
check("名额超过池子时不会多出来、也不死循环", len(_bd4) == len(_pool2), len(_bd4))
_caps = _SM.caps_of({"big": 20, "small": 2, "huge": 40}, dict(frac=0.35, lo=1, hi=8))
check("簇上限夹在 [lo, hi]", _caps["huge"] == 8 and _caps["small"] == 1, _caps)

print()

if FAIL:
    print("失败 %d 项：%s" % (len(FAIL), ", ".join(FAIL)))
    sys.exit(1)
print("全部通过")
