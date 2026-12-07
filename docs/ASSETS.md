# Assets / 素材清单

Everything you need to reproduce the project, where it lives, and how big it is.
Large files are not in git; they are attached to the [v1.0.0 release](https://github.com/wujiajunhahah/aurora-x-rescue-rover/releases/tag/v1.0.0).
`./scripts/get_assets.sh` downloads them, checks the sha256 and puts each one where the code expects it.

```bash
./scripts/get_assets.sh             # weights only, about 27 MB: enough for the simulator and the real car
./scripts/get_assets.sh data        # training data
./scripts/get_assets.sh recordings  # real-car footage
./scripts/get_assets.sh logs        # real-car run logs, experiment table, replays
./scripts/get_assets.sh all
```

## In the release

| File | Size | Goes to | What it is |
|---|---|---|---|
| `mannequin-v6.pt` | 5.2 MB | `models/` | **Demo weights.** YOLO26n fine-tuned on the merged v6 set. Default target `mannequin-v6` in `config/targets.json` (D-049). |
| `mannequin-v5.pt`, `mannequin-v4.pt` | 5.2 MB each | `models/` | Earlier fine-tunes on home footage (D-044, D-048). Kept for comparison: both regressed on the held-out set. |
| `mannequin-v3.pt` | 5.2 MB | `models/` | Vision team's round 3 (D-039). |
| `mannequin-cv-v4.pt` | 5.2 MB | `models/` | Vision team's round 4, target `mannequin-cv-v4` ([report](reports/mannequin-cv-v4-20261202/README.md)). |
| `dataset-mannequin-v6.zip` | 92 MB | `datasets/mannequin-v6/` | 2,168 train images (1,324 with a box) and 127 val images, YOLO format, already enhanced. |
| `dataset-mannequin-v3-zhenxuan.zip` | 47 MB | `datasets/mannequin-v3-zhenxuan/` | Vision team's round 3 set: 1,020 train / 127 val / **86 held-out test** images. Every new weight must be checked on those 86 (D-049). |
| `recordings-mp4.zip` | 6.3 MB | `captures/recordings/mp4/` | 19 short previews used by the history page and the showcase. |
| `recordings-raw-avi.zip` | 106 MB | `captures/recordings/` | 165 original 320 × 240 recordings through the blur film, with a `.times` file (per-frame time) for runs from Dec 1 on. |
| `real-car-logs.zip` | 9 MB | `captures/` | 194 runs in `runs/` (state every 0.5 s), the experiment table `experiments/LOG.md`, and replay outputs in `replays/`. |
| `SHA256SUMS` | | | Checksums for everything above. |

## In git

| Path | What it is |
|---|---|
| `models/yolo26n.pt` | Ultralytics YOLO26n pretrained weights (AGPL-3.0). In git because the car's hotspot has no internet. |
| `config/targets.json` | Every target: detector, weights, enhancement, approach parameters. Change targets only here. |
| `docs/reports/` | Vision reports with the numbers behind each round (metrics JSON, CSV, training curves). |
| `docs/history/` | The project history page: timeline, real-car runs, algorithm versions, errors, compressed images. |
| `docs/showcase/` | The final English presentation (single self-contained HTML files). |
| `docs/viewer/` | 3D replay of `find.py` running in the simulator (`demo.html`) and the 3D parts viewer. |
| `docs/assets/` | Sample frames from the real camera. |
| `arduino-libs/` | Pinned open-source Arduino libraries the firmware builds against. |

## Not included

| What | Why / where |
|---|---|
| Yahboom manuals, example code, drivers, app, assembly video, STEP model | Vendor copyright. Download from Yahboom: [VENDOR_RESOURCES.md](VENDOR_RESOURCES.md). |
| Training run folders (`runs/mannequin-v*`) | Re-create them with `tools/train_target.py` from the datasets above. |
| Early scene captures for floor segmentation (`captures/scenes/`) | A dead end (D-027): colour segmentation failed in the office. |

## Naming

- Recordings: `rec_YYYYMMDD_HHMMSS.avi`, local time when recording started. The same name appears in `captures/runs/`,
  the experiment table and the replay folders, so one name links video, log and analysis.
- Runs: `captures/runs/YYYYMMDD_HHMMSS/`. See [DATA.md](DATA.md) for the full layout and the vision team's clip numbers
  (114, 126, …).
