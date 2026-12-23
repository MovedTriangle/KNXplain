"""Application state before and after a capture: the live read and the offline check of its evidence."""
import asyncio
from types import MappingProxyType

import pytest

from configuration.conftest import make_app, refused
from knxplain.configuration import state_evidence
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.state_evidence import read_state, validate_state_evidence
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.devices.masks.model import MaskProfile

# System 2, System B and System 300 report the load state in a property of the application object
PROPERTY_MASKS = ('MV-0020', 'MV-07B0', 'MV-0300-01000001000000000000')


def loaded_property_snapshot(**extra):
    return {'application_load_state_before': '01', 'application_load_state_after': '01', **extra}


def family_snapshot(resource, before, after=None, **extra):
    evidence = {'resource': resource, 'before': before, 'after': before if after is None else after}
    return {'application_state_evidence': evidence, **extra}


def validate(mask, snapshot):
    validate_state_evidence(make_app(mask), snapshot)


class TestPropertyMappedEvidence:
    @pytest.mark.parametrize('mask', PROPERTY_MASKS)
    def test_a_loaded_application_before_and_after_is_valid(self, mask):
        validate(mask, loaded_property_snapshot())

    @pytest.mark.parametrize(('before', 'after'), [
        ('00', '01'), ('01', '00'), ('00', '00'), ('02', '02'), ('0001', '0001'), ('', ''), (None, None),
        ('01', None), (None, '01')])
    def test_any_other_state_is_refused(self, before, after):
        snapshot = {'application_load_state_before': before, 'application_load_state_after': after}

        with refused():
            validate('MV-0020', snapshot)

    @pytest.mark.parametrize('missing', ['application_load_state_before', 'application_load_state_after'])
    def test_a_missing_state_is_refused(self, missing):
        snapshot = loaded_property_snapshot()
        del snapshot[missing]

        with refused():
            validate('MV-0020', snapshot)

    def test_an_empty_snapshot_is_refused(self):
        with refused():
            validate('MV-0020', {})

    def test_family_state_evidence_is_refused_beside_the_load_state(self):
        snapshot = loaded_property_snapshot(**family_snapshot('ApplicationLoadStatus', '01'))

        with refused():
            validate('MV-0020', snapshot)

    def test_family_state_evidence_alone_is_refused(self):
        with refused():
            validate('MV-0020', family_snapshot('ApplicationLoadStatus', '01'))

    def test_empty_family_state_evidence_is_refused_too(self):
        with refused():
            validate('MV-0020', loaded_property_snapshot(application_state_evidence={}))


class TestFamilyStateEvidence:
    @pytest.mark.parametrize(('mask', 'family', 'resource', 'state'), [
        ('MV-0010', 'system1', 'ApplicationRunStatus', '20'),
        ('MV-0010', 'system1', 'ApplicationRunStatus', '10'),
        ('MV-0010', 'system1', 'ApplicationRunStatus', '30'),
        ('MV-0010', 'system1', 'ApplicationRunStatus', 'ff'),
        ('MV-1011', 'system1', 'ApplicationRunStatus', '20'),
        ('MV-0701', 'system7', 'ApplicationLoadStatus', '01')])
    def test_an_accepted_state_that_stayed_the_same_is_valid(self, mask, family, resource, state):
        validate(mask, family_snapshot(resource, state, mask_family=family))

    @pytest.mark.parametrize(('mask', 'resource', 'state'), [
        ('MV-0010', 'ApplicationRunStatus', '00'),
        ('MV-0010', 'ApplicationRunStatus', '0f'),
        ('MV-0010', 'ApplicationRunStatus', '2020'),
        ('MV-0010', 'ApplicationRunStatus', ''),
        ('MV-0701', 'ApplicationLoadStatus', '00'),
        ('MV-0701', 'ApplicationLoadStatus', '02'),
        ('MV-0701', 'ApplicationLoadStatus', '0101'),
        ('MV-0701', 'ApplicationLoadStatus', '')])
    def test_a_state_that_does_not_allow_the_evaluation_is_refused(self, mask, resource, state):
        with refused():
            validate(mask, family_snapshot(resource, state))

    def test_a_state_that_changed_between_before_and_after_is_refused(self):
        with refused():
            validate('MV-0010', family_snapshot('ApplicationRunStatus', '10', '20'))

    def test_a_missing_state_is_refused(self):
        with refused():
            validate('MV-0010', {'application_state_evidence': {'resource': 'ApplicationRunStatus'}})

    def test_a_missing_after_state_is_refused_beside_an_accepted_before_state(self):
        evidence = {'resource': 'ApplicationRunStatus', 'before': '20'}

        with refused():
            validate('MV-0010', {'application_state_evidence': evidence})

    @pytest.mark.parametrize('resource', ['ApplicationLoadStatus', 'ApplicationRunStatu', '', None])
    def test_the_resource_of_another_family_is_refused(self, resource):
        with refused():
            validate('MV-0010', family_snapshot(resource, '20'))

    def test_the_load_state_of_the_application_object_is_refused_for_this_mask(self):
        with refused():
            validate('MV-0701', loaded_property_snapshot())

    @pytest.mark.parametrize('key', ['application_load_state_before', 'application_load_state_after'])
    def test_a_single_load_state_beside_family_evidence_is_refused(self, key):
        snapshot = family_snapshot('ApplicationLoadStatus', '01', **{key: '01'})

        with refused():
            validate('MV-0701', snapshot)

    def test_a_snapshot_without_any_evidence_is_refused(self):
        with refused():
            validate('MV-0701', {})

    def test_a_mask_without_configuration_support_is_refused(self, monkeypatch):
        profile = MaskProfile(0x0010, 'Bcu1', 'system1', features=MappingProxyType({}))
        monkeypatch.setattr('knxplain.devices.masks.catalog.profile_for_application', lambda app: profile)

        with refused(UnsupportedMask):
            validate_state_evidence(None, family_snapshot('ApplicationRunStatus', '20'))


class TestMaskFamily:
    @pytest.mark.parametrize(('mask', 'snapshot'), [
        ('MV-0020', loaded_property_snapshot),
        ('MV-0010', lambda: family_snapshot('ApplicationRunStatus', '20'))])
    def test_a_reading_of_another_family_is_refused(self, mask, snapshot):
        with refused():
            validate(mask, {**snapshot(), 'mask_family': 'system7'})

    @pytest.mark.parametrize(('mask', 'family', 'snapshot'), [
        ('MV-0020', 'system2', loaded_property_snapshot),
        ('MV-0010', 'system1', lambda: family_snapshot('ApplicationRunStatus', '20'))])
    def test_the_recorded_family_of_the_mask_is_valid(self, mask, family, snapshot):
        validate(mask, {**snapshot(), 'mask_family': family})

    def test_a_reading_without_recorded_family_is_checked_by_its_form_only(self):
        validate('MV-0020', loaded_property_snapshot())

    def test_an_empty_recorded_family_does_not_match(self):
        with refused():
            validate('MV-0020', {**loaded_property_snapshot(), 'mask_family': ''})

    def test_a_recorded_family_of_none_does_not_match(self):
        with refused():
            validate('MV-0020', {**loaded_property_snapshot(), 'mask_family': None})


class PropertyRead:
    """Replaces `dmp_interface_object_read_r`: the answer of the load state property and the calls it got."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    async def __call__(self, conn, index, pid, count, start):
        self.calls.append((conn, index, pid, count, start))
        return self.answer


def read(conn, mask, index, record, phase):
    asyncio.run(read_state(conn, make_profile(mask), index, record, phase))


def make_profile(mask):
    from knxplain.devices.masks.catalog import profile_for_application
    return profile_for_application(make_app(mask))


class TestReadPropertyMappedState:
    @pytest.fixture
    def property_read(self, monkeypatch):
        reader = PropertyRead(b'\x01')
        monkeypatch.setattr(state_evidence, 'dmp_interface_object_read_r', reader)
        return reader

    @pytest.mark.parametrize('phase', ['before', 'after'])
    def test_a_loaded_application_is_recorded_under_its_phase(self, property_read, phase):
        record = {}

        read('bus', 'MV-0020', 3, record, phase)

        assert record == {f'application_load_state_{phase}': '01'}

    def test_the_load_state_is_property_5_of_the_application_object(self, property_read):
        read('bus', 'MV-0020', 3, {}, 'before')

        assert property_read.calls == [('bus', 3, 5, 1, 1)]

    def test_the_index_zero_is_a_valid_application_object(self, property_read):
        read('bus', 'MV-0020', 0, {}, 'before')

        assert property_read.calls == [('bus', 0, 5, 1, 1)]

    def test_both_phases_are_kept_in_one_record(self, property_read):
        record = {}

        read('bus', 'MV-0020', 3, record, 'before')
        read('bus', 'MV-0020', 3, record, 'after')

        assert record == {'application_load_state_before': '01', 'application_load_state_after': '01'}

    def test_a_missing_application_object_is_refused_without_a_read(self, property_read):
        with refused(ConfigurationReadError):
            read('bus', 'MV-0020', None, {}, 'before')

        assert property_read.calls == []

    def test_an_application_that_is_not_loaded_is_refused_with_the_state_as_evidence(self, property_read):
        property_read.answer = b'\x02'
        record = {}

        with refused(ConfigurationReadError) as caught:
            read('bus', 'MV-0020', 3, record, 'before')

        assert caught.value.details == {'code': 'application_not_loaded', 'object_index': 3, 'state_hex': '02'}
        assert caught.value.args[0].values == {'index': 3, 'state': '02'}
        assert record == {'application_load_state_before': '02'}

    def test_a_load_state_of_two_bytes_is_not_loaded(self, property_read):
        property_read.answer = b'\x00\x01'

        with refused(ConfigurationReadError) as caught:
            read('bus', 'MV-0020', 3, {}, 'before')

        assert caught.value.details['state_hex'] == '0001'

    def test_a_state_change_after_the_capture_is_refused_and_recorded(self, property_read):
        property_read.answer = b'\x00'
        record = {'application_load_state_before': '01'}

        with refused(ConfigurationReadError) as caught:
            read('bus', 'MV-0020', 3, record, 'after')

        assert caught.value.details is None
        assert record == {'application_load_state_before': '01', 'application_load_state_after': '00'}


class FamilyDevice:
    """The device of a mask with a state resource in memory: `states` are the bytes of successive reads."""

    def __init__(self, *states):
        self.states, self.reads = list(states), []

    async def memory(self, address, size):
        self.reads.append((address, size))
        return self.states.pop(0)


class TestReadFamilyState:
    @pytest.fixture
    def device(self, monkeypatch):
        device = FamilyDevice()
        device.connections = []

        def access_for(conn):
            device.connections.append(conn)
            return device

        monkeypatch.setattr('knxplain.devices.reader.access_for', access_for)
        return device

    @pytest.mark.parametrize(('mask', 'resource', 'address', 'state'), [
        ('MV-0010', 'ApplicationRunStatus', 0x60, b'\x20'), ('MV-0701', 'ApplicationLoadStatus', 0xB6EC, b'\x01')])
    def test_the_state_resource_of_the_family_is_read_and_recorded(self, device, mask, resource, address, state):
        device.states = [state]
        record = {}

        read('bus', mask, None, record, 'before')

        assert device.reads == [(address, 1)]
        assert record == {'application_state_evidence': {'resource': resource, 'before': state.hex()}}

    def test_the_state_is_read_through_the_connection_of_the_reading(self, device):
        device.states = [b'\x20']

        read('the connection', 'MV-0010', None, {}, 'before')

        assert device.connections == ['the connection']

    def test_an_application_that_is_not_ready_is_refused_with_the_state_recorded(self, device):
        device.states = [b'\x00']
        record = {}

        with refused(ConfigurationReadError):
            read('bus', 'MV-0701', None, record, 'before')

        assert record['application_state_evidence'] == {'resource': 'ApplicationLoadStatus', 'before': '00'}

    def test_the_same_state_after_the_capture_is_accepted(self, device):
        device.states = [b'\x01', b'\x01']
        record = {}

        read('bus', 'MV-0701', None, record, 'before')
        read('bus', 'MV-0701', None, record, 'after')

        assert record['application_state_evidence'] == {'resource': 'ApplicationLoadStatus', 'before': '01',
                                                        'after': '01'}

    def test_a_state_that_is_no_longer_ready_after_the_capture_is_refused(self, device):
        device.states = [b'\x01', b'\x00']
        record = {}
        read('bus', 'MV-0701', None, record, 'before')

        with refused(ConfigurationReadError):
            read('bus', 'MV-0701', None, record, 'after')

        assert record['application_state_evidence']['after'] == '00'

    def test_another_accepted_state_after_the_capture_is_refused(self, device):
        device.states = [b'\x10', b'\x20']
        record = {}
        read('bus', 'MV-0010', None, record, 'before')

        with refused(ConfigurationReadError):
            read('bus', 'MV-0010', None, record, 'after')

        assert record['application_state_evidence'] == {'resource': 'ApplicationRunStatus', 'before': '10',
                                                        'after': '20'}

    def test_the_recorded_evidence_validates_offline(self, device):
        device.states = [b'\x01', b'\x01']
        record = {}
        read('bus', 'MV-0701', None, record, 'before')
        read('bus', 'MV-0701', None, record, 'after')

        validate('MV-0701', {**record, 'mask_family': 'system7'})

    def test_the_refusal_before_the_capture_differs_from_the_refusal_of_a_change_during_it(self, device):
        device.states = [b'\x00', b'\x01', b'\x00', b'\x10', b'\x20']

        def refusal(record, mask, phase):
            with refused(ConfigurationReadError) as caught:
                read('bus', mask, None, record, phase)
            return caught.value.args[0].source

        not_ready = refusal({}, 'MV-0701', 'before')
        record = {}
        read('bus', 'MV-0701', None, record, 'before')
        no_longer_ready = refusal(record, 'MV-0701', 'after')
        record = {}
        read('bus', 'MV-0010', None, record, 'before')
        another_state = refusal(record, 'MV-0010', 'after')

        assert not_ready != no_longer_ready
        assert no_longer_ready == another_state
