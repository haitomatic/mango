"""Offline price evidence, quantity reconciliation and read-only comparisons."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import DOODLE, bom, skill_module, workflow

costing = skill_module("costing")


class CostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def variant(self, power=False):
        models = {"motor": b"stub", "driver": b"stub"}
        if power:
            models["regulator"] = b"stub"
        with patch("mango.reference_drive.load_models", return_value=models):
            return workflow.demo(
                self.root / ("power" if power else "drive"), cad_dir=self.root, power=power
            )

    def test_original_is_unpriced_with_supplies_and_tools(self):
        report = costing.from_source(DOODLE)
        self.assertIsNone(report["known_subtotal_cents"])
        self.assertEqual(report["unlinked_instances"], [])
        items = {line["id"]: line for line in report["lines"]}
        self.assertEqual(items["drive_motor"]["quantity"], 2)
        self.assertEqual(items["hookup_wire"]["unit"], "mm")
        self.assertEqual(items["hookup_wire"]["quantity"], 600)
        self.assertEqual(items["calipers"]["quantity"], 1)
        self.assertIsNone(items["glide_adhesive"]["quantity"])

    def test_power_comparison_distinguishes_coverage(self):
        before = costing.from_source(self.variant())
        after = costing.from_source(self.variant(True))
        for report in (before, after):
            report.update(candidate="fixture", pricing="candidate")
        result = bom.compare(before, after)
        self.assertEqual(before["known_subtotal_cents"], 2 * 2995 + 1095 + 459)
        self.assertEqual(after["known_subtotal_cents"], 9438)
        self.assertEqual(result["known_subtotal_delta_cents"], 1894)
        changes = {r["id"]: r for r in result["changes"]}
        self.assertIsNone(changes["battery_pack"]["delta_cents"])
        self.assertEqual(changes["boost"]["delta_cents"], 995)
        self.assertEqual(changes["mounting_pad"]["after"]["quantity"], 4)
        self.assertIn("power", changes["battery_pack"]["recheck"])

    def test_mismatched_revision_and_unlinked_geometry(self):
        root = self.variant()
        path = root / "components.json"
        data = json.loads(path.read_text())
        motor = next(r for r in data["components"] if r["id"] == "drive_motor")
        motor.update(revision="changed", parts=["left_motor"])
        path.write_text(json.dumps(data))
        report = costing.from_source(root)
        self.assertEqual(report["unlinked_instances"], ["right_motor"])
        self.assertIn("drive_motor", report["unpriced"])
        motor["parts"].append("left_motor")
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            costing.from_source(root)

    def test_custom_book_is_exclusive_and_cent_exact(self):
        root = self.variant()
        book = {
            "format_version": 1,
            "currency": "USD",
            "region": "US",
            "quotes": [
                {
                    "id": "drive_motor",
                    "name": "Pololu 5133",
                    "part_number": "5133",
                    "seller": "Fixture",
                    "url": "https://example.org/prices",
                    "date": "2026-12-13",
                    "unit_cents": 101,
                }
            ],
        }
        (root / "extras" / "prices.json").write_text(json.dumps(book))
        self.assertEqual(costing.from_source(root)["known_subtotal_cents"], 202)
        for key, value in (
            ("date", "bad"),
            ("unit_cents", 1.2),
            ("unit_cents", -1),
            ("url", "file:///test"),
        ):
            with self.assertRaises(ValueError):
                costing.index_prices({**book, "quotes": [{**book["quotes"][0], key: value}]})
        with self.assertRaises(ValueError):
            costing.index_prices({**book, "quotes": book["quotes"] * 2})
        with self.assertRaises(ValueError):
            costing.index_prices({**book, "currency": "EUR"})

    def test_candidate_prices_frozen_and_legacy_read_only(self):
        root = self.variant()
        with patch("mango.bom.runner.snapshot") as snapshot:
            snapshot.return_value.pending = False
            snapshot.return_value.run = root.parent
            snapshot.return_value.candidate = "001-test"
            source = root.rename(root.parent / "source")
            result = bom.inspect(source)
            self.assertEqual(result["pricing"], "reconstructed")
            artifact = source.parent / "costs.json"
            self.assertFalse(artifact.exists())
            frozen = costing.from_source(source)
            artifact.write_text(json.dumps(frozen))
            with patch.object(costing, "from_source", side_effect=AssertionError):
                self.assertEqual(bom.inspect(source)["pricing"], "candidate")
            snapshot.return_value.pending = True
            with self.assertRaises(ValueError):
                bom.inspect(source)
