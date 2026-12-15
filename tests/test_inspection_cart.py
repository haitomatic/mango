"""D-2 generated project fixture. No account, vendor files or Doodle defaults."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mango import drive, interfaces, proposal, workflow
from mango import project_store as store

FIXTURE = Path(__file__).parent / "fixtures" / "inspection-cart"
BRIEF = "Design a two-wheel inspection cart under 100 mm wide. Keep the boards 6 mm apart."


def reply():
    data = json.loads((FIXTURE / "reply.json").read_text())
    data["circuit"] = json.loads((FIXTURE / "electrical.json").read_text())
    data["circuit"]["interfaces"] = json.loads((FIXTURE / "interfaces.json").read_text())
    return data


class InspectionCartTests(unittest.IsolatedAsyncioTestCase):
    async def test_reviewed_geometry_and_declared_wiring(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        response = json.dumps(reply())
        with patch.object(workflow.providers, "installed", return_value=["codex"]), patch.object(
            workflow.providers, "generate", return_value=response
        ) as generate:
            project = workflow.begin(BRIEF, "codex", destination=root / "cart")
            path = project / "extras" / "interfaces.json"
            result = await workflow.resume(project, emit=lambda _: None)
            self.assertEqual(result.status, "review", result.checks)
            generate.assert_awaited_once()

        path.write_text("{}")  # Later edits must not affect reviewed slots.
        base = proposal.load(project, result.candidate)
        self.assertIn("bridge", base.slots)
        self.assertIn("cpu,GP14", (result.run / "connections.csv").read_text())
        self.assertIn("2130", (result.run / "quantities.csv").read_text())
        self.assertTrue((result.run / "wiring.svg").is_file())
        self.assertEqual(base.nets, reply()["circuit"]["netlist"]["nets"])
        checked = proposal.propose(base, base.slots["bridge"], drive.driver("2135"), drive.drivers())
        self.assertEqual(checked["status"], "ready", checked["first"])
        self.assertEqual(checked["transform"], {"frame": "tray_face", "rotation_deg": 0, "origin_mm": [-23.08, 3.11]})
        gap = next(f for f in checked["findings"] if f["id"] == "separation_cpu")
        self.assertEqual((gap["status"], gap["requirement"]), ("pass", "R2"))
        self.assertIn("12.92 mm", gap["detail"])
        pins = {pin: source for pin, _, source in checked["pins"]}
        self.assertEqual([pins[p] for p in ("APHASE", "AENABLE", "BPHASE", "BENABLE")],
                         ["cpu.GP14", "cpu.GP15", "cpu.GP10", "cpu.GP11"])
        self.assertEqual(checked["nets"]["logic"], ["cpu.3V3", "camera.VCC", "bridge.VCC", "bridge.MODE"])
        for name, endpoints, reason in (("logic", None, "rail_logic_supply"), ("port_dir", None, "roles"),
                                        ("port_dir", ["cpu.GP10", "bridge.AIN1"], "exclusive_gpio")):
            nets = dict(base.nets)
            if endpoints is None:
                del nets[name]
            else:
                nets[name] = endpoints
            blocked = proposal.propose(replace(base, nets=nets), base.slots["bridge"], drive.driver("2135"), drive.drivers())
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual((blocked["first"]["id"], blocked["first"]["requirement"]), (reason, "R3"))
        (result.run / "source/extras/interfaces.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "interfaces.json differs"):
            proposal.load(project, result.candidate)

    def test_unknown_requirement_rejected(self):
        slots = interfaces.load((FIXTURE / "interfaces.json").read_bytes())
        for missing in ("R2", "R3"):
            plan = json.loads((FIXTURE / "reply.json").read_text())["plan"]
            plan["requirements"] = [r for r in plan["requirements"] if r["id"] != missing]
            with self.assertRaisesRegex(interfaces.InterfaceError, missing):
                interfaces.bind(slots, plan)

    def test_invalid_group_is_rejected_before_publication(self):
        for case, reason in (
            ("partial", "together"), ("duplicate", "repeated"), ("pin", "Unknown pin"),
            ("voltage", "exceeds"), ("verification", "verification"), ("mapping", "must connect"),
            ("unit", "voltage"), ("owner", "belongs to both"),
        ):
            data = reply()
            group = data["circuit"]
            rows = {r["id"]: r for r in group["components"]["components"]}
            nets = group["netlist"]["nets"]
            if case == "partial":
                del group["interfaces"]
            elif case == "duplicate":
                nets["port_dir"][0] = "cpu.GP11"
            elif case == "pin":
                nets["port_dir"][0] = "cpu.GP99"
            elif case == "voltage":
                rows["pack"]["properties"]["voltage"]["max"] = 18
            elif case == "verification":
                rows["bridge"].update(status="verified", verified={"by": "Someone", "date": "2026-12-13"})
            elif case == "mapping":
                nets["port_dir"][1], nets["port_pwm"][1] = nets["port_pwm"][1], nets["port_dir"][1]
            elif case == "owner":
                rows["cpu"]["parts"].append("bridge")
            elif case == "unit":
                rows["pack"]["properties"]["voltage"]["unit"] = "mm"
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, reason):
                workflow.parse(json.dumps(data))

    def test_resume_each_interrupted_circuit_write(self):
        from mango import circuit
        for filename in circuit.FILES.values():
            with self.subTest(file=filename), tempfile.TemporaryDirectory() as root:
                project = Path(root)
                state = {"phase": "publish", "response": reply(), "intent": BRIEF, "before": workflow.digests(project)}
                write = store.write

                def stop(path, text):
                    write(path, text)
                    if path == project / filename:
                        raise InterruptedError

                with patch.object(store, "write", side_effect=stop), self.assertRaises(InterruptedError):
                    workflow.publish(project, state)
                workflow.publish(project, state)
                self.assertEqual(circuit.read(project, state["circuit_files"]), reply()["circuit"])

    async def test_revision_keeps_wiring_and_respects_external_edits(self):
        from mango import circuit
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        generate = self.enterContext(patch.object(workflow.providers, "generate"))
        project = workflow.begin(BRIEF, "codex", destination=root / "cart")
        generate.return_value = json.dumps(reply())
        first = await workflow.resume(project, emit=lambda _: None)
        saved = workflow.session(project)["circuit_files"]
        workflow.begin("Rename it Surveyor", "codex", revise=project)
        updated = reply()
        updated.pop("circuit")
        updated["plan"]["name"] = "Surveyor"
        generate.return_value = json.dumps(updated)
        second = await workflow.resume(project, emit=lambda _: None)
        self.assertEqual(second.name, "Surveyor")
        self.assertIn("cpu.GP14", generate.await_args.args[1])
        self.assertEqual(workflow.session(project)["circuit_files"], saved)
        for name in circuit.FILES.values():
            self.assertEqual((first.run / "source" / name).read_bytes(), (second.run / "source" / name).read_bytes())
        path = project / "components.json"
        path.write_text("private edit")
        workflow.begin("Move the camera", "codex", revise=project)
        with self.assertRaisesRegex(ValueError, "changed outside"):
            await workflow.resume(project)
        self.assertEqual(generate.await_count, 2)
        self.assertEqual(path.read_text(), "private edit")

    def test_removal_is_explicit_and_preserves_local_files(self):
        from mango import circuit
        with tempfile.TemporaryDirectory() as root:
            project = Path(root)
            state = {"intent": BRIEF, "response": reply(), "before": workflow.digests(project)}
            workflow.publish(project, state)
            before = workflow.digests(project)
            with self.assertRaisesRegex(ValueError, "read-only"):
                circuit.reconcile(reply(), None, before, state)
            without = reply()
            without["circuit"] = None
            state.update(kind="revision", before=before, response=without)
            with self.assertRaisesRegex(ValueError, "removing its driver"):
                circuit.reconcile(without, reply()["circuit"], before, state)
            plan = without["plan"]
            plan["parts"] = [p for p in plan["parts"] if p["id"] != "bridge"]
            del without["geometry"]["bridge"]
            plan["checks"] = [c for c in plan["checks"] if c["id"] != "board_gap"]
            circuit.reconcile(without, reply()["circuit"], before, state)
            path = project / "extras/netlist.json"
            original = path.read_bytes()
            path.write_text("local edit")
            with self.assertRaisesRegex(ValueError, "kept your edit"):
                workflow.publish(project, state)
            self.assertEqual(path.read_text(), "local edit")
            self.assertEqual(workflow.file_digest(project / "plan.json"), before["plan.json"])
            path.write_bytes(original)
            workflow.publish(project, state)
            self.assertNotIn("circuit_files", state)
            self.assertFalse(any((project / name).exists() for name in circuit.FILES.values()))
