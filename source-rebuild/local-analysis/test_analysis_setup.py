import json
import tempfile
import unittest
from pathlib import Path

from analyze_target import build_upload_payload, load_setup


VALID_SETUP = {
    "schemaVersion": 1,
    "createdAt": "2026-11-06T12:00:00.000Z",
    "processing": "local-computer",
    "video": {
        "fileName": "match.mp4",
        "fileSizeBytes": 1200,
        "durationSeconds": 600.0,
        "width": 1920,
        "height": 1080,
    },
    "targetPlayer": {
        "timeSeconds": 12.5,
        "box": {"x": 0.2, "y": 0.1, "width": 0.08, "height": 0.25},
        "jerseyNumber": "10",
    },
    "actions": ["pass", "shot", "carry"],
}


class AnalysisSetupTests(unittest.TestCase):
    def write_json(self, data):
        temporary = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False)
        with temporary:
            json.dump(data, temporary)
        self.addCleanup(Path(temporary.name).unlink, missing_ok=True)
        return Path(temporary.name)

    def test_loads_version_one_setup_exported_by_web_ui(self):
        self.assertEqual(load_setup(self.write_json(VALID_SETUP)), VALID_SETUP)

    def test_rejects_unknown_schema_version(self):
        setup = {**VALID_SETUP, "schemaVersion": 2}
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            load_setup(self.write_json(setup))

    def test_rejects_target_box_outside_frame(self):
        setup = json.loads(json.dumps(VALID_SETUP))
        setup["targetPlayer"]["box"]["x"] = 0.96
        with self.assertRaisesRegex(ValueError, "outside the video frame"):
            load_setup(self.write_json(setup))

    def test_rejects_non_finite_video_metadata(self):
        setup = json.loads(json.dumps(VALID_SETUP))
        setup["video"]["durationSeconds"] = float("nan")
        with self.assertRaisesRegex(ValueError, "durationSeconds"):
            load_setup(self.write_json(setup))

    def test_d1_upload_payload_contains_summary_and_manual_labels_not_frames(self):
        labels = {
            "schemaVersion": 1,
            "sourceVideo": {"fileName": "match.mp4", "durationSeconds": 360.0, "width": 1920, "height": 1080},
            "targetPlayer": {"jerseyNumber": "10", "timeSeconds": 12.5},
            "events": [
                {"action": "pass", "timeSeconds": 40.5, "source": "manual"},
                {"action": "shot", "timeSeconds": 50.5, "confidence": 0.88, "source": "automatic", "verified": True},
                {"action": "carry", "timeSeconds": 55.5, "source": "automatic", "verified": False},
            ],
        }
        result = {
            "sourceVideo": "match.mp4",
            "video": {"frameCount": 9000, "fps": 25.0, "width": 1920, "height": 1080},
            "targetPlayer": {"jerseyNumber": "10", "referenceTimeSeconds": 12.5},
            "status": "tracked_with_gaps",
            "observations": [{"frame": 1}],
            "trackingGaps": [{"fromSeconds": 10, "toSeconds": 20}],
        }
        payload = build_upload_payload(result, self.write_json(labels))
        self.assertEqual(payload["events"][0]["source"], "manual")
        self.assertEqual(payload["events"][0]["verified"], True)
        self.assertEqual(payload["events"][1]["source"], "automatic")
        self.assertEqual(payload["events"][1]["confidence"], 0.88)
        self.assertEqual(len(payload["events"]), 2)
        self.assertEqual(payload["durationSeconds"], 360.0)
        self.assertNotIn("observations", payload)
        self.assertNotIn("videoBytes", payload)

    def test_rejects_labels_that_belong_to_a_different_video(self):
        labels = {"schemaVersion": 1, "sourceVideo": {"fileName": "other.mp4"}, "events": []}
        result = {
            "sourceVideo": "match.mp4",
            "video": {"frameCount": 100, "fps": 25.0, "width": 640, "height": 360},
            "targetPlayer": {"jerseyNumber": None, "referenceTimeSeconds": 2.0},
            "status": "tracked",
            "observations": [],
            "trackingGaps": [],
        }
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_upload_payload(result, self.write_json(labels))


if __name__ == "__main__":
    unittest.main()
