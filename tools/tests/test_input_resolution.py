"""Step rules, Exchanges and the host's step plan (`tools/step_rules.py`,
`tools/input_resolution.py`, issue #865 Parts 2 and 3)."""

from __future__ import annotations

import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

import numpy as np

from tools.input_resolution import (
    CaseContext,
    Plan,
    Refusal,
    case_events,
    case_periods,
    resolve,
)
from tools.primary_evidence import Binding
from tools.step_rules import (
    Exchange,
    StepRules,
    StepRulesError,
    exchange_violations,
    load_exchanges,
    load_step_rules,
    parse_exchanges,
    parse_step_rules,
    step_rules_fence,
    step_rules_violations,
)

F = Fraction


def _case(t_end: float = 6.0, t_start: float = 0.0, **inputs: object) -> CaseContext:
    return CaseContext("c", inputs, {"h": np.array([[1.0, 4.0], [2.0, 1.0]])}, {},
                       t_start, t_end)


_CHOICES = parse_step_rules('dt_choices: ["2", "1"]\n')
_DT_MAX = parse_step_rules(
    'intermediates:\n  lam: "max(sqrt(initial.h)) / inputs.dx"\n'
    'dt_max: "inputs.scale / derived.lam"\n')


class ResolveTests(unittest.TestCase):
    def test_row6_of_the_note(self) -> None:
        """1 s or 2 s (2 the default), an observation at 3 s with no interpolation: with no
        explicit dt 1 s is chosen, and an explicit 2 s is refused."""
        events = (F(3),)
        self.assertEqual(resolve(_CHOICES, _case(), events), Plan(F(1), 6, {F(3): 3, F(6): 6}))
        self.assertEqual(resolve(_CHOICES, _case(), ()).dt, F(2))
        refused = resolve(_CHOICES, _case(), events, explicit_dt="2")
        self.assertIsInstance(refused, Refusal)
        self.assertIn("does not land on the event times ['3']", refused.reason)
        self.assertIn("not among dt_choices",
                      resolve(_CHOICES, _case(), (), explicit_dt="0.5").reason)
        self.assertIn("no dt of dt_choices lands on every event time: ",
                      resolve(_CHOICES, _case(5.5), ()).reason)
        self.assertIn("dt_choices is empty",
                      resolve(parse_step_rules("dt_choices: []\n"), _case(), ()).reason)

    def test_dt_max_takes_the_least_count_that_lands_on_every_event(self) -> None:
        """dt_max = 0.5 / (2 / 0.25) = 0.0625. Over T = 0.3, ceil(4.8) = 5 steps alone; an
        observation at 0.1 (a third of T) makes it the next multiple of 3, and one at 0.15 too
        (a half: the multiple of lcm(3, 2) = 6)."""
        long = _case(0.3, dx=0.25, scale=0.5)
        self.assertEqual(resolve(_DT_MAX, long, ()).n_step, 5)
        self.assertEqual(resolve(_DT_MAX, long, (F(1, 10),)).n_step, 6)
        self.assertEqual(resolve(_DT_MAX, long, (F(1, 10), F(3, 20))),
                         Plan(F(1, 20), 6, {F(1, 10): 2, F(3, 20): 3, F(3, 10): 6}))
        case = _case(0.2, dx=0.25, scale=0.5)
        self.assertEqual(resolve(_DT_MAX, case, (), explicit_dt="0.05").n_step, 4)
        self.assertIn("exceeds dt_max", resolve(_DT_MAX, case, (), explicit_dt="0.1").reason)
        self.assertIn("does not land",
                      resolve(_DT_MAX, case, (F(1, 10),), explicit_dt="0.04").reason)
        # dt_max is its float64 value taken exactly: 0.3 is below the decimal 0.3, so a span
        # of 0.3 takes 2 steps, and an explicit 0.3 exceeds it
        d03 = parse_step_rules('dt_max: "inputs.d"\n')
        self.assertEqual(resolve(d03, _case(0.3, d=0.3), ()).n_step, 2)
        self.assertIn("float64 value is 0.29999999999999999",
                      resolve(d03, _case(0.3, d=0.3), (), explicit_dt="0.3").reason)

    def test_a_loop_that_does_not_start_at_zero(self) -> None:
        """Every count is from t_start: [0.3, 1.3] with an event at 0.8 (neither time is a
        multiple of the step, so a count from 0 misses or miscounts)."""
        events = (F(4, 5),)
        self.assertEqual(resolve(parse_step_rules('dt_choices: ["0.4", "0.25"]\n'),
                                 _case(1.3, 0.3), events),
                         Plan(F(1, 4), 4, {F(4, 5): 2, F(13, 10): 4}))
        # dt_max = 1.2 / 8 = 0.15: ceil(1 / 0.15) = 7, and the event at the half makes it 8
        shifted = _case(1.3, 0.3, dx=0.25, scale=1.2)
        self.assertEqual(resolve(_DT_MAX, shifted, events),
                         Plan(F(1, 8), 8, {F(4, 5): 4, F(13, 10): 8}))
        self.assertEqual(resolve(_DT_MAX, shifted, events, explicit_dt="0.125").n_step, 8)
        self.assertIn("does not land on the event times",
                      resolve(_DT_MAX, shifted, (F(3, 4),), explicit_dt="0.125").reason)

    def test_a_coordinate_and_a_constant_are_read(self) -> None:
        rules = parse_step_rules('dt_max: "max(x) / (2 * pi)"\n')
        case = CaseContext("c", {}, {}, {"x": np.array([0.5, 1.0])}, 0.0, 1.0)
        self.assertEqual(resolve(rules, case, ()).n_step, 7)   # ceil(2 pi)

    def test_refusals(self) -> None:
        case = _case(0.2, dx=0.25, scale=0.5)
        self.assertIn("is not after t_start", resolve(_DT_MAX, _case(-0.2), ()).reason)
        self.assertIn("is not after t_start", resolve(_DT_MAX, _case(0.0), ()).reason)
        self.assertIn("outside [t_start, t_end]", resolve(_DT_MAX, case, (F(3, 10),)).reason)
        self.assertIn("outside [t_start, t_end]", resolve(_DT_MAX, case, (F(-1, 10),)).reason)
        # an observation of the initial state lands on step 0 of any step
        self.assertEqual(resolve(_DT_MAX, case, (F(0),)).event_steps[F(0)], 0)
        self.assertIn("not a number > 0", resolve(
            parse_step_rules('dt_max: "inputs.d"\n'), _case(0.2, d=[0.1, 0.2]), ()).reason)
        self.assertIn("not a number > 0",
                      resolve(_DT_MAX, _case(0.2, dx=0.25, scale=-1.0), ()).reason)
        self.assertIn("has no value on this case",
                      resolve(_DT_MAX, _case(0.2, dx=0.0, scale=1.0), ()).reason)
        self.assertIn("inputs.scale is not a key of this case's inputs",
                      resolve(_DT_MAX, _case(0.2, dx=0.25), ()).reason)
        for spelled in ("1e-3", "0", "-0.1"):
            self.assertIn("not a positive decimal",
                          resolve(_DT_MAX, case, (), explicit_dt=spelled).reason)

    def test_an_exchange_interval_is_a_whole_number_of_steps(self) -> None:
        """Part 3: 2 s misses a 3 s interval, so 1 s is chosen and an explicit 2 s refused.
        Under dt_max (5 steps over 0.3) an interval of a third of the span makes 6, one of
        twice the span changes nothing, and one of 3/2 of it makes the multiple of 2; an
        interval is no event (`event_steps` holds none, and one past t_end is no refusal)."""
        self.assertEqual(resolve(_CHOICES, _case(), (), periods=(F(3),)),
                         Plan(F(1), 6, {F(6): 6}))
        self.assertIn("does not land on the exchange intervals ['3']",
                      resolve(_CHOICES, _case(), (), "2", (F(3),)).reason)
        self.assertIn("every event time and exchange interval: 2 misses the exchange "
                      "intervals ['3']",
                      resolve(parse_step_rules('dt_choices: ["2"]\n'), _case(), (),
                              periods=(F(3),)).reason)
        long = _case(0.3, dx=0.25, scale=0.5)
        self.assertEqual(resolve(_DT_MAX, long, (), periods=(F(1, 10),)).n_step, 6)
        self.assertEqual(resolve(_DT_MAX, long, (), periods=(F(3, 5),)),
                         Plan(F(3, 50), 5, {F(3, 10): 5}))
        self.assertEqual(resolve(_DT_MAX, long, (), periods=(F(9, 20),)).n_step, 6)
        self.assertIn("does not land on the exchange intervals ['1/20 (0.05)']",
                      resolve(_DT_MAX, long, (), "0.03", (F(1, 20),)).reason)


class CasePeriodsTests(unittest.TestCase):
    _EX = (Exchange("cor", "every", {}), Exchange("plain", None, {"to": "dyn"}))

    def test_the_interval_is_the_bound_input(self) -> None:
        bindings = {"every": Binding("inputs", "phys.every")}
        self.assertEqual(case_periods({"phys": {"every": 0.02}}, bindings, self._EX),
                         (F(1, 50),))
        self.assertEqual(case_periods({}, {}, self._EX[1:]), ())

    def test_an_interval_that_is_no_positive_number_is_a_refusal(self) -> None:
        bindings = {"every": Binding("inputs", "phys.every")}
        for value, said in ((0.0, "not a number > 0"), (-1.0, "not a number > 0"),
                            ([0.1, 0.2], "not a number > 0"), ("x", "inputs.phys.every"),
                            (float("inf"), "inputs.phys.every")):
            with self.subTest(value=value):
                got = case_periods({"phys": {"every": value}}, bindings, self._EX)
                self.assertIsInstance(got, Refusal)
                self.assertIn(said, got.reason)
        self.assertIn("is not a key", case_periods({}, bindings, self._EX).reason)
        self.assertIn("is not bound to an inputs.<path>", case_periods(
            {}, {"every": Binding("derived", "k")}, self._EX).reason)


class ExchangesTests(unittest.TestCase):
    def _spec(self, exchanges: str, rules: bool = True) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "controlled_spec.md"
        step = "### 6.1 Step rules\n```\ndt_choices: [\"1\"]\n```\n" if rules else ""
        path.write_text(f"## 6. P\n{step}### 6.2 Exchanges\n```yaml\n{exchanges}```\n"
                        "## 7. Q\n", encoding="utf-8")
        return path

    def test_the_block_is_read_and_its_other_keys_kept_opaque(self) -> None:
        spec = self._spec("exchanges:\n  - id: cor\n    argument: every\n"
                          "    sampling: cell_mean\n    quantities: [hu, hv]\n  - id: p\n")
        self.assertEqual(load_exchanges(spec), (
            Exchange("cor", "every", {"sampling": "cell_mean", "quantities": ["hu", "hv"]}),
            Exchange("p", None, {})))
        self.assertEqual(exchange_violations(spec, frozenset({"every"})), [])
        tmp = self._spec("x: 1\n")
        tmp.write_text("## 6. P\nprose\n", encoding="utf-8")
        self.assertEqual(load_exchanges(tmp), ())
        self.assertEqual(exchange_violations(tmp, frozenset()), [])

    def test_compile_refuses_what_the_reader_refuses_and_a_wrong_argument(self) -> None:
        for body, said in (
                ("- id: a\n", "the block is not one key `exchanges:`"),
                ("exchanges: {a: 1}\n", "the block is not one key `exchanges:`"),
                ("exchanges:\n  - id: a\n  - id: a\n", "id 'a' is stated twice"),
                ("exchanges:\n  - argument: k\n", "entry 1 has no `id` string"),
                ("exchanges:\n  - id: a\n    argument: [k]\n", "`argument` is not a dummy"),
                ("exchanges:\n  - a\n", "entry 1 is not a mapping")):
            with self.subTest(body=body):
                spec = self._spec(body)
                (got,) = exchange_violations(spec, frozenset({"k"}))
                self.assertIn(said, got)
                with self.assertRaises(StepRulesError):
                    load_exchanges(spec)
                self.assertRaises(StepRulesError, parse_exchanges, body)
        (got,) = exchange_violations(self._spec("exchanges:\n  - id: a\n    argument: k\n"),
                                     frozenset({"dt"}))
        self.assertIn("argument 'k' is not a rank-0 real `in` dummy of the node's __step", got)
        (got,) = exchange_violations(
            self._spec("exchanges:\n  - id: a\n    argument: k\n", rules=False),
            frozenset({"k"}))
        self.assertIn("needs a Step rules subsection", got)
        broken = self._spec("exchanges:\n  - id: a\n    argument: k\n")
        broken.write_text(broken.read_text().replace("### 6.1 Step rules\n",
                                                     "### 6.1 Step rules\n```\nx\n```\n"))
        self.assertTrue(step_rules_violations(broken))
        self.assertEqual(exchange_violations(broken, frozenset({"k"})), [])
        self.assertEqual(exchange_violations(self._spec("exchanges:\n  - id: a\n",
                                                        rules=False), frozenset()), [])


class EventsTests(unittest.TestCase):
    def test_a_case_takes_its_experiments_observations_and_a_continuation_its_base(self) -> None:
        mapped = {"e1": ["a", "b"], "e2": ["b"]}
        observe = {"e1": ["0.1"], "e2": ["0.05", "0.1"]}
        self.assertEqual(case_events("b", 0.2, mapped, observe),
                         (F(1, 20), F(1, 10), F(1, 5)))
        self.assertEqual(case_events("z", 0.2, mapped, observe), (F(1, 5),))
        self.assertEqual(case_events("a_cont", 0.2, mapped, observe, {"a_cont": "a"}),
                         (F(1, 10), F(1, 5)))


class GrammarTests(unittest.TestCase):
    def _refused(self, body: str) -> str:
        with self.assertRaises(StepRulesError) as ctx:
            parse_step_rules(body)
        return str(ctx.exception)

    def test_malformed_blocks_are_refused(self) -> None:
        self.assertIn("exactly one of", self._refused("intermediates: {a: '1'}\n"))
        self.assertIn("unknown keys ['dt']", self._refused('dt: "1"\ndt_max: "1"\n'))
        self.assertIn("not a positive decimal", self._refused('dt_choices: [1]\n'))
        self.assertIn("not a positive decimal", self._refused('dt_choices: ["0"]\n'))
        self.assertIn("not a positive decimal", self._refused('dt_choices: ["\u0663"]\n'))
        self.assertIn("dt_choices is not a list", self._refused('dt_choices: "1"\n'))
        self.assertIn("dt_max is not a string expression", self._refused("dt_max: 1\n"))
        self.assertIn("the block is not a mapping", self._refused('- dt_max: "1"\n'))
        self.assertIn("intermediates is not a mapping", self._refused(
            'intermediates: ["a"]\ndt_max: "1"\n'))
        self.assertIn("at('<case>') is not admitted", self._refused(
            'dt_max: "at(\'c\').inputs.d"\n'))
        self.assertIn("final.h is not admitted", self._refused('dt_max: "max(final.h)"\n'))
        self.assertIn("derived.b is not an intermediate written before it", self._refused(
            "intermediates: {a: 'derived.b', b: '1'}\ndt_max: 'derived.a'\n"))

    def test_the_subsection_is_found_by_its_title_under_section6(self) -> None:
        text = ("## 5. API\n\n### 6.1 Step rules\n\n```yaml\nx\n```\n"
                "## 6. Parameters\n\n### 6.1 The input contract\n\n```yaml\nnot: rules\n```\n"
                "### 6.2 Step rules\n\n```yaml\n# ## 7. a comment\ndt_max: '1'\n```\n"
                "### 6.3 Another subsection\n\n```yaml\nnot: rules\n```\n"
                "## 7. Prohibitions\n")
        self.assertEqual(step_rules_fence(text), ("# ## 7. a comment\ndt_max: '1'\n", None))
        self.assertEqual(step_rules_fence("## 6. Parameters\n\nprose\n"), (None, None))
        self.assertEqual(step_rules_fence(
            "## 6. P\n### 6.1 Step rules (draft)\n```\ndt_max: '1'\n```\n"), (None, None))
        self.assertEqual(step_rules_fence(
            "## 5. API\n### 6.1 Step rules\n```\ndt_max: '1'\n```\n"), (None, None))
        self.assertIn("more than one Step rules subsection", step_rules_fence(
            "## 6. P\n### 6.1 Step rules\n```\na\n```\n### 6.2 Step rules\n```\nb\n```\n")[1])
        self.assertIn("2 fenced blocks", step_rules_fence(
            "## 6. P\n### 6.1 Step rules\n```\na\n```\n```\nb\n```\n")[1])


class CompileAndReaderTests(unittest.TestCase):
    """Compile (`step_rules_violations`) and a reader (`load_step_rules`) take one block alike."""

    def _spec(self, text: str) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "controlled_spec.md"
        path.write_text(text, encoding="utf-8")
        return path

    def test_both_refuse_or_admit_the_same_block(self) -> None:
        good = self._spec("## 6. P\n### 6.1 Step rules\n```\ndt_choices: [\"1\"]\n```\n")
        self.assertEqual(step_rules_violations(good), [])
        self.assertEqual(load_step_rules(good), StepRules((), (F(1),), None))
        self.assertIsNone(load_step_rules(self._spec("## 6. P\n\nprose\n")))
        for text in ("## 6. P\n### 6.1 Step rules\n```\na: 1\n```\n### 6.2 Step rules\n",
                     "## 6. P\n### 6.1 Step rules\nno fence\n",
                     "## 6. P\n### 6.1 Step rules\n```\ndt: 1\n```\n"):
            with self.subTest(text=text):
                spec = self._spec(text)
                self.assertTrue(step_rules_violations(spec))
                with self.assertRaises(StepRulesError):
                    load_step_rules(spec)


if __name__ == "__main__":
    unittest.main()
