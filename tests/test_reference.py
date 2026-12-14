"""Local reference intake, independent of design generation."""
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from mango import cli, reference


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.image = self.root / "private-sketch.png"
        Image.new("RGB", (100, 50)).save(self.image, dpi=(300, 300))

    def test_scale_needs_a_dimension_even_with_dpi(self):
        pending = reference.inspect(self.image, meaning="Top view")
        self.assertEqual(pending["status"], "pending")
        self.assertIsNone(pending["scale"])
        self.assertIn("--width", pending["question"])
        inch = reference.inspect(self.image, width="2 in", meaning="Top view")
        metric = reference.inspect(self.image, width="50.8mm")
        self.assertEqual(inch["scale"]["mm_per_pixel"], metric["scale"]["mm_per_pixel"])
        self.assertEqual(inch["scale"]["unit"], "in")
        self.assertEqual(inch["status"], "confirmed")
        self.assertEqual(metric["status"], "pending")
        self.assertIn("--meaning", metric["question"])

    def test_orientation_precedes_calibration(self):
        photo = self.root / "photo.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (40, 20)).save(photo, exif=exif)
        record = reference.inspect(photo, width="2cm")
        self.assertEqual(record["pixels"], [20, 40])
        self.assertEqual(record["scale"]["mm_per_pixel"], 1)

    def test_invalid_scale_and_input(self):
        for value in ("120", "0in", "-2mm", "nanmm", "1e999mm", "1ft"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                reference.inspect(self.image, width=value)
        with patch.object(reference, "MAX_PIXELS", 10), self.assertRaises(ValueError):
            reference.inspect(self.image)
        with patch.object(reference, "MAX_BYTES", 10), self.assertRaises(ValueError):
            reference.inspect(self.image)
        for name in ("image.png", "part.step", "script.py"):
            path = self.root / name
            path.write_bytes(b"not a model")
            with self.subTest(name=name), self.assertRaises(ValueError):
                reference.inspect(path)

    def test_local_record_preserves_digest_and_never_overwrites(self):
        out = self.root / "record.json"
        args = ["reference", str(self.image), "--width", "10cm", "--meaning", "Front", "--out", str(out)]
        with patch("mango.providers.generate") as generate, patch("socket.socket.connect") as connect, \
                redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(args), 0)
            saved = out.read_bytes()
            self.assertEqual(cli.main(args), 1)
            generate.assert_not_called()
            connect.assert_not_called()
        record = json.loads(saved)
        self.assertEqual(record, json.loads(stdout.getvalue()))
        self.assertEqual(record["sha256"], hashlib.sha256(self.image.read_bytes()).hexdigest())
        self.assertEqual(record["sharing"], "local")
        self.assertNotIn(self.image.name, stdout.getvalue())
        self.assertEqual(out.read_bytes(), saved)

    def test_step_bounds_in_mm(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

        writer = STEPControl_Writer()
        writer.Transfer(BRepPrimAPI_MakeBox(12, 20, 5).Shape(), STEPControl_AsIs)
        path = self.root / "box.stp"
        writer.Write(str(path))
        record = reference.inspect(path, meaning="Housing")
        self.assertEqual(record["declared_unit"], "millimetre")
        self.assertEqual(record["status"], "confirmed")
        self.assertEqual([round(v, 5) for v in record["bounds_mm"]], [12, 20, 5])
        with self.assertRaises(ValueError):
            reference.inspect(path, width="1in")

    def test_inch_step_uses_the_same_mm_bounds(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.Interface import Interface_Static
        from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

        writer = STEPControl_Writer()
        original = Interface_Static.CVal_s("write.step.unit")
        self.addCleanup(Interface_Static.SetCVal_s, "write.step.unit", original)
        self.assertTrue(Interface_Static.SetCVal_s("write.step.unit", "INCH"))
        writer.Transfer(BRepPrimAPI_MakeBox(12, 20, 5).Shape(), STEPControl_AsIs)
        path = self.root / "imperial.step"
        writer.Write(str(path))
        record = reference.inspect(path, meaning="Housing")
        self.assertEqual(record["declared_unit"], "inch")
        self.assertEqual([round(v, 5) for v in record["bounds_mm"]], [12, 20, 5])
