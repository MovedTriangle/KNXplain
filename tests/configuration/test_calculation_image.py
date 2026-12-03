"""Parameter changes carried into dependent parameters through the product formulas (plan ADR-004-parameter-formula-evaluator, Task 4)."""
from fixture_data import current_archive
import hashlib
import io
import json
import zipfile

import pytest

from configuration.test_downloader_extended_images import calculation
from cross_cutting.test_parameter_memory import fixture, ENABLE, LIMIT, READ
from knxplain.configuration.calculations import calculate_parameters
from knxplain.configuration.image import build_image
from knxplain.products.application import Application

PREFIX = 'M-0007_A-3120-32-F64D_'


def image(app, snapshot, parameters):
    return build_image(app, snapshot, parameters, address=snapshot['address'], product_sha256=snapshot['source_sha256'])


@pytest.mark.parametrize('formula', ['b = a + 2;', 'if (a < 0) { b = -a; } else { b = 0; }'],
                         ids=['single_statement', 'statements_with_a_branch'])
def test_a_formula_changes_the_bytes_names_its_source_and_is_reproducible(tmp_path, formula):
    _, app, snapshot = fixture(tmp_path)
    calculation(app, 'C', LIMIT, READ, formula)
    result = image(app, snapshot, {LIMIT: '-1'})
    assert result['derived_parameters'] == {READ: '1'}
    assert result['segments'][0]['data_hex'] == '01ffff01aa'
    assert result['calculation_results'] == [{'id': 'C', 'direction': 'lr', 'inputs': [LIMIT], 'values': {READ: '1'},
                                              'source': 'product_script'}]
    assert result == image(app, snapshot, {LIMIT: '-1'})
    assert snapshot['segments'][0]['data_hex'] == '01fffe00aa'


@pytest.mark.parametrize('text,message', [('b = a + 0.5;', 'Parametertyp'), ('b = ;', 'nicht auswertbar'),
                                          ('while (true) {}', 'nicht auswertbar')])
def test_a_result_of_the_wrong_type_or_a_broken_formula_blocks(tmp_path, text, message):
    _, app, snapshot = fixture(tmp_path)
    calculation(app, 'C', LIMIT, READ, text)
    with pytest.raises(ValueError, match=message):
        calculate_parameters(app, {READ: '0'}, {LIMIT: '-1'})


def test_an_output_the_change_does_not_move_keeps_the_device_value(tmp_path):
    _, app, _ = fixture(tmp_path)
    calculation(app, 'C', LIMIT, READ, 'b = a > 5 ? 1 : 0;')
    assert calculate_parameters(app, {LIMIT: '1', READ: '1'}, {LIMIT: '2'})[0] == {}


def busch_jaeger():
    with zipfile.ZipFile(io.BytesIO(current_archive('1.1.11'))) as outer:
        snapshot = json.loads(outer.read('reading.json'))['snapshot']
        product = outer.read('product.knxprod')
    assert snapshot['source_sha256'] == hashlib.sha256(product).hexdigest()
    return Application.from_archive(zipfile.ZipFile(io.BytesIO(product)), snapshot['application']), snapshot


def test_the_busch_jaeger_hysteresis_reaches_its_image_byte():
    app, snapshot = busch_jaeger()
    # PC-284 LR: V_Image_11 = parseInt(V_UI_63*2.55+0.01). V_UI_61 is unknown, but V_Image_11 does not depend on it.
    result = image(app, snapshot, {PREFIX + 'P-169_R-233': '20'})
    assert result['derived_parameters'] == {PREFIX + 'UP-170_R-234': '51'}
    assert result['calculation_results'][0]['source'] == 'product_script'
    assert [(c['id'], c['before'], c['after'], c['offset']) for c in result['changes']] == [
        (PREFIX + 'UP-170_R-234', '30', '51', 52)]


def test_values_derived_from_samples_only_are_no_calculation_input():
    # Kept on the private filter: a public path needs a derivation chain over invalid memory that stays 'sampled'.
    from knxplain.configuration.image import _proven_values
    report = {'values': {'A': '1', 'B': '2', 'C': '3'},
              'parameters': [{'id': 'A'}, {'id': 'B', 'variation': 'complete'}, {'id': 'C', 'variation': 'sampled'}]}
    assert _proven_values(report) == {'A': '1', 'B': '2'}


def test_an_explicit_output_must_match_the_formula_even_when_unmoved(tmp_path):
    _, app, _ = fixture(tmp_path)
    calculation(app, 'C', LIMIT, READ, 'b = a > 5 ? 1 : 0;')
    with pytest.raises(ValueError, match='conflict'):
        calculate_parameters(app, {LIMIT: '1', READ: '0'}, {LIMIT: '2', READ: '1'})


def test_a_moved_output_with_an_unknown_interaction_partner_blocks(tmp_path):
    from xml.etree import ElementTree as E
    _, app, _ = fixture(tmp_path)
    calculation(app, 'C', LIMIT, READ, 'b = a * 0;')
    left = app.program.find('.//ParameterCalculation[@Id="C"]/LParameters')
    E.SubElement(left, 'ParameterRefRef', RefId=ENABLE, AliasName='u')
    app.program.find('.//ParameterCalculation[@Id="C"]/LRTransformation').text = 'b = (a > 0 && u > 0) ? 1 : 0;'
    # u is unknown: from a = -2 to a = 1 the output only moves when u > 0, which one input at a time never shows
    with pytest.raises(ValueError, match='unbekannten Eingängen|Missing explicit'):
        calculate_parameters(app, {LIMIT: '-2', READ: '0'}, {LIMIT: '1'})
