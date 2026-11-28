"""Pure helpers for conservative selected-player tracking association."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class TrackCandidate:
    track_id: int
    box: tuple[float, float, float, float]
    confidence: float | None = None


def box_iou(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != 4 or len(right) != 4:
        raise ValueError("Bounding boxes must contain x1, y1, x2, y2.")
    lx1, ly1, lx2, ly2 = map(float, left)
    rx1, ry1, rx2, ry2 = map(float, right)
    if lx2 <= lx1 or ly2 <= ly1 or rx2 <= rx1 or ry2 <= ry1:
        return 0.0
    intersection_width = max(0.0, min(lx2, rx2) - max(lx1, rx1))
    intersection_height = max(0.0, min(ly2, ry2) - max(ly1, ry1))
    intersection = intersection_width * intersection_height
    union = (lx2 - lx1) * (ly2 - ly1) + (rx2 - rx1) * (ry2 - ry1) - intersection
    return intersection / union if union > 0 else 0.0


def choose_reference_track(
    candidates: Iterable[TrackCandidate],
    reference_box: Sequence[float],
    *,
    minimum_iou: float = 0.08,
    ambiguity_margin: float = 0.025,
) -> tuple[TrackCandidate | None, float, bool]:
    """Match the drawn reference rectangle to a tracker box, abstaining on ambiguity.

    Returns (candidate, best_iou, ambiguous). A weak or ambiguous match is never
    silently accepted as the selected player's identity.
    """
    ranked = sorted(
        ((box_iou(reference_box, candidate.box), candidate) for candidate in candidates),
        key=lambda item: (item[0], item[1].confidence or 0.0),
        reverse=True,
    )
    if not ranked:
        return None, 0.0, False
    best_score, best = ranked[0]
    if best_score < minimum_iou:
        return None, best_score, False
    if len(ranked) > 1 and best_score - ranked[1][0] < ambiguity_margin:
        return None, best_score, True
    return best, best_score, False


def find_track_gaps(
    rows: Sequence[dict[str, float | int]],
    *,
    gap_threshold_seconds: float = 2.0,
    end_time_seconds: float | None = None,
) -> list[dict[str, float]]:
    """Describe missing intervals between observations and optionally to video end."""
    ordered = sorted(rows, key=lambda row: float(row["timeSeconds"]))
    gaps: list[dict[str, float]] = []
    intervals = [
        (float(previous["timeSeconds"]), float(current["timeSeconds"]))
        for previous, current in zip(ordered, ordered[1:])
    ]
    if ordered and end_time_seconds is not None:
        intervals.append((float(ordered[-1]["timeSeconds"]), end_time_seconds))
    for start, end in intervals:
        duration = end - start
        if duration > gap_threshold_seconds:
            gaps.append({"fromSeconds": start, "toSeconds": end, "durationSeconds": duration})
    return gaps
