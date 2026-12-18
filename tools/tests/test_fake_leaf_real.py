"""The testbench's `real_leaves` mode (issue #816 stage D-3): the script answers the launches it
holds an answer for, and every other one runs the CLI of the Project's `llm.yaml` as the workflow
launches it, sandbox and network namespace included. The CLI here is a stub, so nothing is billed:
what these rows observe is which launches reach it and what it finds there, on each provider."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import pytest

from tools.tests import fake_leaf
from tools.tests.test_fake_leaf import (
    _DISPUTE,
    CORIOLIS,
    NODE,
    NODE_KEY,
    SAFE,
    _certified_workspace,
    _component_project,
)
from tools.workflow_conductor import WORKSHOP_ROLLOUT_UNREADABLE

# Whole-workflow runs: kept out of the default suite (`--e2e`, docs/DEVELOPMENT.md §Test suite budget).
pytestmark = pytest.mark.e2e

_PASS = json.dumps({"verification_status": "pass", "issue_severity": "none",
                    "last_fail_reason": None, "findings": []})

#: A CLI of either name: the preflight's probes, then one turn in the work tree. A generator
#: corrects the sign `bundle_sign.json` reverses, in the source it finds; a dispute decider finds
#: every disputed test correct; a reviewer passes.
_STUB = f'''#!/usr/bin/python3
import json, os, pathlib, sys

args, name = sys.argv[1:], pathlib.Path(sys.argv[0]).name
if args[:1] == ["--version"]:
    print("0.0.0 (stub)"); sys.exit(0)
if "--help" in args:
    print("--json --model --ignore-rules --config --skip-git-repo-check read from stdin")
    sys.exit(0)
prompt = sys.stdin.read()
if not prompt:
    sys.exit("Input must be provided through stdin")
if "bundle.yaml" in prompt:
    (model,) = [p for p in pathlib.Path(".").glob("{NODE}_model.*")]
    text = model.read_text()
    assert "= f(i, j) * U(2, i, j)" in text, "the seeded source is not in the tree"
    model.write_text(text.replace("= f(i, j) * U(2, i, j)", "= -f(i, j) * U(2, i, j)"))
elif pathlib.Path("disputes.json").is_file():
    pathlib.Path("decisions.json").write_text(json.dumps({{"decisions": [
        {{"test_id": d["test_id"], "decision": "test_correct", "clause": d["clause"],
          "reason": "stub"}} for d in json.loads(pathlib.Path("disputes.json").read_text())]}}))
else:
    pathlib.Path("verdict.json").write_text({_PASS!r})
if name == "claude":
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                      "result": "done", "session_id": args[args.index("--session-id") + 1],
                      "usage": {{"input_tokens": 7, "output_tokens": 1}}, "num_turns": 1}}))
else:
    thread = f"stub-{{os.urandom(8).hex()}}"
    day = pathlib.Path(os.environ["CODEX_HOME"], "sessions/2026/12/16")
    day.mkdir(parents=True, exist_ok=True)
    (day / f"rollout-2026-12-16T00-00-00-{{thread}}.jsonl").write_text(
        json.dumps({{"type": "event_msg", "payload": {{"type": "task_started"}}}}) + "\\n")
    for event in ({{"type": "thread.started", "thread_id": thread}},
                  {{"type": "item.completed", "item": {{"type": "agent_message", "text": "done"}}}},
                  {{"type": "turn.completed", "usage": {{"input_tokens": 7, "output_tokens": 1}}}}):
        print(json.dumps(event))
'''


class AnsweredTests(unittest.TestCase):
    def test_a_launch_is_the_script_s_while_it_holds_an_answer(self) -> None:
        for step, key in (("test_contract.generate", "contracts"),
                          ("test_contract.verify", "verifies"),
                          ("test_contract.dispute", "dispute_decisions"),
                          ("generate.generate", "bundles"),
                          ("source_review.verify", "reviews"),
                          ("source_review.confirm", "confirms")):
            with self.subTest(step=step):
                self.assertTrue(fake_leaf._answered(step, "n", {key: {"n": ["x"]}}, False))
                for script in ({key: {"n": []}}, {key: {"other": ["x"]}}, {}):
                    self.assertFalse(fake_leaf._answered(step, "n", script, False))
        self.assertFalse(fake_leaf._answered("validate.diagnose", "n", {}, False))

    def test_a_dispute_is_read_on_a_turn_offered_it_alone(self) -> None:
        script: dict = {"disputes": {"n": [[{"test_id": "t"}], None, None]}}
        self.assertFalse(fake_leaf._answered("generate.generate", "n", script, False))
        self.assertTrue(fake_leaf._answered("generate.generate", "n", script, True))
        script["disputes"]["n"].pop(0)
        # A `null` is the CLI's turn, and is spent; with a bundle left it is the script's.
        self.assertFalse(fake_leaf._answered("generate.generate", "n", script, True))
        self.assertEqual(script["disputes"]["n"], [None])
        script["bundles"] = {"n": ["bundle.json"]}
        self.assertTrue(fake_leaf._answered("generate.generate", "n", script, True))
        self.assertEqual(script["disputes"]["n"], [None])


@pytest.mark.workflow_e2e
class RealLeavesTests(unittest.TestCase):
    def _project(self, provider: str, stub_text: str = _STUB) -> Path:
        """A Project with a certified harness whose `provider` CLI is the stub."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = _component_project(Path(tmp.name))
        shutil.copytree(_certified_workspace("harness"), project / "workspace")
        shutil.copy(fake_leaf.FRAMEWORK / f"docs/examples/llm_{provider}.example.yaml",
                    project / "llm.yaml")
        stub = project.parent / "bin" / provider
        stub.write_text(stub_text, encoding="utf-8")
        stub.chmod(0o755)
        codex_home = project.parent / "home" / ".codex"
        codex_home.mkdir()
        (codex_home / "auth.json").write_text("{}")
        return project

    def _seeded_defect(self, provider: str) -> None:
        """A seeded source with a reversed sign, passed by a seeded review, fails its run, and
        a seeded repair turn disputes the test: the CLI decides the dispute, repairs the source
        and reviews the repair, and the node is certified."""
        project = self._project(provider)
        # The contract, the first source, a review of each and the dispute are the script's.
        done = fake_leaf.run(
            project, f"spec/{CORIOLIS}", "validate", "--target", "fortran_cpu",
            script={"real_leaves": True, "reuse_host_interpreter": True,
                    "contracts": {NODE_KEY: ["contract.yaml"]}, "verifies": {NODE_KEY: [_PASS]},
                    "bundles": {NODE_KEY: ["bundle_sign.json"]}, "reviews": {NODE_KEY: [_PASS]},
                    "disputes": {NODE_KEY: [_DISPUTE]}})
        self.assertEqual(done.returncode, 0, done.stdout[-8000:])
        launches = [line.split() for line in done.stdout.splitlines()
                    if line.startswith(("[seeded leaf] ", "[real leaf] "))]
        self.assertEqual([(line[0], line[3]) for line in launches], [
            ("[seeded", "test_contract.generate"), ("[seeded", "test_contract.verify"),
            ("[seeded", "generate.generate"), ("[seeded", "source_review.verify"),
            ("[seeded", "generate.generate"), ("[real", "test_contract.dispute"),
            ("[real", "generate.generate"), ("[real", "source_review.verify")])
        workspace = project / "workspace"
        verdicts = [json.loads(p.read_text(encoding="utf-8"))["self_verdict"] for p in sorted(
            workspace.glob(f"pipelines/{SAFE}/fortran_cpu/*/runs/*/{SAFE}/verdict.json"))]
        self.assertEqual(verdicts, ["fail", "pass"])
        # The repair was told what the run failed, in a lineage of its own (a cold reuse).
        (request,) = workspace.glob(f"orchestrations/*/launches/{launches[6][4]}.request.json")
        repair = json.loads(request.read_text(encoding="utf-8"))
        self.assertIn("[execute fail: verdict]", repair["repair_findings"])
        self.assertEqual(repair["workshop_lineage_id"], launches[6][4])
        # The record tells a seeded launch from the CLI's by its usage.
        rows = {row["agent_run_id"]: row for path in workspace.glob(
            "orchestrations/*/agent_runs.jsonl") for row in map(
                json.loads, path.read_text(encoding="utf-8").splitlines())}
        for line in launches:
            usage = rows[line[4]]["usage"]
            self.assertEqual(usage.get("input_tokens"), 7 if line[0] == "[real" else None, usage)

    def test_claude_repairs_and_reviews_a_seeded_source(self) -> None:
        self._seeded_defect("claude")

    def test_codex_repairs_and_reviews_a_seeded_source(self) -> None:
        self._seeded_defect("codex")

    def test_a_real_codex_review_is_still_held_to_what_it_read(self) -> None:
        """The cut-read check is off for a scripted codex launch alone: a CLI's review that
        leaves no rollout is refused."""
        named = _STUB.replace("rollout-2026", "other-2026")
        self.assertNotEqual(named, _STUB)
        project = self._project("codex", named)
        done = fake_leaf.run(
            project, f"spec/{CORIOLIS}", "source_review", "--target", "fortran_cpu",
            script={"real_leaves": True, "reuse_host_interpreter": True,
                    "contracts": {NODE_KEY: ["contract.yaml"]}, "verifies": {NODE_KEY: [_PASS]},
                    "bundles": {NODE_KEY: ["bundle.json"]}})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(WORKSHOP_ROLLOUT_UNREADABLE, done.stdout)


if __name__ == "__main__":
    unittest.main()
