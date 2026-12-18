# AutoCull · 大批量人像照片自动分层选片（演唱会场景）

> [English](README.en.md) ｜ 给一次几百上千张、甚至上万张的拍摄现场用的**辅助**选片工具：
> 先用明确理由排除废片，再把剩下的按「脸好不好看、清不清晰」排序切成四档，让人只看最可能出片的那 40%。

**它不删片、不改图。** 两种交付方式，你选一种：

| 方式 | 适合谁 | 产物 |
|---|---|---|
| 写星级 | 用 Capture One / Lightroom / Bridge | 照片旁边的 `.xmp`（写前备份，一键回滚） |
| 搬文件 | 不想装 RAW 软件，只想拿到「前 N%」 | 新文件夹 `_cull_out/精选/{1_前20%, 2_前40%}` + `_manifest.csv` + 回滚脚本 |

## 下载（Windows，免安装）

**[→ 下载最新版](https://github.com/923493524/autocull/releases/latest)**  → 解压 → 双击 `autocull-tool.exe`

约 118 MB，已内含 Python 运行时，**不需要装 Python / CUDA / RAW 软件**；首次运行前它会自己下两个模型（约 40 MB）。
不想用现成包也可以源码跑：`pip install -r requirements.txt && python tools/fetch_models.py && python -m autocull --help`。

![界面](https://gcore.jsdelivr.net/gh/923493524/autocull@5d2b8d40ad9d0f6f076284691de3885a342da268/docs/screenshot.png)

命令行和图形界面都有：`python -m autocull …` 或打包版双击打开（选文件夹 → 选交付方式 → 选看多少 → 开始）。

## 它到底做什么

1. **读**：直接解相机内嵌预览（不 demosaic，GPU 0.35 s/张，CPU 0.40 s/张）+ 人脸几何量。
2. **排除**（1★）：只排除有明确依据的——逆光剪影 / 脸区过曝 / 屏幕洗光 / 整张发虚 / 拖影 / 无可用主体。
   每张都带一句人话理由：`整张发虚（脸区对焦 0.005）`、`逆光剪影（脸区亮度只有 54）`。
3. **排序 + 分档**：按「脸好不好看」打分（眼睛大小、五官、脸区清晰度）＋整体锐度，
   连拍限流／簇内重排／尾段惩罚后按分位切成 4★ 与 3★。
4. **交付**：写星（手术式合并，保留 C1 的 `crs:*` 调整与历史标签）或搬文件（带 manifest 与回滚）。

## 星级语义（默认四档）

| 星 | 含义 |
|---|---|
| 4★ | 排序前 20%（可调）—— 先看这档 |
| 3★ | 20–40% —— 接着看 |
| 1★ | 有明确理由的排除项（`why` 列写了原因），建议删 |
| 0★ | 其余约 60%，不用看 |

看多少由比例控制：`20% = 10%+10%`｜`30% = 15%+15%`｜**`40% = 20%+20%`（默认）**｜`50% = 25%+25%`。
改比例不改变谁排在前面，只挪分界线。想恢复旧的多档 + 绿/蓝标，把 `autocull/config.py` 里 `SIMPLE.enabled` 改成 `False`。

## 安装（三分钟）

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt      # Windows；Linux/macOS 用 .venv/bin/pip
python tools/fetch_models.py                       # 下载人脸模型（YuNet·MIT / SFace·Apache-2.0）
python -m autocull doctor "D:/PHOTO/<批次>"         # 体检：依赖 / 模型 / 磁盘 / 写权限
```

模型权重**不入库**（insightface 的 `buffalo_l` 是非商业研究许可，见 [NOTICE.md](NOTICE.md)）。
默认引擎是许可干净的 YuNet+SFace，跑完就有完整功能。

支持的输入：`ARW / CR2 / CR3 / NEF / DNG` 等 RAW（走内嵌预览）+ `JPG / PNG / TIFF / HEIC`。

## 用法

```bash
# 1) 先干跑：抽特征 + 分档，什么都不写
python -m autocull run "D:/PHOTO/<批次>" --scene auto

# 2) 交付（二选一）
python -m autocull apply   "D:/PHOTO/<批次>" --yes            # 写星级到 .xmp
python -m autocull moveout "D:/PHOTO/<批次>" --yes            # 把前 40% 搬进 _cull_out/精选

# 3) 校验 / 反悔
python -m autocull verify   "D:/PHOTO/<批次>"
python -m autocull rollback "D:/PHOTO/<批次>" --yes
```

常用参数：

| 参数 | 作用 |
|---|---|
| `--visible-pct 20|30|40|50` | 审阅范围（默认 40%：4★ 20% + 3★ 20–40%） |
| `--face-w 0.5` | 脸尺子权重（默认 0.50） |
| `--scene concert|portrait|event|landscape|generic|auto` | 场景档案；判不准就用 `generic` |
| `--face-engine yunet|buffalo` | 人脸引擎；`buffalo` 更快更强但许可受限 |
| `--recurse` | 连子文件夹一起选（默认只看根目录这一层）；照片会按「子目录/文件名」记录，星级仍写在各自照片旁边 |
| `--force-nonhuman` | 无主体批次（风景/产品）解锁写星 |

其它子命令：`budget`（看 N 张能覆盖多少比例）、`compare`（同一批两次结果的 A/B）、`tune`（改档效率体检）、
`learn`（读回你在 C1 里改的星 → 标签）、`scenes`、`state`、`regress`。

产物跟批次走，换机器只带目录：
`<批次>/_cull_out/autocull/{feat.jsonl, tiers.csv, state.json, logs/, xmp_backup/}`，
回滚脚本 `<批次>/_cull_out/_rollback_v18.py`。

## 怎么用结果最省时间

按星级降序看，看到够用就停：

1. 先看 4★（前 20%，眼大、五官清楚、清晰）。
2. 不够接着看 3★（20–40%）。
3. 还差就把比例调到 50% 重跑——只重算分档，几秒钟。
4. 1★ 抽查即可（每张都有理由），确认后由你删除。

分档是**排序**，不是判决：同一段连拍里，拍得多的多给名额、拍得少的少给，避免一整段都是同一个表情。

## 自测（不需要任何真实照片）

```bash
python tests/test_invariants.py     # 不变量：无主体不得冒充主体、门只在尾巴、AUC 实现正确…
python tests/test_xmp.py            # 改星不能吃掉 C1 调整；回滚逐字节还原
python tests/smoke_e2e.py           # 合成 12 张图 → run → apply → verify → rollback 全链路
```

## 设计原则

1. 一个分数只回答一个问题，不做「神秘总分」。
2. 门只落在尾巴（p1–p5 / p95–p99）；排序用批内相对分，**不用绝对质量线判生死**（同一条锐度线跨机身差 2 倍）。
3. 任何规则删掉用户手选的任何一张 → 该规则作废。
4. 每个分量必须能被单独证伪（专属标签 AUC 不达标就删掉）。
5. 写盘必须可回滚且可验证：先备份、写后独立校验、`verify` 逐张比对、`rollback` 用 sha256 还原。

## 性能与已知局限

| | 值 |
|---|---|
| 吞吐 | 0.35 s/张（GPU）· 0.40 s/张（CPU）· 1 万张约 1 小时 |
| 排除层的准确度 | 人工复核 244/244 判对（某批真实二轮删片） |
| 排序的有效性 | 你要的片的中位位置从全批 50% 拉到 15–33%（因批次而异） |
| 看前 40% | 覆盖约 45–100% 的你要的片（因批次而异） |

- **以人为主体**：纯风景/建筑/产品会落进只有一个全局通道的 0★ 区。低于 60% 「够大的人脸」会警告，低于 35% 拒绝写星（除非 `--force-nonhuman`）。
- **档位是批内分位**，不是绝对质量，两场不可比。
- **尾段没有信号**：40% 以下排序基本无效（试过 75 个特征），唯一杠杆是可见比例。
- Windows 优先；Linux/macOS 引擎层可跑但未充分测试。

## 许可

代码 MIT（[LICENSE](LICENSE)）。模型权重不随仓库分发，第三方许可见 [NOTICE.md](NOTICE.md)。
