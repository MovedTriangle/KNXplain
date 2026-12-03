"""The ParameterCalculation rules of a product and the type check of their results (spec 2026-11-25).

A rule links LParameters and RParameters (mostly memory-backed image parameters). LRTransformation
computes the right side from the left, RLTransformation the left from the right. A direction without code
(empty, only comments, `//Not implemented`) counts as missing.
"""
import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from knxplain.configuration.parameter_context import contexts
from knxplain.i18n import t, t_plural
from knxplain.products.application import _child, _children

COMMENTS = re.compile(r'/\*.*?\*/|//[^\n]*', re.S)


@dataclass(frozen=True)
class CalculationRule:
    id: str
    left: tuple[tuple[str, str], ...]
    right: tuple[tuple[str, str], ...]
    lr: str | None
    rl: str | None


def formula_text(text):
    """The formula, or None when it holds no code."""
    if not text or not COMMENTS.sub('', text).strip():
        return None
    return text.strip()


def _formula(calculation, name):
    node = _child(calculation, name)
    return formula_text(node.text if node is not None else calculation.get(name))


def _side(calculation, name, transform):
    container = _child(calculation, name)
    return tuple((ref.get('AliasName'), transform(ref.get('RefId')))
                 for ref in (list(container) if container is not None else []))


def static_rules(static, transform=lambda key: key) -> list[CalculationRule]:
    """The JavaScript rules of one Static, by default with the local reference ids of that Static."""
    rules = []
    for calculation in _children(_child(static, 'ParameterCalculations'), 'ParameterCalculation'):
        if calculation.get('Language', 'JavaScript') != 'JavaScript':
            continue
        rules.append(CalculationRule(transform(calculation.get('Id')), _side(calculation, 'LParameters', transform),
                                     _side(calculation, 'RParameters', transform),
                                     _formula(calculation, 'LRTransformation'),
                                     _formula(calculation, 'RLTransformation')))
    return rules


def script_notes(app) -> list[str]:
    """Notes for product logic knxplain does not run: formulas in other languages than JavaScript, scripts
    with content and buttons with an event handler. Values they set stay unknown; nothing is guessed."""
    from knxplain.products.application import _local_name
    nodes = list(app.program.iter())
    other = sorted({n.get('Language', '') for n in nodes if _local_name(n.tag) == 'ParameterCalculation'
                    and n.get('Language', 'JavaScript') != 'JavaScript'})
    count = sum(
        1
        for n in nodes
        if _local_name(n.tag) == 'ParameterCalculation' and n.get('Language', 'JavaScript') != 'JavaScript'
    )
    scripts = any(_local_name(n.tag) == 'Script' and (n.text or '').strip() for n in nodes)
    buttons = sum(
        1 for n in nodes if _local_name(n.tag) == 'Button' and (n.get('EventHandler') or n.get('EventHandlerOnline'))
    )
    notes = []
    if count:
        notes.append(
            t_plural(
                'The product contains {count} parameter formula in a language other than JavaScript ({languages}). '
                'knxplain does not calculate it. Its values stay unknown.',
                'The product contains {count} parameter formulas in a language other than JavaScript ({languages}). '
                'knxplain does not calculate them. Their values stay unknown.',
                count,
                languages=', '.join(other),
            )
        )
    if scripts:
        notes.append(t('The product contains a script. knxplain does not run it. Values it sets stay unknown.'))
    if buttons:
        notes.append(
            t_plural(
                'The product contains {count} button with a script call. knxplain does not run it.',
                'The product contains {count} buttons with a script call. knxplain does not run them.',
                buttons,
            )
        )
    return notes


def calculation_rules(app) -> list[CalculationRule]:
    """Every JavaScript rule of the product, with reference ids as the module instance names them."""
    return [rule for scope in contexts(app) for rule in static_rules(scope['static'], scope['transform'])]


def typed_value(info: dict, number) -> str | None:
    """The parameter value a formula result stands for, or None when it is no valid value of the type."""
    if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
        return None
    kind = info.get('kind')
    if kind == 'float':
        try:
            value = Decimal(repr(number))
            low, high = Decimal(info['min']), Decimal(info['max'])
        except (InvalidOperation, KeyError):
            return None
        return format(value.normalize(), 'f') if low <= value <= high else None
    if not float(number).is_integer():
        return None
    value = int(number)
    if kind == 'enum':
        return str(value) if str(value) in {option['value'] for option in info.get('options', [])} else None
    if kind in {'integer', 'duration'}:
        return str(value) if int(info['min']) <= value <= int(info['max']) else None
    return None
