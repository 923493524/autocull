# AutoCull — bulk photo culling that sorts, not decides

[中文](README.md) ｜ For shoots with hundreds to tens of thousands of frames: **remove the clearly
unusable ones with an explicit reason, then rank the rest by face quality and sharpness into four
tiers**, so a human only looks at the top 40%.

*No photo is deleted, moved or renamed.* Two delivery modes: write star ratings into alongside
`.xmp` files (Capture One / Lightroom / Bridge — backed up first, one-command rollback), or copy/move
the top N% into a new folder with a manifest and a rollback script.

## Download (Windows, portable)

**[→ Latest release](https://github.com/923493524/autocull/releases/latest)** → unzip → run `autocull-tool.exe`

~118 MB, Python runtime bundled — no Python, no CUDA, no RAW software required. It downloads its two face
models (~40 MB) on first use. From source: `pip install -r requirements.txt && python tools/fetch_models.py && python -m autocull --help`.

![GUI](https://gcore.jsdelivr.net/gh/923493524/autocull@5d2b8d40ad9d0f6f076284691de3885a342da268/docs/screenshot.png)

## What it does

1. **Reads** the camera's embedded preview straight from the RAW — no demosaic, 0.35 s/frame on GPU,
   0.40 s/frame on CPU — plus face geometry features.
2. **Excludes** (1★) only frames with a defensible reason: backlit silhouette, blown-out face,
   LED-screen wash-out, whole-frame defocus, motion blur, no usable subject. Each carries a
   human-readable reason.
3. **Ranks and tiers** survivors with a face-quality score (eye size, features, face sharpness) plus
   global sharpness, with burst capping, in-cluster reorder and a tail penalty, into the 4★ / 3★ bands.
4. **Delivers** either as star ratings (surgical XMP merge — existing `crs:*` adjustments and
   previous tools' tags survive) or as a folder of the top N%.

| Stars | Meaning |
|---|---|
| 4★ | ranking top 20% — look first |
| 3★ | 20–40% — keep looking |
| 1★ | excluded, with a reason in the `why` column |
| 0★ | the remaining ~60% — skip |

How much you look at is a dial: `20% = 10+10` · `30% = 15+15` · **`40% = 20+20` (default)** · `50% = 25+25`.
Changing it moves the cut line only, never the order. Set `SIMPLE.enabled = False` in `autocull/config.py`
to get the older multi-tier mode with green/blue labels back.

## Install

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
python tools/fetch_models.py                    # YuNet (MIT) + SFace (Apache-2.0)
python -m autocull doctor "D:/PHOTO/<batch>"    # deps / models / disk / write access
```

Model weights are **not** shipped: insightface `buffalo_l` is non-commercial-research licensed
(see [NOTICE.md](NOTICE.md)). The default engine is licence-clean; `--face-engine buffalo` is opt-in
if you installed insightface yourself.

Inputs: `ARW / CR2 / CR3 / NEF / DNG` and other RAWs (via embedded preview), plus `JPG / PNG / TIFF / HEIC`.

## Use

```bash
python -m autocull run    "D:/PHOTO/<batch>" --scene auto                     # dry run, writes nothing
python -m autocull apply  "D:/PHOTO/<batch>" --yes                          # stars into .xmp
python -m autocull moveout "D:/PHOTO/<batch>" --yes                          # or: top 40% into a folder
python -m autocull verify "D:/PHOTO/<batch>"
python -m autocull rollback "D:/PHOTO/<batch>" --yes
```

Other commands: `budget` (how many frames cover X% of your picks), `compare` (A/B two runs on the
same shoot), `learn` (read your Capture One re-grading back into labels), `scenes`, `state`, `regress`.

All state lives next to the photos in `<batch>/_cull_out/autocull/` — copy the folder and the state
travels with it.

## How to actually save time

Review in star order and stop when you have enough: 4★ (top 20%) first, then 3★ (20–40%), then raise
`--visible-pct` and re-tier if you need more — re-tiering takes seconds and never re-extracts.
Spot-check 1★ (every frame carries a reason) and delete them yourself.

Tiers are a **ranking**, not a verdict. Inside a burst (near-identical frames) bigger bursts get
proportionally more slots, so one burst never fills a tier.

## Tests (no real photos needed)

```bash
python tests/test_invariants.py   # engine invariants
python tests/test_xmp.py          # star writing never eats C1 adjustments; rollback is byte-exact
python tests/smoke_e2e.py         # 12 synthetic JPEGs → run → apply → verify → rollback
```

## Measured behaviour

| | value |
|---|---|
| Throughput | 0.35 s/frame GPU · 0.40 s/frame CPU (≈1 h for 10,000) |
| Exclusion precision | 244/244 confirmed on a human second pass |
| Median hand-pick position | ~15–33% of the batch instead of 50% |
| Looking at the top 40% | covers ~45–100% of the frames you'd keep (varies by shoot) |

## Limits

- **Human-centric.** Landscapes/architecture/product fall into a reduced no-subject channel; `run`
  warns below 60% usable faces and `apply` refuses below 35% (`--force-nonhuman` overrides).
- **Tiers are batch-local percentiles**, not absolute quality; two shoots are not comparable.
- **No signal in the tail** — 75 features tested, the ordering is dead below ~40%; the only lever is
  the visible percentage.
- Windows-first; the engine should run elsewhere but is untested there.

## License

Code MIT ([LICENSE](LICENSE)); model weights are not distributed — see [NOTICE.md](NOTICE.md).
