"""Run a locally fine-tuned temporal action classifier over one tracked player."""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from action_inference_core import suppress_repeated_predictions
from analyze_target import upload_summary
from prepare_action_dataset import load_json, nearest_observation


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Locally spot candidate pass/shot/carry events for the selected tracked player.")
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--tracking-json", required=True, type=Path, help="Output of analyze_target.py")
    parser.add_argument("--action-model", required=True, type=Path, help="Experimental R3D-18 checkpoint from train_action_classifier.py")
    parser.add_argument("--output", type=Path, default=Path("analysis-output/action-events.json"))
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--stride", type=float, default=0.5, help="Seconds between overlapping temporal windows")
    parser.add_argument("--threshold", type=float, default=0.65, help="Minimum softmax confidence to emit a review candidate")
    parser.add_argument("--merge-gap", type=float, default=1.25, help="Merge duplicate same-class events within this many seconds")
    parser.add_argument("--max-track-gap", type=float, default=0.75)
    parser.add_argument("--upload-to", type=str, help="Optional HTTPS Worker URL; nothing uploads unless this flag is used")
    parser.add_argument("--token-env", default="HBK_ANALYSIS_API_TOKEN", help="Environment variable containing the Worker bearer token")
    return parser.parse_args()


def make_model_tensor(frames: Any, torch: Any):
    tensor = torch.from_numpy(frames.copy()).permute(3, 0, 1, 2).float().div_(255.0)
    mean = torch.tensor([0.43216, 0.394666, 0.37645], dtype=tensor.dtype).view(3, 1, 1, 1)
    std = torch.tensor([0.22803, 0.22145, 0.216989], dtype=tensor.dtype).view(3, 1, 1, 1)
    return ((tensor - mean) / std).unsqueeze(0)


def main() -> int:
    args = parse_args()
    if args.upload_to is not None and not os.environ.get(args.token_env):
        print(f"[error] Optional D1 upload requested, but environment variable {args.token_env} is not set.", file=sys.stderr)
        return 2
    if not args.video.is_file() or not args.tracking_json.is_file() or not args.action_model.is_file():
        print("[error] Video, tracking JSON and action checkpoint must all exist locally.", file=sys.stderr)
        return 2
    if not 0.1 <= args.stride <= 5 or not 0.1 <= args.threshold <= 0.99 or not 0.1 <= args.merge_gap <= 10 or not 0.05 <= args.max_track_gap <= 5:
        print("[error] Invalid inference settings.", file=sys.stderr)
        return 2
    try:
        tracking = load_json(args.tracking_json, "tracking result")
    except ValueError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    if tracking.get("schemaVersion") != 1 or tracking.get("status") not in {"tracked", "tracked_with_gaps"}:
        print("[error] Tracking JSON does not contain a resolved target player.", file=sys.stderr)
        return 2
    if tracking.get("sourceVideo") != args.video.name:
        print("[error] Tracking result and video filename do not match.", file=sys.stderr)
        return 2
    observations = tracking.get("observations")
    metadata = tracking.get("video")
    if not isinstance(observations, list) or not observations or not isinstance(metadata, dict):
        print("[error] Tracking result is missing observations or video metadata.", file=sys.stderr)
        return 2

    try:
        import cv2
        import numpy as np
        import torch
        from torch import nn
        from torchvision.models.video import r3d_18
    except ImportError as exc:
        print(f"[error] Install the local action-analysis dependencies first: {exc}", file=sys.stderr)
        return 2
    if args.device == "cuda" and not torch.cuda.is_available():
        print("[error] CUDA was requested but is unavailable.", file=sys.stderr)
        return 2
    device = "cuda" if args.device == "cuda" or (args.device == "auto" and torch.cuda.is_available()) else "cpu"

    try:
        checkpoint = torch.load(args.action_model, map_location="cpu", weights_only=True)
        if not isinstance(checkpoint, dict) or checkpoint.get("schemaVersion") != 1 or checkpoint.get("architecture") != "torchvision.r3d_18":
            raise ValueError("Unsupported action model checkpoint schema.")
        class_names = checkpoint.get("classNames")
        state_dict = checkpoint.get("stateDict")
        if not isinstance(class_names, list) or not class_names or not all(name in {"pass", "shot", "carry", "background"} for name in class_names) or not isinstance(state_dict, dict):
            raise ValueError("Action checkpoint classes or weights are invalid.")
        model = r3d_18(weights=None)
        model.fc = nn.Linear(model.fc.in_features, len(class_names))
        model.load_state_dict(state_dict, strict=True)
        model.to(device).eval()
    except Exception as exc:
        print(f"[error] Could not load the local action checkpoint: {exc}", file=sys.stderr)
        return 2

    cap = cv2.VideoCapture(str(args.video))
    if not cap.isOpened():
        print("[error] Could not open the local video.", file=sys.stderr)
        return 2
    fps = float(cap.get(cv2.CAP_PROP_FPS))
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if not math.isfinite(fps) or fps <= 0 or frame_count != metadata.get("frameCount") or width != metadata.get("width") or height != metadata.get("height"):
        cap.release()
        print("[error] Video metadata does not match tracking output.", file=sys.stderr)
        return 2

    ordered = sorted(
        (item for item in observations if isinstance(item, dict) and isinstance(item.get("timeSeconds"), (int, float)) and isinstance(item.get("box"), list) and len(item["box"]) == 4),
        key=lambda item: float(item["timeSeconds"]),
    )
    times = [float(item["timeSeconds"]) for item in ordered]
    duration = frame_count / fps
    target_start = max(0.0, float(tracking.get("targetPlayer", {}).get("referenceTimeSeconds", 0.0)))
    half_window = 1.5
    centers = np.arange(target_start + half_window, duration, args.stride, dtype=np.float64)
    predictions: list[dict[str, Any]] = []
    skipped_windows = 0
    clip_frames = 16
    crop_size = 128

    for center in centers:
        sample_times = np.linspace(max(0.0, float(center) - half_window), min(duration, float(center) + half_window), clip_frames)
        crops = []
        missing = False
        for sample_time in sample_times:
            observation = nearest_observation(ordered, times, float(sample_time), args.max_track_gap)
            if observation is None:
                missing = True
                break
            frame_index = min(frame_count - 1, max(0, int(round(float(sample_time) * fps))))
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
            ok, frame = cap.read()
            if not ok:
                missing = True
                break
            x1, y1, x2, y2 = map(float, observation["box"])
            left, top = max(0, min(width, int(math.floor(x1)))), max(0, min(height, int(math.floor(y1))))
            right, bottom = max(0, min(width, int(math.ceil(x2)))), max(0, min(height, int(math.ceil(y2))))
            crop_width, crop_height = right - left, bottom - top
            if crop_width < 4 or crop_height < 4:
                missing = True
                break
            crop = frame[top:bottom, left:right]
            side = max(crop_width, crop_height)
            pad_left, pad_top = (side - crop_width) // 2, (side - crop_height) // 2
            crop = cv2.copyMakeBorder(crop, pad_top, side - crop_height - pad_top, pad_left, side - crop_width - pad_left, cv2.BORDER_REPLICATE)
            crop = cv2.cvtColor(cv2.resize(crop, (crop_size, crop_size), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
            crops.append(crop)
        if missing or len(crops) != clip_frames:
            skipped_windows += 1
            continue
        tensor = make_model_tensor(np.stack(crops).astype(np.uint8), torch).to(device)
        with torch.inference_mode():
            probabilities = torch.softmax(model(tensor), dim=1)[0].detach().cpu().numpy()
        best_index = int(np.argmax(probabilities))
        predictions.append({"action": class_names[best_index], "timeSeconds": round(float(center), 3), "confidence": round(float(probabilities[best_index]), 5)})

    cap.release()
    events = suppress_repeated_predictions(predictions, threshold=args.threshold, merge_gap_seconds=args.merge_gap)
    for event in events:
        event["source"] = "automatic"
        event["verified"] = False
        event["reviewRequired"] = True
    action_model_info: dict[str, Any] = {
        "architecture": checkpoint["architecture"],
        "classNames": class_names,
        "validationPerformed": checkpoint.get("validationPerformed") is True,
        "dataQualityWarnings": checkpoint.get("dataQualityWarnings", []),
    }
    if isinstance(checkpoint.get("validationMetrics"), dict):
        action_model_info["validationMetrics"] = checkpoint["validationMetrics"]
    result = {
        "schemaVersion": 1,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "processing": "local-computer",
        "sourceVideo": args.video.name,
        "video": {"frameCount": frame_count, "fps": fps, "width": width, "height": height, "durationSeconds": duration},
        "targetPlayer": tracking.get("targetPlayer"),
        "actionModel": action_model_info,
        "status": "review_required",
        "reviewNotice": "Every action is a model candidate, not a confirmed event. Review the local video before recording statistics or uploading labels.",
        "windowCount": len(predictions),
        "skippedWindows": skipped_windows,
        "threshold": args.threshold,
        "events": events,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] Local action candidates: {args.output} ({len(events)} events; all marked for review)")
    print(f"[info] {skipped_windows} temporal windows skipped because target tracking was missing.")
    if args.upload_to is not None:
        target_summary = tracking["targetPlayer"]
        payload = {
            "sourceVideoName": args.video.name,
            "durationSeconds": frame_count / fps,
            "width": width,
            "height": height,
            "jerseyNumber": target_summary.get("jerseyNumber"),
            "referenceTimeSeconds": target_summary["referenceTimeSeconds"],
            "trackingStatus": tracking["status"],
            "observationsCount": len(tracking.get("observations", [])),
            "gapCount": len(tracking.get("trackingGaps", [])),
            "events": [
                {"action": item["action"], "timeSeconds": item["timeSeconds"], "confidence": item["confidence"], "source": item.get("source", "automatic"), "verified": True}
                for item in events if item.get("verified") is True
            ],
        }
        try:
            if not payload["events"]:
                print("[info] Automatic candidates are unverified, so no action events will be sent; only the explicitly requested match summary may be uploaded.")
            uploaded = upload_summary(args.upload_to, os.environ[args.token_env], payload)
            print(f"[done] Optional D1 upload completed: {uploaded.get('analysisId')}; unverified candidates were excluded.")
        except (ValueError, KeyError) as exc:
            print(f"[warning] Local events are saved, but optional D1 upload failed: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
