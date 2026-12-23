"""The interpretation rules of System 7 (no System B fallback)."""
import pytest

from downloads.ids import safe_id
from knxplain.devices.masks.system7 import rules


class TestPropertyCount:
    @pytest.mark.parametrize(('raw', 'count'), [(b'\x00\x05', 5), (b'\x01\x00', 256), (b'\x00\x00\x01\x02', 258),
                                                (b'\x07', 7)],
                             ids=safe_id)
    def test_the_count_is_read_as_a_big_endian_number(self, raw, count):
        assert rules.property_count(raw, 511, 1, 23) == (count, 'big')

    def test_the_limit_the_index_and_the_property_do_not_change_the_count(self):
        assert rules.property_count(b'\x00\x03', 1, 9, 99) == (3, 'big')


class TestIdentityObjectType:
    def test_object_index_3_is_the_application_object_of_type_3(self):
        assert rules.identity_object_type(3) == 3

    @pytest.mark.parametrize('index', [0, 1, 2, 4, 255, -3, None])
    def test_every_other_index_has_no_identity_type(self, index):
        assert rules.identity_object_type(index) is None
