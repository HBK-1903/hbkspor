import json
import tempfile
import unittest
from pathlib import Path

from train_action_classifier import compute_classification_metrics, load_manifest


class ActionTrainingManifestTests(unittest.TestCase):
    def test_reports_balanced_metrics_and_per_class_confusion(self):
        report = compute_classification_metrics(
            ["pass", "pass", "shot", "shot", "carry", "carry"],
            ["pass", "shot", "shot", "carry", "carry", "carry"],
            ["carry", "pass", "shot"],
        )
        self.assertEqual(report["accuracy"], 0.6667)
        self.assertEqual(report["balancedAccuracy"], 0.6667)
        self.assertEqual(report["confusionMatrix"]["counts"], [[2, 0, 0], [0, 1, 1], [1, 0, 1]])
        self.assertEqual(report["perClass"]["pass"]["recall"], 0.5)
        self.assertEqual(report["perClass"]["shot"]["precision"], 0.5)

    def test_rejects_incompatible_metric_labels(self):
        with self.assertRaisesRegex(ValueError, "equally sized"):
            compute_classification_metrics(["pass"], [], ["pass"])
        with self.assertRaisesRegex(ValueError, "unique, non-empty"):
            compute_classification_metrics(["pass"], ["other"], ["pass"])

    def test_loads_only_existing_clips_inside_manifest_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "match-a"
            (root / "clips").mkdir(parents=True)
            (root / "clips" / "sample.npz").write_bytes(b"test")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "schemaVersion": 1,
                "events": [{"file": "clips/sample.npz", "label": "pass"}],
            }), encoding="utf-8")
            rows = load_manifest(manifest)
            self.assertEqual(rows[0]["label"], "pass")
            self.assertEqual(rows[0]["group"], "match-a")

    def test_excludes_unverified_candidates_but_keeps_verified_source_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "match-a"
            (root / "clips").mkdir(parents=True)
            (root / "clips" / "manual.npz").write_bytes(b"test")
            (root / "clips" / "approved.npz").write_bytes(b"test")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "schemaVersion": 1,
                "events": [
                    {"file": "clips/manual.npz", "label": "pass", "source": "manual", "verified": True},
                    {"file": "clips/approved.npz", "label": "shot", "source": "automatic", "verified": True},
                    {"file": "clips/missing-unverified.npz", "label": "carry", "source": "automatic", "verified": False},
                ],
            }), encoding="utf-8")
            rows = load_manifest(manifest)
            self.assertEqual([row["source"] for row in rows], ["manual", "automatic"])
            self.assertTrue(all(row["verified"] for row in rows))

    def test_rejects_paths_that_escape_dataset_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "match-a"
            root.mkdir()
            (parent / "outside.npz").write_bytes(b"test")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "schemaVersion": 1,
                "events": [{"file": "../outside.npz", "label": "pass"}],
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "escapes"):
                load_manifest(manifest)

    def test_rejects_unknown_action_class(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clip = root / "clip.npz"
            clip.write_bytes(b"test")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "schemaVersion": 1,
                "events": [{"file": "clip.npz", "label": "tackle"}],
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid dataset event"):
                load_manifest(manifest)


if __name__ == "__main__":
    unittest.main()
