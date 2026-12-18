"""The suite's default xdist scheduler (`tools/tests/conftest.py::pytest_cmdline_main`).

Driven on a stand-in `config.option`, so the rows need neither xdist nor a worker: under `-n N`
with `--dist` left at its default `no`, the hook picks `worksteal`; every other combination is
left as given. A live run under `-n 2 -v` prints `scheduling tests via WorkStealingScheduling`
(nothing under `-q`; the measurement is in the hook's docstring)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from tools.tests import conftest


def _decide(**option) -> SimpleNamespace:
    config = SimpleNamespace(option=SimpleNamespace(**option))
    # `firstresult`: a value would end pytest's session
    assert conftest.pytest_cmdline_main(config) is None
    return config.option


class DefaultSchedulerTests(unittest.TestCase):
    def test_workers_with_no_dist_steal(self) -> None:
        self.assertEqual(_decide(numprocesses=24, dist="no").dist, "worksteal")
        self.assertEqual(_decide(numprocesses="auto", dist="no").dist, "worksteal")

    def test_an_explicit_dist_is_kept(self) -> None:
        for dist in ("load", "loadfile", "loadscope", "each"):
            with self.subTest(dist=dist):
                self.assertEqual(_decide(numprocesses=24, dist=dist).dist, dist)

    def test_no_workers_is_left_alone(self) -> None:
        for n in (None, 0):
            with self.subTest(numprocesses=n):
                self.assertEqual(_decide(numprocesses=n, dist="no").dist, "no")

    def test_the_hook_runs_before_xdist_s_own(self) -> None:
        """xdist's `pytest_cmdline_main` is `tryfirst` too and turns `dist == "no"` into `load`
        under `-n`, after which this hook sees nothing to do. Measured 2026-11-11: without the
        marker, `-n 2 -v` prints `scheduling tests via LoadScheduling` again while every row
        above stays green, so the marker is pinned here as declared."""
        self.assertIs(conftest.pytest_cmdline_main.pytest_impl.get("tryfirst"), True)

    def test_without_xdist_the_options_are_absent_and_nothing_is_set(self) -> None:
        option = _decide()
        self.assertFalse(hasattr(option, "dist"))


class SuiteShardOptionTests(unittest.TestCase):
    """`--suite-shard I/N` is checked by the same hook, on the controller, because under xdist
    the controller collects nothing and a value refused only at collection ends the run as
    "no active workers" without the message."""

    def test_a_shard_within_its_count_is_accepted(self) -> None:
        for value in ("1/1", "1/3", "3/3"):
            with self.subTest(value=value):
                _decide(suite_shard=value)

    def test_a_malformed_shard_is_a_usage_error(self) -> None:
        import pytest
        for value in ("0/3", "4/3", "abc", "1/3/2", "/3"):
            with self.subTest(value=value), self.assertRaises(pytest.UsageError):
                _decide(suite_shard=value)


class E2eSelectionTests(unittest.TestCase):
    """Tests marked `e2e` leave the default suite and come back with `--e2e`."""

    @staticmethod
    def _select(e2e: bool) -> tuple[list[str], list[str]]:
        # `e2e_b` carries `e2e`; `workflow_e2e_d` only `workflow_e2e`, until collection adds it
        class Item(SimpleNamespace):
            def get_closest_marker(self, mark):
                return object() if mark in self.marks else None

            def add_marker(self, mark):
                self.marks.add(mark)

        items = [Item(name=name, marks={name.rsplit("_", 1)[0]} - {"unit"})
                 for name in ("unit_a", "e2e_b", "unit_c", "workflow_e2e_d")]
        for item in items:
            conftest.pytest_itemcollected(item)
        dropped: list[str] = []
        config = SimpleNamespace(
            option=SimpleNamespace(), getoption=lambda name: e2e,
            hook=SimpleNamespace(pytest_deselected=lambda items: dropped.extend(
                item.name for item in items)))
        conftest.pytest_collection_modifyitems(config, items)
        return [item.name for item in items], dropped

    def test_e2e_is_deselected_by_default(self) -> None:
        self.assertEqual(self._select(False), (["unit_a", "unit_c"], ["e2e_b", "workflow_e2e_d"]))

    def test_the_option_keeps_it(self) -> None:
        self.assertEqual(self._select(True),
                         (["unit_a", "e2e_b", "unit_c", "workflow_e2e_d"], []))


if __name__ == "__main__":
    unittest.main()
