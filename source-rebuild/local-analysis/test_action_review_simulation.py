import unittest

from simulate_action_review import build_simulated_candidates


class ActionReviewSimulationTests(unittest.TestCase):
    def setUp(self):
        self.setup = {
            "schemaVersion": 1,
            "processing": "local-computer",
            "video": {"fileName": "match.mp4", "durationSeconds": 60.0, "width": 1280, "height": 720},
            "targetPlayer": {"jerseyNumber": "10", "timeSeconds": 10.0},
        }

    def test_generates_obviously_synthetic_unverified_candidates_matching_setup(self):
        result = build_simulated_candidates(self.setup)
        self.assertTrue(result["simulation"])
        self.assertEqual(result["sourceVideo"], "match.mp4")
        self.assertEqual(result["video"]["durationSeconds"], 60.0)
        self.assertEqual(result["targetPlayer"], {"jerseyNumber": "10", "referenceTimeSeconds": 10.0})
        self.assertEqual([item["action"] for item in result["events"]], ["pass", "shot", "carry"])
        self.assertTrue(all(item["verified"] is False and item["reviewRequired"] for item in result["events"]))
        self.assertEqual([item["timeSeconds"] for item in result["events"]], [20.0, 35.0, 50.0])
        self.assertIn("SYNTHETIC DEMO ONLY", result["reviewNotice"])

    def test_refuses_invalid_setup_or_insufficient_video_tail(self):
        unresolved = {**self.setup, "schemaVersion": 2}
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            build_simulated_candidates(unresolved)
        short_tail = {**self.setup, "targetPlayer": {"timeSeconds": 58.0}}
        with self.assertRaisesRegex(ValueError, "three seconds"):
            build_simulated_candidates(short_tail)


if __name__ == "__main__":
    unittest.main()
