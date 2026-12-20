"""Step rules and the host's step plan (issue #865, Part 2).

A node whose `controlled_spec.md` §6 holds a `### 6.<n> Step rules` subsection states, in one
fenced YAML block, how a case's time step is chosen (`docs/CONTROLLED_SPEC.md` §6, Step rules):

    intermediates:        # optional: named expressions, in order, read as derived.<name>
      dx: "inputs.grid.L_x / inputs.grid.nx"
    dt_choices: ["2", "1"]     # either: positive decimals, the first the default
    dt_max: "inputs.dt_scale * 0.45 / derived.lam0"   # or: the largest admitted step

The subsection is found by its title, not its number: a node may already have a `### 6.1` of
another title. Compile checks the block's form (`step_rules_violations`) and writes nothing of
it into `interface.yaml`; a reader takes the rules from `controlled_spec.md` itself
(`load_step_rules`).

`resolve` is the step plan: from the rules, one case's inputs and initial state, the case's
`t_start` / `t_end` and the times the step must land on (`case_events`), it returns the step
and the step count in exact fractions, or the reason no step is admitted. It decides nothing
from anything else and writes nothing.

An expression is the grammar of the IR's `derived` (`tools/primary_evidence.py`): `inputs.*`,
a coordinate, a constant, `initial.<v>` and an intermediate written before it (`derived.<name>`;
a case's own `derived` entries are not visible here).
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from tools import yaml_cache

#: The title of the subsection, under any `### 6.<n>` number.
STEP_RULES_HEADING = re.compile(r"^###\s+6\.\d+\s+Step rules\s*$")
_ANY_HEADING = re.compile(r"^#{1,6}\s")
_FENCE = re.compile(r"(?ms)^```[^\n]*\n(.*?)^```[^\n]*$")
_KEYS = frozenset({"intermediates", "dt_choices", "dt_max"})
_DECIMAL = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+)$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class StepRulesError(ValueError):
    """The Step rules block is malformed: `violations` says why, one entry per finding."""

    def __init__(self, violations: list[str]) -> None:
        super().__init__("; ".join(violations))
        self.violations = violations


@dataclass(frozen=True)
class StepRules:
    intermediates: tuple[tuple[str, str], ...]
    dt_choices: tuple[Fraction, ...] | None
    dt_max: str | None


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
    dt: Fraction
    n_step: int
    event_steps: dict[Fraction, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Refusal:
    reason: str


def step_rules_fence(text: str) -> tuple[str | None, str | None]:
    """``(fence_body, error)`` of the Step rules subsection of a `controlled_spec.md` text:
    ``(None, None)`` when §6 has no such subsection; an error when there are two, or when the
    subsection does not hold exactly one fenced block."""
    from tools.validate_pipeline_semantics import _extract_controlled_spec_section

    section = _extract_controlled_spec_section(text, "6")
    if section is None:
        return (None, None)
    bodies: list[list[str]] = []
    current: list[str] | None = None
    in_fence = False
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        elif not in_fence and _ANY_HEADING.match(stripped):
            current = [] if STEP_RULES_HEADING.match(stripped) else None
            if current is not None:
                bodies.append(current)
            continue
        if current is not None:
            current.append(line)
    if not bodies:
        return (None, None)
    if len(bodies) > 1:
        return (None, "§6 has more than one Step rules subsection")
    blocks = _FENCE.findall("\n".join(bodies[0]) + "\n")
    if len(blocks) != 1:
        return (None, f"the Step rules subsection holds {len(blocks)} fenced blocks, not one")
    return (blocks[0], None)


def parse_step_rules(body: str) -> StepRules:
    """The rules of a Step rules fence body. Raises `StepRulesError`."""
    from tools.primary_evidence import PrimaryEvidenceError, expr_names, parse_expr

    try:
        doc = yaml_cache.safe_load(body)
    except Exception as exc:  # noqa: BLE001 - any YAML error is the author's to repair
        raise StepRulesError([f"Step rules: not YAML ({str(exc)[:200]})"]) from None
    if not isinstance(doc, dict):
        raise StepRulesError(["Step rules: the block is not a mapping"])
    v: list[str] = []
    unknown = sorted(str(k) for k in doc if k not in _KEYS)
    if unknown:
        v.append(f"Step rules: unknown keys {unknown} (admitted: {sorted(_KEYS)})")
    if ("dt_choices" in doc) == ("dt_max" in doc):
        v.append("Step rules: exactly one of dt_choices and dt_max")

    def check_expr(what: str, text: Any, before: set[str]) -> str | None:
        if not isinstance(text, str):
            v.append(f"Step rules: {what} is not a string expression")
            return None
        try:
            refs = expr_names(parse_expr(text))
        except PrimaryEvidenceError as exc:
            v.append(f"Step rules: {what}: {exc}")
            return None
        for ref in refs:
            if ref.case is not None:
                v.append(f"Step rules: {what}: at('<case>') is not admitted")
            elif ref.kind == "derived" and ref.name not in before:
                v.append(f"Step rules: {what}: derived.{ref.name} is not an intermediate "
                         "written before it")
            elif ref.kind not in ("inputs", "name", "derived") and not (
                    ref.kind == "capture" and ref.point == "initial"):
                name = f"{ref.point}.{ref.name}" if ref.point else f"{ref.kind}.{ref.name}"
                v.append(f"Step rules: {what}: {name} is not admitted (inputs.*, coordinates, "
                         "constants, initial.<v> and earlier derived.<name>)")
        return text

    intermediates: list[tuple[str, str]] = []
    raw = doc.get("intermediates", {})
    if not isinstance(raw, dict):
        v.append("Step rules: intermediates is not a mapping of name -> expression")
        raw = {}
    for name, text in raw.items():
        if not isinstance(name, str) or not _IDENT.match(name):
            v.append(f"Step rules: intermediate name {name!r} is not an identifier")
            continue
        expr = check_expr(f"intermediates.{name}", text, {n for n, _ in intermediates})
        if expr is not None:
            intermediates.append((name, expr))
    names = set(raw) if isinstance(raw, dict) else set()

    choices: tuple[Fraction, ...] | None = None
    if "dt_choices" in doc:
        raw_choices = doc["dt_choices"]
        if not isinstance(raw_choices, list) or not raw_choices:
            v.append("Step rules: dt_choices is not a non-empty list")
        else:
            parsed = []
            for item in raw_choices:
                if not isinstance(item, str) or not _DECIMAL.match(item.strip()) \
                        or Fraction(item.strip()) <= 0:
                    v.append(f"Step rules: dt_choices entry {item!r} is not a positive "
                             "decimal string")
                else:
                    parsed.append(Fraction(item.strip()))
            if len(set(parsed)) != len(parsed):
                v.append("Step rules: dt_choices repeats a value")
            choices = tuple(parsed)
    dt_max = None
    if "dt_max" in doc:
        dt_max = check_expr("dt_max", doc["dt_max"], names)
    if v:
        raise StepRulesError(v)
    return StepRules(tuple(intermediates), choices, dt_max)


def step_rules_violations(controlled_spec_path: Path) -> list[str]:
    """Compile's check of the Step rules subsection: [] when it is absent or well formed."""
    try:
        text = controlled_spec_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []   # the §5 reader reports an unreadable file
    body, error = step_rules_fence(text)
    if error:
        return [f"Step rules: {error}"]
    if body is None:
        return []
    try:
        parse_step_rules(body)
    except StepRulesError as exc:
        return exc.violations
    return []


def load_step_rules(controlled_spec_path: Path) -> StepRules | None:
    """The rules of a `controlled_spec.md`, None when it has no Step rules subsection. Raises
    `StepRulesError` on a malformed one (Compile refused it, so a certified node has none)."""
    body, error = step_rules_fence(controlled_spec_path.read_text(encoding="utf-8"))
    if error:
        raise StepRulesError([f"Step rules: {error}"])
    return None if body is None else parse_step_rules(body)


def case_events(case_id: str, t_end: float, experiment_cases: Mapping[str, Iterable[str]],
                observations: Mapping[str, Iterable[str]],
                continuations: Mapping[str, str] | None = None) -> tuple[Fraction, ...]:
    """The times the step of `case_id` must land on, ascending: its `t_end`, and the
    observation times (decimal strings) of every experiment whose cases include it. A
    continuation case (`continuations`: case -> base) takes its base's."""
    cid = (continuations or {}).get(case_id, case_id)
    events = {_exact(t_end)}
    for experiment, cases in experiment_cases.items():
        if cid in set(cases):
            events.update(Fraction(str(t).strip()) for t in observations.get(experiment, ()))
    return tuple(sorted(events))


def resolve(rules: StepRules, case: CaseContext, events: Iterable[Fraction],
            explicit_dt: str | None = None) -> Plan | Refusal:
    """The step plan of one case, or why none is admitted."""
    t0, t1 = _exact(case.t_start), _exact(case.t_end)
    span = t1 - t0
    if span <= 0:
        return Refusal(f"t_end {case.t_end!r} is not after t_start {case.t_start!r}")
    times = set(events) | {t1}
    outside = sorted(t for t in times if not t0 < t <= t1)
    if outside:
        return Refusal(f"event times {[_spell(t) for t in outside]} are outside "
                       f"(t_start, t_end] = ({case.t_start!r}, {case.t_end!r}]")
    explicit = None
    if explicit_dt is not None:
        if not isinstance(explicit_dt, str) or not _DECIMAL.match(explicit_dt.strip()) \
                or Fraction(explicit_dt.strip()) <= 0:
            return Refusal(f"the explicit dt {explicit_dt!r} is not a positive decimal string")
        explicit = Fraction(explicit_dt.strip())

    def missed(dt: Fraction) -> list[Fraction]:
        return [t for t in sorted(times) if ((t - t0) / dt).denominator != 1]

    def plan(dt: Fraction) -> Plan:
        return Plan(dt, int(span / dt), {t: int((t - t0) / dt) for t in sorted(times)})

    if rules.dt_choices is not None:
        if explicit is not None:
            if explicit not in rules.dt_choices:
                return Refusal(f"the explicit dt {explicit_dt} is not among dt_choices "
                               f"{[_spell(c) for c in rules.dt_choices]}")
            if missed(explicit):
                return Refusal(f"the explicit dt {explicit_dt} does not land on the event "
                               f"times {[_spell(t) for t in missed(explicit)]}")
            return plan(explicit)
        for choice in rules.dt_choices:
            if not missed(choice):
                return plan(choice)
        return Refusal("no dt of dt_choices lands on every event time: " + "; ".join(
            f"{_spell(c)} misses {[_spell(t) for t in missed(c)]}" for c in rules.dt_choices))

    value = _evaluate_dt_max(rules, case)
    if isinstance(value, Refusal):
        return value
    if explicit is not None:
        if explicit > value:
            return Refusal(f"the explicit dt {explicit_dt} exceeds dt_max {float(value)!r}")
        if missed(explicit):
            return Refusal(f"the explicit dt {explicit_dt} does not land on the event times "
                           f"{[_spell(t) for t in missed(explicit)]}")
        return plan(explicit)
    lcm = 1
    for t in times:
        lcm = math.lcm(lcm, ((t - t0) / span).denominator)
    n = lcm * math.ceil(math.ceil(span / value) / lcm)
    return plan(span / n)


def _evaluate_dt_max(rules: StepRules, case: CaseContext) -> Fraction | Refusal:
    from tools.primary_evidence import (
        CONSTANTS, CaseEnv, PrimaryEvidenceError, evaluate, expr_names, parse_expr)

    derived: dict[str, Any] = {}
    env = CaseEnv(case_id=case.case_id, initial=dict(case.initial), final={},
                  inputs=dict(case.inputs), coordinates=dict(case.coordinates), derived=derived)
    assert rules.dt_max is not None
    for name, text in (*rules.intermediates, ("dt_max", rules.dt_max)):
        tree = parse_expr(text)
        for ref in expr_names(tree):
            if ref.kind == "inputs" and not _has_input(case.inputs, ref.name):
                return Refusal(f"Step rules {name}: the case has no input inputs.{ref.name} "
                               "(the path the rules read is the case input's path)")
            if ref.kind == "capture" and ref.name not in case.initial:
                return Refusal(f"Step rules {name}: the case has no initial state of "
                               f"{ref.name}")
            if ref.kind == "name" and ref.name not in case.coordinates \
                    and ref.name not in CONSTANTS:
                return Refusal(f"Step rules {name}: {ref.name!r} is not a coordinate or a "
                               "constant")
        try:
            derived[name] = evaluate(tree, env)
        except PrimaryEvidenceError as exc:
            return Refusal(f"Step rules {name} has no value on this case: {exc}")
    value = derived["dt_max"]
    if np.ndim(value) != 0 or not math.isfinite(float(value)) or not float(value) > 0:
        return Refusal(f"Step rules dt_max is {value!r}, not a finite number > 0")
    return Fraction(float(value))


def _has_input(inputs: Any, dotted: str) -> bool:
    cur = inputs
    for seg in dotted.split("."):
        if not isinstance(cur, dict) or seg not in cur:
            return False
        cur = cur[seg]
    return True


def _exact(value: float) -> Fraction:
    """A loop time as the decimal it is written as: the shortest repr of the float."""
    return Fraction(repr(float(value)))


def _spell(value: Fraction) -> str:
    return str(value) if value.denominator == 1 else f"{value} ({float(value)!r})"
