"""The private verification suite of a node (issue #788 §2): cases, tests and predicates a
person writes apart from the node's public IR, with reference values the candidate never
sees, and the control sources the suite is calibrated with. `Validate` scores the certified
candidate on it (§2 PR-3); this module holds the declaration, its checks, the two IRs a
scoring derives from it, and the pure half of a calibration (§2 PR-2: a control's tree, the
key, the verdict over the controls' scorings). The scoring itself — build, confined run,
judgment — is the conductor's (`Conductor._private_suite_score`, `calibrate_private_suite`),
and `tools/calibrate_suite.py` runs a calibration on its own.

The declaration is Project data, beside the node's three files:

    <spec_ref>/verification/suite.yaml
    <spec_ref>/verification/<control sources>

A node declares a suite when its `verification/` directory exists (`declared`), whatever the
directory holds: a broken declaration is a declared one that does not load, never an absent
one. Otherwise a suite broken on purpose would let a candidate skip the private scoring.

`suite.yaml` holds

- `cases`, `tests`, `predicates`: the format of the leaf's `dev_cases.yaml`
  (`self_test.parse_dev_cases`), a subset of the IR, checked by the same checkers
  (`self_test.check_case_subset`): the ids are new beside the public ones, a test targets the
  suite's own cases, no case is a continuation, and no id starts with `review_`, the prefix
  reserved to the tests a source review adds to the contract (issue #816 W-3). The names they share with the run's
  contract are those the node's tests document fixes (`docs/SPEC.md` requirement 18);
- `reference`: `{case_id: {name: value}}`, values a predicate reads as `inputs.<name>...`.
  They are withheld from the IR the candidate runs with (`private_run_ir`) — so from every
  case input file the host derives from it — and put back into the case's `inputs` in the IR
  the run is judged with (`private_judging_ir`). A candidate that could read them would pass
  by printing them; a name equal to one of the case's own inputs is refused, so the two IRs
  agree on every input the candidate is handed;
- `controls`: `{language: [{id, sources, fails}]}`: each control's sources are a whole
  bundle as a leaf would author it — its `bundle.yaml` and the files that manifest names,
  placed at their basenames when the suite is calibrated (§2 PR-2, `place_control`) — and
  `fails` the private tests it must fail: of the controls of the language a target builds,
  exactly one fails none (the correct one). Another language's controls are not read;
- `drivers`: `{language: path}`, on a node whose runner the leaf writes (an `infrastructure`
  node, the harness) and on no other: the runner every scoring of the node builds in place of
  the bundle's own (`driven`). Such a runner dispatches on the public case ids it was written
  for and knows none of the suite's, so the suite brings the runner that reads its cases
  through the node's published interface and writes what its predicates judge (#788 decision
  2026-12-09, PR-4). On a node whose runner the host renders from the run IR, that runner
  already drives the suite's cases.

What the candidate may see is decided by the #788 decision comment (Q5 a), which replaces
`plans/issue-788.md` §2.3's one-case-per-process rule: the private cases' inputs, tests and
predicates are in the run IR, because
the host's input evaluation reads the tests (a refusal case is one only `xfail` tests target)
and seeing a test does not give its answer. The reference values are not.

Neutral core (`docs/BACKEND_BOUNDARY.md`): `language` is an opaque token and a source is a
path; this module names no file extension and imports no backend.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from tools import self_test
from tools import yaml_cache

#: The directory under a node's spec directory that holds the suite.
SUITE_DIR = "verification"
SUITE_FILE = "suite.yaml"
_KEYS = frozenset({"cases", "tests", "predicates", "reference", "controls", "drivers"})
_CONTROL_KEYS = frozenset({"id", "sources", "fails"})
_CONTROL_ID = re.compile(r"[a-z0-9_]+")


class PrivateSuiteError(ValueError):
    """A suite that does not load, or does not check against the public IR: `findings` holds
    one line per defect."""

    def __init__(self, findings: list[str]) -> None:
        super().__init__("; ".join(findings))
        self.findings = list(findings)


@dataclass(frozen=True)
class Control:
    control_id: str
    #: Paths relative to the suite directory, each a file in it.
    sources: tuple[str, ...]
    #: The private tests the control must fail; empty for the correct control.
    fails: tuple[str, ...]


@dataclass(frozen=True)
class Suite:
    spec_ref: str
    language: str
    directory: Path
    #: The suite's `cases`, `tests` and `predicates` as written (checked against the public IR
    #: by `check`).
    cases: list[Any]
    tests: list[Any]
    predicates: list[Any]
    #: case_id -> {name: value}.
    reference: dict[str, dict[str, Any]]
    #: The controls of `language`, the correct one first.
    controls: tuple[Control, ...]
    #: The runner of `language` a scoring builds in place of the bundle's (`driven`), a path
    #: relative to the suite directory; None when the suite declares none for `language`.
    driver: str | None
    #: `suite_digest` of the directory, computed when it was read.
    digest: str


@dataclass(frozen=True)
class PrivateCases:
    """A suite checked against a public IR: its cases, tests and predicates, and the
    reference values withheld from the run."""
    cases: self_test.DevCases
    reference: dict[str, dict[str, Any]]


def suite_dir(repo_root: str | Path, spec_ref: str) -> Path:
    return Path(repo_root) / spec_ref / SUITE_DIR


def declared(spec_path: str | Path) -> bool:
    """Whether the node whose spec directory is `spec_path` declares a suite: its
    `verification/` entry exists, whatever it is (a dangling link included). The one
    predicate the key member, the scoring substep and the startup check ask (§2 PR-3)."""
    return os.path.lexists(Path(spec_path) / SUITE_DIR)


def suite_digest(directory: str | Path) -> str:
    """Every file under `directory`, by relative path and content: what a calibration and a
    certification are keyed on. A file link is hashed by what it reads; a directory link is
    not walked (a loop would never end), which is why no control source may lie under one
    (`_source_finding`)."""
    root = Path(directory)
    entries = sorted(
        ((Path(base) / name).relative_to(root).as_posix(),
         hashlib.sha256((Path(base) / name).read_bytes()).hexdigest())
        for base, _dirs, names in os.walk(root, onerror=_raise) for name in names
        if (Path(base) / name).is_file())
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode("utf-8")).hexdigest()


def _raise(exc: OSError) -> None:
    """`os.walk`'s `onerror`: a directory it cannot list fails the digest rather than
    leaving its files out of it."""
    raise exc


def _strings(value: Any, what: str, findings: list[str], *, nonempty: bool) -> tuple[str, ...]:
    if (not isinstance(value, list) or (nonempty and not value)
            or not all(isinstance(v, str) and v for v in value)):
        findings.append(f"{what} must be a list of non-empty strings"
                        + (" with at least one entry" if nonempty else "") + f", got {value!r}")
        return ()
    return tuple(value)


def _source_finding(directory: Path, source: str) -> str | None:
    """Why `source` is not a control source: a path outside the suite directory, or under a
    directory link in it, is outside its digest (`suite_digest`), so a calibration would
    outlive an edit of it; a missing file cannot be built."""
    rel = PurePosixPath(source)
    if rel.is_absolute() or ".." in rel.parts:
        return "must be a path relative to the suite directory, with no '..'"
    if any((directory / PurePosixPath(*rel.parts[:i])).is_symlink()
           for i in range(1, len(rel.parts))):
        return "lies under a directory link, which the suite's digest does not walk"
    if not (directory / source).is_file():
        return "is not a file in the suite directory"
    return None


def _controls(raw: Any, language: str, directory: Path, test_ids: set[str],
              findings: list[str]) -> tuple[Control, ...]:
    where = f"{SUITE_FILE}: controls"
    if not isinstance(raw, dict):
        findings.append(f"{where} must be a mapping of language -> a list of controls")
        return ()
    entries = raw.get(language)
    if not isinstance(entries, list) or not entries:
        findings.append(f"{where} declares no control for language {language!r} "
                        f"(declared: {sorted(map(str, raw))})")
        return ()
    out: list[Control] = []
    for index, entry in enumerate(entries):
        at = f"{where}.{language}[{index}]"
        if not isinstance(entry, dict) or not {"id", "sources"} <= set(entry) <= _CONTROL_KEYS:
            findings.append(f"{at} must be a mapping with id, sources and optionally fails")
            continue
        cid = entry["id"]
        if not isinstance(cid, str) or not _CONTROL_ID.fullmatch(cid):
            findings.append(f"{at}.id must match [a-z0-9_]+, got {cid!r}")
            continue
        sources = _strings(entry["sources"], f"{at}.sources", findings, nonempty=True)
        for source in sources:
            why = _source_finding(directory, source)
            if why:
                findings.append(f"{at}.sources: {source!r} {why}")
        fails = _strings(entry.get("fails", []), f"{at}.fails", findings, nonempty=False)
        unknown = sorted(set(fails) - test_ids)
        if unknown:
            findings.append(f"{at}.fails names {unknown}, which are no test of the suite")
        out.append(Control(cid, sources, fails))
    ids = [c.control_id for c in out]
    if len(set(ids)) != len(ids):
        findings.append(f"{where}.{language}: the control ids {ids} are not distinct")
    correct = [c.control_id for c in out if not c.fails]
    if len(correct) != 1:
        findings.append(f"{where}.{language}: exactly one control must fail no test (the "
                        f"correct one), got {correct}")
    return tuple(sorted(out, key=lambda c: bool(c.fails)))


def _driver(raw: Any, language: str, directory: Path, findings: list[str]) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v for k, v in raw.items()):
        findings.append(f"{SUITE_FILE}: drivers must be a mapping of language -> a path")
        return None
    source = raw.get(language)
    if source is None:
        return None
    why = _source_finding(directory, source)
    if why:
        findings.append(f"{SUITE_FILE}: drivers.{language}: {source!r} {why}")
        return None
    return source


def _reference(raw: Any, findings: list[str]) -> dict[str, dict[str, Any]]:
    where = f"{SUITE_FILE}: reference"
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(
            isinstance(k, str) and isinstance(v, dict) for k, v in raw.items()):
        findings.append(f"{where} must be a mapping of case_id -> a mapping of name -> value")
        return {}
    for cid, values in raw.items():
        bad = sorted(str(n) for n in values if not (isinstance(n, str) and n.isidentifier()))
        if bad:
            findings.append(f"{where}.{cid}: the names {bad} are not identifiers")
    return {str(k).strip(): dict(v) for k, v in raw.items()}


def load(repo_root: str | Path, spec_ref: str, language: str) -> Suite:
    """The suite `spec_ref` declares, with its controls for targets of `language`.
    `PrivateSuiteError` when the node declares none (`declared`; ask that first), or when the
    declaration does not have the closed shape: a `suite.yaml` mapping of `cases`, `tests`,
    `predicates` (lists), `reference` (case_id -> {identifier: value}) and `controls`
    (language -> a non-empty list of `{id, sources, fails?}`: distinct `[a-z0-9_]+` ids,
    sources that are files in the suite directory, `fails` naming tests of the suite,
    exactly one control failing none; only `language`'s list is read). What the IR decides — the ids, the cases' inputs, the
    tests and predicates themselves, the reference values — is `check`'s."""
    directory = suite_dir(repo_root, spec_ref)
    path = directory / SUITE_FILE
    try:
        digest = suite_digest(directory)
        doc = yaml_cache.safe_load(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise PrivateSuiteError([f"{path}: cannot be read ({exc})"]) from exc
    if not isinstance(doc, dict) or not set(doc) <= _KEYS:
        raise PrivateSuiteError([f"{SUITE_FILE} must be a mapping of {sorted(_KEYS)}"])
    parts = {k: doc.get(k) or [] for k in ("cases", "tests", "predicates")}
    if not all(isinstance(v, list) for v in parts.values()):
        raise PrivateSuiteError([f"{SUITE_FILE}: cases, tests and predicates must each be "
                                 f"a list"])
    findings: list[str] = []
    test_ids = {str(t["test_id"]).strip() for t in parts["tests"]
                if isinstance(t, dict) and isinstance(t.get("test_id"), str)}
    reference = _reference(doc.get("reference"), findings)
    controls = _controls(doc.get("controls"), language, directory, test_ids, findings)
    driver = _driver(doc.get("drivers"), language, directory, findings)
    if findings:
        raise PrivateSuiteError(findings)
    return Suite(spec_ref=spec_ref, language=language, directory=directory,
                 cases=parts["cases"], tests=parts["tests"], predicates=parts["predicates"],
                 reference=reference, controls=controls, driver=driver, digest=digest)


def check(suite: Suite, public_ir: Mapping[str, Any], *,
          spec_kind: str | None, leaf_runner: bool) -> PrivateCases:
    """`suite` checked against `public_ir` (`self_test.check_case_subset`, with the reference
    values in the predicates' view of the cases alone), or `PrivateSuiteError`: besides that
    check's findings, a reference of a case the suite does not declare, a reference name equal
    to one of the case's inputs, a reference value that is no numeric case input, a
    cross-target predicate (a scoring compares with no other target), and a driver declared
    for the language exactly when the node's runner is not the leaf's (`leaf_runner`, the
    conductor's answer): the leaf's runner would run none of the suite's cases, and the host's
    is rendered to run them."""
    from tools.primary_evidence import (
        PrimaryEvidenceError,
        is_cross_target_predicate,
        resolve_input_value,
    )

    findings: list[str] = []
    case_inputs = {str(c["case_id"]).strip(): c.get("inputs")
                   for c in suite.cases if isinstance(c, dict)
                   and isinstance(c.get("case_id"), str)}
    for cid, values in suite.reference.items():
        where = f"{SUITE_FILE}: reference.{cid}"
        if cid not in case_inputs:
            findings.append(f"{where}: {cid!r} is no case of the suite")
            continue
        inputs = case_inputs[cid] if isinstance(case_inputs[cid], dict) else {}
        clash = sorted(set(values) & set(inputs))
        if clash:
            findings.append(f"{where}: the names {clash} are inputs of the case; a reference "
                            f"value needs a name of its own")
        for leaf in _leaves(values):
            try:
                resolve_input_value(values, leaf)
            except PrimaryEvidenceError as exc:
                findings.append(f"{where}: {exc}")
    if leaf_runner and suite.driver is None:
        findings.append(f"{SUITE_FILE}: drivers.{suite.language} is not declared, and this "
                        f"node's runner is the leaf's: it dispatches on the case ids it was "
                        f"written for and would run none of the suite's")
    if not leaf_runner and suite.driver is not None:
        findings.append(f"{SUITE_FILE}: drivers.{suite.language} is declared, and this node's "
                        f"runner is rendered by the host from the run IR, the suite's cases "
                        f"among them")
    # The ids a `review` test of the contract adds carry a reserved prefix (issue #816 W-3): its
    # author sees no private suite, so without the reservation a case it adds could take a
    # private case's id and stop the node `private_suite_invalid` (the duplicate-id check
    # below), a defect neither the operator nor the reviewer caused.
    from tools.validate_pipeline_semantics import REVIEW_ID_PREFIX
    for kind, entries, key in (("cases", suite.cases, "case_id"),
                               ("tests", suite.tests, "test_id")):
        for entry in entries if isinstance(entries, list) else []:
            ident = entry.get(key) if isinstance(entry, dict) else None
            if isinstance(ident, str) and ident.strip().startswith(REVIEW_ID_PREFIX):
                findings.append(f"{SUITE_FILE}: {kind} {ident!r}: the prefix "
                                f"`{REVIEW_ID_PREFIX}` is reserved for the tests a source "
                                f"review adds to the contract")
    for index, pred in enumerate(suite.predicates):
        # A scoring has no other target's run to compare with: the predicate would be left
        # out of the verdict, and its test pass on the others alone.
        if is_cross_target_predicate(pred):
            findings.append(f"{SUITE_FILE}: predicates[{index}] reads comparand.*; a private "
                            f"suite is scored on one run, with no other target to compare")
    if findings:
        raise PrivateSuiteError(findings)
    parsed = self_test.check_case_subset(
        suite.cases, suite.tests, suite.predicates, public_ir, spec_kind=spec_kind,
        name=f"{SUITE_DIR}/{SUITE_FILE}", noun="private", judging_inputs=suite.reference)
    if isinstance(parsed, list):
        raise PrivateSuiteError(parsed)
    return PrivateCases(parsed, copy.deepcopy(suite.reference))


def _leaves(values: Mapping[str, Any], prefix: str = "") -> list[str]:
    out: list[str] = []
    for name, value in values.items():
        path = f"{prefix}{name}"
        out.extend(_leaves(value, f"{path}.") if isinstance(value, dict) and value else [path])
    return out


def private_run_ir(public_ir: Mapping[str, Any], private: PrivateCases) -> dict[str, Any]:
    """The IR a candidate is scored with: the public IR with the suite's cases, tests and
    predicates added (`self_test.run_ir`) and no reference value."""
    return self_test.run_ir(public_ir, private.cases)


def private_judging_ir(run_ir: Mapping[str, Any], private: PrivateCases) -> dict[str, Any]:
    """The IR a scored run is judged with: `run_ir` with the suite's cases, tests and
    predicates alone, and each case's reference values in its `inputs`.

    The public cases go with the public tests. Kept without the tests that make a public
    refusal case one only `xfail` tests target, such a case (a negative `dt`, a zero extent)
    would be evaluated as an ordinary one when a predicate reads `derived.*`, which the host
    evaluates for every case of the IR at once, and the predicate would be structural. A suite
    case's own refusal status is the run IR's: only the suite's tests target it."""
    ir = copy.deepcopy(dict(run_ir))
    ids = set(private.cases.case_ids)
    ir["case"]["test_case_set"] = [
        c for c in ir["case"]["test_case_set"] if str(c.get("case_id") or "").strip() in ids]
    ir["io_contract"]["tests"] = copy.deepcopy(private.cases.tests)
    ir["io_contract"]["predicates"] = copy.deepcopy(private.cases.predicates)
    for case in ir["case"]["test_case_set"]:
        values = private.reference.get(str(case.get("case_id") or "").strip())
        if values:
            inputs = case.get("inputs")
            case["inputs"] = {**(inputs if isinstance(inputs, dict) else {}),
                              **copy.deepcopy(values)}
    return ir


# --- scoring and calibration (§2 PR-2) ----------------------------------------------------

#: The version of the calibration contract: what a calibration builds, runs and requires of its
#: controls. A member of every calibration key, pinned to this module and the conductor's
#: calibration methods (`test_derivation_transformation_drift`, `calibration_tuple`); the
#: render, build, execute, verdict and self-test transformations it runs are members of the
#: key by their own versions.
CALIBRATION_VERSION = 1

#: Where calibrations are kept, under the Project root:
#: `<CALIBRATIONS_DIR>/<node_key_safe>/<target_id>/<calibration_key>/calibration.json`.
CALIBRATIONS_DIR = "workspace/private_suites"
CALIBRATION_FILE = "calibration.json"

#: The origin a scored row carries (`self_test.evaluate`).
ORIGIN = "private"


class PrivateSuiteUnconfined(RuntimeError):
    """A scoring asked of a run that is not confined: a binary that can read the Project root
    reads the reference values under `verification/` and passes by printing them (#788 Q6 a)."""


def place_control(suite: Suite, control: Control, tree: str | Path) -> str | None:
    """Copy `control`'s sources into the empty directory `tree`, each at its basename: the
    whole bundle a leaf would author, its `bundle.yaml` included (#788 decision 2026-12-09, one
    rule for a node whose runner the host renders and for one whose leaf writes it). The host
    assembles and checks the tree as it does a leaf's (`workshop_tree.assemble_bundle_document`,
    then the bundle contract), so a missing manifest is reported there; a source the manifest
    does not name is laid out and not built, as a file a leaf leaves beside its bundle is. On
    a node whose runner the leaf writes, the control's runner is laid out and checked with the
    rest, and the scoring builds the suite's driver in its place (`driven`).
    Returns why the tree cannot be laid out — two sources of one basename — or None."""
    names = [PurePosixPath(s).name for s in control.sources]
    clash = sorted({n for n in names if names.count(n) > 1})
    if clash:
        return (f"control {control.control_id!r}: the sources {clash} share a basename, and "
                f"a control's sources are placed at their basenames")
    root = Path(tree)
    root.mkdir(parents=True, exist_ok=True)
    for source, name in zip(control.sources, names):
        (root / name).write_bytes((suite.directory / source).read_bytes())
    return None


def driven(suite: Suite, doc: Mapping[str, Any]) -> dict[str, Any] | str:
    """Bundle document `doc` (each file's `content` in it) as a scoring builds it: the text of
    its runner — its one file of role `runner` — replaced by the suite's driver; `doc` as it is
    when the suite declares none (a node whose runner the host renders). A string, why, when
    the bundle holds no single runner to replace."""
    from tools.codegen_bundle import ENTRY_BEARING_ROLE

    if suite.driver is None:
        return dict(doc)
    files = list(doc.get("files") or ())
    runners = [i for i, entry in enumerate(files)
               if isinstance(entry, Mapping) and entry.get("role") == ENTRY_BEARING_ROLE]
    if len(runners) != 1:
        return (f"the bundle holds {len(runners)} files of role {ENTRY_BEARING_ROLE!r}; the "
                f"suite's driver replaces exactly one")
    try:
        text = (suite.directory / suite.driver).read_bytes().decode("utf-8")
    except (OSError, UnicodeError) as exc:
        return f"the driver {suite.driver!r} does not read ({type(exc).__name__}: {exc})"
    files[runners[0]] = {**files[runners[0]], "content": text}
    return {**doc, "files": files}


def calibration_key(inputs: Mapping[str, Any]) -> str:
    """The key of a calibration over `inputs` (`Conductor._private_suite_calibration_inputs`)."""
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def calibration_path(repo_root: str | Path, node_key_safe: str, target_id: str,
                     key: str) -> Path:
    return Path(repo_root) / CALIBRATIONS_DIR / node_key_safe / target_id / key / CALIBRATION_FILE


def scored(outcome: Mapping[str, Any]) -> bool:
    """Whether a scoring reached its tests: built, ran and evaluated."""
    return outcome.get("stage") == "tests"


def calibration_findings(suite: Suite, outcomes: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """What keeps `outcomes` (control_id -> its scoring, `Conductor._private_suite_score`) from
    calibrating `suite`: the correct control must be scored with every private test at its
    expected outcome, and each other control must be scored with every test its `fails` names
    off its expected outcome ON WHAT THE CONTROL WROTE: at least one of the test's failing
    predicates evaluated and did not hold, or the predicates could not be evaluated while the
    run wrote a final record for every case the test targets (`captured`: a non-finite value,
    an extent off its declaration — output the control produced and the suite refused). Every
    target case's record is required because the evaluation loads all of them for each case
    it evaluates (`primary_evidence`: a record absent for one is reported against another).
    A control that does not reach its tests — it does not assemble, build, run or evaluate —
    calibrates nothing, whatever it is meant to fail, and neither does a test that fails with
    no value judged and a target case the run wrote no record for: a suite that fails a
    candidate by finding nothing to read has not been shown to detect anything. So is a suite
    with no control meant to fail. Empty when the suite is calibrated."""
    findings: list[str] = []
    targets = {str(t.get("test_id")): set(t.get("target_cases") or ())
               for t in suite.tests if isinstance(t, Mapping)}
    if not any(control.fails for control in suite.controls):
        findings.append("no control is declared to fail a private test: the suite is shown "
                        "to detect nothing")
    for control in suite.controls:
        outcome = outcomes.get(control.control_id)
        if outcome is None:
            findings.append(f"control {control.control_id!r} was not scored")
            continue
        if not scored(outcome):
            findings.append(f"control {control.control_id!r} did not reach its tests "
                            f"(stage {outcome.get('stage')}): {outcome.get('findings')}")
            continue
        unmet = set(outcome.get("unmet") or ())
        if not control.fails and unmet:
            findings.append(f"the correct control {control.control_id!r} fails the private "
                            f"tests {sorted(unmet)}")
        missed = sorted(set(control.fails) - unmet)
        if missed:
            findings.append(f"control {control.control_id!r} passes the private tests "
                            f"{missed}, which it must fail")
        rows = {r.get("test_id"): r for r in outcome.get("tests") or ()}
        captured = set(outcome.get("captured") or ())
        unobserved = sorted(
            t for t in set(control.fails) & unmet
            if not any(e.get("reason") != "evaluation_error"
                       for e in rows.get(t, {}).get("evaluated") or ())
            and not (targets.get(t) and targets[t] <= captured))
        if unobserved:
            findings.append(f"control {control.control_id!r} fails the private tests "
                            f"{unobserved} with no value judged, on a target case its run "
                            f"wrote no record for")
    return findings
