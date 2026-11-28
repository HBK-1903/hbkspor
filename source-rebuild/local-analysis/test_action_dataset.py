import unittest

from prepare_action_dataset import nearest_observation


class ActionDatasetTests(unittest.TestCase):
    def test_selects_nearest_target_box_within_allowed_gap(self):
        observations = [
            {"timeSeconds": 1.0, "box": [0, 0, 10, 20]},
            {"timeSeconds": 2.0, "box": [5, 5, 15, 25]},
        ]
        times = [1.0, 2.0]
        self.assertIs(nearest_observation(observations, times, 1.8, 0.5), observations[1])

    def test_refuses_to_bridge_a_long_missing_track_interval(self):
        observations = [{"timeSeconds": 1.0, "box": [0, 0, 10, 20]}]
        self.assertIsNone(nearest_observation(observations, [1.0], 5.0, 0.5))

    def test_empty_track_has_no_match(self):
        self.assertIsNone(nearest_observation([], [], 5.0, 0.5))


if __name__ == "__main__":
    unittest.main()
