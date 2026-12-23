"""BCU1 configuration rules: the run-control byte is the proof that an application runs."""
import pytest

from devices.classic_data import profile_of
from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks.resources import ResourceAccess, child
from knxplain.devices.masks.system1 import configuration as rules


class TestAcceptsState:
    @pytest.mark.parametrize('raw', (b'\x10', b'\x20', b'\x30', b'\x31', b'\xff', b'\x70', b'\x11', b'\x21'),
                             ids=safe_id)
    def test_a_run_control_byte_with_the_user_or_the_serial_interface_bit_is_accepted(self, raw):
        assert rules.accepts_state(raw) is True

    @pytest.mark.parametrize('raw', (b'\x00', b'\x01', b'\x0f', b'\x40', b'\x80', b'\xc0', b'\xcf'), ids=safe_id)
    def test_a_run_control_byte_without_both_bits_is_refused(self, raw):
        assert rules.accepts_state(raw) is False

    @pytest.mark.parametrize('raw', (b'', b'\x20\x20', b'\x20\x00', b'\x00\x20', b'\x30\x30\x30'), ids=safe_id)
    def test_the_state_is_exactly_one_byte(self, raw):
        assert rules.accepts_state(raw) is False

    def test_the_answer_is_a_bool(self):
        assert type(rules.accepts_state(b'\x20')) is bool
        assert type(rules.accepts_state(b'\x01')) is bool


class TestDeclaredRules:
    @pytest.mark.parametrize('mask', (0x0010, 0x0011, 0x0012, 0x0013, 0x1011, 0x1012, 0x1013))
    def test_the_state_resource_is_a_remote_readable_resource_of_the_mask(self, isolated_masks, mask):
        resource = ResourceAccess(None, profile_of(mask), style=rules.MANAGEMENT_STYLE).resource(rules.STATE_RESOURCE)

        assert child(resource, 'AccessRights').get('Read') != 'None'

    def test_bcu1_has_no_management_style_and_only_absolute_parameters(self):
        assert rules.MANAGEMENT_STYLE is None
        assert rules.PARAMETER_KINDS == {'absolute'}
