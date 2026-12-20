"""The host's step plan (issue #865, Part 2).

`resolve` is the step plan: from a node's Step rules (`tools/step_rules.py`), one case's inputs
and initial state, the case's `t_start` / `t_end` and the times the step must land on
(`case_events`), it returns the step and the step count in exact fractions, or the reason no
step is admitted. The step also lands on the case's exchange intervals (`case_periods`, issue
#865 Part 3). It decides nothing from anything else and writes nothing.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

import numpy as np

from tools.step_rules import DECIMAL, Exchange, StepRules


@dataclass(frozen=True)
class CaseContext:
    """What the plan of one case reads: its authored inputs, its host-evaluated initial state
    (variable -> number or array), its coordinate arrays and the values of its `drive.loop`
    `t_start` and `t_end`."""
    case_id: str
    inputs: Mapping[str, Any]
    initial: Mapping[str, Any]
    coordinates: Mapping[str, Any]
    t_start: float
    t_end: float


@dataclass(frozen=True)
class Plan:
    """`dt` is exact: the span of the loop as the decimals its times are written as, over
    `n_step`. A driver that computes `(t_end - t_start) / n_step` in float64 may differ from
    `float(dt)` by an ulp; `n_step` is the plan's integer fact."""
    dt: Fraction
    n_step: int
    event_steps: dict[Fraction, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Refusal:
    reason: str


@dataclass(frozen=True)
class LoopCase:
    """One case of an IR as the step plan reads it, and the `n_step` its loop runs by."""
    context: CaseContext
    n_step: float


def loop_cases(ir: Mapping[str, Any]) -> dict[str, LoopCase]:
    """case_id -> `LoopCase` of every case of an IR, as the host evaluates the case
    (`primary_evidence._evaluate_cases`: a continuation is its base's configuration, an
    `xfail`-only case may carry a stand-in value). The IR's `drive.loop` binds its four keys to
    `inputs.*` or `derived.*` (gate (u) refuses one bound to `state.*`; `drive_violations`, the
    rest). Raises `PrimaryEvidenceError` when a case does not evaluate."""
    from tools.primary_evidence import (
        _evaluate_cases,
        _evaluation_cases,
        coordinate_arrays,
        drive_model,
        resolve_input_value,
        snapshot_schema,
    )

    loop = drive_model(ir).block.loop or {}
    schema = snapshot_schema(ir) or {}
    raw = _evaluation_cases(ir)
    out: dict[str, LoopCase] = {}
    for cid, values in _evaluate_cases(ir).items():
        inputs = raw[cid].get("inputs") if isinstance(raw[cid].get("inputs"), dict) else {}
        host = {key: float(resolve_input_value(inputs, b.ref) if b.kind == "inputs"
                           else values.derived[b.ref]) for key, b in loop.items()}
        context = CaseContext(cid, inputs, values.initial,
                              coordinate_arrays(schema, inputs, None, refusal_subject=True),
                              host["t_start"], host["t_end"])
        out[cid] = LoopCase(context, host["n_step"])
    return out


def case_events(case_id: str, t_end: float, experiment_cases: Mapping[str, Iterable[str]],
                observations: Mapping[str, Iterable[str]],
                continuations: Mapping[str, str] | None = None) -> tuple[Fraction, ...]:
    """The times the step of `case_id` must land on, ascending: its `t_end`, and the
    observation times (decimal strings) of every experiment whose cases include it. A
    continuation case (`continuations`: case -> base) takes its base's: gate (t) refuses an
    `experiment_cases:` line that names a continuation."""
    cid = (continuations or {}).get(case_id, case_id)
    events = {_exact(t_end)}
    for experiment, cases in experiment_cases.items():
        if cid in set(cases):
            events.update(Fraction(str(t).strip()) for t in observations.get(experiment, ()))
    return tuple(sorted(events))


def case_periods(inputs: Mapping[str, Any], bindings: Mapping[str, Any],
                 exchanges: Iterable[Exchange]) -> tuple[Fraction, ...] | Refusal:
    """The interval, in seconds, of each exchange of ``exchanges`` that has an `argument`, as
    the case's ``inputs`` hold it: ``bindings`` are the `arguments` of the case's `drive.step`
    entry (dummy -> `primary_evidence.Binding`), which bind the dummy to an `inputs.<path>`
    (gate (u) requires it: the interval is read before the step is chosen, so a `derived` value
    that may read the step cannot hold it). A continuation's ``inputs`` are its base's. An
    interval that is no positive finite number is a refusal, as a step the rules admit none
    of is (an `xfail` guard case over the interval is one)."""
    from tools.primary_evidence import PrimaryEvidenceError, resolve_input_value

    out: list[Fraction] = []
    for exchange in exchanges:
        if exchange.argument is None:
            continue
        binding = bindings.get(exchange.argument)
        if binding is None or binding.kind != "inputs":
            return Refusal(f"exchange {exchange.id}: the {exchange.argument} argument of "
                           "drive.step is not bound to an inputs.<path>")
        try:
            value = resolve_input_value(inputs, binding.ref)
        except PrimaryEvidenceError as exc:
            return Refusal(f"exchange {exchange.id}: {exc}")
        if np.ndim(value) != 0 or not float(value) > 0:
            return Refusal(f"exchange {exchange.id}: the interval inputs.{binding.ref} is "
                           f"{value!r}, not a number > 0")
        out.append(_exact(value))
    return tuple(out)


def resolve(rules: StepRules, case: CaseContext, events: Iterable[Fraction],
            explicit_dt: str | None = None, periods: Iterable[Fraction] = ()
            ) -> Plan | Refusal:
    """The step plan of one case, or why none is admitted. Each of ``periods`` (an exchange
    interval, `case_periods`) is a whole number of steps, as each event time lies a whole
    number of steps after `t_start`; a period is no event, and may exceed the span."""
    t0, t1 = _exact(case.t_start), _exact(case.t_end)
    span = t1 - t0
    if span <= 0:
        return Refusal(f"t_end {case.t_end!r} is not after t_start {case.t_start!r}")
    times = set(events) | {t1}
    outside = sorted(t for t in times if not t0 <= t <= t1)
    if outside:
        return Refusal(f"event times {[_spell(t) for t in outside]} are outside "
                       f"[t_start, t_end] = [{case.t_start!r}, {case.t_end!r}]")
    explicit = None
    if explicit_dt is not None:
        if not isinstance(explicit_dt, str) or not DECIMAL.match(explicit_dt.strip()) \
                or Fraction(explicit_dt.strip()) <= 0:
            return Refusal(f"the explicit dt {explicit_dt!r} is not a positive decimal string")
        explicit = Fraction(explicit_dt.strip())

    intervals = sorted(set(periods))

    def missed(dt: Fraction) -> list[Fraction]:
        return [t for t in sorted(times) if ((t - t0) / dt).denominator != 1]

    def unaligned(dt: Fraction) -> list[Fraction]:
        return [p for p in intervals if (p / dt).denominator != 1]

    def off(dt: Fraction) -> str:
        """What ``dt`` does not land on, '' when nothing."""
        parts = []
        if missed(dt):
            parts.append(f"the event times {[_spell(t) for t in missed(dt)]}")
        if unaligned(dt):
            parts.append(f"the exchange intervals {[_spell(p) for p in unaligned(dt)]}")
        return " and ".join(parts)

    def plan(dt: Fraction) -> Plan:
        return Plan(dt, int(span / dt), {t: int((t - t0) / dt) for t in sorted(times)})

    if rules.dt_choices is not None:
        if explicit is not None:
            if explicit not in rules.dt_choices:
                return Refusal(f"the explicit dt {explicit_dt} is not among dt_choices "
                               f"{[_spell(c) for c in rules.dt_choices]}")
            if off(explicit):
                return Refusal(f"the explicit dt {explicit_dt} does not land on "
                               f"{off(explicit)}")
            return plan(explicit)
        for choice in rules.dt_choices:
            if not off(choice):
                return plan(choice)
        if not rules.dt_choices:
            return Refusal("dt_choices is empty: no step is admitted")
        return Refusal("no dt of dt_choices lands on every event time"
                       + (" and exchange interval" if intervals else "") + ": "
                       + "; ".join(f"{_spell(c)} misses {off(c)}" for c in rules.dt_choices))

    value = _evaluate_dt_max(rules, case)
    if isinstance(value, Refusal):
        return value
    if explicit is not None:
        if explicit > value:
            return Refusal(f"the explicit dt {explicit_dt} exceeds dt_max, whose float64 "
                           f"value is {float(value):.17g}")
        if off(explicit):
            return Refusal(f"the explicit dt {explicit_dt} does not land on {off(explicit)}")
        return plan(explicit)
    lcm = 1
    for t in times:
        lcm = math.lcm(lcm, ((t - t0) / span).denominator)
    for p in intervals:   # dt = span / n divides p when n is a multiple of (p / span)'s q
        lcm = math.lcm(lcm, (p / span).denominator)
    n = lcm * -(-math.ceil(span / value) // lcm)   # integer ceiling: exact at any size
    return plan(span / n)


def _evaluate_dt_max(rules: StepRules, case: CaseContext) -> Fraction | Refusal:
    from tools.primary_evidence import (
        CaseEnv,
        PrimaryEvidenceError,
        evaluate,
        parse_expr,
    )

    derived: dict[str, Any] = {}
    env = CaseEnv(case_id=case.case_id, initial=dict(case.initial), final={},
                  inputs=dict(case.inputs), coordinates=dict(case.coordinates), derived=derived)
    assert rules.dt_max is not None
    for name, text in (*rules.intermediates, ("dt_max", rules.dt_max)):
        tree = parse_expr(text)
        try:
            derived[name] = evaluate(tree, env)
        except PrimaryEvidenceError as exc:
            return Refusal(f"Step rules {name} has no value on this case: {exc}")
    value = derived["dt_max"]
    # the evaluator has refused a non-finite value already
    if np.ndim(value) != 0 or not float(value) > 0:
        return Refusal(f"Step rules dt_max is {value!r}, not a number > 0")
    return Fraction(float(value))


def _exact(value: float) -> Fraction:
    """A loop time as the decimal it is written as: the shortest repr of the float."""
    return Fraction(repr(float(value)))


def _spell(value: Fraction) -> str:
    return str(value) if value.denominator == 1 else f"{value} ({float(value)!r})"
