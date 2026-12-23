"""Explicitly approved System 7 (mask 0705, ETS profile BimM112) full-download boundary over an existing XKNX tunnel.

Uses the shared compiler/workflow and explicit PropertyMappedLsms selection.
Only PID5 controls and approved image bytes are writable; no address service,
Master Reset, Verify Mode, discovery broadcast or write replay.
"""
import asyncio
import copy
from dataclasses import dataclass
from functools import cached_property
import hashlib

from xknx.telegram import IndividualAddress, apci

from knxplain.configuration.captured_regions import memory_regions
from knxplain.configuration.decoding import FREE_ACCESS_KEY
from knxplain.transport import apdu as wire
from knxplain.simulation.system7 import System7Execution
from knxplain.products.application import _child
from knxplain.downloads.engine import require
from knxplain.i18n import t
from knxplain.programming.adapter.system_b import (
    archive_changed,
    image_deviates,
    needs_own_adapter,
    object_list_changed,
)
from knxplain.programming.scope import validate_job_scope
from knxplain.transport.apdu import PropertyDescriptionProblem

STANDARD_FRAME_LENGTH = 15  # length field of PID 56: one octet less than the APDU with its first APCI octet


@dataclass(frozen=True)
class RealSystem7Execution(System7Execution):
    memory_mapped = False
    serial_number: str = ''
    approved_archive_sha256: str = ''
    approve_full_download: bool = False
    approve_basic_restart: bool = False

    @property
    def identity_bytes(self):
        """Mask and program of the reading the image is built from. The live device must report exactly these."""
        snapshot = self.source()[1]['source_snapshot']
        program = snapshot['program']
        return (int(snapshot['mask'], 16).to_bytes(2, 'big') + program['manufacturer'].to_bytes(2, 'big')
                + program['number'].to_bytes(2, 'big') + bytes([program['version']]))

    def contract(self):
        app, _ = self.source()
        configs = [n for n in app.mask_definition if n.tag.rsplit('}', 1)[-1] == 'HawkConfigurationData'
                   and n.get('LegacyVersion') is None]
        flags = [n for n in _child(configs[0], 'Features') if n.get('Name') == 'PropertyMappedLsms']
        require(len(flags) == 1 and flags[0].get('Value') == '1', 'Property-mapped LSM profile required')
        result = super().contract()
        # MV-0705 advertises VerifyMode=1. This executor has no PID14 write/echo
        # implementation; retain readback verification rather than infer permission.
        result['supports_memory_verify_mode'] = False
        return result

    def validate(self, image, adapter, contract):
        require(type(adapter) is RealSystem7Adapter and adapter.context is self,
                needs_own_adapter())
        require(self.approve_full_download is True and self.approve_basic_restart is True,
                t("The concrete approval for the full download and the final restart is missing."))
        require(hashlib.sha256(self.archive).hexdigest() == self.approved_archive_sha256, archive_changed())
        require(image == self.candidate() and contract == self.contract(), image_deviates())
        self.validate_scope(image)
        adapter.validated = True
        return self.identity_bytes

    def validate_scope(self, image):
        validate_job_scope(self.source()[0], image, self.parameters, self.serial_number)

    @cached_property
    def object_table_ids(self):
        """Code segments the mask file names as ComObjectTable; the memory formats keep the object table there.

        Cached because `source()` parses the product archive on every call."""
        static = _child(self.source()[0].program, 'Static')
        return {e.get('CodeSegment') for e in static if e.tag.rsplit('}', 1)[-1] == 'ComObjectTable'}

    def snapshot_regions(self, source, expected):
        """The memory regions of the job; the object table segment is compared by `check_group_objects`."""
        ids = self.object_table_ids
        return memory_regions(source, self.SNAPSHOT_KINDS, lambda segment: segment.get('id') in ids)

    def check_group_objects(self, snapshot, expected):
        """A changed object table (flags) must read back as the expected one, not as the old reading."""
        ids = self.object_table_ids

        def table(source):
            return sorted((s['address'], s['size'], s['data_hex']) for s in source['segments'] if s.get('id') in ids)
        if table(snapshot) != table(expected):
            raise ValueError(t("The group object table changed."))

    async def discover_objects(self, engine):
        """0705 System7 profile refs: positively check each actual object type.

        No synthesized IO_LIST response. All indexes come from the verified
        native profile and are checked at those exact indexes before writes.
        """
        mapping, seen = {}, {}
        for ref, kind in sorted(engine.contract['types'].items()):
            raw = await engine.call('ObjectType', object_index=ref)
            require(raw == kind.to_bytes(2, 'big'), 'System7 profile index/object type mismatch')
            mapping[ref], seen[ref] = ref, raw
        # The reading was read where it checked these object types (object_type procedure, also manufacturer
        # objects beyond the profile): the device must still report them, else nothing is written
        for ref, kind in self.source()[1]['source_snapshot'].get('object_types', []):
            raw = seen[ref] if ref in seen else await engine.call('ObjectType', object_index=ref)
            require(raw == kind.to_bytes(2, 'big'), object_list_changed())
        return mapping

    async def target_capacity(self, engine):
        """PID_MAX_APDU_LENGTH of object 0. A device that describes it as absent (Gira 2160 00, 1.1.4) gets the
        standard frame, as ETS does: length field 15 (16 octets with APCI) carries the ten-byte load control."""
        try:
            desc = await engine.describe(0, 56)
        except PropertyDescriptionProblem:
            engine.report['target_max_apdu_source'] = 'standard_frame_without_pid56'
            return STANDARD_FRAME_LENGTH
        require(desc.pdt == 4 and desc.width == 2, 'Unsupported PID_MAX_APDU_LENGTH description')
        engine.report['target_max_apdu_source'] = 'pid56'
        return int.from_bytes(await engine.prop(0, 56), 'big')

    async def prepare_online(self, engine):
        capacity = await self.target_capacity(engine)
        require(STANDARD_FRAME_LENGTH <= capacity <= 254,
                'Positive target capacity for the sixteen-byte control request required')
        engine.report['target_max_apdu_length'] = capacity
        await super().prepare_online(engine)
        _, image = self.source()
        snapshot = image['source_snapshot']
        records = snapshot['segments'] + snapshot.get('table_segments', [])
        for segment in records:
            raw = bytes.fromhex(segment['data_hex'])
            for offset in range(0, len(raw), 11):
                data = raw[offset:offset + 11]
                await engine.call('MemoryRead', data, address=segment['address'] + offset, count=len(data))
        engine.report['fresh_baseline_verified_before_mutation'] = True


class RealSystem7Adapter:
    free_authorize = True  # the workflow asks for the free-key level once per connection (Gira 1.1.4: write level 2)

    def __init__(self, xknx, context, *, gateway, journal, allow_mutations=False):
        self.xknx, self.context, self.gateway, self.journal = xknx, context, gateway, journal
        self.connection = None
        self.manager_context = None
        self.failed = False
        self.closed = False
        self.validated = False
        self.allow_mutations = allow_mutations
        self.restarted = False
        self.observed_types = {}
        self.epoch = xknx.connection_manager.connected_since
        self.local_address = str(xknx.current_address)
        self.desired = {}
        self.controls = set()
        self.types = context.contract()['types']
        image = context.candidate()
        for transfer in image['bound_load_plan']['absolute_transfers']:
            for i, value in enumerate(bytes.fromhex(transfer['data_hex'])):
                self.desired[transfer['address'] + i] = value
        for op in image['bound_load_plan']['operations']:
            event = op.get('prepared_load_event', op.get('load_event'))
            if event:
                self.controls.add((int(op['attributes']['LsmIdx']), bytes.fromhex(event['data_hex'])))
        # Intent log: written before each transmission. The outcome (verified, written) lives in the job report.
        self.audit = {
            'address': image['address'],
            'serial_number': context.serial_number,
            'archive_sha256': context.approved_archive_sha256,
            'gateway': gateway,
            'local_address': self.local_address,
            'mutations': [],
            'restart_attempted': False,
            'restart_dispatched': False,
            'state_uncertain': False,
        }
        self.save()

    def save(self):
        self.journal(copy.deepcopy(self.audit))

    def bind(self):
        require(not self.closed, 'Adapter closed')
        require(self.validated, 'The complete real execution scope has not been validated')
        require(self.epoch is not None and self.xknx.connection_manager.connected_since == self.epoch
                and str(self.xknx.current_address) == self.local_address, 'Tunnel session changed')
        require(self.context.approve_full_download and self.context.approve_basic_restart,
                'Full download authorization missing')

    async def disconnect(self):
        self.observed_types.clear()
        context, self.manager_context = self.manager_context, None
        self.connection = None
        if context is not None:
            await context.__aexit__(None, None, None)

    async def read(self, payload):
        response = await self.connection.request(payload)
        require(str(response.source_address) == self.audit['address'], 'Response source mismatch')
        require(type(response.payload) is payload.RESPONSE_TYPE, 'Unexpected response service')
        return response.payload

    async def identity(self):
        descriptor = await self.read(apci.DeviceDescriptorRead(descriptor=0))
        identity = self.context.identity_bytes
        require(descriptor.descriptor == 0 and descriptor.value == int.from_bytes(identity[:2], 'big'), 'Mask mismatch')
        serial = await self.read(apci.PropertyValueRead(object_index=0, property_id=11, start_index=1, count=1))
        require((serial.object_index, serial.property_id, serial.start_index, serial.count) == (0, 11, 1, 1)
                and serial.data.hex() == self.context.serial_number, 'Device serial identity mismatch')
        snapshot = self.context.source()[1]['source_snapshot']
        app_object = snapshot.get('application_object')
        require(type(app_object) is int and self.types.get(app_object) == 3,
                'The reading must name the profile application object')
        program = await self.read(
            apci.PropertyValueRead(object_index=app_object, property_id=13, start_index=1, count=1)
        )
        require(
            (program.object_index, program.property_id, program.start_index, program.count) == (app_object, 13, 1, 1)
            and program.data == identity[2:],
            'Program identity mismatch',
        )
        return identity

    def authorize_memory(self, request):
        require(self.allow_mutations is True, 'Read-only real preflight forbids mutations')
        address, data = request['address'], request['data']
        require(request['count'] == len(data), 'Write count mismatch')
        require(address != 260, 'This profile forbids memory-mapped load-control writes')
        require(data and all(self.desired.get(address + i) == value for i, value in enumerate(data)),
                'Memory bytes outside approved full image')
        self.audit['mutations'].append({'service': 'MemoryWrite', 'address': address,
                                       'count': len(data), 'data_hex': data.hex()})
        self.audit['state_uncertain'] = True
        self.save()  # Durable intent precedes physical transmission.

    def authorize_control(self, request):
        require(self.allow_mutations is True, 'Read-only real preflight forbids mutations')
        obj = request.get('object_index')
        require(obj in self.observed_types, 'Load control requires an observed object type on this connection')
        require((request.get('property_id'), request.get('start_index'), request.get('count')) == (5, 1, 1)
                and type(request.get('data')) is bytes and len(request['data']) == 10
                and (request.get('object_index'), request.get('data')) in self.controls,
                'Unapproved property load-control event')
        self.audit['mutations'].append({'service': 'LoadEvent', 'object_index': request['object_index'],
            'property_id': 5, 'count': 1, 'data_hex': request['data'].hex()})
        self.audit['state_uncertain'] = True
        self.save()

    async def exchange(self, request):
        service = request['service']
        try:
            if service == 'Disconnect':
                await self.disconnect()
                return {**request, 'data': b''}
            self.bind()
            require(not self.failed, 'Failed download cannot continue')
            if service == 'Connect':
                require(self.connection is None, 'Connection already open')
                self.observed_types.clear()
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
                require(self.allow_mutations is True, 'Read-only real preflight forbids restart')
                require(not self.restarted, 'Restart is single-use')
                self.restarted = True
                self.audit.update(restart_attempted=True, state_uncertain=True)
                self.save()
                # No application response and no replay after an ambiguous ACK.
                await self.connection.send_data(apci.Restart(), wait_for_ack=False)
                self.audit['restart_dispatched'] = True
                self.save()  # Distinguish a durable intent from successful local dispatch.
                await self.disconnect()
                return {**request, 'data': b''}
            require(
                service != 'SecurityModeRead',
                t(
                    "KNX Data Secure: the security state of a Secure-capable device cannot be checked in the System 7 "
                    "path. Nothing is written."
                ),
            )
            require(service in {'ObjectType', 'Description', 'ReadProperty', 'MemoryRead', 'MemoryWrite', 'LoadEvent'},
                    'Unsupported real service; address/property writes are not authorized')
            raw = wire.encode_request(request, limit=16)
            payload = apci.APCI.from_knx(raw)
            require(bytes(payload.to_knx()) == raw, 'XKNX/KNXplain request codec disagreement')
            if service == 'MemoryWrite':
                self.authorize_memory(request)
                await self.connection.send_data(payload)
                packet = None
            else:
                if service == 'LoadEvent':
                    self.authorize_control(request)
                reply = await self.read(payload)
                if service == 'ObjectType':
                    obj = request['object_index']
                    expected = self.types.get(obj)
                    require((reply.object_index, reply.property_id, reply.start_index, reply.count) == (obj, 1, 1, 1)
                            and expected is not None and reply.data == expected.to_bytes(2, 'big'),
                            'Profile index/object type mismatch')
                    self.observed_types[obj] = expected
                packet = bytes(reply.to_knx())
            return {**request, 'data': b'', '_apdu': {'request_hex': raw.hex(),
                    'response_hex': packet.hex() if packet is not None else None}}
        except BaseException:
            self.failed = True
            raise

    def close(self):
        self.closed = True
