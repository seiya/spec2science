"""Tests for tools/workshop_tree.py and the host-side half of tools/workshop_wrapper.py.

The work tree of a `workshop leaf` lineage (issue #534 PR-1): seeding and the reserved names,
the lineage record and its two bounds, the assembly of `bundle.yaml` into a bundle document
(containment, symlinks, missing / directory / non-UTF-8 targets — each a finding, never a raise),
the snapshot (no seed copied back, no link followed) and the cold-reuse seed. The wrapper's runs
under a real sandbox are `test_bwrap_simulation.WorkshopWrapperSandboxTests`.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tools import workshop_tree as wt
from tools import workshop_wrapper as ww

_SEEDS = {
    "spec.ir.yaml": ("meta: {}\ncase:\n  test_case_set:\n  - case_id: c1\n"
                     "  - case_id: c2\n"),
    "tests.md": "# tests\n",
    "CONTRACT.md": "contract\n",
    "x_runner.f90": "program r\nend program r\n",
}
_CONTROL = "Makefile"


class _LineageCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.paths = wt.LineagePaths(
            homes_root=base / "homes", orchestration_id="orch_1", lineage_id="arid-1",
            orchestration_dir=base / "repo" / "workspace" / "orchestrations" / "orch_1")
        self.paths.home.mkdir(parents=True, mode=0o700)
        self.paths.make_work_dirs()
        self.seed_names = wt.seed_tree(self.paths, _SEEDS)
        self.reserved = wt.reserved_tree_names(self.seed_names, _CONTROL)
        wt.write_lineage_record(self.paths, node_key="component/x@0.1.0",
                              started_at_utc="2026-10-23T00:00:00Z")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, text: str | bytes) -> Path:
        path = self.paths.tree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def manifest(self, *logical: str, extra: str = "") -> None:
        files = "".join(f"  - logical_path: {p}\n    role: model\n" for p in logical)
        self.write(wt.BUNDLE_MANIFEST_NAME, f"schema_version: 1.2.0\nfiles:\n{files}{extra}")


class LineagePathsTests(unittest.TestCase):
    def test_paths_are_under_the_home_and_the_record_dir(self) -> None:
        p = wt.LineagePaths(Path("/h"), "orch_1", "arid-1", Path("/r/ws/orch_1"))
        self.assertEqual(p.home, Path("/h/orch_1/claude/arid-1"))
        self.assertEqual(
            [p.config, p.tree, p.staged_obj, p.staged_bin, p.syntax, p.snapshot],
            [p.home / n for n in ("config", "tree", "staged/obj", "staged/bin", "syntax",
                                  "snapshot")])
        self.assertEqual(p.record_json, Path("/r/ws/orch_1/workshop/arid-1/workshop_lineage.json"))
        self.assertEqual(p.command_log.parent, p.wrapper_calls.parent)

    def test_an_id_that_is_not_a_plain_token_is_refused(self) -> None:
        for bad in ("../x", "a/b", "", "a b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    wt.LineagePaths(Path("/h"), "orch_1", bad, Path("/r"))

    def test_work_dirs_need_an_existing_home(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            p = wt.LineagePaths(Path(t), "o", "l", Path(t) / "rec")
            with self.assertRaisesRegex(ValueError, "does not exist"):
                p.make_work_dirs()


class SeedTests(_LineageCase):
    def test_seeds_land_and_their_names_are_reserved(self) -> None:
        self.assertEqual(self.seed_names, tuple(sorted(_SEEDS)))
        self.assertEqual((self.paths.tree / "tests.md").read_text(), "# tests\n")
        self.assertEqual(self.reserved,
                         frozenset(_SEEDS) | {_CONTROL, wt.BUNDLE_MANIFEST_NAME})

    def test_a_tree_that_is_not_empty_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "not empty"):
            wt.seed_tree(self.paths, {"other.md": "x"})

    def test_a_seed_name_that_escapes_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            p = wt.LineagePaths(Path(t), "o", "l", Path(t) / "rec")
            p.home.mkdir(parents=True)
            for bad in ("../x", "/abs", "a//b", "./a"):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        wt.seed_tree(p, {bad: "x"})


class LineageRecordTests(_LineageCase):
    def test_a_lineage_record_is_created_once(self) -> None:
        with self.assertRaisesRegex(ValueError, "already exists"):
            wt.write_lineage_record(self.paths, node_key="n", started_at_utc="t")

    def test_the_counter_stops_at_the_cap_persists_and_ends_the_lineage(self) -> None:
        self.assertTrue(wt.count_wrapper_call(self.paths, 2))
        self.assertTrue(wt.count_wrapper_call(self.paths, 2))
        self.assertEqual(wt.read_lineage_record(self.paths)["wrapper_calls_used"], 2)
        self.assertFalse(wt.count_wrapper_call(self.paths, 2))
        doc = wt.read_lineage_record(self.paths)
        self.assertEqual((doc["wrapper_calls_used"], doc["ended_by"]), (2, "max_wrapper_calls"))
        # An ended lineage refuses every later call, whatever the cap.
        self.assertFalse(wt.count_wrapper_call(self.paths, 100))

    def test_the_counter_is_atomic_across_threads(self) -> None:
        results: list[bool] = []
        lock = threading.Lock()

        def call() -> None:
            ok = wt.count_wrapper_call(self.paths, 25)
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=call) for _ in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(True), 25)
        self.assertEqual(wt.read_lineage_record(self.paths)["wrapper_calls_used"], 25)

    def test_the_first_reason_a_lineage_ended_stands(self) -> None:
        self.assertEqual(wt.end_lineage(self.paths, "lineage_timeout"), "lineage_timeout")
        self.assertEqual(wt.end_lineage(self.paths, "leaf_exit"), "lineage_timeout")
        with self.assertRaises(ValueError):
            wt.end_lineage(self.paths, "bored")

    def test_a_bad_cap_is_refused(self) -> None:
        for bad in (0, -1, True, "3"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    wt.count_wrapper_call(self.paths, bad)


class AssemblyTests(_LineageCase):
    def assemble(self):
        return wt.assemble_bundle_document(self.paths.tree, self.reserved)

    def assertFailure(self, result, category: str, *needles: str) -> None:
        self.assertIsInstance(result, wt.AssemblyFailure)
        self.assertEqual(result.category, category, result.findings)
        for needle in needles:
            self.assertIn(needle, result.findings)

    def test_no_manifest_is_workshop_tree_empty(self) -> None:
        self.assertFailure(self.assemble(), wt.WORKSHOP_TREE_EMPTY, "bundle.yaml")

    def test_content_is_read_from_the_named_files(self) -> None:
        self.write("x_model.f90", "module x\nend module x\n")
        self.write("sub/x_helper.f90", "module h\nend module h\n")
        self.manifest("x_model.f90", "sub/x_helper.f90")
        doc = self.assemble()
        self.assertIsInstance(doc, dict)
        self.assertEqual([f["content"] for f in doc["files"]],
                         ["module x\nend module x\n", "module h\nend module h\n"])
        # Assembly does not write into the tree.
        self.assertNotIn("content", (self.paths.tree / "bundle.yaml").read_text())

    def test_every_unreadable_target_is_a_finding_and_nothing_raises(self) -> None:
        outside = Path(self._tmp.name) / "outside.f90"
        outside.write_text("secret\n")
        (self.paths.tree / "link_out.f90").symlink_to(outside)
        self.write("real.f90", "x\n")
        (self.paths.tree / "link_in.f90").symlink_to(self.paths.tree / "real.f90")
        (self.paths.tree / "linkdir").symlink_to(self.paths.tree)
        (self.paths.tree / "adir.f90").mkdir()
        self.write("latin.f90", b"\xff\xfe x\n")
        self.manifest("missing.f90", "adir.f90", "latin.f90", "link_out.f90", "link_in.f90",
                      "linkdir/real.f90", "../escape.f90", "/abs.f90", "tests.md", "Makefile",
                      "real.f90")
        self.assertFailure(
            self.assemble(), wt.BUNDLE_SCHEMA_VIOLATION,
            "files[0]: missing.f90 does not exist",
            "files[1]: adir.f90 is not a regular file",
            "files[2]: latin.f90 is not UTF-8",
            "files[3]: link_out.f90 is reached through a symbolic link",
            "files[4]: link_in.f90 is reached through a symbolic link",
            "files[5]: linkdir/real.f90 is reached through a symbolic link",
            "files[6]: logical_path '../escape.f90'",
            "files[7]: logical_path '/abs.f90'",
            "files[8]: logical_path 'tests.md' names a host-placed tree file",
            "files[9]: logical_path 'Makefile' names a host-placed tree file")
        self.assertNotIn("files[10]", self.assemble().findings)

    def test_a_manifest_carrying_content_is_refused(self) -> None:
        self.write("x_model.f90", "x\n")
        self.write(wt.BUNDLE_MANIFEST_NAME,
                   "files:\n  - logical_path: x_model.f90\n    content: inline\n")
        self.assertFailure(self.assemble(), wt.BUNDLE_SCHEMA_VIOLATION, "must not carry content")

    def test_a_manifest_that_is_not_a_mapping_or_not_yaml_is_refused(self) -> None:
        for text, needle in (("- a\n- b\n", "must be a mapping"),
                             ("files: [\n", "not valid YAML"),
                             ("when: 2026-10-23\n", "not a JSON value")):
            with self.subTest(text=text):
                self.write(wt.BUNDLE_MANIFEST_NAME, text)
                self.assertFailure(self.assemble(), wt.BUNDLE_SCHEMA_VIOLATION, needle)
        self.write(wt.BUNDLE_MANIFEST_NAME, b"\xff\n")
        self.assertFailure(self.assemble(), wt.BUNDLE_SCHEMA_VIOLATION, "not UTF-8")

    def test_a_manifest_no_reader_anticipated_is_a_finding(self) -> None:
        deep = "a: " + "[" * 5000 + "]" * 5000 + "\n"
        for text in ('files:\n  - logical_path: "a\\0b.f90"\n',
                     'files:\n  - logical_path: "\\ud800.f90"\n', deep):
            with self.subTest(text=text[:40]):
                self.write(wt.BUNDLE_MANIFEST_NAME, text)
                self.assertFailure(self.assemble(), wt.BUNDLE_SCHEMA_VIOLATION)

    def test_a_symlinked_manifest_is_refused(self) -> None:
        target = Path(self._tmp.name) / "m.yaml"
        target.write_text("files: []\n")
        (self.paths.tree / wt.BUNDLE_MANIFEST_NAME).symlink_to(target)
        self.assertFailure(self.assemble(), wt.BUNDLE_SCHEMA_VIOLATION, "symbolic link")

    def test_a_document_without_files_goes_on_to_the_contract(self) -> None:
        self.write(wt.BUNDLE_MANIFEST_NAME, "schema_version: 1.2.0\n")
        self.assertEqual(self.assemble(), {"schema_version": "1.2.0"})


class SnapshotTests(_LineageCase):
    def test_the_snapshot_copies_leaf_files_only(self) -> None:
        self.write("x_model.f90", "m\n")
        self.write("notes/CLAUDE.md", "note\n")
        self.manifest("x_model.f90")
        self.write("tests.md", "edited by the leaf\n")  # an edited seed
        self.write(_CONTROL, "derived\n")
        outside = Path(self._tmp.name) / "o.txt"
        outside.write_text("o")
        (self.paths.tree / "ln").symlink_to(outside)
        out = wt.snapshot_tree(self.paths, self.reserved)
        self.assertEqual(out["copied"], ["bundle.yaml", "notes/CLAUDE.md", "x_model.f90"])
        self.assertEqual(out["links_refused"], ["ln"])
        names = sorted(p.relative_to(self.paths.snapshot).as_posix()
                       for p in self.paths.snapshot.rglob("*") if p.is_file())
        self.assertEqual(names, out["copied"])
        # The snapshot is assembled like the tree.
        self.assertIsInstance(
            wt.assemble_bundle_document(self.paths.snapshot, self.reserved), dict)

    def test_a_cold_reuse_seed_takes_the_snapshot_but_not_its_seeds(self) -> None:
        self.write("x_model.f90", "m\n")
        self.manifest("x_model.f90")
        wt.snapshot_tree(self.paths, self.reserved)
        # A seed name planted in the old snapshot by hand is still not copied.
        (self.paths.snapshot / "tests.md").write_text("stale\n")
        new = wt.LineagePaths(self.paths.homes_root, "orch_1", "arid-2",
                              self.paths.orchestration_dir)
        new.home.mkdir(parents=True)
        new.make_work_dirs()
        wt.seed_tree(new, {**_SEEDS, "tests.md": "fresh\n"})
        copied = wt.seed_from_snapshot(new, self.paths, self.reserved)
        self.assertEqual(copied, ["bundle.yaml", "x_model.f90"])
        self.assertEqual((new.tree / "tests.md").read_text(), "fresh\n")

    def test_a_cold_reuse_seed_does_not_overwrite_what_the_new_tree_holds(self) -> None:
        self.write("x_model.f90", "old\n")
        wt.snapshot_tree(self.paths, self.reserved)
        new = wt.LineagePaths(self.paths.homes_root, "orch_1", "arid-3",
                              self.paths.orchestration_dir)
        new.home.mkdir(parents=True)
        new.make_work_dirs()
        wt.seed_tree(new, {"x_model.f90": "new\n"})
        self.assertEqual(wt.seed_from_snapshot(new, self.paths, set()), [])
        self.assertEqual((new.tree / "x_model.f90").read_text(), "new\n")

    def test_the_snapshot_is_emptied_first_and_lists_linked_dirs(self) -> None:
        (self.paths.snapshot / "stale.f90").write_text("from a previous copy\n")
        (self.paths.tree / "dirlink").symlink_to(Path(self._tmp.name))
        self.write("x_model.f90", "m\n")
        out = wt.snapshot_tree(self.paths, self.reserved)
        self.assertFalse((self.paths.snapshot / "stale.f90").exists())
        self.assertEqual(out["links_refused"], ["dirlink"])
        self.assertFalse((self.paths.snapshot / "dirlink").exists())

    def test_an_unreadable_file_is_refused_not_raised(self) -> None:
        locked = self.write("locked.f90", "x\n")
        locked.chmod(0o000)
        try:
            # The row needs a refusal to observe; a process that reads a mode-000 file (root)
            # has none.
            self.assertFalse(os.access(locked, os.R_OK), "run the suite as a non-root user")
            out = wt.snapshot_tree(self.paths, self.reserved)
        finally:
            locked.chmod(0o644)
        self.assertNotIn("locked.f90", out["copied"])
        self.assertEqual([u.split(":")[0] for u in out["unreadable"]], ["locked.f90"])

    def test_a_file_that_became_a_link_is_refused_at_copy_time(self) -> None:
        # The walk saw a regular file; by the copy it is a link out of the tree (a run of the
        # leaf's own program swapping it). The copy reads through no link, so it is refused.
        outside = Path(self._tmp.name) / "secret.txt"
        outside.write_text("outside\n")
        (self.paths.tree / "swapped.f90").symlink_to(outside)
        copied, refused = wt._copy_files(self.paths.tree, self.paths.snapshot,
                                         [wt.PurePosixPath("swapped.f90")])
        self.assertEqual(copied, [])
        self.assertIn("symbolic link", refused[0])
        self.assertFalse((self.paths.snapshot / "swapped.f90").exists())


class HostFileWriteTests(_LineageCase):
    def test_the_control_file_is_written_in_the_tree_never_through_a_link(self) -> None:
        victim = Path(self._tmp.name) / "victim.txt"
        victim.write_text("untouched\n")
        (self.paths.tree / _CONTROL).symlink_to(victim)
        wt.write_host_file(self.paths.tree, _CONTROL, "rendered\n")
        self.assertEqual(victim.read_text(), "untouched\n")
        self.assertFalse((self.paths.tree / _CONTROL).is_symlink())
        self.assertEqual((self.paths.tree / _CONTROL).read_text(), "rendered\n")

    def test_a_directory_at_the_name_is_replaced(self) -> None:
        (self.paths.tree / _CONTROL).mkdir()
        wt.write_host_file(self.paths.tree, _CONTROL, "rendered\n")
        self.assertEqual((self.paths.tree / _CONTROL).read_text(), "rendered\n")


def _count_in_child(args) -> int:
    homes, orch_dir, cap, n = args
    paths = wt.LineagePaths(Path(homes), "orch_1", "arid-1", Path(orch_dir))
    return sum(wt.count_wrapper_call(paths, cap) for _ in range(n))


class CrossProcessCounterTests(_LineageCase):
    def test_the_counter_is_exclusive_across_processes(self) -> None:
        # The thread lock is per process; the file lock is what serializes a second process
        # serving the same lineage.
        import multiprocessing

        ctx = multiprocessing.get_context("fork")
        args = (str(self.paths.homes_root), str(self.paths.orchestration_dir), 60, 20)
        with ctx.Pool(6) as pool:
            granted = sum(pool.map(_count_in_child, [args] * 6))
        doc = wt.read_lineage_record(self.paths)
        self.assertEqual((granted, doc["wrapper_calls_used"], doc["ended_by"]),
                         (60, 60, "max_wrapper_calls"))


def _context(paths: wt.LineagePaths, reserved, **over) -> ww.WrapperContext:
    fields = dict(
        paths=paths, repo_root=Path("/nonexistent-checkout"), orchestration_id="orch_1",
        agent_run_id="arid-1", reserved_names=reserved, control_file_basename=_CONTROL,
        violations=lambda doc: None, build_graph=lambda doc: {"compile_units": []},
        render_control_file=lambda *, graph: "all:\n", closure_file_names=(),
        seed_names=tuple(sorted(_SEEDS)), run_raw_dirs=(),
        language="fortran", build_system="make", build_overrides=(),
        syntax_compiler="gfortran", syntax_std="f2008", syntax_architecture=None,
        syntax_parallel_backend=None, syntax_staged_suffixes=(".f90",),
        model_basename="x_model.f90", interface_header_basename=None,
        launch_argv_prefix=(), launch_env=(), run_unavailable=None,
        base_env=tuple(sorted(ww.wrapper_base_env({"PATH": "/usr/bin:/bin"}).items())),
        toolchain_ro_roots=(), max_wrapper_calls=5, lineage_deadline=time.time() + 600)
    fields.update(over)
    return ww.WrapperContext(**fields)


class WrapperBoundsAndDeriveTests(_LineageCase):
    """The wrapper's bookkeeping and its host-side operation. The sandboxed ones run under real
    bwrap in `test_bwrap_simulation`."""

    def test_every_operation_reads_the_host_s_seeds_not_the_leaf_s_edits(self) -> None:
        """Issue #534 PR-3: the frozen seed texts are written back before an operation, so a
        seed the leaf edited (the runner, `spec.ir.yaml`) is not what the operation reads; a
        seed left out of `seed_texts` (the contract copy) is left alone. Not re-placed for a
        refused call."""
        texts = tuple(sorted((n, t) for n, t in _SEEDS.items() if n != "CONTRACT.md"))
        ctx = _context(self.paths, self.reserved, seed_texts=texts)
        for name in _SEEDS:
            (self.paths.tree / name).write_text("edited by the leaf\n")
        (self.paths.tree / "x_runner.f90").unlink()
        (self.paths.tree / "x_runner.f90").symlink_to(self.paths.tree / "tests.md")
        ww.run_wrapper_op(ctx, "derive")
        for name, text in texts:
            self.assertFalse((self.paths.tree / name).is_symlink(), name)
            self.assertEqual((self.paths.tree / name).read_text(), text, name)
        self.assertEqual((self.paths.tree / "CONTRACT.md").read_text(), "edited by the leaf\n")
        wt.end_lineage(self.paths, "leaf_exit")
        (self.paths.tree / "tests.md").write_text("edited again\n")
        self.assertTrue(ww.run_wrapper_op(ctx, "derive")["ended"])
        self.assertEqual((self.paths.tree / "tests.md").read_text(), "edited again\n")

    def test_every_call_is_counted_and_the_cap_ends_the_lineage(self) -> None:
        ctx = _context(self.paths, self.reserved, max_wrapper_calls=2)
        for _ in range(2):
            self.assertEqual(ww.run_wrapper_op(ctx, "derive")["category"],
                             wt.WORKSHOP_TREE_EMPTY)
        refused = ww.run_wrapper_op(ctx, "derive")
        self.assertEqual((refused["ok"], refused["category"], refused["ended"]),
                         (False, ww.CATEGORY_MAX_WRAPPER_CALLS, True))
        self.assertEqual(wt.read_lineage_record(self.paths)["ended_by"], "max_wrapper_calls")
        # The count persists: a second launch's context over the same record is refused too.
        second = _context(self.paths, self.reserved, agent_run_id="arid-2",
                          max_wrapper_calls=2)
        self.assertEqual(ww.run_wrapper_op(second, "syntax_check")["category"],
                         ww.CATEGORY_MAX_WRAPPER_CALLS)
        other = wt.LineagePaths(self.paths.homes_root, "orch_1", "arid-9",
                                self.paths.orchestration_dir)
        other.home.mkdir(parents=True)
        other.make_work_dirs()
        wt.write_lineage_record(other, node_key="n", started_at_utc="t")
        wt.end_lineage(other, "leaf_exit")
        self.assertEqual(ww.run_wrapper_op(_context(other, self.reserved), "syntax_check")["category"],
                         ww.CATEGORY_LINEAGE_ENDED)

    def test_the_lineage_deadline_ends_the_lineage_without_counting(self) -> None:
        ctx = _context(self.paths, self.reserved, lineage_deadline=time.time() - 1)
        refused = ww.run_wrapper_op(ctx, "compile")
        self.assertEqual((refused["category"], refused["ended"]),
                         (ww.CATEGORY_LINEAGE_TIMEOUT, True))
        doc = wt.read_lineage_record(self.paths)
        self.assertEqual((doc["ended_by"], doc["wrapper_calls_used"]), ("lineage_timeout", 0))

    def test_an_unknown_operation_is_refused_uncounted(self) -> None:
        ctx = _context(self.paths, self.reserved)
        self.assertEqual(ww.run_wrapper_op(ctx, "shell")["category"],
                         ww.CATEGORY_BAD_ARGUMENTS)
        self.assertEqual(wt.read_lineage_record(self.paths)["wrapper_calls_used"], 0)

    def test_derive_writes_the_control_file_and_logs(self) -> None:
        self.write("x_model.f90", "m\n")
        self.manifest("x_model.f90")
        seen: list[dict] = []
        ctx = _context(self.paths, self.reserved,
                       violations=lambda doc: seen.append(doc) or None,
                       render_control_file=lambda *, graph: "rendered\n")
        out = ww.run_wrapper_op(ctx, "derive")
        self.assertEqual(out, {"ok": True, "control_file": _CONTROL, "files": ["x_model.f90"]})
        self.assertEqual(seen[0]["files"][0]["content"], "m\n")
        self.assertEqual((self.paths.tree / _CONTROL).read_text(), "rendered\n")
        entry = json.loads(self.paths.command_log.read_text().splitlines()[-1])
        self.assertEqual((entry["tool_name"], entry["ok"], entry["agent_run_id"]),
                         ("derive", True, "arid-1"))

    def test_derive_reports_the_contract_and_writes_nothing(self) -> None:
        self.write("x_model.f90", "m\n")
        self.manifest("x_model.f90")
        ctx = _context(self.paths, self.reserved,
                       violations=lambda doc: ("bundle_capability_unsatisfied", "no such"))
        out = ww.run_wrapper_op(ctx, "derive")
        self.assertEqual(out, {"ok": False, "category": "bundle_capability_unsatisfied",
                               "findings": "no such"})
        self.assertFalse((self.paths.tree / _CONTROL).exists())

    def test_compile_derives_for_itself_and_reports_its_derivation(self) -> None:
        # No `derive` first, and no manifest: compile answers with the assembly's finding.
        ctx = _context(self.paths, self.reserved)
        self.assertEqual(ww.run_wrapper_op(ctx, "compile")["category"], wt.WORKSHOP_TREE_EMPTY)
        self.write("x_model.f90", "m\n")
        self.manifest("x_model.f90")
        bad = _context(self.paths, self.reserved, violations=lambda doc: ("bundle_x", "why"))
        self.assertEqual(ww.run_wrapper_op(bad, "compile"),
                         {"ok": False, "category": "bundle_x", "findings": "why"})

    def test_run_resolves_every_path_itself(self) -> None:
        """The conductor's own (unsandboxed) process opens `cases_file`: a path out of the tree
        is refused before anything starts, and a link in the tree is not followed (the case
        file reached through it contributes no case id)."""
        from unittest import mock

        (self.paths.staged_bin / "x_runner").write_text("#!/bin/sh\n")
        (self.paths.staged_bin / "x_runner").chmod(0o755)
        outside = Path(self._tmp.name) / "cases.yaml"
        outside.write_text("case:\n  test_case_set:\n  - case_id: c_outside\n")
        (self.paths.tree / "ln.yaml").symlink_to(outside)
        ctx = _context(self.paths, self.reserved, max_wrapper_calls=100,
                       seed_texts=((ww.SEEDED_IR_NAME, _SEEDS[ww.SEEDED_IR_NAME]),))
        calls: list[dict] = []

        def record(args):
            calls.append(dict(args))
            return {"ok": True, "return_code": 0, "stdout": "", "stderr": ""}

        bad = [
            {"binary": "x_runner", "cases_file": "../../cases.yaml"},
            {"binary": "x_runner", "cases_file": "/etc/passwd"},
        ]
        with mock.patch("tools.build_runtime.tool_run_program", record):
            for args in bad:
                with self.subTest(args=args):
                    self.assertEqual(ww.run_wrapper_op(ctx, "run", args)["category"],
                                     ww.CATEGORY_BAD_ARGUMENTS)
            self.assertEqual(calls, [])
            ww.run_wrapper_op(ctx, "run", {"binary": "x_runner", "cases_file": "ln.yaml"})
        self.assertNotIn("c_outside", calls[0]["command"])

    def test_run_on_a_host_that_cannot_run_the_target_says_so(self) -> None:
        ctx = _context(self.paths, self.reserved, run_unavailable="no gpu",
                       launch_argv_prefix=None)
        out = ww.run_wrapper_op(ctx, "run", {"binary": "x"})
        self.assertEqual((out["category"], out["findings"]), (ww.CATEGORY_RUN_UNAVAILABLE,
                                                               "no gpu"))

    def test_a_failure_inside_an_operation_is_feedback(self) -> None:
        def boom(doc):
            raise KeyError("x")
        self.write("x_model.f90", "m\n")
        self.manifest("x_model.f90")
        out = ww.run_wrapper_op(_context(self.paths, self.reserved, violations=boom), "derive")
        self.assertEqual(out["category"], ww.CATEGORY_WRAPPER_ERROR)

    def test_the_base_env_is_the_hosts_path_on_a_private_tmp(self) -> None:
        env = ww.wrapper_base_env({"PATH": "/a:/b", "SECRET": "x"})
        self.assertEqual(env, {"PATH": "/a:/b", "HOME": "/tmp", "TMPDIR": "/tmp",
                               "LANG": "C.UTF-8"})


class WrapperCallCompositionTests(_LineageCase):
    """What each sandboxed operation hands the build-runtime library, with the library entry
    point replaced by a recorder (the real runs are `test_bwrap_simulation`'s)."""

    def setUp(self) -> None:
        super().setUp()
        self.calls: list[dict] = []

    def recorder(self, result=None):
        def record(args):
            self.calls.append(dict(args))
            if args.get("on_spawn"):
                args["on_spawn"](4242)
            return result or {"ok": True, "return_code": 0, "stdout": "", "stderr": ""}
        return record

    def make_binary(self, name="x_runner"):
        path = self.paths.staged_bin / name
        path.write_text("#!/bin/sh\n")
        path.chmod(0o755)
        return path

    def run_context(self, *, seed_ir: str | None = None, **over) -> ww.WrapperContext:
        """A context a `run` can pass through: the lineage was seeded the IR its case files are
        written from (`_write_case_files`), `_SEEDS`' unless a row names another."""
        text = _SEEDS[ww.SEEDED_IR_NAME] if seed_ir is None else seed_ir
        return _context(self.paths, self.reserved, seed_texts=((ww.SEEDED_IR_NAME, text),),
                        **over)

    def test_a_run_is_bounded_by_the_lineage_time_left(self) -> None:
        from unittest import mock

        self.make_binary()
        ctx = self.run_context(lineage_deadline=time.time() + 30, run_timeout_sec=3600)
        with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
            self.assertTrue(ww.run_wrapper_op(ctx, "run", {"binary": "x_runner"})["ok"])
        self.assertLessEqual(self.calls[0]["timeout_sec"], 30)
        self.assertGreaterEqual(self.calls[0]["timeout_sec"], 25)

    def test_a_run_declares_the_launch_environment_through_the_sandbox(self) -> None:
        from unittest import mock

        self.make_binary()
        ctx = self.run_context(launch_argv_prefix=("launcher", "-n", "2"),
                               launch_env=(("OMP_NUM_THREADS", "4"),))
        with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
            out = ww.run_wrapper_op(ctx, "run", {"binary": "x_runner", "case_ids": ["c1"]})
        self.assertTrue(out["ok"], out)
        call = self.calls[0]
        self.assertEqual(call["env"]["OMP_NUM_THREADS"], "4")
        prefix = call["sandbox_argv_prefix"]
        i = prefix.index("OMP_NUM_THREADS")
        self.assertEqual((prefix[i - 1], prefix[i + 1]), ("--setenv", "4"))
        self.assertEqual(call["command"],
                         ["launcher", "-n", "2", str(self.paths.staged_bin / "x_runner"),
                          "--cases", str(self.paths.tree / "spec.ir.yaml"), "c1"])
        # staged/bin read-only, staged/obj absent.
        self.assertEqual(prefix[prefix.index(str(self.paths.staged_bin.resolve())) - 1],
                         "--ro-bind")
        self.assertNotIn(str(self.paths.staged_obj.resolve()), prefix)

    def test_compile_lists_built_files_only_and_spawns_are_reported(self) -> None:
        from unittest import mock

        self.write(_CONTROL, "a control file the leaf edited\n")
        self.write("x_model.f90", "m\n")
        self.write("scratch_try.f90", "not in the manifest\n")
        self.manifest("x_model.f90")
        self.make_binary("left_by_an_earlier_compile")
        (self.paths.staged_obj / "old.mod").write_text("stale\n")
        (self.paths.staged_closure / "dep_model.f90").write_text("dep\n")
        seen: list[int] = []
        ctx = _context(self.paths, self.reserved, closure_file_names=("dep_model.f90",))
        build = self.recorder()

        def compile_project(args):
            # What the build finds when it starts, then what it leaves.
            root = Path(args["project_dir"])
            self.view = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
            self.control = (root / _CONTROL).read_text()
            self.found = sorted(p.name for p in self.paths.staged_obj.iterdir())
            self.found_bin = sorted(p.name for p in self.paths.staged_bin.iterdir())
            self.make_binary()
            (self.paths.staged_bin / "a_dir").mkdir()
            return build(args)

        with mock.patch("tools.build_runtime.tool_compile_project", compile_project):
            out = ww.run_wrapper_op(ctx, "compile", on_spawn=seen.append)
        # A fresh object directory holding the closure only, and an empty binary directory.
        self.assertEqual((self.found, self.found_bin), (["dep_model.f90"], []))
        self.assertEqual(out["binaries"], ["x_runner"])
        # It builds what src/ would hold — the manifest's files, the seeds and the host's
        # control file of the tree as it is now — not the tree, and not the leaf's control file.
        self.assertEqual(self.view, sorted([_CONTROL, "x_model.f90", *_SEEDS]))
        self.assertEqual(self.control, "all:\n")
        prefix = self.calls[0]["sandbox_argv_prefix"]
        self.assertNotIn(str(self.paths.tree.resolve()), prefix)
        for rw in (Path(self.calls[0]["project_dir"]), self.paths.staged_obj,
                   self.paths.staged_bin):
            self.assertEqual(prefix[prefix.index(str(rw.resolve())) - 1], "--bind")
        # The closure the copies come from is bound into no run.
        self.assertNotIn(str(self.paths.staged_closure.resolve()), prefix)
        self.assertNotIn(str(self.paths.staged.resolve()), prefix)
        with mock.patch("tools.build_runtime.tool_run_syntax_check", self.recorder()):
            ww.run_wrapper_op(ctx, "syntax_check", on_spawn=seen.append)
        # One spawn for the compile, one for each of the syntax check's two stages.
        self.assertEqual(seen, [4242, 4242, 4242])

    def test_each_syntax_stage_starts_from_an_empty_directory(self) -> None:
        from unittest import mock

        stale = self.paths.syntax / "gfortran" / "stale.f90"
        stale.parent.mkdir(parents=True)
        stale.write_text("left by an earlier call\n")
        self.write("x_model.f90", "module x\nend module x\n")
        self.write("deep/inc.f90", "x\n")
        self.write("scratch_try.f90", "a note the leaf kept\n")  # not in the manifest
        self.manifest("x_model.f90", "deep/inc.f90")
        (self.paths.tree / "linked.f90").symlink_to(Path(self._tmp.name) / "outside.f90")
        staged: list[list[str]] = []

        def record(args):
            root = Path(args["project_dir"])
            staged.append(sorted(p.relative_to(root).as_posix()
                                 for p in root.rglob("*") if p.is_file()))
            return {"ok": True, "return_code": 0, "stdout": "", "stderr": ""}

        with mock.patch("tools.build_runtime.tool_run_syntax_check", record):
            out = ww.run_wrapper_op(_context(self.paths, self.reserved), "syntax_check")
        self.assertTrue(out["ok"], out)
        # The manifest's files and the seeds, as src/ would hold them; not the scratch file.
        self.assertEqual(staged[0], ["deep/inc.f90", "x_model.f90", "x_runner.f90"])
        self.assertEqual(staged[1], ["x_model.f90"])

    def test_a_syntax_check_with_no_manifest_starts_nothing(self) -> None:
        from unittest import mock

        self.write("x_model.f90", "module x\nend module x\n")
        seen: list[dict] = []
        # No manifest: the assembly's own finding, and nothing checked.
        with mock.patch("tools.build_runtime.tool_run_syntax_check", seen.append):
            out = ww.run_wrapper_op(_context(self.paths, self.reserved), "syntax_check")
        self.assertEqual(out["category"], wt.WORKSHOP_TREE_EMPTY)
        self.assertEqual(seen, [])

    def test_the_model_alone_probe_stages_the_interface_header(self) -> None:
        from unittest import mock

        self.write("x_model.cu", "#include \"x_model.cuh\"\n")
        self.write("x_model.cuh", "header\n")
        self.write("x_helper.cu", "helper\n")
        self.manifest("x_model.cu", "x_model.cuh", "x_helper.cu")
        staged: list[list[str]] = []

        def record(args):
            root = Path(args["project_dir"])
            staged.append(sorted(p.name for p in root.iterdir() if p.is_file()))
            return {"ok": True, "return_code": 0, "stdout": "", "stderr": ""}

        ctx = _context(self.paths, self.reserved, model_basename="x_model.cu",
                       interface_header_basename="x_model.cuh",
                       syntax_staged_suffixes=(".cu", ".cuh"))
        with mock.patch("tools.build_runtime.tool_run_syntax_check", record):
            self.assertTrue(ww.run_wrapper_op(ctx, "syntax_check")["ok"])
        self.assertEqual(staged[1], ["x_model.cu", "x_model.cuh"])

    def test_a_run_without_case_ids_runs_every_case_of_the_case_file(self) -> None:
        """F-J3-3 (issue #534 PR-J3-a): the schema says `case_ids` defaults to every case, and
        the runner refuses a run naming none; so no ids (absent or `[]`) is every
        `case.test_case_set[].case_id` of the case file, in declaration order, read by the
        runner renderer's own reader — a recorded IR included — and an explicit list is passed
        unchanged. A case file that reader refuses (no case, an unsafe id, a duplicate, another
        shape) gives no default id: the run carries none of its ids, and the runner itself
        refuses a run naming no case."""
        from unittest import mock

        import yaml

        from tools.runner_ir import case_ids
        from tools.workshop_mcp import TOOL_DEFINITIONS

        self.assertIn("(default: every case that is not a continuation",
                      TOOL_DEFINITIONS["run"]["inputSchema"]["properties"]["case_ids"][
                          "description"])
        binary = self.make_binary()
        real = (Path(__file__).parent / "data" / "real_ir"
                / "shallow_water2d_20260718_003.spec.ir.yaml").read_text(encoding="utf-8")
        real_ids = case_ids(yaml.safe_load(real))
        self.assertGreater(len(real_ids), 1)
        (self.paths.tree / "real.ir.yaml").write_text(real, encoding="utf-8")
        (self.paths.tree / "sub").mkdir()

        def ir(*ids: str) -> str:
            return "case:\n  test_case_set:\n" + "".join(f"  - case_id: '{i}'\n" for i in ids)

        (self.paths.tree / "sub" / "few.yaml").write_text(ir("c2"))
        (self.paths.tree / "other.yaml").write_text(ir("c9"))
        unread = {"none.yaml": "case:\n  test_case_set: []\n",
                   "flat.yaml": "- case_id: c1\n",
                   "top_level.yaml": "cases:\n- case_id: c1\n",
                   "option.yaml": ir("-o"), "traversal.yaml": ir("../x"),
                   "twice.yaml": ir("c1", "c1")}
        for name, text in unread.items():
            (self.paths.tree / name).write_text(text)
        ctx = self.run_context(max_wrapper_calls=100)
        rows = [
            ({"binary": "x_runner"}, ["c1", "c2"]),
            ({"binary": "x_runner", "case_ids": []}, ["c1", "c2"]),
            ({"binary": "x_runner", "case_ids": ["c2"]}, ["c2"]),
            ({"binary": "x_runner", "cases_file": "sub/few.yaml"}, ["c2"]),
        ]
        with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
            for args, ids in rows:
                with self.subTest(args=args):
                    self.calls.clear()
                    self.assertTrue(ww.run_wrapper_op(ctx, "run", args)["ok"])
                    command = self.calls[0]["command"]
                    self.assertEqual(command[command.index(str(binary)) + 1:][2:], ids)
            self.calls.clear()
            real_ctx = self.run_context(seed_ir=real, max_wrapper_calls=100)
            self.assertTrue(ww.run_wrapper_op(real_ctx, "run", {
                "binary": "x_runner", "cases_file": "real.ir.yaml"})["ok"])
            command = self.calls[0]["command"]
            self.assertEqual(command[command.index(str(binary)) + 1:][2:], real_ids)
            for cases_file in unread:
                with self.subTest(cases_file=cases_file):
                    self.calls.clear()
                    out = ww.run_wrapper_op(
                        ctx, "run", {"binary": "x_runner", "cases_file": cases_file})
                    self.assertTrue(out["ok"], out)
                    command = self.calls[0]["command"]
                    self.assertEqual(command[command.index(str(binary)) + 1:][2:], [])

    def test_a_continuation_case_is_not_run_here(self) -> None:
        """Issue #632: a continuation case runs only in `Validate.execute`'s second pass, from a
        restart point of its base, in a process of its own. The default set leaves it out
        (read from the case file, filtered by the SEEDED IR's continuations), a named one is
        refused with that reason before anything starts, and no case file is written for it."""
        from unittest import mock

        import yaml

        binary = self.make_binary()
        seeded = yaml.safe_load(_SEEDS[ww.SEEDED_IR_NAME])
        ids = [c["case_id"] for c in seeded["case"]["test_case_set"]]
        seeded["case"]["test_case_set"].append(
            {**seeded["case"]["test_case_set"][0], "case_id": "c_cont",
             "restart": {"from": ids[0], "step": 2}})
        text = yaml.safe_dump(seeded)
        (self.paths.tree / ww.SEEDED_IR_NAME).write_text(text)
        ctx = self.run_context(seed_ir=text, max_wrapper_calls=10)
        with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
            self.assertTrue(ww.run_wrapper_op(ctx, "run", {"binary": "x_runner"})["ok"])
            command = self.calls[0]["command"]
            self.assertEqual(command[command.index(str(binary)) + 3:], ids)
            self.assertFalse((self.paths.tree / "case_inputs" / "c_cont.json").exists())
            self.calls.clear()
            out = ww.run_wrapper_op(ctx, "run", {"binary": "x_runner",
                                                 "case_ids": [ids[0], "c_cont"]})
            self.assertEqual(out["category"], ww.CATEGORY_BAD_ARGUMENTS)
            self.assertIn("['c_cont'] are continuation cases", out["findings"])
            self.assertIn("Validate.execute's second pass", out["findings"])
            self.assertEqual(self.calls, [])

    _CAPTURE_DIRS = (("raw", "state_snapshots", "initial"),
                     ("raw", "state_snapshots", "history"),
                     ("raw", "state_snapshots", "series"))

    def test_a_run_creates_the_capture_directories_validate_execute_creates(self) -> None:
        from unittest import mock

        self.make_binary()
        ctx = self.run_context(run_raw_dirs=self._CAPTURE_DIRS)
        with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
            self.assertTrue(ww.run_wrapper_op(ctx, "run", {"binary": "x_runner"})["ok"])
        for raw_dir in self._CAPTURE_DIRS:
            with self.subTest(raw_dir=raw_dir):
                self.assertTrue(self.paths.tree.joinpath(*raw_dir).is_dir())

    def test_a_second_run_starts_from_an_empty_capture_directory(self) -> None:
        """Issue #722: a harness that opens each capture with "fail if it exists" stopped every
        `run` after the first one, on the file the first one left. Each run here writes a file
        directly in the capture directory (where the json store puts a final record) and one in
        a group directory, and stops, as that harness does, when either exists already."""
        from unittest import mock

        snaps = self.paths.tree / "raw" / "state_snapshots"
        names = ("c1.json", "history/c1.json")
        inner = self.recorder()
        stops: list[str] = []

        def run_program(args):
            for name in names:
                if (snaps / name).exists():
                    stops.append(name)
                    return {"ok": False, "returncode": 2, "stdout": "",
                            "stderr": "ERROR STOP capture open failure\n"}
            for name in names:
                (snaps / name).write_text(f"run {len(self.calls)}\n", encoding="utf-8")
            return inner(args)

        self.make_binary()
        ctx = self.run_context(run_raw_dirs=self._CAPTURE_DIRS, max_wrapper_calls=50)
        with mock.patch("tools.build_runtime.tool_run_program", run_program):
            for _ in range(2):
                self.assertTrue(ww.run_wrapper_op(ctx, "run", {"binary": "x_runner"})["ok"])
        self.assertEqual(stops, [])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(sorted(p.relative_to(snaps).as_posix()
                                for p in snaps.rglob("*") if p.is_file()), sorted(names))
        for name in names:
            self.assertEqual((snaps / name).read_text(encoding="utf-8"), "run 1\n")
        for raw_dir in self._CAPTURE_DIRS:
            self.assertTrue(self.paths.tree.joinpath(*raw_dir).is_dir())

    def test_a_link_at_any_capture_directory_is_refused_and_starts_nothing(self) -> None:
        """Every part of every directory: a link where one goes is refused, not followed. The
        link's target must stay empty, which is what following it would have changed."""
        import shutil
        from unittest import mock

        def clear_raw() -> None:
            raw = self.paths.tree / "raw"
            if raw.is_symlink() or raw.is_file():
                raw.unlink()
            else:
                shutil.rmtree(raw, ignore_errors=True)

        self.make_binary()
        ctx = self.run_context(run_raw_dirs=self._CAPTURE_DIRS, max_wrapper_calls=50)
        for parts in (("raw",), ("raw", "state_snapshots"), *self._CAPTURE_DIRS):
            with self.subTest(parts=parts):
                clear_raw()
                outside = Path(tempfile.mkdtemp(dir=self._tmp.name))
                link = self.paths.tree.joinpath(*parts)
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(outside)
                self.calls.clear()
                with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
                    out = ww.run_wrapper_op(ctx, "run", {"binary": "x_runner"})
                self.assertEqual(out["category"], ww.CATEGORY_BAD_ARGUMENTS, out)
                self.assertIn("/".join(parts), out["findings"])
                self.assertEqual(self.calls, [])
                self.assertEqual(list(outside.iterdir()), [])
        # ...and a file there is refused the same way: a run could not capture into it.
        clear_raw()
        self.write("raw", "a file\n")
        with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
            out = ww.run_wrapper_op(ctx, "run", {"binary": "x_runner"})
        self.assertEqual(out["category"], ww.CATEGORY_BAD_ARGUMENTS, out)
        self.assertEqual(self.calls, [])

    def _drive_seed(self) -> tuple[str, dict]:
        """A driven IR's text and the case files the host evaluates from it: two cases whose
        inputs differ, so a file written from another document cannot equal them."""
        import yaml

        from tools.primary_evidence import evaluate_case_inputs
        from tools.tests.test_driver_render import call_ir

        ir = call_ir(1, 2)
        return yaml.safe_dump(ir), evaluate_case_inputs(ir)

    def _case_files_at_spawn(self):
        """A `tool_run_program` recorder that reads `case_inputs/` when the binary would start."""
        seen: dict[str, dict] = {}
        inner = self.recorder()

        def record(args):
            directory = self.paths.tree / "case_inputs"
            if directory.is_dir():
                for path in directory.iterdir():
                    seen[path.name] = json.loads(path.read_text(encoding="utf-8"))
            return inner(args)
        return record, seen

    def test_a_run_writes_each_case_file_beside_the_ir_before_the_binary_starts(self) -> None:
        """`Validate.execute` writes `case_inputs/` beside the certified IR; a generate lineage's
        driver reads it beside the tree's copy, and a driver with no file refuses its case. Read
        at the moment the binary would start, not after the call returns."""
        from unittest import mock

        self.make_binary()
        text, expected = self._drive_seed()
        ctx = self.run_context(seed_ir=text)
        record, seen = self._case_files_at_spawn()
        with mock.patch("tools.build_runtime.tool_run_program", record):
            out = ww.run_wrapper_op(ctx, "run", {"binary": "x_runner"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(set(seen), {"m1.json", "m2.json"})
        self.assertEqual(seen, {f"{cid}.json": doc for cid, doc in expected.items()})
        self.assertNotEqual(seen["m1.json"], seen["m2.json"], "the fixture must separate them")
        self.assertEqual(Path(self.calls[0]["project_dir"]), self.paths.tree)

    def test_the_case_files_are_the_seed_s_whatever_the_leaf_edited_or_named(self) -> None:
        """A case's values are the host's: the leaf's edited copy of `spec.ir.yaml` and a
        `cases_file` it names select cases at most, and neither reaches a case file. Both edits
        set the mode to another value, so a writer that read either is red on the row's equality.
        (`run_wrapper_op` re-places an edited seed before the operation, so the first row holds
        by that re-place or by the writer's own read of `seed_texts`; the second holds by the
        latter alone.)"""
        import yaml
        from unittest import mock

        from tools.tests.test_driver_render import call_ir

        self.make_binary()
        text, expected = self._drive_seed()
        ctx = self.run_context(seed_ir=text, max_wrapper_calls=10)
        forged = call_ir(1, 2)
        for case in forged["case"]["test_case_set"]:
            case["inputs"]["mode"] = 99
        forged_text = yaml.safe_dump(forged)
        self.write("mine.yaml", forged_text)
        for name, args, plant in (
                ("an edited seed", {"binary": "x_runner"},
                 lambda: self.write("spec.ir.yaml", forged_text)),
                ("a named cases_file", {"binary": "x_runner", "cases_file": "mine.yaml"},
                 lambda: None)):
            with self.subTest(name):
                plant()
                record, seen = self._case_files_at_spawn()
                self.calls.clear()
                with mock.patch("tools.build_runtime.tool_run_program", record):
                    out = ww.run_wrapper_op(ctx, "run", args)
                self.assertTrue(out["ok"], out)
                self.assertEqual(seen, {f"{cid}.json": doc for cid, doc in expected.items()})
                self.assertEqual(seen["m1.json"]["inputs.mode"], 1)
        # The named file is what the command line carries: it selects, and only that.
        self.assertEqual(self.calls[0]["command"][-3:], [
            str(self.paths.tree / ww.SEEDED_IR_NAME), "m1", "m2"])

    def test_a_started_run_has_each_named_case_s_file_where_the_driver_reads_it(self) -> None:
        """The harness's `__read_case` reads `case_inputs/` in the directory of the path `--cases`
        names (`docs/workflow/RUNNER_OUTPUT_CONTRACT.md` §6), and `_op_run` writes it beside the
        tree's IR alone. So a `cases_file` in a subdirectory must not start a driver that stops on
        its first case with `no readable case file`: the program is given the seeded path."""
        from unittest import mock

        self.make_binary()
        text, _ = self._drive_seed()
        self.write("sub/few.yaml", text)
        ctx = self.run_context(seed_ir=text, max_wrapper_calls=10)
        for name, args in (
                ("a case file in a subdirectory", {"binary": "x_runner",
                                                   "cases_file": "sub/few.yaml"}),):
            with self.subTest(name):
                absent: list[str] = []

                def record(run_args, absent=absent):
                    command = run_args["command"]
                    at = command.index("--cases")
                    beside = Path(command[at + 1]).parent / "case_inputs"
                    absent.extend(str(beside / f"{cid}.json") for cid in command[at + 2:]
                                  if not (beside / f"{cid}.json").is_file())
                    return {"ok": True, "return_code": 0, "stdout": "", "stderr": ""}

                with mock.patch("tools.build_runtime.tool_run_program", record):
                    ww.run_wrapper_op(ctx, "run", args)
                self.assertEqual(absent, [])

    def test_a_case_file_a_leaf_left_is_overwritten_by_the_seed_s(self) -> None:
        from unittest import mock

        self.make_binary()
        text, expected = self._drive_seed()
        self.write("case_inputs/m1.json", '{"inputs.mode": 99}\n')
        ctx = self.run_context(seed_ir=text)
        record, seen = self._case_files_at_spawn()
        with mock.patch("tools.build_runtime.tool_run_program", record):
            self.assertTrue(ww.run_wrapper_op(ctx, "run", {"binary": "x_runner"})["ok"])
        self.assertEqual(seen["m1.json"], expected["m1"])

    def test_a_lineage_with_no_seeded_ir_fails_and_starts_nothing(self) -> None:
        """A host fault (a `run` lineage is always seeded the certified IR): the call fails as
        a `wrapper_error` before any case file is written or anything starts."""
        from unittest import mock

        self.make_binary()
        ctx = _context(self.paths, self.reserved, seed_texts=(("tests.md", "# tests\n"),))
        with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
            out = ww.run_wrapper_op(ctx, "run", {"binary": "x_runner", "case_ids": ["c1"]})
        self.assertFalse(out["ok"], out)
        self.assertEqual(self.calls, [])
        self.assertFalse((self.paths.tree / "case_inputs").exists())

    def test_a_seeded_ir_the_host_cannot_evaluate_fails_and_starts_nothing(self) -> None:
        """A host fault (the IR came through `Compile.static`, which evaluated every case): the
        call fails as a `wrapper_error`. Each row breaks the seed a different way, and nothing
        starts."""
        import yaml
        from unittest import mock

        from tools.tests.test_driver_render import call_ir

        self.make_binary()
        undefined = call_ir(1)
        undefined["case"]["test_case_set"][0]["initial_state"]["a"] = "no_such_name * 2"
        for name, text in (("not yaml", "a: [\n"), ("no drive state", yaml.safe_dump(undefined))):
            with self.subTest(name):
                self.calls.clear()
                ctx = self.run_context(seed_ir=text, max_wrapper_calls=10)
                with mock.patch("tools.build_runtime.tool_run_program", self.recorder()):
                    out = ww.run_wrapper_op(ctx, "run",
                                            {"binary": "x_runner", "case_ids": ["m1"]})
                self.assertFalse(out["ok"], out)
                self.assertEqual(self.calls, [])

    def test_a_failed_derive_leaves_no_control_file_behind(self) -> None:
        self.write("x_model.f90", "m\n")
        self.manifest("x_model.f90")
        ctx = _context(self.paths, self.reserved)
        self.assertTrue(ww.run_wrapper_op(ctx, "derive")["ok"])
        self.assertTrue((self.paths.tree / _CONTROL).is_file())
        bad = _context(self.paths, self.reserved, violations=lambda doc: ("c", "f"))
        self.assertFalse(ww.run_wrapper_op(bad, "derive")["ok"])
        self.assertFalse((self.paths.tree / _CONTROL).exists())

    def test_derive_never_writes_through_a_linked_control_file(self) -> None:
        # The call site of write_host_file, through run_wrapper_op.
        victim = Path(self._tmp.name) / "victim.txt"
        victim.write_text("untouched\n")
        self.write("x_model.f90", "m\n")
        self.manifest("x_model.f90")
        (self.paths.tree / _CONTROL).symlink_to(victim)
        ctx = _context(self.paths, self.reserved, max_wrapper_calls=10)
        self.assertTrue(ww.run_wrapper_op(ctx, "derive")["ok"])
        self.assertEqual(victim.read_text(), "untouched\n")
        self.assertFalse((self.paths.tree / _CONTROL).is_symlink())

    def test_calls_of_one_lineage_run_one_after_the_other(self) -> None:
        # The operations empty and refill the lineage's shared directories, so two calls of one
        # lineage (a harness's sub-agents) must not overlap (round 3: 5 of 8 concurrent
        # syntax_check calls failed on a correct tree before the lock).
        from unittest import mock

        self.write("x_model.f90", "m\n")
        self.manifest("x_model.f90")
        inside = {"now": 0, "max": 0}
        guard = threading.Lock()

        def record(args):
            with guard:
                inside["now"] += 1
                inside["max"] = max(inside["max"], inside["now"])
            time.sleep(0.05)
            with guard:
                inside["now"] -= 1
            return {"ok": True, "return_code": 0, "stdout": "", "stderr": ""}

        ctx = _context(self.paths, self.reserved, max_wrapper_calls=100)
        with mock.patch("tools.build_runtime.tool_compile_project", record), \
                mock.patch("tools.build_runtime.tool_run_syntax_check", record):
            threads = [threading.Thread(target=ww.run_wrapper_op, args=(ctx, op))
                       for op in ("compile", "syntax_check") * 4]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(inside["max"], 1)

    def test_a_view_holds_only_the_manifest_of_this_call(self) -> None:
        from unittest import mock

        self.write("x_model.f90", "m\n")
        self.write("x_helper.f90", "h\n")
        self.manifest("x_model.f90", "x_helper.f90")
        seen: list[list[str]] = []

        def record(args):
            root = Path(args["project_dir"])
            seen.append(sorted(p.name for p in root.iterdir()))
            return {"ok": True, "return_code": 0, "stdout": "", "stderr": ""}

        ctx = _context(self.paths, self.reserved, max_wrapper_calls=10)
        with mock.patch("tools.build_runtime.tool_run_syntax_check", record):
            ww.run_wrapper_op(ctx, "syntax_check")
            first = len(seen)
            self.manifest("x_model.f90")  # the leaf drops the helper from its bundle
            ww.run_wrapper_op(ctx, "syntax_check")
        # The first stage of each call stages the whole bundle.
        self.assertIn("x_helper.f90", seen[0])
        self.assertNotIn("x_helper.f90", seen[first])

    def test_the_recorded_reason_answers_whatever_else_is_spent(self) -> None:
        # Ended by the cap, then past its deadline too: the record's reason is the answer.
        wt.end_lineage(self.paths, "max_wrapper_calls")
        late = _context(self.paths, self.reserved, lineage_deadline=time.time() - 5)
        out = ww.run_wrapper_op(late, "syntax_check")
        self.assertEqual((out["category"], out["ended"]), (ww.CATEGORY_MAX_WRAPPER_CALLS, True))

    def test_truncated_output_is_flagged(self) -> None:
        cut = {"ok": False, "return_code": 2, "stdout": "a\n...<omitted 99 chars>...\nb",
               "stderr": ""}
        self.assertTrue(ww._command_feedback(cut)["truncated"])
        self.assertNotIn("truncated", ww._command_feedback({**cut, "stdout": "ab"}))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


# --- the IR lineage (issue #534 step 2) -----------------------------------------------------

_IR_SEEDS = {"tests.md": "# tests\n", "controlled_spec.md": "# spec\n", "CONTRACT.md": "c\n"}
_IR_OUTPUTS = (wt.IR_DOCUMENT_NAME, wt.COMPILE_FAIL_NAME)


def _self_test_ir(*, list_form: bool = False, xfail: bool = False) -> dict:
    """A loop node with one base case `m0` and its continuation `m0_cont` (the fixture of
    `test_execute_at_site.ContinuationAtExecuteTests`), judged by the restart test and a bound
    on `u`, each with the loop's step-count predicate; `xfail` adds an xfail test whose
    predicate holds."""
    import copy

    from tools import primary_evidence as pe
    from tools.tests.test_driver_render import loop_ir

    ir = loop_ir(0, every=1, n_step=4)
    cont = {**{k: v for k, v in ir["case"]["test_case_set"][0].items()
               if k != "initial_state"}, "case_id": "m0_cont",
            "restart": {"from": "m0", "step": 2}}
    ir["case"]["test_case_set"].append(cont)
    ir["drive"]["distribute"] = {"axes": []}
    if list_form:
        ir["drive"]["step"] = [{**copy.deepcopy(ir["drive"]["step"]),
                                "cases": ["m0", "m0_cont"]}]
    def n_step(t, cs):
        return {"test_id": t, "quantity": "run.n_step", "target_cases": cs,
                "expr": "final.step - inputs.n_step", "op": "eq", "value": 0, "per_case": True}
    ir["io_contract"]["tests"] = [
        {"test_id": "t_restart", "expected_outcome": "pass", "target_cases": ["m0", "m0_cont"],
         "quantities": ["restart.u", "restart.w", "run.n_step"]},
        {"test_id": "t_u", "expected_outcome": "pass", "target_cases": ["m0"],
         "quantities": ["u_bound", "run.n_step"]}]
    ir["io_contract"]["predicates"] = [
        *({"test_id": "t_restart", "quantity": f"restart.{v}",
           "target_cases": ["m0", "m0_cont"], "case": "m0_cont",
           "expr": pe.restart_judgment_expr(v, "m0"), "op": "le", "value": 0.0}
          for v in ("u", "w")),
        n_step("t_restart", ["m0", "m0_cont"]),
        {"test_id": "t_u", "quantity": "u_bound", "target_cases": ["m0"],
         "expr": "max(final.u)", "op": "le", "value": 100.0, "per_case": True},
        n_step("t_u", ["m0"])]
    if xfail:
        ir["io_contract"]["tests"].append(
            {"test_id": "t_x", "expected_outcome": "xfail", "target_cases": ["m0"],
             "quantities": ["u_low"]})
        ir["io_contract"]["predicates"].append(
            {"test_id": "t_x", "quantity": "u_low", "target_cases": ["m0"],
             "expr": "min(final.u)", "op": "ge", "value": 0.0, "per_case": True})
    ir["io_contract"]["raw_requirements"]["required_evidence"] += [
        {"artifact": "state_history", "required": True},
        {"artifact": "restart_points", "required": True},
        {"artifact": "step_series", "required": True,
         "names": ["step", "u_min", "u_max", "w_min", "w_max"]}]
    return ir


def _dev_cases(*, bound: float = 100.0, base: str = "m0") -> str:
    import copy

    import yaml

    case = copy.deepcopy(_self_test_ir()["case"]["test_case_set"][0])
    case.update({"case_id": "d0", "drive_as": base})
    case["inputs"]["mode"] = 7
    return yaml.safe_dump({
        "cases": [case],
        "tests": [{"test_id": "d_u", "expected_outcome": "pass", "target_cases": ["d0"],
                   "quantities": ["u_bound", "run.n_step"]}],
        "predicates": [
            {"test_id": "d_u", "quantity": "u_bound", "target_cases": ["d0"],
             "expr": "max(final.u)", "op": "le", "value": bound, "per_case": True},
            {"test_id": "d_u", "quantity": "run.n_step", "target_cases": ["d0"],
             "expr": "final.step - inputs.n_step", "op": "eq", "value": 0, "per_case": True}]})


class WrapperSelfTestTests(_LineageCase):
    """`self_test` (issue #788 §1) with the build-runtime library's two entry points replaced:
    a "compile" that copies the view's model file — a Python loop driver in miniature
    (`test_execute_at_site._LOOP_RUNNER`) — to the binary, and a "run" that runs the command
    the wrapper composed with that interpreter, unsandboxed. So what is tested is the operation:
    what it builds from, what it runs where, and how it judges and records (the real sandbox is
    `test_bwrap_simulation`'s)."""

    MODEL = "x_model.f90"
    EXE = "x_runner"

    def setUp(self) -> None:
        super().setUp()
        self.builds: list[dict] = []
        self.runs: list[dict] = []

    def context(self, ir: dict, **over) -> ww.WrapperContext:
        import yaml

        seeds = {**{k: v for k, v in _SEEDS.items() if k != "CONTRACT.md"},
                 ww.SEEDED_IR_NAME: yaml.safe_dump(ir, sort_keys=False)}
        fields = {"seed_texts": tuple(sorted(seeds.items())), "output_format": "json",
                  "run_raw_dirs": (("raw", "state_snapshots", "initial"),
                                   ("raw", "state_snapshots", "history"),
                                   ("raw", "state_snapshots", "restart_point"),
                                   ("raw", "state_snapshots", "series")),
                  "exe_name": self.EXE, "spec_kind": "problem", "max_wrapper_calls": 50,
                  "self_test_environment": "{}"}
        fields.update(over)
        return _context(self.paths, self.reserved, **fields)

    def tree(self, model: str | None = None, *, dev: str | None = None) -> None:
        from tools.self_test import DEV_CASES_NAME
        from tools.tests.test_execute_at_site import _LOOP_RUNNER

        self.write(self.MODEL, _LOOP_RUNNER if model is None else model)
        self.manifest(self.MODEL)
        if dev is not None:
            self.write(DEV_CASES_NAME, dev)

    def compile_project(self, args):
        view = Path(args["project_dir"])
        self.builds.append({"view": view.name,
                            "files": sorted(p.relative_to(view).as_posix()
                                            for p in view.rglob("*") if p.is_file()),
                            "texts": {p.name: p.read_text() for p in view.iterdir()
                                      if p.is_file()}})
        binary = self.paths.staged_bin / self.EXE
        binary.write_text((view / self.MODEL).read_text())
        return {"ok": True, "return_code": 0, "stdout": "", "stderr": "",
                "command_id": f"build-{len(self.builds)}"}

    def run_program(self, args):
        import subprocess
        import sys

        self.runs.append(dict(args))
        proc = subprocess.run([sys.executable, *args["command"]], cwd=args["project_dir"],
                              capture_output=True, text=True, env=dict(os.environ), check=False)
        return {"ok": proc.returncode == 0, "return_code": proc.returncode,
                "stdout": proc.stdout, "stderr": proc.stderr,
                "command_id": f"run-{len(self.runs)}"}

    def self_test(self, ctx: ww.WrapperContext) -> dict:
        from unittest import mock

        with mock.patch("tools.build_runtime.tool_compile_project", self.compile_project), \
                mock.patch("tools.build_runtime.tool_run_program", self.run_program):
            return ww.run_wrapper_op(ctx, "self_test")

    def rows(self) -> list[dict]:
        from tools.self_test import RECORD_NAME

        path = self.paths.record_dir / RECORD_NAME
        return [json.loads(line) for line in path.read_text().splitlines()] \
            if path.exists() else []

    def test_the_tree_it_tested_is_the_tree_the_submission_check_accepts(self) -> None:
        """The call computes its inputs from the tree, the submission check from the snapshot
        and the assembled document (`Conductor._self_test_submission`): driven end to end, so
        a part one side computes differently — which would refuse every honest submission —
        is red, and an edit after the call is refused."""
        from types import SimpleNamespace

        from tools import self_test
        from tools import workflow_conductor as wc

        host_placed = set(self.reserved) - {wt.BUNDLE_MANIFEST_NAME, self_test.DEV_CASES_NAME}
        for dev in (None, _dev_cases()):
            with self.subTest(dev=dev is not None):
                self.tree(dev=dev)
                ctx = self.context(_self_test_ir(), self_test_environment='{"tc": 1}')
                out = self.self_test(ctx)
                self.assertTrue(out["ok"], out)

                def check(ctx=ctx):
                    wt.snapshot_tree(self.paths, host_placed)
                    doc = wt.assemble_bundle_document(self.paths.snapshot, self.reserved)
                    self.assertIsInstance(doc, dict, doc)
                    conductor = SimpleNamespace(_self_test_accepted={})
                    finding = wc.Conductor._self_test_submission(
                        conductor, SimpleNamespace(node_key="n"), doc,
                        SimpleNamespace(wrapper_context=ctx))
                    return finding, conductor._self_test_accepted.get("n")

                finding, accepted = check()
                self.assertIsNone(finding)
                self.assertEqual(accepted["self_test_id"], out["self_test_id"])
                self.assertEqual(accepted["inputs"], self.rows()[-1]["inputs"])
                self.write(self.MODEL, self.paths.tree.joinpath(self.MODEL).read_text()
                           + "\n# edited after the self-test\n")
                finding, accepted = check()
                self.assertEqual(finding[0], self_test.SELF_TEST_UNMET)
                self.assertIn("candidate", finding[1])
                self.assertIsNone(accepted)

    def test_every_public_case_runs_and_a_pass_is_recorded(self) -> None:
        self.tree()
        out = self.self_test(self.context(_self_test_ir()))
        self.assertTrue(out["ok"], out)
        self.assertEqual(sorted((t["test_id"], t["status"]) for t in out["tests"]),
                         [("t_restart", "pass"), ("t_u", "pass")])
        # The base case in the first pass, the continuation alone in a process of its own,
        # from its own restart/ copy of the IR.
        first, second = self.runs
        self.assertEqual(first["command"][-1:], ["m0"])
        self.assertEqual(second["command"][-1:], ["m0_cont"])
        self.assertTrue(second["command"][-2].endswith("run_public/restart/spec.ir.yaml"))
        (row,) = self.rows()
        self.assertTrue(row["ok"])
        self.assertEqual(row["self_test_id"], out["self_test_id"])
        self.assertEqual([c["command_id"] for c in row["commands"]],
                         ["build-1", "run-1", "run-2"])
        self.assertEqual({t["origin"] for t in row["tests"]}, {"public"})
        self.assertEqual(set(row["inputs"]["parts"]),
                         {"candidate", "control_file", "seeds", "dev_cases", "closure",
                          "environment", "self_test_version"})

    def test_the_base_cases_run_in_validate_s_order(self) -> None:
        """`Validate.execute` hands its first pass the base cases sorted
        (`Conductor.read_case_ids`), whatever order the IR declares them in; a model that
        carries state across cases meets them in that order here too, and the run directory's
        case files are there before the binary starts."""
        import copy

        ir = _self_test_ir()
        extra = copy.deepcopy(ir["case"]["test_case_set"][0])
        extra["case_id"] = "a0"
        ir["case"]["test_case_set"].append(extra)   # declared after m0, sorted before it
        seen: list[list[str]] = []
        real = self.run_program

        def run_program(args):
            run_dir = Path(args["project_dir"])
            seen.append([d for d in ("initial", "history", "restart_point", "series")
                         if (run_dir / "raw" / "state_snapshots" / d).is_dir()])
            return real(args)

        self.run_program = run_program
        self.tree()
        out = self.self_test(self.context(ir))
        self.assertTrue(out["ok"], out)
        first, second = self.runs
        self.assertEqual(first["command"][-2:], ["a0", "m0"])
        self.assertEqual(second["command"][-1:], ["m0_cont"])
        # Both passes find every capture group's directory made for them (a real harness
        # opens a file there; this fixture's runner would make its own).
        self.assertEqual(seen, [["initial", "history", "restart_point", "series"]] * 2)

    def test_it_builds_what_it_read_with_the_host_s_seeds_not_an_earlier_binary(self) -> None:
        self.tree()
        self.write("x_runner.f90", "a runner the leaf edited\n")
        (self.paths.staged_bin / self.EXE).write_text("raise SystemExit(9)\n")
        ctx = self.context(_self_test_ir())
        out = self.self_test(ctx)
        self.assertTrue(out["ok"], out)
        (build,) = self.builds
        self.assertEqual(build["texts"]["x_runner.f90"], _SEEDS["x_runner.f90"])
        self.assertEqual(build["texts"][_CONTROL], "all:\n")
        self.assertEqual(build["files"], sorted([_CONTROL, self.MODEL, *dict(ctx.seed_texts)]))
        # Each run reads the binary read-only and writes only its own directory: the
        # continuation its `restart/` alone, not the first pass's directory around it.
        for call in self.runs:
            prefix = call["sandbox_argv_prefix"]
            binds = {prefix[i + 1]: a for i, a in enumerate(prefix)
                     if a in ("--bind", "--ro-bind")}
            self.assertEqual(binds[str(self.paths.staged_bin.resolve())], "--ro-bind")
            self.assertEqual([k for k, v in binds.items() if v == "--bind"],
                             [str(Path(call["project_dir"]).resolve())])
        self.assertEqual(Path(self.runs[1]["project_dir"]).name, "restart")

    def test_a_failing_public_test_fails_and_an_xfail_counts_as_expected(self) -> None:
        self.tree()
        ir = _self_test_ir(xfail=True)
        ir["io_contract"]["predicates"][3]["value"] = 1.0   # t_u: max(final.u) <= 1
        out = self.self_test(self.context(ir))
        self.assertFalse(out["ok"])
        self.assertEqual(out["category"], ww.CATEGORY_SELF_TEST_FAILED)
        status = {t["test_id"]: (t["expected"], t["status"]) for t in out["tests"]}
        self.assertEqual(status, {"t_restart": ("pass", "pass"), "t_u": ("pass", "fail"),
                                  "t_x": ("xfail", "xfail")})
        self.assertIn("['t_u']", out["findings"])
        failed = next(t for t in out["tests"] if t["test_id"] == "t_u")
        self.assertEqual(failed["evaluated"][0]["case"], "m0")
        self.assertFalse(self.rows()[-1]["ok"])

    def test_an_outcome_spelt_in_capitals_is_the_same_outcome(self) -> None:
        """The schema and `evaluate_verdict` read `expected_outcome` case-blind; so does the
        call, in a public test and in a development one."""
        import yaml

        ir = _self_test_ir()
        ir["io_contract"]["tests"][1]["expected_outcome"] = "PASS"
        dev = yaml.safe_load(_dev_cases())
        dev["tests"][0]["expected_outcome"] = "Pass"
        self.tree(dev=yaml.safe_dump(dev))
        out = self.self_test(self.context(ir))
        self.assertTrue(out["ok"], out)
        self.assertEqual({t["test_id"]: t["expected"] for t in out["tests"]},
                         {"t_restart": "pass", "t_u": "pass", "d_u": "pass"})

    def test_an_xfail_test_off_its_outcome_fails_too(self) -> None:
        """An xfail test whose predicate does not hold is at `fail`, not at its expected
        outcome, so the call fails on it alone, the pass tests passing."""
        self.tree()
        ir = _self_test_ir(xfail=True)
        t_x = next(p for p in ir["io_contract"]["predicates"] if p["test_id"] == "t_x")
        t_x["value"] = 1.0e9   # min(final.u) >= 1e9
        out = self.self_test(self.context(ir))
        self.assertFalse(out["ok"], out)
        status = {t["test_id"]: (t["expected"], t["status"]) for t in out["tests"]}
        self.assertEqual(status, {"t_restart": ("pass", "pass"), "t_u": ("pass", "pass"),
                                  "t_x": ("xfail", "fail")})
        self.assertIn("['t_x']", out["findings"])

    def test_a_continuation_that_restarts_from_its_parent_s_end_does_not_count(self) -> None:
        """A runner that ignores its restart point re-runs the base from step 0: its start check
        fails, so its captures are not merged and the call is not ok."""
        from tools.tests.test_execute_at_site import _LOOP_RUNNER

        self.tree(_LOOP_RUNNER.replace('os.environ.get("IGNORE_RESTART")', "True"))
        out = self.self_test(self.context(_self_test_ir()))
        self.assertFalse(out["ok"], out)
        self.assertIn("m0_cont", out["continuations"])

    def test_a_continuation_that_did_not_count_fails_whatever_the_tests_read(self) -> None:
        """A first pass that writes the continuation's captures itself (here copies of its
        base's) leaves every test reading `pass`, and the continuation, restarted or not, is
        not merged: the call fails on its cause, as `Validate.execute` fails it."""
        from tools.tests.test_execute_at_site import _LOOP_RUNNER

        forge = _LOOP_RUNNER.replace(
            'threads = os.environ.get("OMP_NUM_THREADS")\n',
            "import glob, shutil\n"
            "if 'm0' in cases:\n"
            "    for p in glob.glob('raw/state_snapshots/**/m0*.json', recursive=True):\n"
            "        if 'm0_cont' not in p:\n"
            "            shutil.copy(p, p.replace('/m0', '/m0_cont', 1))\n"
            'threads = os.environ.get("OMP_NUM_THREADS")\n')
        self.assertNotEqual(forge, _LOOP_RUNNER)
        for name, model in (
                ("restarts", forge),
                ("ignores its restart point",
                 forge.replace('os.environ.get("IGNORE_RESTART")', "True"))):
            with self.subTest(name):
                self.tree(model)
                out = self.self_test(self.context(_self_test_ir()))
                self.assertFalse(out["ok"], out)
                # Every test reads pass: the cause alone fails it.
                self.assertEqual({t["status"] for t in out["tests"]}, {"pass"}, out)
                self.assertEqual(list(out["continuations"]), ["m0_cont"])
                row = self.rows()[-1]
                self.assertFalse(row["ok"])
                self.assertEqual(list(row["continuations"]), ["m0_cont"])

    def test_a_first_pass_capture_of_a_continuation_fails_the_call(self) -> None:
        """The forge no name collides with — every capture of the continuation but its initial
        record, beside a continuation that writes only that one — fails the call on the merge's
        refusal, as it fails `Validate.execute`
        (`test_execute_at_site.ContinuationAtExecuteTests`)."""
        from tools.tests.test_execute_at_site import _FORGED_FINAL_RUNNER

        self.tree(_FORGED_FINAL_RUNNER)
        out = self.self_test(self.context(_self_test_ir()))
        self.assertFalse(out["ok"], out)
        self.assertIn("the first pass wrote a capture of continuation 'm0_cont'",
                      str(out["continuations"]["m0_cont"]))

    def test_captures_the_first_pass_left_in_restart_are_not_the_continuation_s(self) -> None:
        """The plant in `restart/` (`test_execute_at_site.ContinuationAtExecuteTests`, the same
        name) fails the call: the restart test has no final record of the continuation."""
        from tools.tests.test_execute_at_site import _PLANTED_RESTART_RUNNER

        self.tree(_PLANTED_RESTART_RUNNER)
        out = self.self_test(self.context(_self_test_ir()))
        self.assertFalse(out["ok"], out)
        status = {t["test_id"]: t["status"] for t in out["tests"]}
        self.assertNotEqual(status["t_restart"], "pass", out)

    def test_a_run_that_leaves_a_link_among_its_captures_fails(self) -> None:
        from tools.tests.test_execute_at_site import _LOOP_RUNNER

        self.tree(_LOOP_RUNNER + 'os.symlink("m0.json", "raw/state_snapshots/linked.json")\n')
        out = self.self_test(self.context(_self_test_ir()))
        self.assertFalse(out["ok"])
        self.assertEqual(out["stage"], "run_public")
        self.assertIn("run_dir_entry_refused", out["run"]["error"])

    def test_development_cases_run_apart_and_are_judged_by_their_own_tests(self) -> None:
        self.tree(dev=_dev_cases())
        out = self.self_test(self.context(_self_test_ir()))
        self.assertTrue(out["ok"], out)
        self.assertEqual(sorted((t["origin"], t["test_id"]) for t in out["tests"]),
                         [("dev", "d_u"), ("public", "t_restart"), ("public", "t_u")])
        dev_run = self.runs[-1]
        self.assertEqual(dev_run["command"][-1:], ["d0"])
        self.assertTrue(dev_run["project_dir"].endswith("run_dev"))
        # No runner renderer (the leaf's runner reads the ids it is handed): one build.
        self.assertEqual(len(self.builds), 1)
        self.assertIsNotNone(self.rows()[-1]["inputs"]["parts"]["dev_cases"])

    def test_a_failing_development_test_fails_without_touching_the_public_ones(self) -> None:
        self.tree(dev=_dev_cases(bound=1.0))
        out = self.self_test(self.context(_self_test_ir()))
        self.assertFalse(out["ok"])
        status = {(t["origin"], t["test_id"]): t["status"] for t in out["tests"]}
        self.assertEqual(status, {("public", "t_restart"): "pass", ("public", "t_u"): "pass",
                                  ("dev", "d_u"): "fail"})

    def test_development_cases_the_host_refuses_stop_before_any_build(self) -> None:
        for dev, needle in ((_dev_cases(base="m0_cont"), "drive_as"),
                            ("cases: [1]\n", "case_id"), (": : :", "YAML")):
            with self.subTest(needle=needle):
                self.tree(dev=dev)
                out = self.self_test(self.context(_self_test_ir()))
                self.assertEqual(out["category"], ww.CATEGORY_DEV_CASES_INVALID, out)
                self.assertIn(needle, out["findings"])
                self.assertEqual(self.builds, [])

    def test_a_list_form_drive_runs_development_cases_on_a_runner_rendered_for_them(
            self) -> None:
        rendered: list[dict] = []

        def render(*, ir):
            rendered.append(ir)
            return "the development runner\n"

        self.tree(dev=_dev_cases())
        # A list-form `drive.step` is a one-call node's, so `drive_violations` would refuse
        # this loop IR; the row is about the render, and asks no kind.
        ctx = self.context(_self_test_ir(list_form=True), runner_seed_name="x_runner.f90",
                           render_dev_runner=render, spec_kind=None)
        out = self.self_test(ctx)
        self.assertTrue(out["ok"], out)
        (ir,) = rendered
        self.assertEqual(ir["drive"]["step"][0]["cases"], ["m0", "m0_cont", "d0"])
        public, dev = self.builds
        self.assertEqual(public["texts"]["x_runner.f90"], _SEEDS["x_runner.f90"])
        self.assertEqual(dev["texts"]["x_runner.f90"], "the development runner\n")

    def test_an_ir_with_no_public_case_needs_development_cases(self) -> None:
        ir = _self_test_ir()
        ir["case"]["test_case_set"] = []
        self.tree()
        out = self.self_test(self.context(ir))
        self.assertEqual((out["ok"], out["stage"]), (False, "cases"))
        self.assertIn("dev_cases.yaml", out["findings"])
        self.assertEqual(self.builds, [])
        # With development cases they alone run, and their tests decide; a case with no
        # `drive_as` is driven by the one `drive.step` entry.
        import yaml

        dev = yaml.safe_load(_dev_cases())
        del dev["cases"][0]["drive_as"]
        ir["io_contract"]["tests"] = []
        ir["io_contract"]["predicates"] = []
        self.tree(dev=yaml.safe_dump(dev))
        out = self.self_test(self.context(ir))
        self.assertTrue(out["ok"], out)
        self.assertEqual([t["test_id"] for t in out["tests"]], ["d_u"])
        self.assertEqual([r["command"][-1] for r in self.runs], ["d0"])

    def test_a_target_not_self_tested_says_why_and_records_nothing(self) -> None:
        self.tree()
        out = self.self_test(self.context(_self_test_ir(),
                                          self_test_unavailable="no local run"))
        self.assertEqual(out["category"], ww.CATEGORY_SELF_TEST_NOT_APPLICABLE)
        self.assertIn("no local run", out["findings"])
        self.assertEqual((self.builds, self.rows()), ([], []))


class _IrLineageCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.paths = wt.LineagePaths(
            homes_root=base / "homes", orchestration_id="orch_1", lineage_id="arid-ir",
            orchestration_dir=base / "repo" / "workspace" / "orchestrations" / "orch_1")
        self.paths.home.mkdir(parents=True, mode=0o700)
        self.paths.make_work_dirs()
        self.seed_names = wt.seed_tree(self.paths, _IR_SEEDS)
        self.reserved = wt.reserved_tree_names(self.seed_names, None, _IR_OUTPUTS)
        wt.write_lineage_record(self.paths, node_key="component/x@0.1.0",
                                started_at_utc="2026-10-24T00:00:00Z")

    def write(self, rel: str, text: str | bytes) -> Path:
        path = self.paths.tree / rel
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def assemble(self):
        return wt.assemble_ir_document(self.paths.tree, self.reserved)


class ReservedNamesTests(unittest.TestCase):
    def test_the_outputs_and_the_control_file_are_the_caller_s(self) -> None:
        self.assertEqual(wt.reserved_tree_names(("a.md",), "Makefile"),
                         frozenset({"a.md", "Makefile", wt.BUNDLE_MANIFEST_NAME}))
        self.assertEqual(wt.reserved_tree_names(("a.md",), None, _IR_OUTPUTS),
                         frozenset({"a.md", *_IR_OUTPUTS}))
        self.assertNotIn(wt.BUNDLE_MANIFEST_NAME,
                         wt.reserved_tree_names(("a.md",), None, _IR_OUTPUTS))


class IrAssemblyTests(_IrLineageCase):
    """`assemble_ir_document`: which of the two output files the tree holds decides the
    document; what the producer's contract makes of it is `test_workshop_producer`'s."""

    def test_an_ir_alone_is_the_ir_with_no_declaration(self) -> None:
        self.write(wt.IR_DOCUMENT_NAME, "schema_version: '1.0'\nmeta: {spec_kind: component}\n")
        self.assertEqual(self.assemble(), {
            "ir": {"schema_version": "1.0", "meta": {"spec_kind": "component"}},
            "compile_fail": None})

    def test_a_declaration_alone_is_the_declaration_with_no_ir(self) -> None:
        decl = {"input": "tests", "where": "§6", "what": "no test"}
        self.write(wt.COMPILE_FAIL_NAME, json.dumps(decl))
        self.assertEqual(self.assemble(), {"ir": None, "compile_fail": decl})

    def test_both_files_give_both_answers_for_the_contract_to_refuse(self) -> None:
        self.write(wt.IR_DOCUMENT_NAME, "meta: {}\n")
        self.write(wt.COMPILE_FAIL_NAME, '{"input": "tests", "where": "x", "what": "y"}')
        doc = self.assemble()
        self.assertEqual((doc["ir"], doc["compile_fail"]["input"]), ({"meta": {}}, "tests"))

    def test_a_null_declaration_is_a_finding_alone_or_beside_an_ir(self) -> None:
        """Round 1: `null` in `compile_fail.json` assembled as "no declaration", so a file the
        contract says is refused beside an IR was accepted there."""
        self.write(wt.COMPILE_FAIL_NAME, "null")
        for with_ir in (False, True):
            with self.subTest(with_ir=with_ir):
                if with_ir:
                    self.write(wt.IR_DOCUMENT_NAME, "meta: {}\n")
                failure = self.assemble()
                self.assertIsInstance(failure, wt.AssemblyFailure)
                self.assertEqual(failure.category, wt.IR_DOCUMENT_VIOLATION)
                self.assertIn("holds null", failure.findings)

    def test_neither_file_is_an_empty_tree(self) -> None:
        self.write("notes.md", "scratch\n")
        failure = self.assemble()
        self.assertIsInstance(failure, wt.AssemblyFailure)
        self.assertEqual(failure.category, wt.WORKSHOP_TREE_EMPTY)

    def test_each_unreadable_shape_is_a_finding_never_a_raise(self) -> None:
        outside = Path(self._tmp.name) / "outside.yaml"
        outside.write_text("meta: {}\n", encoding="utf-8")
        cases = {
            "not a mapping": ("- a\n- b\n", "must be a YAML mapping"),
            "not yaml": ("a: [\n", "cannot be parsed"),
            "not utf-8": (b"meta: \xff\n", "not UTF-8"),
            "a date": ("meta: {when: 2026-10-24}\n", "not a JSON value"),
        }
        for label, (text, needle) in cases.items():
            with self.subTest(case=label):
                (self.paths.tree / wt.IR_DOCUMENT_NAME).unlink(missing_ok=True)
                self.write(wt.IR_DOCUMENT_NAME, text)
                failure = self.assemble()
                self.assertIsInstance(failure, wt.AssemblyFailure)
                self.assertEqual(failure.category, wt.IR_DOCUMENT_VIOLATION)
                self.assertIn(needle, failure.findings)
        with self.subTest(case="a link"):
            (self.paths.tree / wt.IR_DOCUMENT_NAME).unlink()
            (self.paths.tree / wt.IR_DOCUMENT_NAME).symlink_to(outside)
            failure = self.assemble()
            self.assertEqual(failure.category, wt.IR_DOCUMENT_VIOLATION)
            self.assertIn("symbolic link", failure.findings)
        with self.subTest(case="a directory"):
            (self.paths.tree / wt.IR_DOCUMENT_NAME).unlink()
            (self.paths.tree / wt.IR_DOCUMENT_NAME).mkdir()
            self.assertEqual(self.assemble().category, wt.IR_DOCUMENT_VIOLATION)
        with self.subTest(case="a declaration that is not JSON"):
            (self.paths.tree / wt.IR_DOCUMENT_NAME).rmdir()
            self.write(wt.COMPILE_FAIL_NAME, "{not json")
            self.assertEqual(self.assemble().category, wt.IR_DOCUMENT_VIOLATION)

    def test_the_category_is_the_conductor_s(self) -> None:
        import tools.workflow_conductor as wc
        self.assertEqual(wt.IR_DOCUMENT_VIOLATION, wc.COMPILE_IR_DOCUMENT_VIOLATION)
        self.assertIn(wt.WORKSHOP_TREE_EMPTY, wc.COMPILE_DOCUMENT_FAILURE_CATEGORIES)
        self.assertEqual(wc.COMPILE_DOCUMENT_FAILURE_ROUTING[wt.WORKSHOP_TREE_EMPTY],
                         ("compile", "reuse"))

    def test_the_snapshot_keeps_the_outputs_and_drops_the_seeds(self) -> None:
        self.write(wt.IR_DOCUMENT_NAME, "meta: {}\n")
        self.write("tests.md", "edited\n")
        wt.snapshot_tree(self.paths, self.reserved - set(_IR_OUTPUTS))
        self.assertTrue((self.paths.snapshot / wt.IR_DOCUMENT_NAME).is_file())
        self.assertFalse((self.paths.snapshot / "tests.md").exists())


class LastLaunchTests(_IrLineageCase):
    def test_the_last_launch_is_recorded_and_ended_by_is_left_alone(self) -> None:
        wt.record_last_launch(self.paths, agent_run_id="a1", rc=0, ended_at_utc="t1")
        wt.record_last_launch(self.paths, agent_run_id="a2", rc=3, ended_at_utc="t2")
        doc = wt.read_lineage_record(self.paths)
        self.assertEqual(doc["last_launch"], {"agent_run_id": "a2", "rc": 3,
                                              "ended_at_utc": "t2"})
        self.assertIsNone(doc["ended_by"])


def _ir_context(paths: wt.LineagePaths, reserved, seen: list, **over) -> ww.WrapperContext:
    findings = list(over.pop("_findings", []))

    def validate(repo_root, ir_dir):
        seen.append((Path(ir_dir), {p.name: p.read_text() for p in Path(ir_dir).iterdir()}))
        return findings
    fields = dict(
        paths=paths, repo_root=Path("/nonexistent-checkout"), orchestration_id="orch_1",
        agent_run_id="arid-ir", reserved_names=reserved, seed_names=tuple(sorted(_IR_SEEDS)),
        max_wrapper_calls=5, lineage_deadline=time.time() + 600, ops=ww.IR_OPS,
        violations=lambda doc: None, assemble=wt.assemble_ir_document,
        declared_fail=lambda doc: (None if doc.get("compile_fail") is None
                                   else f"{doc['compile_fail']['input']} declared"),
        ir_yaml=lambda ir: "# host form\n" + json.dumps(ir, sort_keys=True) + "\n",
        sidecar_texts=(("dependency_graph.json", '{"g": 1}'),),
        validate_ir_dir=validate)
    fields.update(over)
    return ww.WrapperContext(**fields)


class WrapperCheckIrTests(_IrLineageCase):
    """`check_ir` (issue #534 step 2) with its callables stubbed: what it hands the validators,
    and in which order it stops. The real validators are driven by `test_workshop_producer`."""

    def test_the_validators_read_the_host_form_beside_the_sidecars(self) -> None:
        seen: list = []
        self.write(wt.IR_DOCUMENT_NAME, "meta: {spec_kind: component}\n")
        result = ww.run_wrapper_op(_ir_context(self.paths, self.reserved, seen), "check_ir")
        self.assertEqual(result, {"ok": True})
        ir_dir, files = seen[0]
        self.assertEqual(ir_dir, self.paths.home / "check")
        self.assertFalse(ir_dir.is_relative_to(self.paths.tree))
        self.assertEqual(files, {
            "spec.ir.yaml": '# host form\n{"meta": {"spec_kind": "component"}}\n',
            "dependency_graph.json": '{"g": 1}'})
        # emptied on every call: a file of the previous call's directory does not survive
        (ir_dir / "stale.txt").write_text("x")
        ww.run_wrapper_op(_ir_context(self.paths, self.reserved, seen), "check_ir")
        self.assertNotIn("stale.txt", seen[1][1])
        self.assertEqual(wt.read_lineage_record(self.paths)["wrapper_calls_used"], 2)
        rows = [json.loads(line) for line in
                self.paths.command_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(r["tool_name"], r["ok"], r["agent_run_id"]) for r in rows],
                         [("check_ir", True, "arid-ir")] * 2)

    def test_findings_are_returned_with_the_head_kept(self) -> None:
        seen: list = []
        self.write(wt.IR_DOCUMENT_NAME, "meta: {}\n")
        ctx = _ir_context(self.paths, self.reserved, seen,
                          _findings=["FIRST " + "a" * 50, "second " + "b" * 50],
                          capture_limit=40)
        result = ww.run_wrapper_op(ctx, "check_ir")
        self.assertEqual((result["ok"], result["category"], result["truncated"]),
                         (False, ww.CATEGORY_IR_STATIC, True))
        self.assertTrue(result["findings"].startswith("FIRST "))
        self.assertIn("...<omitted ", result["findings"])

    def test_it_stops_at_the_assembly_the_contract_and_a_declaration(self) -> None:
        seen: list = []
        failure = ww.run_wrapper_op(_ir_context(self.paths, self.reserved, seen), "check_ir")
        self.assertEqual(failure["category"], wt.WORKSHOP_TREE_EMPTY)
        self.write(wt.IR_DOCUMENT_NAME, "meta: {}\n")
        refused = ww.run_wrapper_op(_ir_context(
            self.paths, self.reserved, seen,
            violations=lambda doc: ("ir_document_violation", "spec_kind wrong")), "check_ir")
        self.assertEqual((refused["category"], refused["findings"]),
                         ("ir_document_violation", "spec_kind wrong"))
        (self.paths.tree / wt.IR_DOCUMENT_NAME).unlink()
        self.write(wt.COMPILE_FAIL_NAME, '{"input": "tests", "where": "a", "what": "b"}')
        declared = ww.run_wrapper_op(_ir_context(self.paths, self.reserved, seen), "check_ir")
        self.assertEqual(declared, {"ok": True, "declared_fail": "tests declared"})
        self.assertEqual(seen, [], "the validators ran on a tree that holds no IR to judge")

    def test_an_operation_the_lineage_does_not_serve_is_refused_before_it_is_counted(self) -> None:
        ir_ctx = _ir_context(self.paths, self.reserved, [], max_wrapper_calls=1)
        for op in ww.WRAPPER_OPS + ("nope",):
            with self.subTest(op=op):
                result = ww.run_wrapper_op(ir_ctx, op)
                self.assertEqual(result["category"], ww.CATEGORY_BAD_ARGUMENTS)
                self.assertNotIn("ended", result)
        record = wt.read_lineage_record(self.paths)
        self.assertEqual((record["wrapper_calls_used"], record["ended_by"]), (0, None))
        bundle_ctx = _context(self.paths, self.reserved, max_wrapper_calls=1)
        self.assertEqual(ww.run_wrapper_op(bundle_ctx, "check_ir")["category"],
                         ww.CATEGORY_BAD_ARGUMENTS)
        self.assertEqual(wt.read_lineage_record(self.paths)["wrapper_calls_used"], 0)
        # An op a context NAMES without the fields to serve it fails inside the operation:
        # feedback, counted.
        odd = _ir_context(self.paths, self.reserved, [], ops=("check_ir",), assemble=None)
        self.assertEqual(ww.run_wrapper_op(odd, "check_ir")["category"],
                         ww.CATEGORY_WRAPPER_ERROR)


class WrapperRunScriptTests(_IrLineageCase):
    """`run_script` (issue #771) with the build-runtime entry point replaced by a recorder:
    what it hands the library. The real run under bwrap is `test_bwrap_simulation`'s."""

    def setUp(self) -> None:
        super().setUp()
        self.calls: list[dict] = []

    def recorder(self, result=None):
        def record(args):
            # What the script would find in its tree when it starts.
            self.calls.append(dict(args) | {"_tests_md": (
                Path(args["project_dir"]) / "tests.md").read_text(encoding="utf-8")})
            if args.get("on_spawn"):
                args["on_spawn"](4242)
            return result or {"ok": True, "return_code": 0, "stdout": "built\n", "stderr": ""}
        return record

    def context(self, **over) -> ww.WrapperContext:
        fields = dict(
            script_argv_prefix=("/opt/py/bin/python3",),
            base_env=(("HOME", "/tmp"), ("PATH", "/usr/bin"), ("PYTHONPATH", "/opt/site")),
            seed_texts=tuple(sorted(_IR_SEEDS.items())))
        fields.update(over)
        return _ir_context(self.paths, self.reserved, [], **fields)

    def call(self, ctx, arguments, result=None, on_spawn=None):
        from unittest import mock

        with mock.patch("tools.build_runtime.tool_run_program", self.recorder(result)):
            return ww.run_wrapper_op(ctx, "run_script", arguments, on_spawn=on_spawn)

    def test_run_script_composes_the_interpreter_the_script_and_the_tree(self) -> None:
        spawned: list[int] = []
        out = self.call(self.context(), {"script": "gen/build.py"}, on_spawn=spawned.append)
        self.assertTrue(out["ok"], out)
        # The process group reaches the host, which kills a script still running when the
        # lineage ends.
        self.assertEqual(spawned, [4242])
        call = self.calls[0]
        self.assertEqual(call["command"], ["/opt/py/bin/python3", "gen/build.py"])
        self.assertEqual(call["project_dir"], str(self.paths.tree))
        self.assertEqual(call["env"], {"HOME": "/tmp", "PATH": "/usr/bin",
                                       "PYTHONPATH": "/opt/site"})
        self.assertEqual(call["command_log_path"], str(self.paths.command_log))
        self.assertEqual((call["orchestration_id"], call["agent_run_id"]),
                         ("orch_1", "arid-ir"))
        self.assertEqual(call["capture_limit"], ww.DEFAULT_CAPTURE_LIMIT)
        prefix = call["sandbox_argv_prefix"]
        self.assertEqual([prefix[i + 1] for i, a in enumerate(prefix) if a == "--bind"],
                         [str(self.paths.tree.resolve())])
        self.assertEqual(prefix[prefix.index("--chdir") + 1], str(self.paths.tree.resolve()))
        i = prefix.index("PYTHONPATH")
        self.assertEqual((prefix[i - 1], prefix[i + 1]), ("--setenv", "/opt/site"))
        self.assertEqual(wt.read_lineage_record(self.paths)["wrapper_calls_used"], 1)
        # Each stream is cut at the context's capture limit, not the library's default.
        self.call(self.context(capture_limit=37), {"script": "b.py"})
        self.assertEqual(self.calls[-1]["capture_limit"], 37)

    def test_run_script_is_bounded_by_its_timeout_and_the_lineage_s_remaining_time(self) -> None:
        self.call(self.context(script_timeout_sec=7), {"script": "b.py"})
        self.assertEqual(self.calls[-1]["timeout_sec"], 7)
        self.call(self.context(lineage_deadline=time.time() + 3600), {"script": "b.py"})
        self.assertEqual(self.calls[-1]["timeout_sec"], 600)
        self.call(self.context(lineage_deadline=time.time() + 30), {"script": "b.py"})
        self.assertLessEqual(self.calls[-1]["timeout_sec"], 30)
        self.assertGreaterEqual(self.calls[-1]["timeout_sec"], 25)

    def test_run_script_returns_the_command_feedback(self) -> None:
        self.assertEqual(self.call(self.context(), {"script": "b.py"}),
                         {"ok": True, "rc": 0, "stdout": "built\n", "stderr": ""})
        failed = self.call(self.context(), {"script": "b.py"},
                           {"ok": False, "return_code": 1, "stdout": "x" * 3,
                            "stderr": "Traceback ...<omitted 9 chars>... Error"})
        self.assertEqual(failed, {"ok": False, "rc": 1, "stdout": "xxx",
                                  "stderr": "Traceback ...<omitted 9 chars>... Error",
                                  "truncated": True})
        timed_out = self.call(self.context(), {"script": "b.py"},
                              {"ok": False, "return_code": None, "stdout": "", "stderr": "",
                               "error": "timeout: exceeded 600 sec"})
        self.assertEqual(timed_out["error"], "timeout: exceeded 600 sec")
        self.assertFalse(timed_out["ok"])
        missing = ww.run_wrapper_op(self.context(), "run_script", {})
        self.assertEqual(missing["category"], ww.CATEGORY_WRAPPER_ERROR)

    def test_the_seeds_are_the_host_s_before_the_script_runs(self) -> None:
        self.write("tests.md", "the leaf's edit\n")
        self.call(self.context(), {"script": "b.py"})
        self.assertEqual(self.calls[0]["_tests_md"], _IR_SEEDS["tests.md"])

    def test_a_bundle_lineage_is_not_served_run_script(self) -> None:
        bundle_ctx = _context(self.paths, self.reserved, max_wrapper_calls=1)
        result = ww.run_wrapper_op(bundle_ctx, "run_script", {"script": "b.py"})
        self.assertEqual(result["category"], ww.CATEGORY_BAD_ARGUMENTS)
        self.assertNotIn("ended", result)
        self.assertEqual(wt.read_lineage_record(self.paths)["wrapper_calls_used"], 0)
