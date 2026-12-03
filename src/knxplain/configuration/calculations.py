"""Parameter changes carried into dependent parameters through the product formulas (spec 2026-11-25).

Only rules reached by an explicit change run, in the direction the change drives. An output is recomputed only
when the change moves it; an output the change does not move keeps the device value. A moved output that depends
on an unknown input blocks, because its new value is not provable.
"""
from knxplain.configuration.calculation_rules import calculation_rules, typed_value
from knxplain.configuration.derivation import _interactions, number, variations
from knxplain.configuration.formula_dependencies import dependencies
from knxplain.configuration.parameter_context import contexts
from knxplain.configuration.script_engine import run_variations
from knxplain.i18n import t

MAX_RULES = 64
SOURCE = 'product_script'


def require(value, message):
    if not value:
        raise ValueError(message)


def _directed(rule, requested):
    name = 'rl' if set(requested) & {ref for _, ref in rule.right} else 'lr'
    if (rule.rl if name == 'rl' else rule.lr) is None:
        name = 'lr' if name == 'rl' else 'rl'
    inputs, outputs = (rule.right, rule.left) if name == 'rl' else (rule.left, rule.right)
    return {'id': rule.id, 'direction': name, 'inputs': inputs, 'outputs': outputs,
            'text': rule.rl if name == 'rl' else rule.lr}


def _selected(app, requested):
    rules = [r for r in (_directed(rule, requested) for rule in calculation_rules(app))
             if r['inputs'] and r['outputs'] and r['text']]
    require(len(rules) <= MAX_RULES, 'Calculation graph budget exceeded')
    require(len({r['id'] for r in rules}) == len(rules), 'Duplicate/invalid calculation identity')
    impacted, selected = set(requested), []
    while pending := [r for r in rules if r not in selected and impacted & {ref for _, ref in r['inputs']}]:
        selected.extend(pending)
        impacted.update(ref for r in pending for _, ref in r['outputs'])
    producers = {}
    for rule in selected:
        for _, ref in rule['outputs']:
            require(ref not in producers, 'Conflicting calculation outputs')
            producers[ref] = rule
    return selected, producers


def _results(rule, values, baseline, changed, infos):
    """The run with the new inputs, the variation runs of the unknown inputs, and the run with the old inputs."""
    for _, ref in rule['inputs']:
        require(
            ref not in changed or number(values.get(ref)) is not None,
            'Missing explicit project calculation input: ' + ref,
        )
    known = {alias: n for alias, ref in rule['inputs'] if (n := number(values.get(ref))) is not None}
    unknown = [(alias, ref) for alias, ref in rule['inputs'] if alias not in known]
    first, changes, labels, complete = variations(known, unknown, infos)
    old = {alias: number(baseline.get(ref)) for alias, ref in rule['inputs'] if ref in changed}
    comparable = all(value is not None for value in old.values())
    results = run_variations(
        rule['text'], first, changes + [old] if comparable else changes, [a for a, _ in rule['outputs']]
    )
    require(
        all(result is not None for result in results),
        t('The product formula {rule} cannot be evaluated.', rule=rule['id']),
    )
    varied = list(zip(labels[1:], results[1:len(changes)]))
    return results[0], varied, results[-1] if comparable else None, unknown, complete, first


def _evaluate(rule, values, baseline, changed, infos):
    new, varied, old, unknown, complete, first = _results(rule, values, baseline, changed, infos)
    reads, moved = dependencies(rule['text']), {alias for alias, ref in rule['inputs'] if ref in changed}
    derived, checked = {}, {}
    for alias, ref in rule['outputs']:
        depends = sorted(key for label, result in varied if result[alias] != new[alias]
                         for other, key in unknown if other == label)
        value = typed_value(infos.get(ref, {}), new[alias])
        if not depends and value is not None:
            checked[ref] = value
        if reads is not None and not reads.get(alias, {alias}) & moved:
            continue
        require(not depends, 'Missing explicit project calculation input: ' + ', '.join(dict.fromkeys(depends)))
        proven = not unknown or _interactions(rule['text'], first, unknown, [alias], infos, complete)[alias] is True
        require(proven, t('The product formula {rule} may depend on unknown inputs: {inputs}',
                          rule=rule['id'], inputs=', '.join(key for _, key in unknown)))
        if old is not None and new[alias] == old[alias]:
            continue
        require(
            value is not None,
            t('The calculated value for {parameter} does not match the parameter type.', parameter=ref),
        )
        derived[ref] = value
    return derived, checked


def calculate_parameters(app, known, requested):
    if not requested:
        return {}, []
    selected, producers = _selected(app, requested)
    infos = {field['id']: field['info'] for scope in contexts(app) for field in scope['fields']}
    values, changed, derived, records, done, visiting = {**known, **requested}, set(requested), {}, [], set(), set()

    def apply(rule):
        if rule['id'] in done:
            return
        require(rule['id'] not in visiting, 'Calculation dependency cycle')
        visiting.add(rule['id'])
        for _, ref in rule['inputs']:
            if ref in producers:
                apply(producers[ref])
        result, computed = _evaluate(rule, values, known, changed, infos)
        for ref, value in computed.items():
            require(ref not in requested or requested[ref] == value, 'Explicit/calculated value conflict')
        derived.update(result); values.update(result); changed.update(result)
        records.append({'id': rule['id'], 'direction': rule['direction'], 'inputs': [ref for _, ref in rule['inputs']],
                        'values': result, 'source': SOURCE})
        visiting.remove(rule['id']); done.add(rule['id'])

    for rule in selected:
        apply(rule)
    return derived, records
