"""Firmware generation: readable C source from a reviewed controller contract.

Generated folder
  firmware.json    What was generated, from which contract and board, and every file's digest
  controller.json  The controller contract the source implements
  plant.json       The motor model the closed-loop scenarios came from, when the design has one
  README.md        How to build and check it, and what nothing here has verified
  src/             Controller core in portable C11, and its configuration written from the contract
  host/            Scenario replayer for this computer, its Makefile, the standard scenarios and
                   the encoder readings of each closed-loop run (plant-*.txt)
  pico/            Raspberry Pi Pico board support and its CMake project
  build/           Added by a build: build.json, the host traces and any cross-compiled binary

The core in src/ follows the virtual controller rule for rule. Generation is pure: the same
contract and board give the same bytes. Board facts come from targets.json with their
sources. A design the board cannot run, such as two control pins on one PWM output, stops
generation before anything is written. Nothing here compiles, flashes or opens a device.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import control, control_replay, plant

FORMAT = 2  # 2 adds closed_loop: the motor-model runs the host check replays
TEMPLATES = Path(__file__).with_name("firmware_templates")
TARGETS = json.loads((TEMPLATES / "targets.json").read_text(encoding="utf-8"))["targets"]
HOST_FLAGS = ("-std=c11", "-O2", "-Wall", "-Wextra", "-Wpedantic", "-Werror")
LIMIT = 1 << 30  # Counts and ticks stay well inside 32 bits on the board
COPIED = {
    "src/mango_controller.h": "mango_controller.h",
    "src/mango_controller.c": "mango_controller.c",
    "host/harness.c": "harness.c",
    "pico/main.c": "pico_main.c",
}
# Build products the README tells people to make. Replacing the folder may discard them.
DISPOSABLE = ("host/mango-host", "pico/build/")
CONTROL_NAMES = {"in_in": "MG_IN_IN", "phase_enable": "MG_PHASE_ENABLE"}
STOP_NAMES = {"brake": "MG_STOP_BRAKE", "coast": "MG_STOP_COAST"}


class FirmwareError(ValueError):
    """The design cannot become firmware for this board, or a folder is not safe to write. Nothing was written."""


def _require(condition, message):
    if not condition:
        raise FirmwareError(message)


def _sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def _generator():
    try:
        return f"mango-robotics {version('mango-robotics')}"
    except PackageNotFoundError:
        return "mango-robotics (source checkout)"


# ---- Board binding ---------------------------------------------------------------------------------


def bind(contract, records, target="pico"):
    """Map the contract's controller pins onto a supported board. Returns the binding record."""
    config = control.load(contract)
    _require(target in TARGETS, f"Mango can generate firmware for {sorted(TARGETS)}, not {target!r}.")
    spec = TARGETS[target]
    instance = config.actuators[0].control[0].split(".")[0]  # control.load allows one controller
    record = next((r for r in (records or {}).get("components", []) if instance in (r.get("parts") or [])), None)
    number = (record or {}).get("part_number")
    _require(number in spec["part_numbers"],
             f"The controller {instance} is {number or 'not a catalog part'}. Mango generates firmware for the "
             f"{spec['name']} ({', '.join(spec['part_numbers'])}) so far.")
    _require(len(config.actuators) <= spec["max_actuators"],
             f"The {spec['name']} build drives at most {spec['max_actuators']} motors, not {len(config.actuators)}.")

    def gpio(pin, role):
        terminal = pin.split(".", 1)[1]
        _require(terminal in spec["gpio"],
                 f"{pin} ({role}) is not a GPIO the {spec['name']} exposes. Use one of {', '.join(spec['gpio'])}.")
        return spec["gpio"][terminal]

    outputs, control_gpio, feedback_gpio = {}, {}, {}
    for actuator in config.actuators:
        pair = []
        for pin, role in zip(actuator.control, ("control_1", "control_2")):
            number_ = gpio(pin, f"{actuator.id} {role}")
            output = ((number_ >> 1) & (spec["pwm"]["slices"] - 1), number_ & 1)
            _require(output not in outputs,
                     f"{pin} and {outputs.get(output)} share PWM slice {output[0]} channel {'AB'[output[1]]}, "
                     f"so they cannot carry different duty. Move one to another GPIO.")
            outputs[output] = pin
            pair.append(number_)
        control_gpio[actuator.id] = pair
        feedback_gpio[actuator.id] = [gpio(pin, f"{actuator.id} encoder") for pin in actuator.feedback]
    return {
        "id": target,
        "name": spec["name"],
        "part_number": number,
        "instance": instance,
        "chip": spec["chip"],
        "control_gpio": control_gpio,
        "feedback_gpio": feedback_gpio,
        "pwm": {"frequency_hz": spec["pwm"]["frequency_hz"], "wrap": spec["pwm"]["wrap"],
                "outputs": {pin: {"slice": s, "channel": "AB"[c]} for (s, c), pin in sorted(outputs.items())}},
        "sdk": {key: spec["sdk"][key] for key in ("name", "version", "commit", "board", "platform")},
        "toolchain": {key: spec["toolchain"][key] for key in ("name", "recommended")},
    }


def from_run(project, candidate, target="pico"):
    """The controller contract and board binding for one reviewed run."""
    from . import proposal

    contract = control.from_run(project, candidate)
    base = proposal.load(project, candidate, measure=False)
    return contract, bind(contract, base.records, target)


# ---- Source generation -----------------------------------------------------------------------------


def _note(text):
    """Comment-safe text: plan notes are free text."""
    cleaned = re.sub(r"[^A-Za-z0-9 _.,:;()+-]", "_", text)[:60]
    return cleaned.replace("*/", "*_")


def _ints(values):
    return "{" + ", ".join(str(v) for v in values) + "}"


def _config_files(contract, config, sha):
    n, moves = len(config.actuators), len(config.program)
    header = f"""/* Configuration of the Mango controller, written from the reviewed design.
 * Candidate {config.candidate}. Controller contract sha256 {sha}.
 * Edits here are not checked against the design: change the design and regenerate instead.
 */
#ifndef MANGO_CONFIG_H
#define MANGO_CONFIG_H

#include "mango_controller.h"

#define MG_CANDIDATE "{config.candidate}"
#define MG_TICK_US {config.tick_us} /* Controller period in microseconds */
#define MG_ACTUATORS {n}
#define MG_MOVES {moves}

#if MG_ACTUATORS > MG_MAX_ACTUATORS
#error "More actuators than this controller build supports"
#endif

extern const mg_config mg_config_data;
extern const char *const mg_actuator_ids[MG_ACTUATORS];
extern const char *const mg_control_pins[MG_ACTUATORS][2];
extern const char *const mg_feedback_pins[MG_ACTUATORS][2];

#endif
"""
    channels = "\n".join(
        f'    {{"{a.control[0]}", "{a.control[1]}"}}, /* {a.id}: driver channel {a.channel} */' for a in config.actuators)
    encoders = "\n".join(f'    {{"{a.feedback[0]}", "{a.feedback[1]}"}}, /* {a.id}: encoder A, B */'
                         for a in config.actuators)
    program = "\n".join(
        f"    {{{m.ticks}, {_ints(m.counts)}, {_ints(m.duty)}}}, /* {i + 1}. {_note(m.note)}, "
        f"{m.ticks * config.tick_us / 1e6:g} s */"
        for i, m in enumerate(config.program))
    policy = contract["policy"]
    source = f"""/* Written from controller contract sha256 {sha}. See mango_config.h. */
#include "mango_config.h"

/* Actuators in contract order. Control pins carry the driver channel's control_1 and control_2. */
const char *const mg_actuator_ids[MG_ACTUATORS] = {{{", ".join(f'"{a.id}"' for a in config.actuators)}}};
const char *const mg_control_pins[MG_ACTUATORS][2] = {{
{channels}
}};
const char *const mg_feedback_pins[MG_ACTUATORS][2] = {{
{encoders}
}};

/* One row per move: ticks, signed counts per actuator, feed-forward permille per actuator. */
static const mg_move program[MG_MOVES] = {{
{program}
}};

const mg_config mg_config_data = {{
    .actuators = MG_ACTUATORS,
    .timeout = {config.timeout},  /* policy.feedback_timeout_ticks */
    .settle = {config.settle},   /* policy.settle_ticks */
    .tolerance = {config.tolerance}, /* policy.tolerance_counts */
    .gain = {config.gain},     /* policy.gain_permille_per_count */
    .tracking = {config.tracking}, /* policy.tracking_limit_counts, 0 when off */
    .boost = {config.boost},    /* policy.stall_boost_permille */
    .rest = {"true" if config.rest else "false"}, /* policy.rest_between_moves */
    .start = {_ints(a.start for a in config.actuators)}, /* actuators[].start_permille */
    .control = {CONTROL_NAMES[config.control]}, /* driver {contract['driver']['part_number']} */
    .fault_stop = {STOP_NAMES[policy['fault_stop']]},
    .polarity = {_ints(a.polarity for a in config.actuators)}, /* -1 where the channel feeds crossed windings */
    .program = program,
    .moves = MG_MOVES,
}};
"""
    return header, source


def _board_header(binding, config):
    pins = binding["control_gpio"], binding["feedback_gpio"]
    rows = [",\n".join(f"    {_ints(group[a.id])}" for a in config.actuators) for group in pins]
    return f"""/* {binding['name']} ({binding['part_number']}) pins for the Mango controller, from the design's netlist.
 * Board facts: Raspberry Pi Pico datasheet 4.2 and RP2040 datasheet 4.5.2. Actuators in contract order.
 */
#ifndef MANGO_BOARD_H
#define MANGO_BOARD_H

#include "mango_config.h"

#define MG_PWM_WRAP {binding['pwm']['wrap']}u /* Counter wraps after 1000 steps, so a level is permille */
#define MG_PWM_HZ {binding['pwm']['frequency_hz']}u

static const unsigned mg_control_gpio[MG_ACTUATORS][2] = {{
{rows[0]}
}};
static const unsigned mg_feedback_gpio[MG_ACTUATORS][2] = {{
{rows[1]}
}};

#endif
"""


def scenario_text(scenario):
    """A standard scenario as harness input."""
    lines = [f"ticks {scenario.ticks}"]
    lines += [f"event {tick} {event}" for tick in sorted(scenario.events) for event in scenario.events[tick]]
    lines += [f"silent {index} {tick}" for index, tick in scenario.silent]
    lines += [f"reversed {index}" for index in scenario.reversed]
    lines += [f"missed {index} {tick} {counts}" for index, tick, counts in scenario.missed]
    for move in scenario.program or ():
        lines.append("move " + " ".join(str(v) for v in (move.ticks, *move.counts, *move.duty)))
    return "\n".join(lines) + "\n"


def recorded_text(case, readings):
    """A closed-loop case as harness input: the readings the motor model delivered, tick by tick."""
    lines = [f"ticks {case.ticks}"]
    lines += [f"event {tick} {event}" for tick in sorted(case.events) for event in case.events[tick]]
    lines += [f"counts {tick} " + " ".join("-" if v is None else str(v) for v in counts)
              for tick, counts in enumerate(readings)]
    return "\n".join(lines) + "\n"


def closed_loop(contract, model):
    """The motor-model runs the host build replays: [(case, Result)]. Empty when the plant is unresolved."""
    if not model or model.get("status") != "resolved":
        return []
    config = control.load(contract)
    return [(case, plant.run(config, model, case, built=plant._built(model, case)))
            for case in plant.cases(config, model)]


def _readme(contract, config, binding, scenarios, recorded=()):
    driver = contract["driver"]
    scheme = {"in_in": "IN/IN", "phase_enable": "PHASE/ENABLE"}[driver["control"]]
    board = f"a {binding['name']}" if binding else "a controller board Mango has no support files for yet"
    pins = "\n".join(f"| {a.id} | {a.channel} | {', '.join(a.control)} | {', '.join(a.feedback)} |"
                      for a in config.actuators)
    parts = [f"""# Firmware for {config.candidate}

Mango wrote this from the reviewed design: {board} drives a {driver['part_number']} motor driver
({scheme}) on a {config.tick_us / 1000:g} ms control clock. The controller follows the same rules as
`mango control`, and the host build below replays its scenarios to show the C code matches.

Nothing here has run on a board. Rotation sense, encoder phase order, loads, PWM timing and serial input
are unverified.

| Motor | Driver channel | Control pins | Encoder pins |
| --- | --- | --- | --- |
{pins}

## Check it on this computer

```
cd host
make
./mango-host < scenarios/nominal.txt
```

The trace equals `build/traces/nominal.csv`, which Mango checked byte for byte against the virtual
controller (`mango control`). Scenarios: {", ".join(s.name for s in scenarios)}.
"""]
    if recorded:
        parts.append(f"""
The `plant-*` scenarios replay the encoder readings Mango's motor model delivered when it ran this
controller in closed loop ({", ".join(name for name in recorded)}). The C code must answer them
exactly as the virtual controller did. `plant.json` holds the model; it is an estimate from published
motor ratings, not a measurement.
""")
    if binding:
        spec = TARGETS[binding["id"]]
        parts.append(f"""
## Build it for the {binding['name']}

Needs CMake {spec['sdk']['cmake_minimum']} or later, Python 3, the Arm GNU Toolchain (arm-none-eabi,
{binding['toolchain']['recommended']} recommended) and Pico SDK {binding['sdk']['version']} with its `lib/tinyusb` submodule.

```
cd pico
cmake -S . -B build -DPICO_SDK_PATH=/path/to/pico-sdk
cmake --build build
```

This makes `build/mango_firmware.elf`. Mango never flashes a board.

## Use it

Over USB serial: `s` starts the program, `c` cancels, `r` resets after a stop, `f` stops with a fault.
The board prints each transition. A tick that starts late stops every motor with an overrun fault.
""")
    parts.append("""
## Files

- `src/mango_controller.c` and `.h`: the controller rules, portable C11. Editable.
- `src/mango_config.c` and `.h`: written from `controller.json`. Regenerate rather than edit.
- `host/`: the scenario replayer.""" + (" `pico/`: board support and its CMake project." if binding else "") + """
- `firmware.json`: digests of every file. `mango firmware --verify FOLDER` reports any change.
""")
    return "".join(parts)


def generate(contract, binding, model=None):
    """Every generated file as {relative path: text}, including firmware.json. Pure.

    Without a board binding the folder holds the portable controller and its host check only. With a
    resolved motor model (plant.json) the host check also replays each closed-loop case's readings.
    """
    config = control.load(contract)
    for move in config.program:
        _require(move.ticks < LIMIT and all(abs(c) < LIMIT for c in move.counts),
                 "A move is too long for the board's 32-bit counters.")
    _require(sum(m.ticks for m in config.program) < LIMIT
             and all(sum(abs(m.counts[i]) for m in config.program) < LIMIT for i in range(len(config.actuators))),
             "The program is too long for the board's 32-bit counters.")
    text = control.dumps(contract)
    sha = _sha(text)
    header, source = _config_files(contract, config, sha)
    scenarios = control_replay.scenarios(config)
    recorded = {f"plant-{case.name}": recorded_text(case, result.readings)
                for case, result in closed_loop(contract, model)}
    files = {
        "controller.json": text,
        "src/mango_config.h": header,
        "src/mango_config.c": source,
        "host/Makefile": (TEMPLATES / "Makefile.in").read_text(encoding="utf-8")
        .replace("@CANDIDATE@", config.candidate).replace("@CFLAGS@", " ".join(HOST_FLAGS)),
        "README.md": _readme(contract, config, binding, scenarios, recorded),
    }
    if recorded:
        files["plant.json"] = plant.dumps(model)
        files.update({f"host/scenarios/{name}.txt": text for name, text in recorded.items()})
    copied = COPIED
    if binding:
        files["pico/mango_board.h"] = _board_header(binding, config)
        files["pico/CMakeLists.txt"] = _cmake(binding, config)
    else:
        copied = {path: name for path, name in COPIED.items() if not path.startswith("pico/")}
    files.update({path: (TEMPLATES / name).read_text(encoding="utf-8") for path, name in copied.items()})
    files.update({f"host/scenarios/{s.name}.txt": scenario_text(s) for s in scenarios})
    record = {
        "format_version": FORMAT,
        "generator": _generator(),
        "candidate": config.candidate,
        "contract_sha256": sha,
        "target": binding,
        "host": {"standard": "C11", "flags": list(HOST_FLAGS)},
        "scenarios": [s.name for s in scenarios],
        "closed_loop": {"plant_sha256": _sha(files["plant.json"]), "scenarios": list(recorded)} if recorded else None,
        "files": {path: _sha(files[path]) for path in sorted(files)},
    }
    files["firmware.json"] = json.dumps(record, indent=2, sort_keys=True) + "\n"
    return dict(sorted(files.items()))


def _cmake(binding, config):
    spec = TARGETS[binding["id"]]
    text = (TEMPLATES / "CMakeLists.txt.in").read_text(encoding="utf-8")
    for key, value in {"CANDIDATE": config.candidate, "CMAKE_MINIMUM": spec["sdk"]["cmake_minimum"],
                       "SDK_VERSION": spec["sdk"]["version"], "PLATFORM": spec["sdk"]["platform"],
                       "BOARD": spec["sdk"]["board"]}.items():
        text = text.replace(f"@{key}@", value)
    _require(not re.search(r"@[A-Z_]+@", text), "The CMake template has an unfilled field")
    return text


# ---- Saved folders ---------------------------------------------------------------------------------


def _listing(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() or p.is_symlink())


def _disposable(path):
    return any(path == d or (d.endswith("/") and path.startswith(d)) for d in DISPOSABLE)


def verify(folder):
    """Compare a saved folder with its records.

    Returns findings: changed, missing, extra (not from Mango), built (the README's own build
    products) and problems.
    """
    folder = Path(folder)
    findings = {"changed": [], "missing": [], "extra": [], "built": [], "problems": []}
    try:
        record = json.loads((folder / "firmware.json").read_text(encoding="utf-8"))
        files = dict(record["files"])
    except (OSError, ValueError, KeyError, TypeError):
        findings["problems"].append("firmware.json is missing or unreadable, so this is not a Mango firmware folder.")
        return findings
    listed = dict(files)
    build = folder / "build" / "build.json"
    if build.exists():
        try:
            evidence = json.loads(build.read_text(encoding="utf-8"))
            listed.update(evidence["files"])
            if evidence["firmware_sha256"] != _sha((folder / "firmware.json").read_bytes()):
                findings["problems"].append("build/build.json describes a different firmware.json.")
        except (OSError, ValueError, KeyError, TypeError):
            findings["problems"].append("build/build.json is unreadable.")
        listed["build/build.json"] = None
    for path, digest in listed.items():
        target = folder / path
        if not target.is_file():
            findings["missing"].append(path)
        elif digest is not None and _sha(target.read_bytes()) != digest:
            findings["changed"].append(path)
    unlisted = [p for p in _listing(folder) if p not in listed and p != "firmware.json"]
    findings["built"] = [p for p in unlisted if _disposable(p)]
    findings["extra"] = [p for p in unlisted if not _disposable(p)]
    return findings


def check_destination(out):
    """Refuse a folder holding anything Mango would lose or did not write. Called again by save."""
    out = Path(out).absolute()
    if not out.exists():
        return
    _require(out.is_dir() and not out.is_symlink(), f"{out} is not a folder.")
    if not any(out.iterdir()):
        return
    _require((out / "firmware.json").is_file(), f"{out} already has files that are not Mango firmware. "
             "Choose a new folder.")
    findings = verify(out)
    _require(not findings["problems"], f"{out} cannot be replaced: {' '.join(findings['problems'])}")
    _require(not findings["changed"],
             f"{out} has edits Mango would overwrite: {', '.join(findings['changed'])}. Save them elsewhere or "
             "choose a new folder.")
    extra = findings["extra"]
    _require(not extra, f"{out} has files Mango did not write: {', '.join(extra[:5])}. Move them or choose a new folder.")


def save(out, files, build_files=None):
    """Write the folder in one step. On any failure or interrupt the previous folder stays as it was."""
    out = Path(out).absolute()
    check_destination(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{out.name}.", suffix=".partial", dir=out.parent))
    old = None
    try:
        for path, data in {**files, **(build_files or {})}.items():
            target = stage / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(data, bytes):
                target.write_bytes(data)
            else:
                target.write_text(data, encoding="utf-8", newline="\n")
        if out.exists():
            old = out.with_name(stage.name.replace(".partial", ".previous"))
            os.rename(out, old)
        try:
            os.rename(stage, out)
        except BaseException:
            if old is not None:
                os.rename(old, out)
                old = None
            raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)
    return out
