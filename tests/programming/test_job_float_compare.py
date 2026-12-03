"""Readback comparison of float parameters, including derived storage-free ones (A5 Step 3, job 3d2909f1)."""
from knxplain.programming.job import same_float

DERIVED = {'memory_backed': False, 'info': {'kind': 'float', 'min': '0', 'max': '10'}}
STORED = {'memory_backed': True, 'bits': 16, 'width': 2, 'info': {'kind': 'float', 'encoding': 'DPT 9', 'min': '-100',
                                                                   'max': '100'}}


def test_a_derived_float_without_memory_compares_as_a_number():
    assert same_float(DERIVED, '2.5', '2.50')
    assert not same_float(DERIVED, '2.5', '2.6')


def test_a_stored_float_compares_by_its_encoding():
    assert same_float(STORED, '10', '10.0')


def test_the_readback_expects_derived_memory_values_and_ignores_followers():
    from knxplain.programming.job import expected_values
    memory = {'memory_backed': True, 'code_segment': 'S', 'address': 52, 'size_in_bit': 8, 'bit_offset': 0}
    baseline = {'values': {'UI': '12', 'IMAGE': '30', 'ALIAS': '30', 'FOLLOWER': '30', 'OTHER': '1'},
                'parameters': [{'id': 'UI', 'derivation': 'inversion'}, {'id': 'IMAGE', **memory},
                               {'id': 'ALIAS', **memory}, {'id': 'FOLLOWER', 'derivation': 'rl'},
                               {'id': 'OTHER', **memory, 'address': 60}]}
    assert expected_values(baseline, {'UI': '20'}, {'IMAGE': '51'}) == {'UI': '20', 'IMAGE': '51', 'OTHER': '1'}
