"""The read-only bus adapter of the download preflight."""
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.management.procedures.device import FREE_ACCESS_KEY
from xknx.telegram import IndividualAddress, apci

from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.transport.apdu import APDUError, PropertyAccessError


class ReadOnlyManagementAdapter:
    """Only DD0/Description/Property reads; deliberately rejects core mutations.

    Byte evidence is reserialized from XKNX's decoded response, not a raw bus
    capture. In particular, parser-normalized reserved fields cannot be audited.
    """

    def __init__(self, connection, address):
        self.connection = ReadOnlyConnection(connection, allow_free_authorize=True)
        self.address = IndividualAddress(address)

    async def exchange(self, request):
        service = request['service']
        if service == 'Descriptor':
            payload = apci.DeviceDescriptorRead(descriptor=0)
        elif service == 'Authorize':
            # Only the public free key. The request dictionary carries no key, so no other key can be sent.
            payload = apci.AuthorizeRequest(key=FREE_ACCESS_KEY)
        elif service == 'Description':
            payload = apci.PropertyDescriptionRead(object_index=request['object_index'],
                property_id=request['property_id'], property_index=0)
        elif service == 'ReadProperty':
            payload = apci.PropertyValueRead(**{k: request[k] for k in
                ('object_index', 'property_id', 'start_index', 'count')})
        elif service == 'ObjectType':
            # PID 1, the object list scan of a device without PID_IO_LIST (A5 Step 3, 1.1.11)
            payload = apci.PropertyValueRead(
                object_index=request['object_index'], property_id=1, start_index=1, count=1
            )
        else:
            raise PropertyAccessError('Read-only preflight rejects service: ' + service)  # i18n-ok: technical
        try:
            telegram = await self.connection.request(payload)
        except ManagementConnectionTimeout as error:
            raise TimeoutError(str(error)) from error
        except ManagementConnectionRefused as error:
            raise ConnectionError(str(error)) from error
        if telegram.source_address != self.address:
            raise APDUError('Response source address mismatch')  # i18n-ok: technical
        if type(telegram.payload) is not payload.RESPONSE_TYPE:
            raise APDUError('Response APCI type mismatch')  # i18n-ok: technical
        reply = telegram.payload
        if service == 'Descriptor':
            if reply.descriptor != 0: raise APDUError('Unexpected descriptor type')  # i18n-ok: technical
            return {**request, 'data': reply.value.to_bytes(2, 'big')}
        if service == 'Authorize':
            return {**request, 'data': bytes([reply.level])}
        packet = bytes(reply.to_knx())
        return {**request, 'data': b'', '_apdu': {
            'request_hex': bytes(payload.to_knx()).hex(), 'response_hex': packet.hex()}}

    def close(self):
        # The owner's management context, not this adapter, closes the session.
        pass
