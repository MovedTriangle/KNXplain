"""The read-only management adapter of the download preflight: it sends reads and the public free key only.

`downloads/adapter/protocol.py` holds only the `DownloadAdapter` protocol (two signatures, no code), so it has no tests.
"""
import asyncio

import pytest
from xknx.exceptions import CouldNotParseAddress, ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, apci

from configuration.conftest import refused
from downloads.ids import safe_id
from downloads.runtime_fakes import DEVICE, FakeConnection, description_reply, telegram, value_reply
from knxplain.configuration.reader import ConfigurationReadError
from knxplain.downloads.adapter.read_only import ReadOnlyManagementAdapter
from knxplain.transport.apdu import APDUError, PropertyAccessError

FREE_KEY = 0xFFFFFFFF


def exchange(connection, request, address=DEVICE):
    adapter = ReadOnlyManagementAdapter(connection, address)
    return asyncio.run(adapter.exchange(request))


class TestDescriptor:
    def test_the_descriptor_zero_is_read_and_returned_as_two_bytes(self):
        connection = FakeConnection(telegram(apci.DeviceDescriptorResponse(descriptor=0, value=0x07B0)))

        result = exchange(connection, {'service': 'Descriptor', 'tag': 5})

        assert result == {'service': 'Descriptor', 'tag': 5, 'data': b'\x07\xb0'}
        assert connection.payloads == [apci.DeviceDescriptorRead(descriptor=0)]

    def test_a_descriptor_of_another_type_is_refused(self):
        connection = FakeConnection(telegram(apci.DeviceDescriptorResponse(descriptor=1, value=0x07B0)))

        with pytest.raises(APDUError):
            exchange(connection, {'service': 'Descriptor'})

    def test_a_small_value_is_padded_to_two_bytes(self):
        connection = FakeConnection(telegram(apci.DeviceDescriptorResponse(descriptor=0, value=1)))

        assert exchange(connection, {'service': 'Descriptor'})['data'] == b'\x00\x01'


class TestAuthorize:
    def test_only_the_public_free_key_is_sent(self):
        connection = FakeConnection(telegram(apci.AuthorizeResponse(level=3)))

        exchange(connection, {'service': 'Authorize'})

        assert connection.payloads == [apci.AuthorizeRequest(key=FREE_KEY)]

    def test_a_key_in_the_request_is_never_sent(self):
        connection = FakeConnection(telegram(apci.AuthorizeResponse(level=3)))

        exchange(connection, {'service': 'Authorize', 'key': 0x12345678})

        assert connection.payloads[0].key == FREE_KEY

    def test_the_level_is_returned_as_one_byte(self):
        connection = FakeConnection(telegram(apci.AuthorizeResponse(level=2)))

        assert exchange(connection, {'service': 'Authorize'}) == {'service': 'Authorize', 'data': b'\x02'}


class TestDescription:
    def test_the_description_of_the_property_is_read_with_property_index_zero(self):
        connection = FakeConnection(description_reply(object_index=3, property_id=7))

        exchange(connection, {'service': 'Description', 'object_index': 3, 'property_id': 7})

        assert connection.payloads == [apci.PropertyDescriptionRead(object_index=3, property_id=7, property_index=0)]

    def test_the_result_keeps_the_request_and_adds_the_bytes_of_both_apdus(self):
        connection = FakeConnection(description_reply(object_index=3, property_id=7))
        request = {'service': 'Description', 'object_index': 3, 'property_id': 7, 'tag': 'x'}

        result = exchange(connection, request)

        assert result['data'] == b'' and result['tag'] == 'x' and result['property_id'] == 7
        assert result['_apdu'] == {'request_hex': bytes(connection.payloads[0].to_knx()).hex(),
                                   'response_hex': bytes(description_reply(
                                       object_index=3, property_id=7).payload.to_knx()).hex()}

    def test_the_request_dictionary_is_not_changed(self):
        request = {'service': 'Description', 'object_index': 0, 'property_id': 56}

        exchange(FakeConnection(description_reply()), request)

        assert request == {'service': 'Description', 'object_index': 0, 'property_id': 56}


class TestReadProperty:
    def request(self, **changes):
        return {'service': 'ReadProperty', 'object_index': 2, 'property_id': 9, 'start_index': 3, 'count': 4,
                'element_width': 2} | changes

    def test_the_value_is_read_with_start_index_and_count(self):
        connection = FakeConnection(value_reply(b'\x01\x02', object_index=2, property_id=9, start_index=3, count=4))

        exchange(connection, self.request())

        assert connection.payloads == [apci.PropertyValueRead(object_index=2, property_id=9, start_index=3, count=4)]

    def test_the_result_carries_the_apdu_hex_of_the_exchange(self):
        connection = FakeConnection(value_reply(b'\x01\x02', object_index=2, property_id=9, start_index=3, count=4))

        result = exchange(connection, self.request())

        assert result['_apdu']['response_hex'].endswith('0102')
        assert result['_apdu']['request_hex'] == bytes(connection.payloads[0].to_knx()).hex()
        assert result['data'] == b'' and result['element_width'] == 2

    def test_the_object_type_is_read_as_property_one_at_start_index_one(self):
        connection = FakeConnection(value_reply(b'\x00\x03', object_index=6, property_id=1))

        result = exchange(connection, {'service': 'ObjectType', 'object_index': 6})

        assert connection.payloads == [apci.PropertyValueRead(object_index=6, property_id=1, start_index=1, count=1)]
        assert result['service'] == 'ObjectType' and result['_apdu']['response_hex'].endswith('0003')


class TestRejectedServices:
    @pytest.mark.parametrize('service', ['WriteProperty', 'Restart', 'Connect', 'Disconnect', 'Identity', 'MemoryWrite',
                                         'descriptor', ''], ids=safe_id)
    def test_any_other_service_is_refused_before_anything_is_sent(self, service):
        connection = FakeConnection()

        with pytest.raises(PropertyAccessError):
            exchange(connection, {'service': service})

        assert connection.payloads == []


class TestFailures:
    def test_a_management_timeout_becomes_a_timeout_error(self):
        connection = FakeConnection(ManagementConnectionTimeout('no answer'))

        with pytest.raises(TimeoutError) as caught:
            exchange(connection, {'service': 'Descriptor'})

        assert 'no answer' in str(caught.value) and isinstance(caught.value.__cause__, ManagementConnectionTimeout)

    def test_a_refused_management_connection_becomes_a_connection_error(self):
        connection = FakeConnection(ManagementConnectionRefused('refused'))

        with pytest.raises(ConnectionError) as caught:
            exchange(connection, {'service': 'Descriptor'})

        assert 'refused' in str(caught.value) and isinstance(caught.value.__cause__, ManagementConnectionRefused)

    def test_another_error_of_the_connection_passes_through(self):
        connection = FakeConnection(RuntimeError('boom'))

        with pytest.raises(RuntimeError):
            exchange(connection, {'service': 'Descriptor'})

    def test_an_answer_of_another_device_is_refused(self):
        connection = FakeConnection(telegram(apci.DeviceDescriptorResponse(descriptor=0, value=1), source='1.1.6'))

        with pytest.raises(APDUError):
            exchange(connection, {'service': 'Descriptor'})

    def test_the_address_of_the_adapter_is_the_one_that_must_answer(self):
        connection = FakeConnection(telegram(apci.DeviceDescriptorResponse(descriptor=0, value=1), source='1.1.6'))

        assert exchange(connection, {'service': 'Descriptor'}, address='1.1.6')['data'] == b'\x00\x01'

    def test_an_answer_of_another_service_is_refused(self):
        connection = FakeConnection(telegram(apci.AuthorizeResponse(level=1)))

        with pytest.raises(APDUError):
            exchange(connection, {'service': 'Descriptor'})

    def test_an_answer_of_a_subclass_type_is_not_accepted_as_the_response_type(self):
        class Special(apci.PropertyValueResponse):
            pass

        connection = FakeConnection(telegram(Special(object_index=0, property_id=56, count=1, start_index=1,
                                                     data=b'\x00')))

        with pytest.raises(APDUError):
            exchange(connection, {'service': 'ReadProperty', 'object_index': 0, 'property_id': 56, 'start_index': 1,
                                  'count': 1})


class TestReadOnlyGuard:
    def test_the_requests_pass_the_read_only_connection_and_are_audited(self):
        connection = FakeConnection(telegram(apci.DeviceDescriptorResponse(descriptor=0, value=1)),
                                    telegram(apci.AuthorizeResponse(level=1)))
        adapter = ReadOnlyManagementAdapter(connection, DEVICE)

        asyncio.run(adapter.exchange({'service': 'Descriptor'}))
        asyncio.run(adapter.exchange({'service': 'Authorize'}))

        assert [row['type'] for row in adapter.connection.audit] == ['DeviceDescriptorRead', 'AuthorizeRequest']

    def test_the_guard_lets_the_free_key_through(self):
        adapter = ReadOnlyManagementAdapter(FakeConnection(), DEVICE)

        assert adapter.connection.allow_free_authorize is True

    def test_the_guard_blocks_another_key(self):
        adapter = ReadOnlyManagementAdapter(FakeConnection(), DEVICE)

        with refused(ConfigurationReadError):
            asyncio.run(adapter.connection.request(apci.AuthorizeRequest(key=1)))

    def test_the_guard_blocks_a_property_write(self):
        connection = FakeConnection()
        adapter = ReadOnlyManagementAdapter(connection, DEVICE)

        with refused(ConfigurationReadError):
            asyncio.run(adapter.connection.request(apci.PropertyValueWrite(object_index=0, property_id=1, data=b'')))

        assert connection.payloads == []

    def test_the_guard_wraps_the_connection_that_it_was_given(self):
        connection = FakeConnection()

        assert ReadOnlyManagementAdapter(connection, DEVICE).connection.connection is connection


class TestAdapterIdentity:
    def test_the_address_is_an_individual_address(self):
        assert ReadOnlyManagementAdapter(FakeConnection(), '1.2.3').address == IndividualAddress('1.2.3')

    def test_an_address_that_is_no_individual_address_is_refused(self):
        with pytest.raises(CouldNotParseAddress):
            ReadOnlyManagementAdapter(FakeConnection(), 'not an address')

    def test_close_does_nothing_and_leaves_the_connection_open(self):
        connection = FakeConnection()
        adapter = ReadOnlyManagementAdapter(connection, DEVICE)

        assert adapter.close() is None
        assert connection.payloads == []
