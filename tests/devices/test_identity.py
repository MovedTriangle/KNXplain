"""Serial identity of a device: reading it from the bus and attaching a recorded observation to a project."""
import asyncio
import copy

import pytest
from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import apci

from configuration.conftest import refused
from devices.bus_fakes import (SERIAL, SERIAL_HEX, BusManagement, FakeSerialManagement, cases, device_key,
                               isolated_masters, other_reply, program_device, run, serial_device, serial_reply)
from downloads.ids import safe_id
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.devices import identity
from knxplain.devices.masks.model import MaskProfile
from knxplain.devices.identity import read_serial_identity, read_serial_responders, serial_hex, attach_serial_identity

pytestmark = pytest.mark.usefixtures('isolated_masters')

ADDRESS = '1.1.5'
KEY = device_key(0xa7)
OTHER_KEY = device_key(0xa8)
APPLICATION = 'M-0083_A-0005-02-ABCD'
PROGRAM = {'manufacturer': 0x83, 'number': 5, 'version': 2}


def source(caught):
    return caught.value.args[0].source


def probe(responders=(ADDRESS,), serial=SERIAL_HEX):
    """The recorded serial address probe: one response per responding address."""
    responses = [{'source_address': a, 'serial_number': serial, 'payload_address_raw': '0.0.0'} for a in responders]
    addresses = sorted(set(responders))
    return {'request_serial': serial, 'responses': responses, 'addresses': addresses,
            'status': 'confirmed_at_expected_address' if addresses else 'no_response'}


def observation(**changes):
    """A complete, stable recording of an application device."""
    return {'address': ADDRESS, 'serial_number': SERIAL_HEX, 'serial_repeat_hex': SERIAL_HEX,
            'serial_after_probe_hex': SERIAL_HEX, 'count_hex': '0001', 'complete': True, 'read_only': True,
            'written': False, 'program': dict(PROGRAM), 'mask': '0x0020', 'serial_address_read': probe()} | changes


def identity_observation(**changes):
    return observation(program=None, identity_kind='serial_only', mask='0x0912') | changes


def project(*, device=None, others=None):
    devices = {KEY: {'individual_address': ADDRESS, 'application': APPLICATION} | (device or {})}
    devices.update(others or {})
    return {'devices': devices}


def identity_project(**device):
    return project(device={'product_source': 'identity', 'application': None} | device)


class TestSerialHex:
    def test_six_bytes_become_lowercase_hex(self):
        assert serial_hex(b'\x00\xfa\x00\x00\x0a\x0b') == '00fa00000a0b'

    @pytest.mark.parametrize('raw', [bytes(5) + b'\x01', b'\xff' * 5 + b'\xfe', b'\x01' + bytes(5)], ids=safe_id)
    def test_a_serial_next_to_the_reserved_values_is_valid(self, raw):
        assert serial_hex(raw) == raw.hex()

    @pytest.mark.parametrize('raw', [bytes(6), b'\xff' * 6, bytes(5), bytes(7), b'', b'\x01' * 12], ids=safe_id)
    def test_a_serial_of_another_length_or_a_reserved_value_is_refused(self, raw):
        with refused():
            serial_hex(raw)

    @pytest.mark.parametrize('raw', cases(bytearray(b'\x01' * 6), '010101010101', None, [1] * 6), ids=safe_id)
    def test_a_value_that_is_no_bytes_object_is_refused(self, raw):
        with refused():
            serial_hex(raw.value)

    def test_a_memoryview_is_no_bytes_object(self):
        with refused():
            serial_hex(memoryview(b'\x01' * 6))


class TestAttachSerialIdentity:
    def test_the_serial_and_the_recording_are_attached_to_the_device(self):
        result = attach_serial_identity(project(), KEY, observation())

        assert result['devices'][KEY]['knx_serial_number'] == SERIAL_HEX
        assert result['devices'][KEY]['knx_identity'] == observation()

    def test_the_given_project_and_recording_stay_unchanged(self):
        original, recording = project(), observation()
        before = copy.deepcopy(original), copy.deepcopy(recording)

        result = attach_serial_identity(original, KEY, recording)
        result['devices'][KEY]['knx_identity']['program']['version'] = 99

        assert (original, recording) == before

    def test_other_devices_of_the_project_are_kept(self):
        other = {'individual_address': '1.1.9', 'knx_serial_number': '00fa00000a99'}

        result = attach_serial_identity(project(others={OTHER_KEY: other}), KEY, observation())

        assert result['devices'][OTHER_KEY] == other

    def test_a_device_that_did_not_answer_the_serial_probe_is_attached_too(self):
        result = attach_serial_identity(project(), KEY, observation(serial_address_read=probe(responders=())))

        assert result['devices'][KEY]['knx_serial_number'] == SERIAL_HEX

    def test_several_answers_of_the_same_address_are_one_confirmation(self):
        recording = observation(serial_address_read=probe(responders=(ADDRESS, ADDRESS)))

        assert KEY in attach_serial_identity(project(), KEY, recording)['devices']

    def test_the_same_serial_stored_in_capitals_is_accepted(self):
        result = attach_serial_identity(project(device={'knx_serial_number': SERIAL_HEX.upper()}), KEY, observation())

        assert result['devices'][KEY]['knx_serial_number'] == SERIAL_HEX

    def test_the_serial_of_another_device_with_another_value_is_accepted(self):
        other = {'individual_address': '1.1.9', 'knx_serial_number': '00fa00000a99'}

        assert attach_serial_identity(project(others={OTHER_KEY: other}), KEY, observation())

    def test_a_device_without_a_serial_value_next_to_it_is_accepted(self):
        others = {OTHER_KEY: {'individual_address': '1.1.9', 'knx_serial_number': 5}, device_key(0xa9): {}}

        assert attach_serial_identity(project(others={**others}), KEY, observation())


class TestDeviceReference:
    @pytest.mark.parametrize('key', [ADDRESS, '', None, KEY.upper(), KEY[:-1], 5], ids=safe_id)
    def test_a_reference_that_is_no_permanent_identifier_is_refused(self, key):
        with refused():
            attach_serial_identity(project(), key, observation())

    def test_a_valid_identifier_of_no_project_device_is_not_found(self):
        with pytest.raises(KeyError):
            attach_serial_identity(project(), device_key(0xb9), observation())


class TestRecordingProof:
    @pytest.mark.parametrize('changes', cases(
        {'address': '1.1.6'}, {'address': None}, {'complete': False}, {'complete': 1}, {'complete': None},
        {'read_only': False}, {'read_only': 1}, {'read_only': None}, {'written': True}, {'written': 0},
        {'written': None}, {'serial_repeat_hex': '00fa00000a0c'}, {'serial_repeat_hex': None},
        {'serial_after_probe_hex': '00fa00000a0c'}, {'serial_after_probe_hex': SERIAL_HEX.upper()},
        {'count_hex': '0002'}, {'count_hex': None},
    ), ids=safe_id)
    def test_a_recording_that_is_not_stable_and_read_only_is_refused(self, changes):
        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(**changes.value))

        assert 'not proven by a stable read recording' in source(caught)

    @pytest.mark.parametrize('field', ['complete', 'read_only', 'written', 'count_hex', 'serial_repeat_hex',
                                       'serial_after_probe_hex', 'address'])
    def test_a_missing_proof_field_is_refused(self, field):
        recording = {k: v for k, v in observation().items() if k != field}

        with refused() as caught:
            attach_serial_identity(project(), KEY, recording)

        assert 'not proven by a stable read recording' in source(caught)

    @pytest.mark.parametrize('serial', [bytes(6).hex(), 'ff' * 6, '0102'])
    def test_an_invalid_serial_number_is_refused(self, serial):
        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(serial_number=serial))

        assert 'valid KNX serial number' in source(caught)

    def test_a_serial_number_that_is_no_hex_text_is_refused(self):
        with pytest.raises(ValueError):
            attach_serial_identity(project(), KEY, observation(serial_number='xyz'))


class TestExpectedProgram:
    @pytest.mark.parametrize('program', cases(
        {**PROGRAM, 'manufacturer': 0x84}, {**PROGRAM, 'number': 6}, {**PROGRAM, 'version': 3}, None, {},
    ), ids=safe_id)
    def test_another_application_than_the_project_device_is_refused(self, program):
        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(program=program.value))

        assert 'application does not match' in source(caught)

    @pytest.mark.parametrize('application, program', [
        ('M-0083_A-00B0-32-0B5E', (0x83, 0xB0, 0x32)), ('M-00A1_A-0005-02', (0xA1, 5, 2)),
        ('M-0083_A-0005-02-AB-CD', (0x83, 5, 2)), ('M-0083_A-ab12-0f-0B5E', (0x83, 0xAB12, 0x0F)),
        ('M-1234_A-0005-02-ABCD', (0x1234, 5, 2)), ('M-F0A1_A-0005-02-ABCD', (0xF0A1, 5, 2)),
    ], ids=safe_id)
    def test_every_part_of_the_application_id_is_read_as_hex(self, application, program):
        expected = dict(zip(('manufacturer', 'number', 'version'), program))

        result = attach_serial_identity(project(device={'application': application}), KEY,
                                        observation(program=expected))

        assert result['devices'][KEY]['knx_identity']['program'] == expected

    def test_a_device_without_an_application_cannot_be_checked(self):
        with pytest.raises(ValueError):
            attach_serial_identity(project(device={'application': None}), KEY, observation())

    def test_the_recording_proof_is_checked_before_the_application(self):
        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(written=True, program=None))

        assert 'stable read recording' in source(caught)

    def test_a_device_of_another_product_source_is_checked_by_its_application(self):
        with refused() as caught:
            attach_serial_identity(project(device={'product_source': 'knxprod'}), KEY,
                                   identity_observation())

        assert 'application does not match' in source(caught)


class TestIdentityOnlyDevice:
    def test_a_serial_only_recording_of_a_coupler_mask_is_attached(self):
        result = attach_serial_identity(identity_project(), KEY, identity_observation())

        assert result['devices'][KEY]['knx_identity']['identity_kind'] == 'serial_only'

    def test_the_stored_mask_may_equal_the_recorded_mask(self):
        recording_project = identity_project(knx_identity={'mask': '0x0912'})

        assert attach_serial_identity(recording_project, KEY, identity_observation())

    def test_a_device_without_stored_identity_text_is_accepted(self):
        assert attach_serial_identity(identity_project(knx_identity=None), KEY, identity_observation())

    def test_a_recording_with_a_program_is_refused(self):
        with refused() as caught:
            attach_serial_identity(identity_project(), KEY, identity_observation(program=dict(PROGRAM)))

        assert 'has no program' in source(caught)

    @pytest.mark.parametrize('kind', [None, 'program', 'SERIAL_ONLY', ''], ids=safe_id)
    def test_a_recording_of_another_identity_kind_is_refused(self, kind):
        with refused() as caught:
            attach_serial_identity(identity_project(), KEY, identity_observation(identity_kind=kind))

        assert 'has no program' in source(caught)

    def test_another_stored_mask_is_refused(self):
        with refused() as caught:
            attach_serial_identity(identity_project(knx_identity={'mask': '0x091A'}), KEY, identity_observation())

        assert 'does not match the stored mask' in source(caught)

    @pytest.mark.parametrize('mask', ['0x0020', '0x0010', '0x0701'], ids=safe_id)
    def test_a_mask_with_a_program_identity_is_refused(self, mask):
        with refused() as caught:
            attach_serial_identity(identity_project(), KEY, identity_observation(mask=mask))

        assert 'not allowed for an identity device' in source(caught)

    @pytest.mark.parametrize('mask', ['0x0900', '0x1234', '0x0001', '0xFFFF'], ids=safe_id)
    def test_a_mask_without_a_remote_serial_resource_is_refused(self, mask):
        with refused() as caught:
            attach_serial_identity(identity_project(), KEY, identity_observation(mask=mask))

        assert 'not allowed for an identity device' in source(caught)

    @pytest.mark.parametrize('mask', [None, 'zz', '', 0x912, '0x10000'], ids=safe_id)
    def test_a_mask_that_is_no_hex_text_is_refused(self, mask):
        with refused() as caught:
            attach_serial_identity(identity_project(), KEY, identity_observation(mask=mask))

        assert 'not allowed for an identity device' in source(caught)

    def test_the_mask_of_a_second_serial_coupler_is_accepted(self):
        assert attach_serial_identity(identity_project(), KEY, identity_observation(mask='0x091A'))

    def test_a_mask_without_the_prefix_is_read_as_hex(self):
        assert attach_serial_identity(identity_project(), KEY, identity_observation(mask='912'))


class FakeCatalog:
    """A mask catalog whose profile has the given capabilities."""

    def __init__(self, *capabilities):
        self.capabilities = frozenset(capabilities)

    def resolve(self, mask):
        return MaskProfile(mask, None, 'system1', capabilities=self.capabilities)


class TestMaskWithProgramAndSerialIdentity:
    """No shipped mask has both identities, so the refusal of a program identity is checked with a fake catalog."""

    @pytest.fixture(autouse=True)
    def both_identities(self, monkeypatch):
        monkeypatch.setattr(identity, 'MaskCatalog', lambda: FakeCatalog('program_identity', 'serial_identity'))

    def test_a_reading_by_serial_alone_is_refused_for_it_and_names_the_mask(self):
        management = FakeSerialManagement(serial_device())

        with refused() as caught:
            run(read_serial_identity(management, ADDRESS, expected_mask=0x0912, expected_program=None))

        assert 'has a program identity' in source(caught)
        assert caught.value.args[0].values == {'mask': '0x0912'}
        assert management.opened == []

    def test_a_recording_by_serial_alone_is_refused_for_it(self):
        with refused() as caught:
            attach_serial_identity(identity_project(), KEY, identity_observation())

        assert 'not allowed for an identity device' in source(caught)
        assert caught.value.args[0].values['error'].args[0].source.startswith('The mask {mask} has a program identity')


class TestSerialProbeProof:
    @pytest.mark.parametrize('responders', [('1.1.6',), (ADDRESS, '1.1.6'), ('1.1.6', '1.1.7')], ids=safe_id)
    def test_an_answer_from_another_address_is_refused(self, responders):
        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(serial_address_read=probe(responders)))

        assert 'contradiction or from another address' in source(caught)

    def test_an_answer_with_another_serial_number_is_refused(self):
        recording = probe()
        recording['responses'][0]['serial_number'] = '00fa00000a0c'

        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(serial_address_read=recording))

        assert 'contradiction or from another address' in source(caught)

    def test_one_contradicting_answer_among_correct_ones_is_refused(self):
        recording = probe((ADDRESS, ADDRESS))
        recording['responses'][1]['serial_number'] = '00fa00000a0c'

        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(serial_address_read=recording))

        assert 'contradiction or from another address' in source(caught)

    @pytest.mark.parametrize('changes', cases(
        {'status': 'no_response'}, {'status': 'conflicting_responses'}, {'status': None},
        {'request_serial': '00fa00000a0c'}, {'request_serial': None},
        {'addresses': []}, {'addresses': ['1.1.6']}, {'addresses': [ADDRESS, ADDRESS]},
    ), ids=safe_id)
    def test_a_probe_that_contradicts_its_own_answers_is_inconsistent(self, changes):
        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(serial_address_read=probe() | changes.value))

        assert 'proof is inconsistent' in source(caught)

    @pytest.mark.parametrize('changes', cases({'status': 'confirmed_at_expected_address'}, {'addresses': [ADDRESS]}),
                             ids=safe_id)
    def test_a_probe_without_answers_must_say_so(self, changes):
        with refused() as caught:
            attach_serial_identity(project(), KEY, observation(serial_address_read=probe(()) | changes.value))

        assert 'proof is inconsistent' in source(caught)


class TestStoredIdentity:
    @pytest.mark.parametrize('stored', cases('00fa00000a0c', 'zz', '', b'\x00\xfa', 5, ['00fa00000a0b']),
                             ids=safe_id)
    def test_another_stored_serial_is_never_replaced(self, stored):
        with refused() as caught:
            attach_serial_identity(project(device={'knx_serial_number': stored.value}), KEY, observation())

        assert 'must not be replaced automatically' in source(caught)

    def test_the_same_serial_stored_for_this_device_is_accepted_again(self):
        assert attach_serial_identity(project(device={'knx_serial_number': SERIAL_HEX}), KEY, observation())

    @pytest.mark.parametrize('stored', [SERIAL_HEX, SERIAL_HEX.upper()], ids=safe_id)
    def test_a_serial_that_belongs_to_another_device_is_refused(self, stored):
        others = {OTHER_KEY: {'individual_address': '1.1.9', 'knx_serial_number': stored}}

        with refused() as caught:
            attach_serial_identity(project(others=others), KEY, observation())

        assert 'already assigned to another device' in source(caught)


def identity_reading(device=None, *, mask=0x0912, program=None, replies=(), address=ADDRESS):
    management = FakeSerialManagement(device or serial_device(), replies)
    result = run(read_serial_identity(management, address, expected_mask=mask, expected_program=program))
    return management, result


class TestReadSerialIdentityResult:
    def test_a_coupler_reading_reports_mask_serial_and_the_serial_only_kind(self):
        _, result = identity_reading()

        assert (result['mask'], result['program'], result['identity_kind']) == ('0x0912', None, 'serial_only')
        assert (result['serial_number'], result['serial_repeat_hex'], result['serial_after_probe_hex']) == (
            SERIAL_HEX, SERIAL_HEX, SERIAL_HEX)

    def test_the_reading_is_marked_complete_read_only_and_without_write(self):
        _, result = identity_reading()

        assert (result['complete'], result['read_only'], result['written'], result['address_write_tested']) == (
            True, True, False, False)
        assert result['address'] == ADDRESS

    def test_the_count_and_the_description_of_the_serial_property_are_reported(self):
        _, result = identity_reading()

        assert result['count_hex'] == '0001'
        assert result['property_description'] == {'object_index': 0, 'property_id': 11, 'data_type': 22,
                                                  'max_count': 1}

    def test_start_and_finish_are_timestamps(self):
        _, result = identity_reading()

        assert result['started'] <= result['finished']
        assert result['started'].endswith('+00:00') and result['finished'].endswith('+00:00')

    def test_the_target_is_opened_twice_before_and_after_the_serial_address_probe(self):
        management, _ = identity_reading()

        assert management.opened == [ADDRESS, ADDRESS]

    def test_the_audit_lists_only_reads_of_both_connections(self):
        _, result = identity_reading()

        kinds = [row['type'] for row in result['audit']]
        assert kinds.count('DeviceDescriptorRead') == 2
        assert kinds.count('PropertyDescriptionRead') == 1
        assert kinds.count('PropertyValueRead') == 4
        assert set(kinds) == {'DeviceDescriptorRead', 'PropertyDescriptionRead', 'PropertyValueRead'}

    def test_the_serial_property_is_read_with_the_count_and_twice_before_the_probe_and_once_after(self):
        device = serial_device()

        identity_reading(device)

        reads = [(p.start_index, p.property_id) for p in device.requests if type(p) is apci.PropertyValueRead]
        assert reads == [(0, 11), (1, 11), (1, 11), (1, 11)]

    def test_the_serial_property_is_described_by_its_id_at_object_0(self):
        device = serial_device()

        identity_reading(device)

        [description] = [p for p in device.requests if type(p) is apci.PropertyDescriptionRead]
        assert (description.object_index, description.property_id, description.property_index) == (0, 11, 0)

    def test_the_whole_reading_runs_under_a_time_limit(self, monkeypatch):
        limits = []
        original = asyncio.timeout
        monkeypatch.setattr(asyncio, 'timeout', lambda delay: limits.append(delay) or original(delay))

        identity_reading()

        assert len(limits) == 1 and 0 < limits[0] < 120

    def test_an_application_device_reports_its_program_and_has_no_identity_kind(self):
        _, result = identity_reading(program_device(), mask=0x0020, program=dict(PROGRAM))

        assert result['program'] == PROGRAM
        assert result['mask'] == '0x0020'
        assert 'identity_kind' not in result

    def test_the_application_is_read_on_both_connections(self):
        device = program_device()

        identity_reading(device, mask=0x0020, program=dict(PROGRAM))

        assert device.count(apci.PropertyValueRead, lambda p: p.property_id == 13) == 2


class TestSerialAddressProbe:
    def test_without_a_responder_the_probe_reports_no_response(self):
        _, result = identity_reading()

        assert result['serial_address_read'] == {'request_serial': SERIAL_HEX, 'responses': [], 'addresses': [],
                                                 'status': 'no_response'}

    def test_a_reply_from_the_expected_address_confirms_it(self):
        _, result = identity_reading(replies=[serial_reply(ADDRESS)])

        assert result['serial_address_read']['status'] == 'confirmed_at_expected_address'
        assert result['serial_address_read']['addresses'] == [ADDRESS]

    @pytest.mark.parametrize('sources', [('1.1.6',), (ADDRESS, '1.1.6'), ('1.1.7', '1.1.6')], ids=safe_id)
    def test_a_reply_from_another_address_is_a_conflict(self, sources):
        _, result = identity_reading(replies=[serial_reply(a) for a in sources])

        assert result['serial_address_read']['status'] == 'conflicting_responses'
        assert result['serial_address_read']['addresses'] == sorted(sources)

    def test_the_same_address_answering_twice_is_no_conflict(self):
        _, result = identity_reading(replies=[serial_reply(ADDRESS), serial_reply(ADDRESS)])

        assert result['serial_address_read']['status'] == 'confirmed_at_expected_address'
        assert len(result['serial_address_read']['responses']) == 2

    def test_replies_with_another_serial_number_are_dropped(self):
        other = bytes.fromhex('00fa00000a0c')

        _, result = identity_reading(replies=[serial_reply('1.1.6', other), serial_reply(ADDRESS)])

        assert result['serial_address_read']['addresses'] == [ADDRESS]
        assert len(result['serial_address_read']['responses']) == 1

    def test_the_probe_asks_for_the_serial_number_of_the_device(self):
        management, _ = identity_reading()

        request, _timeout = management.broadcast.calls[0]
        assert type(request) is apci.IndividualAddressSerialRead
        assert request.serial == SERIAL


class TestReadSerialResponders:
    def test_every_serial_reply_is_listed_with_its_source_serial_and_address(self):
        replies = [serial_reply('1.1.5', SERIAL, '1.1.5'), serial_reply('1.1.6', SERIAL)]

        result = run(read_serial_responders(BusManagement(replies=replies), SERIAL))

        assert result == [
            {'source_address': '1.1.5', 'serial_number': SERIAL_HEX, 'payload_address_raw': '1.1.5'},
            {'source_address': '1.1.6', 'serial_number': SERIAL_HEX, 'payload_address_raw': '0.0.0'}]

    def test_a_reply_of_another_kind_is_skipped_and_the_collection_goes_on(self):
        replies = [other_reply('1.1.4'), serial_reply('1.1.5'), other_reply('1.1.6'), serial_reply('1.1.7')]

        result = run(read_serial_responders(BusManagement(replies=replies), SERIAL))

        assert [r['source_address'] for r in result] == ['1.1.5', '1.1.7']

    def test_without_replies_the_list_is_empty(self):
        assert run(read_serial_responders(BusManagement(), SERIAL)) == []

    def test_the_wait_defaults_to_three_seconds(self):
        management = BusManagement()

        run(read_serial_responders(management, SERIAL))

        assert management.broadcast.calls[0][1] == 3

    def test_the_wait_can_be_set(self):
        management = BusManagement()

        run(read_serial_responders(management, SERIAL, timeout=7))

        assert management.broadcast.calls[0][1] == 7

    def test_the_request_carries_the_serial_number(self):
        management = BusManagement()

        run(read_serial_responders(management, SERIAL))

        assert management.broadcast.calls[0][0].serial == SERIAL


class TestReadSerialIdentityRefusals:
    @pytest.mark.parametrize('address', ['0.0.0', '1.1.05', '01.1.5'], ids=safe_id)
    def test_an_address_that_is_not_written_in_its_normal_form_is_refused(self, address):
        management = FakeSerialManagement(serial_device())

        with refused():
            run(read_serial_identity(management, address, expected_mask=0x0912, expected_program=None))

        assert management.opened == []

    @pytest.mark.parametrize('address', ['x', '16.0.1', '1.1.256', '1/1/1', '', '001.001.005'], ids=safe_id)
    def test_an_address_that_cannot_be_parsed_is_refused_before_any_connection(self, address):
        management = FakeSerialManagement(serial_device())

        with pytest.raises(CouldNotParseAddress):
            run(read_serial_identity(management, address, expected_mask=0x0912, expected_program=None))

        assert management.opened == []

    @pytest.mark.parametrize('mask', [0x0020, 0x0010, 0x0900, 0x1234], ids=safe_id)
    def test_an_identity_by_serial_needs_a_mask_without_program_identity_and_with_a_serial(self, mask):
        management = FakeSerialManagement(serial_device())

        with refused():
            run(read_serial_identity(management, ADDRESS, expected_mask=mask, expected_program=None))

        assert management.opened == []

    def test_a_device_with_another_mask_than_chosen_is_refused(self):
        with refused() as caught:
            identity_reading(serial_device(mask=0x091A))

        assert 'fresh mask version contradicts' in source(caught)

    def test_a_program_that_the_device_does_not_report_is_refused(self):
        with refused(ConfigurationReadError):
            identity_reading(program_device(version=3), mask=0x0020, program=dict(PROGRAM))

    def test_a_mask_that_changes_during_the_probe_is_refused(self):
        device = serial_device()
        device.change_on(lambda p: type(p) is apci.DeviceDescriptorRead, 2, lambda: setattr(device, 'mask', 0x091A))

        with refused() as caught:
            identity_reading(device)

        assert 'mask version changed' in source(caught)

    def test_a_serial_number_that_changes_after_the_probe_is_refused(self):
        device = serial_device()
        change_serial_on_read(device, 3)

        with refused() as caught:
            identity_reading(device)

        assert 'not stable' in source(caught)

    def test_a_serial_number_that_changes_between_two_replies_is_refused(self):
        device = serial_device()
        change_serial_on_read(device, 2)

        with refused() as caught:
            identity_reading(device)

        assert 'changed between two read replies' in source(caught)

    def test_a_program_that_changes_after_the_probe_is_refused(self):
        device = program_device()
        device.change_on(lambda p: type(p) is apci.PropertyValueRead and p.property_id == 13, 2,
                         lambda: device.set_property(3, 13, bytes([0, 0x83, 0, 5, 9]), type_=0x15))

        with refused(ConfigurationReadError):
            identity_reading(device, mask=0x0020, program=dict(PROGRAM))


def change_serial_on_read(device, nth):
    """Replace the serial number before the nth read of its first element."""
    device.change_on(lambda p: type(p) is apci.PropertyValueRead and p.property_id == 11 and p.start_index == 1, nth,
                     lambda: device.set_property(0, 11, bytes.fromhex('00fa00000a0c'), type_=22))


class TestSerialPropertyChecks:
    @pytest.mark.parametrize('option, value, text', [
        ('type_', 21, 'six-byte description'), ('type_', 23, 'six-byte description'),
        ('type_', 0, 'six-byte description'), ('max_count', 2, 'six-byte description'),
        ('max_count', 0, 'six-byte description'), ('description_pid', 12, 'six-byte description'),
        ('count_answer', b'\x00\x02', 'does not report a single'),
        ('count_answer', b'\x00\x00', 'does not report a single'),
        ('count_answer', b'\x01\x01', 'does not report a single'),
        ('count_answer', b'\x01', 'does not report a single'),
    ], ids=safe_id)
    def test_a_property_that_is_no_single_six_byte_serial_is_refused(self, option, value, text):
        device = serial_device_with(**{option: value})

        with refused() as caught:
            identity_reading(device)

        assert text in source(caught)

    def test_a_data_type_with_the_high_bits_of_the_type_field_set_is_accepted(self):
        _, result = identity_reading(serial_device_with(type_=22 | 64))

        assert result['property_description']['data_type'] == 22

    @pytest.mark.parametrize('serial', [bytes(6), b'\xff' * 6], ids=safe_id)
    def test_a_reserved_serial_number_is_refused(self, serial):
        with refused() as caught:
            identity_reading(serial_device_with(serial=serial))

        assert 'valid KNX serial number' in source(caught)

    def test_a_serial_property_of_another_object_index_description_is_refused(self):
        device = serial_device_with()
        device.override(apci.PropertyDescriptionRead, lambda p: _description(object_index=1))

        with refused() as caught:
            identity_reading(device)

        assert 'six-byte description' in source(caught)

    def test_the_serial_number_is_read_without_authorization_or_writing(self):
        device = serial_device()

        identity_reading(device)

        assert {type(p) for p in device.requests} == {apci.DeviceDescriptorRead, apci.PropertyDescriptionRead,
                                                      apci.PropertyValueRead}


def serial_device_with(*, serial=SERIAL, type_=22, max_count=None, description_pid=None, count_answer=None):
    device = serial_device(serial=serial)
    device.set_property(0, 11, serial, type_=type_, max_count=max_count, description_pid=description_pid,
                        count_answer=count_answer)
    return device


def _description(**changes):
    from types import SimpleNamespace
    values = {'object_index': 0, 'property_id': 11, 'type_': 22, 'max_count': 1, 'access': 0x33}
    return SimpleNamespace(**(values | changes))
