"""The fake-leaf testbench (issue #816): the real workflow with a scripted leaf and no model.

`run(project, ...)` starts `tools/run_workflow.py` on a temporary Project in a process of its own
(`main` below), where `reply` stands in for the launch of a leaf process. It
writes the document the substep's leaf would have written into the work tree the host seeded,
calling the wrapper's operations on the endpoint the launch names, and reports a clean exit.
Routing scenarios can also opt into a reusable host CLI interpreter and compiled fixture
objects. The real compiler and fresh CLI processes are exercised by the full-chain rows.
Each scenario exercises the host’s key computation, seeds, prompts, gates and certification.

The documents are `fixtures/fake_leaf/<spec_id>/`: `contract.yaml`, the sections
`test_contract.generate` authors, and `bundle.json`, the codegen bundle of `generate.generate`.
They were taken from the sample Project's certified outputs of 2026-12-08, ids
`harness-fortran-cpu_20261208_001` (bundle `src_20261208_004`) and
`dynamics-shallow-water-source-2d-coriolis_20261208_001` (bundle `src_20261208_009`), and, for the
`fortran_cpu_netcdf` rows, `harness-fortran-cpu-netcdf_20261208_001` (bundle `src_20261208_001`).
The derived
test of the Coriolis contract (test, case, predicate and guard-coverage line) is written by hand,
and so are the Coriolis bundles `bundle_u_first.json` / `bundle_u_first_sign.json` (`bundle.json`
/ `bundle_sign.json` with `U` before `f`) and `bundle_two_operations.json` (`bundle.json` with a
second operation), the sources of the isolated §5.1 revisions of C5 trials 6 and 7 (issue #816
stage D-2, `test_fake_leaf._put_u_before_f` / `_add_uniform_operation`).
To refresh one, copy the sections `contract.yaml` names out of a certified
`sample/workspace/ir/<node>/<ir_id>/spec.ir.yaml` and take
`sample/workspace/pipelines/<node>/fortran_cpu/<pipeline_id>/source/<source_id>/codegen_bundle.json`,
then write the derived test again. `dense_solve_lu/` (issue #816 stage D, row 5.15) holds the
sections of `tools/tests/data/drive_ir/pr3_evidence/ir/dense_solve_lu.yaml` with a
`guard_coverage` line written by hand, the bundle of the sample's certified source
`dense-solve-lu_20261208_001` / `src_20261208_002`, and two bundles written by hand: one that
solves by its own elimination and never reaches the declared library (`bundle_unused.json`),
and one that defines the library's `dgesv` itself (`bundle_interposed.json`).
The Coriolis bundles `bundle_netcdf_import.json` and `bundle_netcdf_interposed.json` (the same
row) are `bundle.json` with a call into the netcdf-fortran library of the `fortran_cpu_netcdf`
harness, and with a definition of one of its symbols, each written by hand.
The closure of `advdiff1d_linear` (row 5.16) — `dynamics_advdiff_flux_1d_upwind_center2`,
`dynamics_advection_diffusion_boundary_1d_periodic_copy`,
`dynamics_advection_diffusion_time_update_1d_euler1` and `advdiff1d_linear` — was taken the same
way from the sample's certified outputs of 2026-12-05 and 2026-12-08: IRs
`dynamics-advdiff-flux-1d-upwind-center2_20261208_001`,
`dynamics-advection-diffusion-boundary-1d-periodic-copy_20261205_001`,
`dynamics-advection-diffusion-time-update-1d-euler1_20261208_001` and
`advdiff1d-linear_20261208_001`, each with its pipeline's `src_20261208_001`.
`fixtures/fake_leaf/specs/` holds test-only spec nodes the
sample has not, with their catalog entries: `make_project` copies one named there into the
Project and registers it. Their documents (a consumer of the Coriolis component) are written
by hand. A reviewer passes, unless the run's `script` says otherwise:
`reviews` maps a node to the texts its source reviewer writes as `verdict.json`, one per turn;
`confirms` maps a node to its test reviewer's decisions, one per launch: a list of `accept` /
`refuse`, one per proposed test in the order `proposals.json` lists them, or a text written as
`decisions.json` as it is (a test reviewer with none left accepts every test);
`append` maps a node to text its producer adds at the end of its model. `bundles` maps a node to the bundle files
of `generate.generate`, one per turn, and `contracts` to the contract files of
`test_contract.generate`, one per turn (each a file of the node's fixture directory; a turn past
the list takes `bundle.json` / `contract.yaml`). A contract turn whose tree holds
`carried_tests.yaml` (issue #816 W-5a) keeps every carried test: it adds each test's entry,
predicates and cases to the contract and writes `carried.yaml` keying each carried item by
its `carry_id`, `kept` as its test's own id. A `contracts` entry may instead be a mapping: `contract`, the file (default
`contract.yaml`); `expr`, a `test_id` -> {`quantity` -> the `expr` its carried predicate of
that quantity takes instead}; `replace`, `[old, new]` pairs replaced in the file's text, each
`old` at least once (issue #816 stage D); and
`carried`, a text written as `carried.yaml` as it is, in which case no carried test is added.
`verifies` maps a node to its test-contract reviewer's verdicts, one per launch, each a text
written as `verdict.json` as it is (a reviewer with none left passes). `die_after` maps a node to `validate_fail` or
`review_fail`: the driver dies right after the node's run or source review records a failure,
or to `dispute_decided`: right after the host records a dispute's decision (issue #816 W-4b).
`disputes` maps a node to what its generator writes on each repair turn offered the dispute (a
launch whose `repair_reason` is the failed test's): `null` writes the bundle as on any turn, a list writes
`dispute.yaml` with those entries as `disputes` (and nothing else, calling no operation), a text
is written as `dispute.yaml` as it is; a turn past the list writes the bundle.
`dispute_decisions` maps a node to its dispute decider's answers, one per launch: a list of
decisions, one per disputed test in the order `disputes.json` lists them, or a text written as
`decisions.json` as it is (a decider with none left decides every test `test_correct`).
`supersede_before_pass` and `publish_before_claim` (issue #816 W-5b) map a node to what another
run of it does over the contract this run stands on, once: just before the pre-pass asks, or
just before this run's source review publishes its tests (`another_run` in `main` names the
forms; a `supersede_before_pass` list acts once per pre-pass, its entries in order);
`publish_before_claim` may also name `"die"`: the driver dies just before the publication.
`act_before_phase` maps a node to `[phase, what]`: the same, just before that phase
starts. `die_before_phase` maps a node to a phase the driver dies just before (issue #816
stage D-2). `driver_defect` (issue #816 stage D) puts a defect into the host's driver renderer:
`text`, written before the first line holding `before` (at the end without it), in every
driver rendered from an IR whose JSON holds `when` (every driver without it).
`versions` maps a name of `tools/leaf_contract.py` to the value it takes in the run's
process, as a transformation version changed by an upgrade does (issue #816 stage D-2).
`trace_runs` names a file that gets one JSON line per process the host starts through the
build runtime, as it starts: its argv, confinement and environment, and the text of every
file under a directory it is handed but the system's roots and the install roots of the
target's build tool and compiler, which it finds itself (issue #816 stage D, C1).
`own_driver` maps a node to the generator's own test (issue #816 stage D, C4): on each
`generate.generate` launch, once its operations ran, `files` (name -> text) are written into
the tree and `command` runs under `/bin/sh -c` in the launch's own sandbox, as the CLI's shell
tool runs one (its output: `[fake own driver] <node> {"returncode", "output"}`).
`real_leaves` (issue #816 stage D-3) hands every launch the script holds no answer for to the
CLI the Project's `llm.yaml` names, on either provider: an answer left in `contracts`,
`verifies`, `bundles`, `disputes` (on a turn offered the dispute; a `null` there is the CLI's
turn unless a bundle is left), `dispute_decisions`, `reviews` or `confirms` is written as ever,
and nothing is answered by default. A seeded first document thus meets real reviewers, deciders
and repairs. Each launch prints `[seeded leaf]` or `[real leaf]`, its node, step and
`agent_run_id`: keep that output, for a seeded launch's `agent_runs.jsonl` row names the
configured model and differs from a real one by its missing usage alone. After `[real leaf]` the
testbench does nothing more for the launch: no `append` or `own_driver`, and no other line of
it. A real `reuse` repair of a seeded document is a cold reuse of its tree, since no CLI session
wrote it. A real leaf is BILLED: `run` below is for stubs, and a billed run is started in the
Project itself with the operator's environment,

    FAKE_LEAF_SCRIPT="$(cat script.json)" python3 <framework>/tools/tests/fake_leaf.py \
        <spec_ref> <until_phase> --target <target_id> --repo-root .

in a Project of its own: what it certifies, a seeded defect included, stands under the ordinary
keys. The script is one process's: a `--resume` is given the answers not yet used, or the spent
ones are written again, and `--jobs` above 1 runs each dependency in a process of its own, with
no script and every leaf real. Not with `fixture_cache`, which answers the preflight itself.
A file the script names by its absolute path is taken from there, not from the fixtures.
Each launch prints the files its tree holds when the leaf starts (`[fake tree]`), and a
`generate.generate` launch the text of each once its operations ran (`[fake tree text]`).

Under `run`, the `claude` and `codex` on `PATH` are stubs and `HOME` holds a credential that is
none, so neither a CLI nor the operator's login is needed or reached.
"""

from __future__ import annotations

import json
import os
import shutil
import site
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

FRAMEWORK = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    sys.path.insert(0, str(FRAMEWORK))
DOCUMENTS = FRAMEWORK / "tools/tests/fixtures/fake_leaf"
SPECS = DOCUMENTS / "specs"

#: What the preflight asks the CLI: its version, and to refuse an empty prompt.
_CLI_STUB = """#!/bin/sh
[ "$1" = --version ] && { echo "0.0.0 (fake)"; exit 0; }
echo "Input must be provided through stdin" >&2
exit 1
"""


def make_project(root: Path, *spec_dirs: str) -> Path:
    """A Project under `root` with the sample's registry, target profiles and libraries, the
    spec nodes named (from the sample, else from `SPECS` and registered), and the claude sample
    configuration."""
    project = root / "project"
    sample = FRAMEWORK / "sample" / "spec"
    for rel in ("registry", "targets", "schema", "libraries", *spec_dirs):
        if (sample / rel).is_dir():
            shutil.copytree(sample / rel, project / "spec" / rel)
        elif (SPECS / rel).is_dir():
            # A fixture spec: copied, and its entry added to the copied catalog.
            import yaml
            shutil.copytree(SPECS / rel, project / "spec" / rel)
            catalog = project / "spec/registry/spec_catalog.yaml"
            entries = yaml.safe_load(catalog.read_text(encoding="utf-8"))
            entries["specs"] += [
                entry for entry in yaml.safe_load(
                    (SPECS / "spec_catalog.yaml").read_text(encoding="utf-8"))["specs"]
                if entry["controlled_spec_path"].startswith(f"spec/{rel}/")]
            catalog.write_text(yaml.safe_dump(entries, sort_keys=False), encoding="utf-8")
    shutil.copy(FRAMEWORK / "docs/examples/llm_claude.example.yaml", project / "llm.yaml")
    home = root / "home" / ".claude"
    home.mkdir(parents=True)
    (home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
        "accessToken": "fake", "refreshToken": "fake", "expiresAt": 99999999999999}}))
    (root / "bin").mkdir()
    for cli in ("claude", "codex"):  # neither installed CLI is reached from `run`
        stub = root / "bin" / cli
        stub.write_text(_CLI_STUB)
        stub.chmod(0o755)
    return project


def run(project: Path, *args: str, timeout: float = 900,
        script: dict[str, Any] | None = None) -> subprocess.CompletedProcess[str]:
    """`run_workflow.py <args>` on `project` with scripted leaves."""
    root = project.parent
    env = {**os.environ, "HOME": str(root / "home"), "PYTHONUSERBASE": site.getuserbase(),
           "PATH": f"{root / 'bin'}:{os.environ['PATH']}",
           "FAKE_LEAF_SCRIPT": json.dumps(script or {}),
           "SPEC2SCIENCE_WORKFLOW_HOMES_ROOT": str(root / "homes"),
           "SPEC2SCIENCE_START_CLAIM_ROOT": str(root / "claims")}
    return subprocess.run(
        [sys.executable, __file__, *args, "--repo-root", "."], cwd=project, env=env, check=False,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)


def call(url: str, operation: str) -> dict[str, Any]:
    """One wrapper operation, as a leaf's CLI calls it: the result document."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": operation, "arguments": {}}}).encode()
    request = urllib.request.Request(url, body, {
        "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        answer = json.loads(response.read())
    return json.loads(answer["result"]["content"][0]["text"])


def reply(step: str, node_key: str, tree: Path, url: str | None,
          reviews: list[str], append: str,
          confirms: list[Any] | None = None, bundles: list[str] | None = None,
          contracts: list[str] | None = None, disputes: list[Any] | None = None,
          dispute_decisions: list[Any] | None = None,
          offered: bool = False, verifies: list[str] | None = None,
          routing: bool = False) -> list[dict[str, Any]]:
    """Write `step`'s document into `tree`; the results of the operations it called. `reviews`
    is what is left of the node's scripted source reviews, `confirms` of its test reviewer's
    decisions, `bundles` and `contracts` of its producers' documents, `append` what its model
    ends with."""
    from tools.workshop_tree import expand_bundle_document
    documents = DOCUMENTS / node_key.split("/", 1)[1].split("@", 1)[0]
    operations: tuple[str, ...] = ()
    if step == "test_contract.generate":
        entry = contracts.pop(0) if contracts else "contract.yaml"
        entry = entry if isinstance(entry, dict) else {"contract": entry}
        text = (documents / entry.get("contract", "contract.yaml")).read_text(encoding="utf-8")
        for old, new in entry.get("replace") or ():
            assert old in text, old
            text = text.replace(old, new)
        files = {"spec.ir.yaml": text}
        if "carried" in entry:
            files["carried.yaml"] = entry["carried"]
        elif (tree / "carried_tests.yaml").is_file():
            files.update(_keep_carried(files["spec.ir.yaml"], tree / "carried_tests.yaml",
                                       entry.get("expr") or {}))
        operations = ("check_ir",)
    elif (step == "generate.generate" and offered and disputes
          and disputes[0] is not None):
        entry = disputes.pop(0)
        files = {"dispute.yaml": entry if isinstance(entry, str)
                 else json.dumps({"disputes": entry})}
    elif step == "generate.generate":
        if offered and disputes:
            disputes.pop(0)
        name = bundles.pop(0) if bundles else "bundle.json"
        files = expand_bundle_document(
            json.loads((documents / name).read_text(encoding="utf-8")))
        (model,) = [name for name in files if Path(name).stem.endswith("_model")]
        files[model] += append
        # The harness shape self-tests; the default shape has three operations (issue #816
        # W-2c).
        operations = ("derive", "compile", "syntax_check") + (
            ("self_test",) if node_key.startswith("infrastructure/") else ())
        # A routing scenario submits the known component straight after derive.
        # The host still syntax-checks the submitted model, builds it and runs its cases.
        # The full-chain and wrapper tests also exercise the producer's optional commands.
        if (routing and node_key.startswith("component/") and not append
                and name in ("bundle.json", "bundle_sign.json")):
            operations = ("derive",)
    elif step == "source_review.verify" and reviews:
        files = {"verdict.json": reviews.pop(0)}
    elif step == "source_review.confirm":
        proposals = json.loads((tree / "proposals.json").read_text(encoding="utf-8"))
        script = confirms.pop(0) if confirms else ["accept"] * len(proposals)
        files = {"decisions.json": script if isinstance(script, str) else json.dumps({
            "decisions": [{"finding": proposal["finding"], "decision": decision,
                           "reason": f"scripted {decision}"}
                          for proposal, decision in zip(proposals, script)]})}
    elif step == "test_contract.dispute":
        disputed = json.loads((tree / "disputes.json").read_text(encoding="utf-8"))
        script = (dispute_decisions.pop(0) if dispute_decisions
                  else ["test_correct"] * len(disputed))
        files = {"decisions.json": script if isinstance(script, str) else json.dumps({
            "decisions": [{"test_id": d["test_id"], "decision": decision,
                           "clause": d["clause"], "reason": f"scripted {decision}"}
                          for d, decision in zip(disputed, script)]})}
    elif step == "test_contract.verify" and verifies:
        files = {"verdict.json": verifies.pop(0)}
    elif step in ("test_contract.verify", "source_review.verify"):
        files = {"verdict.json": json.dumps({
            "verification_status": "pass", "issue_severity": "none",
            "last_fail_reason": None, "findings": []})}
    else:
        raise AssertionError(f"no scripted reply for {step}")
    for name, text in files.items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text(text, encoding="utf-8")
    assert url is not None or not operations, step
    return [call(url, operation) for operation in operations]  # type: ignore[arg-type]


def _answered(step: str, node: str, script: dict[str, Any], offered: bool) -> bool:
    """Whether `script` still holds an answer for this launch (`real_leaves`), `offered` the
    dispute or not. A `null` dispute
    with no bundle left is spent here: that turn is the CLI's."""
    def left(key: str) -> list[Any]:
        return script.get(key, {}).get(node) or []
    if step == "generate.generate" and offered and left("disputes"):
        if left("disputes")[0] is not None or left("bundles"):
            return True
        left("disputes").pop(0)
        return False
    key = {"test_contract.generate": "contracts", "test_contract.verify": "verifies",
           "test_contract.dispute": "dispute_decisions", "generate.generate": "bundles",
           "source_review.verify": "reviews", "source_review.confirm": "confirms"}.get(step)
    return key is not None and bool(left(key))


def _keep_carried(contract: str, seed: Path, exprs: dict[str, str]) -> dict[str, str]:
    """`spec.ir.yaml` with every test `seed` carries added as it was (a predicate of a test and
    quantity `exprs` names taking that `expr`), and `carried.yaml` keeping each carried item
    (one per finding) as its test's own id; a test two items carry is added once."""
    import yaml
    ir = yaml.safe_load(contract)
    carried = yaml.safe_load(seed.read_text(encoding="utf-8"))["tests"]
    cases = ir.setdefault("case", {}).setdefault("test_case_set", [])
    io = ir.setdefault("io_contract", {})
    added: set[str] = set()
    for item in carried:
        test_id = item["test"]["test_id"]
        if test_id in added:
            continue
        added.add(test_id)
        io.setdefault("tests", []).append(item["test"])
        own = exprs.get(test_id) or {}
        for predicate in item["predicates"]:
            io.setdefault("predicates", []).append(
                {**predicate, **({"expr": own[predicate["quantity"]]}
                                 if predicate["quantity"] in own else {})})
        cases.extend(c for c in item["cases"]
                     if c["case_id"] not in {k.get("case_id") for k in cases})
    return {"spec.ir.yaml": yaml.safe_dump(ir, sort_keys=False, allow_unicode=True),
            "carried.yaml": yaml.safe_dump({item["carry_id"]: {"kept": item["test"]["test_id"]}
                                            for item in carried})}


def main(argv: list[str]) -> int:
    from tools import run_workflow
    from tools import workflow_conductor as wc

    script = json.loads(os.environ["FAKE_LEAF_SCRIPT"])
    reviews: dict[str, list[str]] = script.get("reviews", {})
    confirms: dict[str, list[Any]] = script.get("confirms", {})
    bundles: dict[str, list[str]] = script.get("bundles", {})
    contracts: dict[str, list[str]] = script.get("contracts", {})
    disputes: dict[str, list[Any]] = script.get("disputes", {})
    dispute_decisions: dict[str, list[Any]] = script.get("dispute_decisions", {})
    verifies: dict[str, list[str]] = script.get("verifies", {})
    current: dict[str, Any] = {}
    spawn_turn = wc.Conductor._spawn_workshop_turn
    launch_leaf = wc.Conductor.spawn_leaf

    def turn(self, refs, request, entry, lineage, **kw):  # type: ignore[no-untyped-def]
        current.update(node=refs.node_key, tree=Path(lineage.paths.tree),
                       step=f"{kw['phase']}.{kw['substep']}",
                       offered=request.get("repair_reason") == wc.FAILED_TEST_REPAIR_REASON)
        return spawn_turn(self, refs, request, entry, lineage, **kw)

    def spawn_leaf(self, prompt, env, entry=None, **kw):  # type: ignore[no-untyped-def]
        config = kw.get("mcp_config_json")
        url = json.loads(config)["mcpServers"]["wrapper"]["url"] if config else None
        # What the leaf finds in its tree when it starts, for the rows that ask.
        print("[fake tree]", current["node"], current["step"], json.dumps(sorted(
            path.relative_to(current["tree"]).as_posix()
            for path in current["tree"].rglob("*") if path.is_file())), flush=True)
        if script.get("real_leaves"):
            seeded = _answered(current["step"], current["node"], script,
                               current["offered"])
            print("[seeded leaf]" if seeded else "[real leaf]", current["node"],
                  current["step"], kw["child_arid"], flush=True)
            if not seeded:
                return launch_leaf(self, prompt, env, entry, **kw)
        results = reply(current["step"], current["node"], current["tree"], url,
                        reviews.get(current["node"], []),
                        script.get("append", {}).get(current["node"], ""),
                        confirms.setdefault(current["node"], []),
                        bundles.setdefault(current["node"], []),
                        contracts.setdefault(current["node"], []),
                        disputes.setdefault(current["node"], []),
                        dispute_decisions.setdefault(current["node"], []),
                        current["offered"],
                        verifies.setdefault(current["node"], []),
                        routing=bool(script.get("fixture_cache")))
        own = script.get("own_driver", {}).get(current["node"])
        if own and current["step"] == "generate.generate":
            # The generator's own test, built and run in its shell: in the launch's own
            # sandbox, as the CLI's shell tool runs a command (issue #816 stage D, C4).
            for name, text in own["files"].items():
                (current["tree"] / name).write_text(text, encoding="utf-8")
            argv = self._sandboxed_argv(["/bin/sh", "-c", own["command"]], kw["child_arid"],
                                        entry if entry is not None else self.entry_for(None, None))
            done = subprocess.run(argv, cwd=self.repo_root, env=env, check=False, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
            print("[fake own driver]", current["node"], json.dumps(
                {"returncode": done.returncode, "output": done.stdout}), flush=True)
        if current["step"] == "test_contract.dispute":
            # The disputed tests the decider was shown, for the rows that ask.
            print("[fake disputes]", current["node"], json.dumps(json.loads(
                (current["tree"] / "disputes.json").read_text(encoding="utf-8"))), flush=True)
        print("[fake leaf]", current["node"], current["step"],
              [r.get("ok") for r in results], *(["shell"] if kw.get("shell") else []), flush=True)
        if current["step"] == "generate.generate":
            # And the text of every file its tree holds once its operations ran, for the rows
            # that read a file's content (a file that is not text is left out).
            texts: dict[str, str] = {}
            for path in current["tree"].rglob("*"):
                if path.is_file():
                    try:
                        texts[path.relative_to(current["tree"]).as_posix()] = path.read_text(
                            encoding="utf-8")
                    except UnicodeDecodeError:
                        pass
            print("[fake tree text]", current["node"], current["step"], json.dumps(texts),
                  flush=True)
        for result in results:
            if not result.get("ok"):
                print(result, flush=True)
        if entry is not None and entry.provider == "codex_cli":
            scripted_codex.add(kw["child_arid"])
            return wc.ProcResult(0, "done", "")
        return wc.ProcResult(0, json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "result": "done",
            "session_id": kw.get("session_id"), "usage": {}, "num_turns": 1}), "")

    wc.Conductor._spawn_workshop_turn = turn  # type: ignore[method-assign]
    wc.Conductor.spawn_leaf = spawn_leaf  # type: ignore[method-assign]
    #: The scripted codex launches: they have no rollout, and read nothing that could be cut.
    scripted_codex: set[str] = set()
    cut_reads = wc.Conductor._codex_cut_reads

    def scripted_cut_reads(self, turn, child_arid, *a):  # type: ignore[no-untyped-def]
        if child_arid in scripted_codex:
            return [], None
        return cut_reads(self, turn, child_arid, *a)

    wc.Conductor._codex_cut_reads = scripted_cut_reads  # type: ignore[method-assign]
    if script.get("die_after_publication"):
        # The driver dies right after a contract revision is published, before the review
        # that proposed its tests is recorded: the rows that resume from there ask for it.
        publish = wc.Conductor._publish_contract_revision

        def publish_and_die(self, *a, **kw):  # type: ignore[no-untyped-def]
            ir_id = publish(self, *a, **kw)
            print("[fake leaf] driver dies after publishing", ir_id, flush=True)
            os._exit(17)

        wc.Conductor._publish_contract_revision = publish_and_die  # type: ignore[method-assign]
    die_after: dict[str, str] = script.get("die_after", {})
    if "review_fail" in die_after.values():
        # The driver dies right after a source review records a `fail` of a scripted node.
        write_review = wc.Conductor._write_source_review

        def write_review_and_die(self, refs, verdict, **kw):  # type: ignore[no-untyped-def]
            write_review(self, refs, verdict, **kw)
            if (die_after.get(refs.node_key) == "review_fail"
                    and verdict["verification_status"] == "fail"):
                print("[fake leaf] driver dies after a failed review", refs.review_ref,
                      flush=True)
                os._exit(17)

        wc.Conductor._write_source_review = write_review_and_die  # type: ignore[method-assign]
    if "dispute_decided" in die_after.values():
        # ... or right after the host records a dispute's decision, before it acts on it.
        record_decision = wc.Conductor._record_dispute_decision

        def record_and_die(self, refs, key, record):  # type: ignore[no-untyped-def]
            out = record_decision(self, refs, key, record)
            if die_after.get(refs.node_key) == "dispute_decided":
                print("[fake leaf] driver dies after a dispute's decision", key, flush=True)
                os._exit(17)
            return out

        wc.Conductor._record_dispute_decision = record_and_die  # type: ignore[method-assign]
    if "validate_fail" in die_after.values():
        # ... or right after its run records a test it fails.
        execute = wc.Conductor._execute_inproc

        def execute_and_die(self, refs, *a, **kw):  # type: ignore[no-untyped-def]
            out = execute(self, refs, *a, **kw)
            node_dir = self.repo_root / refs.run_node_dir()
            verdict = node_dir / "verdict.json"
            if (die_after.get(refs.node_key) == "validate_fail" and verdict.is_file()
                    and json.loads(verdict.read_text(encoding="utf-8")).get(
                        "self_verdict") == "fail"):
                print("[fake leaf] driver dies after a failed run", refs.run_id, flush=True)
                os._exit(17)
            return out

        wc.Conductor._execute_inproc = execute_and_die  # type: ignore[method-assign]
    def another_run(self, refs, entry):  # type: ignore[no-untyped-def]
        """What another run of the node does over the contract `refs` stands on, as `entry`
        scripts it (`supersede_before_pass`, `publish_before_claim`): a verdict's text publishes
        a revision with its tests; `{"verdict": <text>, "revoke_base": true}` publishes it and
        then revokes the contract it was published over, `"revoke_revision": true` the revision
        itself (`publish_before_claim` also reads
        `"refuse_rebase": <text>`: the static gate then refuses this run's tests rebased onto
        it with that finding); `"rederive"` certifies a re-derived
        base under the same key (a copy of the contract with no `revision_of`)."""
        import copy

        import yaml

        from tools.orchestration_runtime import _revoke_stage_meta, _stamp_certification
        if entry == "rederive":
            base = self.repo_root / refs.ir_ref
            meta = json.loads((base / "ir_meta.json").read_text(encoding="utf-8"))
            safe = refs.ir_ref.split("/")[2]
            seq = self._mint_dir(self.repo_root / "workspace" / "ir" / safe,
                                 f"{wc._slug_of(refs.spec_id)}_{wc._today()}")
            ir_id = f"{wc._slug_of(refs.spec_id)}_{wc._today()}_{seq}"
            rel = f"workspace/ir/{safe}/{ir_id}"
            for name in ("spec.ir.yaml", "dependency_graph.json", "dependency_surface.json"):
                if (base / name).is_file():
                    shutil.copy2(base / name, self.repo_root / rel / name)
            (self.repo_root / rel / "ir_meta.json").write_text(json.dumps({
                **{k: v for k, v in meta.items() if k not in (
                    "artifact_hashes", "output_hash", "derivation_key", "derivation_inputs",
                    "derivation_transformation", "revision_of", "revision_of_hash",
                    "review_tests")},
                "ir_id": ir_id}), encoding="utf-8")
            _stamp_certification(
                self.repo_root, step="test_contract",
                required_outputs=[f"{rel}/spec.ir.yaml", f"{rel}/ir_meta.json"],
                derivation={"derivation_key": meta["derivation_key"],
                            "derivation_inputs": meta["derivation_inputs"],
                            "transformation": meta["derivation_transformation"]})
            print("[fake leaf] another run re-derived", ir_id, flush=True)
            return
        verdict = entry["verdict"] if isinstance(entry, dict) else entry
        tested = json.loads(verdict)["tested_findings"]
        base = yaml.safe_load((self.repo_root / refs.ir_ref / "spec.ir.yaml").read_text(
            encoding="utf-8"))
        # Another run reserves in its own orchestration: this run's reservation stays.
        self.reserve_root = lambda *_a, **_k: {}  # type: ignore[method-assign]
        try:
            ir_id = self._publish_contract_revision(
                copy.copy(refs), self._contract_with_review_tests(base, tested),
                {"tested_findings": tested},
                [{"confirm_agent_run_id": "another run"}] * len(tested))
        finally:
            del self.reserve_root
        print("[fake leaf] another run published", ir_id, flush=True)
        if isinstance(entry, dict) and entry.get("revoke_base"):
            _revoke_stage_meta(self.repo_root, self.repo_root / refs.ir_ref / "ir_meta.json",
                               reason="another run", trigger_agent_run_id="another run")
            print("[fake leaf] another run revoked", refs.ir_id, flush=True)
        if isinstance(entry, dict) and entry.get("revoke_revision"):
            _revoke_stage_meta(self.repo_root, self.repo_root / refs.ir_ref.rsplit("/", 1)[0]
                               / ir_id / "ir_meta.json",
                               reason="another run", trigger_agent_run_id="another run")
            print("[fake leaf] another run revoked", ir_id, flush=True)

    if script.get("supersede_before_pass"):
        # Just before `set-status pass`, another run of a scripted node acts on the IR this
        # chain stands on (`another_run`; as another target's source review does), and the real
        # runtime then answers the pre-pass asks.
        superseded = wc.Conductor._superseded_ir_detail

        def supersede_then_ask(self, refs, phases):  # type: ignore[no-untyped-def]
            entry = script["supersede_before_pass"].get(refs.node_key)
            if isinstance(entry, list):
                # One entry per pre-pass, in order (issue #816 stage D-2, C5 trial 2).
                if entry:
                    another_run(self, refs, entry.pop(0))
            elif entry and not current.get("superseded"):
                current["superseded"] = True
                another_run(self, refs, entry)
            return superseded(self, refs, phases)

        wc.Conductor._superseded_ir_detail = supersede_then_ask  # type: ignore[method-assign]
    if script.get("act_before_phase"):
        # Just before a phase of a scripted node starts (`[phase, entry]`), another run of it
        # acts on the contract this run stands on (`another_run`, issue #816 W-5b).
        run_phase = wc.Conductor.run_phase

        def act_then_run(self, refs, phase, *a, **kw):  # type: ignore[no-untyped-def]
            scripted = script["act_before_phase"].get(refs.node_key)
            if scripted and scripted[0] == phase and not current.get("acted_before"):
                current["acted_before"] = True
                another_run(self, refs, scripted[1])
            return run_phase(self, refs, phase, *a, **kw)

        wc.Conductor.run_phase = act_then_run  # type: ignore[method-assign]
    if script.get("die_before_phase"):
        # The driver dies just before a phase of a scripted node starts, as a stopped run does
        # (issue #816 stage D-2, C5 trial 4: a target stopped after its source review).
        run_before_death = wc.Conductor.run_phase

        def die_then_run(self, refs, phase, *a, **kw):  # type: ignore[no-untyped-def]
            if script["die_before_phase"].get(refs.node_key) == phase:
                print("[fake leaf] driver dies before", phase, flush=True)
                os._exit(17)
            return run_before_death(self, refs, phase, *a, **kw)

        wc.Conductor.run_phase = die_then_run  # type: ignore[method-assign]
    if script.get("publish_before_claim"):
        # Just before this run's source review publishes its tests (before the publication takes
        # the compile claim), another run of a scripted node acts on the contract the review
        # was written against (`another_run`, issue #816 W-5b).
        publish_contract = wc.Conductor._publish_contract_revision

        def act_then_publish(self, refs, *a, **kw):  # type: ignore[no-untyped-def]
            entry = script["publish_before_claim"].get(refs.node_key)
            if not (entry and not current.get("published_before")):
                return publish_contract(self, refs, *a, **kw)
            if entry == "die":
                print("[fake leaf] driver dies before publishing", flush=True)
                os._exit(17)
            current["published_before"] = True
            another_run(self, refs, entry)
            refusal = entry.get("refuse_rebase") if isinstance(entry, dict) else None
            if refusal is None:
                return publish_contract(self, refs, *a, **kw)
            # The static gate refuses the tests rebased onto the other run's revision (the gate's
            # one call inside the publication), as it would a renamed id it does not accept.
            static = wc.Conductor._revision_static_violations
            wc.Conductor._revision_static_violations = (  # type: ignore[method-assign]
                lambda *_a, **_k: [refusal])
            try:
                return publish_contract(self, refs, *a, **kw)
            finally:
                wc.Conductor._revision_static_violations = static  # type: ignore[method-assign]

        wc.Conductor._publish_contract_revision = act_then_publish  # type: ignore[method-assign]
    defect = script.get("driver_defect")
    if defect:
        # The host's driver renderer, with a defect (issue #816 stage D, C4): `text` is written
        # as lines just before the first line holding `before` (at the end without it), into
        # every driver rendered from an IR whose JSON holds `when` (into every one without it).
        from tools import host_render
        render = host_render.render_runner

        def render_with_defect(language, ir, *a, **kw):  # type: ignore[no-untyped-def]
            text = render(language, ir, *a, **kw)
            if defect.get("when") and defect["when"] not in json.dumps(ir):
                return text
            at = text.rfind("\n", 0, text.index(defect["before"])) + 1 \
                if defect.get("before") else len(text)
            return text[:at] + defect["text"] + "\n" + text[at:]

        host_render.render_runner = render_with_defect
    trace = script.get("trace_runs")
    if trace:
        # Every process the host starts through the build runtime (issue #816 stage D, C1), as
        # it starts: its argv and confinement, its whole environment, and the text of every file
        # under a directory it is handed (its working directory, a path on its argv, a bind of
        # its confinement), one JSON line each to `trace`. Every handed directory, inside the
        # Project or not (a staged copy of the contract in `/tmp` is as much a leak as the
        # node's spec directory), but the fixed roots a confinement head binds for every run:
        # the system's (`_runtime_ro_bind_paths`) and the install roots of the target's build
        # tool and compiler. Those are found here from the target profile, not taken from the
        # roots the host hands a run, so a judging directory the host added to them is scanned.
        # A launcher's or a library's directories are not skipped: the traced target declares
        # neither, and a directory of theirs a run is handed is scanned like any other.
        from tools import build_runtime, orchestration_runtime
        from tools.target_profile import load_target_profile
        run_command = build_runtime._run_command
        target = load_target_profile(Path.cwd(), argv[argv.index("--target") + 1])
        executables = [
            build_runtime.build_system_executable(str(target.toolchain["build_system"])),
            wc.build_compiler({"backend": target.parallel_backend,
                               "compiler": str(target.toolchain.get("compiler") or ""),
                               "language": str(target.toolchain["language"])})]
        fixed = [Path(p).resolve() for p in (
            *orchestration_runtime._runtime_ro_bind_paths(),
            *orchestration_runtime.wrapper_toolchain_ro_roots(executables, Path.cwd()))]

        def handed(command, cwd, prefix):  # type: ignore[no-untyped-def]
            roots = {Path(cwd)}
            # A `--tmpfs`, `--proc` or `--dev` target is a mount point the run sees fresh, and a
            # `--setenv` value is in the traced environment: neither is a directory handed.
            words = [*command, *(w for i, w in enumerate(prefix) if not (
                (i and prefix[i - 1] in ("--tmpfs", "--proc", "--dev"))
                or (i > 1 and prefix[i - 2] == "--setenv")))]
            for word in words:
                path = Path(word)
                if path.is_absolute() and path.exists():
                    roots.add(path if path.is_dir() else path.parent)
            files = {}
            for root in roots:
                resolved = root.resolve()
                if any(resolved.is_relative_to(f) for f in fixed):
                    continue
                for f in sorted(root.rglob("*")):
                    if f.is_file() and f.stat().st_size < 4 << 20:
                        files[str(f)] = f.read_bytes().decode("utf-8", errors="replace")
            return files

        def traced(command, cwd, tool_name, timeout_sec, env, *a, **kw):  # type: ignore[no-untyped-def]
            prefix = list(kw.get("sandbox_argv_prefix") or (a[3] if len(a) > 3 else None) or [])
            with open(trace, "a", encoding="utf-8") as out:
                out.write(json.dumps({"tool_name": tool_name, "command": command, "cwd": cwd,
                                      "sandbox_argv_prefix": prefix,
                                      "env": {**os.environ, **(env or {})},
                                      "files": handed(command, cwd, prefix)}) + "\n")
            return run_command(command, cwd, tool_name, timeout_sec, env, *a, **kw)

        build_runtime._run_command = traced
    if script.get("versions"):
        # A transformation version of the leaf contract changed in this run's process, as after
        # a framework upgrade (issue #816 stage D-2, C5 trial 8): the keys read it lazily. The
        # host CLI computes keys too, so its calls must go to the worker, which sets the same
        # (`fake_leaf_runtime.apply_versions`).
        from tools.tests.fake_leaf_runtime import apply_versions
        assert script.get("fixture_cache") or script.get("reuse_host_interpreter"), "versions"
        apply_versions()
    cache = script.get("fixture_cache")
    if cache:
        from tools import build_runtime
        from tools.tests.fake_leaf_build import reuse_builds
        build_runtime.tool_compile_project = reuse_builds(
            build_runtime.tool_compile_project, Path(cache))
    if cache or script.get("reuse_host_interpreter"):
        from tools.tests.fake_leaf_runtime import (
            reuse_fixture_yaml,
            reuse_host_interpreter,
        )
        with reuse_fixture_yaml(), reuse_host_interpreter(routing=bool(cache)):
            return run_workflow.main(argv)
    return run_workflow.main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
