"""Compile generated firmware in a scratch folder and check it against the virtual controller.

Host build: the system C compiler builds the scenario replayer with warnings as errors. Each
standard scenario's trace must equal the virtual controller's trace byte for byte.
Pico build: CMake, the Arm GNU Toolchain and the pinned Pico SDK make an ELF. Mango checks
every dependency first and says what is missing and how to get it. The build never fetches
anything: it skips picotool, so it makes no UF2.

Builds run in a temporary folder that is removed afterwards, so an interrupted build changes
nothing. Records keep tool versions and digests but no absolute paths. Nothing here flashes or
opens a device.
"""

import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from . import control, control_replay, firmware

FORMAT = 1
COMPILE_SECONDS = 120
REPLAY_SECONDS = 60
CONFIGURE_SECONDS = 600
BUILD_SECONDS = 900


class BuildError(RuntimeError):
    """A build could not run or did not pass. `details` holds diagnostics for the record."""

    def __init__(self, message, details=""):
        super().__init__(message)
        self.details = details


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _scrub(text, places):
    """Diagnostics without machine paths: each known folder becomes a short label."""
    for path, label in sorted(places.items(), key=lambda item: -len(item[0])):
        if path:
            text = text.replace(path, label)
    return text


def _run(command, *, cwd, seconds, env=None, stdin=None):
    try:
        return subprocess.run(command, cwd=cwd, env=env, input=stdin, capture_output=True, text=True,
                              timeout=seconds)
    except subprocess.TimeoutExpired:
        raise BuildError(f"{Path(command[0]).name} took longer than {seconds} s and was stopped.") from None
    except OSError as exc:
        raise BuildError(f"Could not run {command[0]}: {exc.strerror or exc}.") from None


def image_digest(elf):
    """SHA-256 over the ELF's loadable segments, by load address: the bytes a board receives.

    Debug information is left out. It varies with the build folder, while the loaded image does not.
    Returns (digest, bytes) or None for a file that is not a little-endian 32-bit ELF.
    """
    if elf[:6] != b"\x7fELF\x01\x01":
        return None
    phoff, = struct.unpack_from("<I", elf, 28)
    size, count = struct.unpack_from("<HH", elf, 42)
    segments = []
    for k in range(count):
        kind, offset, _, address, length = struct.unpack_from("<IIIII", elf, phoff + k * size)
        if kind == 1 and length:  # PT_LOAD with file contents
            segments.append((address, elf[offset:offset + length]))
    digest = hashlib.sha256()
    for address, data in sorted(segments):
        digest.update(struct.pack("<II", address, len(data)) + data)
    return digest.hexdigest(), sum(len(data) for _, data in segments)


def _first_line(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (result.stdout or result.stderr).strip().splitlines()
    return lines[0].strip() if result.returncode == 0 and lines else None


def _write(root, files):
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")


# ---- Toolchain discovery ---------------------------------------------------------------------------


def host_compiler(env=None):
    """The C compiler for this computer: $CC, then cc, clang or gcc. Returns (command, version) or None."""
    env = os.environ if env is None else env
    choices = [shlex.split(env["CC"])] if env.get("CC") else [["cc"], ["clang"], ["gcc"]]
    for command in choices:
        found = shutil.which(command[0], path=env.get("PATH"))
        if found:
            return [found, *command[1:]], _first_line([found, *command[1:], "--version"]) or "unknown version"
    return None


def _sdk_version(root):
    try:
        text = (root / "pico_sdk_version.cmake").read_text(encoding="utf-8")
    except OSError:
        return None
    parts = [re.search(rf"set\(PICO_SDK_VERSION_{name}\s+(\d+)\)", text) for name in ("MAJOR", "MINOR", "REVISION")]
    return ".".join(p.group(1) for p in parts) if all(parts) else None


def pico_tools(env=None):
    """What a Pico build needs, found or not. Returns (tools, problems in plain words)."""
    env = os.environ if env is None else env
    spec = firmware.TARGETS["pico"]
    want = spec["sdk"]["version"]
    path = env.get("PATH")
    tools, problems = {}, []

    cmake = shutil.which("cmake", path=path)
    line = _first_line([cmake, "--version"]) if cmake else None
    found = re.search(r"(\d+)\.(\d+)", line or "")
    minimum = tuple(int(v) for v in spec["sdk"]["cmake_minimum"].split("."))
    if not found:
        problems.append(f"CMake {spec['sdk']['cmake_minimum']} or later: install it from cmake.org or with "
                        "`brew install cmake` or `sudo apt install cmake`.")
    elif tuple(int(v) for v in found.groups()) < minimum:
        problems.append(f"CMake {spec['sdk']['cmake_minimum']} or later: this computer has {line}.")
    tools["cmake"] = {"command": cmake, "version": line}

    generator = "Ninja" if shutil.which("ninja", path=path) else "Unix Makefiles" if shutil.which(
        "make", path=path) else None
    if generator is None:
        problems.append("A build tool: install Ninja or make.")
    tools["generator"] = generator

    root = env.get("PICO_TOOLCHAIN_PATH")
    gcc = None
    if root and Path(root, "bin", "arm-none-eabi-gcc").exists():
        gcc = str(Path(root, "bin", "arm-none-eabi-gcc"))
    elif shutil.which("arm-none-eabi-gcc", path=path):
        gcc = shutil.which("arm-none-eabi-gcc", path=path)
    version = _first_line([gcc, "-dumpversion"]) if gcc else None
    if not gcc:
        problems.append(f"The Arm GNU Toolchain for arm-none-eabi ({spec['toolchain']['recommended']} recommended): "
                        f"unpack it from {spec['toolchain']['url']} and add its bin folder to PATH, or set "
                        "PICO_TOOLCHAIN_PATH to the folder that holds bin.")
    else:
        libc = _first_line([gcc, "-print-file-name=libc.a"])
        if not libc or libc == "libc.a":
            problems.append(f"{gcc} has no C library (newlib). {spec['toolchain']['needs']}")
        if version and int(version.split(".")[0]) < spec["toolchain"]["minimum_gcc"]:
            problems.append(f"arm-none-eabi-gcc {spec['toolchain']['minimum_gcc']} or later: found {version}.")
    tools["gcc"] = {"command": gcc, "version": version}

    sdk = env.get("PICO_SDK_PATH")
    sdk_version = _sdk_version(Path(sdk)) if sdk else None
    if not sdk:
        problems.append(f"Pico SDK {want}: run `git clone --branch {want} --depth 1 "
                        "https://github.com/raspberrypi/pico-sdk`, then `git submodule update --init --depth 1 "
                        "lib/tinyusb` inside it, and set PICO_SDK_PATH to that folder.")
    elif not Path(sdk, "pico_sdk_init.cmake").is_file():
        problems.append("PICO_SDK_PATH does not hold a Pico SDK (no pico_sdk_init.cmake).")
    elif sdk_version != want:
        problems.append(f"Pico SDK {want}: PICO_SDK_PATH holds {sdk_version or 'an unknown version'}.")
    elif not Path(sdk, "lib", "tinyusb", "src", "tusb.h").is_file():
        problems.append("The SDK's USB library: run `git submodule update --init --depth 1 lib/tinyusb` in the "
                        "Pico SDK folder.")
    tools["sdk"] = {"path": sdk, "version": sdk_version}
    return tools, problems


# ---- Builds ----------------------------------------------------------------------------------------


def host(files, work):
    """Compile the replayer and replay every standard scenario. Returns (record, traces)."""
    found = host_compiler()
    if found is None:
        raise BuildError("Mango checks firmware by compiling it for this computer first, and found no C compiler. "
                         "On macOS run `xcode-select --install`. On Debian or Ubuntu run "
                         "`sudo apt install build-essential`. Or set CC to a C11 compiler.")
    command, version = found
    root = work / "host-build"
    _write(root, files)
    sources = ["src/mango_controller.c", "src/mango_config.c", "host/harness.c"]
    flags = [*firmware.HOST_FLAGS, "-Isrc"]
    result = _run([*command, *flags, "-o", "mango-host", *sources], cwd=root, seconds=COMPILE_SECONDS)
    diagnostics = _scrub(result.stderr, {str(root): "<build>", str(Path.home()): "~"})
    record = {
        "compiler": {"name": Path(command[0]).name, "version": version},
        "command": [Path(command[0]).name, *command[1:], *flags, "-o", "mango-host", *sources],
        "diagnostics": diagnostics,
    }
    if result.returncode:
        raise BuildError("The generated firmware did not compile for this computer.", diagnostics)

    contract = json.loads(files["controller.json"])
    config = control.load(contract)
    # The closed-loop runs are recomputed from plant.json: the compiled controller, given the readings
    # the motor model delivered, must answer exactly as the virtual controller did inside that loop.
    model = json.loads(files["plant.json"]) if "plant.json" in files else None
    expected = [(s.name, control_replay.run(config, s)) for s in control_replay.scenarios(config)]
    expected += [(f"plant-{case.name}", result.trace) for case, result in firmware.closed_loop(contract, model)]
    traces, scenarios = {}, []
    for scenario, wanted in expected:
        run = _run([str(root / "mango-host")], cwd=root, seconds=REPLAY_SECONDS,
                   stdin=files[f"host/scenarios/{scenario}.txt"])
        difference = None if run.returncode == 0 else {"tick": None, "field": "exit",
                                                       "expected": 0, "actual": run.returncode}
        difference = difference or control_replay.diverge(wanted, run.stdout)
        name = f"build/traces/{scenario}.csv"
        traces[name] = run.stdout
        scenarios.append({"name": scenario, "result": "pass" if difference is None else "fail",
                          "trace": name, "trace_sha256": _sha(run.stdout.encode()), "divergence": difference,
                          "stderr": run.stderr.strip()})
    record["scenarios"] = scenarios
    record["result"] = "pass" if all(s["result"] == "pass" for s in scenarios) else "fail"
    return record, traces


def pico(files, work, env=None):
    """Cross-compile for the Raspberry Pi Pico. Returns (record, {path: bytes})."""
    env = dict(os.environ if env is None else env)
    tools, problems = pico_tools(env)
    if problems:
        raise BuildError("Building for the Raspberry Pi Pico needs:\n" + "\n".join(f"- {p}" for p in problems))
    source = work / "pico-source"
    _write(source, files)
    out = work / "pico-build"
    gcc = Path(tools["gcc"]["command"])
    env["PICO_SDK_PATH"] = tools["sdk"]["path"]
    configure = [tools["cmake"]["command"], "-S", str(source / "pico"), "-B", str(out), "-G", tools["generator"],
                 f"-DPICO_SDK_PATH={tools['sdk']['path']}", f"-DPICO_TOOLCHAIN_PATH={gcc.parent.parent}",
                 f"-DPython3_EXECUTABLE={sys.executable}", "-DCMAKE_BUILD_TYPE=Release"]
    places = {str(work): "<build>", tools["sdk"]["path"]: "<pico-sdk>", str(gcc.parent.parent): "<toolchain>",
              str(Path.home()): "~"}
    log = []
    for step, command, seconds in (("configure", configure, CONFIGURE_SECONDS),
                                   ("build", [tools["cmake"]["command"], "--build", str(out), "--parallel"],
                                    BUILD_SECONDS)):
        result = _run(command, cwd=work, seconds=seconds, env=env)
        log.append(_scrub(result.stdout + result.stderr, places))
        if result.returncode:
            raise BuildError(f"The Pico build failed at {step}.", log[-1][-6000:])
    elf = out / "mango_firmware.elf"
    if not elf.is_file():
        raise BuildError("The Pico build finished without mango_firmware.elf.", log[-1][-6000:])
    data = elf.read_bytes()
    image = image_digest(data)
    # Flash is what the board loads. RAM counts statically allocated sections; the SDK reserves heap
    # and stacks separately. `size -B` would count both reservations and RAM code as text.
    memory, size = None, gcc.with_name("arm-none-eabi-size")
    if image and size.exists():
        sections = {}
        for row in _run([str(size), "-A", str(elf)], cwd=work, seconds=60).stdout.splitlines():
            parts = row.split()
            if len(parts) == 3 and parts[1].isdigit():
                sections[parts[0]] = int(parts[1])
        static = (".ram_vector_table", ".data", ".tdata", ".bss", ".tbss")
        memory = {"flash_bytes": image[1], "ram_bytes": sum(sections.get(name, 0) for name in static)}
    warnings = [line for line in log[-1].splitlines() if "warning:" in line]
    record = {
        "toolchain": {"name": "arm-none-eabi-gcc", "version": tools["gcc"]["version"]},
        "sdk": {"version": tools["sdk"]["version"]},
        "cmake": tools["cmake"]["version"],
        "generator": tools["generator"],
        "diagnostics": "\n".join(warnings),
        "memory": memory,
        "artifacts": {"build/pico/mango_firmware.elf": {"sha256": _sha(data), "bytes": len(data)}},
        "image": image and {"sha256": image[0], "bytes": image[1],
                            "note": "Loadable segments only. Identical wherever the same source is built."},
        "result": "pass",
    }
    return record, {"build/pico/mango_firmware.elf": data, "build/pico/build.log": "\n".join(log)}


def build(files, *, board=False):
    """Run the host check and, when asked, the board build. Returns (record, files to save under build/)."""
    with tempfile.TemporaryDirectory(prefix="mango-firmware-") as scratch:
        work = Path(scratch).resolve()  # The real path, so the build can map it out of the binary
        host_record, outputs = host(files, work)
        record = {
            "format_version": FORMAT,
            "firmware_sha256": _sha(files["firmware.json"].encode()),
            "machine": {"system": f"{platform.system()} {platform.release()} {platform.machine()}",
                        "python": platform.python_version()},
            "host": host_record,
            "pico": None,
        }
        if host_record["result"] == "pass" and board:
            try:
                pico_record, products = pico(files, work)
            except BuildError as exc:
                pico_record, products = {"result": "fail", "error": str(exc), "diagnostics": exc.details}, {}
            record["pico"] = pico_record
            outputs.update(products)
    passed = host_record["result"] == "pass" and (not board or (record["pico"] or {}).get("result") == "pass")
    record["result"] = "pass" if passed else "fail"
    record["files"] = {path: _sha(data if isinstance(data, bytes) else data.encode()) for path, data in
                       sorted(outputs.items())}
    outputs["build/build.json"] = json.dumps(record, indent=2, sort_keys=True) + "\n"
    return record, outputs


def summary(contract, binding, record, model=None):
    """Plain lines for the terminal: what compiled, what matched, and what nothing here shows."""
    driver = contract["driver"]
    scheme = {"in_in": "IN/IN", "phase_enable": "PHASE/ENABLE"}[driver["control"]]
    lines = [f"Firmware  {contract['source']['candidate']}  ·  {binding['name']} ({binding['part_number']})  ·  "
             f"{driver['part_number']} {scheme}  ·  {contract['clock']['tick_us'] / 1000:g} ms clock"]
    host_record = record["host"]
    lines.append(f"  pass  Compiles for this computer with no warnings  ·  {host_record['compiler']['version']}")
    scenarios = host_record["scenarios"]
    failed = [s for s in scenarios if s["result"] != "pass"]
    if failed:
        lines.append(f"  FAIL  Differs from the virtual controller in {len(failed)} of {len(scenarios)} scenarios")
        for s in failed:
            d = s["divergence"]
            where = "its columns" if d["tick"] is None else f"tick {d['tick']} {d['field']}"
            lines.append(f"        {s['name']}: {where}, expected {d['expected']!r}, got {d['actual']!r}")
    else:
        loop = sum(s["name"].startswith("plant-") for s in scenarios)
        extra = f", {loop} of them replaying the motor model's encoder readings" if loop else ""
        lines.append(f"  pass  Matches the virtual controller in all {len(scenarios)} scenarios, byte for byte{extra}")
    if model and model.get("status") != "resolved":
        lines.append(f"  --    No motor-model replays. {model['reason']}")
    board = record["pico"]
    if board and board["result"] != "pass":
        lines.append(f"  FAIL  Not built for the {binding['name']}")
        lines.extend(f"        {line}" for line in board["error"].splitlines())
        lines.extend(f"        {line}" for line in board["diagnostics"].strip().splitlines()[-30:])
    elif board:
        memory = board["memory"]
        size = (f"  ·  {memory['flash_bytes'] / 1024:.1f} KB flash, {memory['ram_bytes'] / 1024:.1f} KB static RAM"
                if memory else "")
        lines.append(f"  pass  Compiles for the {binding['name']}  ·  Pico SDK {board['sdk']['version']}  ·  "
                     f"arm-none-eabi-gcc {board['toolchain']['version']}{size}")
    else:
        lines.append(f"  --    Not built for the {binding['name']}. Add --pico to cross-compile it.")
    lines.append("Nothing has run on a board. Rotation sense, encoder phase, loads and real timing are unverified.")
    return lines
