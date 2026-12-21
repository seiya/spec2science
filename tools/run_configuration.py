#!/usr/bin/env python3
"""Run a person-written configuration on a node's certified binary (issue #632, system tier
Part 2): a certified case as the base, with some of its numeric `inputs` overridden.

  python3 tools/run_configuration.py [<spec_ref>] --target <target_id> --config <file>
      --out <dir> [--restart-from <capture> | --switch-from <dir>] [--timeout-sec <N>]

Operator-only. The workflow never invokes it, no leaf runs, and no verdict is reached: a run
of this tool is NOT a certification of its configuration, and its `run_record.json` says so.

The configuration file (YAML)::

    base_case: <case_id of the certified IR>
    inputs:                      # optional; each key a dotted path under the case's `inputs`
      grid.nx: 64
      physics.nu: 2.0e-3
    dt: "0.001"                  # optional, a quoted decimal; only on a node with Step rules

or, for a method of a physics revision (issue #865, `docs/SPEC.md` requirement 19), the
method form, which takes no `spec_ref` (the method names the node) and no `base_case`::

    physics: {physics_id: <id>, revision: <N>}
    experiment: <experiment_id of the revision's shared profile>
    method: <spec_id of a method node>
    case: <case_id>              # required only when the experiment maps more than one case
    inputs: ...                  # as above
    dt: ...                      # as above

What it does, in order (each refusal exits 2 before anything runs):

0. On the method form, resolves the base case: the method's `deps.yaml` must pin the requested
   physics revision (`dependencies.physics`, resolved against the catalog as a run of the
   workflow resolves it), and the base case is the case its `tests.md` maps the experiment to
   (`experiment_cases:`), or the named `case` among the cases it maps. Refused: a method
   that pins no revision or another one, a method whose `problems:` members bound to roles
   (`role:`) do not match its revision's `roles:` in the catalog (`physics.role_violations`,
   the reasons a spec-input check gives as `physics_pin_invalid`), an experiment it maps no
   case to, a `case` it does not map the experiment to, and no `case` where it maps more than
   one. The pin, the
   method's `tests.md` and `physics.md` are what the certification selected in step 1 was
   keyed on (`deps.yaml` and `tests.md` are in TestContract's key, `physics.md` in
   TestContract's, Generate's and SourceReview's, and selecting a Validate output selects each
   phase above it under its current key), so a file edited since leaves the method with no
   certified output, refused there.
0a. `--switch-from <dir>` (method form only, not with `--restart-from`) checks that this
   configuration is the method-form run of this tool recorded in `<dir>` with one role's method
   replaced; it carries nothing over. First, before step 1 (the method's files decide it,
   `check_switch_files`): the same physics revision (its `physics.md` bytes included) and
   experiment, the same roles with exactly one bound to another member, the same other direct
   dependencies (`couplings`), and the same exchanges in the same order, each with the same
   keys but `argument` and equal values. Then, after step 2 and before anything is written
   (`check_switch_intervals`): each exchange's interval in seconds, as the evaluated case holds
   it (None for an exchange without an argument), is the earlier run's; its step count is not
   compared. A difference refuses the run as unavailable and names the first item that differs.
1. Resolves the node's certified `Validate` output on the target with the workflow's own
   resolver (`DerivationResolver.select(node_key, "validate")`) and refuses when there is none,
   naming the resolver's reason. It does not fall back to "the latest passed pipeline". The
   binary must have been built at the local site (`binary_meta.json#environment.build_site`),
   `sites.yaml` must map the target to the local site (as a run reads it), and the launch shape
   is the target's certified shape at that site (`host_execution.launch_shape`, whose refusals
   are refusals here) without the device trace: a target whose parallel backend declares a
   launcher (issue #865 Part 5) runs under it with the certified shape's ranks and process
   grid. No other shape is offered.
2. Applies the overrides to the base case and evaluates it with the host's evaluator
   (`primary_evidence.evaluate_case_inputs`), so every refusal a certified case meets (`n_step`,
   `dt`, the 4-ulp `t_end` rule, the strides, the extents) applies here too. Refused: a
   `base_case` that is no case of the IR or is a continuation; an override of a path that is
   not a numeric leaf of the base's `inputs`; a type change (an integer leaf given a real, a
   real given an integer, anything given a boolean); an override of an input the case reads
   by no name (no key of its case file, no `initial_state` or `derived` expression, no
   coordinate's `count` or `length`) and whose removal leaves the case file the same. An input
   read by name is never refused as a no-op, even where the evaluated case file does not move
   with it (a `min()` whose other branch binds).
2a. On a node whose `controlled_spec.md` §6 states Step rules (issue #865 Part 2,
   `docs/CONTROLLED_SPEC.md` §6), plans the overridden case's step with the host's step plan
   (`input_resolution.resolve`), on either form: the plan lands on the case's `t_end` and on
   the observation times of the experiments the method's `experiment_cases:` lines map the
   base case to (the shared `tests.md` experiments block), and makes each exchange interval
   (`controlled_spec.md` §6 Exchanges, Part 3) a whole number of steps. `dt` is the explicit step; without
   it the plan takes its default. When `dt` is given or the plan's step count is not the
   case's or its own step no longer ends at `t_end` (an override of an input the rules
   read, `t_end` among them), the case's
   `drive.loop` `n_step` and `dt` are rewritten to the plan's values, in the input or the
   `derived` entry each is bound to, before the evaluator runs (the plan reads the case
   evaluated under a stand-in loop, so the case's own pair is not checked against an
   overridden span); a certified case with neither overrides nor `dt` is left as it is, so
   its case file is the certified one. Refused: whatever the plan refuses (a `dt` not among
   `dt_choices`, above `dt_max`, or missing `t_end`, any observation time or any exchange
   interval; an exchange interval at or below zero; an observation
   outside the run; a base case the rules give no step, such as a guard case only `xfail`
   tests target), named as the plan names it; an override of an input `drive.loop` binds
   `n_step` or `dt` to; an override that moves neither the plan's count and step nor any key
   of the case file, which the leave-one-out of step 2 finds — once the plan rewrites the
   step, an input only an alias of the step or the raw step its count was computed from
   reads is one, and so is an input only the Step rules read, under `dt` (an input the
   case's own `derived` chain still reads, a case the plan keeps, is read by name like any
   other, and is not refused); and `dt` on a node without Step rules. The
   plan records which step each observation time falls on; whether the state is written at
   that step is the stride `drive.history` binds the variable to, an input like any other.
2b. On the certified process grid (`runner_ir.distribute_grids`' first; (1, 1) without a
   launcher, where nothing is refused), the overridden case must run the way the driver will
   run it: the driver splits or replicates by the base's row of the table Build rendered
   (`runner_ir.distribute_plan` on the certified IR), so a base that is split and an
   overridden case that `distribute_plan` would not split is refused, naming per axis the
   condition that fails (too few cells for the ranks and `min_block`, or an `extended` extent
   not overridden with its cells); and on a `problem` node a split axis that declares `ghost`
   whose smallest block (`cells // p`) is narrower than the ghost width is refused (the
   problem's halo exchange; the kernel's guard or the harness stops such a run at start). Without these, the kernel's
   guard stops the run and the record says the kernel refused the configuration, which runs
   in one process. A base that is replicated runs replicated whatever its overrides
   (`distributed` in the record, step 5).
3. Writes `<out>/case_inputs/<base_case>.json` — the BASE's id, because a driver rendered in
   the list form stops on an id it does not know — then runs the certified binary with
   `--cases <out>/cases <base_case>` in `<out>` (the program reads the path's directory alone,
   as at `Validate.execute`), under the target's launch environment over this process's own. It
   starts the process itself (no 3600 s bound of the build-runtime library); `--timeout-sec`
   is the only bound. The binary (or its launcher) starts a session of its own. On the bound,
   on SIGINT, and on SIGTERM or SIGHUP to the tool (a `kill`, a closed terminal), that session
   is stopped and the record says so: SIGTERM to its leader, a bounded wait, then SIGKILL to
   whatever is left in it (a launcher's ranks are in the session but each in a process group
   of its own, so a process group's kill would leave them). When the leader exits, whatever
   is left in its session is killed (a launcher killed from outside leaves its ranks
   running), so a record that says the run ended is not written while they compute. A
   SIGKILL to the tool cannot be
   caught, and the binary then outlives it with the record left `running` (the record carries
   the session's id, which is also the leader's pid and process group, as `binary_pgid`, and a
   continuation from that run is refused while the session has a live process). A signal that arrives
   after the binary exited and before the record is final
   leaves the record `interrupted`. Nothing under the certified IR's `case_inputs/` is
   written. The run is `ok` only when the binary exits 0 and its final capture holds every
   state an entry's result dummy is bound to in the case, true: a kernel that refuses a
   configuration exits 0 and stops short of `n_step`.
4. `--restart-from <capture>` continues an earlier run of this tool: the capture (a restart
   point of the base case, or its final capture, as the target's capture store lays them out
   under `<prev>/raw/state_snapshots/`) must sit in an output directory of
   this tool whose `run_record.json` names the same node, target, IR, binary and
   configuration (on the method form the same selection, its `method` but `physics_path`: a
   run of one form does not continue a run of the other), and whose case file, its
   `restart.*` keys aside, is this run's evaluated case file. The IR's own continuation cases play no part.
   The capture is refused by the continuation writer's own refusals (`write_continuation_
   inputs`: its `step`, every restart variable present with the evaluated extents and finite,
   a finite time); `K` must be at least 1 and, where `n_step` is host data, below it; where
   `t_start` and `dt` are host data, `t_start + K * dt` must be within 4 ulp of the capture's
   time. The case file then carries `restart.step = K` and the `restart.<v>` keys. After the
   run, the host's start check (`continuation_start_violation`: the initial capture's `step`,
   time and every restart variable equal to the capture's) must hold, or the run fails.
5. `<out>` must be new or empty and outside `workspace/`. `<out>/run_record.json` is written
   before the run (status `running`) and again after it: the node key, the target, the
   selected ids, the binary's sha256, the configuration verbatim with the base case run, on
   the method form the selection (`method`: the physics pin, the path and sha256 of
   `physics.md` — the revision number does not bind its content —, the method, the
   experiment and the case; null on the other form), the restart source with its
   sha256 and step, the step plan (`plan`: `dt` as an exact fraction, `n_step`, and the step
   of each time it lands on; null on a node without Step rules), on the method form the
   method's `couplings` (`roles`, `components`, and `exchanges` with each interval as an exact
   fraction and its step count under this run's step; null on the other form), the switch
   source (`switch_from`: the earlier run, its node key and its roles; null without
   `--switch-from`), the command, the launch
   environment the tool set over its own, the execution (`execution`: the site, the certified
   shape, its process grid, whether the driver splits the case — the base's row, step 2b — and
   `observed`, the harness's `perf.json#parallelism` after the run, null when absent; recorded,
   not compared), the exit
   status, the final capture's step and the kernel's outcome, the start check, and the
   statement that the run certifies nothing. A run that did not reach its end (a non-zero
   exit, a timeout, a signal) also records `kept`: the steps of the restart points it
   committed that read and the rows of its series that read in order (`rows`, `last_step`), where
   the target's output format keeps records of an unfinished case. stdout and stderr go to `<out>/stdout.txt` and
   `<out>/stderr.txt`.

Exit status: 0 when the run is `ok` (and, on a continuation, the start check held); 1 when the
binary exited non-zero, timed out, stopped short with a false result, or failed the start
check; 2 when the configuration or the selection was refused before anything was written,
and when the binary could not be started (status `not_started`; `<out>` then holds the case
file and the record); 128 + the signal number on SIGINT, SIGTERM or SIGHUP (130, 143,
129), with the record `interrupted`.

What it does not do (issue #632 §3): stop a run at a chosen step; extend a finished run (a
final capture is refused by `K < n_step` where `n_step` is host data, and by the driver at run
time, exit 1, where `init` writes it); continue with another
configuration or `dt`; run at a remote site; run in a shape other than the certified one.
`docs/RUNBOOK.md` §"Running a
person-written configuration" is the operator's procedure.
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import hashlib
import json
import math
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, NamedTuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import yaml

from tools import capture_store, yaml_cache

REPO_ROOT = Path(__file__).resolve().parent.parent

#: The record this tool writes beside the run, and reads beside a restart source.
RUN_RECORD = "run_record.json"
#: What every record states (issue #632 O1: the run is not a certification).
NOT_A_CERTIFICATION = (
    "This run is not a certification of this configuration: the binary was certified on the "
    "cases of its IR, and no predicate was evaluated on this run.")
EXIT_RAN_FAILED = 1
EXIT_REFUSED = 2


class ConfigurationRefused(Exception):
    """A refusal before anything ran; the message names what and why."""


class MethodRequest(NamedTuple):
    """The method form of a configuration: a method of a physics revision run on one
    experiment."""
    physics_id: str
    revision: int
    experiment: str
    method: str
    case: str | None


class Configuration(NamedTuple):
    """A configuration file read: `base_case` (None on the method form until it is resolved),
    the overrides, the file's text, the method form (None on the other) and the explicit
    step (`dt`, a decimal string; None when absent)."""
    base_case: str | None
    overrides: dict[str, Any]
    text: str
    method: MethodRequest | None
    dt: str | None = None


class StepInputs(NamedTuple):
    """What the host's step plan of a node with Step rules reads besides the case: the rules
    (`controlled_spec.md` §6), the node's `experiment_cases:` map and the observation times of
    its physics revision's shared experiments, and its exchanges (`controlled_spec.md` §6
    Exchanges, issue #865 Part 3), whose intervals the plan lands on."""
    rules: Any
    mapped: dict[str, list[str]]
    observations: dict[str, tuple[str, ...]]
    exchanges: tuple[Any, ...] = ()


class _PlanRefused(Exception):
    """The step plan admits no step for a configuration; the message is the plan's reason."""


class Terminated(BaseException):
    """The tool received SIGTERM or SIGHUP while the binary ran (`_run`): the binary's session
    was stopped (`_kill`) and the record says so."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum

#: The signals that end the tool from outside (a `kill`, a closed terminal) and are turned
#: into `Terminated` from the first record write to the last, so that the binary's session
#: dies with the tool and the record says so. SIGINT arrives as `KeyboardInterrupt`.
#: SIGKILL cannot be caught: the binary then outlives the tool, in a session of its own, and
#: the record stays `running`.
_TERMINATING = (signal.SIGTERM, signal.SIGHUP)
#: Held back while the binary is being started, so that none of them lands between the fork
#: and the binding of the process the kill needs (the child unblocks them before its exec),
#: and while the session is being stopped (`_kill`).
_HELD = (*_TERMINATING, signal.SIGINT)


def _raise_terminated(signum: int, _frame: Any) -> None:
    raise Terminated(signum)


def _unhold() -> None:
    signal.pthread_sigmask(signal.SIG_UNBLOCK, _HELD)


# ----------------------------------------------------------------------------- helpers

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path: Path, doc: dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_real(value: Any) -> bool:
    return isinstance(value, float)


# ----------------------------------------------------------------------------- configuration

_METHOD_KEYS = frozenset({"physics", "experiment", "method"})


def _method_request(path: Path, doc: dict[str, Any]) -> MethodRequest:
    """The method form's request; refuses a value of another shape."""
    pin = doc["physics"]
    if not (isinstance(pin, dict) and set(pin) == {"physics_id", "revision"}
            and isinstance(pin["physics_id"], str) and pin["physics_id"]
            and _is_int(pin["revision"]) and pin["revision"] >= 1):
        raise ConfigurationRefused(
            f"--config {path}: physics must be `{{physics_id: <id>, revision: <positive "
            f"integer>}}`, as a method's deps.yaml pins it; got {pin!r}")
    names = {}
    for key in ("experiment", "method", "case"):
        value = doc.get(key)
        if key == "case" and value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            raise ConfigurationRefused(f"--config {path}: {key} must be a non-empty string")
        names[key] = value.strip()
    if "/" in names["method"]:
        raise ConfigurationRefused(
            f"--config {path}: method {names['method']!r} must be a spec_id, not a path")
    # The id is compared with the pin as `physics.parse_pin` reads it: verbatim.
    return MethodRequest(pin["physics_id"], pin["revision"], names["experiment"],
                         names["method"], names.get("case"))


def read_configuration(path: Path) -> Configuration:
    """A configuration file read; refuses any other shape. Each override value must be an
    integer or a finite real (YAML spelling)."""
    try:
        text = path.read_text(encoding="utf-8")
        doc = yaml_cache.safe_load(text)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConfigurationRefused(f"--config {path}: unreadable: {exc}") from None
    keys = set(doc) if isinstance(doc, dict) else None
    if keys is not None and _METHOD_KEYS <= keys <= _METHOD_KEYS | {"case", "inputs", "dt"}:
        method: MethodRequest | None = _method_request(path, doc)
        base = None
    elif keys is not None and "base_case" in keys and keys <= {"base_case", "inputs", "dt"}:
        method = None
        base = doc["base_case"]
        if not isinstance(base, str) or not base.strip():
            raise ConfigurationRefused(f"--config {path}: base_case must be a case id")
        base = base.strip()
    else:
        raise ConfigurationRefused(
            f"--config {path}: a mapping of `base_case` and, optionally, `inputs` and `dt` is "
            "expected, or a mapping of `physics`, `experiment`, `method` and, optionally, "
            "`case`, `inputs` and `dt`; "
            f"got {sorted(doc) if isinstance(doc, dict) else type(doc).__name__}")
    overrides = doc.get("inputs")
    if overrides is None:
        overrides = {}
    if not isinstance(overrides, dict):
        raise ConfigurationRefused(f"--config {path}: inputs must be a mapping of dotted path "
                                   "-> number")
    for key, value in overrides.items():
        if not isinstance(key, str) or not key or any(not seg for seg in key.split(".")):
            raise ConfigurationRefused(f"--config {path}: inputs key {key!r} is not a dotted "
                                       "path")
        if not (_is_int(value) or (_is_real(value) and math.isfinite(value))):
            hint = ""
            if isinstance(value, str):
                try:
                    float(value)
                    hint = (" (YAML reads an exponent without a sign or a decimal point, such "
                            "as 1e-3, as a string: write 1.0e-3)")
                except ValueError:
                    pass
            raise ConfigurationRefused(
                f"--config {path}: inputs.{key} is {value!r}, not an integer or a finite real"
                + hint)
    dt = doc.get("dt")
    if dt is not None and not isinstance(dt, str):
        raise ConfigurationRefused(
            f"--config {path}: dt is {dt!r}; write the step as a quoted decimal string "
            "(dt: \"0.001\"), which the step plan takes exactly")
    return Configuration(base, dict(overrides), text, method, dt)


def _leaf(inputs: Any, dotted: str) -> tuple[dict[str, Any], str] | None:
    """(the mapping holding the leaf, its key) of ``inputs.<dotted>``, None when absent."""
    cur = inputs
    segs = dotted.split(".")
    for seg in segs[:-1]:
        if not isinstance(cur, dict) or not isinstance(cur.get(seg), dict):
            return None
        cur = cur[seg]
    if not isinstance(cur, dict) or segs[-1] not in cur:
        return None
    return cur, segs[-1]


def apply_overrides(case: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``case`` with each override written into its `inputs`. Refuses a path that is
    no numeric leaf of the base's inputs and a type change."""
    out = copy.deepcopy(case)
    inputs = out.get("inputs")
    for path, value in sorted(overrides.items()):
        found = _leaf(inputs, path)
        if found is None:
            raise ConfigurationRefused(
                f"inputs.{path} is not a key of case {case.get('case_id')!r}'s inputs")
        holder, key = found
        old = holder[key]
        if not (_is_int(old) or _is_real(old)):
            raise ConfigurationRefused(
                f"inputs.{path} is {type(old).__name__} in case {case.get('case_id')!r}, not a "
                "number: only a numeric leaf is overridden")
        if _is_int(old) != _is_int(value):
            raise ConfigurationRefused(
                f"inputs.{path} is {'an integer' if _is_int(old) else 'a real'} in case "
                f"{case.get('case_id')!r} and the configuration gives {value!r}: a type change "
                f"is refused (write {'an integer' if _is_int(old) else f'{float(value)!r}'})")
        holder[key] = value
    return out


def _with_case(ir: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    """``ir`` with the entry of ``case``'s id replaced by ``case``."""
    out = copy.deepcopy(ir)
    tcs = out["case"]["test_case_set"]
    for i, entry in enumerate(tcs):
        if isinstance(entry, dict) and str(entry.get("case_id", "")).strip() == case["case_id"]:
            tcs[i] = case
    return out


def evaluate_configuration(ir: dict[str, Any], base: str, overrides: dict[str, Any],
                           step: StepInputs | None = None, explicit_dt: str | None = None
                           ) -> tuple[dict[str, Any], dict[str, Any], Any]:
    """(the IR with the base case overridden, the base's evaluated case-file payload, the step
    plan or None). Refuses a base that is no case or is a continuation, the evaluator's
    refusals, the step plan's, and an override that changes nothing the binary reads
    (leave-one-out over the payload).

    On a node with Step rules (``step``) each set of overrides is planned on its own
    (`plan_case`), so that an override that moves the plan's step count is not taken for a
    no-op by the leave-one-out."""
    from tools.primary_evidence import (
        PrimaryEvidenceError,
        _cases_by_id,
        case_file_payloads,
        drive_model,
        is_continuation,
    )
    cases = _cases_by_id(ir)
    if base not in cases:
        raise ConfigurationRefused(
            f"base_case {base!r} is not a case of the certified IR (cases: {sorted(cases)})")
    if is_continuation(cases[base]):
        raise ConfigurationRefused(
            f"base_case {base!r} is a continuation case; name its base case and pass "
            "--restart-from")
    original = {**cases[base], "case_id": base}
    if step is not None:
        bound = planned_input_paths(ir)
        if bound & set(overrides):
            raise ConfigurationRefused(
                f"inputs.{min(bound & set(overrides))} is the step count or the step "
                "of drive.loop, and on a node with Step rules (controlled_spec.md §6) the "
                "host's step plan sets both: give `dt`, or override an input the rules read")

    def planned(chosen: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        ir2 = _with_case(ir, apply_overrides(original, chosen))
        if step is None:
            return ir2, None
        return plan_case(ir2, base, step, explicit_dt)

    # On a node with Step rules, what a run of the case does is the plan's step and the case
    # file's other keys: the step keys hold the plan's values when the case is rewritten and
    # the case's own (an ulp off, `(t_end - t_start) / n` against the plan's exact step) when
    # it is kept, which must not read as an effect of the override left out.
    loop = (drive_model(ir).block.loop or {}) if step is not None else {}
    step_keys = {f"{loop[k].kind}.{loop[k].ref}" for k in ("n_step", "dt") if k in loop}

    def effect(case_file: dict[str, Any], plan: Any) -> Any:
        if step is None:
            return case_file
        return (plan.n_step, plan.dt,
                {k: v for k, v in case_file.items() if k not in step_keys})

    def payload(chosen: dict[str, Any]) -> Any:
        ir_chosen, plan_chosen = planned(chosen)
        return effect(case_file_payloads(ir_chosen)[base], plan_chosen)

    try:
        ir2, plan = planned(overrides)
        evaluated = case_file_payloads(ir2)[base]
    except PrimaryEvidenceError as exc:
        raise ConfigurationRefused(f"the evaluator refuses the configuration: {exc}") from None
    except _PlanRefused as exc:
        raise ConfigurationRefused(
            f"the step plan of the node's Step rules (controlled_spec.md §6) refuses the "
            f"configuration: {exc}") from None
    # Read by name in the case as it runs. On a node with Step rules only the `derived`
    # entries the case file reaches count: the plan's rewrite cuts the step's chain (an alias
    # `inputs.time.dt`, a `dt_raw` its count read), and an input only such an entry reads is
    # overwritten, which the leave-one-out finds. The inputs the Step rules read are not
    # exempt either: an override of one counts when it moves the plan (`effect` holds the
    # plan's count and step), and not when the plan stays (an explicit `dt`, a count `ceil`
    # absorbs).
    running = _cases_by_id(ir2)[base]
    if step is not None:
        running = {**running, "derived": _reached_derived(running.get("derived"), evaluated)}
    read = read_input_paths(ir2, running, evaluated)
    for path in sorted(overrides):
        if path in read:
            continue
        # A reader `read_input_paths` does not know is still caught here: the override counts
        # when the case file moves with it.
        rest = {k: v for k, v in overrides.items() if k != path}
        try:
            without = payload(rest)
        except (PrimaryEvidenceError, _PlanRefused):
            continue   # the configuration is valid only with it: it changes what is read
        if without == effect(evaluated, plan) and step is not None:
            raise ConfigurationRefused(
                f"inputs.{path}: the run is the same with and without it: neither the host's "
                "step plan (the Step rules of controlled_spec.md §6, which set drive.loop's "
                "n_step and dt) nor any key of the case file moves with it")
        if without == effect(evaluated, plan):
            raise ConfigurationRefused(
                f"inputs.{path}: no key of the case file is that input, no initial_state or "
                "derived expression and no coordinate of the case reads it, and the case file "
                "is the same with and without it: the override changes nothing the binary "
                "reads")
    return ir2, evaluated, plan


def _reached_derived(derived: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """The entries of a case's `derived` mapping its case file reaches: each `derived.<name>`
    key of ``payload`` and, transitively, the `derived` entries their expressions read."""
    from tools.primary_evidence import _DERIVED, expr_names, parse_expr
    entries = derived if isinstance(derived, dict) else {}
    todo = [key[len(_DERIVED) + 1:] for key in payload if key.startswith(f"{_DERIVED}.")]
    reached: dict[str, Any] = {}
    while todo:
        name = todo.pop()
        if name in reached or name not in entries:
            continue
        reached[name] = entries[name]
        if isinstance(entries[name], str):
            todo.extend(r.name for r in expr_names(parse_expr(entries[name]))
                        if r.kind == _DERIVED)
    return reached


def plan_case(ir: dict[str, Any], base: str, step: StepInputs, explicit_dt: str | None
              ) -> tuple[dict[str, Any], Any]:
    """(``ir`` with the base case run by the host's step plan, the plan). The plan
    (`input_resolution.resolve`) lands on the case's `t_end` and on the observation times of
    the experiments its `experiment_cases:` line maps it to (`case_events`), on either form of
    the configuration. The case is rewritten only when the configuration names a `dt` or the
    plan's step count is not the case's: `drive.loop`'s `n_step` and `dt` then become the
    plan's values, written into the input or the `derived` entry each is bound to, so a
    `derived` value that reads them reads the plan's. The same holds when the count is the
    plan's but the case's own step no longer ends at its (overridden) `t_end`. The plan also
    lands on the case's exchange intervals (`input_resolution.case_periods`), read from the
    case as overridden, so an override of an interval input is a run's choice of interval. A
    certified case without overrides is
    left as it is (gate (u) held its count to the plan), so its case file stays the certified
    one. Raises `_PlanRefused`, and `PrimaryEvidenceError` when the case does not evaluate."""
    from tools.input_resolution import Refusal, case_events, case_periods, resolve
    from tools.primary_evidence import drive_model

    context, n_step, dt = _plan_context(ir, base)
    periods: tuple[Any, ...] | Refusal = ()
    for entry in drive_model(ir).block.step:
        if (entry.cases is None or base in entry.cases) and not isinstance(periods, Refusal):
            got = case_periods(context.inputs, entry.arguments, step.exchanges)
            periods = got if isinstance(got, Refusal) else periods + got
    if isinstance(periods, Refusal):
        raise _PlanRefused(periods.reason)
    plan = resolve(step.rules, context,
                   case_events(base, context.t_end, step.mapped, step.observations),
                   explicit_dt, periods)
    if isinstance(plan, Refusal):
        raise _PlanRefused(plan.reason)
    # The case is kept as it is when its own pair is the plan's count and still ends at
    # `t_end` within the evaluator's 4 ulp: an override that moves the span and keeps the
    # count leaves the case's own `dt` off the new span.
    closes = abs(context.t_start + n_step * dt - context.t_end) <= \
        4 * float(np.spacing(abs(context.t_end)))
    if explicit_dt is None and n_step == plan.n_step and closes:
        return ir, plan
    entry = copy.deepcopy(next(c for c in ir["case"]["test_case_set"]
                               if isinstance(c, dict)
                               and str(c.get("case_id", "")).strip() == base))
    loop = drive_model(ir).block.loop or {}
    for key, value in (("n_step", plan.n_step), ("dt", float(plan.dt))):
        # `_plan_context` read this binding already (an input the case holds, or a `derived`
        # entry); gate (u) refuses a `state.*` one on a node with Step rules
        binding = loop[key]
        if binding.kind == "inputs":
            holder, leaf = _leaf(entry.get("inputs"), binding.ref)
            holder[leaf] = value
        else:
            entry["derived"][binding.ref] = value
    return _with_case(ir, entry), plan


#: The prefix of the `derived` names `_plan_context` binds the loop to in its probe.
_PROBE = "step_plan_probe_"


def _plan_context(ir: dict[str, Any], base: str) -> tuple[Any, float, float]:
    """(the `CaseContext` the step plan reads for ``base``, the case's own step count and
    step), with the base case evaluated under a stand-in loop: in a copy holding the base case
    alone, `drive.loop` runs one step of 1 from 0 to 1 (`derived` stand-ins). The plan reads
    none of the case's own pair, and an override of `t_end` (or of an input `t_end` reads)
    leaves that pair off the new span until the plan rewrites it, which the evaluator's loop
    check would refuse first; a span that is not positive is the plan's to refuse, in its own
    words. The case's times, count and step are the values of its own `drive.loop` bindings
    in that evaluation."""
    from tools.input_resolution import CaseContext
    from tools.primary_evidence import (
        _evaluate_cases,
        coordinate_arrays,
        drive_model,
        resolve_input_value,
        snapshot_schema,
    )

    loop = drive_model(ir).block.loop or {}
    probe = copy.deepcopy(ir)
    entry = next(c for c in probe["case"]["test_case_set"]
                 if isinstance(c, dict) and str(c.get("case_id", "")).strip() == base)
    probe["case"]["test_case_set"] = [entry]
    if not isinstance(entry.get("derived"), dict):
        entry["derived"] = {}
    stand_in = {"n_step": 1, "dt": 1.0, "t_start": 0.0, "t_end": 1.0}
    for key, value in stand_in.items():
        entry["derived"][f"{_PROBE}{key}"] = value
    probe["drive"]["loop"] = {key: f"derived.{_PROBE}{key}" for key in stand_in}
    values = _evaluate_cases(probe)[base]
    inputs = entry.get("inputs") if isinstance(entry.get("inputs"), dict) else {}

    def host(key: str) -> float:
        b = loop[key]
        return float(resolve_input_value(inputs, b.ref) if b.kind == "inputs"
                     else values.derived[b.ref])

    schema = snapshot_schema(ir) or {}
    context = CaseContext(base, inputs, values.initial,
                          coordinate_arrays(schema, inputs, None, refusal_subject=True),
                          host("t_start"), host("t_end"))
    return context, host("n_step"), host("dt")


def planned_input_paths(ir: dict[str, Any]) -> frozenset[str]:
    """The `inputs.*` paths `drive.loop` binds its `n_step` and `dt` to: on a node with Step
    rules the plan writes them, so an override of one would be overwritten."""
    from tools.primary_evidence import drive_model
    loop = drive_model(ir).block.loop or {}
    return frozenset(loop[k].ref for k in ("n_step", "dt")
                     if k in loop and loop[k].kind == "inputs")


def step_inputs(repo_root: Path, spec_path: str) -> StepInputs | None:
    """The `StepInputs` of the node at ``spec_path``; None when its `controlled_spec.md` states
    no Step rules. A malformed block is a refusal (Compile and gate (u) refused it, and the
    files are in the certification's keys, so a certified node has none)."""
    from tools import physics
    from tools.step_rules import load_exchanges, load_step_rules
    from tools.validate_pipeline_semantics import experiment_case_map

    node = Path(repo_root) / spec_path
    try:
        rules = load_step_rules(node / "controlled_spec.md")
        if rules is None:
            return None
        exchanges = load_exchanges(node / "controlled_spec.md")
        observations = physics.shared_observations(repo_root, spec_path)
        mapped = experiment_case_map((node / "tests.md").read_text(encoding="utf-8"))
    except (ValueError, OSError, UnicodeError) as exc:
        raise ConfigurationRefused(f"{spec_path}: the step plan's inputs: {exc}") from None
    return StepInputs(rules, mapped, observations, exchanges)


def read_input_paths(ir: dict[str, Any], case: dict[str, Any], payload: dict[str, Any]
                     ) -> frozenset[str]:
    """The `inputs.*` paths the base case's evaluation reads by name: each `inputs.<path>` key
    of its case file (what the drive binds, the strides, a procedure's inputs), each
    `inputs` name of its `initial_state` and `derived` expressions, and each coordinate's
    `count` / `length` given as `inputs.<path>`. An override of one of them is never refused
    as a no-op, whatever the evaluated values (a `min()` whose other branch binds still reads
    it)."""
    from tools.primary_evidence import expr_names, parse_expr, snapshot_schema
    out = {key[len("inputs."):] for key in payload if key.startswith("inputs.")}
    for block in ("initial_state", "derived"):
        entries = case.get(block)
        for text in (entries.values() if isinstance(entries, dict) else ()):
            if isinstance(text, str):
                out.update(r.name for r in expr_names(parse_expr(text)) if r.kind == "inputs")
    coords = (snapshot_schema(ir) or {}).get("coordinates")
    for spec in (coords if isinstance(coords, list) else ()):
        for key in ("count", "length"):
            raw = spec.get(key) if isinstance(spec, dict) else None
            if isinstance(raw, str) and raw.startswith("inputs."):
                out.add(raw[len("inputs."):])
    return frozenset(out)


# ----------------------------------------------------------------------------- selection

def resolve_method(repo_root: Path, req: MethodRequest) -> tuple[str, str, dict[str, Any]]:
    """(the method's spec_id, as `select_certified` takes it, the base case, the record's `method` member) of the method
    form (module docstring, step 0)."""
    from tools import physics
    from tools.orchestration_runtime import SpecCatalogCorruption
    from tools.validate_pipeline_semantics import experiment_case_map
    from tools.workflow_conductor import resolve_node

    try:
        _node_key, spec_ref = resolve_node(repo_root, req.method)
    except (ValueError, KeyError, OSError) as exc:
        raise ConfigurationRefused(f"method {req.method!r}: {exc}") from None
    try:
        pin = physics.resolve(repo_root, spec_ref)
    except (physics.PhysicsPinError, SpecCatalogCorruption) as exc:
        raise ConfigurationRefused(f"method {req.method!r}: {exc}") from None
    if pin is None:
        raise ConfigurationRefused(
            f"{req.method!r} pins no physics revision (its deps.yaml declares no "
            "`dependencies.physics`), so it is no method: run it with its spec_ref and a "
            "base_case")
    if (pin.physics_id, pin.revision) != (req.physics_id, req.revision):
        raise ConfigurationRefused(
            f"method {req.method!r} solves physics {pin.physics_id!r} revision {pin.revision} "
            f"(its deps.yaml), not the requested {req.physics_id!r} revision {req.revision}: "
            "a method is selected for the revision it pins")
    try:
        unbound = physics.role_violations(repo_root, spec_ref)
    except (physics.PhysicsPinError, SpecCatalogCorruption) as exc:
        raise ConfigurationRefused(f"method {req.method!r}: {exc}") from None
    if unbound:
        raise ConfigurationRefused(
            f"method {req.method!r}: its `role:` bindings do not match its physics revision's "
            f"`roles:` (spec_catalog.yaml): {'; '.join(unbound)}")
    tests = Path(repo_root) / spec_ref / "tests.md"
    try:
        mapped = experiment_case_map(tests.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise ConfigurationRefused(f"method {req.method!r}: {tests} is unreadable: {exc}") \
            from None
    cases = mapped.get(req.experiment)
    if cases is None:
        raise ConfigurationRefused(
            f"method {req.method!r} maps no case to experiment {req.experiment!r} (the "
            f"`experiment_cases:` lines of its tests.md map {sorted(mapped)})")
    if req.case is not None:
        if req.case not in cases:
            raise ConfigurationRefused(
                f"case {req.case!r} is not one method {req.method!r} maps experiment "
                f"{req.experiment!r} to ({cases})")
        case = req.case
    elif len(cases) == 1:
        (case,) = cases
    else:
        raise ConfigurationRefused(
            f"method {req.method!r} maps experiment {req.experiment!r} to cases {cases}: name "
            "one with `case:`")
    try:
        physics_sha = _sha256(Path(repo_root) / pin.physics_path)
    except OSError as exc:
        raise ConfigurationRefused(f"physics {pin.physics_id!r} revision {pin.revision}: "
                                   f"{pin.physics_path} is unreadable: {exc}") from None
    record = {"physics_id": pin.physics_id, "revision": pin.revision,
              "physics_path": pin.physics_path, "physics_sha256": physics_sha,
              "method": req.method, "experiment": req.experiment, "case": case}
    # The method's spec_id, not its directory: the selection resolves the same catalog entry
    # (a directory is resolved by its name, which need not be the spec_id).
    return req.method, case, record


def couplings(repo_root: Path, spec_ref: str) -> dict[str, Any]:
    """What a switch (`--switch-from`) compares of a method, from its files as the selection's
    key reads them: ``roles``, each `problems:` member bound to a role as its node key
    (`kind/spec_id@version`, the version the dependency closure resolves); ``components``,
    the node keys of its other direct dependencies, sorted; ``exchanges``, its
    `controlled_spec.md` §6 Exchanges in order, each its ``id`` and its ``keys`` other than
    `id` and `argument` (the argument is the node's own dummy name, and the interval it holds
    is compared after the case is evaluated, `exchange_intervals`)."""
    from tools.orchestration_runtime import (
        DerivationInputsUnresolvable,
        _component_direct_deps,
        _derived_closure_graph,
        _read_deps_yaml,
    )
    from tools.step_rules import load_exchanges
    from tools.workflow_conductor import resolve_node

    try:
        node_key, spec_path = resolve_node(repo_root, spec_ref)
        direct = _component_direct_deps(
            _derived_closure_graph(repo_root, node_key, spec_path), node_key)
        exchanges = load_exchanges(Path(repo_root) / spec_path / "controlled_spec.md")
    # (a malformed Exchanges block is a `StepRulesError`, a `ValueError`)
    except (ValueError, KeyError, OSError, UnicodeError, DerivationInputsUnresolvable) as exc:
        raise ConfigurationRefused(f"method {spec_ref!r}: {exc}") from None
    members = {nk.split("/", 1)[1].split("@", 1)[0]: nk for nk in direct
               if nk.startswith("problem/")}
    deps = (_read_deps_yaml(repo_root, spec_path) or {}).get("dependencies")
    roles = {item["role"]: members.get(str(item.get("problem_id", "")).strip())
             for item in (deps.get("problems") if isinstance(deps, dict) else None) or ()
             if isinstance(item, dict) and "role" in item}
    # A JSON round trip, so that the values compare as the earlier run's record holds them.
    return json.loads(json.dumps({
        "roles": roles,
        "components": sorted(nk for nk in direct if nk not in roles.values()),
        "exchanges": [{"id": e.id, "keys": e.rest} for e in exchanges]},
        sort_keys=True, default=str))


class _Absent:
    def __repr__(self) -> str:
        return "<absent>"


_ABSENT = _Absent()


def _switch_refused(prev: Path, what: str) -> ConfigurationRefused:
    return ConfigurationRefused(
        f"--switch-from {prev}: unavailable: {what}. A switch runs the same physics revision "
        "and experiment with one role's method replaced, the other roles, the direct "
        "components and the exchanges as they were")


def check_switch_files(prev: Path, method: dict[str, Any], coupling: dict[str, Any]
                       ) -> dict[str, Any]:
    """The first stage of `--switch-from` (before the selection; the method's files decide it):
    the earlier run's record names the same physics revision and experiment, binds the same
    roles with exactly one of them to another member, the same direct components, and the same
    exchanges in the same order with the same keys. Returns that record."""
    try:
        rec = json.loads((prev / RUN_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigurationRefused(
            f"--switch-from: {prev / RUN_RECORD} is unreadable ({exc}); a switch names the "
            "output directory of an earlier run of this tool") from None
    theirs = rec.get("method") if isinstance(rec, dict) else None
    was = rec.get("couplings") if isinstance(rec, dict) else None
    if not isinstance(theirs, dict):
        raise _switch_refused(prev, "its record names no method (a run of the base_case form)")
    if not isinstance(was, dict):
        raise _switch_refused(prev, "its record holds no couplings (a run of this tool from "
                              "before --switch-from)")
    # `physics_sha256`: the revision number does not bind the content of physics.md
    for key in ("physics_id", "revision", "physics_sha256", "experiment"):
        if theirs.get(key) != method[key]:
            raise _switch_refused(prev, f"{key} {theirs.get(key)!r} != {method[key]!r}")
    old, new = was.get("roles"), coupling["roles"]
    if not isinstance(old, dict) or set(old) != set(new):
        raise _switch_refused(prev, f"roles {sorted(old) if isinstance(old, dict) else old!r} "
                              f"!= {sorted(new)}")
    changed = sorted(r for r in new if old[r] != new[r])
    if len(changed) != 1:
        raise _switch_refused(prev, f"{len(changed)} roles change ({changed}), not one")
    if was.get("components") != coupling["components"]:
        raise _switch_refused(prev, f"direct components {was.get('components')} != "
                              f"{coupling['components']}")
    old_x = [x for x in was.get("exchanges") or () if isinstance(x, dict)]
    ids = ([x.get("id") for x in old_x], [x["id"] for x in coupling["exchanges"]])
    if ids[0] != ids[1]:
        raise _switch_refused(prev, f"exchanges {ids[0]} != {ids[1]}")
    for a, b in zip(old_x, coupling["exchanges"]):
        ka = a.get("keys") if isinstance(a.get("keys"), dict) else {}
        for key in sorted(set(ka) | set(b["keys"]), key=str):
            # a key stated on one side alone differs, a null value included
            theirs_v, mine_v = (d.get(key, _ABSENT) for d in (ka, b["keys"]))
            if theirs_v is _ABSENT or mine_v is _ABSENT or theirs_v != mine_v:
                raise _switch_refused(prev, f"exchange {b['id']}: {key} {theirs_v!r} != "
                                      f"{mine_v!r}")
    return rec


def exchange_intervals(ir: dict[str, Any], base: str, step: StepInputs | None, plan: Any
                       ) -> dict[str, dict[str, Any]]:
    """exchange id -> the interval its `argument` holds in the evaluated ``base`` case
    (`input_resolution.case_periods`, read off the first `drive.step` entry that runs the case,
    as an exact fraction) and the step count it is (``interval / plan.dt``); both None for an
    exchange without an argument. Empty on a node without Step rules: an exchange with an
    argument needs them (Compile), so such a node's exchanges hold no interval."""
    from tools.input_resolution import Refusal, case_periods
    from tools.primary_evidence import _cases_by_id, drive_model

    if step is None:
        return {}
    inputs = _cases_by_id(ir)[base].get("inputs") or {}
    entry = next((e for e in drive_model(ir).block.step if e.cases is None or base in e.cases),
                 None)
    out: dict[str, dict[str, Any]] = {}
    for exchange in step.exchanges:
        got = case_periods(inputs, {} if entry is None else entry.arguments, (exchange,))
        # the plan read the same values and refused a refusal first
        period = got[0] if not isinstance(got, Refusal) and got else None
        out[exchange.id] = {"interval": None if period is None else str(period),
                            "steps": None if period is None else int(period / plan.dt)}
    return out


def check_switch_intervals(prev: Path, rec: dict[str, Any],
                           exchanges: list[dict[str, Any]]) -> None:
    """The second stage of `--switch-from` (after the evaluation, before anything is written):
    each exchange of this run (``exchanges``, `couplings`' with `exchange_intervals`' interval
    merged in, None for one without) has the earlier run's interval, in seconds. Its step count
    is not compared: it is the interval over this run's step."""
    old = {x.get("id"): x.get("interval") for x in (rec.get("couplings") or {}).get(
        "exchanges") or () if isinstance(x, dict)}
    for now in exchanges:
        if old.get(now["id"]) != now["interval"]:
            raise _switch_refused(prev, f"exchange {now['id']}: interval "
                                  f"{old.get(now['id'])} != {now['interval']}")


class Selection:
    """The certified output a configuration runs on."""

    def __init__(self, node_key: str, profile: Any, ir_ref: str, pipeline_ref: str,
                 binary_id: str, run_id: str, binary: Path, spec_path: str = "") -> None:
        self.node_key = node_key
        self.spec_path = spec_path
        self.profile = profile
        self.ir_ref = ir_ref
        self.pipeline_ref = pipeline_ref
        self.binary_id = binary_id
        self.run_id = run_id
        self.binary = binary


def select_certified(repo_root: Path, spec_ref: str, target_id: str) -> Selection:
    """The node's certified `Validate` output on ``target_id`` (the workflow's resolver), its
    binary present and built at the local site."""
    from tools.host_execution import LOCAL_SITE
    from tools.orchestration_runtime import DerivationResolver
    from tools.target_profile import TargetProfileError, load_target_profile
    from tools.workflow_conductor import resolve_node

    try:
        node_key, spec_path = resolve_node(repo_root, spec_ref)
    except (ValueError, KeyError, OSError) as exc:
        raise ConfigurationRefused(f"spec_ref {spec_ref!r}: {exc}") from None
    try:
        profile = load_target_profile(repo_root, target_id)
    except TargetProfileError as exc:
        raise ConfigurationRefused(f"--target {target_id!r}: {exc}") from None
    sel = DerivationResolver(repo_root, target=profile).select(node_key, "validate")
    if not sel.ok:
        raise ConfigurationRefused(
            f"{node_key} has no certified Validate output on target {target_id}: {sel.reason}")
    spec_id = node_key.split("/", 1)[1].split("@", 1)[0]
    binary_dir = repo_root / str(sel.pipeline_ref) / "binary" / str(sel.binary_id)
    binary = binary_dir / "bin" / f"{spec_id}_runner"
    if not binary.is_file():
        raise ConfigurationRefused(f"the certified binary {binary} is absent")
    try:
        meta = json.loads((binary_dir / "binary_meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigurationRefused(f"{binary_dir}/binary_meta.json is unreadable: {exc}") \
            from None
    env = meta.get("environment") if isinstance(meta, dict) else None
    built = env.get("build_site") if isinstance(env, dict) else None
    where = built.get("site") if isinstance(built, dict) else None
    if where != LOCAL_SITE:
        raise ConfigurationRefused(
            f"binary {sel.binary_id} was built at site {where!r}, not {LOCAL_SITE!r} "
            "(binary_meta.json#environment.build_site): a binary runs at the site that built it, "
            "and this version runs at the local site only")
    return Selection(node_key, profile, str(sel.ir_ref), str(sel.pipeline_ref),
                     str(sel.binary_id), str(sel.run_id), binary, spec_path)


# ----------------------------------------------------------------------------- restart

class RestartSource(NamedTuple):
    """Where a `--restart-from` capture sits: the tool output directory it is in, its kind (the
    capture group: `restart_point` or `final`), and the record it is — the members as the target's
    capture store reads them."""
    run_dir: Path
    kind: str
    point: dict[str, Any]


def _restart_source(capture: Path, base: str, output_format: str) -> RestartSource:
    """The `RestartSource` of a capture path; refuses a path the target's capture store does
    not place as a restart point or the final capture of ``base`` in a run's capture
    directory, and one it cannot read."""
    store = capture_store.store(output_format)
    snaps_label = "<run>/" + "/".join(capture_store.SNAPSHOT_DIR_PARTS) + "/"
    located = store.locate(capture, base)
    if located is None:
        raise ConfigurationRefused(
            f"--restart-from {capture}: no restart source of {base!r} (expected a restart point "
            f"or the final capture of that case under {snaps_label}; a history sample holds "
            "only the variables due at its step, and a run from before restart points were "
            "their own records holds none)")
    snaps, group, step = located
    parts = capture_store.SNAPSHOT_DIR_PARTS
    if tuple(snaps.parts[-len(parts):]) != parts:
        raise ConfigurationRefused(f"--restart-from {capture}: not under {snaps_label}")
    try:
        point = dict(store.read_record(snaps, group, base, step))
    except capture_store.CaptureError as exc:
        raise ConfigurationRefused(f"--restart-from {capture}: {exc.reason}") from None
    return RestartSource(snaps.parents[len(parts) - 1], group, point)


def _session_pids(sid: int) -> list[int]:
    """The live processes of session ``sid``: every `/proc/<pid>/stat` whose session field is
    ``sid`` and whose state is not `Z` (a zombie has exited). The session, not the process
    group, is what holds a launcher's ranks: Open MPI 5 puts each rank in a process group of
    its own, in the launcher's session (measured, issue #865 Part 5). A process that exits
    while the table is read is skipped."""
    pids: list[int] = []
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            with open(f"/proc/{entry.name}/stat", encoding="utf-8", errors="replace") as f:
                stat = f.read()
        except OSError:
            continue
        # the command name may hold spaces and `)`: the fields start after the last `)`
        fields = stat.rpartition(")")[2].split()
        if len(fields) > 3 and fields[0] != "Z" and fields[3] == str(sid):
            pids.append(int(entry.name))
    return pids


def _session_alive(sid: int) -> bool:
    return bool(_session_pids(sid))


def _without_restart(payload: Any) -> Any:
    from tools.runner_ir import RESTART_KEY_PREFIX
    if not isinstance(payload, dict):
        return payload
    return {k: v for k, v in payload.items() if not k.startswith(RESTART_KEY_PREFIX)}


def _selection(method: Any) -> Any:
    """A record's `method` without `physics_path`: the catalog's spelling of the path is not
    what was selected (the pin and `physics_sha256` are)."""
    if not isinstance(method, dict):
        return method
    return {k: v for k, v in method.items() if k != "physics_path"}


def _check_source_record(prev: Path, sel: Selection, binary_sha: str, base: str,
                         overrides: dict[str, Any], payload: dict[str, Any],
                         method: dict[str, Any] | None) -> None:
    """The restart source is an earlier run of this tool on the same node, target, IR, binary
    and configuration — on the method form the same selection (`method`), and of the same form
    — and its case file, its `restart.*` keys aside, is this run's evaluated
    case file (a continuation admits no other `dt`, and this version no other input)."""
    try:
        rec = json.loads((prev / RUN_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigurationRefused(
            f"--restart-from: {prev / RUN_RECORD} is unreadable ({exc}); a restart source is a "
            "capture an earlier run of this tool wrote") from None
    cfg = rec.get("configuration") if isinstance(rec, dict) else None
    sid = rec.get("binary_pgid") if isinstance(rec, dict) else None
    if isinstance(rec, dict) and rec.get("status") == "running" and isinstance(sid, int) \
            and _session_alive(sid):
        raise ConfigurationRefused(
            f"--restart-from: the run at {prev} is still running (its record says `running` and "
            f"session {sid} has a live process): stop it first (kill -TERM {sid}, which a "
            f"launcher passes on to its ranks; if any process of the session remains, "
            f"pkill -KILL -s {sid})")
    try:
        their_case = json.loads((prev / "case_inputs" / f"{base}.json")
                                .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        their_case = None
    mine = {"node_key": sel.node_key, "target_id": sel.profile.target_id,
            "ir_ref": sel.ir_ref, "binary_sha256": binary_sha, "base_case": base,
            "inputs": overrides, "method": _selection(method),
            "case_file": _without_restart(payload)}
    theirs = {"node_key": rec.get("node_key"), "target_id": rec.get("target_id"),
              "ir_ref": rec.get("ir_ref"), "binary_sha256": rec.get("binary_sha256"),
              "base_case": cfg.get("base_case") if isinstance(cfg, dict) else None,
              "inputs": cfg.get("inputs") if isinstance(cfg, dict) else None,
              "method": _selection(rec.get("method")),
              "case_file": _without_restart(their_case)}
    differ = sorted(k for k in mine if mine[k] != theirs[k])
    if differ:
        raise ConfigurationRefused(
            f"--restart-from: the run at {prev} differs from this one in {differ}: a "
            "continuation runs the same node, target, IR, binary and configuration, and on the "
            "method form the same selection")


def _host_scalar(payload: dict[str, Any], binding: Any) -> float | None:
    from tools.primary_evidence import _DERIVED
    if binding.kind == "inputs":
        key = f"inputs.{binding.ref}"
    elif binding.kind == _DERIVED:
        key = f"{_DERIVED}.{binding.ref}"
    else:
        return None
    value = payload.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
        else None


def continuation_payload(ir2: dict[str, Any], base: str, payload: dict[str, Any],
                         capture: Path, point: dict[str, Any], stage: Path
                         ) -> tuple[dict[str, Any], int]:
    """(the continuation's case-file payload, K). ``point`` — the record ``capture`` holds
    (`_restart_source`) — is handed to the continuation writer as the base's restart point at
    K, through a continuation case of ``ir2``, so its refusals are that writer's; ``stage`` (a
    scratch directory) takes the case file it writes."""
    from tools.primary_evidence import (
        CASE_INPUTS_DIRNAME,
        RESTART_DIRNAME,
        STEP_CAPTURE,
        PrimaryEvidenceError,
        _cases_by_id,
        drive_model,
        is_continuation,
        snapshot_schema,
        write_continuation_inputs,
    )
    from tools.spec_input_gates import CASE_ID_TOKEN_RE
    model = drive_model(ir2)
    if model.block.loop is None:
        raise ConfigurationRefused("--restart-from: the node's drive declares no loop; there is "
                                   "no step to continue from")
    doc = point
    step = doc.get(STEP_CAPTURE)
    if not (isinstance(step, (int, float)) and not isinstance(step, bool)
            and float(step).is_integer() and step >= 1):
        raise ConfigurationRefused(
            f"--restart-from {capture}: carries step {step!r}, not an integer >= 1")
    k = int(step)
    loop = model.block.loop
    n_step = _host_scalar(payload, loop["n_step"]) if "n_step" in loop else None
    if n_step is not None and not k < n_step:
        raise ConfigurationRefused(
            f"--restart-from {capture}: step {k} is not below n_step {int(n_step)}: a finished "
            "run is not extended")
    t_start = _host_scalar(payload, loop["t_start"]) if "t_start" in loop else None
    dt = _host_scalar(payload, loop["dt"]) if "dt" in loop else None
    tv = (snapshot_schema(ir2) or {}).get("time_variable")
    t_cap = doc.get(tv.strip()) if isinstance(tv, str) and tv.strip() else None
    if t_start is not None and dt is not None and isinstance(t_cap, (int, float)) \
            and not isinstance(t_cap, bool):
        want = t_start + k * dt
        bound = 4 * float(np.spacing(abs(float(t_cap))))
        if not abs(want - float(t_cap)) <= bound:
            raise ConfigurationRefused(
                f"--restart-from {capture}: t_start + {k} * dt = {want!r} is not the capture's "
                f"{tv.strip()} {t_cap!r} within 4 ulp: the capture is not of this configuration")
    cases = _cases_by_id(ir2)
    cid = next(f"c{i}" for i in range(len(cases) + 1) if f"c{i}" not in cases)
    assert CASE_ID_TOKEN_RE.match(cid)
    # The IR's own continuation cases are dropped: the writer would ask each of them for a
    # restart point of its own, and only this run's is staged.
    ir3 = copy.deepcopy(ir2)
    ir3["case"]["test_case_set"] = [
        c for c in ir3["case"]["test_case_set"] if not is_continuation(c)]
    ir3["case"]["test_case_set"].append({"case_id": cid, "restart": {"from": base, "step": k}})
    try:
        files, refused = write_continuation_inputs(
            ir3, stage, lambda _base, _step: (capture.name, dict(point)))
    except PrimaryEvidenceError as exc:
        raise ConfigurationRefused(f"--restart-from {capture}: {exc}") from None
    if refused or [f.case_id for f in files] != [cid]:
        raise ConfigurationRefused(
            f"--restart-from {capture}: "
            f"{refused.get(cid) or f'the continuation writer wrote {[f.case_id for f in files]}'}")
    written = stage / RESTART_DIRNAME / CASE_INPUTS_DIRNAME / f"{cid}.json"
    return json.loads(written.read_text(encoding="utf-8")), k


# ----------------------------------------------------------------------------- the run

def _check_out(repo_root: Path, out: Path) -> Path:
    out = out.resolve()
    workspace = (repo_root / "workspace").resolve()
    if out == workspace or workspace in out.parents:
        raise ConfigurationRefused(
            f"--out {out} is under {workspace}: the workflow's tree holds certified runs only")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ConfigurationRefused(f"--out {out} exists and is not an empty directory")
    return out


def _run(cmd: list[str], cwd: Path, env: dict[str, str], timeout: float | None,
         started: Any = None) -> tuple[int | None, bool]:
    """(the exit status, None when killed; whether the timeout fired). The child runs in a
    session of its own, and that session is stopped (`_kill`) on the timeout and on any
    exception while it runs (`Terminated`, `KeyboardInterrupt`); once the child exits, what
    is left in its session is killed (a launcher killed from outside leaves its ranks). The signals of `_HELD` are
    blocked from before the fork until the process is bound, so a signal sent then is
    delivered inside the `try` that kills it. ``started(pid)`` is called with the child's pid,
    which is its session's id (and its process group's), before the wait. Raises `OSError`
    when the binary cannot be started."""
    with (cwd / "stdout.txt").open("wb") as out, (cwd / "stderr.txt").open("wb") as err:
        signal.pthread_sigmask(signal.SIG_BLOCK, _HELD)
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=out, stderr=err,
                                    start_new_session=True,
                                    preexec_fn=_unhold)  # noqa: PLW1509 (one thread)
        except BaseException:
            _unhold()
            raise
        try:
            _unhold()   # a signal held since the fork is delivered here, inside the try
            if started is not None:
                started(proc.pid)
            rc = proc.wait(timeout=timeout)
            # A launcher that dies from outside (a `kill -9`, the OOM killer) leaves its ranks
            # running in the session; the record must not say the run ended while they do.
            _kill_session(proc.pid)
            return rc, False
        except subprocess.TimeoutExpired:
            _kill(proc)
            return None, True
        except BaseException:
            _kill(proc)
            raise


#: How long `_kill` waits for the session leader to end on SIGTERM before it kills what is
#: left (a launcher passes SIGTERM on to its ranks and removes its session directory, which a
#: launcher killed outright leaves behind).
_TERM_GRACE_SEC = 10.0


def _kill(proc: subprocess.Popen) -> None:
    """Stop the child's session: SIGTERM to the leader (``proc``, the binary or its launcher),
    a bounded wait, then SIGKILL to every process left in the session, then the leader's
    reaping. The leader goes first so that a launcher stops starting ranks before the session
    is read, and so that it cleans up after them (a launcher killed outright leaves its
    session directory behind). The signals of `_HELD` are blocked meanwhile, so a second
    Ctrl-C does not leave the session half stopped."""
    signal.pthread_sigmask(signal.SIG_BLOCK, _HELD)
    try:
        try:
            proc.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=_TERM_GRACE_SEC)
        except subprocess.TimeoutExpired:
            pass
        _kill_session(proc.pid)
        proc.wait()
    finally:
        _unhold()


def _kill_session(sid: int) -> None:
    """SIGKILL every live process of session ``sid`` (`_session_pids`)."""
    for pid in _session_pids(sid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _launch(repo_root: Path, profile: Any) -> Any:
    """The launch shape of the target at the site `sites.yaml` maps it to, as a run's; refused
    when that site is not the local one or cannot run the target."""
    from tools.execution_sites import SitesConfigError, load_sites
    from tools.host_execution import LaunchUnavailable, launch_shape
    from tools.target_profile import TargetProfileError
    try:
        site = load_sites(repo_root).site_for(profile.target_id)
    except (SitesConfigError, TargetProfileError) as exc:
        raise ConfigurationRefused(f"sites.yaml: {exc}") from None
    if not site.is_local:
        raise ConfigurationRefused(
            f"target {profile.target_id} runs at site {site.site_id} (sites.yaml): this version "
            "runs at the local site only")
    try:
        # the certified shape (no other is offered), without the device trace: a person's run
        # certifies nothing, and nothing reads a trace of it
        return launch_shape(profile, site, device_trace=False)
    except LaunchUnavailable as exc:
        raise ConfigurationRefused(f"target {profile.target_id}: {exc}") from None


def distribution_refusal(ir: dict[str, Any], ir2: dict[str, Any], base: str,
                         grid: tuple[int, int], problem: bool) -> str | None:
    """Why the overridden case (``base`` of ``ir2``) cannot run on the process grid ``grid``
    the way the driver will run it, or None. The driver decides split or replicate by the
    table Build rendered for the certified IR (``ir``), keyed by case id and grid, and the
    run is the base's id; `distribute_plan` is the function that table was drawn with.

    1. The base is split and the overridden case is not: the driver would split a case whose
       inputs no longer admit it, and the kernel's guard would stop it with a false
       "refused the configuration". The reason names, per axis, the condition that fails.
       The other way round (base replicated, run splittable) is not refused: the driver
       replicates it, and every rank computes the whole case.
    2. On a `problem` node (``problem``) whose case is split: an axis that declares `ghost`
       and is split over more than one rank whose smallest block (`cells // p`, the
       remainder going to the leading ranks) is narrower than the ghost width. A problem
       exchanges its halo between neighbouring blocks, and such a run stops at start (the
       kernel's guard where it has one, else the harness). A component is not refused: its margin is sliced from the global array.

    Neither is reached without a launcher: the grid is then (1, 1) and no case is split."""
    from tools.primary_evidence import _cases_by_id
    from tools.runner_ir import _case_int, distribute_plan, drive_distribute_axes
    if not _split(ir, base, grid):
        return None
    case = _cases_by_id(ir2)[base]
    axes = drive_distribute_axes(ir2)
    if not distribute_plan(ir2, case, grid):
        why: list[str] = []
        for k, axis in enumerate(axes):
            cells = _case_int(case, axis.cells)
            ghost = _case_int(case, axis.ghost) if axis.ghost is not None else None
            # a ghost that is not an integer is refused before, as a type change
            if cells is None or cells < grid[k] * axis.min_block:
                why.append(f"axis {axis.name}: inputs.{axis.cells} = "
                           f"{_case_input_text(case, axis.cells)} is below {grid[k]} rank(s) "
                           f"x min_block {axis.min_block}")
            elif axis.extended is not None and \
                    _case_int(case, axis.extended) != cells + 2 * ghost:
                why.append(f"axis {axis.name}: inputs.{axis.extended} = "
                           f"{_case_input_text(case, axis.extended)} is not inputs.{axis.cells} "
                           f"+ 2 * inputs.{axis.ghost} = {cells + 2 * ghost}"
                           f" (override inputs.{axis.extended} too)")
        return (f"on the certified process grid {list(grid)} the base case {base} is split, and "
                f"the overridden case cannot be ({'; '.join(why)}): the driver splits by the "
                "base's row of the table Build rendered, so this configuration is not run; "
                "override a base case that is replicated on that grid, or run it on a target "
                "without a launcher")
    if not problem:
        return None
    for k, axis in enumerate(axes):
        ghost = _case_int(case, axis.ghost) if axis.ghost is not None else None
        if ghost is None or grid[k] <= 1:
            continue
        block = int(_case_int(case, axis.cells)) // grid[k]
        if block < ghost:
            return (f"axis {axis.name}: the smallest block, inputs.{axis.cells} // {grid[k]} = "
                    f"{block}, is narrower than the ghost width inputs.{axis.ghost} = {ghost} "
                    "on the certified process grid "
                    f"{list(grid)}: a problem exchanges its halo between neighbouring blocks, "
                    "and such a run stops at start (the kernel's guard, or the harness)")
    return None


def _case_input_text(case: dict[str, Any], path: str | None) -> str:
    from tools.runner_ir import _case_input
    return repr(_case_input(case, path)) if path is not None else "None"


def _split(ir: dict[str, Any], base: str, grid: tuple[int, int]) -> bool:
    """Whether the driver splits ``base`` on ``grid``: the base's row of Build's table."""
    from tools.primary_evidence import _cases_by_id
    from tools.runner_ir import distribute_plan
    return distribute_plan(ir, _cases_by_id(ir)[base], grid)


def _observed_parallelism(out: Path) -> Any:
    """`<out>/perf.json#parallelism` as the harness wrote it, or None when it is absent or
    unreadable. Recorded, not compared: no certification reads this run."""
    try:
        doc = json.loads((out / "perf.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc.get("parallelism") if isinstance(doc, dict) else None


def result_states(ir: dict[str, Any], base: str) -> list[str]:
    """The states the result dummies of the entries that run ``base`` are bound to (`init` and
    the `step` entries of its case, `DriveBlock.entries_for`): `result: ok` with
    `arguments.ok: state.status` names `status`."""
    from tools.primary_evidence import drive_model
    names: list[str] = []
    for entry in drive_model(ir).block.entries_for(base):
        binding = entry.arguments.get(entry.result)
        if binding is not None and binding.kind == "state" and binding.ref not in names:
            names.append(binding.ref)
    return names


def _kernel_outcome(ir: dict[str, Any], out: Path, base: str,
                    output_format: str) -> tuple[Any, str | None]:
    """(the final capture's step, None when the run reached its end, else why not): a final
    capture must exist, and every state an entry's result dummy is bound to in this case
    (`result_states`) must be in it and true. A kernel that refused the configuration exits 0
    and leaves its result false, with fewer steps than planned. A logical `out` that is not an
    entry's result (a convergence flag) is not read."""
    try:
        doc = capture_store.store(output_format).read_record(
            capture_store.snapshot_dir(out), capture_store.FINAL, base)
    except capture_store.CaptureError as exc:
        return None, f"no readable final capture ({exc})"
    names = result_states(ir, base)
    step = doc.get("step")
    missing = [n for n in names if n not in doc]
    if missing:
        return step, f"the final capture holds no {', '.join(missing)}"
    false = [n for n in names if doc[n] != 1]
    if false:
        return step, (f"the kernel refused the configuration: {', '.join(false)} false in the "
                      f"final capture, at step {step!r}")
    return step, None


def kept_records(out: Path, base: str, output_format: str) -> dict[str, Any] | None:
    """What a run that did not reach its end kept, as the target's capture store reads it: the
    steps of the restart points that read (one a kill cut short is no restart point:
    `--restart-from` refuses it) and the rows of its series up to where they stop being
    readable in order; None when the capture directory cannot be read at all (an `OSError`
    from it), so that the run record is still written."""
    store = capture_store.store(output_format)
    snaps = capture_store.snapshot_dir(out)
    try:
        rows, last = store.read_series_prefix(snaps, base)
        points = []
        for step in store.restart_point_steps(snaps, base):
            try:
                store.read_record(snaps, capture_store.RESTART_POINT, base, step)
            except capture_store.CaptureError:
                continue
            points.append(step)
    except OSError:
        return None
    return {"restart_points": points,
            "series": {"rows": max((len(v) for v in rows.values()), default=0),
                       "last_step": last}}


def run_configuration(repo_root: Path, spec_ref: str | None, target_id: str, config: Path,
                      out: Path,
                      restart_from: Path | None = None, timeout_sec: float | None = None,
                      switch_from: Path | None = None) -> int:
    """The tool (module docstring). Raises `ConfigurationRefused` before anything runs."""
    from tools.primary_evidence import (
        CASE_INPUTS_DIRNAME,
        CASES_ARGUMENT_BASENAME,
        ContinuationFile,
        _write_case_files,
        continuation_start_violation,
    )
    repo_root = Path(repo_root).resolve()
    out = _check_out(repo_root, Path(out))
    cfg = read_configuration(Path(config))
    overrides, config_text = cfg.overrides, cfg.text
    method: dict[str, Any] | None = None
    coupling: dict[str, Any] | None = None
    switched: dict[str, Any] | None = None
    if switch_from is not None and restart_from is not None:
        raise ConfigurationRefused(
            "--switch-from and --restart-from are both given: a continuation runs the "
            "configuration of the run it continues, and a switch runs another method")
    if switch_from is not None and cfg.method is None:
        raise ConfigurationRefused(
            "--switch-from is given with a configuration of the base_case form: a switch "
            "replaces a method of a physics revision, which the method form names")
    if cfg.method is not None:
        if spec_ref is not None:
            raise ConfigurationRefused(
                f"spec_ref {spec_ref!r} is given with a configuration of the method form: the "
                "method names the node")
        spec_ref, base, method = resolve_method(repo_root, cfg.method)
        coupling = couplings(repo_root, spec_ref)
        if switch_from is not None:
            switched = check_switch_files(Path(switch_from).resolve(), method, coupling)
    elif spec_ref is None:
        raise ConfigurationRefused(
            "a configuration with a base_case runs on the node a spec_ref names; none is given")
    else:
        base = str(cfg.base_case)
    sel = select_certified(repo_root, spec_ref, target_id)
    ir_path = repo_root / sel.ir_ref / "spec.ir.yaml"
    try:
        ir = yaml_cache.safe_load(ir_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConfigurationRefused(f"the certified IR {ir_path} is unreadable: {exc}") from None
    if not isinstance(ir, dict) or not isinstance(ir.get("drive"), dict):
        raise ConfigurationRefused(
            f"{sel.node_key}: the certified IR declares no drive; a configuration overrides the "
            "inputs of a driven node's case")
    step = step_inputs(repo_root, sel.spec_path)
    if step is None and cfg.dt is not None:
        raise ConfigurationRefused(
            f"dt {cfg.dt!r} is given, and {sel.node_key} states no Step rules "
            "(controlled_spec.md §6): its step is the case's, set through the inputs its "
            "drive reads")
    ir2, payload, plan = evaluate_configuration(ir, base, overrides, step, cfg.dt)
    if coupling is not None:
        intervals = exchange_intervals(ir2, base, step, plan)
        for x in coupling["exchanges"]:
            x.update(intervals.get(x["id"], {"interval": None, "steps": None}))
        if switched is not None:
            check_switch_intervals(Path(switch_from).resolve(), switched,
                                   coupling["exchanges"])
    from tools.runner_ir import distribute_grids
    # the certified grid, the first the table Build rendered lists; (1, 1) without a launcher
    grid = distribute_grids(sel.profile.doc)[0]
    why_not = distribution_refusal(ir, ir2, base, grid, sel.node_key.startswith("problem/"))
    if why_not is not None:
        raise ConfigurationRefused(why_not)
    binary_sha = _sha256(sel.binary)
    launch = _launch(repo_root, sel.profile)
    # the captures are written and read in the target's output format
    output_format = sel.profile.output_format

    restart: dict[str, Any] | None = None
    cont: ContinuationFile | None = None
    if restart_from is not None:
        capture = Path(restart_from).resolve()
        source = _restart_source(capture, base, output_format)
        prev, kind = source.run_dir, source.kind
        _check_source_record(prev, sel, binary_sha, base, overrides, payload, method)
        with tempfile.TemporaryDirectory(prefix="run_configuration_") as stage:
            payload, k = continuation_payload(ir2, base, payload, capture, source.point,
                                              Path(stage))
        restart = {"source": str(capture), "source_kind": kind, "sha256": _sha256(capture),
                   "step": k, "source_run": str(prev)}
        # the start check compares the run's initial capture with the capture itself
        cont = ContinuationFile(base, base, k, source.point,
                                out / CASE_INPUTS_DIRNAME / f"{base}.json")
    # nothing is written under <out> before every refusal has had its turn
    out.mkdir(parents=True, exist_ok=True)
    _write_case_files({base: payload}, out / CASE_INPUTS_DIRNAME)
    # the directories the host-rendered driver opens its captures in
    for parts in capture_store.run_dirs(output_format):
        out.joinpath(*parts).mkdir(parents=True, exist_ok=True)

    # the launcher with the certified shape's ranks, when the target's backend declares one
    cmd = [*launch.argv_prefix, str(sel.binary), "--cases", str(out / CASES_ARGUMENT_BASENAME),
           base]
    # The closure's external libraries (issue #644): their directories ahead of the inherited
    # loader path, as the certifying run had them; recorded as the directories alone.
    from tools import external_library as xl
    try:
        built = json.loads((sel.binary.parent.parent / "binary_meta.json").read_text())
    except (OSError, ValueError):
        built = None
    library_dirs = xl.built_library_dirs(built)
    env = {**os.environ, **launch.env, **xl.loader_env(sel.profile, library_dirs, os.environ)}
    record: dict[str, Any] = {
        "statement": NOT_A_CERTIFICATION,
        "node_key": sel.node_key, "target_id": sel.profile.target_id,
        "target_sha256": sel.profile.sha256, "ir_ref": sel.ir_ref,
        "pipeline_ref": sel.pipeline_ref, "binary_id": sel.binary_id,
        "validate_run_id": sel.run_id, "binary": str(sel.binary), "binary_sha256": binary_sha,
        "configuration": {"base_case": base, "inputs": overrides, "dt": cfg.dt,
                          "file": str(Path(config).resolve()), "text": config_text},
        "plan": None if plan is None else {
            "dt": str(plan.dt), "n_step": plan.n_step,
            "event_steps": {str(t): k for t, k in plan.event_steps.items()}},
        "method": method, "couplings": coupling,
        "switch_from": None if switched is None else {
            "run": str(Path(switch_from).resolve()), "node_key": switched.get("node_key"),
            "roles": switched["couplings"]["roles"], "result": "matched"},
        "restart": restart, "command": cmd, "launch_env": dict(sorted(launch.env.items())),
        "execution": {"site": launch.site, "shape": sel.profile.certified_shape.record(),
                      "grid": list(grid),
                      "distributed": _split(ir, base, grid), "observed": None},
        "library_dirs": list(library_dirs),
        "cwd": str(out), "timeout_sec": timeout_sec, "started_at": _now(),
        "status": "running", "exit_status": None, "timed_out": False, "start_check": None,
        "final_step": None, "kernel": None, "binary_pgid": None,
    }
    previous = {s: signal.signal(s, _raise_terminated) for s in _TERMINATING}
    try:
        _write_json(out / RUN_RECORD, record)

        def started(pid: int) -> None:
            record["binary_pgid"] = pid
            _write_json(out / RUN_RECORD, record)

        try:
            rc, timed_out = _run(cmd, out, env, timeout_sec, started)
        except OSError as exc:
            record.update(status="not_started", finished_at=_now(), error=str(exc))
            _write_json(out / RUN_RECORD, record)
            return EXIT_REFUSED
        record.update(exit_status=rc, timed_out=timed_out, finished_at=_now())
        record["execution"]["observed"] = _observed_parallelism(out)
        failed = rc != 0
        if failed:
            record["kept"] = kept_records(out, base, output_format)
        if not failed:
            record["final_step"], why = _kernel_outcome(ir, out, base, output_format)
            record["kernel"] = why or "reached its end"
            failed = why is not None
        if not failed and cont is not None:
            why = continuation_start_violation(ir2, out, cont, output_format)
            record["start_check"] = why or "held"
            failed = why is not None
        record["status"] = "failed" if failed else "ok"
        _write_json(out / RUN_RECORD, record)
        return EXIT_RAN_FAILED if failed else 0
    except (Terminated, KeyboardInterrupt) as exc:
        # Whatever was recorded before the signal is kept; the status says the tool was
        # stopped before it finished judging the run.
        record.update(status="interrupted", finished_at=_now(),
                      signal=exc.signum if isinstance(exc, Terminated) else int(signal.SIGINT),
                      kept=kept_records(out, base, output_format))
        _write_json(out / RUN_RECORD, record)
        raise
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="run_configuration.py",
        epilog="The refusals, the record and the exit status are stated in the module "
               "docstring (python3 -c 'import tools.run_configuration as m; print(m.__doc__)').",
        description="Run a person-written configuration (a certified case plus overrides of "
                    "its numeric inputs) on a node's certified binary. Operator-only; the run "
                    "is not a certification. See the module docstring and docs/RUNBOOK.md.")
    ap.add_argument("spec_ref", nargs="?", default=None,
                    help="the node's spec directory, as run_workflow.py takes it; not given "
                         "with a configuration of the method form, whose method names the node")
    ap.add_argument("--target", required=True, help="the target profile id (spec/targets/)")
    ap.add_argument("--config", required=True, type=Path,
                    help="YAML: base_case: <case_id>, inputs: {<dotted path>: <number>}, "
                         "[dt: \"<decimal>\"]; or physics: {physics_id, revision}, experiment, "
                         "method, [case], [inputs], [dt]. dt is the explicit step, on a node "
                         "whose controlled_spec.md §6 states Step rules only")
    ap.add_argument("--out", required=True, type=Path,
                    help="a new or empty directory outside workspace/")
    ap.add_argument("--restart-from", type=Path, default=None,
                    help="a restart point (or final capture) an earlier run of this tool wrote "
                         "for the same configuration: continue from it")
    ap.add_argument("--switch-from", type=Path, default=None,
                    help="the output directory of an earlier method-form run of this tool: "
                         "check that this configuration runs the same physics revision and "
                         "experiment with one role's method replaced (the other roles, the "
                         "direct components and the exchanges, intervals included, as they "
                         "were); it carries nothing over")
    ap.add_argument("--timeout-sec", type=float, default=None,
                    help="kill the run after this many seconds (default: no bound)")
    ap.add_argument("--repo-root", type=Path, default=Path("."),
                    help="the Project root (default: the working directory)")
    a = ap.parse_args(argv)
    if a.timeout_sec is not None and not (math.isfinite(a.timeout_sec) and a.timeout_sec > 0):
        ap.error("--timeout-sec must be a positive number")
    try:
        rc = run_configuration(a.repo_root, a.spec_ref, a.target, a.config, a.out,
                               a.restart_from, a.timeout_sec, a.switch_from)
    except ConfigurationRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except Terminated as exc:
        print(f"terminated by signal {exc.signum}: the run's session was stopped",
              file=sys.stderr)
        return 128 + exc.signum
    except KeyboardInterrupt:
        print("interrupted: the run's session was stopped", file=sys.stderr)
        return 128 + int(signal.SIGINT)
    record = json.loads((a.out.resolve() / RUN_RECORD).read_text(encoding="utf-8"))
    print(f"{record['status']}: exit {record['exit_status']}"
          + (" (timed out)" if record["timed_out"] else "")
          + (f"; {record['error']}" if record.get("error") else "")
          + (f"; kernel: {record['kernel']}" if record.get("kernel") else "")
          + (f"; start check: {record['start_check']}" if record["start_check"] else "")
          + f"; record {a.out.resolve() / RUN_RECORD}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
