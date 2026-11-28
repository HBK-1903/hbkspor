# Local match-video analysis (tracking phase)

This optional Python program runs on the user's computer after a match. The match video, target-player reference, tracking output, and annotated video remain on that computer. It does not call Cloudflare, D1, or any remote inference service.

## Current capability and limits

- Reads the version-1 setup JSON exported by **HBK Spor → İstatistik → Video analizi**.
- Runs a football-person detector and BoT-SORT with an OSNet ReID model on the local video.
- Resolves the track ID overlapping the user's drawn target-player rectangle, then writes observations for that selected track, confidence, and missing intervals.
- If the target reference is not clear or more than one detection overlaps it, the runner abstains instead of assigning a guessed identity.
- A long `track_buffer` retains lost tracklets for offline re-identification during the match. Re-ID can still confuse players with similar uniforms or fail after a long exit; inspect the reported gaps and annotated video.
- The tracking CLI does not claim action recognition. A separate experimental training/inference path can create manual labels, prepare local target-player clips, fine-tune R3D-18, and emit review-only candidate events. It requires user-labeled fixed-camera examples and a trained local checkpoint; no action predictions are fabricated when a model is missing.

The reference model family below was trained/evaluated on SoccerNet broadcast footage. A fixed camera, distant players, unusual uniforms, and camera framing may reduce accuracy; validate with a representative clip before relying on results.

## Model files and licensing

The optional reference checkpoints are published in [RaffaeleRosanova01/soccer-player-tracking](https://github.com/RaffaeleRosanova01/soccer-player-tracking/releases):

- `yolov11l_finetuned_best.pt` — football person detector
- `osnet_x1_0_finetuned_best.pt` — player re-identification

The repository source declares MIT, but its README explicitly says the released weights were trained on SoccerNet data and remain subject to SoccerNet's terms. Check those terms before using the weights. These large checkpoints are **not** included or downloaded automatically; keep any locally obtained weights in `weights/`, which is git-ignored. You may provide other compatible checkpoints if their licenses and class conventions are suitable.

Ultralytics and BoxMOT are third-party dependencies with their own licenses. Review their terms for your intended use before distributing a combined product. This runner is a local prototype, not a production-ready accuracy guarantee.

## Install

Use Python 3.10–3.12 in a dedicated virtual environment. On Windows PowerShell:

```powershell
cd source-rebuild/local-analysis
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

Install the PyTorch build appropriate for the PC. For an initial CPU-only run:

```powershell
python -m pip install torch torchvision
python -m pip install -r requirements-local.txt
```

For an NVIDIA GPU, install the matching CUDA-enabled PyTorch build from the official PyTorch instructions instead of the CPU-only command. Do not put match videos or model files in Git.

Place compatible checkpoint files under `weights/` (or pass paths explicitly). The user's analysis setup JSON is exported separately from the video; keep both files together on the computer.

## Run

From the repository root:

```powershell
python source-rebuild/local-analysis/analyze_target.py `
  --video "C:\Matches\match.mp4" `
  --setup "C:\Matches\match-analiz-hazirligi.json" `
  --detector-weights "source-rebuild/local-analysis/weights/yolov11l_finetuned_best.pt" `
  --reid-weights "source-rebuild/local-analysis/weights/osnet_x1_0_finetuned_best.pt" `
  --output-dir "C:\Matches\analysis-output"
```

The default detector size is 1280. For a slower CPU, try `--imgsz 960`; that may miss smaller/distant players more often. Use `--no-annotated-video` to save storage, or `--gap-warning 2.0` to adjust the gap-report threshold.

Outputs are local JSON and, unless disabled, an annotated MP4. The output's `status`, `trackingGaps`, and target reference IoU should be reviewed. A track ID is a model hypothesis, not proof of identity. No output is uploaded to D1 unless the explicit opt-in below is used.

## Optional D1 upload

The result API code is in `source-rebuild/analysis-worker/`; the user's currently deployed `d1-get-started` sample Worker does not yet have these routes. After that Worker has been separately reviewed/configured/deployed and the additive migration applied, set the bearer token only in the local shell and add `--upload-to`:

```powershell
$env:HBK_ANALYSIS_API_TOKEN = "<locally configured Worker secret>"
python source-rebuild/local-analysis/analyze_target.py `
  --video "C:\Matches\match.mp4" `
  --setup "C:\Matches\match-analiz-hazirligi.json" `
  --detector-weights "source-rebuild/local-analysis/weights/yolov11l_finetuned_best.pt" `
  --reid-weights "source-rebuild/local-analysis/weights/osnet_x1_0_finetuned_best.pt" `
  --output-dir "C:\Matches\analysis-output" `
  --upload-to "https://your-analysis-worker.workers.dev" `
  --labels-json "C:\Matches\match-aksiyon-etiketleri.json"
```

That explicit upload sends only a basename, video dimensions/duration, jersey number if provided, tracking status/counts, gap count, and at most 50 event labels. It does not send the video, frame observations, player images, appearance embeddings, or local paths. If the Worker/API is unavailable, local result files remain saved. The D1 migration and Worker are not deployed by this repository.

## Prepare fixed-camera action examples

After you have a tracking JSON and manual labels JSON from the same local video, crop target-player windows for later model training/evaluation:

```powershell
python source-rebuild/local-analysis/prepare_action_dataset.py `
  --video "C:\Matches\match.mp4" `
  --tracking-json "C:\Matches\analysis-output\match-target-tracking.json" `
  --labels-json "C:\Matches\match-aksiyon-etiketleri.json" `
  --output-dir "C:\Matches\action-training-data"
```

This makes 16-frame, 128×128 RGB clips around each verified event, including optional `background` (“aksiyon yok”) labels. User-approved automatic candidates are preserved with `source: automatic` and `verified: true`; pending/rejected candidates are excluded from clip preparation and training. Clips without a sufficiently continuous target track are skipped and listed in `manifest.json`. The frame crops stay local. This script only prepares examples; it does not train a model or create action predictions. Use multiple matches for evaluation and avoid random clip splits from the same match, which can overstate accuracy.

## Fine-tune a local action model

Once you have at least two clips for each class (`pass`, `shot`, `carry`, and manually labeled `background`) from the training match, train a small fixed-camera adaptation. If you have another match, pass its manifest separately for validation:

```powershell
python source-rebuild/local-analysis/train_action_classifier.py `
  --train-manifest "C:\Matches\action-training-data\match-a\manifest.json" `
  --validation-manifest "C:\Matches\action-training-data\match-b\manifest.json" `
  --output "source-rebuild/local-analysis/weights/target_action_r3d18.pt" `
  --epochs 8 `
  --batch-size 2 `
  --seed 2026 `
  --device auto
```

This fine-tunes torchvision R3D-18 initialized from Kinetics-400 weights; those pretrained weights are fetched/cached by torchvision on the computer when first used. Match videos and generated crops remain local. Validation manifests must come from separate match folders; the script refuses a mixed/same-folder train/validation split. With held-out data it reports accuracy, balanced accuracy, macro-F1, per-class precision/recall/F1, support, and a confusion matrix. Inverse-frequency class weighting reduces majority-class dominance; `--seed` makes initialization/shuffling repeatable (but GPU kernels may still vary). Without held-out data it reports no generalization metric. The checkpoint is experimental and is not part of the tracking CLI. Run candidate action spotting as a separate local pass:

```powershell
python source-rebuild/local-analysis/infer_action_events.py `
  --video "C:\Matches\match.mp4" `
  --tracking-json "C:\Matches\analysis-output\match-target-tracking.json" `
  --action-model "source-rebuild/local-analysis/weights/target_action_r3d18.pt" `
  --output "C:\Matches\analysis-output\action-events.json" `
  --device auto
```

Every predicted event is marked `reviewRequired: true` and `verified: false`; background predictions are omitted and repeated same-class windows are merged. In **İstatistik → Video analizi**, upload the candidate JSON, jump to each timestamp, then approve or reject it. Export includes only approved events and marks them `source: automatic`, `verified: true`; pending/rejected events are excluded from dataset preparation, training, and D1 event upload. The inference CLI's explicit `--upload-to` can send the structured match summary, but never uploads unverified model candidates as event rows. No video, clips, or images are uploaded.

### Test the review UI without an action model

To smoke-test candidate import, timestamp jumping, and the synthetic-data warning without installing PyTorch or running action recognition, export the **analysis preparation JSON** from the web UI and create fabricated demo events:

```powershell
python source-rebuild/local-analysis/simulate_action_review.py `
  --setup "C:\Matches\match-analiz-hazirligi.json" `
  --output "C:\Matches\analysis-output\simulated-action-events.json"
```

Open that same video and select the same target reference in the web UI, then load the simulated JSON. Its made-up pass/shot/carry timestamps are prominently marked **synthetic demo**; approval controls are disabled and they can never be exported as verified training labels. This only tests the review workflow—it does not simulate player tracking or measure action accuracy.

## Core helper tests

The geometry/abstention helpers use only the Python standard library; dataset extraction also needs OpenCV and NumPy:

```powershell
cd source-rebuild/local-analysis
python -m unittest -v
```
