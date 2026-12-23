"""Object activation from the device first, completed by manufacturer defaults
(docs/developer/configuration/communication-tables.md).

1. Decoded memory values are known and never overridden.
2. Every object number the captured association table links must stay active. Candidate values of undetermined
   selectors that disable such an object are removed, jointly per group up to COMBINATION_LIMIT combinations.
3. Manufacturer defaults fill only parameters without memory location and only while they stay consistent.
4. A selector with exactly one remaining candidate is fixed by the link evidence.
5. A decoded value or an empty candidate set against a linked object is a conflict: the object stays unresolved.
"""
import itertools
from dataclasses import dataclass

import knxplain.configuration.object_activation as activation
from knxplain.configuration.object_activation import program_contexts
from knxplain.configuration.object_size import size_code
from knxplain.configuration.table_formats.system_b import _ETS_ZERO_CODES
from knxplain.i18n import t
from knxplain.products.application import _children, _local_name

COMBINATION_LIMIT = 4096
_ENUMERABLE_INTEGERS = 64
DEVICE, LINK, DEFAULT, CONFLICT, REQUEST = 'device', 'link', 'default', 'conflict', 'request'
INFERRED = (LINK, DEFAULT)


def _decoded(n) -> str:
    return t(
        "Object {n} is linked in the device, but the value read from the parameter disables it. The activation stays "
        "open.",
        n=n,
    )


def _no_assignment(n) -> str:
    return t(
        "Object {n} is linked in the device, but no parameter assignment keeps all linked objects active. The "
        "activation stays open.",
        n=n,
    )


def _rests(n, activated: bool) -> str:
    change = t("activation") if activated else t("deactivation")
    return t(
        "Object {n}: The requested {change} rests on a manufacturer default of a parameter without a memory location. "
        "The device does not hold this value.",
        n=n,
        change=change,
    )


@dataclass(frozen=True)
class Activation:
    """`refs` per reference and `numbers` per object number (True/False/None). `sources` names the step that
    decided a number, `conflicts` the reason of an unresolved linked number, `assigned` the selector
    values from link evidence and defaults (`defaulted` names the default keys), `open_numbers` active numbers
    without one active reference."""
    refs: dict
    numbers: dict
    sources: dict
    conflicts: dict
    assigned: dict
    open_numbers: frozenset
    defaulted: frozenset = frozenset()


def resolve_activation(app, known, links=None, sizes=None, inactive=frozenset()) -> Activation:
    """Device activation from decoded values `known` and the linked object numbers of the captured tables.

    `links=None` means no reading with tables (visibility without device evidence): steps 1 and 3 only. Real
    writes always pass the captured links. `sizes` are the size codes the captured object table holds per object
    number. A linked object is active, its size code must be the one of its active
    reference, which narrows selectors that choose between references of different sizes. Sizes of unlinked
    objects prove nothing. `inactive` names parameter references the
    read values prove inactive (configuration.inactive_evidence): combinations that place one of them for certain
    are dropped. One the known values already place proves nothing.
    """
    known, linked, fields = dict(known), set(links or ()), _fields(app)
    sizes = {n: code for n, code in (sizes or {}).items() if n in linked}
    first = _decided(app, known)
    conflicts = {n: _decoded(n) for n in sorted(linked) if first.get(n) is False}
    placed = activation.parameter_activation(app, known) if inactive else {}
    hidden = frozenset(ref for ref in inactive if ref in placed and placed[ref] is None)
    fixed, groups, more, closed = _narrow(app, fields, known, linked - conflicts.keys(), first, sizes, hidden)
    conflicts.update(more)
    evidence = {**known, **fixed}
    broken = _broken(app, evidence, linked - conflicts.keys())
    conflicts.update(broken)
    closed |= set().union(*_path_selectors(app, evidence, set(broken)).values())
    candidates = {k: v for k, v in _default_candidates(fields, evidence).items() if k not in closed}
    defaults = _defaults(app, candidates, evidence, groups, linked - conflicts.keys())
    second = _decided(app, evidence) if fixed else first
    final = {**evidence, **defaults}
    sources = _sources(first, second, _decided(app, final))
    return _result(app, final, sources, conflicts, {**fixed, **defaults}, frozenset(defaults))


def requested_activation(app, before: Activation, requested) -> Activation:
    """Requested activation: the requested values over the selector values resolved for the device. A conflict of
    the device stays unresolved, a requested change that disables a linked object is legitimate."""
    values = {**before.assigned, **requested}
    result = _result(app, values, {}, before.conflicts, before.assigned, before.defaulted)
    sources = {n: before.sources.get(n) if state == before.numbers.get(n) else REQUEST
               for n, state in result.numbers.items()}
    return Activation(result.refs, result.numbers, {**sources, **dict.fromkeys(before.conflicts, CONFLICT)},
                      before.conflicts, before.assigned, result.open_numbers, before.defaulted)


def default_notes(app, before: Activation, after: Activation, requested) -> list[str]:
    """Notes for requested (de)activations that only a manufacturer default of a parameter without memory
    location decides: without the defaults the object would stay undecided."""
    changed = {n for n, state in after.numbers.items() if state is not None and state != before.numbers.get(n)}
    if not changed or not before.defaulted:
        return []
    proven = {k: v for k, v in before.assigned.items() if k not in before.defaulted}
    without = _decided(app, {**proven, **requested})
    return [_rests(n, bool(after.numbers[n]))
            for n in sorted(changed) if without.get(n) is None]


def _result(app, values, sources, conflicts, assigned, defaulted) -> Activation:
    refs = activation.object_activation(app, values)
    numbers = _reduce(app, refs)
    open_numbers = {n for n, state in numbers.items() if state is None} & activation.certain_numbers(app, values)
    numbers.update(dict.fromkeys(open_numbers, True))
    for ref in refs:
        if app.object_ref(ref).number in conflicts:
            refs[ref] = None
    numbers.update(dict.fromkeys(conflicts, None))
    sources = {**{n: s for n, s in sources.items() if numbers.get(n) is not None}, **dict.fromkeys(conflicts, CONFLICT)}
    return Activation(refs, numbers, sources, dict(conflicts), dict(assigned),
                      frozenset(open_numbers - conflicts.keys()), defaulted)


def _sources(first, second, final) -> dict:
    """The first stage that decides each finally decided number: device values, link evidence, defaults."""
    return {n: DEVICE if first.get(n) is not None else LINK if second.get(n) is not None else DEFAULT
            for n, state in final.items() if state is not None}


def _reduce(app, refs) -> dict:
    result = {}
    for ref, state in refs.items():
        number = app.object_ref(ref).number
        if number is not None and (number not in result or state is True or result[number] is False):
            result[number] = state
    return result


def _numbers(app, values) -> dict:
    return _reduce(app, activation.object_activation(app, values))


def _decided(app, values) -> dict:
    """Number states, with numbers active under every remaining branch (different references) as active."""
    numbers = _numbers(app, values)
    certain = activation.certain_numbers(app, values)
    return {n: True if state is None and n in certain else state for n, state in numbers.items()}


def _keeps(app, values, linked, sizes=None, hidden=frozenset(), relevant=None) -> bool:
    refs, certain = activation.object_activation_and_placed(app, values, relevant)
    if hidden & certain:
        return False
    numbers = _reduce(app, refs)
    if any(numbers.get(n) is False for n in linked):
        return False
    for number, code in (sizes or {}).items():
        active = [ref for ref, state in refs.items() if state is True and app.object_ref(ref).number == number]
        if len(active) == 1 and not _same_size(size_code(app.object_ref(active[0]).object_size), code):
            return False
    return True


def _same_size(expected, held) -> bool:
    """Decision K1: It writes code 0 for objects of 15 to 49 bytes, KNX names them 21 to 55."""
    return held == expected or (held == 0 and expected in _ETS_ZERO_CODES)


def _open_references(app, known, numbers) -> set:
    """Object numbers whose active reference the known values do not fix yet."""
    refs = activation.object_activation(app, known)
    candidates = {}
    for ref, state in refs.items():
        number = app.object_ref(ref).number
        if number in numbers and state is not False:
            candidates.setdefault(number, []).append(state)
    return {n for n, states in candidates.items() if len(states) > 1 or None in states}


def _broken(app, values, linked) -> dict:
    """Linked numbers that the fixed values of all groups together disable (conflict, step 5)."""
    numbers = _numbers(app, values)
    return {n: _no_assignment(n) for n in sorted(linked) if numbers.get(n) is False}


def _narrow(app, fields, known, linked, first, sizes=None, hidden=frozenset()):
    """Selector values fixed by the links, the groups with their valid combinations, conflicts and the selectors of
    conflicting groups (steps 2, 4, 5). Selectors that share a linked object or a hidden parameter reference (key
    ('ref', id)) form one group; each group is searched jointly up to COMBINATION_LIMIT combinations, a larger one
    narrows nothing. A group without valid combination is a conflict of its object numbers only."""
    sizes = sizes or {}
    targets = {n for n in linked if first.get(n) is None} | _open_references(app, known, set(sizes) & linked)
    paths = {n: {k for k in keys if _domain(fields.get(k)) is not None}
             for n, keys in _path_selectors(app, known, targets, hidden).items()}
    fixed, groups, conflicts, closed = {}, [], {}, set()
    for keys, numbers in _components(paths):
        domains = [_domain(fields[k]) for k in keys]
        if _product(domains) > COMBINATION_LIMIT:
            continue
        valid = _valid_combinations(app, known, keys, domains, numbers, linked, sizes)
        if not valid:
            conflicts.update({n: _no_assignment(n) for n in sorted(n for n in numbers if isinstance(n, int))})
            closed.update(keys)
            continue
        fixed.update({k: valid[0][k] for k in keys if len({combo[k] for combo in valid}) == 1})
        groups.append((keys, valid))
    return fixed, groups, conflicts, closed


def _valid_combinations(app, known, keys, domains, targets, linked, sizes) -> list[dict]:
    """Combinations of one group that keep every linked object active with its held size (checked for all linked
    objects, as before: an Assign can carry a selector of this group onto another object) and the group's hidden
    parameter references ('ref', id) not placed for certain. Hidden references of other groups are not checked: a
    missing check only keeps more combinations, so it can cost evidence but never prove a wrong value. The walk visits
    only the program parts of these targets."""
    refs = frozenset(target[1] for target in targets if isinstance(target, tuple))
    relevant = activation.relevant_nodes(app, refs, set(linked) | set(sizes))
    return [dict(zip(keys, combo)) for combo in itertools.product(*domains)
            if _keeps(app, {**known, **dict(zip(keys, combo))}, linked, sizes, refs, relevant)]


def _components(paths) -> list[tuple[list, set]]:
    """Selector groups connected through a shared linked object, with their object numbers."""
    groups = []
    for number, keys in sorted(paths.items(), key=lambda item: (isinstance(item[0], tuple), item[0])):
        joined = [g for g in groups if g[0] & keys]
        merged = (set(keys).union(*(g[0] for g in joined)), {number}.union(*(g[1] for g in joined)))
        groups = [g for g in groups if g not in joined] + [merged]
    return [(sorted(keys), numbers) for keys, numbers in groups if keys]


def _product(domains) -> int:
    total = 1
    for domain in domains:
        total *= len(domain)
        if total > COMBINATION_LIMIT:
            break
    return total


def _defaults(app, candidates, evidence, groups, linked) -> dict:
    """Defaults that agree with a valid combination of their group and keep every linked object active. A default
    that disables a linked object is dropped together with the other defaults of its group and of the selectors on
    the failing paths; independent groups keep theirs. The affected objects stay undecided."""
    chosen = _within_groups(candidates, groups)
    while chosen:
        numbers = _numbers(app, {**evidence, **chosen})
        failing = {n for n in linked if numbers.get(n) is False}
        if not failing:
            return chosen
        paths = set().union(*_path_selectors(app, evidence, failing).values())
        drop = paths.union(*(set(keys) for keys, _ in groups if set(keys) & paths)) & chosen.keys()
        chosen = {k: v for k, v in chosen.items() if k not in drop} if drop else {}
    return chosen


def _within_groups(candidates, groups) -> dict:
    """Candidates that a remaining valid combination of their group still contains."""
    chosen, combos = {}, [list(valid) for _, valid in groups]
    index = {key: i for i, (keys, _) in enumerate(groups) for key in keys}
    for key, value in sorted(candidates.items()):
        if key in index:
            remaining = [combo for combo in combos[index[key]] if combo[key] == value]
            if not remaining:
                continue
            combos[index[key]] = remaining
        chosen[key] = value
    return chosen


def _default_candidates(fields, evidence) -> dict:
    return {f['id']: f['reference_default'] for f in fields.values()
            if not f['memory_backed'] and f['id'] not in evidence and f['reference_default'] is not None}


def _fields(app) -> dict:
    return {f['id']: f for scope in program_contexts(app) for f in scope['fields']}


def _domain(field):
    """All values of an enumeration or small integer selector; None when the domain is not enumerable."""
    info = field['info'] if field else {}
    if info.get('kind') == 'enum':
        return [option['value'] for option in info['options']]
    if info.get('kind') == 'integer' and int(info['max']) - int(info['min']) < _ENUMERABLE_INTEGERS:
        return [str(v) for v in range(int(info['min']), int(info['max']) + 1)]
    return None


def _path_selectors(app, known, targets, refs=frozenset()) -> dict:
    """Undetermined selectors on a path to a reference, per target object number and per ('ref', id) of `refs`."""
    scopes = program_contexts(app)
    fixed = {f['id']: f['reference_default'] for c in scopes for f in c['fields'] if f['fixed_selector']}
    found = {n: set() for n in targets} | {('ref', ref): set() for ref in refs}

    def walk(node, scope, values, path):
        """Assign scope as in object_activation: after the Assign, also after its block; copies per branch/module."""
        transform = scope['transform']
        for child in node if node is not None else []:
            name = _local_name(child.tag)
            if name == 'ComObjectRefRef':
                ref = app.object_ref(transform(child.get('RefId')))
                if ref is not None and ref.number in found:
                    found[ref.number].update(path)
            elif name == 'ParameterRefRef' and refs:
                key = ('ref', transform(child.get('RefId')))
                if key in found:
                    found[key].update(path)
            elif name == 'Assign':
                target, source = transform(child.get('TargetParamRefRef', '')), child.get('SourceParamRefRef')
                value = values.get(transform(source)) if source else child.get('Value')
                values.pop(target, None) if value is None else values.__setitem__(target, value)
            elif name == 'choose':
                key = transform(child.get('ParamRefId'))
                branches = ([app._select(child, {child.get('ParamRefId'): values[key]})] if key in values
                            else _children(child, 'when'))
                for branch in branches:
                    walk(branch, scope, dict(values), path if key in values else path + (key,))
            elif name == 'Module':
                nested = scope['modules'].get(child.get('Id'))
                walk(nested['dynamic'] if nested else None, nested or scope, dict(values), path)
            else:
                walk(child, scope, values, path)
    walk(scopes[0]['dynamic'], scopes[0], {**fixed, **known}, ())
    return found
