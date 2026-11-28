"""Fine-tune a local 3D action classifier from manually labeled target-player clips."""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CLASSES = {"pass", "shot", "carry", "background"}


def compute_classification_metrics(
    true_labels: list[str],
    predicted_labels: list[str],
    class_names: list[str],
) -> dict[str, Any]:
    if not class_names or len(set(class_names)) != len(class_names) or set(true_labels + predicted_labels) - set(class_names):
        raise ValueError("Classification labels must belong to a unique, non-empty class list.")
    if not true_labels or len(true_labels) != len(predicted_labels):
        raise ValueError("Classification metrics require equally sized, non-empty label arrays.")
    matrix = [[0 for _ in class_names] for _ in class_names]
    index = {name: position for position, name in enumerate(class_names)}
    for actual, predicted in zip(true_labels, predicted_labels, strict=True):
        matrix[index[actual]][index[predicted]] += 1
    per_class: dict[str, dict[str, float | int]] = {}
    recalls: list[float] = []
    f1_scores: list[float] = []
    total_correct = 0
    for position, name in enumerate(class_names):
        true_positive = matrix[position][position]
        support = sum(matrix[position])
        predicted_count = sum(row[position] for row in matrix)
        precision = true_positive / predicted_count if predicted_count else 0.0
        recall = true_positive / support if support else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[name] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
        }
        if support:
            recalls.append(recall)
            f1_scores.append(f1)
        total_correct += true_positive
    total = len(true_labels)
    return {
        "accuracy": round(total_correct / total, 4),
        "balancedAccuracy": round(sum(recalls) / len(recalls), 4),
        "macroF1": round(sum(f1_scores) / len(f1_scores), 4),
        "perClass": per_class,
        "confusionMatrix": {"labels": class_names, "counts": matrix},
        "sampleCount": total,
    }


def load_manifest(path: Path) -> list[dict[str, Any]]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read dataset manifest {path}: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") != 1 or not isinstance(manifest.get("events"), list):
        raise ValueError(f"Unsupported or invalid dataset manifest: {path}")
    rows: list[dict[str, Any]] = []
    for item in manifest["events"]:
        if not isinstance(item, dict) or item.get("label") not in CLASSES or not isinstance(item.get("file"), str):
            raise ValueError(f"Invalid dataset event in {path}")
        source = item.get("source", "manual")
        verified = item.get("verified", source == "manual")
        if source not in ("manual", "automatic") or not isinstance(verified, bool):
            continue
        if not verified:
            continue
        clip_path = (path.parent / item["file"]).resolve()
        if path.parent.resolve() not in clip_path.parents or not clip_path.is_file():
            raise ValueError(f"Clip path is missing or escapes its dataset folder: {item.get('file')}")
        rows.append({"clip": clip_path, "label": item["label"], "group": path.parent.name, "source": source, "verified": verified})
    if not rows:
        raise ValueError(f"Dataset manifest contains no usable clips: {path}")
    return rows


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Locally fine-tune a Kinetics-pretrained R3D-18 action classifier.")
    parser.add_argument("--train-manifest", action="append", required=True, type=Path, help="Prepared manifest.json; repeat for multiple matches")
    parser.add_argument("--validation-manifest", action="append", type=Path, default=[], help="Optional held-out manifest(s) from different matches")
    parser.add_argument("--output", type=Path, default=Path("weights/target_action_r3d18.pt"), help="Local model checkpoint path")
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--learning-rate", type=float, default=0.0001)
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--seed", type=int, default=2026, help="Random seed for repeatable model initialization and shuffling")
    return parser.parse_args()


class ClipDataset:
    def __init__(self, rows: list[dict[str, Any]], class_to_index: dict[str, int], np: Any, torch: Any):
        self.rows = rows
        self.class_to_index = class_to_index
        self.np = np
        self.torch = torch

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int):
        row = self.rows[index]
        with self.np.load(row["clip"], allow_pickle=False) as archive:
            frames = archive["frames"]
        if frames.ndim != 4 or frames.shape[-1] != 3 or frames.dtype != self.np.uint8:
            raise ValueError(f"Invalid RGB clip array: {row['clip']}")
        # Dataset extraction stores [T, H, W, RGB]; R3D-18 expects [C, T, H, W].
        tensor = self.torch.from_numpy(frames.copy()).permute(3, 0, 1, 2).float().div_(255.0)
        mean = self.torch.tensor([0.43216, 0.394666, 0.37645], dtype=tensor.dtype).view(3, 1, 1, 1)
        std = self.torch.tensor([0.22803, 0.22145, 0.216989], dtype=tensor.dtype).view(3, 1, 1, 1)
        tensor = (tensor - mean) / std
        return tensor, self.torch.tensor(self.class_to_index[row["label"]], dtype=self.torch.long)


def main() -> int:
    args = parse_args()
    if not 1 <= args.epochs <= 100 or not 1 <= args.batch_size <= 32 or not math.isfinite(args.learning_rate) or not 1e-6 <= args.learning_rate <= 0.1 or not 0 <= args.seed <= 2**32 - 1:
        print("[error] Training settings out of safe bounds.", file=sys.stderr)
        return 2
    try:
        train_rows = [row for manifest in args.train_manifest for row in load_manifest(manifest)]
        validation_rows = [row for manifest in args.validation_manifest for row in load_manifest(manifest)]
    except ValueError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    train_counts = Counter(row["label"] for row in train_rows)
    missing_classes = sorted(CLASSES - set(train_counts))
    if missing_classes:
        print(f"[error] Add labeled clips for every class before training; missing: {', '.join(missing_classes)}", file=sys.stderr)
        return 2
    if any(count < 2 for count in train_counts.values()):
        print("[error] At least two labeled clips per class are required for this prototype trainer.", file=sys.stderr)
        return 2
    small_classes = {name: count for name, count in train_counts.items() if count < 10}
    data_quality_warnings = [
        f"{name} has only {count} verified training clips; scores may be unstable."
        for name, count in sorted(small_classes.items())
    ]
    if data_quality_warnings:
        print(f"[warning] Few verified clips for some classes ({small_classes}); expect unstable metrics and candidate scores until more matches are labeled.", file=sys.stderr)
    train_groups = {row["group"] for row in train_rows}
    validation_groups = {row["group"] for row in validation_rows}
    if train_groups & validation_groups:
        print("[error] Keep validation manifests in separate match folders from training manifests.", file=sys.stderr)
        return 2
    if validation_rows:
        missing_validation = sorted(CLASSES - {row["label"] for row in validation_rows})
        if missing_validation:
            print(f"[error] Validation set needs at least one clip for each class: {', '.join(missing_validation)}", file=sys.stderr)
            return 2
    else:
        data_quality_warnings.append("No held-out match validation was supplied; generalization metrics are unavailable.")

    try:
        import numpy as np
        import torch
        from torch import nn
        from torch.utils.data import DataLoader
        from torchvision.models.video import R3D_18_Weights, r3d_18
    except ImportError as exc:
        print(f"[error] Install PyTorch, torchvision and NumPy first: {exc}", file=sys.stderr)
        return 2

    if args.device == "cuda" and not torch.cuda.is_available():
        print("[error] CUDA was requested but is not available.", file=sys.stderr)
        return 2
    device = "cuda" if args.device == "cuda" or (args.device == "auto" and torch.cuda.is_available()) else "cpu"
    import random
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
    class_names = sorted(CLASSES)
    class_to_index = {name: index for index, name in enumerate(class_names)}
    train_loader = DataLoader(ClipDataset(train_rows, class_to_index, np, torch), batch_size=args.batch_size, shuffle=True, num_workers=0)
    validation_loader = DataLoader(ClipDataset(validation_rows, class_to_index, np, torch), batch_size=args.batch_size, shuffle=False, num_workers=0) if validation_rows else None

    try:
        # The Kinetics weights download once from torchvision's model hub; match data stays local.
        model = r3d_18(weights=R3D_18_Weights.KINETICS400_V1)
    except Exception as exc:
        print(f"[error] Could not load the pretrained R3D-18 weights. Check local internet/cache: {exc}", file=sys.stderr)
        return 2
    for parameter in model.parameters():
        parameter.requires_grad = False
    for parameter in model.layer4.parameters():
        parameter.requires_grad = True
    model.fc = nn.Linear(model.fc.in_features, len(class_names))
    model.to(device)
    optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=args.learning_rate, weight_decay=0.01)
    total_train_clips = sum(train_counts.values())
    class_weights = torch.tensor(
        [total_train_clips / (len(class_names) * train_counts[name]) for name in class_names],
        dtype=torch.float32,
        device=device,
    )
    criterion = nn.CrossEntropyLoss(weight=class_weights)
    history: list[dict[str, Any]] = []
    final_validation_metrics: dict[str, Any] | None = None

    for epoch in range(args.epochs):
        model.train()
        total_loss = 0.0
        total_correct = 0
        total_seen = 0
        for clips, targets in train_loader:
            clips, targets = clips.to(device), targets.to(device)
            optimizer.zero_grad(set_to_none=True)
            logits = model(clips)
            loss = criterion(logits, targets)
            loss.backward()
            optimizer.step()
            total_loss += float(loss.item()) * targets.size(0)
            total_correct += int((logits.argmax(1) == targets).sum().item())
            total_seen += int(targets.size(0))
        metrics = {"epoch": float(epoch + 1), "trainLoss": total_loss / max(1, total_seen), "trainAccuracy": total_correct / max(1, total_seen)}

        if validation_loader is not None:
            model.eval()
            validation_true: list[str] = []
            validation_predicted: list[str] = []
            with torch.no_grad():
                for clips, targets in validation_loader:
                    clips, targets = clips.to(device), targets.to(device)
                    logits = model(clips)
                    validation_true.extend(class_names[int(index)] for index in targets.detach().cpu().tolist())
                    validation_predicted.extend(class_names[int(index)] for index in logits.argmax(1).detach().cpu().tolist())
            final_validation_metrics = compute_classification_metrics(validation_true, validation_predicted, class_names)
            metrics["validationAccuracy"] = final_validation_metrics["accuracy"]
            metrics["validationBalancedAccuracy"] = final_validation_metrics["balancedAccuracy"]
            metrics["validationMacroF1"] = final_validation_metrics["macroF1"]
            metrics["validationPerClass"] = final_validation_metrics["perClass"]
        history.append(metrics)
        print(json.dumps(metrics, ensure_ascii=False))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = {
        "schemaVersion": 1,
        "architecture": "torchvision.r3d_18",
        "classNames": class_names,
        "stateDict": model.to("cpu").state_dict(),
        "trainedAt": datetime.now(timezone.utc).isoformat(),
        "trainClipCounts": dict(train_counts),
        "validationClipCounts": dict(Counter(row["label"] for row in validation_rows)),
        "validationPerformed": bool(validation_rows),
        "validationMetrics": final_validation_metrics,
        "randomSeed": args.seed,
        "dataQualityWarnings": data_quality_warnings,
        "classWeights": {name: float(weight) for name, weight in zip(class_names, class_weights.detach().cpu().tolist(), strict=True)},
        "metrics": history,
        "notice": "Experimental fixed-camera adaptation. Validate on held-out matches and manually review outputs before use.",
    }
    torch.save(checkpoint, args.output)
    history_path = args.output.with_suffix(args.output.suffix + ".metrics.json")
    history_path.write_text(json.dumps({
        "history": history,
        "trainClipCounts": dict(train_counts),
        "validationClipCounts": dict(Counter(row["label"] for row in validation_rows)),
        "validationMetrics": final_validation_metrics,
        "randomSeed": args.seed,
        "dataQualityWarnings": data_quality_warnings,
        "classWeights": {name: float(weight) for name, weight in zip(class_names, class_weights.detach().cpu().tolist(), strict=True)},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] Local action checkpoint saved: {args.output}")
    if not validation_rows:
        print("[warning] No held-out validation manifest was supplied; generalization accuracy was not measured.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
