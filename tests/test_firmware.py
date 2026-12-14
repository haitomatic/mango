"""M4B firmware generation: C source, host parity with the virtual controller, board binding,
safe saving and missing-dependency messages.

The hand-written traces come from test_control (worked out from the rules and the TI truth
tables, not from either implementation). Host tests skip when this computer has no C
compiler. The Pico build test runs only when CMake, the Arm toolchain and Pico SDK are present.
"""

import copy
import hashlib
import io
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from test_control import FAULT, NOMINAL, SILENT, derive, doodle, fake_project, renamed, scenario, tiny, tiny2
from test_plant import doodle_plant

from mango import cli, control, control_replay, firmware, firmware_build, plant, reference_drive
from mango.virtual_controller import Sample, initial, step

COMPILER = firmware_build.host_compiler()
needs_compiler = unittest.skipIf(COMPILER is None, "no C compiler on this computer")
PICO_READY = not firmware_build.pico_tools()[1]
# GCC warns where clang does not, for example on unsigned enum ranges. Any GCC will do for a compile-only check.
GCC = firmware_build.pico_tools()[0]["gcc"]["command"] or shutil.which("gcc-15") or shutil.which("gcc-14")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def pico_records(number="SC0915", instance="controller"):
    return {"components": [{"id": "controller", "parts": [instance], "part_number": number}]}


def recorded(config, readings, events=None):
    """The virtual controller's trace for recorded readings, as the harness prints it."""
    out = io.StringIO()
    out.write(",".join(control_replay.columns(config)) + "\n")
    state = initial(config)
    for tick, counts in enumerate(readings):
        state, result = step(state, tick, Sample(tuple(counts), (events or {}).get(tick, ())), config)
        out.write(",".join(str(v) for v in control_replay.row(config, tick, state, result, counts)) + "\n")
    return out.getvalue()


def counts_text(readings, events=None):
    case = plant.Case("r", "", len(readings), {t: tuple(e) for t, e in (events or {}).items()}, "draw")
    return firmware.recorded_text(case, readings)


class Harness:
    """One compiled replayer for one contract, in a temporary folder."""

    def __init__(self, contract, root):
        self.config = control.load(contract)
        self.files = firmware.generate(contract, None)
        self.root = Path(root)
        for path, text in self.files.items():
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_text(text)
        result = subprocess.run([*COMPILER[0], *firmware.HOST_FLAGS, "-Isrc", "-o", "mango-host",
                                 "src/mango_controller.c", "src/mango_config.c", "host/harness.c"],
                                cwd=self.root, capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stderr)
        self.diagnostics = result.stderr

    def run(self, text):
        return subprocess.run([str(self.root / "mango-host")], input=text, capture_output=True, text=True)

    def replay(self, case):
        result = self.run(firmware.scenario_text(case))
        if result.returncode:
            raise AssertionError(result.stderr)
        return result.stdout

    def readings(self, readings, events=None):
        result = self.run(counts_text(readings, events))
        if result.returncode:
            raise AssertionError(result.stderr)
        return result.stdout


@needs_compiler
class HostParityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def harness(self, contract, name="h"):
        return Harness(contract, self.root / name)

    def test_hand_written_traces(self):
        host = self.harness(tiny())
        self.assertEqual(host.diagnostics, "")
        self.assertEqual(host.replay(scenario("nominal", 7, {1: ("start",)})), NOMINAL)
        events = {1: ("start",), 2: ("fault:injected", "cancel"), 3: ("start",), 4: ("reset", "start"), 6: ("start",)}
        self.assertEqual(host.replay(scenario("fault", 7, events)), FAULT)
        self.assertEqual(host.replay(scenario("silent", 4, {1: ("start",)}, silent=((0, 2),))), SILENT)

    def test_randomized_scenarios_match_the_virtual_controller(self):
        # Seeded: events of every kind at random ticks, duplicates, reasons and lost readings.
        names = ("start", "cancel", "reset", "fault", "fault:x", "fault:stall_2")
        contracts = {"in_in": tiny(), "coast": tiny(fault_stop="coast"), "phase": tiny("phase_enable"),
                     "doodle": derive(*doodle("5135", True, "2135")), "format_2": tiny2(),
                     "format_2_off": tiny2(tracking_limit_counts=0, stall_boost_permille=0, rest_between_moves=False)}
        crossed = tiny()
        crossed["actuators"][1]["polarity"] = -1
        contracts["crossed"] = crossed
        rng = random.Random(20261213)
        for key, contract in contracts.items():
            host = self.harness(contract, key)
            for trial in range(25):
                ticks = rng.randrange(1, 60)
                events = {}
                for _ in range(rng.randrange(0, 12)):
                    events.setdefault(rng.randrange(ticks), []).append(rng.choice(names))
                silent = tuple((i, rng.randrange(ticks + 5)) for i in range(2) if rng.random() < 0.3)
                case = control_replay.Scenario(
                    f"r{trial}", "", ticks, {t: tuple(e) for t, e in events.items()}, silent,
                    reversed=tuple(i for i in range(2) if rng.random() < 0.2),
                    missed=tuple((rng.randrange(2), rng.randrange(ticks), rng.randrange(-5, 6))
                                 for _ in range(rng.randrange(3))))
                with self.subTest(contract=key, trial=trial):
                    expected = control_replay.run(host.config, case)
                    self.assertIsNone(control_replay.diverge(expected, host.replay(case)))

    def test_standard_scenarios_for_every_doodle_selection(self):
        for motor in ("5133", "5135"):
            for board in ("2130", "2135"):
                for power in (False, True):
                    with self.subTest(motor=motor, board=board, power=power):
                        plan, records, netlist = doodle(motor, power, board)
                        contract = derive(plan, records, netlist)
                        files = firmware.generate(contract, firmware.bind(contract, records))
                        record, traces = firmware_build.host(files, self.root / f"{motor}{board}{power}")
                        self.assertEqual(record["result"], "pass", record)
                        self.assertEqual(record["diagnostics"], "")
                        _, expected = control_replay.replay(contract)
                        for name, text in traces.items():
                            self.assertEqual(text, expected[name.replace("build/", "")])

    def test_reversed_and_missed_encoder_counts(self):
        # The ideal plant parks a wheel at its setpoint, so these are wrong readings for the C code
        # rather than realistic outcomes; the motor model's cases below give those. A reversed encoder
        # trips the tracking limit at once. With the limit off it runs to the drive clamp at full scale.
        contract = derive(*doodle("5135", True, "2135"))
        host = self.harness(contract)
        for case, reason in ((control_replay.Scenario("reversed", "", 160, {1: ("start",)}, reversed=(0,)),
                              "tracking:left_drive"),
                             (control_replay.Scenario("missed", "", 160, {1: ("start",)},
                                                      missed=((1, 40, 7), (1, 60, -2))), "feedback_lost:right_drive")):
            with self.subTest(case=case.name):
                trace = host.replay(case)
                self.assertEqual(trace, control_replay.run(host.config, case))
                fault = next(r for r in control_replay.read(trace) if r["state"] == "fault")
                self.assertEqual(fault["fault"], reason)
        contract["policy"]["tracking_limit_counts"] = 0
        host = self.harness(contract, "untracked")
        case = control_replay.Scenario("reversed", "", 160, {1: ("start",)}, reversed=(0,))
        trace = host.replay(case)
        self.assertEqual(trace, control_replay.run(host.config, case))
        self.assertIn(1000, {int(r["left_drive.drive"]) for r in control_replay.read(trace)})

    def test_format_2_hand_trace_from_recorded_readings(self):
        # The readings of test_control's worked format 2 example, replayed through counts lines.
        host = self.harness(tiny2())
        readings = [(0, 0), (0, 0), (2, 2), (3, 4), (3, 4), (3, 4), (3, 4), (3, 4), (3, 5), (3, 5)]
        trace = host.readings(readings, {1: ("start",)})
        self.assertEqual(trace, recorded(host.config, readings, {1: ("start",)}))
        drives = [(int(r["L.drive"]), int(r["R.drive"])) for r in control_replay.read(trace)]
        self.assertEqual(drives, [(0, 0), (190, 100), (190, 100), (0, 0), (-136, 50), (-145, 60), (0, 40),
                                  (0, 60), (0, 10), (0, 0)])
        self.assertEqual(control_replay.read(trace)[-1]["state"], "done")
        # A missing reading is not a change, so the rest rule still lets the program finish.
        gap = readings[:-1] + [(3, None)]
        trace = host.readings(gap, {1: ("start",)})
        self.assertEqual(trace, recorded(host.config, gap, {1: ("start",)}))
        self.assertEqual(control_replay.read(trace)[-1]["state"], "done")

    def test_randomized_recorded_readings_match_the_virtual_controller(self):
        # Seeded random walks with gaps: stalls, overshoots and lost readings exercise the tracking
        # limit, stall boost, rest and friction compensation on both sides.
        crossed = tiny2()
        crossed["actuators"][1]["polarity"] = -1
        contracts = {"format_2": tiny2(), "phase": tiny2("phase_enable"), "crossed": crossed,
                     "loose": tiny2(tracking_limit_counts=0, feedback_timeout_ticks=9, stall_boost_permille=300),
                     "doodle": derive(*doodle("5133", True, "2130"))}
        rng = random.Random(4100)
        names = ("start", "cancel", "reset", "fault")
        for key, contract in contracts.items():
            host = self.harness(contract, key)
            for trial in range(25):
                ticks, position, readings = rng.randrange(1, 80), [0, 0], []
                for _ in range(ticks):
                    position = [p + rng.choice((0, 0, 0, 1, 2, 3, -1)) for p in position]
                    readings.append(tuple(None if rng.random() < 0.05 else p for p in position))
                events = {1: ["start"]}
                for _ in range(rng.randrange(0, 4)):
                    events.setdefault(rng.randrange(ticks), []).append(rng.choice(names))
                with self.subTest(contract=key, trial=trial):
                    self.assertEqual(host.readings(readings, events), recorded(host.config, readings, events))
        # Readings from the motor model with random gaps and one-count jitter pass through arrival,
        # rest and the stall boost hundreds of times per run.
        contract, _, model = doodle_plant()
        config = control.load(contract)
        base = plant.run(config, model, plant.cases(config, model)[0]).readings
        host = self.harness(contract, "loop")
        for trial in range(4):
            readings = [tuple(None if rng.random() < 0.05 else v + rng.choice((0, 0, 0, 1, -1)) for v in counts)
                        for counts in base]
            with self.subTest(contract="motor model", trial=trial):
                self.assertEqual(host.readings(readings, {1: ["start"]}), recorded(config, readings, {1: ["start"]}))

    def test_counts_lines_are_checked(self):
        host = self.harness(tiny2())
        for text, message in (("ticks 2\ncounts 0 0 0\ncounts 2 0 0\n", "in order"),
                              ("ticks 2\ncounts 0 0 0\n", "one per tick"),
                              ("ticks 1\ncounts 0 0 0\nsilent 0 0\n", "no silent"),
                              ("ticks 1\nreversed 1\ncounts 0 0 0\n", "no silent"),
                              ("ticks 1\ncounts 0 0 x\n", "a whole count or -"),
                              ("ticks 1\ncounts 0 0\n", "")):
            with self.subTest(text=text):
                result = host.run(text)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
        self.assertEqual(host.readings([(None, None)]), recorded(host.config, [(None, None)]))

    def test_closed_loop_readings_replay_on_the_c_controller(self):
        # Every motor-model case, replayed through the compiled controller, gives the trace the
        # virtual controller produced inside the loop, byte for byte.
        for motor, board in (("5133", "2130"), ("5135", "2135")):
            with self.subTest(motor=motor, board=board):
                contract, records, model = doodle_plant(motor, board)
                files = firmware.generate(contract, firmware.bind(contract, records), model)
                names = [f"plant-{c.name}" for c in plant.cases(control.load(contract), model)]
                self.assertEqual(json.loads(files["firmware.json"])["closed_loop"],
                                 {"plant_sha256": _sha(files["plant.json"].encode()), "scenarios": names})
                self.assertTrue(all(f"host/scenarios/{n}.txt" in files for n in names))
                record, traces = firmware_build.host(files, self.root / f"loop{motor}")
                self.assertEqual(record["result"], "pass", record)
                self.assertEqual(len(record["scenarios"]), 6 + len(names))
                _, expected = plant.study(contract, model)
                for name in names:
                    self.assertEqual(traces[f"build/traces/{name}.csv"], expected[f"traces/{name}.csv"])
                tampered = dict(files)
                tampered["host/scenarios/plant-nominal.txt"] = files["host/scenarios/plant-nominal.txt"].replace(
                    "counts 40 ", "counts 40 1", 1)
                record, _ = firmware_build.host(tampered, self.root / f"tampered{motor}")
                self.assertEqual(record["result"], "fail")
        contract, records, model = doodle_plant()
        model = {"format_version": 1, "status": "unresolved", "reason": "No load"}
        files = firmware.generate(contract, None, model)
        self.assertNotIn("plant.json", files)
        self.assertIsNone(json.loads(files["firmware.json"])["closed_loop"])

    def test_renamed_project_and_timeout(self):
        plan, records, netlist, slots = renamed()
        contract = derive(plan, records, netlist, slots)
        files = firmware.generate(contract, firmware.bind(contract, records))
        self.assertIn("{14, 15}", files["pico/mango_board.h"])
        self.assertEqual(firmware_build.host(files, self.root / "renamed")[0]["result"], "pass")
        host = self.harness(tiny())
        stuck = scenario("stuck", 9, {1: ("start",)}, silent=((0, 3),))
        self.assertEqual(host.replay(stuck), control_replay.run(host.config, stuck))
        late = control.load(tiny(feedback_timeout_ticks=50))
        host = self.harness(tiny(feedback_timeout_ticks=50), "late")
        case = scenario("late", 12, {1: ("start",)}, silent=((1, 2),))
        trace = host.replay(case)
        self.assertEqual(trace, control_replay.run(late, case))
        self.assertIn("timeout:move_1", trace)

    def test_longest_notes_are_not_truncated(self):
        # Eight events at once, each a fault with a 64-character reason, while running.
        host = self.harness(tiny())
        reasons = tuple(f"fault:{str(i) * 64}" for i in range(8))
        case = scenario("crowded", 3, {1: ("start",), 2: reasons})
        trace = host.replay(case)
        self.assertEqual(trace, control_replay.run(host.config, case))
        self.assertIn(f"ignored:fault:{'7' * 64}", trace)

    def test_harness_rejects_bad_input(self):
        host = self.harness(tiny())
        for text, message in (("ticks 3\nevent 1 fault:a,b\n", "expected event"),
                              ("ticks 3\nevent 1 jump\n", "expected event"),
                              ("ticks 3\nevent 1 start:now\n", "expected event"),
                              ("event 1 start\n", "missing ticks"),
                              ("ticks 3\nsilent 9 1\n", "expected silent"),
                              ("ticks 3\nmove 2 1 1 1 2000\n", "duty 0 to 1000"),
                              ("ticks 3\nreversed 2\n", "expected reversed"),
                              ("ticks 3\nmissed 0 1\n", "unknown line"),
                              ("ticks 3\nmissed 0 x 1\n", "expected missed"),
                              ("ticks 3\nwobble\n", "unknown line")):
            with self.subTest(text=text):
                result = host.run(text)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")


class BindingTests(unittest.TestCase):
    def test_doodle_pins_and_pwm_outputs(self):
        plan, records, netlist = doodle()
        binding = firmware.bind(derive(plan, records, netlist), records)
        self.assertEqual((binding["part_number"], binding["instance"]), ("SC0915", "controller"))
        self.assertEqual(binding["control_gpio"], {"left_drive": [2, 3], "right_drive": [4, 5]})
        self.assertEqual(binding["feedback_gpio"], {"left_drive": [6, 7], "right_drive": [8, 9]})
        # RP2040 datasheet 4.5.2: GPIO n drives slice (n >> 1) & 7, channel n & 1.
        self.assertEqual(binding["pwm"]["outputs"]["controller.GP3"], {"slice": 1, "channel": "B"})
        self.assertEqual(binding["pwm"]["outputs"]["controller.GP4"], {"slice": 2, "channel": "A"})

    def test_invalid_mappings_stop_generation(self):
        plan, records, netlist = doodle()
        contract = derive(plan, records, netlist)

        def moved(**pins):
            changed = copy.deepcopy(contract)
            for actuator in changed["actuators"]:
                for role in ("control", "feedback"):
                    actuator[role] = [f"controller.{pins.get(p.split('.')[1], p.split('.')[1])}"
                                      for p in actuator[role]]
            return changed

        cases = [
            (moved(GP2="GP25"), "GP25 \\(left_drive control_1\\) is not a GPIO"),  # On-board LED
            (moved(GP6="GP23"), "GP23 \\(left_drive encoder\\) is not a GPIO"),  # SMPS mode
            (moved(GP4="GP18"), "share PWM slice 1 channel A"),  # GP2 and GP18 are both PWM1 A
            (moved(GP5="GP3", GP3="GP19"), "share PWM slice 1 channel B"),
        ]
        for case, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(firmware.FirmwareError, message):
                    firmware.bind(case, records)
        with self.assertRaisesRegex(firmware.FirmwareError, "is RP2350-X"):
            firmware.bind(contract, pico_records("RP2350-X"))
        with self.assertRaisesRegex(firmware.FirmwareError, "not a catalog part"):
            firmware.bind(contract, {"components": []})
        with self.assertRaisesRegex(firmware.FirmwareError, "not 'esp32'"):
            firmware.bind(contract, records, "esp32")
        many = tiny()
        many["actuators"] = [dict(many["actuators"][0], id=f"m{i}", channel=f"c{i}",
                                  control=[f"mcu.GP{2 * i}", f"mcu.GP{2 * i + 1}"],
                                  feedback=[f"mcu.GP{16 + i}", f"mcu.GP{(26, 27, 28, 21, 22)[i]}"])
                             for i in range(5)]
        for move in many["program"]:
            move["counts"] = {f"m{i}": 4 for i in range(5)}
            move["duty"] = {f"m{i}": 100 for i in range(5)}
        with self.assertRaisesRegex(firmware.FirmwareError, "at most 4 motors"):
            firmware.bind(many, pico_records(instance="mcu"))
        broken = copy.deepcopy(contract)
        broken["policy"]["fault_stop"] = "coast"
        broken["driver"]["control"] = "phase_enable"
        with self.assertRaisesRegex(control.ContractError, "cannot coast"):
            firmware.bind(broken, records)


class GenerationTests(unittest.TestCase):
    def setUp(self):
        plan, records, netlist = doodle("5135", True, "2135")
        self.contract = derive(plan, records, netlist)
        self.binding = firmware.bind(self.contract, records)

    def test_record_lists_every_file_and_is_deterministic(self):
        files = firmware.generate(self.contract, self.binding)
        record = json.loads(files["firmware.json"])
        self.assertEqual(set(record["files"]), set(files) - {"firmware.json"})
        for path, digest in record["files"].items():
            self.assertEqual(hashlib.sha256(files[path].encode()).hexdigest(), digest)
        self.assertEqual(record["contract_sha256"], hashlib.sha256(control.dumps(self.contract).encode()).hexdigest())
        self.assertEqual(files, firmware.generate(copy.deepcopy(self.contract), copy.deepcopy(self.binding)))
        script = ("import json, sys; sys.path.insert(0, 'tests'); from test_control import derive, doodle; "
                  "from mango import firmware; plan, records, netlist = doodle('5135', True, '2135'); "
                  "c = derive(plan, records, netlist); "
                  "print(firmware.generate(c, firmware.bind(c, records))['firmware.json'], end='')")
        fresh = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                               cwd=Path(__file__).resolve().parents[1], check=True)
        self.assertEqual(fresh.stdout, files["firmware.json"])

    def test_source_carries_the_contract_and_no_machine_paths(self):
        files = firmware.generate(self.contract, self.binding)
        config = files["src/mango_config.c"]
        self.assertIn("{100, {246, 246}, {57, 57}}, /* 1. draw, 1 s */", config)
        self.assertIn("{100, {-401, 401}, {93, 93}}, /* 2. pivot, 1 s */", config)
        self.assertIn(".control = MG_PHASE_ENABLE", config)
        self.assertIn('#define MG_CANDIDATE "001-0123456789ab"', files["src/mango_config.h"])
        self.assertIn("set(PICO_BOARD pico)", files["pico/CMakeLists.txt"])
        self.assertIn("Pico SDK 2.3.1", files["pico/CMakeLists.txt"])
        self.assertNotRegex(files["pico/CMakeLists.txt"], r"@[A-Z_]+@")
        for path, text in files.items():
            self.assertNotIn(str(Path.home()), text, path)
            self.assertNotIn("\t", text.replace("\t$(CC)", "").replace("\trm -f", ""), path)

    def test_free_text_notes_cannot_break_comments(self):
        contract = tiny()
        contract["program"][0]["note"] = "go */ #include <evil> \n now"
        source = firmware.generate(contract, None)["src/mango_config.c"]
        self.assertIn("1. go __ _include _evil_ _ now", source)
        self.assertEqual(source.count("*/"), source.count("/*"))

    def test_invalid_contracts_and_oversized_programs_are_refused(self):
        bad = tiny()
        bad["program"][0]["duty"]["L"] = 2000
        with self.assertRaisesRegex(control.ContractError, "0 to 1000"):
            firmware.generate(bad, None)
        huge = tiny()
        huge["program"][0]["counts"] = {"L": 1 << 30, "R": 4}
        with self.assertRaisesRegex(firmware.FirmwareError, "32-bit"):
            firmware.generate(huge, None)

    def test_fault_reasons_are_identifiers(self):
        from mango.virtual_controller import Sample, initial, step

        config = control.load(tiny())
        for event in ("fault:a,b", "fault:", "fault:has space", "start:x"):
            with self.subTest(event=event), self.assertRaisesRegex(ValueError, "Unknown controller event"):
                step(initial(config), 0, Sample((0, 0), (event,)), config)
        step(initial(config), 0, Sample((0, 0), ("fault:stall_2-b",)), config)


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = firmware.generate(tiny(), None)
        self.out = self.root / "fw"

    def leftovers(self):
        return [p.name for p in self.root.iterdir() if p.name.startswith(".")]

    def test_save_replace_and_verify(self):
        firmware.save(self.out, self.files, {"build/note.txt": "x\n"})
        self.assertEqual(firmware.verify(self.out)["extra"], ["build/note.txt"])
        with self.assertRaisesRegex(firmware.FirmwareError, "files Mango did not write: build/note.txt"):
            firmware.save(self.out, self.files)
        (self.out / "build/note.txt").unlink()
        firmware.save(self.out, self.files)
        self.assertEqual(firmware.verify(self.out), {"changed": [], "missing": [], "extra": [], "built": [], "problems": []})
        (self.out / "host/mango-host").write_text("built by make")
        (self.out / "pico/build").mkdir(parents=True)
        (self.out / "pico/build/cache").write_text("cmake")
        findings = firmware.verify(self.out)
        self.assertEqual((findings["extra"], findings["built"]), ([], ["host/mango-host", "pico/build/cache"]))
        firmware.save(self.out, self.files)  # The README's own build products may be replaced
        self.assertFalse((self.out / "host/mango-host").exists())
        self.assertEqual(self.leftovers(), [])

    def test_refuses_folders_it_would_damage(self):
        other = self.root / "other"
        other.mkdir()
        (other / "notes.txt").write_text("mine")
        with self.assertRaisesRegex(firmware.FirmwareError, "not Mango firmware"):
            firmware.save(other, self.files)
        firmware.save(self.out, self.files)
        (self.out / "src/mango_controller.c").write_text("edited")
        with self.assertRaisesRegex(firmware.FirmwareError, "edits Mango would overwrite: src/mango_controller.c"):
            firmware.save(self.out, self.files)
        self.assertEqual((self.out / "src/mango_controller.c").read_text(), "edited")
        (self.out / "src/mango_controller.c").write_text(self.files["src/mango_controller.c"])
        (self.out / "plan.md").write_text("mine")
        with self.assertRaisesRegex(firmware.FirmwareError, "files Mango did not write: plan.md"):
            firmware.save(self.out, self.files)

    def test_interrupted_save_keeps_the_previous_folder(self):
        firmware.save(self.out, self.files)
        before = {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        changed = dict(self.files, **{"README.md": "new"})
        real = Path.write_text

        def interrupt(path, *args, **kwargs):
            if path.name == "README.md":
                raise KeyboardInterrupt
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "write_text", interrupt), self.assertRaises(KeyboardInterrupt):
            firmware.save(self.out, changed)
        self.assertEqual({p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}, before)
        self.assertEqual(self.leftovers(), [])

    def test_verify_reports_tampering(self):
        firmware.save(self.out, self.files, {"build/traces/a.csv": "1\n"})
        self.assertEqual(firmware.verify(self.out)["extra"], ["build/traces/a.csv"])
        build = {"firmware_sha256": hashlib.sha256(self.files["firmware.json"].encode()).hexdigest(),
                 "files": {"build/traces/a.csv": hashlib.sha256(b"1\n").hexdigest()}}
        (self.out / "build/build.json").write_text(json.dumps(build))
        self.assertEqual(firmware.verify(self.out), {"changed": [], "missing": [], "extra": [], "built": [], "problems": []})
        (self.out / "build/traces/a.csv").write_text("2\n")
        (self.out / "src/mango_config.c").unlink()
        findings = firmware.verify(self.out)
        self.assertEqual((findings["changed"], findings["missing"]), (["build/traces/a.csv"], ["src/mango_config.c"]))
        record = json.loads((self.out / "firmware.json").read_text())
        record["candidate"] = "002-0123456789ab"
        (self.out / "firmware.json").write_text(json.dumps(record))
        self.assertIn("build/build.json describes a different firmware.json.", firmware.verify(self.out)["problems"])
        (self.out / "firmware.json").write_text("{")
        self.assertTrue(firmware.verify(self.out)["problems"][0].startswith("firmware.json is missing"))


def fake_tool(folder, name, script):
    path = Path(folder) / name
    path.write_text("#!/bin/sh\n" + script)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.root / "bin"
        self.bin.mkdir()

    def test_missing_compiler_is_explained(self):
        self.assertIsNone(firmware_build.host_compiler({"PATH": str(self.bin)}))
        with mock.patch.object(firmware_build, "host_compiler", return_value=None), \
                self.assertRaisesRegex(firmware_build.BuildError, "xcode-select --install"):
            firmware_build.host(firmware.generate(tiny(), None), self.root)

    def test_compile_errors_are_reported(self):
        if COMPILER is None:
            self.skipTest("no C compiler on this computer")
        files = firmware.generate(tiny(), None)
        files["src/mango_controller.c"] += "\nstatic int unused;\n"
        with self.assertRaisesRegex(firmware_build.BuildError, "did not compile") as caught:
            firmware_build.host(files, self.root)
        self.assertIn("unused", caught.exception.details)
        self.assertNotIn(str(self.root), caught.exception.details)

    def test_missing_pico_tools_are_listed_with_fixes(self):
        tools, problems = firmware_build.pico_tools({"PATH": str(self.bin)})
        text = "\n".join(problems)
        for needed in ("CMake 3.15", "Ninja or make", "Arm GNU Toolchain", "git clone --branch 2.3.1"):
            self.assertIn(needed, text)
        self.assertIsNone(tools["gcc"]["command"])

    def test_wrong_sdk_missing_usb_and_missing_newlib(self):
        fake_tool(self.bin, "cmake", 'echo "cmake version 3.31.1"\n')
        fake_tool(self.bin, "make", "exit 0\n")
        fake_tool(self.bin, "arm-none-eabi-gcc", 'case "$1" in -dumpversion) echo 16.2.0;; *) echo libc.a;; esac\n')
        sdk = self.root / "sdk"
        sdk.mkdir()
        (sdk / "pico_sdk_init.cmake").write_text("")
        version = "set(PICO_SDK_VERSION_MAJOR 2)\nset(PICO_SDK_VERSION_MINOR {})\nset(PICO_SDK_VERSION_REVISION {})\n"
        (sdk / "pico_sdk_version.cmake").write_text(version.format(2, 0))
        env = {"PATH": str(self.bin), "PICO_SDK_PATH": str(sdk)}
        problems = firmware_build.pico_tools(env)[1]
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("has no C library (newlib)", problems[0])
        self.assertIn("gcc-arm-embedded cask", problems[0])
        self.assertIn("PICO_SDK_PATH holds 2.2.0", problems[1])
        (sdk / "pico_sdk_version.cmake").write_text(version.format(3, 1))
        self.assertIn("lib/tinyusb", firmware_build.pico_tools(env)[1][1])
        (sdk / "lib/tinyusb/src").mkdir(parents=True)
        (sdk / "lib/tinyusb/src/tusb.h").write_text("")
        fake_tool(self.bin, "arm-none-eabi-gcc", 'case "$1" in -dumpversion) echo 15.3.1;; *) echo /x/libc.a;; esac\n')
        self.assertEqual(firmware_build.pico_tools(env)[1], [])


@unittest.skipUnless(GCC, "no GCC on this computer")
class GccWarningTests(unittest.TestCase):
    def test_every_source_compiles_cleanly_with_gcc(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        contract = derive(*doodle("5135", True, "2135"))
        for path, text in firmware.generate(contract, None).items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text)
        (root / "empty.c").write_text("typedef int empty;\n")

        def compile_(source):
            return subprocess.run([GCC, *firmware.HOST_FLAGS, "-Isrc", "-c", source, "-o", os.devnull],
                                  cwd=root, capture_output=True, text=True)

        # What the toolchain says about an empty file is about the toolchain, for example Homebrew GCC's
        # assembler on a newer macOS. Anything beyond it is about Mango's source.
        baseline = compile_("empty.c")
        self.assertEqual(baseline.returncode, 0, baseline.stderr)
        for source in ("src/mango_controller.c", "src/mango_config.c", "host/harness.c"):
            with self.subTest(source=source):
                result = compile_(source)
                self.assertEqual((result.returncode, result.stderr), (0, baseline.stderr))


@unittest.skipUnless(PICO_READY and COMPILER, "needs CMake, the Arm GNU Toolchain and Pico SDK 2.3.1")
class PicoBuildTests(unittest.TestCase):
    def test_every_doodle_driver_builds_for_the_pico(self):
        images = {}
        for board in ("2130", "2135"):
            with self.subTest(board=board):
                plan, records, netlist = doodle("5133", True, board)
                contract = derive(plan, records, netlist)
                files = firmware.generate(contract, firmware.bind(contract, records))
                record, outputs = firmware_build.build(files, board=True)
                self.assertEqual(record["result"], "pass", record["pico"])
                pico = record["pico"]
                elf = outputs["build/pico/mango_firmware.elf"]
                self.assertEqual(elf[:4], b"\x7fELF")
                self.assertEqual(pico["diagnostics"], "")
                # RP2040 flash starts at 0x10000000 with the 256-byte boot stage. 2 MB on the Pico.
                self.assertEqual(firmware_build.image_digest(elf), (pico["image"]["sha256"], pico["image"]["bytes"]))
                self.assertLess(pico["memory"]["flash_bytes"], 2 * 1024 * 1024)
                self.assertLess(pico["memory"]["ram_bytes"], 264 * 1024)
                for text in (outputs["build/pico/build.log"].encode(), elf):
                    for place in (str(Path.home()), tempfile.gettempdir(), "/private/var/"):
                        self.assertNotIn(place.encode(), text)
                images[board] = (_sha(elf), pico["image"]["sha256"])
                if board == "2130":  # The same source builds to the same bytes in another folder
                    again, rebuilt = firmware_build.build(files, board=True)
                    self.assertEqual((_sha(rebuilt["build/pico/mango_firmware.elf"]), again["pico"]["image"]["sha256"]),
                                     images[board])
        self.assertNotEqual(images["2130"], images["2135"])


@needs_compiler
class CommandTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project, self.candidate = fake_project(self.root, reference_drive.inputs("5133", True, "2130"))
        self.out = self.root / "fw"

    def mango(self, *argv, env=None):
        shown, error = io.StringIO(), io.StringIO()
        with redirect_stdout(shown), redirect_stderr(error), mock.patch.dict(os.environ, env or {}):
            code = cli.main(["--plain", *argv])
        return code, shown.getvalue() + error.getvalue()

    def test_generate_check_save_and_verify(self):
        code, text = self.mango("firmware", str(self.project), "--out", str(self.out))
        self.assertEqual(code, 0, text)
        self.assertIn(f"Firmware  {self.candidate}  ·  Raspberry Pi Pico (SC0915)  ·  2130 IN/IN", text)
        self.assertIn("pass  Matches the virtual controller in all 6 scenarios, byte for byte", text)
        self.assertIn("Add --pico to cross-compile it.", text)
        build = json.loads((self.out / "build/build.json").read_text())
        self.assertEqual(build["host"]["result"], "pass")
        self.assertIsNone(build["pico"])
        self.assertNotIn(str(self.root), json.dumps(build))
        _, traces = control_replay.replay(control.from_run(self.project, self.candidate))
        for name, text_ in traces.items():
            self.assertEqual((self.out / "build" / name).read_text(), text_)
        self.assertEqual(self.mango("firmware", "--verify", str(self.out)), (0, "  pass  Every file matches "
                                                                             "firmware.json and build/build.json\n"))
        code, again = self.mango("firmware", str(self.project), "--out", str(self.out))
        self.assertEqual(code, 0, again)
        (self.out / "build/traces/nominal.csv").write_text("edited\n")
        code, text = self.mango("firmware", "--verify", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("Changed since Mango wrote it: build/traces/nominal.csv", text)
        code, text = self.mango("firmware", str(self.project), "--out", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("edits Mango would overwrite: build/traces/nominal.csv", text)

    def test_missing_pico_tools_save_nothing(self):
        code, text = self.mango("firmware", str(self.project), "--pico", "--out", str(self.out),
                                env={"PICO_SDK_PATH": "", "PICO_TOOLCHAIN_PATH": "",
                                     "PATH": str(Path(COMPILER[0][0]).parent)})
        self.assertEqual(code, 1, text)
        self.assertIn("pass  Matches the virtual controller", text)
        self.assertIn("FAIL  Not built for the Raspberry Pi Pico", text)
        self.assertIn("Arm GNU Toolchain", text)
        self.assertIn("Nothing was saved.", text)
        self.assertFalse(self.out.exists())

    def test_cancelled_build_keeps_the_previous_folder(self):
        self.assertEqual(self.mango("firmware", str(self.project), "--out", str(self.out))[0], 0)
        before = {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        with mock.patch.object(firmware_build, "host", side_effect=KeyboardInterrupt):
            code, text = self.mango("firmware", str(self.project), "--out", str(self.out))
        self.assertEqual(code, 130)
        self.assertIn("is unchanged", text)
        self.assertEqual({p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}, before)

    def test_refusals(self):
        for argv, message in ((["control", str(self.project), "--pico"], "--pico and --verify are only used"),
                              (["firmware", str(self.out), "--verify", "--pico"], "Leave out --pico")):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()) as error:
                cli.main(["--plain", *argv])
            self.assertIn(message, error.getvalue())
        files = reference_drive.inputs("5133", True, "2130")
        records = json.loads(files["components.json"])
        next(r for r in records["components"] if r["id"] == "controller")["part_number"] = "ESP32-X"
        files["components.json"] = json.dumps(records)
        other, _ = fake_project(self.root / "other", files)
        code, text = self.mango("firmware", str(other), "--out", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("The controller controller is ESP32-X. Mango generates firmware for the Raspberry Pi Pico "
                      "(SC0915) so far.", " ".join(text.split()))
        self.assertFalse(self.out.exists())
        code, text = self.mango("firmware", "--verify", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("not a Mango firmware folder", text)


if __name__ == "__main__":
    unittest.main()
