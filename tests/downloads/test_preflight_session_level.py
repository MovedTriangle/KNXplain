"""A read-only preflight does not know the session access level. The device decides on reads, writes stay cautious."""
import pytest
from xknx.telegram import apci

import asyncio

from knxplain.configuration.reader import ConfigurationReadError, ReadOnlyConnection
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.downloads.adapter.read_only import ReadOnlyManagementAdapter
from knxplain.downloads.preflight import DownloadPreflight, error_status
from knxplain.downloads.runtime import PropertyDescription
from knxplain.transport import apdu
from knxplain.transport.apdu import APDUError, PropertyAccessError, PropertyReadRefused
from projects.test_download_preflight import Connection, candidate, run

FIELDS = bytes([0, 71, 0x10, 0x01])  # object 0, PID 71, one element at start index 1
HEADER = apdu.header(apdu.PROPERTY_RESPONSE)


def description(read_level, write_level=15):
    return PropertyDescription(0, 71, 2, 4, False, 255, read_level, write_level)


def read_request():
    return {'service': 'ReadProperty', 'object_index': 0, 'property_id': 71, 'start_index': 1, 'count': 1}


def decode(raw):
    return apdu.decode_response(read_request(), raw, element_width=2)


def test_negative_property_response_is_a_refusal_by_the_device():
    negative = HEADER + bytes([0, 71, 0x00, 0x01])
    with pytest.raises(PropertyReadRefused):
        decode(negative)


@pytest.mark.parametrize('error,status', [(PropertyReadRefused('x'), 'read_refused'), (PropertyAccessError('x'), 'access_denied')])
def test_a_refusal_and_a_local_access_denial_have_their_own_status(error, status):
    assert error_status(error) == status


@pytest.mark.parametrize('raw', [
    HEADER + bytes([0, 71, 0x00, 0x01]) + b'\x00\x06',   # zero elements but data attached
    HEADER + bytes([0, 71, 0x00, 0x02]),                 # other start index
    HEADER + bytes([0, 72, 0x00, 0x01]),                 # other property
    HEADER + bytes([1, 71, 0x00, 0x01]),                 # other object
    HEADER + bytes([0, 71, 0x20, 0x01]),                 # two elements without data
    HEADER + bytes([0, 71, 0x10, 0x01])])                # one element without data
def test_other_malformed_responses_stay_protocol_errors(raw):
    with pytest.raises(APDUError) as error:
        decode(raw)
    assert not isinstance(error.value, PropertyReadRefused)


def test_a_valid_positive_response_still_decodes():
    assert decode(HEADER + FIELDS + b'\x00\x06') == b'\x00\x06'


@pytest.mark.parametrize('read_level,level', [(3, 3), (3, 0), (3, None), (0, None), (15, 15)])
def test_reads_are_allowed_when_the_session_level_suffices_or_is_unknown(read_level, level):
    description(read_level).authorize(1, 1, level=level)


@pytest.mark.parametrize('read_level,level', [(3, 15), (0, 15)])
def test_reads_are_refused_when_the_session_level_is_too_low(read_level, level):
    with pytest.raises(PropertyAccessError, match='Insufficient'):
        description(read_level).authorize(1, 1, level=level)


@pytest.mark.parametrize('write_level', [0, 3, 15])
def test_a_write_right_is_never_shown_for_an_unknown_session_level(write_level):
    with pytest.raises(PropertyAccessError, match='Unknown session access level'):
        description(15, write_level).authorize(1, 1, write=True, level=None)


async def restrictive(request, telegram):
    if type(request) is apci.PropertyDescriptionRead and request.property_id == 71:
        telegram.payload.access = 0x0f


def test_a_restrictive_description_does_not_block_the_read_while_the_level_is_unknown():
    report = run(Connection(restrictive, authorize_level=None))
    assert report['complete'] and report['identity_matches'], report
    assert report['session_access_level']['source'] == 'not_determined'
    assert report['session_access_level']['level'] is None
    assert 'A_Authorize was not answered' in report['session_access_level']['note']
    assert not report['mutation_attempted'] and not report['written']


def test_a_restrictive_description_blocks_locally_once_the_level_is_known():
    conn = Connection(restrictive, authorize_level=3)
    report = run(conn)
    assert report['status'] == 'access_denied' and not report['complete']
    assert report['session_access_level']['level'] == 3
    assert not any(type(p) is apci.PropertyValueRead and p.property_id == 71 for p in conn.sent)


@pytest.mark.parametrize('level', [0, 2, 3, 15])
def test_the_level_from_the_free_key_is_reported_and_used_for_write_rights(level):
    report = run(Connection(authorize_level=level))
    assert report['session_access_level'] == {'source': 'a_authorize_free_key', 'level': level, 'key': 'FFFFFFFF'}
    assert report['rights'] and all(r['level'] == level for r in report['rights'])
    assert all(r['authorization'] == 'free_key_level_from_a_authorize' for r in report['rights'])


def test_without_an_answer_the_write_rights_use_the_worst_case_level():
    report = run(Connection(authorize_level=None))
    assert all(r['level'] == 15 and r['authorization'] == 'assumed_worst_case_level_15' for r in report['rights'])


@pytest.mark.parametrize('key', [0, 1, 0xFFFFFFFE, 0x12345678])
def test_no_key_except_the_free_key_can_pass_the_guard(key):
    conn = Connection()
    guard = ReadOnlyConnection(conn, allow_free_authorize=True)
    with pytest.raises(ConfigurationReadError):
        asyncio.run(guard.request(apci.AuthorizeRequest(key=key)))
    assert conn.sent == []


def test_the_free_key_passes_only_where_the_caller_asked_for_it():
    refused = ReadOnlyConnection(Connection())
    with pytest.raises(ConfigurationReadError):
        asyncio.run(refused.request(apci.AuthorizeRequest(key=0xFFFFFFFF)))
    conn = Connection()
    allowed = ReadOnlyConnection(conn, allow_free_authorize=True)
    reply = asyncio.run(allowed.request(apci.AuthorizeRequest(key=0xFFFFFFFF)))
    assert reply.payload.level == 3 and allowed.audit == [{'type': 'AuthorizeRequest', 'key': 0xFFFFFFFF}]


def test_the_preflight_adapter_always_sends_the_free_key_whatever_the_request_says():
    conn = Connection()
    adapter = ReadOnlyManagementAdapter(conn, '1.1.7')
    result = asyncio.run(adapter.exchange({'service': 'Authorize', 'key': 0x12345678}))
    assert [p.key for p in conn.sent if type(p) is apci.AuthorizeRequest] == [0xFFFFFFFF]
    assert result['data'] == bytes([3])


def test_the_preflight_adapter_reads_an_object_type_for_the_scan():
    # A5 Step 3, 1.1.11: without PID_IO_LIST the workflow scans PID 1; the read-only preflight must allow it
    conn = Connection()
    result = asyncio.run(ReadOnlyManagementAdapter(conn, '1.1.7').exchange({'service': 'ObjectType', 'object_index': 0}))
    read, = [p for p in conn.sent if type(p) is apci.PropertyValueRead]
    assert (read.object_index, read.property_id, read.start_index, read.count) == (0, 1, 1, 1)
    assert result['service'] == 'ObjectType' and result['_apdu']['request_hex'] == apdu.encode_request(
        {'service': 'ObjectType', 'object_index': 0}, limit=15).hex()


@pytest.mark.parametrize('service', ['KeyWrite', 'AuthorizeWithKey'])
def test_there_is_no_service_to_write_or_try_a_key(service):
    conn = Connection()
    with pytest.raises(PropertyAccessError):
        asyncio.run(ReadOnlyManagementAdapter(conn, '1.1.7').exchange({'service': service}))
    assert not conn.sent


def unloaded(object_index):
    async def hook(request, telegram):
        if (type(request) is apci.PropertyValueRead and request.property_id == 5
                and request.object_index == object_index):
            telegram.payload.data = b'\x00'
    return hook


def test_the_second_program_may_be_unloaded_and_its_state_is_reported():
    report = run(Connection(unloaded(5)))
    assert report['complete'] and report['identity_matches'], report
    observed = report['state_observations']
    assert observed and {o['state_hex'] for o in observed if o['object_index'] == 5} == {'00'}
    assert all(o['object_type'] == 4 and o['required_loaded'] is False for o in observed)
    assert not report['mutation_attempted'] and not report['written'] and not report['download_ready']


def test_a_loaded_second_program_is_reported_too():
    report = run(Connection())
    assert report['complete'] and {o['state_hex'] for o in report['state_observations']} == {'01'}


@pytest.mark.parametrize('object_index', [1, 2, 3, 4])
def test_every_other_program_object_must_still_be_loaded(object_index):
    report = run(Connection(unloaded(object_index)))
    assert not report['complete'] and report['status'] == 'mismatch'
    assert not report['mutation_attempted'] and not report['download_ready']


def test_the_real_download_still_requires_every_program_to_be_loaded():
    image, contract = candidate()
    assert DownloadPreflight(image, None, contract, 3).observe_second_program is True
    assert DownloadWorkflow(image, None, 3, contract=contract).observe_second_program is False


def test_a_refusal_by_the_device_is_reported_and_the_read_was_actually_sent():
    async def refuse(request, telegram):
        if type(request) is apci.PropertyValueRead and (request.object_index, request.property_id) == (0, 71):
            telegram.payload = apci.PropertyValueResponse(object_index=0, property_id=71,
                                                          start_index=request.start_index, count=0, data=b'')
    conn = Connection(refuse)
    report = run(conn)
    assert report['status'] == 'read_refused' and not report['complete'] and not report['identity_matches']
    assert any(type(p) is apci.PropertyValueRead and p.property_id == 71 for p in conn.sent)
    assert not report['mutation_attempted'] and not report['download_ready'] and not report['written']
    assert report['errors'] and report['errors'][0]['type'] == 'PropertyReadRefused'
