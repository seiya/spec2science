#!/usr/bin/env python3
"""Build, compare and time one source against the certified source it is to replace, inside a
package `tools/tune.py` wrote (issue #926, `docs/TUNING_WORKFLOW.md`).

  python3 run.py test     # compare the source under change with the certified one
  python3 run.py bench    # time both, alternating

The one module both sides run: `tools/tune.py export` copies it into the package as `run.py`,
where an external tuner runs it with no other part of the framework, and `tools/tune.py check`
calls it on a package of its own, which the tuner never saw. It reads the package's
`package.json` and nothing else decides what it does:

- `test` builds the certified source and the one in `src/` with the host's control file, the
  second also with the compiler's bounds checks when the target has them, runs each on every
  case set under `sets/`, and judges the captures with the contract's own cross-target
  predicates, the certified source's captures standing as the comparand (issue #900). A case
  whose kernel says it failed disagrees. Exit 0 when every case agrees, 1 when one does not, 2
  when a source does not build or a run does not end with status 0.
- `bench` runs the two sources in turn on the one timing case, `repeats` times each, reads the
  time the harness records, and judges every pair of runs as `test` does: a source that stops
  early is not fast. Same exit statuses.

Neither passing says that the source is certified: the workflow certifies what it generates.
"""
from __future__ import annotations

import json
import multiprocessing
import os
import shutil
import statistics
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from tools import capture_store
from tools import primary_evidence as pe

MANIFEST = "package.json"
#: The placeholders of the build argv in the manifest.
OBJ, BIN = "@OBJ@", "@BIN@"
CERTIFIED, VARIANT, CHECKED = "certified", "variant", "variant_checked"
#: The timing case's set, beside the comparison's.
BENCH_SET = "bench"
#: The case sets compared at once, at most.
WORKERS = 4


class PackageError(Exception):
    """A source that does not build, or a run that does not end with status 0."""


def load(root: Path) -> dict[str, Any]:
    return json.loads((root / MANIFEST).read_text(encoding="utf-8"))


def build(root: Path, package: dict[str, Any], label: str) -> Path:
    """The binary of ``label``'s source, built from nothing in `build/<label>/`."""
    work = root / "build" / label
    shutil.rmtree(work, ignore_errors=True)
    obj, out = work / "obj", work / "bin"
    shutil.copytree(root / "src", work / "src")
    shutil.copytree(root / "deps", obj)
    out.mkdir()
    if label == CERTIFIED:
        shutil.copy2(root / "certified" / package["source"], work / "src" / package["source"])
    argv = [a.replace(OBJ, str(obj)).replace(BIN, str(out))
            for a in package["build_checked" if label == CHECKED else "build"]]
    done = subprocess.run(argv, cwd=work / "src", capture_output=True, text=True, check=False)
    binary = out / package["exe"]
    if done.returncode or not binary.is_file():
        raise PackageError(f"{label}: the build failed\n{(done.stdout + done.stderr)[-4000:]}")
    return binary


def run(root: Path, package: dict[str, Any], label: str, binary: Path, set_id: str) -> Path:
    """Run ``binary`` on the cases of ``set_id``; the run directory, fresh."""
    out = root / "build" / label / "runs" / set_id
    shutil.rmtree(out, ignore_errors=True)
    for parts in capture_store.run_dirs(package["output_format"]):
        out.joinpath(*parts).mkdir(parents=True)
    argv = [str(binary), "--cases", str(root / "sets" / set_id / pe.CASES_ARGUMENT_BASENAME),
            *package["sets"][set_id]]
    done = subprocess.run(argv, cwd=out, env={**os.environ, **package["env"][set_id]},
                          capture_output=True, text=True, errors="replace", check=False)
    if done.returncode:
        raise PackageError(f"{label}: the run on set {set_id} ended with status "
                           f"{done.returncode}\n{(done.stdout + done.stderr)[-4000:]}")
    return out


def unfinished(package: dict[str, Any], set_id: str, out: Path) -> dict[str, str]:
    """{case of a set whose kernel did not finish it: why}: a kernel that refuses a case ends with
    status 0 and leaves its result false (`run_configuration._kernel_outcome`)."""
    store = capture_store.store(package["output_format"])
    bad = {}
    for case in package["sets"][set_id]:
        try:
            doc = store.read_record(capture_store.snapshot_dir(out), capture_store.FINAL, case)
        except capture_store.CaptureError as exc:
            bad[case] = f"no readable final capture ({exc})"
            continue
        false = [name for name in package["results"][case] if doc.get(name) != 1]
        if false:
            bad[case] = f"{', '.join(false)} not true in the final capture"
    return bad


def disagreements(root: Path, package: dict[str, Any], set_id: str, reference: Path,
                  variant: Path) -> tuple[dict[str, str], float]:
    """({case: why it disagrees}, the largest value a predicate took) over a set's cases; of the
    cases one predicate fails, the first alone is named. The certified kernel finished every case
    (`tools/tune.py` refuses to write a package otherwise)."""
    ir = json.loads((root / "sets" / set_id / "ir.json").read_text(encoding="utf-8"))
    fmt = package["output_format"]
    comparand = pe.ComparandEvidence(target_id=CERTIFIED, pipeline_ref="", run_id="",
                                     run_dir=reference, output_format=fmt)
    records = pe.evaluate_primary_predicates(
        ir, variant, output_format=fmt, comparands=[comparand], cross_target_only=True)
    bad = unfinished(package, set_id, variant)
    worst = 0.0
    for record in records:   # a predicate stops at its first failing case
        for entry in record["evaluated"]:
            value = entry.get("value")
            if isinstance(value, (int, float)):
                worst = max(worst, value)
            if not entry["satisfied"]:
                bad.setdefault(entry["case"], f"{record['expr']}: "
                               f"{entry.get('error') or entry.get('reason') or value}")
    return bad, worst


def test(root: Path) -> dict[str, Any]:
    """The comparison over every set but the timing one (module docstring)."""
    package = load(root)
    sets = [s for s in package["sets"] if s != BENCH_SET]
    labels = [VARIANT] + ([CHECKED] if package["build_checked"] else [])
    binaries = {label: build(root, package, label) for label in (CERTIFIED, *labels)}
    result: dict[str, Any] = {"cases": sum(len(package["sets"][s]) for s in sets),
                              "disagree": {}, "largest": 0.0}
    for bad, worst in over_sets(_compare_set, sets, root, package, binaries):
        result["disagree"].update(bad)
        result["largest"] = max(result["largest"], worst)
    return result


def _compare_set(set_id: str, root: Path, package: dict[str, Any], binaries: dict[str, Path]
                 ) -> tuple[dict[str, str], float]:
    """One set's runs and judgments: ({"<binary> <set> <case>": why}, the largest value)."""
    outs = {label: run(root, package, label, binary, set_id)
            for label, binary in binaries.items()}
    reference = outs.pop(CERTIFIED)
    found: dict[str, str] = {}
    largest = 0.0
    for label, out in outs.items():
        bad, worst = disagreements(root, package, set_id, reference, out)
        found.update({f"{label} {set_id} {case}": why for case, why in bad.items()})
        largest = max(largest, worst)
    for out in (reference, *outs.values()):
        shutil.rmtree(out)
    return found, largest


def over_sets(work: Callable[..., Any], sets: list[str], *args: Any) -> list[Any]:
    """``work(set, *args)`` for every set, `WORKERS` at a time where the machine has the cores
    (a run has its own threads): the sets share nothing, and nothing is timed here."""
    workers = max(1, min(WORKERS, len(os.sched_getaffinity(0)) // WORKERS))
    with ProcessPoolExecutor(workers, multiprocessing.get_context("spawn")) as pool:
        return [f.result() for f in [pool.submit(work, s, *args) for s in sets]]


def bench(root: Path) -> dict[str, Any]:
    """The timing (module docstring): each source's times in seconds, in the order run."""
    package = load(root)
    binaries = {label: build(root, package, label) for label in (CERTIFIED, VARIANT)}
    times: dict[str, list[float]] = {CERTIFIED: [], VARIANT: []}
    found: dict[str, str] = {}
    largest = 0.0
    load_before = os.getloadavg()[0]
    for _ in range(package["repeats"]):
        runs = {}
        for label, binary in binaries.items():
            out = runs[label] = run(root, package, label, binary, BENCH_SET)
            try:
                perf = json.loads((out / "perf.json").read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:   # the program ended before the driver did
                raise PackageError(f"{label}: the timed run left no time: {exc}") from None
            times[label].append(float(perf["walltime_sec"]))
        bad, worst = disagreements(root, package, BENCH_SET, runs[CERTIFIED], runs[VARIANT])
        found.update(bad)
        largest = max(largest, worst)
    median = {label: statistics.median(t) for label, t in times.items()}
    return {"seconds": times, "median": median,
            "speedup": None if found else median[CERTIFIED] / median[VARIANT],
            "load_average": [load_before, os.getloadavg()[0]],
            "disagree": found, "largest": largest}


def main(argv: list[str]) -> int:
    if argv not in (["test"], ["bench"]):
        print("usage: python3 run.py test|bench", file=sys.stderr)
        return 2
    root = Path(__file__).resolve().parent
    try:
        result = test(root) if argv == ["test"] else bench(root)
    except PackageError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 1 if result["disagree"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
