# Third-party notices

This repository contains **no model weights**. Every pretrained model is either downloaded by the
user (`python tools/fetch_models.py`) or expected to be installed by the user. The licence below is
the reason the default face engine is not insightface.

## Face models (opt-in, fetched by `tools/fetch_models.py`)

| Model | File | Licence | Source |
|---|---|---|---|
| YuNet face detection (2023mar) | `assets/face_detection_yunet_2023mar.onnx` | **MIT** — Copyright (c) Shiqi Yu | OpenCV Model Zoo, `opencv/face_detection_yunet` |
| SFace face recognition (2021dec) | `assets/face_recognition_sface_2021dec.onnx` | **Apache-2.0** — Copyright (c) Yaoyao Zhong | OpenCV Model Zoo, `opencv/face_recognition_sface` |

Both are the **default** engine (`--face-engine yunet`), so the shipped default pipeline is
MIT / Apache-2.0 clean end to end.

## insightface buffalo_l (optional, NOT distributed here)

`--face-engine buffalo` uses the insightface model pack `buffalo_l`, which the user must install
themselves (`pip install insightface`, then the pack downloads on first run). Its licence is
restrictive:

> "The training data containing the annotation (and the models trained with these data) are
> available for **non-commercial research purposes only**."
> — <https://github.com/deepinsight/insightface> (model zoo README)

insightface.ai states the same for the pretrained packs. Therefore:

- `buffalo_l` weights are **not** committed, **not** bundled into the packaged build, and **not**
  redistributed by this project in any form.
- Building a commercial product on top of the `buffalo` engine is **your** licensing problem; it is
  not covered by this project's MIT licence.
- The clean-licence engine costs a couple of hundredths of an AUC point on our label sets, at
  similar speed on CPU.

## Python dependencies

`requirements.txt` is permissively licensed (numpy — BSD-3, opencv-python — Apache-2.0, rawpy — MIT,
Pillow — MIT-CMU). Optional extras: `pillow-heif` (BSD-3), `onnxruntime` (MIT), and `insightface`
(see above, **not** listed by default).

## Data

The repository ships no photographs. Test fixtures under `tests/fixtures/` are **synthetic** XMP
files written for this project; `tests/smoke_e2e.py` generates its own images at runtime.
