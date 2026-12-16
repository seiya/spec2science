#!/usr/bin/env python3
"""The `generate.verify` reviewer (M-D; a READING workshop leaf since issue #534 PR-J4-b).

Covers the host side of the `generate.verify` channel in `tools/workflow_conductor.py` (the
reviewer loop `_run_leaf_reviewer_substep`, verdict validation, the review_meta.json
projection, verdict_meta, the classify_failure verdict route) and the `tools/run_workflow.py`
gate removal. The loop is driven through its workshop seam (`test_workshop_reviewer`'s
`_ReviewerFake`, via `_reviewer_conductor` below): the leaf writes its verdict into the
lineage's tree. Mirrors the producer suite (`test_leaf_producer.py`), whose fixtures it
reuses.
"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

import yaml

import tools.orchestration_runtime as wc_ort
import tools.workflow_conductor as wc

#: The target language's `bundle_facts`, which names a node's sources for
#: `phase_required_outputs("generate")` since issue #289 (R4-b PR-3).
from tools.backends import registry as _bb_registry  # noqa: E402
from tools.tests.target_fixtures import FORTRAN_CPU as _BB_PROFILE  # noqa: E402
from tools.framework_root import FRAMEWORK_ROOT as REAL_FRAMEWORK_ROOT
from tools.tests.framework_fixture import FRAMEWORK_DOCUMENTS, scratch_framework_root
_FORTRAN_BUNDLE_FACTS = _bb_registry.capability_module(
    "language", _BB_PROFILE.toolchain["language"], "bundle_facts")
from tools.leaf_contract import LEAF_PROMPT_CONTRACT_VERSION, VERDICT_SEVERITIES
from tools.tests.test_leaf_producer import (
    _NODE, _write_node, _PureFakeConductor, _valid_bundle, _envelope, _conductor,
)
from tools import usage_reset
from tools.tests.llm_samples import sample_config_with as _cfg
from tools.tests.private_root_fixture import (
    refuse_provider_probes_for_module,
    restore_provider_probes_for_module,
)


def setUpModule() -> None:
    # Outside pytest conftest does not load, so this module refuses a real reset probe itself
    # (issue #405; `private_root_fixture.refuse_provider_probes_for_module`).
    refuse_provider_probes_for_module(__name__)


def tearDownModule() -> None:
    restore_provider_probes_for_module(__name__)


def _verdict(status: str = "pass", *, severity: str | None = None,
             reason: str | None = None, findings: list | None = None) -> dict:
    if status == "pass":
        return {"verification_status": "pass", "issue_severity": "none",
                "last_fail_reason": None, "findings": []}
    return {"verification_status": "fail", "issue_severity": severity or "major",
            "last_fail_reason": reason or "generated model diverges from the controlled spec",
            "findings": findings or [{"summary": "mass is not conserved"}]}


# The real document the reviewer context slices, read under `FRAMEWORK_ROOT` (issue #705: a
# scratch Project holds no framework file). Deliberately the REAL document and not a synthetic
# stand-in: every reviewer-loop test below renders the live
# slice, so a reorganization the slicer cannot cut turns this whole file red — the early warning
# that a billed run would otherwise be the first to give. `SeverityRubricSlicerTests` covers the
# helper's own contract on synthetic text.
_PHASE_02 = "docs/workflow/phases/phase_02_source_review.md"
_REAL_PHASE_02 = REAL_FRAMEWORK_ROOT / _PHASE_02


def _verify_node(repo: Path) -> wc.NodeRefs:
    """A pure node with the producer's codegen_bundle.json already on disk (the reviewer input).
    The phase_02 contract `_build_leaf_verify_context` slices is the framework's, read under
    `FRAMEWORK_ROOT`; a row that breaks it uses `scratch_framework_root` (issue #705)."""
    refs = _write_node(repo)
    src = repo / refs.source_dir()
    src.mkdir(parents=True, exist_ok=True)
    (src / "codegen_bundle.json").write_text(json.dumps(_valid_bundle()), encoding="utf-8")
    (src / "source_meta.json").write_text(json.dumps(
        {"verification_status": "pass", "last_fail_reason": None}), encoding="utf-8")
    (repo / refs.spec_path).mkdir(parents=True, exist_ok=True)
    (repo / refs.spec_path / "controlled_spec.md").write_text(
        "# §5.1 interface\nconserves mass.\n", encoding="utf-8")
    return refs


# ======================================================================================
# The reviewer loop's workshop seam (issue #534 PR-J4-b: every reviewer is a READING workshop
# leaf, so these rows drive `_run_leaf_reviewer_substep` through it)
# ======================================================================================
def _reviewer_fake() -> type:
    """`test_workshop_reviewer._ReviewerFake`: the reviewer loop's workshop seam — the lineage
    home faked, no wrapper, the leaf scripted by `leaf_actions`. Imported late, because that
    module imports this one's `_verdict` / `_verify_node`."""
    from tools.tests.test_workshop_reviewer import _ReviewerFake
    return _ReviewerFake


def _leaf_action(item):
    """One scripted reviewer launch from what the pure rows scripted.

    A launch that exits 0 (a CLI stdout text, or a rc-0 `ProcResult` carrying one) WRITES the
    document its envelope's `result` carries, verbatim, into the lineage tree under the
    reviewer's output name (`verdict.json`) — on the workshop path
    the tree is the answer, and the envelope is what the CLI prints after such a session, read
    by the host for the model, the usage and the session id only. Any other `ProcResult` (a
    dead or killed leaf) writes nothing and is the launch's result."""
    def action(c, tree, kwargs):
        proc = item if isinstance(item, wc.ProcResult) else wc.ProcResult(0, item, "")
        if proc.returncode == 0 and not proc.timed_out:
            try:
                result = json.loads(proc.stdout).get("result")
            except (ValueError, AttributeError):
                result = None
            if isinstance(result, str):
                (tree / "verdict.json").write_text(result, encoding="utf-8")
        return proc
    return action


def _reviewer_conductor(repo: Path, script, *, cls: type | None = None, llm_config=None,
                        **kw):
    """A reviewer fake (`cls`, a subclass of `_reviewer_fake()`, or that class) over `repo`,
    scripted by `script` (`_leaf_action` items; the last repeats). Backoff sleeps are recorded
    on `c.slept`, not slept."""
    (repo / "workspace" / "orchestrations" / "o").mkdir(parents=True, exist_ok=True)
    c = (cls or _reviewer_fake())(
        repo_root=repo, orchestration_id="o", orchestration_agent_run_id="orch",
        llm_config=llm_config if llm_config is not None else _cfg("claude"), env={}, **kw)
    c.calls = []
    c.homes = repo / ".homes"
    c.leaf_actions = [_leaf_action(item) for item in script]
    c.slept = []
    c._sleep_backoff = c.slept.append  # type: ignore[method-assign]
    return c


def _run_verify(c, refs: wc.NodeRefs) -> wc.SubstepOutcome:
    """`generate.verify`'s reviewer loop with the node's own spec — what the deleted seam
    `_run_pure_verify_substep` bound, and what `run_substep` dispatches a judging pair to."""
    return c._run_leaf_reviewer_substep(
        refs, "source_review", "verify", (),
        c._leaf_reviewer_spec("source_review", "verify", c._shape_for_spec(refs, "generate")))


def _spawned(c) -> int:
    return len(c.__dict__.get("spawns", []))


def _requests(c) -> list[dict]:
    return [cap["--request-json"] for sub, cap in c.calls if sub == "record-launch"]


# ======================================================================================
# _build_leaf_verify_context
# ======================================================================================
class PureVerifyContextTests(unittest.TestCase):
    def test_context_has_the_eight_verify_keys(self) -> None:
        # Issue #724 change 2: the model reviewer is spec-relative. Issue #816 W-3: it is seeded
        # the IR and the schema part of its cases and tests, as what a test it attaches to a
        # finding is added to. Issue #816 stage D-2: and each adopted profile's text.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            ctx = _conductor(repo)._build_leaf_verify_context(refs)
            self.assertEqual(set(ctx),
                             {"controlled_spec_document", "profile_spec_document",
                              "tests_document", "target_profile",
                              "severity_rubric_document", "bundle_document",
                              "ir_document", "ir_schema_document"})
            self.assertEqual(wc.Conductor._WORKSHOP_REVIEWER_DOCUMENT_SEEDS[
                ("source_review", "verify", "")]["ir_schema_document"], "IR_SCHEMA.md")
            schema = ctx["ir_schema_document"]
            self.assertIn("\ncase:\n", schema)
            self.assertIn("\nio_contract:\n", schema)
            self.assertNotIn("\ndependency:\n", schema)
            self.assertIn("conserves mass", ctx["controlled_spec_document"])
            # The reviewer is shown the run's target (issue #284): the whole profile, the same
            # document the producer is shown.
            conductor = _conductor(repo)
            self.assertEqual(json.loads(ctx["target_profile"]), conductor.target.doc)
            self.assertIn("bundle_schema_version", ctx["bundle_document"])

    def test_the_contract_summary_cuts_what_tests_md_states(self) -> None:
        """Issue #816 stage D (decision R2): the model reviewer's contract holds every test,
        every case and its inputs, and of the predicates and initial states only what a test of
        its own needs: those of a `review` test whole, one example `pass` test (the one with the
        fewest predicates), and one case of each set of operations, a `pass` test's first."""
        def predicates(test_id: str, count: int) -> list[dict]:
            return [{"test_id": test_id, "n": n} for n in range(count)]

        def case(case_id: str) -> dict:
            return {"case_id": case_id, "inputs": {"n": case_id}, "derived": {"d": 1},
                    "initial_state": {"h": case_id}}
        tests = [
            {"test_id": "long", "expected_outcome": "pass", "target_cases": ["a1", "a2"]},
            {"test_id": "refused", "expected_outcome": "xfail", "target_cases": ["b1"]},
            {"test_id": "short", "expected_outcome": "pass", "target_cases": ["a2"]},
            {"test_id": "review_x", "origin": "review", "expected_outcome": "pass",
             "target_cases": ["b3"]},
        ]
        io = {"raw_requirements": {"required_evidence": []}, "tests": tests,
              "guard_coverage": ["n < 2"],
              "predicates": [*predicates("long", 3), *predicates("refused", 1),
                             *predicates("short", 2), *predicates("review_x", 1)]}
        # `a0` continues `a1`; `ax` is a refusal case.
        restart = {"case_id": "a0", "inputs": {"n": "a0"}, "derived": {"d": 1},
                   "restart": {"from_case": "a1"}}
        contract = {"meta": {"ir_id": "i"},
                    "case": {"test_case_set": [restart, *(case(c) for c in (
                        "ax", "a1", "a2", "b1", "b2", "b3"))], "sweeps": []},
                    "drive": {"step": [{"operation": "s", "cases": ["a0", "ax", "a1", "a2"]},
                                       {"operation": "t", "cases": ["b1", "b2", "b3"]}]},
                    "io_contract": io}
        before = json.dumps(contract)
        summary = wc.Conductor._test_contract_summary(contract)
        self.assertEqual(json.dumps(contract), before)
        self.assertEqual(summary["io_contract"]["predicates"],
                         [*predicates("short", 2), *predicates("review_x", 1)])
        shown = summary["case"]["test_case_set"]
        self.assertEqual([c["case_id"] for c in shown if "initial_state" in c],
                         ["a1", "b3"])
        # The cut fields are the only difference.
        self.assertEqual(shown[0], restart)
        self.assertEqual([{**c, "initial_state": {"h": c["case_id"]}} for c in shown[1:]],
                         contract["case"]["test_case_set"][1:])
        self.assertEqual({**summary["io_contract"], "predicates": io["predicates"]}, io)
        self.assertEqual({k: v for k, v in summary.items() if k not in ("case", "io_contract")},
                         {k: v for k, v in contract.items() if k not in ("case", "io_contract")})
        # One `step` entry every case runs: one case shows its states.
        one = {**contract, "drive": {"step": {"operation": "s"}}}
        self.assertEqual([c["case_id"] for c in wc.Conductor._test_contract_summary(one)[
            "case"]["test_case_set"] if "initial_state" in c], ["a1", "b3"])
        # A refusal case stands in, whole, where no `pass` test runs the operations; a contract of
        # refusals alone has no example.
        refusals = {**contract, "io_contract": {**io, "tests": [tests[1]]}}
        summary = wc.Conductor._test_contract_summary(refusals)
        self.assertEqual(summary["io_contract"]["predicates"], [])
        self.assertEqual([c["case_id"] for c in summary["case"]["test_case_set"]
                          if "initial_state" in c], ["ax", "b1"])

    def test_the_reviewer_is_shown_the_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            c = _conductor(repo)
            with mock.patch.object(wc.Conductor, "_test_contract_summary",
                                   return_value={"summary": 1}) as summary:
                ctx = c._build_leaf_verify_context(refs)
            self.assertEqual(ctx["ir_document"], "summary: 1\n")
            self.assertEqual(summary.call_args.args[0], yaml.safe_load(
                (repo / refs.ir_ref / "spec.ir.yaml").read_text(encoding="utf-8")))

    def test_each_unreadable_node_artifact_raises_its_named_document(self) -> None:
        """Issue #467: the builder-level rows for the three node artifacts, plus one undecodable
        bundle — `UnicodeError` takes the same named path as a missing file — and one
        whitespace-only `tests.md` (the IR it was taken on left this reviewer's context in issue
        #724 PR-3)."""
        rows = (
            (lambda r: f"{r.spec_path}/controlled_spec.md",
             "pure_controlled_spec_document_missing"),
            (lambda r: f"{r.spec_path}/tests.md", "pure_tests_document_missing"),
            (lambda r: f"{r.source_dir()}/codegen_bundle.json", "pure_bundle_document_missing"),
        )
        for rel_of, marker in rows:
            with self.subTest(marker=marker), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)
                refs = _verify_node(repo)
                (repo / rel_of(refs)).unlink()
                with self.assertRaises(RuntimeError) as cm:
                    _conductor(repo)._build_leaf_verify_context(refs)
                self.assertIn(marker, str(cm.exception))
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            (repo / refs.source_dir() / "codegen_bundle.json").write_bytes(b"\xff\xfe")
            with self.assertRaises(RuntimeError) as cm:
                _conductor(repo)._build_leaf_verify_context(refs)
            self.assertIn("pure_bundle_document_missing", str(cm.exception))
            self.assertIn("UnicodeDecodeError", str(cm.exception))
        # ...and a whitespace-only one (a truncated write): the launch validator refuses it
        # exactly as it refuses "", one frame too late, so it raises here too.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            (repo / refs.spec_path / "tests.md").write_text(" \n\t\n", encoding="utf-8")
            with self.assertRaises(RuntimeError) as cm:
                _conductor(repo)._build_leaf_verify_context(refs)
            self.assertIn("pure_tests_document_missing", str(cm.exception))
            self.assertTrue(str(cm.exception).endswith(": empty"), str(cm.exception))

    def _assert_no_contract_overrules_a_finding(self, doc: str) -> None:
        """The droppable-claim bullet and the template sentence it was held equal to went with
        the checks-module contract (issue #589 PR-1b): the host renders the driver, so the
        reviewer has no contract that could overrule a finding. Their return is refused."""
        self.assertNotIn("is dropped and takes no severity", doc)
        self.assertNotIn("checks-module", doc)

    def test_the_overruling_bullet_planted_back_in_the_rubric_is_seen(self) -> None:
        """The reversal of the row above, through the real slicer: the phrases are planted in the
        fixture's phase_02 inside the rubric's span, so a pin reading a narrower text is red."""
        planted = ("#### Severity of a finding (`issue_severity`)\n"
                   "- A claim about X is dropped and takes no severity when the checks-module "
                   "contract contradicts it.\n")
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            path = scratch_framework_root(self) / _PHASE_02
            real = path.read_text(encoding="utf-8")
            heading = "#### Severity of a finding (`issue_severity`)\n"
            self.assertEqual(real.count(heading), 1)
            path.write_text(real.replace(heading, planted), encoding="utf-8")
            doc = _conductor(repo)._build_leaf_verify_context(refs)["severity_rubric_document"]
        self.assertIn("is dropped and takes no severity", doc)
        with self.assertRaises(AssertionError):
            self._assert_no_contract_overrules_a_finding(doc)
        # ...and each phrase alone, so neither half of the pin rides on the other.
        for phrase in ("is dropped and takes no severity", "checks-module"):
            with self.subTest(phrase), self.assertRaises(AssertionError):
                self._assert_no_contract_overrules_a_finding(phrase)

    def test_severity_rubric_document_is_the_rubric_subsection_of_the_real_phase_02(self) -> None:
        # issue #143: the reviewer receives §2-2's severity rubric and nothing else of phase_02.
        # What is pinned is the SPAN — the subsection heading opens it, its own bullets are
        # inside, and the checklist above it and the retry policy below it are out.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            doc = _conductor(repo)._build_leaf_verify_context(refs)["severity_rubric_document"]
            self.assertTrue(doc.startswith("#### Severity of a finding"), doc[:80])
            self.assertIn("names the repair", doc,
                          "the rubric's lead sentence no longer says what the value names; this "
                          "is the witness that the slot carries the RUBRIC and not some other "
                          "subsection, so a reworded lead sentence means re-reading it here")
            self._assert_no_contract_overrules_a_finding(doc)
            # The two tie-break sentences decide the ambiguous case, and one direction of each
            # ends the run. A polarity, not prose: pin both, or an inversion ships on a version
            # bump alone.
            self.assertIn("do not settle whether the subject is the sources under review or an "
                          "input, the value is `minor`", doc)
            self.assertIn("do not settle whether the sources under review can serve as the base "
                          "of a repair, the value is `minor`", doc)
            # …and the `minor` bullet's own routing sentence, which round 5 found held by
            # nothing but the drift digest: flipping "Every finding whose subject is the
            # generated code takes this value" to `major` reproduces #142's episode — a
            # contract-conforming bundle terminalizing the run — on a version bump alone. The
            # exception it carries is `critical`'s, named in words (issue #724 PR-3), so `minor`
            # does not swallow `critical`.
            self.assertIn("Every finding whose subject is the generated code takes this value "
                          "— a different formula", doc)
            # …and the exception stands AFTER the list (round 1): placed before it, the list
            # read as the findings `critical` names, so a sign error could be graded `critical`.
            self.assertIn("a wrong argument order or rank in a dependency call — except the one "
                          "`critical` names.", doc)
            # The route literal `ir_inconsistency` is gone with issue #724 PR-3 (no reviewer
            # writes it; the hand re-derivation of `TestContract` is a generic procedure,
            # `docs/RUNBOOK.md` §3-1). Its return to the seeded slice is refused.
            self.assertNotIn("ir_inconsistency", doc)
            # The input-side `major` keeps one IR clause, for the reviewer seeded the IR (the
            # harness reviewer; issue #724 O5): without it a harness IR defect falls to `minor`
            # by the tie-break and re-runs a producer that cannot repair it.
            self.assertIn("for a reviewer seeded `spec.ir.yaml`, the IR drops or distorts a "
                          "requirement", doc)
            # The rubric grades a FAIL. It must never authorize a pass: a bullet saying an
            # unattributable finding means `pass` is a template-authorized zero-work verdict,
            # and round 5 appended exactly that with only the digest red. Measured: the slice
            # contains neither literal today, so this is emptiness, not an allowlist.
            for authorizing in ("verification_status", "'pass'", '"pass"', " is `pass`"):
                self.assertNotIn(authorizing, doc,
                                 "the rubric names the pass side; it grades a fail, and the "
                                 "pass side is the launch template's output contract")
            # …and the AXIS the tie-breaks tie-break FOR. Round 4 inverted the lead paragraph to
            # "the value grades the consequence … One question selects the value: how severe the
            # consequence of the defect is", kept "names the repair" so the witness above still
            # passed, and turned only the drift digest red — whose remedy line says to bump the
            # version, which is what an intentional doc edit does. The axis is the whole rule.
            self.assertIn("the value does not grade the consequence the defect would have at "
                          "`Validate`, and the size of the correction does not change it", doc)
            self.assertIn("One question selects the value: whether `Generate.generate`, re-run "
                          "with the finding and the same inputs, can resolve the finding", doc)
            # Every literal here must occur in the REAL document, or the assertion is true of any
            # slice and pins nothing.
            real = _REAL_PHASE_02.read_text(encoding="utf-8")
            for absent in ("#### The harness reviewer",
                           "## On-failure behavior",
                           "The repair is counted on the record, not in the run"):
                self.assertIn(absent, real, f"{absent!r} no longer occurs in the document, so "
                                            f"asserting its absence from the slice pins nothing")
                self.assertNotIn(absent, doc)

    def test_severity_rubric_states_every_verdict_severity_at_its_own_bullet(self) -> None:
        """Enumeration coupling (`spec2science-enforcement-change` rule 3-a): the rubric must state
        each severity the CODE accepts, at its own bullet, and state no other.

        PINNED: that every member of `VERDICT_SEVERITIES` except the pass-side `none` opens
        exactly one `- `<value>`:` bullet of the slice, and that the bullet count equals that
        membership — so a value added to the enum, or a bullet deleted from the document, is red
        and NAMES the value. The count comes from the code; the document is checked against it.
        SAMPLED: nothing about what each bullet SAYS — the wording is prose a leaf reads, and
        `test_severity_rubric_document_is_the_rubric_subsection_of_the_real_phase_02` pins only
        the span. `none` has no named constant of its own (the pass side is the bare literal in
        `leaf_contract.validate_verdict`), so its exclusion is self-tested against the tuple rather
        than written out."""
        self.assertIn("none", VERDICT_SEVERITIES,
                      "the pass-side literal left the enum; the exclusion below now removes "
                      "nothing and the count would be off by one")
        expected = set(VERDICT_SEVERITIES) - {"none"}
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            doc = _conductor(repo)._build_leaf_verify_context(refs)["severity_rubric_document"]
        # A VALUE bullet is one whose opener is `<word>`: — the shape the three value bullets
        # use. Summing openers over the ENUM (round 1's fix) restored nothing: it could never see
        # a bullet for a value outside the enum, so `- `fatal`: …` shipped green where the older
        # count caught it. Collect the openers from the DOCUMENT and compare the set.
        found = re.findall(r"^- `([a-z_]+)`:", doc, flags=re.MULTILINE)
        self.assertEqual(sorted(found), sorted(expected),
                         "the rubric's value bullets are not exactly the enum's failing values; "
                         "a bullet naming a value the verdict schema refuses would send the "
                         "reviewer into a schema-repair loop, and a missing one leaves a value "
                         "unexplained. Note the shape this reads: a NON-value bullet must not "
                         "open `- `identifier`:` — write it without the colon.")

    def test_missing_phase_02_raises(self) -> None:
        # Same disposition as the node artifacts, and for the same corrected reason: a
        # whitespace-only value is counted missing and raises, so degrading only defers the
        # refusal one frame into `record_launch` (issue #169). The read's own error names the
        # file (the `pure_severity_rubric_document_missing` label went in issue #643).
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            (scratch_framework_root(self) / _PHASE_02).unlink()
            with self.assertRaises(OSError) as cm:
                _conductor(repo)._build_leaf_verify_context(refs)
            self.assertIn("phase_02_source_review.md", str(cm.exception))

    def test_non_utf8_phase_02_raises(self) -> None:
        # The decode error does not name the file (accepted in issue #643: a dev document).
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            (scratch_framework_root(self) / _PHASE_02).write_bytes(
                b"#### Severity of a finding\n\xff\xfe\n## On-failure behavior\n")
            with self.assertRaises(UnicodeDecodeError):
                _conductor(repo)._build_leaf_verify_context(refs)

    def test_unsliceable_phase_02_raises_the_slicer_diagnosis(self) -> None:
        # A readable document whose anchors moved is a DIFFERENT diagnosis from an absent one:
        # the operator's repair is the document's headings, not a missing file. Driven by the
        # REAL document with its terminator heading removed, so the fixture is the failure an
        # operator would actually produce.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            real = _REAL_PHASE_02.read_text(encoding="utf-8")
            self.assertIn("\n## On-failure behavior\n", real)
            (scratch_framework_root(self) / _PHASE_02).write_text(
                real.replace("\n## On-failure behavior\n", "\n## Retry policy\n"),
                encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                _conductor(repo)._build_leaf_verify_context(refs)
            self.assertIn("phase_02_source_review.md: '## Retry policy' follows the rubric, not "
                          "'## On-failure behavior'", str(cm.exception))


class NumberedSectionRangeTests(unittest.TestCase):
    """The engine the numbered-section slicer delegates to (issue #169).

    These rows drive the properties its docstring states that no caller's document can currently
    exercise — measured: a mutant searching for the end anchor from index 0 rather than from
    `start + 1` survived the whole suite, because the real documents are in heading order.
    """

    def test_it_keeps_the_range_and_drops_the_title_the_preamble_and_the_terminator(self) -> None:
        doc = ("# Title\n\npreamble\n\n## 1. One\none body\n\n## 2. Two\ntwo body\n\n"
               "## 5. Five\nfive body\n")
        self.assertEqual(wc._numbered_section_range(doc, "1", "5", subject="s"),
                         "## 1. One\none body\n\n## 2. Two\ntwo body")

    def test_a_back_reference_above_the_section_is_not_the_terminator(self) -> None:
        doc = "## 5. Legality\nearly\n\n## 1. ABI\nabi body\n\n## 5. Legality\nlate\n"
        self.assertEqual(wc._numbered_section_range(doc, "1", "5", subject="s"),
                         "## 1. ABI\nabi body")

    def test_a_missing_anchor_raises_and_names_the_subject(self) -> None:
        for begin, end, doc in (("1", "5", "## 5. only\nb\n"),
                                ("1", "5", "## 1. only\nb\n")):
            with self.subTest(doc=doc):
                with self.assertRaises(ValueError) as caught:
                    wc._numbered_section_range(doc, begin, end, subject="the runner contract")
                self.assertIn("the runner contract", str(caught.exception))

    def test_a_decimal_subsection_does_not_anchor(self) -> None:
        with self.assertRaises(ValueError):
            wc._numbered_section_range("## 1.5 sub\nb\n\n## 5. end\nb\n", "1", "5",
                                       subject="s")
        with self.assertRaises(ValueError):
            wc._numbered_section_range("## 1. one\nb\n\n## 5.1 sub\nb\n", "1", "5",
                                       subject="s")


# ======================================================================================
# _source_review_severity_rubric_section (the slicer's own contract, on synthetic text)
# ======================================================================================
class SeverityRubricSlicerTests(unittest.TestCase):
    _DOC = ("# Title\n\npreamble\n\n"
            "#### G7. dependency consistency\ng7 body\n\n"
            "#### Severity of a finding (`issue_severity`)\nlead sentence\n"
            "- `minor`: m\n\n"
            "## On-failure behavior\nretry body\n")

    def test_keeps_the_subsection_and_drops_the_checklist_and_on_failure(self) -> None:
        self.assertEqual(
            wc._source_review_severity_rubric_section(self._DOC),
            "#### Severity of a finding (`issue_severity`)\nlead sentence\n- `minor`: m")

    def test_missing_begin_anchor_raises(self) -> None:
        with self.assertRaises(ValueError):
            wc._source_review_severity_rubric_section(
                "#### G7. x\nbody\n\n## On-failure behavior\nb\n")

    def test_missing_end_anchor_raises(self) -> None:
        # Degrading to "everything after the heading" would hand the reviewer the phase's own
        # retry policy as if it were part of the rubric.
        with self.assertRaises(ValueError):
            wc._source_review_severity_rubric_section(
                "#### Severity of a finding\n- `minor`: m\n")

    def test_a_subsection_appended_after_the_rubric_raises(self) -> None:
        # Round 2's probe: a new `#### …` subsection between the rubric and `## On-failure
        # behavior` was ABSORBED into the slice and shipped to the reviewer inside a fence
        # labelled "choose `issue_severity` by it" — green everywhere but the drift digest, whose
        # remedy line then tells the maintainer to bump the version. The slice now ends at the
        # first heading and refuses one that is not the expected terminator, by name.
        doc = self._DOC.replace(
            "\n## On-failure behavior",
            "\n#### Recording a finding\n- Each `findings[]` entry names its checklist item.\n"
            "\n## On-failure behavior")
        with self.assertRaises(ValueError) as cm:
            wc._source_review_severity_rubric_section(doc)
        self.assertIn("Recording a finding", str(cm.exception))
        # The message must name a repair the editor can actually perform. Round 5's probe added
        # a legitimate `### 2-3. Generate.gate substep`, and the earlier wording ("the rubric
        # must stay the last subsection of §2-2") prescribed something that edit cannot satisfy
        # while the rubric stays in §2-2 — it named neither real repair.
        self.assertIn("Move it above §2-2, or the rubric to the end of §2-2",
                      str(cm.exception))
        # …and it must survive the run log, which keeps `str(exc)[:200]`. A remedy truncated
        # before it is stated is the half-remedy this message exists to avoid.
        self.assertLessEqual(len(str(cm.exception)), 200,
                             "the raise is longer than the 200 characters the run-log detail "
                             "keeps, so the operator sees it cut mid-sentence")

    def test_a_terminator_rename_that_only_APPENDS_words_still_raises(self) -> None:
        # Three documents promise an operator that renaming `## On-failure behavior` fails the
        # substep closed. Under the word-boundary end anchor `## On-failure behavior and retry`
        # still anchored, so the slice silently accepted a renamed section and only the drift
        # digest — remedy: "bump the version" — would have spoken (round 5). The terminator is an
        # exact line now, and this is the case that distinguishes the two.
        doc = self._DOC.replace("## On-failure behavior", "## On-failure behavior and retry")
        with self.assertRaises(ValueError) as cm:
            wc._source_review_severity_rubric_section(doc)
        self.assertIn("and retry", str(cm.exception))

    def test_a_renamed_following_section_still_raises_by_name(self) -> None:
        # The other half: ending at the first heading must not turn a RENAMED terminator into a
        # silent success. The named error is what tells an operator which document to repair.
        doc = self._DOC.replace("## On-failure behavior", "## Retry policy")
        with self.assertRaises(ValueError) as cm:
            wc._source_review_severity_rubric_section(doc)
        self.assertIn("Retry policy", str(cm.exception))

    def test_a_longer_heading_that_merely_starts_with_the_phrase_does_not_anchor(self) -> None:
        # `(?:\s|$)` is the word boundary: `#### Severity of a findings table` is a different
        # subsection, and anchoring on it would slice a document the rubric is not in.
        with self.assertRaises(ValueError):
            wc._source_review_severity_rubric_section(
                "#### Severity of a findingsTable\nbody\n\n## On-failure behavior\nb\n")

    def test_an_end_anchor_before_the_begin_anchor_is_not_counted(self) -> None:
        # The end search starts AFTER the begin index; a back-reference above the heading must
        # not produce an empty (or reversed) slice.
        doc = ("## On-failure behavior\nearly\n\n#### Severity of a finding\n- `minor`: m\n\n"
               "## On-failure behavior\nretry body\n")
        self.assertEqual(wc._source_review_severity_rubric_section(doc),
                         "#### Severity of a finding\n- `minor`: m")


# ======================================================================================
# The generate.verify reviewer loop: happy path, fail verdict, repair, exhaustion, transport
# ======================================================================================
class PureVerifySubstepTests(unittest.TestCase):
    def _run(self, envelopes, *, cls=None, stage_phase_02=True, llm_config=None, unlink=None):
        self._tmp = tempfile.TemporaryDirectory()
        repo = Path(self._tmp.name)
        refs = _verify_node(repo)
        if not stage_phase_02:
            # The framework's phase_02 is absent: removed from a scratch framework root.
            (scratch_framework_root(self) / _PHASE_02).unlink()
        if unlink is not None:
            # A repo-relative path, computed from the node's refs, removed after staging.
            (repo / unlink(refs)).unlink()
        c = _reviewer_conductor(repo, envelopes, cls=cls, llm_config=llm_config)
        # Record the run-log rows without suppressing them: the real `emit` still runs, so what a
        # test reads back is what the operator's event stream carries.
        c.events = []  # type: ignore[attr-defined]
        _real_emit = c.emit
        def _emit(event, **fields):  # type: ignore[no-untyped-def]
            c.events.append({"event": event, **fields})  # type: ignore[attr-defined]
            _real_emit(event, **fields)
        c.emit = _emit  # type: ignore[assignment,method-assign]
        oc = _run_verify(c, refs)
        return c, refs, oc

    def tearDown(self) -> None:
        if hasattr(self, "_tmp"):
            self._tmp.cleanup()

    def test_context_assembly_failure_is_a_recorded_fail_closed_outcome(self) -> None:
        """The HANDLER pin for issue #142's fail-closed disposition, not the builder's.

        `_build_leaf_verify_context` raising is only half the contract: `run_substep`'s callers
        must never see an exception, so this loop has to convert it into the same recorded
        `pure_context_assembly_failed` transport outcome the producer produces. Deleting the
        try/except around the call would leave every builder-side test above green.

        A `pass` envelope is queued deliberately: if the recovery were missing in the other
        direction — the failure swallowed and the launch continued — the reviewer would return
        `pass` and the assertions on spawn count and artifacts would catch it.
        """
        c, refs, oc = self._run([_envelope(_verdict("pass"))],
                               unlink=lambda r: f"{r.spec_path}/controlled_spec.md")
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.leaf_returncode, 1)      # transport => run_phase's fail_closed route
        self.assertIsNotNone(oc.infra_error)
        self.assertEqual(oc.infra_error[0], "pure_context_assembly_failed")
        self.assertIn("pure_controlled_spec_document_missing", oc.infra_error[1])
        self.assertEqual(oc.output_refs, [])
        self.assertEqual(_spawned(c), 0)  # no leaf was billed
        base = c.repo_root / refs.review_ref
        self.assertFalse((base / "review_meta.json").exists())
        self.assertFalse((base / "verdict_meta.json").exists())
        # The run-log row is the operator's only trace of WHICH document was missing: the
        # fail_closed reason downstream carries the tag but not the path. Deleting the emit left
        # this file green before this assertion existed.
        events = [e for e in c.events if e["event"] == "pure_context_assembly_failed"]
        self.assertEqual(len(events), 1, c.events)
        self.assertEqual(events[0]["node_key"], refs.node_key)
        self.assertIn("pure_controlled_spec_document_missing", events[0]["detail"])

    def test_a_missing_severity_rubric_is_the_same_recorded_fail_closed_outcome(self) -> None:
        """Twin of the test above for the sliced document (issue #143): the node's artifacts
        staged, phase_02 absent, so the rubric read is driven on its own.
        """
        c, refs, oc = self._run([_envelope(_verdict("pass"))], stage_phase_02=False)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.infra_error[0], "pure_context_assembly_failed")
        self.assertIn("phase_02_source_review.md", oc.infra_error[1])
        self.assertEqual(_spawned(c), 0)  # no leaf was billed
        base = c.repo_root / refs.review_ref
        self.assertFalse((base / "review_meta.json").exists())
        events = [e for e in c.events if e["event"] == "pure_context_assembly_failed"]
        self.assertEqual(len(events), 1, c.events)
        self.assertIn("phase_02_source_review.md", events[0]["detail"])

    def test_a_missing_node_artifact_is_the_same_recorded_fail_closed_outcome(self) -> None:
        """Issue #467: the node artifacts degraded to `""`, and the blank was refused one frame
        later inside `record_launch`, escaping `run_substep` and aborting the conductor with no
        outcome row. Each is now the same recorded outcome as a missing contract. (The IR left
        this reviewer's context in issue #724 PR-3; its missing file is the harness reviewer's
        row now, and the producer's.)"""
        rows = (
            (lambda r: f"{r.source_dir()}/codegen_bundle.json", "pure_bundle_document_missing"),
            (lambda r: f"{r.spec_path}/controlled_spec.md",
             "pure_controlled_spec_document_missing"),
            (lambda r: f"{r.spec_path}/tests.md", "pure_tests_document_missing"),
        )
        for rel_of, marker in rows:
            with self.subTest(marker=marker):
                c, refs, oc = self._run([_envelope(_verdict("pass"))], unlink=rel_of)
                try:
                    self.assertEqual(oc.status, "fail")
                    self.assertEqual(oc.leaf_returncode, 1)
                    self.assertEqual(oc.infra_error[0], "pure_context_assembly_failed")
                    self.assertIn(marker, oc.infra_error[1])
                    self.assertEqual(oc.output_refs, [])
                    self.assertEqual(_spawned(c), 0)  # no leaf was billed
                    base = c.repo_root / refs.review_ref
                    self.assertFalse((base / "review_meta.json").exists())
                    self.assertFalse((base / "verdict_meta.json").exists())
                    events = [e for e in c.events
                              if e["event"] == "pure_context_assembly_failed"]
                    self.assertEqual(len(events), 1, c.events)
                    self.assertIn(marker, events[0]["detail"])
                finally:
                    self._tmp.cleanup()

    def test_pure_pass_finalize_payload_satisfies_the_real_summary_validator(self) -> None:
        """Mirror of the producer's regression pin (billed E2E, 2026-07-16).

        A pure row's `output_refs` is empty by contract, so `_validate_agent_summary_text`
        requires `result_summary` to explain the row. The reviewer, like the producer,
        passed None on pass — which `finalize-child` rejects. These tests stub
        `runtime()`, so the only way to catch it is to run the conductor's ACTUAL
        captured payload through the REAL validators.
        """
        from tools.orchestration_runtime import (
            _extract_agent_summary_text, _validate_agent_summary_text,
        )

        c, refs, oc = self._run([_envelope(_verdict("pass"))])
        self.assertEqual(oc.status, "pass")
        payloads = [cap["--agent-run-json"] for sub, cap in c.calls
                    if sub == "finalize-child" and "--agent-run-json" in cap]
        self.assertTrue(payloads, "finalize-child must have been called with a payload")
        for payload in payloads:
            self.assertEqual(payload["output_refs"], [])  # the pure contract
            _validate_agent_summary_text(payload, _extract_agent_summary_text(payload))

    def test_pass_verdict_writes_review_meta_and_empty_output_refs(self) -> None:
        c, refs, oc = self._run([_envelope(_verdict("pass"))])
        self.assertEqual(oc.status, "pass")
        self.assertEqual(oc.output_refs, [])
        base = c.repo_root / refs.review_ref
        meta = json.loads((base / "review_meta.json").read_text())
        self.assertEqual(meta["verification_status"], "pass")
        self.assertEqual(meta["issue_severity"], "none")
        self.assertIsNone(meta["last_fail_reason"])
        # meta_contracts-required keys are all present with correct types.
        for k in ("attempt_count", "verification_status", "last_fail_reason",
                  "debug_mode", "context_isolated"):
            self.assertIn(k, meta)
        vmeta = json.loads((base / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["result"], "pass")
        self.assertIsNone(vmeta["failure_category"])
        self.assertEqual(vmeta["prompt_contract_version"], LEAF_PROMPT_CONTRACT_VERSION)
        self.assertEqual(vmeta["per_attempt"][0]["model"], "claude-opus-4-8")
        self.assertEqual(vmeta["per_attempt"][0]["model_provenance"], "result_envelope")

    def test_a_codex_reviewer_attempt_records_the_host_pinned_model(self) -> None:
        """Issue #348, the reviewer loop's twin of the producer row: a codex reviewer's
        `per_attempt[].model` records the host-pinned slug (not the streamed value, absent or
        forged) and equals the agent-run row of the same launch."""
        from tools.tests.test_workshop_producer import _codex_proc
        for label, streamed in (("no streamed model", None), ("forged stream", "forged-model")):
            def _writes_pass(c, tree, kwargs, streamed=streamed):
                (tree / "verdict.json").write_text(json.dumps(_verdict("pass")),
                                                   encoding="utf-8")
                proc = _codex_proc()
                proc.model = streamed
                return proc
            with self.subTest(stream=label), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)
                refs = _verify_node(repo)
                c = _reviewer_conductor(repo, [], llm_config=_cfg(
                    "codex", agent_model="gpt-6.1-sol"))
                homes = tempfile.TemporaryDirectory()
                self.addCleanup(homes.cleanup)
                c.homes = Path(homes.name).resolve() / "homes"
                # The thread the launch emitted (what the fake recorded), as the session index
                # would answer it.
                c._session_id_for_child = (  # type: ignore[assignment]
                    lambda arid, entry=None, c=c: c.__dict__.get("threads", {}).get(
                        arid, f"thread-{arid}"))
                c.leaf_actions = [_writes_pass]
                oc = _run_verify(c, refs)
                self.assertEqual(oc.status, "pass", label)
                vmeta = json.loads(
                    (c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
                row = [cap["--agent-run-json"] for sub, cap in c.calls
                       if sub == "finalize-child" and "--agent-run-json" in cap][-1]
                self.assertEqual(vmeta["per_attempt"][0]["model"], "gpt-6.1-sol", label)
                self.assertEqual(vmeta["per_attempt"][0]["model_provenance"],
                                 "codex_launch_pinned", label)
                self.assertEqual(vmeta["per_attempt"][0]["model"], row["agent_model"], label)

    def test_fail_verdict_is_substep_fail_with_projected_review_meta(self) -> None:
        c, refs, oc = self._run([_envelope(_verdict("fail", severity="minor",
                                                    reason="flux sign is wrong"))])
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.leaf_returncode, 0)      # a content fail, NOT transport
        self.assertIsNone(oc.infra_error)
        base = c.repo_root / refs.review_ref
        meta = json.loads((base / "review_meta.json").read_text())
        self.assertEqual(meta["verification_status"], "fail")
        self.assertEqual(meta["issue_severity"], "minor")
        # The reason, then every finding's summary (`verify_repair_text`, issue #347).
        self.assertEqual(meta["last_fail_reason"], "flux sign is wrong\n1. mass is not conserved")
        # A valid fail verdict is NOT a routed category — verdict_meta stays result=pass.
        vmeta = json.loads((base / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["result"], "pass")
        self.assertIsNone(vmeta["failure_category"])

    _LONG_SUMMARIES = ("`quoted` escape is missing " + "q" * 2500,
                       "the block count does not use ceil " + "c" * 2500,
                       "rank 0 writes the halo twice " + "h" * 2500)

    def _producer_repair_request_after_a_minor_verdict(self, *, resumable: bool) -> dict:
        """Drive a `minor` verdict with `_LONG_SUMMARIES` through the real routing and read the
        launch request the producer's repair turn RECORDS — via `run_substep`, so the producer
        loop's own seed of `repair_findings` is on the path, not only `build_launch_request`.
        The producer is a workshop leaf (`test_leaf_producer._WorkshopLeafFake`), whose
        lineage `child-1` the repair targets: `resumable=True` reopens it warm, `resumable=False`
        is the #209 cold first turn (a provider without warm resume, a GC'd transcript), a new
        lineage carrying the findings."""
        from tools.tests.test_leaf_producer import _workshop_conductor
        self._tmp = tempfile.TemporaryDirectory()
        repo = Path(self._tmp.name)
        refs = _verify_node(repo)
        producer = _workshop_conductor(repo)
        producer.envelopes = [_envelope(_valid_bundle())]
        self.assertEqual(producer.run_substep(refs, "generate", "generate").status, "pass")
        (target,) = [r["agent_run_id"] for r in _requests(producer)]
        reviewer = _reviewer_conductor(repo, [_envelope(_verdict(
            "fail", severity="minor", reason="escape handling is incomplete",
            findings=[{"summary": s} for s in self._LONG_SUMMARIES]))])
        reviewer.homes = repo / ".reviewer_homes"
        reviewer._n = 100  # its arids (and lineage ids) apart from the producer's
        oc = _run_verify(reviewer, refs)
        self.assertEqual(oc.status, "fail")
        decision = reviewer.classify_failure(refs, "source_review", [oc])
        self.assertEqual((decision.reason, decision.repair_strategy), ("verify_minor", "reuse"))
        findings = reviewer._read_repair_findings(refs, decision.reason, "source_review")
        repair = reviewer._repair_payload(decision, target, findings=findings)
        # What `run_phase` does before a reopened producer attempt
        # (`_ensure_fresh_producer_id`): a new source directory.
        refs = wc.NodeRefs(target_id=refs.target_id, node_key=refs.node_key,
                           spec_path=refs.spec_path, ir_id=refs.ir_id,
                           interface_id=refs.interface_id,
                           pipeline_id=refs.pipeline_id, source_id=refs.source_id + "_reopen")
        (repo / refs.source_dir() / "src").mkdir(parents=True)
        # The producer repair turn, on the producer's fake: one valid bundle answers it.
        producer.calls = []
        producer.resumable = resumable
        evidence = producer.__dict__.setdefault("evidence", {})
        with mock.patch.object(
                wc_ort, "_read_launch_request_payload",
                lambda repo_root, oid, *, agent_run_id: evidence.get(
                    f"{agent_run_id}.request.input.json")):
            produced = producer.run_substep(refs, "generate", "generate", repair=repair)
        self.assertEqual(produced.status, "pass")
        launches = _requests(producer)
        self.assertEqual(len(launches), 1)
        return launches[0]

    def _expected_fold(self) -> str:
        expected = ("escape handling is incomplete\n"
                    + "\n".join(f"{i}. {s}"
                                 for i, s in enumerate(self._LONG_SUMMARIES, start=1)))
        # Longer than every clip a reader of it could apply (the diagnostician's 6000 budget
        # is the largest in the tree).
        self.assertGreater(len(expected), 6000)
        return expected

    def test_every_finding_of_a_minor_verdict_reaches_the_producer_repair_request(self) -> None:
        """Issue #347's defect, end to end on the host: the reviewer's one-line reason named one
        defect and `findings[]` named more, and the warm repair's `repair_findings` carried only
        the reason (orch_20260929T204405Z_c269a003, launch 608eef82). Every summary must now be
        in the warm repair turn's recorded request."""
        req = self._producer_repair_request_after_a_minor_verdict(resumable=True)
        self.assertEqual(req["repair_strategy"], "reuse")
        self.assertTrue(req.get("warm_resume"))
        self.assertEqual(req["repair_findings"], self._expected_fold())

    def test_every_finding_reaches_a_cold_first_repair_turn_too(self) -> None:
        """The cold half of the same path: with no session to resume, the reopen's first turn
        is a cold repair (issue #209) and must carry the same whole fold."""
        req = self._producer_repair_request_after_a_minor_verdict(resumable=False)
        self.assertEqual(req["repair_strategy"], "reuse")
        self.assertNotIn("warm_resume", req)
        self.assertEqual(req["repair_findings"], self._expected_fold())

    def test_a_revision_that_drops_a_refused_finding_records_a_failed_review(self) -> None:
        finding = TestedFindingContractTests._FINDING
        verdict = _verdict("pass")
        # Exercise both real verify turns. Only the test reviewer's refusal is scripted.
        with mock.patch.object(wc.Conductor, "_confirm_review_tests",
                               return_value=wc.Conductor._ReviewTestsGate(refused="bad test")) as confirm:
            c, refs, outcome = self._run([_envelope({**verdict, "tested_findings": [finding]}),
                                         _envelope(verdict)])
        confirm.assert_called_once()
        self.assertEqual((outcome.status, _spawned(c)), ("fail", 2))
        review = json.loads((c.repo_root / refs.review_ref / "review_meta.json").read_text())
        self.assertEqual(review["issue_severity"], "minor")
        self.assertIn(finding["summary"], review["last_fail_reason"])
        metas = (c.repo_root / "workspace" / "ir").rglob("ir_meta.json")
        self.assertFalse(any(json.loads(p.read_text()).get("revision_of") for p in metas))

    def test_bounded_repair_recovers_on_second_turn(self) -> None:
        bad = {"verification_status": "pass"}  # schema violation (missing keys)
        c, refs, oc = self._run([_envelope(bad), _envelope(_verdict("pass"))])
        self.assertEqual(oc.status, "pass")
        self.assertEqual(oc.attempts, 2)
        self.assertTrue((c.repo_root / refs.review_ref / "review_meta.json").exists())

    def test_exhausted_schema_repair_no_review_meta_proof_of_work(self) -> None:
        bad = {"verification_status": "pass"}  # persistently schema-invalid
        c, refs, oc = self._run([_envelope(bad)])  # same bad envelope every turn
        self.assertEqual(oc.status, "fail")
        base = c.repo_root / refs.review_ref
        # Proof-of-work: no schema-valid verdict => review_meta.json is NOT written.
        self.assertFalse((base / "review_meta.json").exists())
        vmeta = json.loads((base / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["result"], "fail")
        self.assertEqual(vmeta["failure_category"], "verdict_schema_violation")
        self.assertTrue(vmeta.get("failure_excerpt"))

    def test_exhaustion_spends_exactly_the_repair_budget(self) -> None:
        """The reviewer loop's copy of the budget boundary, `attempt < MAX_BUNDLE_REPAIR_TURNS`,
        which had no witness either (issue #508): widened to `<=`, every exhaustion bills one
        launch more than the budget names, and the row above stays green because the fake
        repeats its last envelope for as many launches as the loop asks. The two loops are
        separate copies, so the producer's row does not cover this one. Pinned on the launch
        count, the outcome's `attempts`, and the `verdict_meta` the outer route reads."""
        from tools.leaf_contract import MAX_BUNDLE_REPAIR_TURNS
        c, refs, oc = self._run([_envelope({"verification_status": "pass"})])
        self.assertEqual(oc.status, "fail")
        self.assertEqual(_spawned(c), MAX_BUNDLE_REPAIR_TURNS + 1)
        self.assertEqual(oc.attempts, MAX_BUNDLE_REPAIR_TURNS + 1)
        vmeta = json.loads((c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["attempts"], MAX_BUNDLE_REPAIR_TURNS + 1)
        self.assertEqual(len(vmeta["per_attempt"]), MAX_BUNDLE_REPAIR_TURNS + 1)

    def test_an_unparseable_verdict_document_is_the_schema_category(self) -> None:
        """A `verdict.json` that is not JSON at all is a schema violation of the reviewer's
        document, repaired and exhausted under `verdict_schema_violation` (the pure leaf's
        `pure_response_unparseable` was the category of a reply text that held no document,
        which the workshop path does not read), and no projection is written."""
        c, refs, oc = self._run([_envelope("not a verdict at all")])
        self.assertEqual((oc.status, oc.leaf_returncode), ("fail", 0))
        self.assertFalse((c.repo_root / refs.review_ref / "review_meta.json").exists())
        vmeta = json.loads((c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["failure_category"], wc.SOURCE_REVIEW_VERDICT_SCHEMA_VIOLATION)

    def test_transport_error_routes_fail_closed(self) -> None:
        c, refs, oc = self._run([wc.ProcResult(1, "", "usage limit reached")])
        self.assertEqual(oc.status, "fail")
        self.assertNotEqual(oc.leaf_returncode, 0)   # forces run_phase's fail_closed branch
        # A transport failure has no fixable verdict — not repaired (one attempt only).
        self.assertEqual(oc.attempts, 1)
        self.assertFalse((c.repo_root / refs.review_ref / "review_meta.json").exists())

    def test_a_timed_out_reviewer_is_ended_by_its_bound_and_never_waits_out_a_quota(self) -> None:
        """Where the field hang happened, the loop classifies the dead leaf itself. A leaf the
        conductor KILLED must be read from `ProcResult.timed_out` — if this site classified the
        captured text instead, the throttle notice a wedged leaf had printed before it stopped
        answering would read as `llm_usage_limit`, and with `--wait-usage-reset` on the
        conductor would sleep for hours and re-launch a leaf it had killed itself: the
        multi-hour silent block the cap exists to remove.

        On the reviewer's workshop lineage (issue #534 PR-J4-b) a killed launch is ENDED by its
        bound (`ended_by: lineage_timeout`, its own exit on `leaf_rc`), and with no schema-valid
        `fail` in its tree it is an unfinished review, run again from the seeds until the
        repair budget is spent — never a transport death, so never a quota wait. (The pure loop
        ended at once with `infra_error: leaf_timeout`; the workshop rule is pinned whole by
        `test_workshop_reviewer`'s `test_a_pass_never_finished_exhausts_into_the_schema_category`.)"""
        from tools.leaf_contract import MAX_BUNDLE_REPAIR_TURNS
        marker = wc._leaf_timeout_marker(7200, 7203.0)
        self._tmp = tempfile.TemporaryDirectory()
        repo = Path(self._tmp.name)
        refs = _verify_node(repo)
        # wait_usage_reset ON: the opt-in that would otherwise park the run for hours.
        c = _reviewer_conductor(repo, [wc.ProcResult(
            -9, "", "You've hit your session limit · resets 3pm (Asia/Tokyo)\n" + marker,
            timed_out=True)], wait_usage_reset=True)
        events: list = []
        c.emit = lambda event, **f: events.append(event)  # type: ignore[assignment]
        oc = _run_verify(c, refs)
        spawn_kwargs = c.spawns
        self.assertEqual((oc.status, oc.leaf_returncode, oc.infra_error), ("fail", 0, None))
        self.assertEqual(c.slept, [])                # ...never parked for a reset
        self.assertEqual([e for e in events if e.startswith("leaf_usage_limit")], [])
        vmeta = json.loads((c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["failure_category"], wc.SOURCE_REVIEW_VERDICT_SCHEMA_VIOLATION)
        self.assertEqual([(a["ended_by"], a["leaf_rc"]) for a in vmeta["per_attempt"]],
                         [("lineage_timeout", -9)] * (MAX_BUNDLE_REPAIR_TURNS + 1))
        # The event has to NAME the wedged leaf; only the caller knows node/step/substep.
        self.assertEqual(spawn_kwargs[0]["timeout_context"],
                         {"node_key": refs.node_key, "step": "source_review", "substep": "verify",
                          "agent_run_id": spawn_kwargs[0]["child_arid"],
                          "leaf_mode": "workshop"})

    def _waiting(self, *procs: wc.ProcResult, flag: bool = True,
                 record: bool = False) -> tuple:
        """A reviewer-loop driver (`_run_verify`): `procs` are the scripted leaf results (the
        last one repeats; the fake refuses a launch far past the script, so a wait that never
        counts its budget is a red row rather than a hang), a passing verdict is appended when
        only one is given. Every launch request is on `_requests(c)` and every spawn's kwargs
        on `c.spawns` (`record` is kept for the callers that say they read them); events land
        on `c.events` either way (so a flag-off run can assert it emitted nothing)."""
        self._tmp = tempfile.TemporaryDirectory()
        repo = Path(self._tmp.name)
        refs = _verify_node(repo)
        c = _reviewer_conductor(
            repo, list(procs) + ([wc.ProcResult(0, _envelope(_verdict("pass")), "")]
                                 if len(procs) == 1 else []), wait_usage_reset=flag)
        c.events = []
        c.emit = lambda event, **f: c.events.append((event, f))  # type: ignore[assignment]
        return c, refs

    _QUOTA = wc.ProcResult(1, "", "Claude AI usage limit reached")
    _FLAKE = wc.ProcResult(1, "", "API Error: Connection closed mid-response.")

    def test_a_missing_lineage_home_on_a_warm_repair_falls_back_to_a_cold_repair_of_the_same_verdict(self) -> None:
        """The reviewer twin of the producer's missing-home row (issue #508).
        `_spawn_workshop_turn` returns None when a warm resume has no lineage home to run in
        (issue #245; `workshop_lineage_home_missing`); the loop keeps its repair target, so the
        NEXT turn is still a `reuse` repair of the reviewer's own schema-violating verdict —
        findings and full context — rather than a fresh review that forgets what it was
        repairing. The two loops are separate copies of that line, and the producer's row left
        the reviewer's unwitnessed: with it dropped, the fallback launch here renders with
        `repair_strategy: none`. (The pure loop's fallback also re-sent the prior verdict as
        `prior_document`; with the home gone a workshop lineage has no snapshot to seed it from,
        so the fallback is seeded from the seeds alone.)

        The missing home is faked where production detects it (`record_launch`'s
        `workshop_lineage_home_missing`, which the runtime's record-launch returns before it
        writes any launch state and so before any leaf is spawned; the fake runs the real
        record first and then adds the flag, so the dead warm turn's request stays
        observable), on the claude fake, where a session id is the child's arid.
        """
        c, refs = self._waiting(wc.ProcResult(0, _envelope({"verification_status": "pass"}), ""),
                                wc.ProcResult(0, _envelope(_verdict("pass")), ""), record=True)
        real_record = c.record_launch
        vanished: list[bool] = []

        def _vanish_once(child_arid, request, entry=None, **kw):
            rec = real_record(child_arid, request, entry, **kw)
            if request.get("warm_resume") and not vanished:
                vanished.append(True)
                return {**rec, "workshop_lineage_home_missing": True}
            return rec

        c.record_launch = _vanish_once  # type: ignore[assignment]
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        self.assertEqual(vanished, [True])
        # Three requests built: cold, the warm repair that died to the missing home, the cold
        # repair that replaced it. Two spawned: the dead warm turn never reached the leaf.
        requests = _requests(c)
        self.assertEqual([r["repair_strategy"] for r in requests], ["none", "reuse", "reuse"])
        self.assertTrue(requests[1].get("warm_resume"))
        self.assertFalse(requests[2].get("warm_resume"))
        self.assertEqual(requests[2]["repair_target_agent_run_id"], "child-1")
        self.assertTrue(requests[2].get("repair_findings"))
        self.assertTrue(requests[2].get("pure_context"))
        self.assertNotEqual(requests[2]["workshop_lineage_id"], "child-1")
        self.assertEqual([k.get("resume_session_id") for k in c.spawns], [None, None])
        self.assertEqual(oc.attempts, 2)
        self.assertTrue(any(ev == "resume_session_unavailable"
                            and f.get("reason") == "workshop_lineage_home_missing"
                            for ev, f in c.events), c.events)

    def test_a_repair_whose_session_is_not_resumable_is_built_and_spawned_cold(self) -> None:
        """The reviewer loop decides `warm` in its own lineage machine
        (`_WorkshopLineageMachine.next_launch`, asking `_workshop_session_resumable`), and the
        producer's row does not reach this copy (issue #508, round 1: dropping the resumability
        half left the suite green). A schema-violating verdict whose session is gone must be
        repaired COLD: the request carries the findings and the full context, the new lineage's
        tree carries the prior verdict (seeded from the old lineage's snapshot — what the pure
        loop's `prior_document` carried), and the spawn names no session to resume. Warm
        instead, the repair would be a `--resume` of a transcript that no longer exists."""
        c, refs = self._waiting(wc.ProcResult(0, _envelope({"verification_status": "pass"}), ""),
                                wc.ProcResult(0, _envelope(_verdict("pass")), ""), record=True)
        c.resumable = False
        carried: list = []
        write_first, write_second = c.leaf_actions

        def _reads_the_carried_verdict(conductor, tree, kwargs):
            carried.append(json.loads((tree / "verdict.json").read_text(encoding="utf-8")))
            return write_second(conductor, tree, kwargs)

        c.leaf_actions = [write_first, _reads_the_carried_verdict]
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        requests = _requests(c)
        self.assertEqual([r["repair_strategy"] for r in requests], ["none", "reuse"])
        self.assertFalse(requests[1].get("warm_resume"))
        self.assertEqual(requests[1]["repair_target_agent_run_id"], "child-1")
        self.assertTrue(requests[1].get("repair_findings"))
        self.assertEqual(carried, [{"verification_status": "pass"}])
        self.assertTrue(requests[1].get("pure_context"))
        self.assertEqual([k.get("resume_session_id") for k in c.spawns], [None, None])

    def test_every_reviewer_launch_names_the_target_language(self) -> None:
        """The generate reviewer's template carries `{{language:<name>}}` markers, and the
        request must name the language they are composed for (issue #289): a launch without
        `pure_language` is refused at render. Driven through the real reviewer loop, cold launch
        and repair turn both — the render in the unit tests builds its own requests."""
        c, refs = self._waiting(wc.ProcResult(0, _envelope("nope"), ""),
                                wc.ProcResult(0, _envelope(_verdict("pass")), ""), record=True)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        self.assertGreaterEqual(len(_requests(c)), 2)
        import tools.orchestration_runtime as ort
        for request in _requests(c):
            self.assertEqual(request.get("pure_language"), c.target.toolchain["language"])
            # ...and the parallel backend its `{{parallel:<name>}}` markers are (issue #316).
            self.assertEqual(request.get("pure_parallel"), c.target.parallel_backend)
            ort._leaf_launch_template(request)  # composes, i.e. does not raise

    def test_wait_usage_reset_recovers_a_transport_usage_limit(self) -> None:
        """--wait-usage-reset (opt-in) mirrors the producer: a reviewer transport death the
        classifier tags `llm_usage_limit` is waited out in place on the fixed schedule and
        re-launched, rather than fail-closing. The wait is not a repair turn (attempts stays the
        reviewer's repair count)."""
        c, refs = self._waiting(wc.ProcResult(1, "", "usage limit reached"))
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        self.assertEqual(_spawned(c), 2)
        self.assertEqual(oc.attempts, 2)             # launch count (the wait launch is counted)
        self.assertEqual(c.slept, [wc.USAGE_LIMIT_WAIT_SCHEDULE_SECONDS[0]])
        self.assertTrue((c.repo_root / refs.review_ref / "review_meta.json").exists())

    def test_the_reviewer_wait_asks_the_provider_of_its_own_entry(self) -> None:
        """Issue #405, the reviewer half: the reset probe is asked with the reviewer loop's OWN
        `entry` (a per-substep override is the provider whose window is read). The substep's
        entry is made distinguishable by a sentinel model."""
        import dataclasses
        c, refs = self._waiting(wc.ProcResult(1, "", "usage limit reached"))
        orig_entry_for = c.entry_for

        def _entry_for(phase, substep):
            entry = orig_entry_for(phase, substep)
            if (phase, substep) == ("source_review", "verify"):
                return dataclasses.replace(entry, model="per-substep-sentinel")
            return entry
        c.entry_for = _entry_for  # type: ignore[assignment]
        asked: list = []
        c._read_usage_reset = (  # type: ignore[assignment]
            lambda entry, arid: asked.append(entry) or usage_reset.ResetReading(
                None, None, usage_reset.FAILURE_PROBE_FAILED, "stub"))
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        self.assertEqual([e.model for e in asked], ["per-substep-sentinel"])

    def test_wait_usage_reset_recovers_a_real_cli_abort_in_either_shape(self) -> None:
        """REGRESSION, production shapes: the CLI reports a usage limit on STDOUT with a 0-byte
        stderr, in one of two recorded shapes — the bare message (5 of the 6 incidents on record)
        or the `--output-format json` envelope carrying it in `result` (the 1 that struck a pure
        leaf, verbatim below from `orch_20260719T021249Z_419ebdf9`). The wait is decided from the
        classifier's tag, so BOTH shapes wait the same first schedule entry on this loop; this
        pins that the tag reaches the wait from the reviewer loop as well as from the producer's.
        It does NOT pin the classifier's `"result":"` prefix — the recorded message names the
        `session` window, which the bare `session limit` fallback tags too (measured: green with
        the prefix alternative deleted); that prefix is pinned by
        `test_workflow_conductor.py::test_an_enveloped_abort_is_tagged_whatever_the_cli_key_order`."""
        bare = "You've hit your session limit · resets 5:50pm (Asia/Tokyo)\n"
        enveloped = (
            '{"type":"result","subtype":"success","is_error":true,"api_error_status":429,"duration_ms":64'
            '6,"duration_api_ms":0,"num_turns":1,"result":"You\'ve hit your session limit · resets 12:30pm'
            ' (Asia/Tokyo)","stop_reason":"stop_sequence","session_id":"160cb9c9-b595-4a87-aa72-fc1cf86c4'
            '878","total_cost_usd":0,"usage":{"input_tokens":0,"cache_creation_input_tokens":0,"cache_rea'
            'd_input_tokens":0,"output_tokens":0,"server_tool_use":{"web_search_requests":0,"web_fetch_re'
            'quests":0},"service_tier":"standard","cache_creation":{"ephemeral_1h_input_tokens":0,"epheme'
            'ral_5m_input_tokens":0},"inference_geo":"","iterations":[],"speed":"standard"},"modelUsage":'
            '{},"permission_denials":[],"terminal_reason":"api_error","fast_mode_state":"off","uuid":"ab0'
            '9298a-847a-415f-87d6-88205cc51fb4"}')
        for shape, stdout in (("bare", bare), ("enveloped", enveloped)):
            with self.subTest(shape=shape):
                c, refs = self._waiting(wc.ProcResult(1, stdout, ""))
                oc = _run_verify(c, refs)
                self.assertEqual(oc.status, "pass")
                self.assertEqual(_spawned(c), 2)                # waited, then relaunched
                self.assertEqual(c.slept, [wc.USAGE_LIMIT_WAIT_SCHEDULE_SECONDS[0]])

    def test_the_reviewer_wait_budget_is_the_schedule_then_fails_closed(self) -> None:
        """The reviewer loop's OWN `usage_waits` bookkeeping, driven through the real loop (the
        conductor-file rows drive a fake loop with its own copy of the guard and cannot see this
        call site): four usage-limit deaths sleep exactly the schedule, the fourth is DECLINED
        `budget_spent` with the death's own tag, and the substep fails with the honest launch
        count. Without this row `usage_waits += 1` could be dropped at this site with the suite
        green — a lasting quota would then park `generate.verify` 900 s forever."""
        c, refs = self._waiting(*([self._QUOTA] * (wc.MAX_USAGE_LIMIT_WAITS + 1)))
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.infra_error[0], "llm_usage_limit")
        self.assertEqual(_spawned(c), wc.MAX_USAGE_LIMIT_WAITS + 1)
        self.assertEqual(oc.attempts, wc.MAX_USAGE_LIMIT_WAITS + 1)
        self.assertEqual(c.slept, list(wc.USAGE_LIMIT_WAIT_SCHEDULE_SECONDS))
        waits = [f for e, f in c.events if e == "leaf_usage_limit_wait"]
        self.assertEqual([w["wait_attempt"] for w in waits], [1, 2, 3])
        declined = [f for e, f in c.events if e == "leaf_usage_limit_wait_declined"]
        self.assertEqual([(d["reason"], d["tag"], d["wait_attempt"]) for d in declined],
                         [("budget_spent", "llm_usage_limit", wc.MAX_USAGE_LIMIT_WAITS + 1)])
        meta = json.loads((c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
        self.assertEqual(meta["attempts"], wc.MAX_USAGE_LIMIT_WAITS + 1)
        self.assertEqual([a["failure_category"] for a in meta["per_attempt"]],
                         ["pure_transport"] * (wc.MAX_USAGE_LIMIT_WAITS + 1))

    def test_a_flag_off_usage_limit_emits_no_wait_event_at_all(self) -> None:
        """`docs/ORCHESTRATION.md`: "with the flag off nothing is emitted and the death is
        terminal as before", and `docs/RUNBOOK.md` tells the operator to read a
        `leaf_usage_limit_wait_declined` as "an opted-in run still fail_closed". A decline
        emitted on the flag-off path would make that reading false for a run that never opted
        in; the flag check is the FIRST thing `_usage_limit_wait` does, and this pins it."""
        c, refs = self._waiting(self._QUOTA, flag=False)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.infra_error[0], "llm_usage_limit")
        self.assertEqual(c.slept, [])
        self.assertEqual([e for e, _ in c.events if e.startswith("leaf_usage_limit")], [])

    def test_the_reviewer_waits_only_a_usage_limit_not_any_transport_death(self) -> None:
        """The reviewer call site's tag guard, driven for real. A transient death takes the
        transient retry (2 s), never the usage schedule; a 4xx is terminal at once. Widening the
        guard to "any non-timeout transport death" would park a 429 for 15 minutes AND emit a
        `leaf_usage_limit_wait` whose `tag` is what the death carried — which is why the tag is
        taken from `infra_error` rather than spelled inside `_usage_limit_wait`."""
        c, refs = self._waiting(self._FLAKE)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        self.assertEqual(c.slept, [2.0])                                  # transient backoff
        self.assertEqual([e for e, _ in c.events if e.startswith("leaf_usage_limit")], [])
        c, refs = self._waiting(wc.ProcResult(1, "", "API Error: 400 invalid_request_error"))
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.infra_error[0], "llm_client_error")
        self.assertEqual(c.slept, [])
        self.assertEqual([e for e, _ in c.events if e.startswith("leaf_usage_limit")], [])

    def test_the_reviewer_wait_is_not_a_repair_turn(self) -> None:
        """`attempt` and `resume_session_id` are UNCHANGED across a wait, in the reviewer loop:
        (1) a wait on a cold first attempt re-launches COLD — `repair_strategy: none`, no
        `resume_session_id` on the spawn — and the following schema violation still gets its
        repair turn (a wait that spent one would refuse it and fail closed); (2) a wait that
        interrupts a REPAIR turn re-runs that repair — still a `reuse` with the same findings —
        but, on the workshop lineage, COLD in a new lineage seeded from the seeds alone: a dead
        session is never resumed, since it would continue a half-written turn (issue #534 step
        3; `test_workshop_reviewer`'s `test_a_dead_warm_repair_is_retried_cold_never_resumed`).
        Asserted on the launch request and the spawn kwargs, not on the absence of a carrier a
        transport death never sets."""
        # (1) quota on the cold attempt, then EVERY repair turn the budget allows is needed:
        # `MAX_BUNDLE_REPAIR_TURNS` malformed verdicts before the valid one. A wait that spent
        # one `attempt` would refuse the last repair and fail closed (the fixture straddles the
        # budget on purpose — one malformed verdict would pass under that regression).
        from tools.leaf_contract import MAX_BUNDLE_REPAIR_TURNS
        malformed = [wc.ProcResult(0, _envelope("nope"), "")] * MAX_BUNDLE_REPAIR_TURNS
        c, refs = self._waiting(self._QUOTA, *malformed,
                                wc.ProcResult(0, _envelope(_verdict("pass")), ""), record=True)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        self.assertEqual(_spawned(c), MAX_BUNDLE_REPAIR_TURNS + 2)
        self.assertEqual(c.slept, [wc.USAGE_LIMIT_WAIT_SCHEDULE_SECONDS[0]])
        self.assertEqual([r["repair_strategy"] for r in _requests(c)],
                         ["none", "none"] + ["reuse"] * MAX_BUNDLE_REPAIR_TURNS)
        # each repair resumes the attempt before it, starting from the cold RE-launch
        # (`child-2`): the dead attempt (`child-1`) is never a resume target
        self.assertEqual([k.get("resume_session_id") for k in c.spawns],
                         [None, None] + [f"child-{n + 2}" for n in range(MAX_BUNDLE_REPAIR_TURNS)])
        # (2) malformed verdict, quota on the repair turn, then the repair passes.
        c, refs = self._waiting(wc.ProcResult(0, _envelope("nope"), ""), self._QUOTA,
                                wc.ProcResult(0, _envelope(_verdict("pass")), ""), record=True)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        self.assertEqual(_spawned(c), 3)
        self.assertEqual([r["repair_strategy"] for r in _requests(c)],
                         ["none", "reuse", "reuse"])
        # The repair resumes the reviewer's own session; its re-run after the wait resumes none.
        self.assertEqual([k.get("resume_session_id") for k in c.spawns],
                         [None, "child-1", None])
        self.assertEqual([r["workshop_lineage_id"] for r in _requests(c)],
                         ["child-1", "child-1", "child-3"])
        # ...and the same FINDINGS: the transport death neither overwrote the carriers (the
        # guard above the wait) nor did the wait clear them — a leaf's 160-char evidence line
        # must never become the next repair prompt's findings.
        findings = [str(r.get("repair_findings", "")) for r in _requests(c)[1:]]
        self.assertEqual(findings[0], findings[1])
        self.assertTrue(findings[1])
        self.assertNotIn("usage limit", findings[1].lower())

    def test_a_transient_retry_is_not_a_repair_turn_and_the_record_counts_it(self) -> None:
        """The reviewer twin of the producer row of the same name (issue #508, rounds 1-2).
        (1) One dropped connection on the cold attempt, then a schema-violating verdict on every
        turn: the retry must not spend the repair budget, and the launch count, the outcome's
        `attempts` and `verdict_meta` must all count the flake, `MAX_BUNDLE_REPAIR_TURNS + 2`.
        (2) The connection drops on the first repair turn instead: the retry re-runs that repair
        with the same findings, and still spends no budget — cold, in a new lineage seeded from
        the seeds alone, never resuming the dead session (the workshop lineage's rule)."""
        from tools.leaf_contract import MAX_BUNDLE_REPAIR_TURNS
        malformed = wc.ProcResult(0, _envelope({"verification_status": "pass"}), "")
        c, refs = self._waiting(self._FLAKE, *([malformed] * (MAX_BUNDLE_REPAIR_TURNS + 1)),
                                record=True)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(c.slept, [2.0])
        self.assertEqual(_spawned(c), MAX_BUNDLE_REPAIR_TURNS + 2)
        self.assertEqual([r["repair_strategy"] for r in _requests(c)],
                         ["none", "none"] + ["reuse"] * MAX_BUNDLE_REPAIR_TURNS)
        self.assertEqual(oc.attempts, MAX_BUNDLE_REPAIR_TURNS + 2)
        vmeta = json.loads((c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["failure_category"], "verdict_schema_violation")
        self.assertEqual(vmeta["attempts"], MAX_BUNDLE_REPAIR_TURNS + 2)
        self.assertEqual(len(vmeta["per_attempt"]), MAX_BUNDLE_REPAIR_TURNS + 2)
        c, refs = self._waiting(malformed, self._FLAKE, *([malformed] * MAX_BUNDLE_REPAIR_TURNS),
                                record=True)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(_spawned(c), MAX_BUNDLE_REPAIR_TURNS + 2)
        self.assertEqual([r["repair_strategy"] for r in _requests(c)],
                         ["none"] + ["reuse"] * (MAX_BUNDLE_REPAIR_TURNS + 1))
        # the flaked repair (child-2) resumes the reviewer's session; its retry (child-3)
        # resumes none, in a lineage of its own
        self.assertEqual([k.get("resume_session_id") for k in c.spawns][:3],
                         [None, "child-1", None])
        self.assertEqual([r["workshop_lineage_id"] for r in _requests(c)][:3],
                         ["child-1", "child-1", "child-3"])
        findings = [str(r.get("repair_findings", "")) for r in _requests(c)[1:3]]
        self.assertEqual(findings[0], findings[1])
        self.assertTrue(findings[1])

    def test_a_warm_repair_that_never_ran_is_not_a_repair_turn(self) -> None:
        """The reviewer twin of the producer row of the same name (issue #508, round 1): a
        schema-violating verdict on every turn, the lineage home vanishing on the first warm
        repair. The dead turn must not spend the repair budget: every repair the budget allows
        still reaches a leaf (`MAX_BUNDLE_REPAIR_TURNS + 1` spawns), and `verdict_meta` counts
        the launches that ran, not the request that died."""
        from tools.leaf_contract import MAX_BUNDLE_REPAIR_TURNS
        malformed = wc.ProcResult(0, _envelope({"verification_status": "pass"}), "")
        c, refs = self._waiting(malformed, malformed, record=True)
        recorded = c.record_launch
        vanished: list[bool] = []

        def _vanish_once(child_arid, request, entry=None, **kw):
            rec = recorded(child_arid, request, entry, **kw)
            if request.get("warm_resume") and not vanished:
                vanished.append(True)
                return {**(rec or {}), "workshop_lineage_home_missing": True}
            return rec

        c.record_launch = _vanish_once  # type: ignore[assignment]
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(vanished, [True])
        self.assertEqual(_spawned(c), MAX_BUNDLE_REPAIR_TURNS + 1)
        self.assertEqual(len(_requests(c)), MAX_BUNDLE_REPAIR_TURNS + 2)
        self.assertEqual(oc.attempts, MAX_BUNDLE_REPAIR_TURNS + 1)
        vmeta = json.loads((c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["attempts"], MAX_BUNDLE_REPAIR_TURNS + 1)
        self.assertEqual(len(vmeta["per_attempt"]), MAX_BUNDLE_REPAIR_TURNS + 1)

    def test_a_verdict_accepted_after_a_transient_retry_records_every_launch(self) -> None:
        """The reviewer's PASS path counts its launches at three sites — `verdict_meta`, the
        verdict's project meta (`review_meta.json#attempt_count` here) and the terminal row's
        `result_summary` — and only the outcome's `attempts` was pinned (issue #508, round 2;
        the producer twin is `test_a_bundle_accepted_after_a_transient_retry_records_every_launch`).
        One dropped connection, then a passing verdict: two launches, and every record says 2.
        Only a re-launch in the history separates `len(per_attempt)` from `attempt + 1`."""
        c, refs = self._waiting(self._FLAKE)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        self.assertEqual(_spawned(c), 2)
        self.assertEqual(oc.attempts, 2)
        base = c.repo_root / refs.review_ref
        vmeta = json.loads((base / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["result"], "pass")
        self.assertEqual(vmeta["attempts"], 2)
        self.assertEqual(len(vmeta["per_attempt"]), 2)
        self.assertEqual(vmeta["per_attempt"][0]["failure_category"], "pure_transport")
        self.assertEqual(json.loads((base / "review_meta.json").read_text())["attempt_count"], 2)
        payloads = [cap["--agent-run-json"] for sub, cap in c.calls
                    if sub == "finalize-child" and "--agent-run-json" in cap]
        self.assertIn("attempts=2)", json.dumps(payloads[-1]))

    def test_transport_terminal_after_a_schema_repair_records_the_transport_excerpt(self) -> None:
        """The reviewer twin of the producer's
        `test_transport_terminal_after_a_content_repair_records_the_transport_excerpt` (issue
        #508, round 2): a schema-violating verdict, then the repair turn dies of a usage limit
        with the wait flag OFF, which is terminal. `verdict_meta` must pair
        `failure_category: pure_transport` with the TRANSPORT excerpt, never the schema finding
        still held in the repair carrier."""
        c, refs = self._waiting(wc.ProcResult(0, _envelope({"verification_status": "pass"}), ""),
                                self._QUOTA, flag=False, record=True)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.leaf_returncode, 1)
        stale = _requests(c)[1]["repair_findings"]      # the schema finding the carrier holds
        self.assertTrue(stale)
        vmeta = json.loads((c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["failure_category"], "pure_transport")
        excerpt = vmeta.get("failure_excerpt") or ""
        self.assertIn("usage limit", excerpt.lower())
        self.assertNotIn(stale, excerpt)
        self.assertEqual(vmeta["attempts"], 2)

    def test_unencodable_valid_verdict_is_schema_violation_not_transport(self) -> None:
        # Codex review (defect 1): a schema-SOUND verdict whose last_fail_reason holds a lone
        # surrogate is not UTF-8 persistable. It must be caught as a schema violation (repairable,
        # routable via the verdict table) — NOT accepted and then mis-routed as a host-write /
        # transport failure. A schema-valid verdict must always reach its routing.
        bad = {"verification_status": "fail", "issue_severity": "major",
               "last_fail_reason": "\ud800", "findings": [{"summary": "x"}]}
        c, refs, oc = self._run([_envelope(bad)])  # persistently unencodable -> exhaustion
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.leaf_returncode, 0)          # routable, NOT a transport fail_closed
        base = c.repo_root / refs.review_ref
        self.assertFalse((base / "review_meta.json").exists())
        vmeta = json.loads((base / "verdict_meta.json").read_text())
        self.assertEqual(vmeta["failure_category"], "verdict_schema_violation")

    def test_verdict_meta_write_failure_on_exhaustion_recovers(self) -> None:
        # Codex review (defect 2): the exhaustion-path verdict_meta write must be guarded like the
        # accepted path — a host-write failure recovers as a fail_closed transport outcome, never
        # an uncaught exception escaping run_substep.
        class _C(_reviewer_fake()):  # type: ignore[misc]
            def _write_verdict_meta(self, *a, **k):  # type: ignore[override]
                raise OSError(28, "No space left on device")
        bad = {"verification_status": "pass"}  # persistently schema-invalid -> exhaustion
        c, refs, oc = self._run([_envelope(bad)], cls=_C)
        self.assertEqual(oc.status, "fail")
        self.assertNotEqual(oc.leaf_returncode, 0)
        self.assertEqual(oc.infra_error[0], "pure_verify_host_write_failed")

    def test_finalize_before_review_meta_write_ordering(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        repo = Path(self._tmp.name)
        refs = _verify_node(repo)
        observed: dict[str, bool] = {}

        class _C(_reviewer_fake()):  # type: ignore[misc]
            def finalize_child(self, child_arid, reply_text, agent_run_json):  # type: ignore[override]
                base = self.repo_root / refs.review_ref
                observed["meta_exists_at_finalize"] = (base / "review_meta.json").exists()
                return super().finalize_child(child_arid, reply_text, agent_run_json)

        c = _reviewer_conductor(repo, [_envelope(_verdict("pass"))], cls=_C)
        oc = _run_verify(c, refs)
        self.assertEqual(oc.status, "pass")
        # The window was closed BEFORE review_meta.json was authored.
        self.assertFalse(observed["meta_exists_at_finalize"])
        self.assertTrue((c.repo_root / refs.review_ref / "review_meta.json").exists())

    def test_host_write_failure_after_finalize_recovers(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        repo = Path(self._tmp.name)
        refs = _verify_node(repo)
        finalized: dict[str, bool] = {}

        class _C(_reviewer_fake()):  # type: ignore[misc]
            def finalize_child(self, child_arid, reply_text, agent_run_json):  # type: ignore[override]
                finalized["did"] = True
                return super().finalize_child(child_arid, reply_text, agent_run_json)

            def _write_source_review(self, refs, verdict, *, attempts):  # type: ignore[override]
                raise OSError(28, "No space left on device")

        c = _reviewer_conductor(repo, [_envelope(_verdict("pass"))], cls=_C)
        oc = _run_verify(c, refs)
        self.assertTrue(finalized.get("did"))
        self.assertEqual(oc.status, "fail")
        self.assertNotEqual(oc.leaf_returncode, 0)
        self.assertEqual(oc.infra_error[0], "pure_verify_host_write_failed")

    def test_repair_resumes_only_reviewers_own_session(self) -> None:
        # Persona separation: on the repair turn the resumed session is the reviewer's OWN prior
        # attempt arid (a "child-N" minted in this loop), never an external/producer arid.
        resumes: list = []

        class _C(_reviewer_fake()):  # type: ignore[misc]
            def spawn_leaf(self, prompt_text, child_env, entry=None, **kwargs):  # type: ignore[override]
                resumes.append(kwargs.get("resume_session_id"))
                return super().spawn_leaf(prompt_text, child_env, entry, **kwargs)
        bad = {"verification_status": "pass"}
        c, refs, oc = self._run([_envelope(bad), _envelope(_verdict("pass"))], cls=_C)
        self.assertEqual(oc.status, "pass")
        self.assertIsNone(resumes[0])                      # first turn is a cold launch
        self.assertEqual(resumes[1], "child-1")            # repair resumes the reviewer's arid
        self.assertTrue(all(r is None or str(r).startswith("child-") for r in resumes))


# ======================================================================================
# classify_failure verdict routing (M-D)
# ======================================================================================
class PureVerifyRoutingTests(unittest.TestCase):
    def _outcomes(self, status: str) -> list:
        return [wc.SubstepOutcome("v", status, [])]

    def test_schema_exhaustion_routes_to_the_review_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            c = _conductor(repo)
            c._write_verdict_meta(refs, result="fail",
                                  failure_category="verdict_schema_violation",
                                  failure_excerpt="issue_severity must be one of ...",
                                  attempts=3, per_attempt=[])
            dec = c.classify_failure(refs, "source_review", self._outcomes("fail"))
            self.assertEqual(dec.action, "retry")
            self.assertEqual(dec.target_phase, "source_review")
            self.assertEqual(dec.repair_strategy, "restart")
            self.assertEqual(dec.reason, "source_review_verdict_verdict_schema_violation")

    def test_cut_read_exhaustion_routes_to_the_review_again(self) -> None:
        """Issue #547: a codex reading lineage that read past the budget on every turn is
        routed as a schema exhaustion is, not to the severity gate's unclassified end."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            c = _conductor(repo)
            c._write_verdict_meta(refs, result="fail", failure_category=wc.WORKSHOP_CUT_READ,
                                  failure_excerpt="`cat x` printed 600,000 bytes",
                                  attempts=3, per_attempt=[])
            dec = c.classify_failure(refs, "source_review", self._outcomes("fail"))
            self.assertEqual((dec.action, dec.target_phase, dec.repair_strategy, dec.reason),
                             ("retry", "source_review", "restart",
                              "source_review_verdict_workshop_cut_read"))

    def test_valid_fail_verdict_falls_through_to_severity_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            c = _conductor(repo)
            # A valid fail verdict wrote review_meta (minor) + a category-less verdict_meta.
            c._write_source_review(refs, _verdict("fail", severity="minor",
                                                       reason="flux sign"), attempts=1)
            c._write_verdict_meta(refs, result="pass", failure_category=None,
                                  failure_excerpt=None, attempts=1, per_attempt=[])
            # The rejected source is not revoked (issue #816 W-4a): the review's own record
            # carries the finding, which Generate's turn reads (`_repair_demand`).
            source = json.loads((repo / refs.source_dir() / "source_meta.json").read_text())
            self.assertNotEqual(source["verification_status"], "revoked")
            review = json.loads((repo / refs.review_ref / "review_meta.json").read_text())
            self.assertIn("flux sign", review["last_fail_reason"])
            dec = c.classify_failure(refs, "source_review", self._outcomes("fail"))
            # Fell through to the verify-severity gate (NOT a verdict route).
            self.assertFalse((dec.reason or "").startswith("source_review_verdict_"))
            self.assertEqual(dec.reason, "verify_minor")
            self.assertEqual((dec.action, dec.target_phase, dec.repair_strategy),
                             ("retry", "generate", "reuse"))

    def test_a_failed_review_that_recorded_no_severity_escalates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            dec = _conductor(repo).classify_failure(refs, "source_review",
                                                    self._outcomes("fail"))
            self.assertEqual((dec.action, dec.reason),
                             ("escalate", "source_review_fail_unclassified"))


# ======================================================================================
# Routing-category drift guard + cold-fallback surrogate safety (parallel_review)
# ======================================================================================
class PureVerifyRoutingDriftTests(unittest.TestCase):
    def test_routing_categories_match_pure_leaf_constants(self) -> None:
        # parallel_review (glm): the routing table must key on the SAME category strings the loop
        # assigns, or a constant rename would silently mis-route. Pin the identity. (The pure
        # reply extractor's two categories, `leaf_contract.RESPONSE_*`, went with it in issue #534
        # PR-J4-b; the reviewer loop assigns the two below.)
        self.assertIn(wc.SOURCE_REVIEW_VERDICT_SCHEMA_VIOLATION, wc.SOURCE_REVIEW_VERDICT_FAILURE_ROUTING)
        self.assertEqual(wc.SOURCE_REVIEW_VERDICT_FAILURE_ROUTING[wc.WORKSHOP_CUT_READ],
                         ("source_review", "restart"))
        # Not repairable and not routed: an unreadable rollout ends fail_closed by its rc.
        self.assertNotIn(wc.WORKSHOP_ROLLOUT_UNREADABLE, wc.SOURCE_REVIEW_VERDICT_FAILURE_ROUTING)
        self.assertNotIn(wc.WORKSHOP_ROLLOUT_UNREADABLE, wc.TEST_CONTRACT_VERDICT_FAILURE_ROUTING)


class PureVerifyColdFallbackSurrogateTests(unittest.TestCase):
    def test_cold_fallback_repair_with_surrogate_does_not_crash(self) -> None:
        # parallel_review (glm §5.3): a verdict carrying an unpaired surrogate goes to the
        # verdict_schema_violation repair path; on a COLD fallback (session not resumable) the
        # repair request that record_launch writes as UTF-8 carries what the violation says of
        # it (the pure loop also echoed the verdict itself as `prior_document`; a workshop
        # lineage carries it as a file in the new tree). It must be normalized so the write
        # does not raise UnicodeEncodeError mid-repair.
        class _C(_reviewer_fake()):  # type: ignore[misc]
            resumable = False  # force the cold-fallback repair branch on every turn

            def record_launch(self, child_arid, request, entry=None, **kwargs):  # type: ignore[override]
                # Emulate the real record_launch's UTF-8 prompt persistence to surface any
                # non-encodable request field as the real path would.
                json.dumps(request, ensure_ascii=False).encode("utf-8")
                return super().record_launch(child_arid, request, entry, **kwargs)
        bad = {"verification_status": "fail", "issue_severity": "major",
               "last_fail_reason": "\ud800", "findings": [{"summary": "x"}]}
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            c = _reviewer_conductor(repo, [_envelope(bad)], cls=_C)
            oc = _run_verify(c, refs)  # must not raise
            self.assertEqual(oc.status, "fail")

    def test_surrogate_in_findings_does_not_crash_repair_or_meta(self) -> None:
        # parallel_review round 2 (kimi §2.A): `last_excerpt` (findings) flows into both the repair
        # turn's `repair_findings` and verdict_meta's failure_excerpt, both persisted as UTF-8. Even
        # if a violation message ever carried a lone surrogate, capture-time normalization must keep
        # every downstream write from raising. Force it by making the validator emit one.
        from unittest import mock
        import tools.leaf_contract as pl

        class _C(_reviewer_fake()):  # type: ignore[misc]
            def record_launch(self, child_arid, request, entry=None, **kwargs):  # type: ignore[override]
                json.dumps(request, ensure_ascii=False).encode("utf-8")  # emulate prompt persist
                return super().record_launch(child_arid, request, entry, **kwargs)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            # schema-invalid -> repair
            c = _reviewer_conductor(repo, [_envelope({"verification_status": "pass"})], cls=_C)
            with mock.patch.object(pl, "verify_verdict_violations",
                                   return_value=["bad field value \ud800 here"]):
                oc = _run_verify(c, refs)  # must not raise
            self.assertEqual(oc.status, "fail")
            # verdict_meta persisted cleanly (excerpt normalized), and its write did not fail_close.
            vmeta = json.loads((c.repo_root / refs.review_ref / "verdict_meta.json").read_text())
            self.assertEqual(vmeta["failure_category"], "verdict_schema_violation")
            self.assertEqual(oc.leaf_returncode, 0)   # NOT a host-write fail_close


# ======================================================================================
# build_launch_request pure verify variant
# ======================================================================================
class PureVerifyLaunchRequestTests(unittest.TestCase):
    def test_pure_verify_request_shape(self) -> None:
        """The verify request `build_launch_request` builds for a reviewer leaf: a workshop
        request (issue #534 PR-J4-b) stamped with the one prompt contract version, no leaf
        write set, no skill, the context present."""
        with tempfile.TemporaryDirectory() as tmp:
            refs = _verify_node(Path(tmp))
            kwargs = dict(
                step="source_review", substep="verify", orchestration_id="o",
                orchestration_agent_run_id="orch", child_agent_run_id="c",
                agent_model="opus", workflow_mode="dev",
                runner_host_authored=True,
                pure_leaf=True,
                pure_context={"controlled_spec_document": "cs", "tests_document": "t",
                              "ir_document": "ir", "bundle_document": "b"})
            req = wc.build_launch_request(refs, workshop_lineage_id="c",
                                          workshop_provider="claude_cli", **kwargs)
            self.assertEqual(req["leaf_mode"], "workshop")
            self.assertEqual(req["substep"], "verify")
            self.assertEqual(req["prompt_contract_version"], LEAF_PROMPT_CONTRACT_VERSION)
            self.assertNotIn("workshop_prompt_contract_version", req)
            self.assertEqual(req["allowed_output_paths"], [])
            self.assertEqual(req["skill_name"], "")
            self.assertIn("pure_context", req)


# ======================================================================================
# verify output-contract paragraph (read by the cold repair)
# ======================================================================================
class PureVerifyOutputContractTests(unittest.TestCase):
    # Issue #391: a failing verdict lists every defect, one entry each, and its severity is the
    # value that comes first in the order `major`, `critical`, `minor`. The rule is in the
    # output-contract paragraph, which a cold repair re-states with the rest of the launch
    # body, so it is read from the composed template, not from the template file. Each sentence is pinned WHOLE: a key-phrase
    # probe let a weakened ("… you choose to report"), negated or reversed rule stay green
    # (round 1), and only the drift and allowlist hashes, which every legitimate edit re-pins,
    # noticed. Rewording a sentence therefore means rewording it here too.
    _EVERY_DEFECT_PHRASES = (
        ("A `fail` lists EVERY defect your review found, whether its subject is the artifact "
         "under review or an input, one `findings` entry per defect — not the first one met, and "
         "not several folded into one entry: the "
         "host hands the producer the whole list at once, and a defect this verdict leaves out "
         "is found only by a later verdict, at the cost of one more attempt from a finite "
         "budget."),
        ("`last_fail_reason` states the corrections as a whole; it does not repeat the first "
         "finding."),
        ("When the findings earn different values under the severity rubric, `issue_severity` "
         "is the one that comes first in the order `major`, `critical`, `minor`: a `major` names "
         "an input that no re-run of the producer repairs, which stays true whatever else the "
         "verdict carries, and a `critical` calls for a cold re-run of the producer, which "
         "discards the artifact under review that every `minor` is about."),
    )
    _VERIFY_REQUESTS = (
        {"step": "source_review", "substep": "verify"},
        {"step": "source_review", "substep": "verify", "pure_shape": "harness"},
        {"step": "test_contract", "substep": "verify"},
    )

    def _lifted_verify_paragraphs(self) -> list[str]:
        import tools.orchestration_runtime as ort
        texts = []
        for extra in self._VERIFY_REQUESTS:
            req = {"leaf_mode": "workshop", "workshop_provider": "claude_cli",
                   "pure_language": "fortran", "pure_parallel": "openmp",
                   "prompt_contract_version": LEAF_PROMPT_CONTRACT_VERSION, **extra}
            # The `Output contract` paragraph of each verify launch template, read where the
            # cold repair reads it: the composed template itself (issue #510).
            texts.append(next(b.strip() for b in ort._leaf_launch_template(req).split("\n\n")
                              if b.lstrip().startswith("Output contract")))
        return texts

    def _missing_every_defect_phrases(self, text: str) -> list[str]:
        return [p for p in self._EVERY_DEFECT_PHRASES if p not in text]

    def test_every_verify_template_asks_a_fail_to_list_every_defect(self) -> None:
        for extra, text in zip(self._VERIFY_REQUESTS, self._lifted_verify_paragraphs()):
            with self.subTest(request=extra):
                self.assertTrue(text.startswith("Output contract (verify verdict)"))
                self.assertEqual(self._missing_every_defect_phrases(text), [])
                # The insertion did not split the paragraph: its closing clause is still lifted.
                self.assertIn("more than one document", text)

    def test_the_three_verify_output_contracts_are_one_text(self) -> None:
        """One text, but for what the default source reviewer adds (issue #816 W-3): the
        `tested_findings` key and the four fields of a finding in the key list (the paragraph
        on a finding's test follows the contract); the rest is the others' text."""
        contract, harness, compile_ = self._lifted_verify_paragraphs()
        self.assertTrue(compile_)
        self.assertEqual(harness, compile_)
        head = "`last_fail_reason` (a non-empty string when failing, JSON null when passing), "
        tail = "Joint invariants:"
        self.assertEqual(contract[:contract.index(head) + len(head)],
                         compile_[:compile_.index(head) + len(head)])
        self.assertEqual(contract[contract.index(tail):], compile_[compile_.index(tail):])

    def test_a_cold_verify_repair_carries_the_rule_and_a_warm_one_does_not(self) -> None:
        """The composed template is the source; the cold repair TURN is the delivery. A round-2 review
        mutation that dropped the output contract from the cold repair of the verdict pairs
        alone left every suite green, so the rendered repair prompt is read here for each
        verify request."""
        import tools.orchestration_runtime as ort
        for extra in self._VERIFY_REQUESTS:
            req = {"leaf_mode": "workshop", "workshop_provider": "claude_cli",
                   "pure_language": "fortran", "pure_parallel": "openmp",
                   "prompt_contract_version": LEAF_PROMPT_CONTRACT_VERSION,
                   "repair_findings": "verdict JSON did not parse", **extra}
            with self.subTest(request=extra):
                cold = ort._render_leaf_repair_prompt(req)
                for phrase in self._EVERY_DEFECT_PHRASES:
                    self.assertEqual(cold.count(phrase), 1, phrase)
                warm = ort._render_leaf_repair_prompt({**req, "warm_resume": True})
                # Self-test: the warm render is a real repair prompt, so its lacking the rule
                # is the warm/cold split and not an empty render.
                self.assertIn("verdict JSON did not parse", warm)
                self.assertEqual(self._missing_every_defect_phrases(warm),
                                 list(self._EVERY_DEFECT_PHRASES))

    def test_the_phrase_probe_fails_when_the_rule_is_removed(self) -> None:
        """Self-test: with the #391 sentences cut out of the lifted paragraph, the probe above
        reports every phrase missing, so a deleted rule is red rather than vacuously green."""
        text = self._lifted_verify_paragraphs()[0]
        start = text.index("A `fail` lists EVERY defect")
        end = text.index("Use the exact lowercase enum literals.")
        self.assertEqual(self._missing_every_defect_phrases(text[:start] + text[end:]),
                         list(self._EVERY_DEFECT_PHRASES))


# ======================================================================================
# Full pure generate phase through the real step_result validator (subagent review round 1)
# ======================================================================================
class PureStepResultValidationTests(unittest.TestCase):
    """A passing generate phase whose leaf was PURE must clear
    `_validate_step_result_payload` — the records a pure leaf wrote before issue #534 PR-J4-b
    retired it are still read (a record reader keeps reading old rows).

    The pure producer finalized with output_refs==[] (the host authors model/source_meta after
    the child window closes). Without the
    host-rendered carve-out the per-step-result validator raises — `substep must publish
    non-empty output_refs` and `required_outputs must be satisfied by substep output_refs` — so
    such a node could never certify. This exercises the real validator end-to-end (the unit
    loops stub the runtime, so they miss this)."""

    def _setup(self, tmp: str):
        import tools.orchestration_runtime as ort
        repo = Path(tmp)
        refs = _verify_node(repo)
        oid = "o"
        orch = repo / "workspace" / "orchestrations" / oid
        (orch / "launches").mkdir(parents=True, exist_ok=True)
        gen_arid = "gen-pure-1"
        # agent_runs.jsonl: the leaf pure, pass, empty output_refs.
        rows = [
            {"agent_run_id": gen_arid, "agent_role": "substep", "node_key": _NODE,
             "step": "generate", "substep": "generate", "status": "pass", "output_refs": []},
        ]
        (orch / "agent_runs.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        (orch / "launches" / f"{gen_arid}.request.json").write_text(
            json.dumps({"leaf_mode": "pure", "step": "generate", "substep": "generate"}),
            encoding="utf-8")
        # Host-authored deliverables on disk (what the pure producer + verify write).
        required = wc.phase_required_outputs(refs, "generate", bundle_facts=_FORTRAN_BUNDLE_FACTS)
        for ref in required:
            p = repo / ref
            p.parent.mkdir(parents=True, exist_ok=True)
            if ref.endswith("source_meta.json"):
                p.write_text(json.dumps({
                    "source_id": refs.source_id, "node_key": _NODE, "attempt_count": 1,
                    "verification_status": "pass", "issue_severity": "none",
                    "last_fail_reason": None, "debug_mode": True, "context_isolated": True,
                }), encoding="utf-8")
            else:
                p.write_text("module m\nend module\n", encoding="utf-8")
        payload = {
            "status": "pass", "validation_stage": "post_generate",
            "substep_agent_run_ids": [gen_arid], "failed_substeps": [],
            "retry_decisions": None, "required_outputs": required,
        }
        return ort, repo, oid, refs, payload, required

    def test_passing_pure_generate_step_result_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ort, repo, oid, refs, payload, _ = self._setup(tmp)
            # Must NOT raise — the pure carve-out vouches host-authored deliverables by existence.
            ort._validate_step_result_payload(
                repo, oid, node_key=_NODE, step="generate", agent_run_id="orch", payload=payload)

    def test_missing_host_authored_deliverable_still_fails(self) -> None:
        # Anti-mock-green: the carve-out vouches by ON-DISK existence, so a declared-but-unauthored
        # deliverable must still fail (not be waved through).
        with tempfile.TemporaryDirectory() as tmp:
            ort, repo, oid, refs, payload, required = self._setup(tmp)
            model_ref = next(r for r in required if r.endswith("_model.f90"))
            (repo / model_ref).unlink()
            with self.assertRaises(ValueError):
                ort._validate_step_result_payload(
                    repo, oid, node_key=_NODE, step="generate", agent_run_id="orch", payload=payload)


class WorkshopStepResultValidationTests(PureStepResultValidationTests):
    """The same phase with a workshop leaf (issue #534; every leaf since PR-J4-b):
    its terminal row also carries output_refs == [], and the step-result validator vouches the
    host-written deliverables by existence exactly as it did for the pure leaf's."""

    def _setup(self, tmp: str):
        ort, repo, oid, refs, payload, required = super()._setup(tmp)
        path = repo / "workspace" / "orchestrations" / oid / "launches" / "gen-pure-1.request.json"
        path.write_text(json.dumps({"leaf_mode": "workshop", "step": "generate",
                                    "substep": "generate"}), encoding="utf-8")
        return ort, repo, oid, refs, payload, required


class PureVerifyTransientWallClockBudgetScopeTest(unittest.TestCase):
    """The reviewer loop's copy of the transient wall-clock budget.

    The rule has two implementations (the producer loop's and the reviewer loop's), and this
    repository's own history says a rule with two
    implementations drifts at the untested one: the producer loop's copy was pinned first and the
    reviewer's was not, so the budget could be removed here outright — or the accumulator hoisted
    back above the transport branch, which is the exact defect the producer side was fixed for —
    with the whole suite still green."""

    @staticmethod
    def _clocked() -> type:
        """The reviewer fake whose every launch advances the fixture's monotonic clock by its
        scripted duration (`seconds`, the last repeating)."""
        class _C(_reviewer_fake()):  # type: ignore[misc]
            def spawn_leaf(self, prompt_text, child_env, entry=None, **kwargs):  # type: ignore[override]
                index = len(self.__dict__.get("spawns", []))
                self.clock[0] += self.seconds[min(index, len(self.seconds) - 1)]
                return super().spawn_leaf(prompt_text, child_env, entry, **kwargs)
        return _C

    def _run(self, procs: list, seconds: "list[float]", **kw):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        repo = Path(self._tmp.name)
        refs = _verify_node(repo)
        c = _reviewer_conductor(repo, procs, cls=self._clocked(), **kw)
        c.seconds = seconds
        c.clock = [1_752_200_000.0]
        events: list = []
        c.emit = lambda event, **f: events.append({"event": event, **f})  # type: ignore
        # Only `monotonic` is driven by the fixture: the budget measures a DURATION, and a
        # fixture that moved both clocks together could not tell the two readings apart — which
        # is how the producer-side pin missed that the pure loops were reading a wall clock.
        with mock.patch.object(wc.time, "monotonic", lambda: c.clock[0]):
            oc = _run_verify(c, refs)
        return c, oc, events

    _FLAKE = wc.ProcResult(1, "", "API Error: Connection closed mid-response.")

    def test_a_usage_limit_wait_does_not_regrant_the_transient_count_budget(self) -> None:
        """The transient COUNT budget (`MAX_LEAF_TRANSIENT_RETRIES`) survives a wait unchanged,
        as the wall-clock one does (the reviewer twin of the producer's row): two flakes spend
        it, a quota is waited, and a THIRD flake is terminal — a wait that reset
        `transient_retries` would grant it a retry and hide a persistent fault behind up to
        three extra launches per wait. Reviewer loop, real."""
        c, oc, events = self._run(
            [self._FLAKE, self._FLAKE, wc.ProcResult(1, "", "Claude AI usage limit reached"),
             self._FLAKE, wc.ProcResult(0, _envelope(_verdict("pass")), "")],
            [2.0], wait_usage_reset=True)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.infra_error[0], "llm_transport_flake")
        self.assertEqual(_spawned(c), 4)                       # flake, flake, quota, flake — done
        self.assertEqual(c.slept, [2.0, 10.0, wc.USAGE_LIMIT_WAIT_SCHEDULE_SECONDS[0]])
        self.assertEqual([e["event"] for e in events].count("leaf_transient_retry"), 2)

    def test_a_transient_attempt_that_burned_the_clock_is_refused(self) -> None:
        """The incident's own shape on the reviewer leaf: one 613 s death, no second launch."""
        c, oc, events = self._run(
            [self._FLAKE, wc.ProcResult(0, _envelope(_verdict("pass")), "")], [613.0])
        self.assertEqual(oc.status, "fail")
        self.assertEqual(_spawned(c), 1)
        declined = [e for e in events if e["event"] == "leaf_transient_retry_declined"]
        self.assertEqual(len(declined), 1)
        self.assertEqual(declined[0]["reason"], "wall_clock_budget")

    def test_the_budget_accumulates_across_transient_attempts(self) -> None:
        """The reviewer loop's copy of the ARITHMETIC, as distinct from the placement. Two 350 s
        deaths: neither crosses the budget alone, together they do."""
        c, oc, events = self._run(
            [self._FLAKE, self._FLAKE, wc.ProcResult(0, _envelope(_verdict("pass")), "")],
            [350.0, 350.0, 5.0])
        self.assertEqual(oc.status, "fail")
        self.assertEqual(_spawned(c), 2)
        declined = [e for e in events if e["event"] == "leaf_transient_retry_declined"]
        self.assertEqual(len(declined), 1)
        self.assertAlmostEqual(declined[0]["spent_seconds"], 350.0)

    def test_a_cheap_transient_failure_is_still_retried(self) -> None:
        """The control: the budget must not touch the flake the count budget exists for."""
        c, oc, events = self._run(
            [self._FLAKE, wc.ProcResult(0, _envelope(_verdict("pass")), "")], [2.0, 3.0])
        self.assertEqual(oc.status, "pass")
        self.assertEqual(_spawned(c), 2)
        self.assertEqual([e["event"] for e in events].count("leaf_transient_retry"), 1)

    def test_a_slow_verdict_repair_turn_does_not_spend_the_transient_budget(self) -> None:
        """A reviewer whose verdict fails schema validation after 700 s is repaired, not
        retried — and the two-second network flake that follows must still get its retry."""
        c, oc, events = self._run(
            [wc.ProcResult(0, _envelope('{"verdict_schema_version": "9.9.9"}'), ""),
             self._FLAKE,
             wc.ProcResult(0, _envelope(_verdict("pass")), "")],
            [700.0, 2.0, 5.0])
        self.assertEqual(oc.status, "pass")
        self.assertEqual([e["event"] for e in events].count("leaf_transient_retry"), 1)
        self.assertEqual(
            [e["event"] for e in events].count("leaf_transient_retry_declined"), 0)


# ======================================================================================
# The `harness` bundle shape's reviewer (issue #169) — driven through the loop
# ======================================================================================
class PureHarnessVerifyWiringTests(unittest.TestCase):
    """The reviewer half of the second shape, driven through the reviewer loop and
    `run_substep` rather than by calling `_leaf_reviewer_spec` directly.

    Choosing the spec and WIRING the choice into the two call sites are different things: a
    round-0 mutation sweep reported both call sites as unpinned while the spec's own rows were
    green, which is exactly the "the predicate has a test, the call site does not" shape.
    """

    def setUp(self) -> None:
        from tools.tests.test_leaf_producer import (
            _write_harness_node, _harness_bundle, _HARNESS_SPEC_ID)
        self._harness_bundle = _harness_bundle
        self._spec_id = _HARNESS_SPEC_ID
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        # The context's two framework documents (the runner-output contract, phase_02) are read
        # under FRAMEWORK_ROOT (issue #705); a scratch copy, so a row can remove one.
        self.fw = scratch_framework_root(self)
        self.refs = _write_harness_node(self.repo)
        src = self.repo / self.refs.source_dir()
        src.mkdir(parents=True, exist_ok=True)
        (src / "codegen_bundle.json").write_text(
            json.dumps(_harness_bundle()), encoding="utf-8")
        self.c = _reviewer_conductor(self.repo, [_envelope(_verdict("pass"))])

    def _last_request(self) -> dict:
        return [cap["--request-json"] for sub, cap in self.c.calls
                if sub == "record-launch"][-1]

    def test_every_repository_document_of_this_context_fails_CLOSED(self) -> None:
        """One row per document the harness reviewer's context reads — repository document or
        node artifact — each REMOVING that document and requiring the failure to name it.

        A round-3 census found the severity rubric's two raises here vacuous while the same
        mutation on the m3c twin was killed — a fail-closed guard copied into the new shape with
        its witness left behind on the old one, and the mutation direction is fail-OPEN (the
        reviewer would judge with an empty rubric and choose `issue_severity` by how heavy the
        defect looks, which is what terminalized a run before issue #143).

        The unsliceable case is driven for the rubric too, because a document present but
        re-organized is the failure the slicer exists for and reads nothing like a missing file.
        Set identity against the context builder's own output is asserted last, so a document
        added later is either given a row or shows up here.

        The two repository documents fail with the read's own `OSError`, which names the file
        (their `pure_*` labels went in issue #643); the caller turns either form into the same
        `pure_context_assembly_failed` outcome."""
        cases = {
            "docs/workflow/RUNNER_OUTPUT_CONTRACT.md": "RUNNER_OUTPUT_CONTRACT.md",
            "docs/workflow/phases/phase_02_source_review.md": "phase_02_source_review.md",
            # The node artifacts raise too since issue #467 (they degraded to "" before).
            f"{self.refs.spec_path}/controlled_spec.md": "pure_controlled_spec_document_missing",
            f"{self.refs.spec_path}/tests.md": "pure_tests_document_missing",
            f"{self.refs.ir_ref}/spec.ir.yaml": "pure_ir_document_missing",
            f"{self.refs.source_dir()}/codegen_bundle.json": "pure_bundle_document_missing",
        }
        for rel, reason in cases.items():
            with self.subTest(document=rel):
                target = (self.fw if rel in FRAMEWORK_DOCUMENTS else self.repo) / rel
                body = target.read_text(encoding="utf-8")
                target.unlink()
                try:
                    with self.assertRaises((RuntimeError, OSError)) as caught:
                        self.c._build_leaf_harness_verify_context(self.refs)
                    self.assertIn(reason, str(caught.exception))
                finally:
                    target.write_text(body, encoding="utf-8")
        # ...and a rubric whose anchors moved is a DIFFERENT failure (the slicer's), not a
        # blank slot.
        phase_doc = self.fw / _PHASE_02
        body = phase_doc.read_text(encoding="utf-8")
        phase_doc.write_text(body.replace("#### Severity of a finding", "#### Grading"),
                             encoding="utf-8")
        try:
            with self.assertRaises(ValueError) as caught:
                self.c._build_leaf_harness_verify_context(self.refs)
            self.assertIn("phase_02_source_review.md has no '#### Severity of a finding'",
                          str(caught.exception))
        finally:
            phase_doc.write_text(body, encoding="utf-8")
        # The rows above cover every document of the context; none degrades to "" (issue #467).
        # Set identity against the builder's own output, so a document added later is either
        # given a row above or shows up here. (An earlier form subtracted the reason STRINGS
        # from a set of context KEYS — a no-op term a round-4 reviewer spotted; the sets are
        # named explicitly now.)
        ctx = self.c._build_leaf_harness_verify_context(self.refs)
        raising = {"runner_output_contract_document", "severity_rubric_document",
                   "controlled_spec_document", "tests_document", "ir_document",
                   "bundle_document"}
        # Host data, read off the run's own loaded profile (issue #284): nothing to be missing.
        host = {"target_profile"}
        self.assertEqual(set(ctx), raising | host)
        self.assertEqual(json.loads(ctx["target_profile"]), self.c.target.doc)
        self.assertEqual(len(cases), len(raising))

    def test_the_harness_reviewer_still_holds_the_ir(self) -> None:
        """Issue #724 PR-3 (decision O5 (a)): only the MODEL reviewer became spec-relative. The
        harness reviewer keeps the IR — in its context, in its required keys and as the seed
        `spec.ir.yaml` of its tree — because its checklist is the runner-output contract over
        the IR's published surface; the model reviewer's table carries no IR at all."""
        ctx = self.c._build_leaf_harness_verify_context(self.refs)
        self.assertIn("ir_document", ctx)
        self.assertIn("ir_document",
                      wc_ort.PURE_CONTEXT_REQUIRED_KEYS_BY_SHAPE[("source_review", "verify", "harness")])
        seeds = wc.Conductor._WORKSHOP_REVIEWER_DOCUMENT_SEEDS
        self.assertEqual(seeds[("source_review", "verify", "harness")]["ir_document"], "spec.ir.yaml")
        # The model reviewer is seeded a summary of the IR (issue #816 stage D), as what a test
        # it attaches to a finding is added to.
        self.assertEqual(seeds[("source_review", "verify", "")]["ir_document"],
                         "test_contract_summary.yaml")
        self.assertIn("ir_document", wc_ort.PURE_CONTEXT_REQUIRED_KEYS[("source_review", "verify")])

    def test_a_missing_node_artifact_is_a_recorded_fail_closed_outcome(self) -> None:
        """Issue #467, driven through the production loop for this shape too: the bundle under
        review gone, a recorded `pure_context_assembly_failed`, no `record-launch`."""
        (self.repo / self.refs.source_dir() / "codegen_bundle.json").unlink()
        oc = _run_verify(self.c, self.refs)
        self.assertEqual(oc.status, "fail")
        self.assertEqual(oc.infra_error[0], "pure_context_assembly_failed")
        self.assertIn("pure_bundle_document_missing", oc.infra_error[1])
        self.assertEqual(_spawned(self.c), 0)
        self.assertEqual([sub for sub, _ in getattr(self.c, "calls", [])
                          if sub == "record-launch"], [])

    def test_the_reviewer_loop_wires_the_harness_shape_through(self) -> None:
        """The harness shape's CONTEXT reaches the reviewer's request. Driven through
        `run_substep`, the one call site left since the `_run_pure_verify_substep` seam went in
        issue #534 PR-J4-b."""
        oc = self.c.run_substep(self.refs, "source_review", "verify")
        self.assertEqual(oc.status, "pass", getattr(oc, "failure_excerpt", None))
        request = self._last_request()
        self.assertEqual(request["pure_shape"], "harness")
        self.assertEqual(
            sorted(request["pure_context"]),
            sorted(wc_ort.PURE_CONTEXT_REQUIRED_KEYS_BY_SHAPE[
                ("source_review", "verify", "harness")]))
        # ...and the runner-output contract really is carried, which the m3c reviewer's is not.
        self.assertIn("runner_output_contract_document", request["pure_context"])

    def test_run_substep_dispatches_the_reviewer_with_the_shape(self) -> None:
        """`run_substep`'s reviewer dispatch resolves the shape itself."""
        oc = self.c.run_substep(self.refs, "source_review", "verify")
        self.assertEqual(oc.status, "pass", getattr(oc, "failure_excerpt", None))
        self.assertEqual(self._last_request()["pure_shape"], "harness")

    def test_run_substep_dispatches_the_producer_with_the_shape(self) -> None:
        from tools.tests.test_leaf_producer import _harness_bundle, _workshop_conductor
        producer = _workshop_conductor(self.repo)
        producer.envelopes = [_envelope(_harness_bundle())]
        oc = producer.run_substep(self.refs, "generate", "generate")
        self.assertEqual(oc.status, "pass", getattr(oc, "failure_excerpt", None))
        request = _requests(producer)[-1]
        self.assertEqual(request["pure_shape"], "harness")
        self.assertIn("runner_output_contract_document", request["pure_context"])

    def test_walltime_scope_is_stated_once_in_the_inlined_contract(self) -> None:
        """Issue #365: two verifiers given byte-identical prompts demanded opposite perf-write
        orders, because the inlined contract said `walltime_sec` was "the whole execution" while
        the IR wrote perf before the self-test re-parsed it. The contract's §2 now says the one
        write and the interval once; this row keeps the removed phrasings out of the inlined
        contract and the two harness templates, and out of `docs/PERFORMANCE_DIAGNOSTICS.md`,
        which cites §2 (the harness `controlled_spec.md` order sentences are not read here). It
        is a literal guard on
        the removed phrasings, not a reader of meaning: a rephrased reversal in the contract or
        a template is caught by the drift pin's digest and reaches a leaf only through a
        deliberate version bump, while a `controlled_spec.md` edit moves only that node's
        derivation key, which no test reads for meaning."""
        ctx = self.c._build_leaf_harness_verify_context(self.refs)
        contract = ctx["runner_output_contract_document"]
        self.assertIn("final before `write_perf`", contract)
        self.assertNotIn("whole execution", contract)
        self.assertNotIn("per single case execution", contract)
        real_root = Path(wc.__file__).resolve().parents[1]
        perf_doc = (real_root / "docs" / "PERFORMANCE_DIAGNOSTICS.md").read_text(encoding="utf-8")
        self.assertNotIn("whole execution", perf_doc)
        self.assertNotIn("per single case execution", perf_doc)
        self.assertIn("RUNNER_OUTPUT_CONTRACT.md` §2", perf_doc)
        for name in ("workshop_generate_generate_harness.txt",
                     "workshop_source_review_verify_harness.txt"):
            with self.subTest(template=name):
                text = (real_root / "tools" / "prompt_templates" / name).read_text(
                    encoding="utf-8")
                self.assertNotIn("whole execution", text)
                sentences = [s for s in re.split(r"(?<=\.)\s", text)
                             if "The performance document" in s]
                self.assertTrue(sentences, name)
                for s in sentences:
                    self.assertNotIn("per case", s)
                    self.assertIn("once per run", s)

    def test_the_m3c_node_still_carries_no_shape_through_the_same_sites(self) -> None:
        """The negative half: `pure_shape` is ABSENT on the default shape, so a mutation that
        stamped one unconditionally is red here rather than green on the harness rows above."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            c = _reviewer_conductor(repo, [_envelope(_verdict("pass"))])
            c.run_substep(refs, "source_review", "verify")
            request = [cap["--request-json"] for sub, cap in c.calls
                       if sub == "record-launch"][-1]
        self.assertNotIn("pure_shape", request)
        self.assertEqual(sorted(request["pure_context"]),
                         sorted(wc_ort.PURE_CONTEXT_REQUIRED_KEYS[("source_review", "verify")]))
        self.assertNotIn("runner_output_contract_document", request["pure_context"])


if __name__ == "__main__":
    unittest.main()


class TestedFindingContractTests(unittest.TestCase):
    """The default source reviewer's `tested_findings` (issue #816 W-3, decisions 1 and 2), the
    test reviewer's `decisions.json` (decision 5), and the host's merge of an admitted test."""

    _FINDING: ClassVar[dict] = {"summary": "s", "clause": "§3", "input_condition": "f != 0",
                "affected_output": "S", "predicted_observation": "S_3 = +f hu",
                "test": {"test": {"test_id": "review_t_pass"},
                         "predicates": [{"test_id": "review_t_pass"}]}}

    def _verdict(self, **extra: object) -> dict:
        return {"verification_status": "pass", "issue_severity": "none",
                "last_fail_reason": None, "findings": [], **extra}

    def test_a_pass_may_carry_tested_findings_and_a_plain_verdict_is_unchanged(self) -> None:
        from tools.leaf_contract import (
            source_review_verdict_violations,
            verify_verdict_violations,
        )
        self.assertEqual(source_review_verdict_violations(self._verdict()),
                         verify_verdict_violations(self._verdict()))
        self.assertEqual(source_review_verdict_violations(
            self._verdict(tested_findings=[self._FINDING])), [])
        # The judging reviewers' own contract still refuses the key.
        self.assertTrue(verify_verdict_violations(self._verdict(tested_findings=[])))

    def test_an_open_finding_s_identity_fields_are_strings(self) -> None:
        """Review round 2: the host matches findings across revision turns on these three; a
        list there raised in `_carry_forward` (`conductor_error`) instead of going back to the
        reviewer as a schema repair."""
        from tools.leaf_contract import source_review_verdict_violations
        for key in ("clause", "input_condition", "affected_output"):
            with self.subTest(key=key):
                bad = {"summary": "s", key: ["f != 0"]}
                self.assertEqual(source_review_verdict_violations(self._verdict(
                    verification_status="fail", issue_severity="minor",
                    last_fail_reason="r", findings=[bad])),
                    [f"findings[0].{key} must be a string"])
                # Null is absent (review round 4), as for `predicted_observation`.
                self.assertEqual(source_review_verdict_violations(self._verdict(
                    verification_status="fail", issue_severity="minor",
                    last_fail_reason="r", findings=[{"summary": "s", key: None}])), [])

    def test_a_tested_finding_names_its_four_fields_and_a_closed_test(self) -> None:
        from tools.leaf_contract import FINDING_FIELDS, source_review_verdict_violations
        for key in ("summary", *FINDING_FIELDS):
            with self.subTest(key=key):
                bad = {**self._FINDING, key: " "}
                self.assertEqual(source_review_verdict_violations(
                    self._verdict(tested_findings=[bad])),
                    [f"tested_findings[0].{key} must be a non-empty string"])
        for test, message in (
                ({**self._FINDING["test"], "extra": 1}, "unknown key 'extra'"),
                ({"test": {}, "predicates": []}, "predicates must be a non-empty array"),
                ({**self._FINDING["test"], "case": []}, "test.case must be an object"),
                ({"predicates": [{}]}, "test.test must be an object")):
            with self.subTest(message=message):
                (found,) = source_review_verdict_violations(
                    self._verdict(tested_findings=[{**self._FINDING, "test": test}]))
                self.assertIn(message, found)

    def test_the_decisions_document_decides_every_proposal_once(self) -> None:
        from tools.leaf_contract import confirm_decisions_violations as check
        ok = {"finding": 1, "decision": "accept", "reason": "r"}
        self.assertEqual(check({"decisions": [ok, {**ok, "finding": 2}]}, [1, 2]), [])
        self.assertEqual(check({"decisions": [ok]}, [1, 2]),
                         ["no decision for proposed test(s) [2]"])
        self.assertEqual(check({"decisions": [ok, ok]}, [1]),
                         ["more than one decision for proposed test(s) [1]"])
        self.assertTrue(check({"decisions": [{**ok, "decision": "maybe"}]}, [1]))
        self.assertTrue(check({"decisions": [{**ok, "reason": ""}]}, [1]))
        self.assertTrue(check({"decisions": [{**ok, "finding": True}]}, [1]))
        self.assertTrue(check({"decisions": [ok], "note": "x"}, [1]))
        # Review round 2: a decision on a number the reviewer was not shown is a schema
        # violation, repaired by the reviewer; without the clause `_confirm_review_tests` would
        # look the number up and raise (`fail_closed`).
        self.assertEqual(check({"decisions": [ok, {**ok, "finding": 2}, {**ok, "finding": 3}]},
                               [1, 2]),
                         ["decisions[2].finding must be one of [1, 2]"])

    def test_a_failing_review_folds_its_tested_findings_into_the_repair_text(self) -> None:
        from tools.leaf_contract import verify_repair_text
        verdict = {"verification_status": "fail", "issue_severity": "minor",
                   "last_fail_reason": "why", "findings": [{"summary": "open"}],
                   "tested_findings": [self._FINDING]}
        self.assertEqual(verify_repair_text(verdict), "why\n1. open\n2. s")

    def test_the_host_sets_origin_and_clause_on_an_admitted_test(self) -> None:
        base = {"case": {"test_case_set": [{"case_id": "c0"}]},
                "io_contract": {"tests": [{"test_id": "t0"}], "predicates": [{"test_id": "t0"}]}}
        finding = {**self._FINDING, "test": {
            "case": {"case_id": "review_c"},
            "test": {"test_id": "review_t_pass", "origin": "derived", "clause": "other"},
            "predicates": [{"test_id": "review_t_pass"}]}}
        merged = wc.Conductor._contract_with_review_tests(base, [finding])
        self.assertEqual(merged["io_contract"]["tests"][-1],
                         {"test_id": "review_t_pass", "origin": "review", "clause": "§3"})
        self.assertEqual([c["case_id"] for c in merged["case"]["test_case_set"]],
                         ["c0", "review_c"])
        self.assertEqual(len(base["io_contract"]["tests"]), 1)

    def test_one_new_case_two_findings_carry_is_added_once(self) -> None:
        case = {"case_id": "review_c", "inputs": {"n": 1}}
        tested = [{**self._FINDING, "test": {"case": case, "test": {"test_id": f"review_{n}"},
                                             "predicates": [{"test_id": f"review_{n}"}]}}
                  for n in ("a", "b")]
        merged = wc.Conductor._contract_with_review_tests({}, tested)
        self.assertEqual(merged["case"]["test_case_set"], [case])
        other = {**tested[1], "test": {**tested[1]["test"],
                                       "case": {"case_id": "review_c", "inputs": {"n": 2}}}}
        merged = wc.Conductor._contract_with_review_tests({}, [tested[0], other])
        self.assertEqual(len(merged["case"]["test_case_set"]), 2)

    def test_a_test_the_contract_already_holds_is_added_once(self) -> None:
        """Review round 2 (U1): a review over a contract an earlier review revised proposes the
        admitted test again, and one test may show two findings; neither is added twice."""
        base = {"case": {"test_case_set": [{"case_id": "c0"}]},
                "io_contract": {"tests": [{"test_id": "t0"}],
                                "predicates": [{"test_id": "t0"}]}}
        once = wc.Conductor._contract_with_review_tests(base, [self._FINDING])
        proposal = self._FINDING["test"]
        self.assertTrue(wc.Conductor._review_test_in(once, proposal))
        self.assertFalse(wc.Conductor._review_test_in(base, proposal))
        # The same test attached to another finding is not added twice; whether it shows that
        # finding is the test reviewer's to decide (review round 3): the admission's key holds
        # the finding, so it is put to the test reviewer again.
        again = {**self._FINDING, "clause": "§4", "predicted_observation": "S_3 = 0"}
        self.assertEqual(wc.Conductor._contract_with_review_tests(once, [again]), once)
        self.assertEqual(
            wc.Conductor._contract_with_review_tests(base, [self._FINDING, again]), once)
        for key in ("clause", "input_condition", "affected_output", "predicted_observation"):
            with self.subTest(admission_key=key):
                self.assertNotEqual(wc.Conductor._review_test_key({**self._FINDING, key: "x"}),
                                    wc.Conductor._review_test_key(self._FINDING))
        # A changed predicate, an extra one, or a test of tests.md under the id is not it.
        for label, contract in (
                ("predicate", {**once, "io_contract": {**once["io_contract"], "predicates": [
                    {"test_id": "t0"}, {"test_id": "review_t_pass", "value": 2}]}}),
                ("extra predicate", {**once, "io_contract": {**once["io_contract"], "predicates": [
                    *once["io_contract"]["predicates"], {"test_id": "review_t_pass", "x": 1}]}}),
                ("origin", {**once, "io_contract": {**once["io_contract"], "tests": [
                    {"test_id": "t0"}, {"test_id": "review_t_pass"}]}}),
                # Review round 3: the same id and predicates over another test entry.
                ("entry", {**once, "io_contract": {**once["io_contract"], "tests": [
                    {"test_id": "t0"}, {"test_id": "review_t_pass", "origin": "review",
                                        "clause": "§3", "expected_outcome": "xfail"}]}})):
            with self.subTest(label):
                self.assertFalse(wc.Conductor._review_test_in(contract, proposal))
        with_case = {**proposal, "case": {"case_id": "review_c"}}
        self.assertFalse(wc.Conductor._review_test_in(once, with_case))

    def test_a_rebase_drops_a_held_test_and_renames_a_clashing_one(self) -> None:
        """Issue #816 W-5b (Q5): the tests a review admitted over a base are added to a
        revision another run published over that base. One the revision holds is dropped; one
        whose test id the revision holds with another body takes `_r2` (`_r3` when `_r2` is
        taken), on its entry and predicates, and so does its case when the revision holds
        another case under its id, on the case and every `target_cases`; findings that share
        one test share its new ids; an identical case is shared, not renamed."""
        def proposal(test_id: str, case_inputs: int, value: int) -> dict:
            return {"case": {"case_id": "review_c", "inputs": {"n": case_inputs}},
                    "test": {"test_id": test_id, "target_cases": ["review_c"]},
                    "predicates": [{"test_id": test_id, "target_cases": ["review_c"],
                                    "value": value}]}
        held = {**self._FINDING, "test": proposal("review_t", 1, 1)}
        revision = wc.Conductor._contract_with_review_tests({}, [held])
        revision["io_contract"]["tests"].append({"test_id": "review_t_r2"})
        admission = {"confirm_agent_run_id": "x"}
        own = {**self._FINDING, "test": proposal("review_t", 2, 2)}
        second = {**own, "clause": "§4"}
        # One run never carries two bodies under one case id, so the held test is its own call.
        self.assertEqual(wc.Conductor._rebase_review_tests(revision, [(held, admission)]), [])
        rebased = wc.Conductor._rebase_review_tests(
            revision, [(own, admission), (second, admission)])
        self.assertEqual(len(rebased), 2)
        (first, f1), (other, _) = rebased
        self.assertIs(f1, admission)
        self.assertEqual(first["clause"], "§3")
        self.assertEqual(other["clause"], "§4")
        self.assertEqual(first["test"], other["test"])
        test = first["test"]
        self.assertEqual(test["test"], {"test_id": "review_t_r3",
                                        "target_cases": ["review_c_r2"]})
        self.assertEqual(test["predicates"], [{"test_id": "review_t_r3",
                                               "target_cases": ["review_c_r2"], "value": 2}])
        self.assertEqual(test["case"], {"case_id": "review_c_r2", "inputs": {"n": 2}})
        self.assertEqual(own["test"]["test"]["test_id"], "review_t")
        # The same case body under the id is shared; only the test is renamed.
        same_case = {**self._FINDING, "test": proposal("review_t", 1, 3)}
        ((shared, _),) = wc.Conductor._rebase_review_tests(revision, [(same_case, admission)])
        self.assertEqual((shared["test"]["test"]["test_id"], shared["test"]["case"]["case_id"]),
                         ("review_t_r3", "review_c"))
        merged = wc.Conductor._contract_with_review_tests(revision, [f for f, _ in rebased])
        self.assertEqual([t["test_id"] for t in merged["io_contract"]["tests"]],
                         ["review_t", "review_t_r2", "review_t_r3"])
        self.assertEqual([c["case_id"] for c in merged["case"]["test_case_set"]],
                         ["review_c", "review_c_r2"])

    def test_a_rebased_case_is_renamed_once_for_every_test_that_reads_it(self) -> None:
        """Round 1 T4: the case renamed on a rebase is one decision for the call. Two tests
        carrying the same new case share one renamed case (not `_r2` and `_r3`), and a sibling
        test that targets the case without carrying it follows the rename instead of reading
        the other run's case."""
        other = {"case_id": "review_c", "inputs": {"n": 1}}
        revision = wc.Conductor._contract_with_review_tests({}, [{**self._FINDING, "test": {
            "case": other, "test": {"test_id": "review_o", "target_cases": ["review_c"]},
            "predicates": [{"test_id": "review_o", "target_cases": ["review_c"]}]}}])
        own_case = {"case_id": "review_c", "inputs": {"n": 2}}

        def finding(test_id: str, *, carries: bool) -> dict:
            return {**self._FINDING, "clause": test_id, "test": {
                **({"case": own_case} if carries else {}),
                "test": {"test_id": test_id, "target_cases": ["review_c"]},
                "predicates": [{"test_id": test_id, "target_cases": ["review_c"]}]}}
        admission = {"confirm_agent_run_id": "x"}
        rebased = wc.Conductor._rebase_review_tests(revision, [
            (finding("review_a", carries=True), admission),
            (finding("review_b", carries=True), admission),
            (finding("review_s", carries=False), admission)])
        for added, _ in rebased:
            with self.subTest(added["clause"]):
                test = added["test"]
                self.assertEqual(test["test"]["target_cases"], ["review_c_r2"])
                self.assertEqual([p["target_cases"] for p in test["predicates"]],
                                 [["review_c_r2"]])
                if "case" in test:
                    self.assertEqual(test["case"], {**own_case, "case_id": "review_c_r2"})
        merged = wc.Conductor._contract_with_review_tests(revision, [f for f, _ in rebased])
        self.assertEqual([c["case_id"] for c in merged["case"]["test_case_set"]],
                         ["review_c", "review_c_r2"])

    def test_a_held_test_reading_a_renamed_case_is_kept(self) -> None:
        """Round 2 U2: the revision holds `review_b` over its own `review_c`; this run admitted
        the same `review_b` entry (no case of its own) over ITS `review_c`, which another test
        carries with other inputs. The case is renamed first, so `review_b` reads
        `review_c_r2`, is no longer the revision's test, and is kept under `review_b_r2`
        rather than dropped onto the revision's inputs."""
        def finding(test_id: str, inputs: int | None) -> dict:
            return {**self._FINDING, "clause": test_id, "test": {
                **({"case": {"case_id": "review_c", "inputs": {"n": inputs}}}
                   if inputs is not None else {}),
                "test": {"test_id": test_id, "target_cases": ["review_c"]},
                "predicates": [{"test_id": test_id, "target_cases": ["review_c"]}]}}
        revision = wc.Conductor._contract_with_review_tests({}, [finding("review_b", 1)])
        admission = {"confirm_agent_run_id": "x"}
        rebased = wc.Conductor._rebase_review_tests(revision, [
            (finding("review_a", 2), admission), (finding("review_b", None), admission)])
        self.assertEqual([(f["test"]["test"]["test_id"], f["test"]["test"]["target_cases"])
                          for f, _ in rebased],
                         [("review_a", ["review_c_r2"]), ("review_b_r2", ["review_c_r2"])])

    def test_a_rebased_case_is_renamed_in_every_reference(self) -> None:
        """Round 2 U3: a renamed case is renamed wherever the contract names it — a
        predicate's `case:`, the keys of a `value.per_case` map, an `at('<case>')` in `expr`
        and in `bind`, and a carried continuation case's `restart.from` (the IR schema's shape)
        — and nowhere else: `at('review_cx')` names another case."""
        revision = wc.Conductor._contract_with_review_tests({}, [{**self._FINDING, "test": {
            "case": {"case_id": "review_c", "inputs": {"n": 1}},
            "test": {"test_id": "review_o", "target_cases": ["review_c"]},
            "predicates": [{"test_id": "review_o", "target_cases": ["review_c"]}]}}])
        cases = ["review_c", "review_d"]
        own = {**self._FINDING, "test": {
            "case": {"case_id": "review_c", "inputs": {"n": 2}},
            "test": {"test_id": "review_t", "target_cases": cases},
            "predicates": [
                {"test_id": "review_t", "target_cases": cases, "case": "review_d",
                 "expr": "final.h - at('review_c').final.h + at(\"review_cx\").final.h"},
                {"test_id": "review_t", "target_cases": cases, "per_case": True,
                 "bind": {"a": "at( 'review_c' ).final.h"}, "expr": "a",
                 "value": {"per_case": {"review_c": 1, "review_d": 2}}},
                # round 3 V2: a `case:` that names the renamed case
                {"test_id": "review_t", "target_cases": cases, "case": "review_c",
                 "expr": "final.h"}]}}
        carried_d = {**self._FINDING, "clause": "d", "test": {
            "case": {"case_id": "review_d", "restart": {"from": "review_c", "step": 3}},
            "test": {"test_id": "review_t", "target_cases": cases},
            "predicates": own["test"]["predicates"]}}
        ((first, _), (second, _)) = wc.Conductor._rebase_review_tests(
            revision, [(own, {}), (carried_d, {})])
        renamed = ["review_c_r2", "review_d"]
        self.assertEqual(first["test"]["test"]["target_cases"], renamed)
        self.assertEqual(first["test"]["predicates"], [
            {"test_id": "review_t", "target_cases": renamed, "case": "review_d",
             "expr": "final.h - at('review_c_r2').final.h + at(\"review_cx\").final.h"},
            {"test_id": "review_t", "target_cases": renamed, "per_case": True,
             "bind": {"a": "at( 'review_c_r2' ).final.h"}, "expr": "a",
             "value": {"per_case": {"review_c_r2": 1, "review_d": 2}}},
            {"test_id": "review_t", "target_cases": renamed, "case": "review_c_r2",
             "expr": "final.h"}])
        self.assertEqual(second["test"]["case"],
                         {"case_id": "review_d", "restart": {"from": "review_c_r2", "step": 3}})

    def test_a_rebased_case_skips_an_id_this_run_adds(self) -> None:
        """Round 2 U4: the new id of a clashing case skips the ids this run's own additions
        carry: `review_c` clashes and this run also adds a distinct `review_c_r2`, so the
        clashing case takes `review_c_r3`."""
        revision = wc.Conductor._contract_with_review_tests({}, [{**self._FINDING, "test": {
            "case": {"case_id": "review_c", "inputs": {"n": 1}},
            "test": {"test_id": "review_o", "target_cases": ["review_c"]},
            "predicates": [{"test_id": "review_o", "target_cases": ["review_c"]}]}}])

        def finding(test_id: str, case_id: str, n: int) -> dict:
            return {**self._FINDING, "clause": test_id, "test": {
                "case": {"case_id": case_id, "inputs": {"n": n}},
                "test": {"test_id": test_id, "target_cases": [case_id]},
                "predicates": [{"test_id": test_id, "target_cases": [case_id]}]}}
        rebased = wc.Conductor._rebase_review_tests(revision, [
            (finding("review_a", "review_c", 2), {}), (finding("review_b", "review_c_r2", 3), {})])
        self.assertEqual([f["test"]["case"]["case_id"] for f, _ in rebased],
                         ["review_c_r3", "review_c_r2"])
        # The same for a test id (round 3 V3): `review_o` clashes and this run also adds its
        # own `review_o_r2`, so the clashing test takes `review_o_r3`.
        rebased = wc.Conductor._rebase_review_tests(revision, [
            (finding("review_o", "review_e", 4), {}), (finding("review_o_r2", "review_f", 5), {})])
        self.assertEqual([f["test"]["test"]["test_id"] for f, _ in rebased],
                         ["review_o_r3", "review_o_r2"])

    def test_a_proposal_adds_its_own_test_and_nothing_else(self) -> None:
        """Review round 2 (U6): static judges the merged contract and cannot tell a proposal's
        predicate from the base's, so the verdict's schema scopes each proposal to its own
        test: its predicates name its test_id, and a case it adds is a `review_` case its test
        targets."""
        from tools.leaf_contract import source_review_verdict_violations
        own = {"test_id": "review_t", "target_cases": ["review_c"]}
        for label, test, message in (
                ("own", {"test": own, "predicates": [{"test_id": "review_t"}],
                         "case": {"case_id": "review_c"}}, None),
                ("a predicate on a test of tests.md",
                 {"test": own, "predicates": [{"test_id": "review_t"}, {"test_id": "t1"}]},
                 ("tested_findings[0].test.predicates[1].test_id must be the proposal's own "
                  "test_id 'review_t'")),
                ("a case the test does not target",
                 {"test": own, "predicates": [{"test_id": "review_t"}],
                  "case": {"case_id": "review_z"}},
                 ("tested_findings[0].test.case: a new case's case_id starts with `review_` "
                  "and is one of the proposal's own target_cases")),
                ("a case outside the prefix",
                 {"test": {**own, "target_cases": ["zz"]},
                  "predicates": [{"test_id": "review_t"}], "case": {"case_id": "zz"}},
                 "tested_findings[0].test.case: a new case's case_id starts with `review_`")):
            with self.subTest(label):
                found = source_review_verdict_violations(
                    self._verdict(tested_findings=[{**self._FINDING, "test": test}]))
                if message is None:
                    self.assertEqual(found, [])
                else:
                    self.assertEqual(len(found), 1, found)
                    self.assertTrue(found[0].startswith(message), found)

    def test_tests_still_refused_reopen_their_findings_as_a_minor_failure(self) -> None:
        verdict = self._verdict(tested_findings=[self._FINDING])
        opened = wc.Conductor._open_tested_findings(
            verdict, "The test reviewer ... refused these tests:\n- t1: abs reads magnitude\n"
                     "- t2: another reason")
        self.assertEqual((opened["verification_status"], opened["issue_severity"]),
                         ("fail", "minor"))
        self.assertNotIn("test", opened["findings"][0])
        # Every reason reaches the generator, and the reviewer-facing header does not.
        self.assertIn("- t1: abs reads magnitude\n- t2: another reason", opened["last_fail_reason"])
        self.assertNotIn("refused these tests", opened["last_fail_reason"])
        from tools.leaf_contract import source_review_verdict_violations
        self.assertEqual(source_review_verdict_violations(opened), [])

    def test_the_generator_reads_a_refusal_by_its_own_finding_number(self) -> None:
        """Review round 4: a refusal names the reviewer's `tested_findings[i]`; the generator
        reads the findings numbered, the tested ones after the open ones."""
        verdict = self._verdict(verification_status="fail", issue_severity="minor",
                                last_fail_reason="r", findings=[{"summary": "open"}],
                                tested_findings=[self._FINDING, self._FINDING])
        opened = wc.Conductor._open_tested_findings(
            verdict, "The test reviewer ... refused these tests:\n"
                     "- tested_findings[1] (test 'review_t_pass'): abs reads magnitude")
        self.assertIn("- the test for finding 3 ('review_t_pass') was not admitted: abs reads "
                      "magnitude", opened["last_fail_reason"])
        self.assertNotIn("tested_findings", opened["last_fail_reason"])


class ContractRevisionPublicationTests(unittest.TestCase):
    """`_publish_contract_revision` (issue #816 W-3, decision 9): a base that is no longer the
    contract `TestContract` selects is not revised. Without the check, a review written against
    an older contract would publish over the newer one under the same key and be selected."""

    def test_a_superseded_base_is_not_revised(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            conductor = _conductor(repo)
            before = sorted((repo / "workspace" / "ir").rglob("ir_meta.json"))
            with mock.patch.object(conductor, "check_phase_certified",
                                   return_value={"certified": True, "ir_id": "newer_001"}), \
                    self.assertRaisesRegex(wc.ContractRevisionSuperseded, "newer_001"):
                conductor._publish_contract_revision(refs, {}, {"tested_findings": []}, [])
            self.assertEqual(sorted((repo / "workspace" / "ir").rglob("ir_meta.json")), before)

    def test_a_revision_records_only_the_tests_it_adds(self) -> None:
        """Review round 4: a verdict with a test the contract already holds and a new one
        publishes a revision whose `review_tests[]` lists the new test alone."""
        finding = TestedFindingContractTests._FINDING
        held = {**finding, "test": {**finding["test"], "test": {"test_id": "review_held"}}}
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            conductor = _conductor(repo)
            contract = yaml.safe_load((repo / refs.ir_ref / "spec.ir.yaml").read_text(
                encoding="utf-8"))
            base_meta = repo / refs.ir_ref / "ir_meta.json"
            base_meta.write_text(json.dumps({
                "derivation_key": "k", "derivation_inputs": {},
                "derivation_transformation": {}}), encoding="utf-8")
            with mock.patch.object(conductor, "check_phase_certified",
                                   return_value={"certified": True, "ir_id": refs.ir_id}), \
                    mock.patch("tools.orchestration_runtime._stamp_certification"):
                ir_id = conductor._publish_contract_revision(
                    refs, contract, {"tested_findings": [held, finding]},
                    [{"confirm_agent_run_id": "a", "in_contract": refs.ir_id},
                     {"confirm_agent_run_id": "b"}])
            meta = json.loads(next((repo / "workspace" / "ir").rglob(
                f"{ir_id}/ir_meta.json")).read_text(encoding="utf-8"))
        self.assertEqual([t["test_id"] for t in meta["review_tests"]], ["review_t_pass"])
        self.assertEqual(meta["review_tests"][0]["confirm_agent_run_id"], "b")

    def test_a_held_test_s_admission_is_marked_held(self) -> None:
        """Review round 4: `_confirm_review_tests` marks the admission of a test the contract
        already holds `in_contract`, which is what keeps it out of the revision's record."""
        finding = TestedFindingContractTests._FINDING
        new = {**finding, "test": {**finding["test"], "test": {"test_id": "review_new"},
                                   "predicates": [{"test_id": "review_new"}]}}
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            conductor = _conductor(repo)
            path = repo / refs.ir_ref / "spec.ir.yaml"
            base = yaml.safe_load(path.read_text(encoding="utf-8"))
            path.write_text(yaml.safe_dump(
                wc.Conductor._contract_with_review_tests(base, [finding])), encoding="utf-8")

            def confirm_spec(_refs, proposals, holder, _submission):  # type: ignore[no-untyped-def]
                holder["decisions"] = [{"finding": p["finding"], "decision": "accept",
                                        "reason": "r"} for p in proposals]

            with mock.patch.object(conductor, "_confirm_spec", confirm_spec), \
                    mock.patch.object(conductor, "_run_leaf_reviewer_substep",
                                      return_value=wc.SubstepOutcome("c", "pass", [])), \
                    mock.patch("tools.validate_pipeline_semantics."
                               "validate_test_contract_ir_dir", return_value=[]):
                gate = conductor._confirm_review_tests(
                    refs, {"tested_findings": [finding, new]}, (), {}, 1)
        self.assertEqual([a.get("in_contract") for a in gate.admissions], [refs.ir_id, None])

    def test_publication_waits_for_the_node_s_compile_claim(self) -> None:
        """Review round 2: the claim a driver holds while it derives the node's TestContract,
        so no revision is stamped under the same key while another run derives one."""
        import contextlib

        import tools.run_workflow as rw
        taken: list[tuple[str, str, object]] = []

        @contextlib.contextmanager
        def claim(_root, kind, key, **kw):
            taken.append((kind, key, kw.get("blocking")))
            yield True

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            refs = _verify_node(repo)
            conductor = _conductor(repo)
            with mock.patch.object(rw, "_exclusive_claim", claim), \
                    mock.patch.object(conductor, "check_phase_certified",
                                      return_value={"certified": True, "ir_id": "newer_001"}), \
                    self.assertRaises(wc.ContractRevisionSuperseded):
                conductor._publish_contract_revision(refs, {}, {"tested_findings": []}, [])
        # Blocking: a publication waits for a driver deriving the node's TestContract rather
        # than being refused (review round 4).
        self.assertEqual(taken, [("compile", refs.node_key, True)])


class VerifyVerdictSummaryTests(unittest.TestCase):
    """Review round 4: a `pass` whose findings carry tests is not the review's outcome yet, and
    the verify row's summary says so."""

    def test_a_pass_with_tested_findings_names_what_is_pending(self) -> None:
        summary = wc.Conductor._verify_verdict_summary(None, "verify")  # type: ignore[arg-type]
        doc = {"verification_status": "pass", "issue_severity": "none",
               "tested_findings": [{}, {}]}
        self.assertTrue(summary(doc, 1).endswith(
            "; 2 tested finding(s) go to the test reviewer, and the review's outcome is "
            "review_meta.json's"))
        self.assertNotIn("test reviewer", summary({**doc, "tested_findings": []}, 1))


class CarryForwardTests(unittest.TestCase):
    """`_carry_forward` (issue #816 W-3, review round 1): a finding of the earlier submission
    that the revision turn's verdict drops stands as an open finding."""

    _F = TestedFindingContractTests._FINDING

    def test_a_revised_test_keeps_its_finding_and_a_dropped_one_reopens(self) -> None:
        revised = {**self._F, "predicted_observation": "S_3 = +f hu at every cell",
                   "test": {"test": {"test_id": "review_t2_pass"},
                            "predicates": [{"test_id": "review_t2_pass"}]}}
        verdict = {"verification_status": "pass", "issue_severity": "none",
                   "last_fail_reason": None, "findings": [], "tested_findings": [revised]}
        self.assertIs(wc.Conductor._carry_forward(verdict, [self._F]), verdict)
        bare = {**verdict, "tested_findings": []}
        out = wc.Conductor._carry_forward(bare, [self._F])
        self.assertEqual((out["verification_status"], out["issue_severity"]), ("fail", "minor"))
        self.assertEqual([f["clause"] for f in out["findings"]], ["§3"])
        self.assertNotIn("test", out["findings"][0])
        from tools.leaf_contract import source_review_verdict_violations
        self.assertEqual(source_review_verdict_violations(out), [])

    def test_each_of_the_three_fields_names_the_finding(self) -> None:
        """Review round 2: a revision that changes the clause, the input condition or the
        affected output carries another finding, and the earlier one reopens."""
        verdict = {"verification_status": "pass", "issue_severity": "none",
                   "last_fail_reason": None, "findings": [], "tested_findings": []}
        for field_name in ("clause", "input_condition", "affected_output"):
            with self.subTest(field_name):
                moved = {**self._F, field_name: f"another {field_name}"}
                out = wc.Conductor._carry_forward({**verdict, "findings": [moved]}, [self._F])
                bare = {k: v for k, v in self._F.items() if k != "test"}
                self.assertEqual(out["findings"], [moved, bare])

    def test_two_earlier_findings_of_one_identity_are_two(self) -> None:
        """Review round 2: the match is one-to-one; a revision that carries one of two findings
        of one identity drops the other."""
        verdict = {"verification_status": "pass", "issue_severity": "none",
                   "last_fail_reason": None, "findings": [self._F], "tested_findings": []}
        out = wc.Conductor._carry_forward(verdict, [self._F, self._F])
        self.assertEqual(len(out["findings"]), 2)
        self.assertIs(wc.Conductor._carry_forward(verdict, [self._F]), verdict)
