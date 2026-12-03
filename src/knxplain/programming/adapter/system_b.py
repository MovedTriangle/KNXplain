"""Real execution path for System B devices (mask 0x07B0), device-agnostic.

The adapter derives its allow-list itself from the compiled plan and from what it observes on the connection: the IO
list gives the object mapping, the PID 7 answers give the base of each relative segment, the last read of the device
control gives the only change it may write. It trusts the download workflow only for the order of the operations.
Nothing outside the plan is ever sent: no reset, no address write, no write to a property the plan does not name.
"""
import asyncio
import copy
from dataclasses import dataclass
import hashlib

from xknx.telegram import IndividualAddress, apci

from knxplain.configuration.decoding import FREE_ACCESS_KEY
from knxplain.downloads.engine import require
from knxplain.i18n import t
from knxplain.downloads.partial_context import PartialSource
from knxplain.downloads.property_transfers import data_bytes
from knxplain.downloads.resources import memory_control_requests, plan_relative_transfer, write_mask
from knxplain.downloads.system_b import prepare_mcb_plan
from knxplain.downloads.evidence import outdated_reading
from knxplain.downloads.targets import runtime_mapping
from knxplain.programming.scope import validate_job_scope
from knxplain.simulation.system_b import SystemBExecution
from knxplain.transport import apdu as wire
from knxplain.transport.apdu import APDUCapacity

DEVICE_CONTROL = (0, 14)
VERIFY_MODE_BIT = 0x04
IO_LIST = (0, 71)
SCANNED = 'object_type_scan'  # io_list_source of a reading from a device without PID_IO_LIST (A5 Step 3)


def object_list_changed() -> str:
    return t("The object list of the device differs from the reading. Please read the device again.")


def object_list_unchecked() -> str:
    return t("The object list of the device is not checked against the reading before writing.")


def needs_own_adapter() -> str:
    return t("The real execution needs its own bound device adapter.")


def archive_changed() -> str:
    return t("The approved archive changed after the approval.")


def image_deviates() -> str:
    return t("The image differs from the approved candidate.")


# SecurityModeRead: only the fixed, unauthenticated ETS security mode query (transport.apdu), never another one
READS = {'ObjectType', 'Description', 'ReadProperty', 'MemoryRead', 'UserMemoryRead', 'SecurityModeRead'}
WRITES = {'WriteProperty', 'LoadEvent', 'MemoryWrite', 'UserMemoryWrite'}
MEMORY_ECHO = {apci.MemoryWrite: apci.MemoryResponse, apci.UserMemoryWrite: apci.UserMemoryResponse}


@dataclass(frozen=True)
class RealSystemBExecution(PartialSource, SystemBExecution):
    native_profile_kind = 'system_b_native'
    serial_number: str = ''
    approved_archive_sha256: str = ''
    approve_full_download: bool = False
    approve_basic_restart: bool = False
    download_mode: str = 'full'  # partial modes build the offline partial candidate (PartialSource)
    approved_download_mode: str = ''  # concrete approval of exactly this partial mode

    @property
    def identity_bytes(self):
        """Mask and program of the product. The live device must report exactly these."""
        return self.expected_identity()

    def approved(self):
        """The approval binds the download scope: a full download, or exactly the selected partial mode."""
        if self.approve_basic_restart is not True:
            return False
        if self.download_mode == 'full':
            return self.approve_full_download is True and not self.approved_download_mode
        return self.approve_full_download is False and self.approved_download_mode == self.download_mode

    def validate(self, image, adapter, contract):
        require(type(adapter) is RealSystemBAdapter and adapter.context is self,
                needs_own_adapter())
        require(self.approved(), t("The concrete approval for this download scope and the final restart is missing."))
        require(hashlib.sha256(self.archive).hexdigest() == self.approved_archive_sha256, archive_changed())
        require(image == self.candidate() and contract == self.contract(), image_deviates())
        self.validate_scope(image)
        adapter.validated = True
        return self.identity_bytes

    def validate_scope(self, image):
        validate_job_scope(self.source()[0], image, self.parameters, self.serial_number)


class RealSystemBAdapter:
    free_authorize = True  # the workflow asks for the free-key level once per connection (A4, 1.1.7)

    def __init__(self, xknx, context, *, gateway, journal, allow_mutations=False, capacity=APDUCapacity(16, 16)):
        self.xknx, self.context, self.gateway, self.journal = xknx, context, gateway, journal
        self.connection = self.manager_context = None
        self.failed = self.closed = self.validated = self.restarted = False
        self.allow_mutations = allow_mutations
        self.capacity = capacity
        self.contract = context.contract()
        image = context.candidate()
        self.snapshot = image['source_snapshot']
        plan = image['bound_load_plan']
        if self.contract.get('mcb_crc_owner') == 'device_on_loaded':
            plan, _ = prepare_mcb_plan(plan, self.contract)  # the same preparation the workflow applies
        self._derive_plan(plan['operations'])
        self.forget_session()
        self.epoch = xknx.connection_manager.connected_since
        self.local_address = str(xknx.current_address)
        # Intent log: written before each transmission. The outcome (verified, written) lives in the job report.
        self.audit = {'address': image['address'], 'serial_number': context.serial_number,
            'archive_sha256': context.approved_archive_sha256, 'gateway': gateway, 'local_address': self.local_address,
            'mutations': [], 'restart_attempted': False, 'restart_dispatched': False, 'state_uncertain': False}
        self.save()

    def _derive_plan(self, operations):
        """Everything this adapter may ever write comes from these operations."""
        self.events, self.property_ops, self.memory_ops, sizes = set(), [], [], {}
        for op in operations:
            attrs = op.get('prepared_attributes', op['attributes'])
            name = op['operation']
            if 'load_event' in op:
                self.events.add((int(op['attributes']['LsmIdx']), bytes.fromhex(op['load_event']['data_hex'])))
            if name == 'LdCtrlRelSegment':
                sizes[int(attrs['LsmIdx'])] = int(attrs['Size'])
            elif name == 'LdCtrlWriteProp':
                self.property_ops.append(op)
            elif name == 'LdCtrlWriteRelMem':
                self.memory_ops.append((op, sizes[int(attrs['ObjIdx'])]))
            elif name == 'LdCtrlWriteMem':
                self.memory_ops.append((op, None))

    def forget_session(self):
        """Nothing observed on one connection is valid on the next."""
        self.io_count, self.io_list, self.mapping, self.io_list_matches = None, {}, {}, False
        self.bases, self.last_read, self.memory_verify_mode, self.scanned = {}, {}, False, {}

    def save(self):
        self.journal(copy.deepcopy(self.audit))

    def bind(self):
        require(not self.closed, 'Adapter closed')
        require(self.validated, 'The complete real execution scope has not been validated')
        require(self.epoch is not None and self.xknx.connection_manager.connected_since == self.epoch
                and str(self.xknx.current_address) == self.local_address, 'Tunnel session changed')
        require(self.context.approved(), t("The approval for this download scope is missing."))

    async def disconnect(self):
        context, self.manager_context = self.manager_context, None
        self.connection = None
        if context is not None:
            await context.__aexit__(None, None, None)

    async def read(self, payload):
        # A memory write has no response type of its own. With Verify Mode on, the first telegram of the device is its
        # echo.
        expected = MEMORY_ECHO.get(type(payload), getattr(payload, 'RESPONSE_TYPE', None))
        response = await self.connection.request(payload)
        require(str(response.source_address) == self.audit['address'], 'Response source mismatch')
        require(expected is not None and type(response.payload) is expected, 'Unexpected response service')
        return response.payload

    async def identity(self):
        """Mask, serial number and program of the live device must equal the reading and the product."""
        identity = self.context.identity_bytes
        descriptor = await self.read(apci.DeviceDescriptorRead(descriptor=0))
        require(descriptor.descriptor == 0 and descriptor.value == int.from_bytes(identity[:2], 'big'), 'Mask mismatch')
        serial = await self.read(apci.PropertyValueRead(object_index=0, property_id=11, start_index=1, count=1))
        require((serial.object_index, serial.property_id, serial.start_index, serial.count) == (0, 11, 1, 1)
                and serial.data.hex() == self.context.serial_number, 'Device serial identity mismatch')
        app_object = self.snapshot.get('application_object')
        require(type(app_object) is int, 'The reading does not name the application object')
        program = await self.read(
            apci.PropertyValueRead(object_index=app_object, property_id=13, start_index=1, count=1)
        )
        require(
            (program.object_index, program.property_id, program.start_index, program.count) == (app_object, 13, 1, 1)
            and program.data == identity[2:],
            'Program identity mismatch',
        )
        return identity

    def observe(self, request, data):
        """Learn from reads only what the authorization needs: IO list, segment bases, device control."""
        key = request['object_index'], request['property_id']
        self.last_read[key + (request['start_index'],)] = data
        if key == IO_LIST:
            self._observe_io_list(request, data)
        elif key[1] == 7 and (request['start_index'], request['count']) == (1, 1):
            self.bases[key[0]] = data

    def _observe_object_type(self, index, reply):
        """A5 Step 3 (1.1.11): a reading taken through the PID 1 scan needs the same scan in this session, from
        object 0 to the first refusal. Only then do the profile references map to runtime indexes."""
        if self.snapshot.get('io_list_source') != SCANNED:
            return
        if reply.count == 0:
            expected = self.snapshot['io_list']
            if index != len(expected) or [self.scanned.get(i) for i in range(len(expected))] != expected:
                raise ValueError(object_list_changed())
            self.mapping, self.io_list_matches = runtime_mapping(expected, self.contract), True
        else:
            self.scanned[index] = int.from_bytes(reply.data, 'big')

    def _observe_io_list(self, request, data):
        if self.snapshot.get('io_list_source') == SCANNED:
            raise ValueError(object_list_changed())  # the device had no PID_IO_LIST when it was read
        if request['start_index'] == 0:
            count = int.from_bytes(data, 'big')
            if count != self.io_count:  # another object count: the list read so far no longer holds
                self.io_count, self.io_list, self.mapping, self.io_list_matches = count, {}, {}, False
        else:
            for i in range(request['count']):
                self.io_list[request['start_index'] + i] = int.from_bytes(data[2 * i:2 * i + 2], 'big')
        if self.io_count and set(self.io_list) == set(range(1, self.io_count + 1)):
            kinds = [self.io_list[i] for i in range(1, self.io_count + 1)]
            # The reading was read at the runtime indexes of its own IO list: only the same list keeps them valid
            if self.snapshot.get('io_list') is None:
                raise ValueError(outdated_reading())
            if kinds != self.snapshot['io_list']:
                raise ValueError(object_list_changed())
            self.mapping = runtime_mapping(kinds, self.contract)
            self.io_list_matches = True

    def record(self, entry):
        require(self.io_list_matches, object_list_unchecked())
        self.audit['mutations'].append(entry)
        self.audit['state_uncertain'] = True
        self.save()  # Durable intent precedes physical transmission.

    def authorize_load_event(self, request):
        allowed = {(self.mapping[ref], data) for ref, data in self.events if ref in self.mapping}
        require(
            (request.get('property_id'), request.get('start_index'), request.get('count')) == (5, 1, 1)
            and (request.get('object_index'), request.get('data')) in allowed,
            'Unapproved property load-control event',
        )
        self.bases.pop(request['object_index'], None)  # a load event may move the segment: read PID 7 again
        self.record({'service': 'LoadEvent', 'object_index': request['object_index'], 'property_id': 5,
                     'count': 1, 'data_hex': request['data'].hex()})

    def authorize_property_write(self, request):
        key = request['object_index'], request['property_id']
        if key == DEVICE_CONTROL:
            return self._authorize_device_control(request)
        for op in self.property_ops:
            planned = op['property_request']
            if self.mapping.get(planned['object_index']) == key[0] and planned['property_id'] == key[1] \
                    and self._inside_property_op(op, request):
                return self.record(
                    {
                        'service': 'WriteProperty',
                        'object_index': key[0],
                        'property_id': key[1],
                        'start_index': request['start_index'],
                        'count': request['count'],
                        'data_hex': request['data'].hex(),
                    }
                )
        raise ValueError(t("The property write lies outside the plan."))

    @staticmethod
    def _inside_property_op(op, request):
        """The request lies inside the planned elements and equals the planned bytes under the planned write mask."""
        planned = op['property_request']
        raw = data_bytes(op)
        width = len(raw) // planned['count']
        mask = write_mask(op, len(raw))
        first = request['start_index'] - planned['start_index']
        if first < 0 or request['start_index'] + request['count'] > planned['start_index'] + planned['count'] \
                or len(request['data']) != request['count'] * width:
            return False
        o = first * width
        return all(
            (a ^ b) & m == 0
            for a, b, m in zip(request['data'], raw[o : o + len(request['data'])], mask[o : o + len(request['data'])])
        )

    def _authorize_device_control(self, request):
        """One read-modify-write of Device Control that changes only the memory verify mode bit."""
        last = self.last_read.pop(DEVICE_CONTROL + (1,), None)  # one fresh read per write
        require(
            last is not None
            and len(last) == 1
            and (request['start_index'], request['count'], len(request['data'])) == (1, 1, 1),
            'Device Control may only be written after a fresh read',
        )
        require(
            request['data'][0] ^ last[0] == VERIFY_MODE_BIT,
            'Only the memory verify mode bit of Device Control may change',
        )
        self.memory_verify_mode = bool(request['data'][0] & VERIFY_MODE_BIT)
        self.record({'service': 'WriteProperty', 'object_index': 0, 'property_id': 14, 'count': 1,
                     'data_hex': request['data'].hex()})

    def _planned_memory(self):
        for op, size in self.memory_ops:
            if size is None:
                yield from memory_control_requests(op, capacity=self.capacity)
                continue
            base = self.bases.get(self.mapping.get(int(op.get('prepared_attributes', op['attributes'])['ObjIdx'])))
            if base is not None:  # no observed base, no write
                yield from plan_relative_transfer(op, base, allocated_size=size, capacity=self.capacity)

    def authorize_memory(self, request):
        require(request['count'] == len(request['data']), 'Write count mismatch')
        for planned in self._planned_memory():
            raw = bytes.fromhex(planned['data_hex'])
            mask = bytes.fromhex(planned.get('write_mask_hex', 'ff' * len(raw)))
            o = request['address'] - planned['address']
            if (
                planned['service'] == request['service']
                and 0 <= o
                and o + request['count'] <= len(raw)
                and all(
                    (a ^ b) & m == 0
                    for a, b, m in zip(request['data'], raw[o : o + request['count']], mask[o : o + request['count']])
                )
            ):
                return self.record({'service': request['service'], 'address': request['address'],
                                    'count': request['count'], 'data_hex': request['data'].hex()})
        raise ValueError(t("The memory bytes lie outside the planned image regions."))

    def authorize(self, request):
        require(self.allow_mutations is True, 'Read-only real preflight forbids mutations')
        service = request['service']
        if service == 'LoadEvent':
            self.authorize_load_event(request)
        elif service == 'WriteProperty':
            self.authorize_property_write(request)
        else:
            self.authorize_memory(request)

    async def restart(self, request):
        require(self.allow_mutations is True, 'Read-only real preflight forbids restart')
        require(not self.restarted, 'Restart is single-use')
        self.restarted = True
        self.audit.update(restart_attempted=True, state_uncertain=True)
        self.save()
        # Only the basic restart. No answer is awaited and nothing is repeated after an ambiguous ACK.
        await self.connection.send_data(apci.Restart(), wait_for_ack=False)
        self.audit['restart_dispatched'] = True
        self.save()
        self.forget_session()
        await self.disconnect()
        return {**request, 'data': b''}

    async def exchange(self, request):
        service = request['service']
        try:
            if service == 'Disconnect':
                self.forget_session()
                await self.disconnect()
                return {**request, 'data': b''}
            self.bind()
            require(not self.failed, 'Failed download cannot continue')
            if service == 'Connect':
                require(self.connection is None, 'Connection already open')
                self.forget_session()
                if self.restarted:
                    await asyncio.sleep(1)
                self.manager_context = self.xknx.management.connection(IndividualAddress(self.audit['address']))
                self.connection = await self.manager_context.__aenter__()
                return {**request, 'data': b''}
            require(self.connection is not None, 'No management connection')
            if service == 'Identity':
                return {**request, 'data': await self.identity()}
            if service == 'Authorize':
                # Only the public free key: the request carries no key, so no other key can be sent.
                reply = await self.read(apci.AuthorizeRequest(key=FREE_ACCESS_KEY))
                return {**request, 'data': bytes([reply.level])}
            if service == 'Restart':
                return await self.restart(request)
            require(service in READS | WRITES, 'Unsupported real service; resets and address writes are not authorized')
            raw = wire.encode_request(request, limit=16)
            payload = apci.APCI.from_knx(raw)
            require(bytes(payload.to_knx()) == raw, 'XKNX/KNXplain request codec disagreement')
            if service in WRITES:
                self.authorize(request)
            if service in wire.MEMORY_WRITES and not self.memory_verify_mode:
                await self.connection.send_data(payload)
                packet = None
            else:
                reply = await self.read(payload)
                if service == 'ReadProperty':
                    self.observe(request, reply.data)
                elif service == 'ObjectType':
                    self._observe_object_type(request['object_index'], reply)
                packet = bytes(reply.to_knx())
            return {**request, 'data': b'', '_apdu': {'request_hex': raw.hex(),
                    'response_hex': packet.hex() if packet is not None else None}}
        except BaseException:
            self.failed = True
            raise

    def close(self):
        self.closed = True
