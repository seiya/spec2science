"""The `generate.generate` producer's self-test (issue #788 §1) — the harness shape's alone
since issue #816 W-2c: what it measures, what it reads, and what makes a submission acceptable.

A `workshop leaf` producing a bundle asks the host to `self_test` its tree
(`workshop_wrapper._op_self_test`): the host reads the tree ONCE, builds the candidate from
what it read, runs every public case of the IR the host seeded — the continuation cases in a
second pass, as `Validate.execute` runs them — and the leaf's own development cases
(`dev_cases.yaml`), and evaluates the public tests and the development tests apart, each with
the host predicates `Validate.execute` folds into its verdict. One row per call is appended to
the lineage record's `self_test.jsonl`, which the leaf cannot write.

The submission is acceptable (`submission_finding`) only when the LAST call succeeded and its
inputs equal the inputs the submitted snapshot gives (`self_test_inputs`, computed by one
function from the same members both times). The leaf gets closer to reporting its task done by
each of these, which is what the check closes: submitting without building or testing; passing
a subset of the cases; testing a binary or captures of an earlier tree; editing after the test;
and not testing again after the host's own inputs (the IR it seeded, the staged dependency
closure, the toolchain) moved.

What this module reads is data the conductor froze (`WrapperContext`); it calls no conductor
method. Neutral core (`docs/BACKEND_BOUNDARY.md`): every toolchain fact is a frozen value.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from tools import yaml_cache

#: The version of the self-test contract: what the operation measures and what makes a
#: submission acceptable. A member of every recorded row's inputs.
SELF_TEST_VERSION = 1

#: The tree file holding the leaf's development cases: a producer output (reserved, so no
#: bundle file may take the name; snapshotted and carried into a cold reuse like the manifest),
#: never a bundle file.
DEV_CASES_NAME = "dev_cases.yaml"

#: The lineage record file a call appends its row to.
RECORD_NAME = "self_test.jsonl"

#: The category a submission the self-test does not cover is refused under.
SELF_TEST_UNMET = "self_test_unmet"

#: The key of a development case naming the public base case whose `drive` entry runs it.
DRIVE_AS_KEY = "drive_as"

#: The top-level keys `dev_cases.yaml` may hold.
_DEV_KEYS = frozenset({"cases", "tests", "predicates"})


def _sha(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# --- the inputs -------------------------------------------------------------------------


def closure_digest(closure_dir: Path, names: Iterable[str]) -> str:
    """The staged dependency closure the build reads, by name and content."""
    return _sha(_canonical(sorted(
        (name, _sha((Path(closure_dir) / name).read_bytes())) for name in names)))


def self_test_inputs(*, document: Mapping[str, Any], control_text: str,
                     seed_texts: Iterable[tuple[str, str]], dev_text: str | None,
                     closure: str, environment: str) -> dict[str, Any]:
    """What a self-test measured, as `{digest, parts}`: the candidate (the assembled bundle
    document, every file's text included), the control file derived from it, the seeds the
    host placed (the IR the public cases come from, the runner, the headers), the leaf's
    development cases (None when it wrote none), the staged dependency closure, the
    toolchain and external-library identity, and the contract version. `build_overrides`
    (host constants holding paths) are not a member. One function for the call and the
    submission check, so the two cannot disagree on a member."""
    parts = {
        "candidate": _sha(_canonical(document)),
        "control_file": _sha(control_text),
        "seeds": _sha(_canonical(sorted(seed_texts))),
        "dev_cases": None if dev_text is None else _sha(dev_text),
        "closure": closure,
        "environment": _sha(environment),
        "self_test_version": SELF_TEST_VERSION,
    }
    return {"digest": _sha(_canonical(parts)), "parts": parts}


# --- the development cases --------------------------------------------------------------


class DevCases:
    """The parsed `dev_cases.yaml`: the cases (without `drive_as`), the base each one that
    names one is driven as, the tests and the predicates."""

    def __init__(self, cases: list[dict[str, Any]], drive_as: dict[str, str],
                 tests: list[dict[str, Any]], predicates: list[dict[str, Any]]) -> None:
        self.cases = cases
        self.drive_as = drive_as
        self.tests = tests
        self.predicates = predicates

    @property
    def case_ids(self) -> list[str]:
        return [str(c["case_id"]).strip() for c in self.cases]


def read_dev_text(root: Path) -> tuple[str | None, str | None]:
    """`(text, finding)` of `root`'s `dev_cases.yaml`: `(None, None)` when there is none."""
    from tools.workshop_tree import read_regular_file_under

    raw, why = read_regular_file_under(Path(root), PurePosixPath(DEV_CASES_NAME))
    if raw is None:
        return (None, None) if why == "does not exist" else (None, f"{DEV_CASES_NAME} {why}")
    try:
        return raw.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, f"{DEV_CASES_NAME} is not UTF-8"


def run_ir(public_ir: Mapping[str, Any], dev: DevCases) -> dict[str, Any]:
    """The IR the development run reads and is checked as: the public IR with the development
    cases appended to `case.test_case_set`, each added to the `drive.step` entry that runs its
    `drive_as` base when `drive.step` is a list (a host-rendered runner selects a list entry by
    case id), and the development tests and predicates appended to the public ones — so every
    rule `TestContract.static` holds the IR's cases and tests to holds of the development ones beside
    them, and no public case loses the tests a rule asks of it."""
    ir = copy.deepcopy(dict(public_ir))
    case = ir.setdefault("case", {})
    case["test_case_set"] = [*(case.get("test_case_set") or []), *copy.deepcopy(dev.cases)]
    drive = ir.get("drive")
    steps = drive.get("step") if isinstance(drive, dict) else None
    if isinstance(steps, list):
        for entry in steps:
            listed = entry.get("cases") if isinstance(entry, dict) else None
            if not isinstance(listed, list):
                continue
            entry["cases"] = [*listed, *(cid for cid in dev.case_ids
                                         if dev.drive_as.get(cid) in listed)]
    io_contract = ir.setdefault("io_contract", {})
    io_contract["tests"] = [*(io_contract.get("tests") or []), *copy.deepcopy(dev.tests)]
    io_contract["predicates"] = [*(io_contract.get("predicates") or []),
                                 *copy.deepcopy(dev.predicates)]
    return ir


def dev_judging_ir(run: Mapping[str, Any], dev: DevCases) -> dict[str, Any]:
    """The run IR with `io_contract.tests` / `io_contract.predicates` the development ones
    alone: what the development verdict is evaluated with, so it judges the development tests
    and nothing a public test asks."""
    ir = copy.deepcopy(dict(run))
    ir["io_contract"]["tests"] = copy.deepcopy(dev.tests)
    ir["io_contract"]["predicates"] = copy.deepcopy(dev.predicates)
    return ir


def parse_dev_cases(text: str, public_ir: Mapping[str, Any], *,
                    spec_kind: str | None) -> DevCases | list[str]:
    """The development cases `text` declares, checked by `check_case_subset` — or the
    findings. The format is a subset of the IR: `cases` (`case.test_case_set` entries; on an
    IR whose `drive.step` is a list, each with `drive_as: <public base case_id>`, naming the
    entry that runs it), `tests` (`io_contract.tests` entries) and `predicates`
    (`io_contract.predicates` entries)."""
    try:
        loaded = yaml_cache.safe_load(text)
    except yaml.YAMLError as exc:
        return [f"{DEV_CASES_NAME} is not valid YAML: {exc}"]
    if not isinstance(loaded, dict) or not set(loaded) <= _DEV_KEYS:
        return [f"{DEV_CASES_NAME} must be a mapping of {sorted(_DEV_KEYS)}"]
    return check_case_subset(loaded.get("cases") or [], loaded.get("tests") or [],
                             loaded.get("predicates") or [], public_ir,
                             spec_kind=spec_kind, name=DEV_CASES_NAME)


def check_case_subset(raw_cases: Any, tests: Any, predicates: Any,
                      public_ir: Mapping[str, Any], *, spec_kind: str | None, name: str,
                      noun: str = "development",
                      judging_inputs: Mapping[str, Mapping[str, Any]] | None = None,
                      ) -> DevCases | list[str]:
    """Cases, tests and predicates added to `public_ir` (the development cases, and the
    private suite's, `tools/private_suite.py`), checked by the checkers `TestContract.static` runs
    on a case, a test and a predicate (`validate_pipeline_semantics._validate_tests_and_predicates`)
    over the run IR (`run_ir`) — or the findings, each prefixed with `name` (and calling the
    added cases and tests `noun` ones where a finding names them). The checkers are
    handed the added cases as the cases an added test may target, so a test of a public case
    is refused, and the run IR's duplicate-id check refuses a case id a public case holds. An
    added test's id is new, so a row names one test, and an added case is no continuation.

    `judging_inputs` (case_id -> a mapping of input names) is added to those cases' `inputs`
    for the predicate check alone: values the judging IR carries and the run IR does not (the
    private suite's `reference`), so a predicate may read them and the case inputs the
    candidate is handed are evaluated without them."""
    from tools.primary_evidence import (
        PrimaryEvidenceError,
        _has_drive,
        base_case_ids,
        drive_violations,
        evaluate_case_inputs,
        is_continuation,
        predicate_schema_context,
        quantity_violations,
        snapshot_schema,
        validate_primary_predicate_schema,
    )
    from tools.runner_ir import RenderError, case_ids
    from tools.verdict_evaluator import validate_tests_schema

    if not (isinstance(raw_cases, list) and isinstance(tests, list)
            and isinstance(predicates, list)):
        return [f"{name}: cases, tests and predicates must each be a list"]
    findings: list[str] = []
    public_ids = set(base_case_ids(dict(public_ir)))
    drive = public_ir.get("drive")
    list_form = isinstance(drive, dict) and isinstance(drive.get("step"), list)
    cases: list[dict[str, Any]] = []
    drive_as: dict[str, str] = {}
    for index, raw in enumerate(raw_cases):
        where = f"{name}: cases[{index}]"
        if not isinstance(raw, dict) or not isinstance(raw.get("case_id"), str):
            findings.append(f"{where} must be a mapping with a case_id")
            continue
        cid = raw["case_id"].strip()
        base = raw.get(DRIVE_AS_KEY)
        if (base is not None or list_form) and not (
                isinstance(base, str) and base.strip() in public_ids):
            findings.append(f"{where} ({cid}): {DRIVE_AS_KEY} must name a public case of "
                            f"spec.ir.yaml that is no continuation ({sorted(public_ids)}); "
                            f"it is required when drive.step is a list")
            continue
        if is_continuation(raw):
            # The development cases run in one first pass, which writes no case file for a
            # continuation: the leaf's binary would fail on a case it was never handed.
            findings.append(f"{where} ({cid}): a {noun} case is no continuation case "
                            f"(the {noun} cases run in the first pass only)")
            continue
        case = {k: copy.deepcopy(v) for k, v in raw.items() if k != DRIVE_AS_KEY}
        cases.append(case)
        if isinstance(base, str):
            drive_as[cid] = base.strip()
    if findings:
        return findings
    dev = DevCases(cases, drive_as, tests, predicates)
    ir = run_ir(public_ir, dev)
    try:
        case_ids(ir)
    except RenderError as exc:
        findings.append(f"{name}: {exc}")
    dev_ids = set(dev.case_ids)
    public_test_ids = {str(t.get("test_id")).strip()
                       for t in ((public_ir.get("io_contract") or {}).get("tests") or [])
                       if isinstance(t, dict)}
    test_ids = [str(t["test_id"]).strip() for t in tests
                if isinstance(t, dict) and isinstance(t.get("test_id"), str)
                and t["test_id"].strip()]
    clash = sorted(set(test_ids) & public_test_ids)
    if clash:
        findings.append(f"{name}: test_id(s) {clash} are public tests'; a "
                        f"{noun} test needs an id of its own")
    for msg in validate_tests_schema(tests, case_ids=dev_ids, test_ids=test_ids):
        findings.append(f"{name}: {msg}")
    if spec_kind and _has_drive(ir):
        for msg in drive_violations(ir, kind=spec_kind):
            findings.append(f"{name}: {msg}")
    else:
        try:
            evaluate_case_inputs(ir)
        except PrimaryEvidenceError as exc:
            findings.append(f"{name}: the case inputs do not evaluate ({exc})")
    dev_by_id = {str(c["case_id"]).strip(): c for c in cases}
    for cid, extra in (judging_inputs or {}).items():
        if cid in dev_by_id:
            case = copy.deepcopy(dev_by_id[cid])
            inputs = case.get("inputs")
            case["inputs"] = {**(inputs if isinstance(inputs, dict) else {}),
                              **copy.deepcopy(dict(extra))}
            dev_by_id[cid] = case
    context = predicate_schema_context(ir)
    for msg in validate_primary_predicate_schema(
            predicates, case_ids=dev_ids, test_ids=test_ids, schema=snapshot_schema(ir),
            cases=dev_by_id,
            test_target_cases={str(t["test_id"]).strip(): [str(c) for c in t["target_cases"]]
                               for t in tests if isinstance(t, dict)
                               and isinstance(t.get("test_id"), str)
                               and isinstance(t.get("target_cases"), list)},
            **context):
        findings.append(f"{name}: {msg}")
    reads = context["reads"]
    if reads is None and not _has_drive(ir):
        reads = set()
    for msg in quantity_violations(tests, predicates, reads):
        findings.append(f"{name}: {msg}")
    return findings or dev


# --- the evaluation ---------------------------------------------------------------------


def evaluate(ir: Mapping[str, Any], shape_dir: Path, output_format: str,
             origin: str) -> tuple[list[dict[str, Any]], str | None]:
    """The host's verdict over one run directory's captures, per test, as rows
    `{test_id, origin, expected, status, evaluated}` — the evaluation `Validate.execute` folds
    into its verdict (`case_execution.shape_verdict`), with no comparand — or `([], why)` when
    it cannot be evaluated (a malformed test or predicate: the exception's text)."""
    from tools.primary_evidence import evaluate_primary_predicates
    from tools.verdict_evaluator import evaluate_verdict

    tests = ((ir.get("io_contract") or {}).get("tests")) or []
    try:
        doc = evaluate_verdict(tests, evaluate_primary_predicates(
            dict(ir), shape_dir, output_format=output_format))
    except Exception as exc:  # noqa: BLE001 - every failure is the leaf's feedback
        return [], f"{type(exc).__name__}: {exc}"
    if not doc["per_test"]:
        return [], "no test to evaluate"
    # Lower-cased as `evaluate_verdict` folds the status, so `PASS` is at `pass`.
    expected = {str(t.get("test_id")).strip():
                str(t.get("expected_outcome") or "").strip().lower()
                for t in tests if isinstance(t, dict)}
    rows = []
    for entry in doc["per_test"]:
        evaluated = [
            {k: e.get(k) for k in ("case", "value", "rhs", "satisfied", "reason", "error")
             if e.get(k) is not None}
            for rec in entry["basis"]["predicates"] if not rec.get("satisfied")
            for e in (rec.get("evaluated") or []) if not e.get("satisfied")]
        rows.append({"test_id": entry["test_id"], "origin": origin,
                     "expected": expected.get(entry["test_id"]), "status": entry["status"],
                     **({"evaluated": evaluated[:8]} if evaluated else {})})
    return rows, None


# --- the record and the submission check ------------------------------------------------


def last_row(record_dir: Path) -> dict[str, Any] | None:
    """The last row of the lineage record's `self_test.jsonl`, or None when there is none.
    A row is written whole at the end of a call, so a killed call leaves none."""
    path = Path(record_dir) / RECORD_NAME
    if not path.is_file():
        return None
    last: dict[str, Any] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if isinstance(row, dict):
                last = row
    return last


def submission_finding(*, record_dir: Path, inputs: Mapping[str, Any]) -> str | None:
    """Why a submission whose inputs are `inputs` is not covered by the lineage's self-test,
    or None when it is: the last call must have succeeded, over exactly these inputs."""
    row = last_row(record_dir)
    redo = ("call self_test on the tree as you submit it, fix what it reports, and end your "
            "turn only after it returns ok with no later change to the tree")
    if row is None:
        return f"no self_test was run in this session; {redo}"
    if not row.get("ok"):
        return f"the last self_test ({row.get('self_test_id')}) did not return ok; {redo}"
    recorded = (row.get("inputs") or {}).get("digest")
    if recorded != inputs.get("digest"):
        moved = sorted(k for k, v in (inputs.get("parts") or {}).items()
                       if ((row.get("inputs") or {}).get("parts") or {}).get(k) != v)
        return (f"the tree (or the host's inputs) changed after the last ok self_test "
                f"({row.get('self_test_id')}): {moved} differ; {redo}")
    return None

