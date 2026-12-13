import unittest

from mango.drive import catalog, compare


class DriveTests(unittest.TestCase):
    def test_doodle_contradictions(self):
        slots = dict.fromkeys(("left_motor", "right_motor"), (36, 12, 10))
        report = compare(catalog(), slots, dict.fromkeys(slots, 360))
        self.assertAlmostEqual(report["combined_stall_a_estimate"], 1.34)
        self.assertAlmostEqual(report["estimated_counts_per_output_rev"], 358.32)
        for key in slots:
            self.assertFalse(report["checks"]["fit_" + key])
            self.assertFalse(report["checks"]["encoder_" + key])

    def test_missing_encoder_is_open_and_channels_are_independent(self):
        slots = dict.fromkeys(("a", "b", "c"), (14, 15, 42))
        checks = compare(catalog(), slots, {"a": 358.32})["checks"]
        self.assertTrue(checks["fit_a"])
        self.assertTrue(checks["encoder_a"])
        self.assertIsNone(checks["encoder_b"])
        self.assertFalse(checks["channel_count"])
