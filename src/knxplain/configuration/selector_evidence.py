"""Storage-free selectors: which have no device effect, and which the device proves (spec 2026-11-26).

A selector without memory location only controls the user interface. Its value is never in the device. When none of
its branches reaches a memory parameter, a communication object or a download selector, it has no device effect:
nothing the device holds depends on it. Such a selector shows the manufacturer default and never blocks the
visibility check. Branches count directly (choose on the selector) and through condition values that a readable
formula computes from it. A selector read by a formula without readable text counts as effective.

A selector the device proves comes from the captured object table: every linked object is active, and its size code
is the one of its active reference. Only a value that all remaining combinations agree on counts; manufacturer
defaults never do.
"""
from collections import defaultdict

from knxplain.configuration.activation_resolution import resolve_activation
from knxplain.configuration.calculation_rules import calculation_rules
from knxplain.configuration.formula_dependencies import dependencies
from knxplain.configuration.parameter_context import contexts
from knxplain.downloads.policy import selector_fields
from knxplain.i18n import t
from knxplain.products.application import _local_name


def _formula_links(app):
    """Input reference -> references that a readable formula computes from it; inputs of unreadable formulas."""
    feeds, opaque = defaultdict(set), set()
    for rule in calculation_rules(app):
        for text, inputs, outputs in ((rule.lr, rule.left, rule.right), (rule.rl, rule.right, rule.left)):
            if not text:
                continue
            reads, by_alias = dependencies(text), dict(inputs)
            if reads is None:
                opaque |= {key for _, key in inputs}
                continue
            for alias, key in outputs:
                for read in reads.get(alias, {alias}):
                    if read in by_alias:
                        feeds[by_alias[read]].add(key)
    return feeds, opaque


def _branch_effects(app, fields):
    """Selector reference -> whether any of its branches reaches device data."""
    downloads = set(selector_fields(app))
    effect = defaultdict(bool)
    for scope in contexts(app):
        dynamic, transform = scope['dynamic'], scope['transform']
        for node in (dynamic.iter() if dynamic is not None else []):
            if _local_name(node.tag) != 'choose' or not node.get('ParamRefId'):
                continue
            selector = transform(node.get('ParamRefId'))
            for child in node.iter():
                tag = _local_name(child.tag)
                if tag in {'ComObjectRefRef', 'Assign', 'Module'}:
                    effect[selector] = True
                elif tag == 'ParameterRefRef':
                    key = transform(child.get('RefId'))
                    effect[selector] |= fields.get(key, {}).get('memory_backed', False) or key in downloads
            effect[selector] |= False
    return effect


def _assign_sources(app) -> set[str]:
    """References an Assign copies into another parameter; their value flows on, so they count as effective."""
    return {scope['transform'](node.get('SourceParamRefRef')) for scope in contexts(app) if scope['dynamic'] is not None
            for node in scope['dynamic'].iter() if _local_name(node.tag) == 'Assign' and node.get('SourceParamRefRef')}


def _reaches_device(key,fields, feeds, opaque, effect, seen):
    if key in seen:
        return False
    seen.add(key)
    if fields.get(key, {}).get('memory_backed') or key in opaque or effect.get(key):
        return True
    return any(_reaches_device(fed, fields, feeds, opaque, effect, seen) for fed in feeds.get(key, ()))


def selectors_without_device_effect(app) -> frozenset[str]:
    """Storage-free selectors (choose selectors and the inputs of their conditions) without any device effect."""
    fields = {field['id']: field for scope in contexts(app) for field in scope['fields']}
    feeds, opaque = _formula_links(app)
    opaque |= _assign_sources(app)
    effect = _branch_effects(app, fields)
    candidates = set(effect) | {key for key in feeds if any(fed in effect for fed in feeds[key])}
    return frozenset(key for key in candidates if key in fields and not fields[key]['memory_backed']
                     and not _reaches_device(key, fields, feeds, opaque, effect, set()))


def selectors_from_objects(app, snapshot, values, inactive=frozenset()) -> dict[str, tuple[str, str]]:
    """Selector values that the links and object sizes of the reading prove, and with them the parameters proven
    inactive (configuration.inactive_evidence); never a known value. Value -> (value, evidence): 'objects' when the
    objects alone prove it, else 'inactive_parameters'."""
    from knxplain.configuration.tables import captured_object_sizes
    links = {row[0] for row in (snapshot.get('tables') or {}).get('links', [])}
    if not links and not inactive:
        return {}
    sizes = (captured_object_sizes(app, snapshot) or {}) if links else {}

    def proven(hidden):
        result = resolve_activation(app, values, links, sizes=sizes, inactive=hidden)
        return {
            k: v for k, v in result.assigned.items() if k not in result.defaulted and k not in values
        }, result.conflicts

    by_objects, conflicts = proven(frozenset()) if links else ({}, {})
    joint, joint_conflicts = proven(frozenset(inactive)) if inactive else (by_objects, conflicts)
    if any(joint.get(k) != v for k, v in by_objects.items()) or set(joint_conflicts) - set(conflicts):
        joint = by_objects
    return {k: (v, 'objects' if by_objects.get(k) == v else 'inactive_parameters') for k, v in joint.items()}


DERIVED = ('rl', 'lr', 'inversion')
_DERIVATION_KEYS = ('derivation', 'variation', 'source', 'calculations')


def conflict_reason() -> str:
    return t("Contradicting parameter calculations.")


def merge_proven(rows: dict[str, dict], proven: dict[str, str], evidence: dict[str, str] | None = None) -> set[str]:
    """Enter proven selector values into the rows (global ids) and return the keys that conflict.

    A read memory value is never replaced. A formula value that disagrees with the proof makes the row unknown. All
    formula derivations are reset, so the next derivation round starts from read and proven values only.
    """
    conflicts = set()
    for key, value in proven.items():
        row = rows.get(key)
        if row is None:
            continue
        if row.get('memory_backed'):
            if row['status'] == 'decoded' and row['value'] != value:
                conflicts.add(key)
            continue
        if row.get('derivation') in DERIVED and row['value'] != value:
            conflicts.add(key)
            row.update(value=None, status='unknown', reason=conflict_reason(), evidence_conflict=True)
            for name in _DERIVATION_KEYS:
                row.pop(name, None)
            continue
        row.update(value=value, status='decoded', reason=None, derivation='activation', variation='complete',
                   source='selector_evidence', calculations=[], evidence=(evidence or {}).get(key, 'objects'))
    for row in rows.values():
        if row.get('derivation') in DERIVED:
            row.update(value=None, status='unknown')
            for name in _DERIVATION_KEYS:
                row.pop(name, None)
    return conflicts


def read_values(rows: list[dict]) -> dict[str, str]:
    """Values the device holds: read memory and proven selectors. Formula values are checked against them, never
    used."""
    return {row['id']: row['value'] for row in rows
            if row['status'] == 'decoded' and (row.get('memory_backed') or row.get('derivation') == 'activation')}


def enter_evidence(rows: list[dict], prove, derive_again, rounds: int) -> None:
    """Rounds of proving selectors (prove: read values -> value or (value, evidence)) and deriving the formulas again.
    A formula value the proof contradicts stays unknown (evidence_conflict), so no later round derives it again."""
    by_id = {row['id']: row for row in rows}
    for _ in range(rounds):
        read = read_values(rows)
        found = {key: item if isinstance(item, tuple) else (item, 'objects') for key, item in prove(read).items()}
        proven = {key: item for key, item in found.items() if key in by_id and key not in read
                  and not by_id[key].get('memory_backed') and not by_id[key].get('evidence_conflict')}
        if not proven:
            return
        merge_proven(by_id, {k: v for k, (v, _) in proven.items()}, {k: e for k, (_, e) in proven.items()})
        derive_again()
