"""Storage-free parameter values derived from read values through the product formulas (spec 2026-11-25).

Per rule and direction the formula runs first: RLTransformation computes the left side from the right side,
LRTransformation the right side from the left side. When the formula is missing or gives no valid value, the
opposite formula is inverted by trial: every candidate of one unknown parameter runs through it, and the
candidate counts when its results equal the read values. Only exactly one matching candidate counts.

Which outputs depend on which unknown input is found by variation: each unknown input runs through a few sample
values while the others stay fixed. This is evidence for the sampled values, not a proof for all values.
A read memory value is never replaced (device first). A conflict leaves the value and its dependants unknown.
"""
import itertools
import math
import re
from typing import NamedTuple

from knxplain.configuration.calculation_rules import CalculationRule, typed_value
from knxplain.configuration.formula_dependencies import dependencies
from knxplain.configuration.script_engine import MAX_EXACT_INTEGER, CalculationError, run_variations
from knxplain.i18n import t

MAX_CANDIDATES = 4096
MAX_SAMPLES = 16
MAX_VARIATION_SETS = 16384
MAX_ROUNDS = 64
PRIORITY = ('rl', 'lr', 'inversion')
SOURCE = 'parameter_calculation'
INTEGER = re.compile(r'-?\d+')


def conflict_reason() -> str:
    return t("Contradicting parameter calculations.")


class _Direction(NamedTuple):
    rule_id: str
    name: str
    inputs: tuple[tuple[str, str], ...]
    outputs: tuple[tuple[str, str], ...]
    formula: str | None
    reverse: str | None


def _directions(rule: CalculationRule):
    yield _Direction(rule.id, 'rl', rule.right, rule.left, rule.rl, rule.lr)
    yield _Direction(rule.id, 'lr', rule.left, rule.right, rule.lr, rule.rl)


def number(text):
    """The number a stored value stands for, or None; integers only within the exact range of a JavaScript number."""
    if text is None:
        return None
    if INTEGER.fullmatch(text):
        value = int(text)
        return value if abs(value) <= MAX_EXACT_INTEGER else None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def _equal(left, right):
    a, b = number(left), number(right)
    return a is not None and a == b


def _known(pairs, values):
    return {alias: n for alias, key in pairs if (n := number(values.get(key))) is not None}


def _batch(text, base, changes, outputs):
    try:
        return run_variations(text, base, changes, outputs)
    except CalculationError:
        return [None] * len(changes)


def _range(info):
    low, high = number(info.get('min')), number(info.get('max'))
    return (low, high) if low is not None and high is not None and low <= high else None


def _options(info):
    return [n for option in info.get('options', []) if (n := number(option.get('value'))) is not None]


def _samples(info):
    kind, bounds = info.get('kind'), _range(info)
    if kind == 'enum':
        values = _options(info)[:MAX_SAMPLES]
    elif kind in {'integer', 'duration', 'float'} and bounds:
        low, high = bounds
        middle = (low + high) / 2 if kind == 'float' else (low + high) // 2
        values = [low, high, middle] + ([0] if low <= 0 <= high else [])
    else:
        values = []
    return list(dict.fromkeys(values)) or [0, 1]


def _domain(info):
    kind, bounds = info.get('kind'), _range(info)
    if kind == 'enum':
        values = _options(info)
    elif kind in {'integer', 'duration'} and bounds and isinstance(bounds[0], int) and isinstance(bounds[1], int):
        values = range(bounds[0], bounds[1] + 1) if bounds[1] - bounds[0] < MAX_CANDIDATES else []
    else:
        values = []
    return list(values) if 0 < len(values) <= MAX_CANDIDATES else []


def variations(base, unknown, infos, whole_domains=True):
    """A base set and one change per further value of each unknown input; labels name the varied input.

    Each unknown input runs through its whole domain when it is finite and the sets stay within the bound, else
    through a few samples. complete is False when any input was only sampled. Either way only one input varies at
    a time, so a dependency that shows only for a combination of two unknown inputs stays unseen.
    """
    complete, total, plan = True, 1, []
    for alias, key in unknown:
        domain = _domain(infos.get(key, {})) if whole_domains else []
        if not domain or total + len(domain) > MAX_VARIATION_SETS:
            domain, complete = _samples(infos.get(key, {})), False
        total += len(domain) - 1
        plan.append((alias, domain))
    first = {**base, **{alias: values[0] for alias, values in plan}}
    changes, labels = [{}], [None]
    for alias, values in plan:
        changes += [{alias: value} for value in values[1:]]
        labels += [alias] * (len(values) - 1)
    return first, changes, labels, complete


def _relevant(text, unknown, outputs, infos, base):
    """Split the unknown inputs: those some output reads by the text are varied, the others get one base value.

    An output can only change with an input its text reads, so leaving the others fixed gives the same result as
    varying them. Without a readable text every unknown input is varied.
    """
    reads = dependencies(text)
    if reads is None:
        return base, unknown
    needed = set().union(*(reads.get(output, {output}) for output in outputs))
    fixed = [(alias, key) for alias, key in unknown if alias not in needed]
    return ({**base, **{alias: _samples(infos.get(key, {}))[0] for alias, key in fixed}},
            [(alias, key) for alias, key in unknown if alias in needed])


def _screen(direction, known, unknown, wanted, infos):
    """The wanted outputs that stay constant over a few samples; an output that varies there is never constant.

    The samples are part of every domain, so this drops only outputs the full variation would drop as well."""
    base, varied = _relevant(direction.formula, unknown, [alias for alias, _ in wanted], infos, known)
    if not varied:
        return wanted
    first, changes, _, _ = variations(base, varied, infos, whole_domains=False)
    results = _batch(direction.formula, first, changes, [alias for alias, _ in wanted])
    if any(result is None for result in results):
        return []
    return [(alias, key) for alias, key in wanted if len({result[alias] for result in results}) == 1]


def _forward(direction, known, wanted, infos):
    unknown = [(alias, key) for alias, key in direction.inputs if alias not in known]
    wanted = _screen(direction, known, unknown, wanted, infos)
    if not wanted:
        return {}
    base, varied = _relevant(direction.formula, unknown, [alias for alias, _ in wanted], infos, known)
    first, changes, _, complete = variations(base, varied, infos)
    results = _batch(direction.formula, first, changes, [alias for alias, _ in wanted])
    if any(result is None for result in results):
        return {}
    constant = [(alias, key) for alias, key in wanted if len({result[alias] for result in results}) == 1]
    proof = _interactions(direction.formula, first, varied, [alias for alias, _ in constant], infos, complete)
    found = {}
    for alias, key in constant:
        value = typed_value(infos.get(key, {}), results[0][alias]) if proof[alias] is not None else None
        if value is not None:
            found[key] = (value, direction.name, proof[alias])
    return found


def _interactions(text, base, varied, outputs, infos, complete):
    """Proof per output that stayed constant while one input varied at a time: True complete, False sampled,
    None varies after all.

    One input at a time cannot show an interaction (out = a * b). An output that reads at most one varied input
    is proven by the variation; one that reads several needs all their combinations, else it stays sampled.
    """
    reads, names, keys = dependencies(text), {alias for alias, _ in varied}, dict(varied)
    if reads is None:
        return {output: complete and len(varied) <= 1 for output in outputs}
    proof, groups = {}, {}
    for output in outputs:
        inputs = frozenset(reads.get(output, {output}) & names)
        if len(inputs) <= 1:
            proof[output] = complete or not inputs  # an output that reads no varied input needs no variation
        else:
            groups.setdefault(inputs, []).append(output)
    for inputs, group in groups.items():
        domains = [(alias, _domain(infos.get(keys[alias], {}))) for alias in sorted(inputs)]
        if not all(domain for _, domain in domains) or math.prod(len(d) for _, d in domains) > MAX_VARIATION_SETS:
            proof.update({output: False for output in group})
            continue
        changes = [
            dict(zip(sorted(inputs), combination)) for combination in itertools.product(*(d for _, d in domains))
        ]
        results = _batch(text, base, changes, group)
        for output in group:
            steady = all(result is not None for result in results) and len({result[output] for result in results}) == 1
            proof[output] = True if steady else None
    return proof


def _affected(unknown, labels, results, outputs):
    rows = {}
    for label, result in zip(labels, results):
        rows.setdefault(label, []).append(result)
    base = results[0]
    return {alias: {output for output in outputs if any(row[output] != base[output] for row in rows.get(alias, []))}
            for alias, _ in unknown}


def _trials(missing, unknown, affected, infos):
    """Candidates of every missing input whose read outputs depend on no other unknown input."""
    trials = []
    for alias, key in missing:
        reached = affected.get(alias, set())
        alone = not any(reached & affected[other] for other, _ in unknown if other != alias)
        if reached and alone:
            trials += [(alias, key, value) for value in _domain(infos.get(key, {}))]
    return trials


def _inversion_scope(text, read, unknown, missing, fixed, infos):
    """The read outputs a missing input can reach and the unknown inputs that share one of them, by the text.

    The others can neither show in what a missing input affects nor overlap with it, so leaving them out (at one
    base value) gives the same inversion. Without a readable text everything stays in scope.
    """
    reads = dependencies(text)
    if reads is None:
        return read, unknown, fixed
    wanted = {alias for alias, _ in missing}
    outputs = {output: value for output, value in read.items() if reads.get(output, set()) & wanted}
    sharing = set().union(*(reads.get(output, set()) for output in outputs))
    outside = [(alias, key) for alias, key in unknown if alias not in sharing]
    return (outputs, [(alias, key) for alias, key in unknown if alias in sharing],
            {**fixed, **{alias: _samples(infos.get(key, {}))[0] for alias, key in outside}})


def _invert(direction, values, missing, infos):
    missing_keys = {key for _, key in missing}
    fixed = _known([(alias, key) for alias, key in direction.outputs if key not in missing_keys], values)
    unknown = [(alias, key) for alias, key in direction.outputs if alias not in fixed]
    read = {alias: values[key] for alias, key in direction.inputs if key in values}
    read_infos = {alias: infos.get(key, {}) for alias, key in direction.inputs}
    read, unknown, fixed = _inversion_scope(direction.reverse, read, unknown, missing, fixed, infos)
    if not read:
        return {}
    base, varied = _relevant(direction.reverse, unknown, list(read), infos, fixed)
    first, changes, labels, complete = variations(base, varied, infos)
    results = _batch(direction.reverse, first, changes, list(read))
    if any(result is None for result in results):
        return {}
    affected = _affected(unknown, labels, results, read)
    trials = _trials(missing, unknown, affected, infos)
    tried = (
        _batch(direction.reverse, first, [{alias: value} for alias, _, value in trials], list(read)) if trials else []
    )
    hits = {}
    for (alias, key, value), result in zip(trials, tried):
        if result is not None and all(_equal(typed_value(read_infos[o], result[o]), read[o]) for o in affected[alias]):
            hits.setdefault(key, []).append(value)
    typed = {key: typed_value(infos.get(key, {}), found[0]) for key, found in hits.items() if len(found) == 1}
    alone = _alone_by_text(direction.reverse, read, unknown, missing)
    return {key: (value, 'inversion', complete and alone[key]) for key, value in typed.items() if value is not None}


def _alone_by_text(text, read, unknown, missing):
    """Per missing input: True when the text shows that the read outputs it reaches read no other unknown input.

    Only then do its candidates, tried with the other unknown inputs fixed, prove the value; otherwise an
    interaction could hide and the value stays sampled."""
    reads, names = dependencies(text), {alias for alias, _ in unknown}
    result = {}
    for alias, key in missing:
        reached = [output for output in read if reads is not None and alias in reads.get(output, {output})]
        result[key] = reads is not None and all(
            not (reads.get(output, {output}) & (names - {alias})) for output in reached
        )
    return result


def _solve(direction, values, complete, targets, infos):
    """(key, value, how, complete) for the targets the direction reaches; complete also covers its inputs."""
    wanted = [(alias, key) for alias, key in direction.outputs if key in targets]
    known = _known(direction.inputs, values)
    if not wanted or not known:
        return []
    found = _forward(direction, known, wanted, infos) if direction.formula else {}
    missing = [(alias, key) for alias, key in wanted if key not in found]
    if missing and direction.reverse:
        found.update(_invert(direction, values, missing, infos))
    used = all(complete.get(key, True) for _, key in direction.inputs + direction.outputs if key in values)
    return [(key, value, how, proven and used) for key, (value, how, proven) in found.items()]


def _round(directions, values, complete, targets, infos, memo):
    found = {}
    for index, direction in enumerate(directions):
        keys = [key for _, key in direction.inputs + direction.outputs]
        signature = (index, tuple(values.get(k) for k in keys), tuple(complete.get(k) for k in keys),
                     frozenset(k for k in keys if k in targets))
        if signature not in memo:
            memo[signature] = _solve(direction, values, complete, targets, infos)
        for key, value, how, proven in memo[signature]:
            found.setdefault(key, []).append((value, how, direction.rule_id, proven))
    return found


def _converge(directions, physical, targets, infos):
    """Rebuild the derived values each round from the read ones, so a conflict also clears its dependants."""
    values, complete, conflicts, evidence, memo = dict(physical), {}, set(), {}, {}
    for _ in range(MAX_ROUNDS):
        found = _round(directions, values, complete, targets - conflicts, infos, memo)
        next_values, next_complete = dict(physical), {}
        for key, results in found.items():
            if len({value for value, _, _, _ in results}) > 1:
                conflicts.add(key)
                continue
            next_values[key], next_complete[key] = results[0][0], any(proven for *_, proven in results)
            evidence[key] = (min((how for _, how, _, _ in results), key=PRIORITY.index),
                             sorted({rule for _, _, rule, _ in results}))
        if next_values == values and next_complete == complete:
            return values, complete, conflicts, evidence
        values, complete = next_values, next_complete
    return dict(physical), {}, conflicts, {}  # a formula graph that does not settle is no evidence


def derive(rules: list[CalculationRule], rows: list[dict], infos: dict[str, dict]) -> None:
    """Fill storage-free rows of one scope with derived values; rows and infos use the ids the rules use.

    variation is complete when every unknown input of the derivation ran through its whole domain, else sampled.
    """
    by_id = {row['id']: row for row in rows}
    physical = {row['id']: row['value'] for row in rows if row['status'] == 'decoded'}
    targets = {row['id'] for row in rows
               if row['status'] != 'decoded' and not row.get('memory_backed') and not row.get('fixed_selector')
               and not row.get('evidence_conflict')}
    directions = [d for rule in rules for d in _directions(rule) if any(key in targets for _, key in d.outputs)]
    values, complete, conflicts, evidence = _converge(directions, physical, targets, infos)
    for key, value in values.items():
        if key not in physical:
            how, calculations = evidence[key]
            by_id[key].update(value=value, status='decoded', reason=None, source=SOURCE, derivation=how,
                              calculations=calculations, variation='complete' if complete[key] else 'sampled')
    for key in conflicts:
        by_id[key]['reason'] = conflict_reason()
