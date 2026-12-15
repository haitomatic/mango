"""Run the test suite in parallel worker processes.

    python tools/parallel_tests.py                      Every test, one worker per CPU
    python tools/parallel_tests.py -j 2                 Two workers
    python tools/parallel_tests.py test_mango test_cli.CLITests.test_list
    python tools/parallel_tests.py --durations 5        Also list the five slowest units
    python tools/parallel_tests.py -s other/tests       Discover somewhere else

It runs the same tests as `python -m unittest discover -s tests` and fails in the same cases.
Most of the suite's time goes into CAD builds, and every build starts processes that import
the CAD kernel. Those builds are independent, so they run side by side.

Each test is a separate unit of work, except tests that share a fixture. A class with its own
setUpClass or a module with setUpModule runs whole in one worker, so its fixture is built
once. Workers persist for the run and import each test module once. Anything a unit prints,
including warnings, is collected and shown under the unit's name after the progress line.
"""

import argparse
import contextlib
import os
import sys
import time
import unittest
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from io import StringIO
from multiprocessing import get_context
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
LINE = "-" * 70


def cpus():
    if hasattr(os, "process_cpu_count"):  # 3.13: respects affinity and -X cpu_count
        return os.process_cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def shares_fixture(cls):
    """True when the class sets up something for all of its tests."""
    for name in ("setUpClass", "tearDownClass"):
        default = unittest.TestCase.__dict__[name].__func__
        if getattr(cls, name).__func__ is not default:
            return True
    return False


def plan(suite):
    """Group test IDs into units. Return the units and any tests that failed to load."""
    units, broken = {}, []
    for test in flatten(suite):
        cls = type(test)
        if cls.__module__ == "unittest.loader":  # An import or load error found by discovery
            broken.append(test)
            continue
        module = sys.modules.get(cls.__module__)
        if module and (hasattr(module, "setUpModule") or hasattr(module, "tearDownModule")):
            key = cls.__module__
        elif shares_fixture(cls):
            key = f"{cls.__module__}.{cls.__qualname__}"
        else:
            key = test.id()
        units.setdefault(key, []).append(test.id())
    # Shared fixtures are the largest units. Start them first so they do not finish last.
    return sorted(units.items(), key=lambda item: -len(item[1])), broken


def prepare(start):
    # Running this file puts tools/ on sys.path. Both discovery and fresh workers
    # need its parent for package imports, just like unittest from the checkout.
    for path in (str(ROOT), str(start)):
        if path not in sys.path:
            sys.path.insert(0, path)


def describe(test):
    return test.id() if hasattr(test, "id") else str(test)


def summarize(result, seconds, output=""):
    return {
        "output": output,
        "run": result.testsRun,
        "failures": [(describe(t), text) for t, text in result.failures],
        "errors": [(describe(t), text) for t, text in result.errors],
        "skipped": len(result.skipped),
        "expected": len(result.expectedFailures),
        "unexpected": [describe(t) for t in result.unexpectedSuccesses],
        "seconds": seconds,
    }


def run(names):
    """Run one unit in a worker and return a picklable summary."""
    start, output = time.perf_counter(), StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        result = unittest.TextTestRunner(stream=StringIO(), verbosity=0).run(suite)
    return summarize(result, time.perf_counter() - start, output.getvalue())


def tolerate_console():
    """Print a placeholder for characters the console cannot show, such as on a cp1252 console."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def main(argv=None):
    tolerate_console()  # A report must never crash while printing a failure
    parser = argparse.ArgumentParser(description="Run the test suite in parallel worker processes.")
    parser.add_argument("names", nargs="*", help="test modules, classes or methods (default: discover all)")
    parser.add_argument("-s", "--start", type=Path, default=TESTS, help="test folder (default: tests)")
    parser.add_argument("-j", "--jobs", type=int, default=cpus(), help="worker processes (default: CPUs)")
    parser.add_argument("--durations", type=int, default=0, metavar="N", help="list the N slowest units")
    args = parser.parse_args(argv)

    start = time.perf_counter()
    start_dir = args.start.resolve()
    prepare(start_dir)
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromNames(args.names) if args.names else loader.discover(str(start_dir))
    units, broken = plan(suite)
    jobs = max(1, min(args.jobs, len(units)))
    count = sum(len(names) for _, names in units) + len(broken)
    print(f"{count} tests in {len(units)} units on {jobs} workers", flush=True)

    reports = [(f"load {describe(t)}", run_broken(t)) for t in broken]
    print("E" * len(broken), end="", flush=True)
    executor = ProcessPoolExecutor(
        jobs, mp_context=get_context("spawn"), initializer=prepare, initargs=(start_dir,)
    )
    try:
        pending = {executor.submit(run, names): key for key, names in units}
        for future in as_completed(pending):
            key = pending[future]
            try:
                report = future.result()
            except (BrokenProcessPool, Exception) as exc:  # A worker died or a unit would not load
                report = crashed(key, exc)
            reports.append((key, report))
            mark = "F" if report["failures"] or report["errors"] or report["unexpected"] else "."
            print(mark * max(1, report["run"]), end="", flush=True)
    except KeyboardInterrupt:
        executor.shutdown(wait=False, cancel_futures=True)
        print("\nInterrupted", file=sys.stderr)
        return 130
    executor.shutdown()
    print()
    return report_all(reports, time.perf_counter() - start, jobs, args.durations)


def run_broken(test):
    result = unittest.TestResult()
    test(result)
    return summarize(result, 0.0)


def crashed(key, exc):
    error = (key, f"The worker running this unit stopped: {exc!r}\n")
    report = summarize(unittest.TestResult(), 0.0)
    report["errors"] = [error]
    return report


def report_all(reports, seconds, jobs, durations):
    failures = [item for _, r in reports for item in r["failures"]]
    errors = [item for _, r in reports for item in r["errors"]]
    unexpected = [name for _, r in reports for name in r["unexpected"]]
    for key, r in reports:
        if r["output"].strip():
            print(f"{'=' * 70}\nOUTPUT: {key}\n{LINE}\n{r['output'].rstrip()}\n")
    for label, items in (("ERROR", errors), ("FAIL", failures)):
        for name, text in items:
            print(f"{'=' * 70}\n{label}: {name}\n{LINE}\n{text}")
    for name in unexpected:
        print(f"UNEXPECTED SUCCESS: {name}")
    if durations:
        print(f"\nSlowest units\n{LINE}")
        for key, r in sorted(reports, key=lambda item: -item[1]["seconds"])[:durations]:
            print(f"{r['seconds']:7.2f}s  {key}")
    total = sum(r["run"] for _, r in reports)
    print(f"{LINE}\nRan {total} tests in {seconds:.1f}s on {jobs} workers\n")
    counts = {
        "failures": len(failures),
        "errors": len(errors),
        "skipped": sum(r["skipped"] for _, r in reports),
        "expected failures": sum(r["expected"] for _, r in reports),
        "unexpected successes": len(unexpected),
    }
    detail = ", ".join(f"{k}={v}" for k, v in counts.items() if v)
    if failures or errors or unexpected:
        print(f"FAILED ({detail})")
        return 1
    if not total:
        print("NO TESTS RAN")
        return 5
    print(f"OK ({detail})" if detail else "OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
