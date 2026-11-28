"""Extract local target-player crops around manually labeled football actions."""
from __future__ import annotations

import argparse
import bisect
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def nearest_observation(observations: list[dict[str, Any]], times: list[float], target_time: float, max_distance: float) -> dict[str, Any] | None:
    index = bisect.bisect_left(times, target_time)
    options = observations[max(0, index - 1): min(len(observations), index + 1)]
    if not options:
        return None
    candidate = min(options, key=lambda item: abs(float(item["timeSeconds"]) - target_time))
    return candidate if abs(float(candidate["timeSeconds"]) - target_time) <= max_distance else None


def load_json(path: Path, description: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read {description}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{description} must be a JSON object.")
    return data


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract manually labeled target-player action clips locally for model training/validation.")
    parser.add_argument("--video", required=True, type=Path, help="Local source video")
    parser.add_argument("--tracking-json", required=True, type=Path, help="Local *-target-tracking.json from analyze_target.py")
    parser.add_argument("--labels-json", required=True, type=Path, help="Manual action labels exported by the video analysis UI")
    parser.add_argument("--output-dir", type=Path, default=Path("action-training-data"), help="Local output root (ignored by Git)")
    parser.add_argument("--frames-per-clip", type=int, default=16, help="Temporal samples per labeled action window")
    parser.add_argument("--crop-size", type=int, default=128, help="Square RGB crop size per frame")
    parser.add_argument("--max-observation-gap", type=float, default=0.75, help="Maximum time from sample to a target track box")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    for path in (args.video, args.tracking_json, args.labels_json):
        if not path.is_file():
            print(f"[error] File not found: {path}", file=sys.stderr)
            return 2
    if not 4 <= args.frames_per_clip <= 64 or not 32 <= args.crop_size <= 512 or not 0.05 <= args.max_observation_gap <= 5:
        print("[error] Invalid crop settings (frames 4–64, crop 32–512 px, gap 0.05–5 sec).", file=sys.stderr)
        return 2
    try:
        tracking = load_json(args.tracking_json, "tracking result")
        labels = load_json(args.labels_json, "manual labels")
    except ValueError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    if tracking.get("schemaVersion") != 1 or labels.get("schemaVersion") != 1:
        print("[error] Unsupported tracking or annotation schema version.", file=sys.stderr)
        return 2
    if tracking.get("status") not in {"tracked", "tracked_with_gaps"}:
        print("[error] Tracking result has no resolved target player; select a clearer reference and run tracking first.", file=sys.stderr)
        return 2
    tracking_video = tracking.get("video")
    label_video = labels.get("sourceVideo")
    if not isinstance(tracking_video, dict) or not isinstance(label_video, dict):
        print("[error] Input JSON is missing video metadata.", file=sys.stderr)
        return 2
    if tracking.get("sourceVideo") != args.video.name or label_video.get("fileName") != args.video.name:
        print("[error] Tracking result, labels, and video filename must match.", file=sys.stderr)
        return 2
    if (tracking_video.get("width"), tracking_video.get("height")) != (label_video.get("width"), label_video.get("height")):
        print("[error] Tracking and label video dimensions do not match.", file=sys.stderr)
        return 2
    events = labels.get("events")
    if not isinstance(events, list) or not events:
        print("[error] No manual labels found.", file=sys.stderr)
        return 2
    observations = tracking.get("observations")
    if not isinstance(observations, list) or not observations:
        print("[error] Tracking result has no target observations.", file=sys.stderr)
        return 2

    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        print(f"[error] Install local analysis requirements first: {exc}", file=sys.stderr)
        return 2

    observations = sorted(
        (item for item in observations if isinstance(item, dict) and isinstance(item.get("timeSeconds"), (int, float)) and isinstance(item.get("box"), list) and len(item["box"]) == 4),
        key=lambda item: float(item["timeSeconds"]),
    )
    times = [float(item["timeSeconds"]) for item in observations]
    cap = cv2.VideoCapture(str(args.video))
    if not cap.isOpened():
        print("[error] Could not open the video.", file=sys.stderr)
        return 2
    fps = float(cap.get(cv2.CAP_PROP_FPS))
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if not math.isfinite(fps) or fps <= 0 or frame_count <= 0 or width != tracking_video.get("width") or height != tracking_video.get("height") or frame_count != tracking_video.get("frameCount"):
        cap.release()
        print("[error] Video dimensions or frame rate do not match the tracking result.", file=sys.stderr)
        return 2

    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "-", args.video.stem)[:60] or "match"
    run_dir = args.output_dir / f"{safe_stem}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    clips_dir = run_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    manifest_events: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    def read_frame(frame_index: int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        ok, frame = cap.read()
        return frame if ok else None

    for event_index, event in enumerate(events, start=1):
        if not isinstance(event, dict) or event.get("action") not in {"pass", "shot", "carry", "background"}:
            skipped.append({"index": event_index, "reason": "unsupported_label"})
            continue
        source = event.get("source", "manual")
        verified = event.get("verified", source == "manual")
        if source not in ("manual", "automatic") or not isinstance(verified, bool):
            skipped.append({"index": event_index, "reason": "invalid_review_metadata"})
            continue
        if not verified:
            skipped.append({"index": event_index, "reason": "unverified_candidate"})
            continue
        start = event.get("clipStartSeconds")
        end = event.get("clipEndSeconds")
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or not 0 <= start <= end <= float(tracking_video.get("frameCount", 0)) / fps:
            skipped.append({"index": event_index, "reason": "invalid_clip_window"})
            continue
        sample_times = np.linspace(float(start), float(end), args.frames_per_clip)
        crops = []
        missing = False
        for sample_time in sample_times:
            observation = nearest_observation(observations, times, float(sample_time), args.max_observation_gap)
            if observation is None:
                missing = True
                break
            frame_index = min(frame_count - 1, max(0, int(round(float(sample_time) * fps))))
            frame = read_frame(frame_index)
            if frame is None:
                missing = True
                break
            x1, y1, x2, y2 = map(float, observation["box"])
            left = max(0, min(width, int(math.floor(x1))))
            top = max(0, min(height, int(math.floor(y1))))
            right = max(0, min(width, int(math.ceil(x2))))
            bottom = max(0, min(height, int(math.ceil(y2))))
            crop_width, crop_height = right - left, bottom - top
            if crop_width < 4 or crop_height < 4:
                missing = True
                break
            side = max(crop_width, crop_height)
            crop = frame[top:bottom, left:right]
            if crop.size == 0:
                missing = True
                break
            pad_left = (side - crop_width) // 2
            pad_right = side - crop_width - pad_left
            pad_top = (side - crop_height) // 2
            pad_bottom = side - crop_height - pad_top
            crop = cv2.copyMakeBorder(crop, pad_top, pad_bottom, pad_left, pad_right, cv2.BORDER_REPLICATE)
            crop = cv2.cvtColor(cv2.resize(crop, (args.crop_size, args.crop_size), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
            crops.append(crop)
        if missing or len(crops) != args.frames_per_clip:
            skipped.append({"index": event_index, "reason": "target_track_missing_in_window"})
            continue
        filename = f"clip_{event_index:04d}_{event['action']}_{float(event.get('timeSeconds', 0.0)):08.2f}.npz"
        np.savez_compressed(clips_dir / filename, frames=np.stack(crops).astype(np.uint8), label=np.asarray(str(event["action"])))
        manifest_events.append({
            "file": f"clips/{filename}",
            "label": event["action"],
            "timeSeconds": float(event["timeSeconds"]),
            "clipStartSeconds": float(start),
            "clipEndSeconds": float(end),
            "source": source,
            "verified": verified,
            "confidence": event.get("confidence"),
            "frames": args.frames_per_clip,
            "cropSize": args.crop_size,
        })

    cap.release()
    class_counts: dict[str, int] = {}
    for item in manifest_events:
        class_counts[item["label"]] = class_counts.get(item["label"], 0) + 1
    manifest = {
        "schemaVersion": 1,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "sourceVideoName": args.video.name,
        "processing": "local-computer",
        "classCounts": class_counts,
        "acceptedClips": len(manifest_events),
        "skippedClips": skipped,
        "events": manifest_events,
        "notice": "Local research dataset only. Split validation by match/video before measuring generalization; clips from one match are not an independent test set.",
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] Extracted {len(manifest_events)} labeled clips to {run_dir}")
    print(f"[info] Class counts: {json.dumps(class_counts, ensure_ascii=False)}")
    if skipped:
        print(f"[warning] Skipped {len(skipped)} clips where the target track was missing or the window was invalid.")
    print("[note] Crops stay local. This step prepares data; it does not train or infer an action model.")
    return 0 if manifest_events else 1


if __name__ == "__main__":
    raise SystemExit(main())
