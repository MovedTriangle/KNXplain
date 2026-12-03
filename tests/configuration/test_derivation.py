"""Storage-free values derived from read values through the product formulas (plan ADR-004-parameter-formula-evaluator, Task 3)."""
from fixture_data import current_archive
import hashlib
import io
import json
import zipfile

from knxplain.configuration.calculation_rules import CalculationRule
from knxplain.configuration.decoding import decode_snapshot
from knxplain.configuration.derivation import conflict_reason, derive
from knxplain.products.application import Application

PERCENT = {'kind': 'integer', 'min': '0', 'max': '100'}
BYTE = {'kind': 'integer', 'min': '0', 'max': '255'}
SMALL = {'kind': 'integer', 'min': '0', 'max': '10'}


def row(key, value=None, memory=False, status=None):
    return {'id': key, 'value': value, 'memory_backed': memory,
            'status': status or ('decoded' if value is not None else 'unknown'), 'reason': None}


def rule(left, right, lr=None, rl=None, key='PC'):
    return CalculationRule(key, tuple((a, a) for a in left), tuple((a, a) for a in right), lr, rl)


def run(rules, rows, infos):
    derive(rules, rows, infos)
    return {r['id']: r for r in rows}


def test_a_missing_reverse_formula_is_replaced_by_inverting_the_forward_formula():
    rows = run([rule(['UI'], ['IMG'], lr='IMG = parseInt(UI*2.55+0.01);')],
               [row('UI'), row('IMG', '30', memory=True)], {'UI': {**PERCENT, 'min': '10'}, 'IMG': BYTE})
    assert rows['UI']['value'] == '12' and rows['UI']['status'] == 'decoded'
    assert rows['UI']['derivation'] == 'inversion' and rows['UI']['source'] == 'parameter_calculation'
    assert rows['UI']['calculations'] == ['PC']


def test_two_matching_candidates_stay_unknown():
    rows = run([rule(['X'], ['Y'], lr='Y = parseInt(X / 2);')], [row('X'), row('Y', '3', memory=True)],
               {'X': SMALL, 'Y': SMALL})
    assert rows['X']['status'] == 'unknown' and rows['X']['value'] is None


def test_a_reverse_result_of_the_wrong_type_falls_back_to_inversion():
    rows = run([rule(['X'], ['Y'], lr='Y = X - 3;', rl='X = Y + 0.5;')], [row('X'), row('Y', '4', memory=True)],
               {'X': SMALL, 'Y': SMALL})
    assert rows['X']['value'] == '7' and rows['X']['derivation'] == 'inversion'


def test_the_reverse_formula_never_overwrites_read_memory():
    rows = run([rule(['X', 'Z'], ['Y'], rl='X = Y + 3; Z = 9;')],
               [row('X'), row('Z', memory=True, status='invalid'), row('Y', '4', memory=True)],
               {'X': SMALL, 'Z': SMALL, 'Y': SMALL})
    assert rows['X']['value'] == '7' and rows['X']['derivation'] == 'rl'
    assert rows['Z']['status'] == 'invalid' and rows['Z']['value'] is None
    assert rows['Y'] == row('Y', '4', memory=True)


def test_an_output_counts_only_when_it_does_not_depend_on_an_unknown_input():
    rows = run([rule(['A', 'B'], ['P', 'Q'], rl='A = P; B = Q;')],
               [row('A'), row('B'), row('P', '1', memory=True), row('Q', memory=True, status='invalid')],
               {key: SMALL for key in 'ABPQ'})
    assert rows['A']['value'] == '1' and rows['B']['status'] == 'unknown'


def test_an_inversion_needs_outputs_that_depend_on_one_unknown_input_only():
    rows = run([rule(['X', 'Y'], ['S'], lr='S = X + Y;')], [row('X'), row('Y'), row('S', '20', memory=True)],
               {'X': SMALL, 'Y': SMALL, 'S': BYTE})
    assert rows['X']['status'] == 'unknown' and rows['Y']['status'] == 'unknown'


def test_a_conflict_makes_the_value_and_its_dependants_unknown():
    rules = [rule(['X'], ['Y'], rl='X = Y;', key='PC-1'), rule(['X'], ['Y'], rl='X = Y + 1;', key='PC-2'),
             rule(['W'], ['X'], rl='W = X;', key='PC-3')]
    rows = run(rules, [row('X'), row('W'), row('Y', '4', memory=True)], {'X': SMALL, 'W': SMALL, 'Y': SMALL})
    assert rows['X']['status'] == 'unknown' and rows['X']['reason'] == conflict_reason()
    assert rows['W']['status'] == 'unknown'


def test_derived_values_feed_further_rules():
    rules = [rule(['W'], ['X'], rl='W = X * 2;', key='PC-2'), rule(['X'], ['Y'], rl='X = Y + 1;', key='PC-1')]
    rows = run(rules, [row('W'), row('X'), row('Y', '2', memory=True)], {'X': SMALL, 'W': SMALL, 'Y': SMALL})
    assert rows['W']['value'] == '6' and rows['W']['calculations'] == ['PC-2']


def busch_jaeger_reading():
    with zipfile.ZipFile(io.BytesIO(current_archive('1.1.11'))) as outer:
        snapshot = json.loads(outer.read('reading.json'))['snapshot']
        product = outer.read('product.knxprod')
    app = Application.from_archive(zipfile.ZipFile(io.BytesIO(product)), snapshot['application'])
    result = decode_snapshot(app, snapshot, address='1.1.11', product_sha256=hashlib.sha256(product).hexdigest())
    return {r['id'].rsplit('_', 1)[-1]: r for r in result['parameters']}


def test_the_busch_jaeger_reading_derives_storage_free_values():
    rows = busch_jaeger_reading()
    # PC-284 has no reverse formula: V_Image_11 = 30 inverts to 12, V_Image_10 = 0 to 0
    assert (rows['R-233']['value'], rows['R-233']['derivation']) == ('12', 'inversion')
    assert (rows['R-226']['value'], rows['R-226']['derivation']) == ('0', 'inversion')
    # V_Image_9 = 1 is no result of parseInt(x*2.55+0.01) for any x in 0..100
    assert rows['R-218']['status'] == 'unknown'
    # PC-68 has a reverse formula: V_UI_8 = V_UII_1, read 0
    assert (rows['R-6']['value'], rows['R-6']['derivation']) == ('0', 'rl')
    # chain: V_Image_3 = 0 inverts PC-279 to V_UI_3 = 0, PC-68 then gives V_UI_15 = V_UII_8 = 0
    assert rows['R-66']['value'] == '0' and 'M-0007_A-3120-32-F64D_PC-279' in rows['R-66']['calculations']
    assert rows['R-67']['value'] == '0'
    assert rows['R-107']['status'] == 'unknown'


def test_a_small_unknown_domain_is_enumerated_not_sampled():
    rows = run([rule(['O'], ['X', 'U'], rl='O = (U == 7) ? 1 : X;')],
               [row('O'), row('X', '3', memory=True), row('U', memory=True, status='invalid')],
               {'O': SMALL, 'X': SMALL, 'U': PERCENT})
    assert rows['O']['status'] == 'unknown'


def test_a_derivation_names_whether_its_unknown_inputs_ran_through_their_whole_domain():
    wide = {'kind': 'integer', 'min': '0', 'max': '65535'}
    # A loop keeps the text analysis out, so the dependencies come from variation alone
    rows = run([rule(['A', 'B'], ['P', 'Q', 'W'], rl='for (var i = 0; i < 1; i++) { A = P; B = Q + W * 0; }')],
               [row('A'), row('B'), row('P', '1', memory=True), row('Q', memory=True, status='invalid'),
                row('W', memory=True, status='invalid')], {'A': SMALL, 'B': SMALL, 'P': SMALL, 'Q': SMALL, 'W': wide})
    assert rows['A']['value'] == '1' and rows['A']['variation'] == 'sampled'
    rows = run([rule(['A'], ['P', 'Q'], rl='for (var i = 0; i < 1; i++) { A = P + Q * 0; }')], [row('A'), row('P', '1', memory=True),
               row('Q', memory=True, status='invalid')], {'A': SMALL, 'P': SMALL, 'Q': SMALL})
    assert rows['A']['variation'] == 'complete'


def test_a_repeated_decode_comes_from_the_cache_as_an_own_copy(monkeypatch):
    from knxplain.configuration import decoding
    with zipfile.ZipFile(io.BytesIO(current_archive('1.1.11'))) as outer:
        snapshot = json.loads(outer.read('reading.json'))['snapshot']
        product = outer.read('product.knxprod')
    app = Application.from_archive(zipfile.ZipFile(io.BytesIO(product)), snapshot['application'])
    arguments = dict(address='1.1.11', product_sha256=hashlib.sha256(product).hexdigest())
    first = decode_snapshot(app, snapshot, **arguments)
    first['values'].clear()
    calls = []
    monkeypatch.setattr(decoding, '_decode_snapshot', lambda *a, **k: calls.append(1))
    second = decode_snapshot(app, snapshot, **arguments)
    assert not calls and second['decoded_count'] == len(second['values']) > 0
    app.program.set('Name', 'changed')
    decode_snapshot(app, snapshot, **arguments)
    assert calls == [1]


def test_inputs_no_wanted_output_reads_are_not_varied():
    # W has a wide unknown domain: had it been varied for A, A would only be 'sampled'
    wide = {'kind': 'integer', 'min': '0', 'max': '4000'}
    rows = run([rule(['A', 'B'], ['P', 'W'], rl='A = P; B = W;')],
               [row('A'), row('B', memory=True, status='invalid'), row('P', '1', memory=True),
                row('W', memory=True, status='invalid')], {'A': SMALL, 'B': SMALL, 'P': SMALL, 'W': wide})
    assert rows['A']['value'] == '1' and rows['A']['variation'] == 'complete'


def test_an_output_that_reads_two_unknown_inputs_needs_their_combinations():
    binary = {'kind': 'integer', 'min': '0', 'max': '1'}
    rows = run([rule(['O'], ['A', 'B', 'K'], rl='O = A * B + K;')],
               [row('O'), row('A', memory=True, status='invalid'), row('B', memory=True, status='invalid'),
                row('K', '0', memory=True)], {'O': SMALL, 'A': binary, 'B': binary, 'K': SMALL})
    assert rows['O']['status'] == 'unknown'  # a = b = 1 gives 1, one input at a time never shows it


def test_combinations_that_keep_the_output_constant_prove_it():
    binary = {'kind': 'integer', 'min': '0', 'max': '1'}
    rows = run([rule(['O'], ['A', 'B', 'K'], rl='O = K + (A * B) * 0;')],
               [row('O'), row('A', memory=True, status='invalid'), row('B', memory=True, status='invalid'),
                row('K', '3', memory=True)], {'O': SMALL, 'A': binary, 'B': binary, 'K': SMALL})
    assert (rows['O']['value'], rows['O']['variation']) == ('3', 'complete')


def test_without_a_readable_text_two_varied_inputs_leave_the_value_sampled():
    binary = {'kind': 'integer', 'min': '0', 'max': '1'}
    rows = run([rule(['O'], ['A', 'B', 'K'], rl='for (var i = 0; i < 1; i++) { O = K + A * 0 + B * 0; }')],
               [row('O'), row('A', memory=True, status='invalid'), row('B', memory=True, status='invalid'),
                row('K', '3', memory=True)], {'O': SMALL, 'A': binary, 'B': binary, 'K': SMALL})
    assert (rows['O']['value'], rows['O']['variation']) == ('3', 'sampled')
