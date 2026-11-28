import unittest

from tracking_core import TrackCandidate, box_iou, choose_reference_track, find_track_gaps


class TrackingCoreTests(unittest.TestCase):
    def test_iou_for_overlapping_boxes(self):
        self.assertAlmostEqual(box_iou((0, 0, 10, 10), (5, 5, 15, 15)), 25 / 175)
        self.assertEqual(box_iou((0, 0, 0, 10), (0, 0, 5, 5)), 0.0)

    def test_reference_match_selects_strongest_candidate(self):
        selected, score, ambiguous = choose_reference_track(
            [
                TrackCandidate(3, (0, 0, 20, 20), 0.9),
                TrackCandidate(8, (10, 10, 40, 50), 0.7),
            ],
            (10, 10, 40, 50),
        )
        self.assertEqual(selected.track_id if selected else None, 8)
        self.assertEqual(score, 1.0)
        self.assertFalse(ambiguous)

    def test_reference_match_abstains_when_overlapping_candidates_are_ambiguous(self):
        selected, score, ambiguous = choose_reference_track(
            [
                TrackCandidate(1, (0, 0, 100, 100), 0.9),
                TrackCandidate(2, (1, 1, 101, 101), 0.9),
            ],
            (0, 0, 100, 100),
            ambiguity_margin=0.05,
        )
        self.assertIsNone(selected)
        self.assertGreater(score, 0.9)
        self.assertTrue(ambiguous)

    def test_reference_match_abstains_when_no_candidate_overlaps_enough(self):
        selected, score, ambiguous = choose_reference_track(
            [TrackCandidate(9, (200, 200, 240, 280), 0.99)],
            (0, 0, 50, 80),
        )
        self.assertIsNone(selected)
        self.assertEqual(score, 0.0)
        self.assertFalse(ambiguous)

    def test_gap_summary_reports_only_long_missing_intervals_and_video_tail(self):
        rows = [
            {"timeSeconds": 1.0},
            {"timeSeconds": 1.5},
            {"timeSeconds": 5.0},
        ]
        self.assertEqual(
            find_track_gaps(rows, gap_threshold_seconds=2.0, end_time_seconds=8.0),
            [
                {"fromSeconds": 1.5, "toSeconds": 5.0, "durationSeconds": 3.5},
                {"fromSeconds": 5.0, "toSeconds": 8.0, "durationSeconds": 3.0},
            ],
        )


if __name__ == "__main__":
    unittest.main()
