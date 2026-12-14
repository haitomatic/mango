"""Reference records carry only inspected source metadata and confirmed measurements."""
import json
import unittest

from mango import measurements


class MeasurementTests(unittest.TestCase):
    def test_oriented_diagonal_and_units(self):
        key = b"session"
        receipt = measurements.inspected({"kind": "JPEG", "sha256": "1" * 64,
                                          "pixels": [400, 300], "path": "private.jpg"}, key)
        scale = {"points": [{"x": 0, "y": 0}, {"x": 1, "y": 1}], "length": 5, "unit": "in"}
        line = "Sketch (image span 101.6 × 76.2 mm)."
        item = {**receipt, "line": line, "meaning": "Sketch", "calibration": scale}
        saved = measurements.confirmed([item], line, key)
        self.assertNotIn("private.jpg", saved)
        self.assertNotIn("proof", saved)
        self.assertEqual(json.loads(saved)[0]["dimensions_mm"], [101.6, 76.2])
        for change in ({"calibration": {**scale, "length": 6}}, {"extra": "hidden"},
                       {"source": {**item["source"], "pixels": [4, 3]}}):
            with self.assertRaises(ValueError):
                measurements.confirmed([{**item, **change}], line, key)
        with self.assertRaises(ValueError):
            measurements.confirmed([item], line, b"new session")

    def test_step_dimensions_and_snapshot(self):
        key = b"session"
        source = {"kind": "STEP", "sha256": "2" * 64, "bounds_mm": [12.7, 20.32, 3.3748002]}
        line = "Driver (outer dimensions 12.7 × 20.32 × 3.3748 mm)."
        item = {**measurements.inspected(source, key), "meaning": "Driver", "line": line}
        saved = measurements.confirmed([item], line, key)
        name, text = measurements.document(saved, 2)
        rows = measurements.rows("source/" + name, text.encode())
        self.assertEqual(rows, [{"line": line, "turn": 2, "sha256": source["sha256"]}])
        with self.assertRaises(ValueError):
            measurements.rows("source/" + name, text.encode() + b" ")
