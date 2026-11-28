"""Confidence filtering and temporal suppression for action-window predictions."""
from __future__ import annotations

from typing import Any, Sequence


def suppress_repeated_predictions(
    predictions: Sequence[dict[str, Any]],
    *,
    threshold: float = 0.65,
    merge_gap_seconds: float = 1.25,
) -> list[dict[str, Any]]:
    candidates = [
        dict(item) for item in predictions
        if item.get("action") != "background"
        and isinstance(item.get("confidence"), (int, float))
        and float(item["confidence"]) >= threshold
    ]
    candidates.sort(key=lambda item: float(item["confidence"]), reverse=True)
    accepted: list[dict[str, Any]] = []
    for item in candidates:
        time_seconds = float(item["timeSeconds"])
        action = str(item["action"])
        if any(
            existing["action"] == action
            and abs(float(existing["timeSeconds"]) - time_seconds) < merge_gap_seconds
            for existing in accepted
        ):
            continue
        accepted.append(item)
    return sorted(accepted, key=lambda item: float(item["timeSeconds"]))
