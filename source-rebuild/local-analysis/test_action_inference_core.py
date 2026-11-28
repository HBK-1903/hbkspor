import unittest

from action_inference_core import suppress_repeated_predictions


class ActionInferenceCoreTests(unittest.TestCase):
    def test_filters_low_confidence_background_and_merges_same_action(self):
        result = suppress_repeated_predictions([
            {"action": "pass", "timeSeconds": 2.0, "confidence": 0.70},
            {"action": "pass", "timeSeconds": 2.5, "confidence": 0.91},
            {"action": "shot", "timeSeconds": 2.3, "confidence": 0.80},
            {"action": "background", "timeSeconds": 3.0, "confidence": 0.99},
            {"action": "carry", "timeSeconds": 8.0, "confidence": 0.40},
        ], threshold=0.65, merge_gap_seconds=1.25)
        self.assertEqual([item["action"] for item in result], ["shot", "pass"])
        self.assertEqual(result[1]["confidence"], 0.91)

    def test_keeps_same_action_predictions_outside_merge_window(self):
        result = suppress_repeated_predictions([
            {"action": "shot", "timeSeconds": 1.0, "confidence": 0.8},
            {"action": "shot", "timeSeconds": 3.0, "confidence": 0.75},
        ], merge_gap_seconds=1.25)
        self.assertEqual(len(result), 2)


if __name__ == "__main__":
    unittest.main()
