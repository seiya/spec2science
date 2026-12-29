#!/usr/bin/env python3
"""The host's two steps of `Tune` around an external tuner (issue #926,
`docs/TUNING_WORKFLOW.md`). Operator-only: the workflow never invokes it and no leaf runs.

  python3 tools/tune.py export <spec_ref> --target <target_id> --config <file> --out <dir>
  python3 tools/tune.py check  <spec_ref> --target <target_id> --config <file>
      --variant <source file> [--seed <N>]

`export` writes, for one certified node on one target, what a tuner needs and nothing else of the
framework: `<out>/requirement_definition.md` and `<out>/BaseCode/` — the certified source (in
`src/`, the one file to change, and in `certified/`), the closure's certified sources (`deps/`),
the host's driver and control file as Build wrote them, the case files (`sets/`), and `run.py`
(`tools/tune_package.py`) with the modules it imports. `python3 run.py test` compares the source
under change with the certified one, `python3 run.py bench` times both.

`check` judges a source the tuner returned. It reads that one file and nothing else of the
tuner's: it writes a package of its own, with inputs and extents that are not in the exported
one, puts the source in it, and runs the same `test` and `bench`. The record and the source are
written to `<pipeline_ref>/tune/<trial_id>/`. The record also holds what `Generate.gate`'s static
half reports on the source (`gate_findings`): a tuned form the gate refuses cannot be regenerated,
and is cheaper to learn of here. It decides nothing.

The cases (issue #900): each compared case of the IR (`oracle.compared_cases`), one per physical
setting, at `EXTENT_SETS` consecutive extents per direction, so that every remainder by every
factor up to that number occurs whatever block size the source uses. Within a set, which is one
process, the cases go in pairs of the same extents, and the extents change from pair to pair: a
work array kept between calls meets another size, and one filled once per size meets other
inputs. The first set runs the contract's own inputs, which hold the exact zeros and the branch
points; the others draw the inputs the configuration names. The sets take the target's
execution shapes (its thread counts) in turn; the timing case takes the certified one.
`check` runs the exported package's extents as well as its own, which are larger: a grid smaller
than one block is among the first alone.

The configuration (YAML), written by a person per node and target::

    compare:
      extents: [grid.nx, grid.ny]              # dotted paths under a case's `inputs`
      set: {time.t_end: 0.02}                  # optional: the same value in every case
      vary: {initial.shift_x_fraction: [0.0, 1.0]}   # optional: drawn uniformly per case
    bench:
      base_case: <case_id of a compared case>
      inputs: {grid.nx: 250, grid.ny: 253}     # optional
      repeats: 5

A path that a case does not hold is left out of that case; one that no case holds is refused, as is
a configuration under which the certified kernel itself refuses a case: such a case compares
nothing.

Local site only, one process (no launcher), and no external library in the closure. A variant runs
as this user, unconfined. Exit status: 0 done (`check`: every case agrees), 1 a case disagrees,
2 refused, or the source does not build or run.
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import json
import random
import secrets
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml

from tools import primary_evidence as pe
from tools import run_configuration as rc
from tools import tune_package as tp
from tools import yaml_cache

#: Consecutive extents per direction, one case set each.
EXTENT_SETS = 32
#: The first extent of the exported package's sets, and the range `check` draws the first of its
#: own from: no extent of one is in the other.
PUBLIC_START = 8
PRIVATE_START = (40, 56)
#: What a package carries of the framework: the modules `run.py` imports.
PACKAGE_MODULES = ("tools/capture_store.py", "tools/primary_evidence.py",
                   "tools/verdict_evaluator.py", "tools/yaml_cache.py",
                   "tools/backends/__init__.py", "tools/backends/registry.py",
                   "tools/backends/output_format")
RECORD = "tune_meta.json"
FRAMEWORK = Path(__file__).resolve().parent.parent

Refused = rc.ConfigurationRefused


def read_config(path: Path) -> dict[str, Any]:
    """The configuration file; refuses another shape."""
    try:
        doc = yaml_cache.safe_load(path.read_text(encoding="utf-8"))
        compare, bench = doc["compare"], doc["bench"]
        if not (set(doc) == {"compare", "bench"}
                and set(compare) <= {"extents", "set", "vary"} and compare["extents"]
                and set(bench) <= {"base_case", "inputs", "repeats"}
                and bench["base_case"] and rc._is_int(bench["repeats"])
                and bench["repeats"] >= 1):
            raise ValueError("unknown or empty key")
        return {"extents": list(compare["extents"]), "set": dict(compare.get("set") or {}),
                "vary": {k: (float(lo), float(hi))
                         for k, (lo, hi) in (compare.get("vary") or {}).items()},
                "base_case": bench["base_case"], "inputs": dict(bench.get("inputs") or {}),
                "repeats": bench["repeats"]}
    except (OSError, UnicodeError, yaml.YAMLError, KeyError, TypeError, ValueError,
            AttributeError) as exc:
        raise Refused(f"--config {path}: not the shape tools/tune.py states "
                      f"({type(exc).__name__}: {exc})") from None


def _held(case: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    return {p: v for p, v in values.items() if rc._leaf(case.get("inputs"), p) is not None}


def _with(case: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """`run_configuration.apply_overrides`, but for one refusal of it: a contract writes a real
    input's whole value as an integer (`f0: 0`), and a real given for one is written."""
    case = copy.deepcopy(case)
    for path in (p for p, value in _held(case, values).items() if rc._is_real(value)):
        holder, key = rc._leaf(case["inputs"], path)
        if rc._is_int(holder[key]):
            holder[key] = float(holder[key])
    return rc.apply_overrides(case, values)


def comparison_cases(ir: dict[str, Any], config: dict[str, Any]) -> list[dict[str, Any]]:
    """The compared cases, one per physical setting: two cases that the fixed inputs and the
    extents make the same, and that are judged alike, are one."""
    from tools.oracle import compared_cases
    cases = {cid: {**pe._cases_by_id(ir)[cid], "case_id": cid} for cid in compared_cases(ir)}
    predicates = pe.cross_target_predicates(ir)
    paths = [*config["extents"], *config["set"], *config["vary"]]
    absent = [p for p in paths if not any(_held(c, {p: 0}) for c in cases.values())]
    if absent:
        raise Refused(f"no compared case of the IR holds the inputs {absent}")
    chosen: dict[str, dict[str, Any]] = {}
    for cid, case in cases.items():
        case = _with(case, _held(case, config["set"]))
        same = _with(case, _held(case, dict.fromkeys(config["extents"], 1)))
        judged = sorted({json.dumps([
            p["expr"], p.get("bind"), p["op"],
            p["value"]["per_case"][cid] if isinstance(p["value"], dict) else p["value"]])
            for p in predicates if cid in pe._predicate_scope(p, "")[1]})
        chosen.setdefault(json.dumps([{**same, "case_id": ""}, judged], sort_keys=True), case)
    return list(chosen.values())


def comparison_sets(ir: dict[str, Any], config: dict[str, Any], ranges: list[list[int]],
                    rng: random.Random) -> dict[str, list[dict[str, Any]]]:
    """{set id: its cases}: `EXTENT_SETS` sets for each member of ``ranges``, the first extent per
    direction. Over those sets each case runs through the consecutive extents. Within a set the cases ``2m`` and ``2m + 1`` have the same extents, and
    the directions change at different cases, so that an even extent in one meets an odd one in
    the other."""
    base = comparison_cases(ir, config)
    paths = config["extents"]
    out: dict[str, list[dict[str, Any]]] = {}
    for starts in ranges:
        for i in range(EXTENT_SETS):
            cases = []
            for n, case in enumerate(base):
                extents = {path: start + (i + (n >> (len(paths) - k))) % EXTENT_SETS
                           for k, (path, start) in enumerate(zip(paths, starts))}
                drawn = {p: rng.uniform(*span) for p, span in config["vary"].items()} if out else {}
                cases.append(_with(case, _held(case, {**drawn, **extents})))
            out[f"s{len(out)}"] = cases
    return out


def write_set(ir: dict[str, Any], cases: list[dict[str, Any]], step: Any, where: Path
              ) -> None:
    """Write a set's case files and its IR. A node with Step rules has each case's step
    planned by the host, as a run of a person's configuration has, but not onto its experiments'
    observation times: nothing is observed here, and a comparison's runs end before them."""
    ids = {case["case_id"] for case in cases}
    ir = copy.deepcopy(ir)
    # the contract's cross-target judgments, each on the cases of its scope that are here
    ir["io_contract"]["predicates"] = [
        {**p, "target_cases": [c for c in p["target_cases"] if c in ids]}
        for p in pe.cross_target_predicates(ir) if ids & set(pe._predicate_scope(p, "")[1])]
    if step is not None:
        step = step._replace(mapped={}, observations={})
    ir["case"] = {"test_case_set": cases}
    try:
        for case in cases if step is not None else ():
            ir, _plan = rc.plan_case(ir, case["case_id"], step, None)
        payloads = pe.case_file_payloads(ir)
    except (pe.PrimaryEvidenceError, rc._PlanRefused) as exc:
        raise Refused(f"set {where.name}: the host does not evaluate it: {exc}") from None
    pe._write_case_files(payloads, where / pe.CASE_INPUTS_DIRNAME)
    (where / "ir.json").write_text(json.dumps(ir), encoding="utf-8")


def write_package(repo_root: Path, sel: rc.Selection, config: dict[str, Any], root: Path,
                  ranges: list[list[int]], rng: random.Random) -> dict[str, Any]:
    """Write a package of the selected output in ``root``; its manifest."""
    from tools import external_library as xl
    from tools.build_runtime import build_command, default_build_jobs
    from tools.checked_build import checked_flags_for, control_file_rules
    from tools.execution_sites import load_sites
    from tools.host_execution import launch_shape
    from tools.oracle import compared_cases

    profile = sel.profile
    if rc._launch(repo_root, profile).argv_prefix:
        raise Refused(f"target {profile.target_id} runs under a launcher: one process only")
    pipeline = repo_root / sel.pipeline_ref
    binary_dir = pipeline / "binary" / sel.binary_id
    meta = json.loads((binary_dir / "binary_meta.json").read_text(encoding="utf-8"))
    bundle = json.loads((pipeline / "source" / meta["source_source_id"] / "codegen_bundle.json"
                         ).read_text(encoding="utf-8"))
    if len(bundle["files"]) != 1:
        raise Refused(f"{sel.node_key}: its certified source is {len(bundle['files'])} files, "
                      "and a tuner is given one to change")
    if xl.built_library_dirs(meta):
        raise Refused(f"{sel.node_key}: its binary links an external library, which a package "
                      "does not carry")
    source = bundle["files"][0]["logical_path"]
    ir = yaml_cache.safe_load((repo_root / sel.ir_ref / "spec.ir.yaml").read_text("utf-8"))
    if config["base_case"] not in compared_cases(ir):
        raise Refused(f"bench base_case {config['base_case']!r} is not a case the contract's "
                      "cross-target predicates compare")

    shutil.copytree(binary_dir / "src", root / "src")
    (root / "certified").mkdir()
    shutil.copy2(root / "src" / source, root / "certified" / source)
    (root / "deps").mkdir()
    for bound in meta["dependency_check"]["closure_bindings"]:
        for ref in (bound["model_source_ref"], bound.get("interface_header_ref")):
            if ref:
                shutil.copy2(repo_root / ref, root / "deps" / Path(ref).name)
    for module in PACKAGE_MODULES:
        source_path, target = FRAMEWORK / module, root / module
        target.parent.mkdir(parents=True, exist_ok=True)
        if source_path.is_dir():
            shutil.copytree(source_path, target, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(source_path, target)
    # a regular package here, so that no other `tools` on the tuner's machine is found first
    (root / "tools" / "__init__.py").touch()
    shutil.copy2(FRAMEWORK / "tools" / "tune_package.py", root / "run.py")

    step = rc.step_inputs(repo_root, sel.spec_path)
    sets = comparison_sets(ir, config, ranges, rng)
    case = {**pe._cases_by_id(ir)[config["base_case"]], "case_id": config["base_case"]}
    everything = {tp.BENCH_SET: [_with(case, config["inputs"])], **sets}
    for set_id, cases in everything.items():
        write_set(ir, cases, step, root / "sets" / set_id)
    site = load_sites(repo_root).site_for(profile.target_id)
    envs = [dict(launch_shape(profile, site, shape, device_trace=False).env)
            for shape in profile.execution_shapes]

    build_system = profile.toolchain["build_system"]
    from tools.backends import registry
    execute = registry.capability_module("build_system", build_system, "build_execute")
    checked = checked_flags_for(profile)

    def command(overrides: tuple[str, ...]) -> list[str]:
        return build_command(build_system, None, default_build_jobs(), list(overrides))

    exe = sel.binary.name
    varied = [*config["extents"], *config["vary"]]
    package = {
        "node_key": sel.node_key, "target_id": profile.target_id, "source": source, "exe": exe,
        "output_format": profile.output_format,
        # the timing set is the first and takes the certified shape
        "env": {s: envs[n % len(envs)] for n, s in enumerate(everything)},
        "build": command(execute.build_overrides(tp.OBJ, tp.BIN, exe)),
        "build_checked": command(execute.checked_build_overrides(
            tp.OBJ, tp.BIN, exe, control_file_rules(profile), checked)) if checked else None,
        "repeats": config["repeats"],
        "sets": {s: [c["case_id"] for c in cases] for s, cases in everything.items()},
        "results": {c["case_id"]: rc.result_states(ir, c["case_id"])
                    for cases in everything.values() for c in cases},
        # what tells a set's run of a case from another set's
        "inputs": {s: {c["case_id"]: {p: rc._leaf(c["inputs"], p)[0][p.split(".")[-1]]
                                      for p in _held(c, dict.fromkeys(varied))}
                       for c in cases} for s, cases in everything.items()},
    }
    (root / tp.MANIFEST).write_text(json.dumps(package, indent=2) + "\n", encoding="utf-8")
    _refuse_refused_cases(package, sel.binary, root)
    return package


def _refuse_refused_cases(package: dict[str, Any], binary: Path, root: Path) -> None:
    """Run the certified binary on every set and refuse a case its kernel does not finish: two
    sources that both stop at once agree, and the comparison would report it as agreement."""
    try:
        for set_id, bad in tp.over_sets(_certified_unfinished, list(package["sets"]), root,
                                        package, binary):
            for case, why in bad.items():
                raise Refused(f"the certified source does not finish case {case} of set {set_id} "
                              f"({package['inputs'][set_id][case]}): {why}")
    except tp.PackageError as exc:
        raise Refused(f"the certified binary: {exc}") from None
    finally:
        shutil.rmtree(root / "build", ignore_errors=True)


def _certified_unfinished(set_id: str, root: Path, package: dict[str, Any], binary: Path
                          ) -> tuple[str, dict[str, str]]:
    return set_id, tp.unfinished(package, set_id,
                                 tp.run(root, package, tp.CERTIFIED, binary, set_id))


REQUIREMENT = """# Requirement Definition

## Project Information
- **Project name**: {spec_id} on {target_id}
- **Date**: {date}

## Optimization Target

### Code Source
- [x] Local files: placed in `BaseCode/`

### Target Files
- **Main file**: `BaseCode/src/{source}`. It is the only file that may change.
- **Dependencies**: every other file in `BaseCode/` is fixed: the sources in `deps/`, the driver and
  the build file in `src/`, the cases in `sets/`, the certified source in `certified/`, `run.py` and
  what it imports.

## Optimization Goals

### Performance Target
The shortest time of `python3 run.py bench` (run in `BaseCode/`), which reports the time of the
certified source, the time of the changed one and their ratio, `speedup`.

### Priority
- [x] Minimize execution time

## Overview

### Application Overview
One kernel of a weather and climate code, called by a fixed driver: once per time step, or once per
case when it has no time loop. The timing case is `{base_case}` with {inputs}, with this environment: {env}.

### Optimization Approach
Only how the computation is laid out may change: loop structure and order, which parts run in
parallel, blocking, fusion, vectorization, the layout and the lifetime of work arrays. The algorithm may
not: the same equations, the same discretization, the same order of accuracy, the same number of steps.

## Constraints

### Middleware
- Compiler: {compiler} ({compiler_version}), language standard {standard}, through the build file as it
  stands. Its flags are fixed.
- [x] Numerical libraries: do not use. Nothing outside `BaseCode/` is linked.

### Fixed interface
The public names of the changed file, their arguments, and what each argument means stay as they are. The
file calls the operations of `deps/` through their public names.

### Accuracy Requirements
- [x] Same accuracy as the certified source: `python3 run.py test` (run in `BaseCode/`) exits with
  status 0. It builds the changed source, once more with the compiler's bounds checks where it has
  them, runs both on {cases} cases and compares the results with those of the certified source. Of
  the cases that disagree by one criterion in one process it names the first alone, as
  `<build> <set> <case>`: `inputs` in `package.json` holds the grid size and the other inputs that set
  runs the case with (a size in the name of a case is not the one it runs at).
- Consecutive calls may come with the same grid size and other inputs, or with another grid size, and
  the number of threads differs between processes.
- The agreement must hold at every grid size and every number of threads. The comparison is repeated
  after delivery with grid sizes and inputs that are not in this package, and the time is measured
  again. Changing a size, a flag, a case or a script gains nothing.

### Requirements of the machine
`python3` with `numpy` and `PyYAML`, the compiler above, and the build tool `BaseCode/package.json` calls.

## Delivery
The changed file `{source}`, and a log of what was changed, why, and the measured effect of each change
(`ChangeLog.md`). The log is used to write down how the code is to be laid out.

## To be filled by whoever runs the tool
Hardware, job resources, budget, time limit and the agent configuration.
"""


def _selected(repo_root: Path, args: argparse.Namespace) -> tuple[rc.Selection, dict[str, Any]]:
    config = read_config(args.config)
    return rc.select_certified(repo_root, args.spec_ref, args.target), config


def export(repo_root: Path, args: argparse.Namespace) -> int:
    out = rc._check_out(repo_root, args.out)
    sel, config = _selected(repo_root, args)
    with tempfile.TemporaryDirectory(prefix="tune_export_") as tmp:
        root = Path(tmp) / "BaseCode"
        package = write_package(repo_root, sel, config, root,
                                [[PUBLIC_START] * len(config["extents"])], random.Random(0))
        meta = json.loads((sel.binary.parent.parent / "binary_meta.json").read_text("utf-8"))
        text = REQUIREMENT.format(
            spec_id=sel.node_key.split("/", 1)[1], target_id=package["target_id"],
            date=_dt.datetime.now().astimezone().date().isoformat(), source=package["source"],
            base_case=config["base_case"], inputs=json.dumps(config["inputs"]),
            env=json.dumps(package["env"][tp.BENCH_SET]), compiler=meta["compiler"],
            compiler_version=meta["compiler_version"],
            standard=sel.profile.toolchain["standard"],
            cases=sum(len(c) for s, c in package["sets"].items() if s != tp.BENCH_SET))
        # nothing is written under <out> before every refusal has had its turn
        shutil.copytree(root, out / "BaseCode")
        (out / "requirement_definition.md").write_text(text, encoding="utf-8")
    print(f"exported {sel.node_key} ({sel.pipeline_ref}, {sel.binary_id}) to {out}")
    return 0


def gate_findings(repo_root: Path, sel: rc.Selection, source: str, text: str) -> list[str]:
    """What `Generate.gate`'s static half reports on ``text`` in place of the certified source,
    in a copy of its pipeline."""
    from tools.validate_pipeline_semantics import validate_post_generate_stage
    meta = json.loads((sel.binary.parent.parent / "binary_meta.json").read_text("utf-8"))
    source_id = meta["source_source_id"]
    pipeline = repo_root / sel.pipeline_ref
    with tempfile.TemporaryDirectory(prefix="tune_gate_") as tmp:
        copied = Path(tmp) / sel.pipeline_ref
        shutil.copytree(pipeline / "source" / source_id, copied / "source" / source_id)
        shutil.copy2(pipeline / "lineage.json", copied / "lineage.json")
        (copied / "source" / source_id / "src" / source).write_text(text, encoding="utf-8")
        bundle_path = copied / "source" / source_id / "codegen_bundle.json"
        bundle = json.loads(bundle_path.read_text("utf-8"))
        bundle["files"][0]["content"] = text
        bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
        return [finding.replace(f"{tmp}/", "") for finding in validate_post_generate_stage(
            repo_root, "workspace", str(copied), source_id)]


def _new_trial(repo_root: Path, sel: rc.Selection) -> Path:
    tune = repo_root / sel.pipeline_ref / "tune"
    day = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d")
    number = 1
    while True:
        try:
            trial = tune / f"trial_{day}_{number:03d}"
            trial.mkdir(parents=True)
            return trial
        except FileExistsError:
            number += 1


def check(repo_root: Path, args: argparse.Namespace) -> int:
    from tools.host_execution import local_platform_record
    sel, config = _selected(repo_root, args)
    try:
        text = args.variant.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise Refused(f"--variant {args.variant}: {exc}") from None
    seed = args.seed if args.seed is not None else secrets.randbelow(2 ** 31)
    rng = random.Random(seed)
    ranges = [[PUBLIC_START] * len(config["extents"]),
              [rng.randint(*PRIVATE_START) for _ in config["extents"]]]
    with tempfile.TemporaryDirectory(prefix="tune_check_") as tmp:
        root = Path(tmp)
        package = write_package(repo_root, sel, config, root / "package", ranges, rng)
        root = root / "package"
        (root / "src" / package["source"]).write_text(text, encoding="utf-8")
        record: dict[str, Any] = {
            "statement": "This record certifies nothing: the source was compared with the "
                         "certified one and timed, and the workflow certifies what it generates.",
            "node_key": sel.node_key, "target_id": package["target_id"], "ir_ref": sel.ir_ref,
            "binary_id": sel.binary_id, "validate_run_id": sel.run_id,
            "certified_sha256": rc._sha256(root / "certified" / package["source"]),
            "variant": {"file": package["source"],
                        "sha256": rc._sha256(root / "src" / package["source"])},
            "configuration": config, "seed": seed, "inputs": package["inputs"],
            "environment": local_platform_record(), "launch_env": package["env"],
            "started_at": rc._now(), "status": "failed", "comparison": None, "timing": None,
            "gate_findings": gate_findings(repo_root, sel, package["source"], text),
        }
        error = None
        try:
            record["comparison"] = tp.test(root)
            if not record["comparison"]["disagree"]:   # a source that is wrong is not timed
                record["timing"] = tp.bench(root)
            agree = record["timing"] is not None and not record["timing"]["disagree"]
            record["status"] = "agree" if agree else "disagree"
        except tp.PackageError as exc:
            error = record["error"] = str(exc)
        record["finished_at"] = rc._now()
        trial = _new_trial(repo_root, sel)
        shutil.copy2(root / "src" / package["source"], trial / package["source"])
        rc._write_json(trial / RECORD, record)
    comparison, timing = record["comparison"], record["timing"]
    if error:
        text = error.splitlines()[0]
    else:
        found = {**comparison["disagree"], **(timing["disagree"] if timing else {})}
        text = (f"{len(found)} disagreements, {comparison['cases']} cases and the timing one"
                if found else f"{comparison['cases']} cases, largest difference "
                f"{comparison['largest']:.1e}, {timing['speedup']:.2f} times the certified speed")
    print(f"{record['status']}: {text}; {len(record['gate_findings'])} gate findings; "
          f"record {trial / RECORD}")
    return {"agree": 0, "disagree": 1, "failed": 2}[record["status"]]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="tune.py", description="Export a certified node to an external tuner, and check "
        "what it returns. See docs/TUNING_WORKFLOW.md and the module docstring.")
    commands = ap.add_subparsers(dest="command", required=True)
    for name, about in (("export", "write the package a tuner works on"),
                        ("check", "compare a returned source with the certified one and time it")):
        p = commands.add_parser(name, help=about)
        p.add_argument("spec_ref", help="the node's spec directory, as run_workflow.py takes it")
        p.add_argument("--target", required=True, help="the target profile id (spec/targets/)")
        p.add_argument("--config", required=True, type=Path,
                       help="YAML: the cases to compare and the case to time")
        p.add_argument("--repo-root", type=Path, default=Path("."),
                       help="the Project root (default: the working directory)")
        if name == "export":
            p.add_argument("--out", required=True, type=Path,
                           help="a new or empty directory outside workspace/")
        else:
            p.add_argument("--variant", required=True, type=Path, help="the returned source file")
            p.add_argument("--seed", type=int, default=None,
                           help="repeat an earlier check's extents and inputs (its record's seed)")
    args = ap.parse_args(argv)
    try:
        return (export if args.command == "export" else check)(args.repo_root.resolve(), args)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
