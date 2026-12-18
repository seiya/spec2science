"""The per-observation report of issue #816 stage D: every host row of the design note's C4,
C5 and C1 observations (`docs/design/three_phase_workflow.md` §Decision Criteria), the rows of
this suite that observe it, and their status.

    python3 -m tools.tests.stage_d_report [-n N]

runs the named rows (`pytest --junitxml`) and prints one line per observation: `pass`, `fail`
(an expected failure is a known gap, and is reported as one), or `out of scope` with the
decision that put it there. A row the junit file does not hold is `missing`. It exits nonzero
after the table when a row is `fail`, `skip` or `missing`, or pytest ended with an error of its
own (a collection error, no junit file); a row out of scope by decision is no failure.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

FL = "tools/tests/test_fake_leaf.py::FakeLeafTests::"
TT = "tools/tests/test_fake_leaf.py::TwoTargetFakeLeafTests::"
FLD = "tools/tests/test_fake_leaf_dependency.py::ConsumerFakeLeafTests::"
TTC = "tools/tests/test_fake_leaf_dependency.py::TwoTargetConsumerFakeLeafTests::"
BW = "tools/tests/test_bwrap_simulation.py::"
FLL = "tools/tests/test_fake_leaf_library.py::"

#: (row, observation, node ids, status when no node id observes it).
ROWS: list[tuple[str, str, list[str], str]] = [
    ("4.1", "implementation defect repaired by Generate",
     [FL + "test_a_resume_after_a_failed_run_repairs_the_same_parent",
      FL + "test_a_source_failing_a_review_s_test_is_repaired_under_the_same_revision"], ""),
    ("4.2", "review test stays eligible through repair",
     [FL + "test_a_source_failing_a_review_s_test_is_repaired_under_the_same_revision"], ""),
    ("4.3", "peer verdict not made pending by a repair",
     [TT + "test_a_repair_on_one_target_leaves_the_peer_s_verdict_standing"], ""),
    ("4.4", "sign-reversal dispute, corrected predicate replayed",
     [FL + "test_a_review_s_test_decided_a_translation_error_is_corrected",
      FL + "test_a_carried_test_that_accepts_the_predicted_error_is_rewritten"], ""),
    ("4.5", "link failure -> Generate",
     [FL + "test_a_candidate_that_does_not_link_is_repaired_by_generate"], ""),
    ("4.6", "crash -> Generate repair told the crash, no contract",
     [FL + "test_a_candidate_that_crashes_is_repaired_in_the_run",
      FL + "test_a_crashed_candidate_s_repair_is_told_the_crash",
      FL + "test_a_crash_in_dev_mode_is_repaired_on_resume_and_told_the_crash",
      TT + "test_a_crash_on_netcdf_names_the_case_its_file_left_incomplete",
      "tools/tests/test_workflow_conductor.py::RuntimeErrorNoticeTests"], ""),
    ("4.7", ("two consecutive no-verdict run failures (a driver crash, or a structural failure) "
             "-> test contract reopened, same source passes (a faulty call sequence itself: not "
             "observed, TestContract.static refuses each one the Coriolis contract can express "
             "before a run)"),
     [FL + "test_a_faulty_call_sequence_reopens_the_test_contract_on_its_second_failure",
      FL + "test_a_faulty_driver_contract_reopens_the_test_contract_across_dev_resumes",
      FL + "test_two_structural_failures_reopen_the_test_contract",
      FL + "test_after_a_c2_reopen_an_identical_contract_counts_afresh",
      FL + "test_a_fresh_orchestration_counts_no_earlier_orchestration_failure"], ""),
    ("4.8", "unavailable site: environment route, resume",
     [FL + "test_an_unavailable_execution_site_stops_without_a_leaf_and_resumes"], ""),
    ("4.9", "source-only blocking finding until repaired",
     [FL + "test_a_minor_finding_repairs_the_source_and_a_major_stops_until_resume",
      FL + "test_a_finding_about_an_earlier_run_s_source_reaches_the_producer",
      FL + "test_a_held_test_is_decided_on_the_new_finding_and_on_its_revision"], ""),
    ("4.10", "renderer defect: post-build stop, 0 Generate (driver compile: W-4a Q7)",
     [FL + "test_a_renderer_defect_stops_without_a_generate_retry"], ""),
    ("4.11", "interrupt and resume repairs each finding once",
     [FL + "test_a_resume_after_a_failed_run_repairs_the_same_parent",
      FL + "test_a_resume_after_a_failed_review_repairs_each_finding_once"], ""),
    ("4.12", "peer's correction clears a target at its budget",
     [TT + "test_a_peer_s_correction_clears_a_target_stopped_at_its_budget",
      TT + "test_a_target_still_failing_the_corrected_contract_is_routed_on_its_run"], ""),
    ("5.1", "dependency model change re-measures consumer",
     [FLD + "test_a_regenerated_dependency_rebuilds_its_consumer_without_regenerating_it",
      FL + "test_a_regenerated_dependency_rebuilds_its_consumer_without_regenerating_it"], ""),
    ("5.2", "dependency case withholds consumer readiness",
     [FLD + "test_a_case_added_to_the_dependency_withholds_the_consumer_until_it_passes"], ""),
    ("5.3", "concurrent additions both kept (in-process hook, W-5 plan)",
     [FL + "test_two_publications_from_one_base_keep_both_tests",
      FL + "test_a_review_whose_tests_another_run_published_stands_on_that_revision"], ""),
    ("5.4", "changed predicate / new case executed",
     [FL + "test_a_prediction_reruns_validate_alone_and_a_new_case_keeps_the_binary"], ""),
    ("5.5", "agreement pending while a peer lacks evidence",
     [TT + "test_a_target_with_evidence_only_on_the_earlier_revision_holds_agreement"], ""),
    ("5.6", ("trial 1: a case removed by a re-derived base reopens the source review, whose "
             "blocking finding stops the run; the base with the case back is keyed on the "
             "certified review, which is reused on the same source rather than run again; a "
             "predicate-only change reuses the review (row 5.4's row). The rerun review's "
             "blocking finding is a scripted `major` whose text is a fixed sign finding: that "
             "it names the gap is the model's judgment, not observed; a target review rule "
             "exists only as the profile hash"),
     [FL + "test_a_removed_case_reopens_the_review_and_its_restoration_clears_it",
      FL + "test_a_prediction_reruns_validate_alone_and_a_new_case_keeps_the_binary"], ""),
    ("5.7", ("trial 2: a case one target's review adds reopens the peer's review once, over "
             "the whole revision, and the exchange ends at a review adding none; one run's "
             "reopened reviews are bounded by its adoptions (MAX_ATTEMPTS_PER_PHASE), then "
             "ir_superseded (the peer in flight: in-process hook)"),
     [TT + "test_a_case_one_target_s_review_adds_reopens_the_peer_s_review_in_full",
      FL + "test_reviews_reopened_by_added_cases_are_bounded_by_the_run_s_budget"], ""),
    ("5.8", ("trial 3: a spec edit, then a target-profile edit, with the same source bytes: "
             "the review runs again in full and the build is kept (the profile, a generate-key "
             "member too, also relaunches the generator); the rerun review's blocking finding "
             "stops the run, a scripted `major` whose text is a fixed sign finding: that it "
             "names the reset is the model's judgment, not observed"),
     [FL + "test_a_spec_change_with_the_same_bytes_is_reviewed_again_over_the_standing_build"],
     ""),
    ("5.9", ("trial 4: a target stopped after its review on R1 resumes on R3 (R2 removed the "
             "case) and reviews R3 whole; no review is incremental on the host; the review's "
             "blocking finding stops the run, a scripted `major` whose text is a fixed sign "
             "finding: that it names the comparison R2 removed is the model's judgment, not "
             "observed"),
     [TT + "test_a_target_resumed_over_a_removed_and_an_added_case_reviews_the_revision_in_full"],
     ""),
    ("5.11", ("trial 6: a call-signature change re-derives the base carrying the review's test "
              "(kept: a contract test names no argument), builds anew, the carried test passes "
              "the corrected source and fails the defect; a removed requirement retires it "
              "citing the change (porting and retiring: scripted)"),
     [FL + "test_a_call_signature_change_re_derives_the_base_and_runs_the_carried_test"], ""),
    ("5.12", ("trial 7: an operation added to the dependency's §5.1 re-derives the consumer's "
              "base, which carries its review's test; a text change outside the surface "
              "launches nothing of the consumer"),
     [FLD + "test_an_operation_added_to_the_dependency_re_derives_the_consumer_s_base",
      FLD + "test_a_dependency_text_change_outside_its_surface_leaves_the_consumer_eligible"],
     ""),
    ("5.13", ("trial 8, both orders: the regression reaches the re-derived successor once and "
              "fails the defect; the comparison is pending until both targets have evidence on "
              "the successor (order 1: the peer's evidence is over the revision the re-derived "
              "base carried from; order 2: over the base the revision extends), then agrees "
              "(order 2: the host keeps nothing of the admitted, unpublished proposal across the "
              "driver's death, and the regression reaches the successor because the resumed "
              "review proposes it again, which is scripted: not observed as a host carry); "
              "a base re-derived over a contract with no review test (a tests.md change, one "
              "target run) records it as its predecessor, so the peer is pending there too; "
              "so is a peer whose evidence is over a contract the walk reaches through one a "
              "dispute's translation error revoked (fake-leaf row); a peer whose evidence is "
              "over an earlier spec version's contract only is absent, not pending: the walk "
              "stays within one version (unit row)"),
     [TT + "test_a_regression_published_before_a_rebase_reaches_the_successor_once",
      TT + "test_a_regression_proposed_before_a_rebase_is_published_on_the_successor_once",
      TT + "test_a_base_re_derived_over_a_contract_without_review_tests_holds_the_peer_pending",
      TT + "test_a_target_disputing_a_test_it_fails_holds_the_peer_pending",
      ("tools/tests/test_orchestration_runtime.py::ResolveComparandsTests::"
       "test_a_target_with_evidence_over_another_version_s_contract_is_absent")],
     ""),
    ("5.14", ("three targets: A/B disagree, neither ready, C absent; A/B agree, both ready, C "
              "absent and never started (C: a test-only copy of fortran_cpu)"),
     [TT + "test_three_targets_disagree_or_agree_and_the_third_stays_absent"], ""),
    ("5.15", ("dense_solve_lu library rows: the generator's own driver built and run in its "
              "sandbox against the site's lapack; normal and checked builds link it, every run "
              "confined; a changed lapack binary -> fresh build and verdict on the reused "
              "source, 0 leaves; the site no longer lists it -> library_unavailable before any "
              "leaf or phase; an unused declared library and a replaced dgesv -> Build's object "
              "check -> Generate (a cold relaunch, which carries nothing); on a transitive "
              "closure (Coriolis on fortran_cpu_netcdf, the harness's library) an undeclared "
              "import and a replaced symbol -> Generate; the oracle-only library absent from "
              "the generator and the model builds: unit rows only, no fake oracle fixture"),
     [FLL + "DenseSolveLuFakeLeafTests",
      FLL + "TransitiveLibraryFakeLeafTests",
      ("tools/tests/test_leaf_producer.py::WorkshopWrapperContextTests::"
       "test_the_wrapper_context_carries_no_oracle_library"),
      ("tools/tests/test_oracle.py::OracleBuildTest::"
       "test_the_certified_and_checked_builds_are_not_handed_the_oracle_s_libraries"),
      ("tools/tests/test_oracle.py::OracleBuildTest::"
       "test_a_generated_model_that_uses_an_oracle_library_module_fails_the_certified_build"),
      ("tools/tests/test_oracle.py::OracleBuildTest::"
       "test_an_oracle_library_installed_beside_a_closure_library_still_fails_the_certified_link")],
     ""),
    ("5.16", ("profile parameter constraint (advdiff1d_linear): the contract re-derived from "
              "the profile's text alone, its cases carrying the changed bound under the "
              "profile's selection and their Courant term judged by it (the amplitude-ratio "
              "term still by 1), a new source (the generator seeded the "
              "changed profile text, its key moved by `profiles` alone), the source review "
              "(seeded the same text) and the run made again, no component touched; the test "
              "reviewer and the dispute decider are seeded the profile text and the dispute "
              "record's key moves with it (unit row, no launch); a node adopting no profile "
              "has no `profiles` member in its generate, source review or dispute keys (unit "
              "row) (the bound "
              "the producer writes is scripted: its authoring is the model's; the fake "
              "generator's bytes do not depend on the profile)"),
     [FLL + "ProfileConstraintFakeLeafTests",
      ("tools/tests/test_leaf_compile.py::PureCompileProfileContextTests::"
       "test_the_test_reviewer_and_the_dispute_decider_read_the_adopted_profile"),
      ("tools/tests/test_orchestration_runtime.py::DerivationInputsTests::"
       "test_a_node_adopting_no_profile_has_no_profiles_member")], ""),
    ("5.17", ("Coriolis consumer on two targets: a repair and a dependency change (the "
              "test-only consumer coriolis_doubled; the sample's shallow_water2d_rotating is not "
              "a host fixture: its ~6-node closure, W-5 plan)"),
     [TTC + "test_the_consumer_on_two_targets_is_repaired_and_follows_its_dependency"], ""),
    ("5.10", "trial 5: static-checker-rule-only change", [],
     "out of scope (issue #816 W-6 Q4)"),
    ("1.1", ("judging-only values absent from driver and run (the component and the test-only "
             "consumer coriolis_doubled traced end to end, each run confined; the sample rotating "
             "consumer shallow_water2d_rotating: driver and case files only, for all its runs, "
             "continuation included, its runs untraced; SCALE oracle: one-off script outside the "
             "repo)"),
     [FL + "test_a_judging_value_reaches_no_run_and_the_host_evaluates_it",
      ("tools/tests/test_fake_leaf_dependency.py::ConsumerJudgingValueTests::"
       "test_a_consumer_s_judging_value_reaches_no_run_and_the_host_evaluates_it"),
      "tools/tests/test_build_tree.py::RotatingConsumerJudgingValuesTest"], ""),
    ("1.2", "generator shell: self-test, checker, probes",
     [BW + "WorkshopLeafCliTests::test_m8_the_shell_reaches_the_tree_and_nothing_else",
      BW + "CodexWorkshopLeafCliTests::test_mx3_the_shell_writes_the_tree_and_reaches_nothing_else"],
     ""),
]


def _results(junit: Path) -> dict[str, str]:
    """`<file>::<class>::<name>` -> pass / fail / skip / xfail, from a junit file."""
    out: dict[str, str] = {}
    for case in ET.parse(junit).iter("testcase"):
        module, _, cls = case.get("classname", "").rpartition(".")
        key = f"{module.replace('.', '/')}.py::{cls}::{case.get('name')}"
        kinds = {child.tag: child.get("type", "") for child in case}
        out[key] = ("fail" if {"failure", "error"} & set(kinds) else
                    "xfail" if kinds.get("skipped") == "pytest.xfail" else
                    "skip" if "skipped" in kinds else "pass")
    return out


def _status(ids: list[str], results: dict[str, str]) -> str:
    per_id = [[s for k, s in results.items() if k == i or k.startswith(i + "::")] for i in ids]
    if not all(per_id):
        return "missing: " + ", ".join(i.rsplit("::", 1)[-1] for i, f in zip(ids, per_id)
                                       if not f)
    found = [s for f in per_id for s in f]
    if "fail" in found or "skip" in found:
        return "fail" if "fail" in found else "skip"
    return "fail (known gap)" if "xfail" in found else "pass"


def main(argv: list[str]) -> int:
    ids = sorted({i for _, _, nodes, _ in ROWS for i in nodes})
    with tempfile.TemporaryDirectory() as tmp:
        junit = Path(tmp) / "junit.xml"
        done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:randomly",
                               f"--junitxml={junit}", "--e2e", *argv, *ids], check=False)
        results = _results(junit) if junit.is_file() else {}
    print(f"\n{'row':<5} {'status':<34} observation")
    failed = done.returncode not in (0, 1)  # 1: some test failed, which a row shows
    for row, what, nodes, fixed in ROWS:
        status = _status(nodes, results) if nodes else fixed
        failed = failed or status.startswith(("fail", "skip", "missing"))
        print(f"{row:<5} {status:<34} {what}")
    if done.returncode not in (0, 1):
        print(f"pytest ended with exit status {done.returncode}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
