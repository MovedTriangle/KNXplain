"""BCU2 configuration rules: LSM capture only, with the load state as the proof of a loaded application."""
import pytest

from configuration.conftest import refused
from configuration.fake_device import system2_device
from devices.classic_data import access_of, profile_of, run
from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.devices.masks.resources import ResourceAccess, child
from knxplain.devices.masks.system2 import configuration as rules


class TestAcceptsState:
    def test_only_a_loaded_state_is_accepted(self):
        assert rules.accepts_state(b'\1') is True

    @pytest.mark.parametrize('raw', (b'\0', b'\2', b'\3', b'\4', b'\5', b'\x81', b'', b'\1\0', b'\0\1', b'\1\1'),
                             ids=safe_id)
    def test_every_other_state_is_refused(self, raw):
        assert rules.accepts_state(raw) is False

    def test_a_text_is_not_a_state(self):
        assert rules.accepts_state('\1') is False


class TestVerifyLive:
    @pytest.mark.parametrize('mask', (0x0020, 0x0021, 0x0025), ids=safe_id)
    def test_a_device_with_lsm_management_is_accepted(self, mask):
        device = system2_device(style=b'\2' if mask == 0x0025 else b'\0')

        assert run(rules.verify_live(access_of(device), profile_of(mask))) is None

    @pytest.mark.parametrize('style', (b'\1', b'\x7f', b'\xff'), ids=safe_id)
    def test_a_device_with_simple_management_is_refused(self, style):
        device = system2_device(style=style)

        with refused(ConfigurationReadError):
            run(rules.verify_live(access_of(device), profile_of(0x0020)))

    def test_the_management_style_is_read_before_anything_is_accepted(self):
        device = system2_device()

        run(rules.verify_live(access_of(device), profile_of(0x0020)))

        assert [p.address for p in device.requests if hasattr(p, 'address')] == [0x115]


class TestDeclaredRules:
    @pytest.mark.parametrize('mask', (0x0020, 0x0021, 0x0025), ids=safe_id)
    def test_the_state_resource_is_a_remote_readable_resource_of_the_lsm_style(self, mask):
        resource = ResourceAccess(None, profile_of(mask), style=rules.MANAGEMENT_STYLE).resource(rules.STATE_RESOURCE)

        assert child(resource, 'AccessRights').get('Read') != 'None'

    def test_bcu2_captures_with_lsm_and_resolves_objects_by_their_type(self):
        assert rules.MANAGEMENT_STYLE == 'lsm'
        assert rules.OBJECT_RESOLUTION == 'object_type'
        assert rules.PARAMETER_KINDS == {'absolute', 'relative', 'property'}
