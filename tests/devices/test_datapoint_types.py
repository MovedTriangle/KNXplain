"""`specific_dpts`: the datapoint types shown for an object. A subtype already includes its main type."""
import pytest

from knxplain.devices.datapoint_types import specific_dpts


class TestSpecificDpts:
    @pytest.mark.parametrize('labels, shown', [
        ((), ()),
        (('1',), ('1',)),
        (('1.001',), ('1.001',)),
        (('1', '1.001'), ('1.001',)),
        (('1.001', '1'), ('1.001',)),
        (('1', '1.001', '1.002'), ('1.001', '1.002')),
        (('5', '9.001'), ('5', '9.001')),
        (('9.001', '1.001'), ('9.001', '1.001')),
        (('1.001', '1.001'), ('1.001',)),
        (('1', '1'), ('1',)),
        (('2', '1', '2', '1.001'), ('2', '1.001')),
    ])
    def test_a_main_type_with_a_subtype_in_the_list_is_dropped(self, labels, shown):
        assert specific_dpts(labels) == shown

    def test_a_main_type_is_not_confused_with_another_main_type_that_starts_with_its_digits(self):
        assert specific_dpts(('1', '10.001', '100.001')) == ('1', '10.001', '100.001')

    def test_the_first_occurrence_decides_the_order(self):
        assert specific_dpts(('9.001', '1.001', '9.001', '5.001', '1.001')) == ('9.001', '1.001', '5.001')

    def test_the_result_is_a_tuple(self):
        assert isinstance(specific_dpts(['1', '5']), tuple)

    def test_a_generator_is_read_once(self):
        assert specific_dpts(label for label in ('1', '1.001', '5')) == ('1.001', '5')
