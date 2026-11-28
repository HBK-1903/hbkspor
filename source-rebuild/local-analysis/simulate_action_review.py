"""Create clearly synthetic action candidates to exercise the local review UI without a model."""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ACTIONS = ("pass", "shot", "carry")
CONFIDENCES = (0.92, 0.78, 0.67)
FRACTIONS = (0.2, 0.5, 0.8)


def build_simulated_candidates(setup: dict[str, Any]) -> dict[str, Any]:
    if setup.get("schemaVersion") != 1 or setup.get("processing") != "local-computer":
        raise ValueError("Unsupported local analysis setup schema.")
    video = setup.get("video")
    target = setup.get("targetPlayer")
    if not isinstance(video, dict) or not isinstance(target, dict):
        raise ValueError("Analysis setup is missing video or target-player metadata.")
    file_name = video.get("fileName")
    duration = video.get("durationSeconds")
    width, height = video.get("width"), video.get("height")
    reference = target.get("timeSeconds")
    if (not isinstance(file_name, str) or not file_name
        or not isinstance(duration, (int, float)) or isinstance(duration, bool) or not math.isfinite(duration) or duration <= 0
        or not isinstance(width, int) or width <= 0 or not isinstance(height, int) or height <= 0
        or not isinstance(reference, (int, float)) or isinstance(reference, bool) or not math.isfinite(reference)):
        raise ValueError("Analysis setup has invalid video dimensions, duration, or target reference time.")
    remaining = float(duration) - float(reference)
    if reference < 0 or remaining < 3:
        raise ValueError("At least three seconds of video must remain after the selected player reference for this demo.")
    # Metadata is copied from the browser setup so the demo candidate file matches the selected video.
    frame_count = max(1, round(float(duration) * 30))
    fps = frame_count / float(duration)

    events = []
    for action, confidence, fraction in zip(ACTIONS, CONFIDENCES, FRACTIONS, strict=True):
        timestamp = round(float(reference) + remaining * fraction, 3)
        events.append({
            "action": action,
            "timeSeconds": timestamp,
            "confidence": confidence,
            "source": "automatic",
            "verified": False,
            "reviewRequired": True,
            "simulation": True,
        })

    return {
        "schemaVersion": 1,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "processing": "local-computer",
        "sourceVideo": file_name,
        "video": {
            "frameCount": frame_count,
            "fps": fps,
            "width": width,
            "height": height,
            "durationSeconds": float(duration),
        },
        "targetPlayer": {
            "jerseyNumber": target.get("jerseyNumber"),
            "referenceTimeSeconds": float(reference),
        },
        "actionModel": {"architecture": "synthetic-review-demo", "classNames": list(ACTIONS)},
        "status": "review_required",
        "simulation": True,
        "reviewNotice": "SYNTHETIC DEMO ONLY. Action labels and timestamps are fabricated to test the review UI. They are not video analysis, ground truth, or statistics.",
        "windowCount": len(events),
        "skippedWindows": 0,
        "threshold": None,
        "events": events,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate fake, non-exportable candidates for a local action-review UI smoke test.")
    parser.add_argument("--setup", required=True, type=Path, help="Local analysis-preparation JSON exported by the web UI")
    parser.add_argument("--output", type=Path, default=Path("analysis-output/simulated-action-events.json"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        setup = json.loads(args.setup.read_text(encoding="utf-8"))
        if not isinstance(setup, dict):
            raise ValueError("Analysis setup must contain a JSON object.")
        result = build_simulated_candidates(setup)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] Synthetic UI-review data saved: {args.output}")
    print("[warning] These fabricated timestamps/actions are for UI testing only and can never be exported as verified labels.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
