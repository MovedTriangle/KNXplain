"""Calculation rules of a product and the type check of their results (plan ADR-004-parameter-formula-evaluator, Task 2)."""
from fixture_data import current_archive
import io
import json
import zipfile

import pytest

from knxplain.configuration.calculation_rules import calculation_rules, formula_text, typed_value
from knxplain.products.application import Application


def busch_jaeger():
    with zipfile.ZipFile(io.BytesIO(current_archive('1.1.11'))) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            return Application.from_archive(product, image['application'])


def test_the_busch_jaeger_product_has_30_rules_and_13_reverse_formulas():
    rules = calculation_rules(busch_jaeger())
    assert len(rules) == 30 and sum(rule.rl is not None for rule in rules) == 13
    pc284 = next(rule for rule in rules if rule.id.endswith('PC-284'))
    assert pc284.rl is None and 'parseInt' in pc284.lr
    assert ('V_UI_61', 'M-0007_A-3120-32-F64D_P-154_R-218') in pc284.left


@pytest.mark.parametrize('text', ['', '   ', '//Not implemented', '//n.a.', '/* nothing */\n// still nothing'])
def test_empty_or_comment_only_formulas_count_as_missing(text):
    assert formula_text(text) is None


def test_a_formula_with_code_is_kept():
    assert formula_text('// note\nX = 1;') == '// note\nX = 1;'


INTEGER = {'kind': 'integer', 'min': '0', 'max': '255'}
FLOAT = {'kind': 'float', 'min': '-10', 'max': '10.5'}
ENUM = {'kind': 'enum', 'options': [{'value': '0', 'text': 'nein'}, {'value': '1', 'text': 'ja'}]}


@pytest.mark.parametrize('info,number,expected', [
    (INTEGER, 12, '12'), (INTEGER, 12.0, '12'), (INTEGER, 12.5, None), (INTEGER, 256, None), (INTEGER, -1, None),
    (INTEGER, float('nan'), None), (FLOAT, 10.5, '10.5'), (FLOAT, 11, None), (ENUM, 1, '1'), (ENUM, 2, None),
    ({'kind': 'duration', 'min': '0', 'max': '60'}, 30, '30'), ({'kind': 'text', 'max_bytes': 4}, 1, None)])
def test_typed_value_accepts_only_values_of_the_parameter_type(info, number, expected):
    assert typed_value(info, number) == expected
