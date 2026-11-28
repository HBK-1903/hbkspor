"""Run selected-player detection and tracking locally on a computer.

The script reads the small setup JSON exported by the web UI and a video file
from disk. It never uploads video or results.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tracking_core import TrackCandidate, choose_reference_track, find_track_gaps


def load_setup(path: Path) -> dict[str, Any]:
    try:
        setup = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read analysis setup JSON: {exc}") from exc
    if not isinstance(setup, dict) or setup.get("schemaVersion") != 1:
        raise ValueError("Unsupported or invalid setup schema; export a new setup JSON from HBK Spor.")
    video = setup.get("video")
    target = setup.get("targetPlayer")
    box = target.get("box") if isinstance(target, dict) else None
    if not isinstance(video, dict) or not isinstance(target, dict) or not isinstance(box, dict):
        raise ValueError("Setup JSON is missing video or target-player details.")
    for key in ("durationSeconds", "width", "height"):
        value = video.get(key)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"Invalid video metadata field: {key}")
    time_seconds = target.get("timeSeconds")
    if not isinstance(time_seconds, (int, float)) or not math.isfinite(time_seconds) or not 0 <= time_seconds <= video["durationSeconds"]:
        raise ValueError("Invalid target reference time.")
    for key in ("x", "y", "width", "height"):
        value = box.get(key)
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Invalid target box field: {key}")
    if box["x"] < 0 or box["y"] < 0 or box["width"] <= 0 or box["height"] <= 0 or box["x"] + box["width"] > 1 or box["y"] + box["height"] > 1:
        raise ValueError("Target-player rectangle is outside the video frame.")
    return setup


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Track the selected football player locally through a match video.")
    parser.add_argument("--video", required=True, type=Path, help="Local match video file")
    parser.add_argument("--setup", required=True, type=Path, help="JSON exported by HBK Spor > Video analizi")
    parser.add_argument("--detector-weights", required=True, type=Path, help="Local football player detector checkpoint (.pt)")
    parser.add_argument("--reid-weights", required=True, type=Path, help="Local football-player OSNet ReID checkpoint (.pt)")
    parser.add_argument("--output-dir", type=Path, default=Path("analysis-output"), help="Local folder for JSON and annotated video")
    parser.add_argument("--imgsz", type=int, default=1280, help="Detector input size; larger can help distant players but is slower")
    parser.add_argument("--confidence", type=float, default=0.25, help="Minimum player detection confidence")
    parser.add_argument("--person-class", type=int, default=0, help="Player/person class index in the detector model")
    parser.add_argument("--reference-window", type=float, default=1.0, help="Seconds around the chosen frame to resolve the initial target")
    parser.add_argument("--gap-warning", type=float, default=2.0, help="Report longer gaps in the selected player's track")
    parser.add_argument("--no-annotated-video", action="store_true", help="Write only the structured JSON output")
    parser.add_argument("--upload-to", type=str, help="Optional HTTPS Worker base URL; nothing uploads unless this flag is used")
    parser.add_argument("--labels-json", type=Path, help="Optional manual action-label JSON to include in an explicit D1 upload")
    parser.add_argument("--token-env", default="HBK_ANALYSIS_API_TOKEN", help="Environment variable containing the Worker bearer token")
    return parser.parse_args()


def _to_tracker_detections(result: Any, np: Any) -> Any:
    boxes = result.boxes
    if boxes is None or boxes.data is None or len(boxes.data) == 0:
        return np.empty((0, 6), dtype=np.float32)
    return boxes.data.detach().cpu().numpy().astype(np.float32, copy=False)


def _to_candidates(tracks: Any) -> list[TrackCandidate]:
    candidates: list[TrackCandidate] = []
    if tracks is None:
        return candidates
    for row in tracks:
        if len(row) < 5:
            continue
        confidence = float(row[5]) if len(row) > 5 else None
        candidates.append(TrackCandidate(
            track_id=int(row[4]),
            box=(float(row[0]), float(row[1]), float(row[2]), float(row[3])),
            confidence=confidence,
        ))
    return candidates


def build_upload_payload(result: dict[str, Any], labels_path: Path | None) -> dict[str, Any]:
    video = result["video"]
    target = result["targetPlayer"]
    events: list[dict[str, Any]] = []
    if labels_path is not None:
        try:
            labels = json.loads(labels_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read action-label JSON: {exc}") from exc
        if not isinstance(labels, dict) or labels.get("schemaVersion") != 1:
            raise ValueError("Unsupported action-label JSON version.")
        source_video = labels.get("sourceVideo")
        actual_duration = video["frameCount"] / video["fps"]
        tolerance = max(1.0, 2.0 / video["fps"])
        label_target = labels.get("targetPlayer")
        result_target = result["targetPlayer"]
        if (
            not isinstance(source_video, dict)
            or source_video.get("fileName") != result["sourceVideo"]
            or source_video.get("width") != video["width"]
            or source_video.get("height") != video["height"]
            or not isinstance(source_video.get("durationSeconds"), (int, float))
            or abs(source_video["durationSeconds"] - actual_duration) > tolerance
            or not isinstance(label_target, dict)
            or label_target.get("jerseyNumber") != result_target.get("jerseyNumber")
            or not isinstance(label_target.get("timeSeconds"), (int, float))
            or abs(label_target["timeSeconds"] - result_target["referenceTimeSeconds"]) > tolerance
        ):
            raise ValueError("Action-label JSON does not match the selected video/player metadata.")
        if result.get("status") == "reference_unresolved" and labels.get("events"):
            raise ValueError("Manual action labels cannot be uploaded when the target player reference was unresolved.")
        raw_events = labels.get("events")
        if not isinstance(raw_events, list) or len(raw_events) > 50:
            raise ValueError("Action-label JSON must contain at most 50 events for D1 upload.")
        for event in raw_events:
            if not isinstance(event, dict) or event.get("action") not in {"pass", "shot", "carry", "background"}:
                raise ValueError("Action-label JSON contains an unsupported event.")
            source = event.get("source", "manual")
            verified = event.get("verified", source == "manual")
            if source not in ("manual", "automatic") or not isinstance(verified, bool):
                raise ValueError("Action-label review metadata is invalid.")
            timestamp = event.get("timeSeconds")
            if not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp) or not 0 <= timestamp <= video["frameCount"] / video["fps"]:
                raise ValueError("Action-label timestamp is outside the video duration.")
            confidence = event.get("confidence")
            if confidence is not None and (not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not 0 <= confidence <= 1):
                raise ValueError("Action-label confidence is outside the supported range.")
            if not verified:
                continue
            events.append({"action": event["action"], "timeSeconds": timestamp, "confidence": confidence, "source": source, "verified": True})
    return {
        "sourceVideoName": result["sourceVideo"],
        "durationSeconds": video["frameCount"] / video["fps"],
        "width": video["width"],
        "height": video["height"],
        "jerseyNumber": target.get("jerseyNumber"),
        "referenceTimeSeconds": target["referenceTimeSeconds"],
        "trackingStatus": result["status"],
        "observationsCount": len(result["observations"]),
        "gapCount": len(result["trackingGaps"]),
        "events": events,
    }


def upload_summary(base_url: str, token: str, payload: dict[str, Any]) -> dict[str, Any]:
    from urllib.parse import urlsplit

    parsed = urlsplit(base_url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("D1 upload requires an HTTPS Worker URL without embedded credentials.")
    endpoint = base_url.rstrip("/") + "/api/analyses"
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
            if response.status != 201 or not isinstance(data, dict):
                raise ValueError("Worker returned an unexpected response.")
            return data
    except urllib.error.HTTPError as exc:
        try:
            message = exc.read(2048).decode("utf-8", errors="replace")
        except OSError:
            message = ""
        raise ValueError(f"Worker rejected the optional upload (HTTP {exc.code}): {message[:300]}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"Could not reach the analysis Worker: {exc.reason}") from exc


def main() -> int:
    args = parse_args()
    if args.labels_json is not None and args.upload_to is None:
        print("[error] --labels-json is only used with --upload-to.", file=sys.stderr)
        return 2
    if args.upload_to is not None and not os.environ.get(args.token_env):
        print(f"[error] Optional D1 upload requested, but environment variable {args.token_env} is not set.", file=sys.stderr)
        return 2
    if args.labels_json is not None and not args.labels_json.is_file():
        print(f"[error] Action-label JSON not found: {args.labels_json}", file=sys.stderr)
        return 2
    if not args.video.is_file():
        print(f"[error] Video not found: {args.video}", file=sys.stderr)
        return 2
    if not args.detector_weights.is_file() or not args.reid_weights.is_file():
        print("[error] Both detector and ReID checkpoints must exist on this computer.", file=sys.stderr)
        return 2
    try:
        setup = load_setup(args.setup)
    except ValueError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    try:
        import cv2
        import numpy as np
        import torch
        from boxmot import BotSort
        from ultralytics import YOLO
    except ImportError as exc:
        print(f"[error] Missing local-analysis dependency: {exc}. Install requirements-local.txt first.", file=sys.stderr)
        return 2

    video = setup["video"]
    target = setup["targetPlayer"]
    cap = cv2.VideoCapture(str(args.video))
    if not cap.isOpened():
        print("[error] Could not open this video. Try MP4/H.264 or WebM.", file=sys.stderr)
        return 2
    fps = float(cap.get(cv2.CAP_PROP_FPS))
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if not math.isfinite(fps) or fps <= 0 or frame_count <= 0 or width <= 0 or height <= 0:
        cap.release()
        print("[error] Video metadata could not be read.", file=sys.stderr)
        return 2

    reference_frame = min(frame_count - 1, max(0, round(float(target["timeSeconds"]) * fps)))
    reference_box = (
        float(target["box"]["x"]) * width,
        float(target["box"]["y"]) * height,
        (float(target["box"]["x"]) + float(target["box"]["width"])) * width,
        (float(target["box"]["y"]) + float(target["box"]["height"])) * height,
    )
    if (width, height) != (int(video["width"]), int(video["height"])):
        print("[warning] Video dimensions differ from the setup; normalized player coordinates will be scaled to the actual file.")

    device = "0" if torch.cuda.is_available() else "cpu"
    try:
        detector = YOLO(str(args.detector_weights))
        # Keep the selected target in the tracker gallery for the whole offline video.
        # ReID thresholds are intentionally conservative; uncertain identity should be reviewed.
        tracker = BotSort(
            reid_weights=args.reid_weights.resolve(),
            device=device,
            half=device != "cpu",
            det_thresh=args.confidence,
            track_high_thresh=max(args.confidence, 0.4),
            track_low_thresh=max(0.05, args.confidence * 0.4),
            new_track_thresh=max(args.confidence, 0.15),
            track_buffer=max(frame_count, int(fps * 10)),
            match_thresh=0.95,
            proximity_thresh=0.70,
            appearance_thresh=0.90,
            cmc_method="ecc",
            frame_rate=round(fps),
            with_reid=True,
            fuse_first_associate=False,
        )
    except Exception as exc:  # dependency/model compatibility varies by platform
        cap.release()
        print(f"[error] Could not initialize the local models/tracker: {exc}", file=sys.stderr)
        return 2

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = args.video.stem[:80]
    output_json = args.output_dir / f"{stem}-target-tracking.json"
    output_video = args.output_dir / f"{stem}-target-tracking.mp4"
    writer = None
    if not args.no_annotated_video:
        writer = cv2.VideoWriter(str(output_video), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
        if not writer.isOpened():
            cap.release()
            print("[error] Could not create annotated video output.", file=sys.stderr)
            return 2

    target_track_id: int | None = None
    target_observations: list[dict[str, Any]] = []
    ambiguity_seen = False
    reference_best_iou = 0.0
    reference_deadline = float(target["timeSeconds"]) + max(args.reference_window, 0.0)
    frame_index = 0
    progress_every = max(1, round(fps * 10))
    print(f"[info] Running locally on {device}; video bytes are not uploaded.")
    print(f"[info] Processing {frame_count} frames at {fps:.2f} fps. This can take a while on CPU.")

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            frame_time = frame_index / fps
            prediction = detector.predict(
                source=frame,
                conf=args.confidence,
                imgsz=args.imgsz,
                classes=[args.person_class],
                device=device,
                verbose=False,
            )[0]
            detections = _to_tracker_detections(prediction, np)
            tracks = tracker.update(detections, frame)
            candidates = _to_candidates(tracks)

            if target_track_id is None and abs(frame_time - float(target["timeSeconds"])) <= max(args.reference_window, 0.0):
                match, score, ambiguous = choose_reference_track(
                    candidates,
                    reference_box,
                    minimum_iou=0.08,
                    ambiguity_margin=0.025,
                )
                reference_best_iou = max(reference_best_iou, score)
                ambiguity_seen = ambiguity_seen or ambiguous
                if match is not None:
                    target_track_id = match.track_id
                    print(f"[info] Selected tracker ID {target_track_id} at {frame_time:.2f}s (IoU {score:.3f}).")

            target_track = next((candidate for candidate in candidates if candidate.track_id == target_track_id), None) if target_track_id is not None else None
            if target_track is not None:
                x1, y1, x2, y2 = target_track.box
                target_observations.append({
                    "frame": frame_index,
                    "timeSeconds": round(frame_time, 3),
                    "trackId": target_track.track_id,
                    "box": [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)],
                    "confidence": round(target_track.confidence, 4) if target_track.confidence is not None else None,
                })
                if writer is not None:
                    cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), (64, 255, 96), 3)
                    cv2.putText(frame, f"TARGET #{target_track.track_id}", (int(x1), max(24, int(y1) - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (64, 255, 96), 2)
            elif writer is not None and target_track_id is not None:
                cv2.putText(frame, "TARGET NOT VISIBLE / ID UNCERTAIN", (24, 38), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (40, 180, 255), 2)

            if writer is not None:
                writer.write(frame)
            frame_index += 1
            if frame_index % progress_every == 0:
                print(f"[progress] {frame_index}/{frame_count} frames ({frame_index / fps / 60:.1f} min of video)")
    except KeyboardInterrupt:
        print("[warning] Interrupted; saving partial local results.", file=sys.stderr)
    except Exception as exc:
        print(f"[error] Analysis stopped: {exc}", file=sys.stderr)
        cap.release()
        if writer is not None:
            writer.release()
        return 2
    finally:
        cap.release()
        if writer is not None:
            writer.release()

    if target_track_id is None:
        status = "reference_unresolved"
        message = "No unambiguous person detection overlapped the selected reference box. Choose a clearer, larger player frame or check detector/model compatibility."
    else:
        status = "tracked_with_gaps" if find_track_gaps(
            target_observations,
            gap_threshold_seconds=args.gap_warning,
            end_time_seconds=frame_index / fps,
        ) else "tracked"
        message = "Review all gaps and identity switches. A track ID is not a guarantee of correct identity, especially after long exits or similar uniforms."
    tracking_gaps = find_track_gaps(
        target_observations,
        gap_threshold_seconds=args.gap_warning,
        end_time_seconds=frame_index / fps,
    )
    result = {
        "schemaVersion": 1,
        "createdAt": setup.get("createdAt"),
        "processing": "local-computer",
        "status": status,
        "message": message,
        "sourceVideo": args.video.name,
        "video": {"fps": fps, "frameCount": frame_count, "width": width, "height": height},
        "targetPlayer": {
            "jerseyNumber": target.get("jerseyNumber"),
            "referenceTimeSeconds": float(target["timeSeconds"]),
            "trackerId": target_track_id,
            "referenceBestIoU": round(reference_best_iou, 4),
            "referenceWasAmbiguous": ambiguity_seen,
        },
        "actionsRequested": setup.get("actions", []),
        "actionRecognition": {"status": "not_implemented", "events": []},
        "trackingGaps": tracking_gaps,
        "observations": target_observations,
        "annotatedVideo": output_video.name if writer is not None else None,
    }
    output_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] Local tracking result: {output_json}")
    if writer is not None:
        print(f"[done] Annotated video: {output_video}")
    if args.upload_to is not None:
        try:
            payload = build_upload_payload(result, args.labels_json)
            uploaded = upload_summary(args.upload_to, os.environ[args.token_env], payload)
            print(f"[done] Optional D1 summary upload completed: {uploaded.get('analysisId')}")
        except (ValueError, KeyError) as exc:
            print(f"[warning] Local output is saved, but optional D1 upload failed: {exc}", file=sys.stderr)
    if target_track_id is None:
        print(f"[warning] Best reference IoU was {reference_best_iou:.3f}; no target was force-assigned.")
        return 1
    if status == "tracked_with_gaps":
        print(f"[warning] {len(tracking_gaps)} gap(s) need manual review.")
    print("[note] Action recognition is not implemented in this tracking phase.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
