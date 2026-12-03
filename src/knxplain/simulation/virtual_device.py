"""Bounded virtual product and persistent device, with no network transport.

All addresses, values, rights, allocations and synchronous load transitions
below are MODEL ASSUMPTIONS. No manufacturer defaults or hardware claims.
The device accepts only management bytes, never a candidate or compiler values.
"""
from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
import asyncio
import copy
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import uuid
from xml.etree import ElementTree as E
import zipfile

from xknx.telegram import apci

from knxplain.products.application import Application
from knxplain.transport import apdu as wire
from knxplain.downloads.engine import DownloadWorkflow, SimulationError, require
from knxplain.downloads.runtime import PropertyDescription
from knxplain.i18n import t

ADDRESS = '15.15.250'
DEVICE_ID = 'd88bf128f9a74b5fba27896b23152326'
DEVICE_PROFILE_NAME = 'knxplain_virtual_' + DEVICE_ID
VIRTUAL_DEVICE = {'device_id': DEVICE_ID, 'profile_name': DEVICE_PROFILE_NAME, 'individual_address': ADDRESS}
APPLICATION = 'M-FFFA_A-0001-01-VIRTUAL'
SEGMENT = APPLICATION + '_RS-1'
IDENTITY = bytes.fromhex('07b0fffa000101')
INITIAL = bytes.fromhex('a5fffedeadbeef0123456789')
BASE = 0x2000
REGIONS = {
    4: (BASE, INITIAL),
    1: (0x3000, bytes.fromhex('00010901cafe')),
    2: (0x3100, bytes.fromhex('000100010001aabbccdd')),  # address 1 -> group object 1 (numbers start at 1)
    3: (0x3200, bytes.fromhex('00010080')),
}
PARAMETERS = {name: APPLICATION + '_P-' + name + '_R-1' for name in ('switch', 'mode', 'delay')}
ASSUMPTIONS = [
    'Synthetic identity, allocation at 0x2000 and explicit model rights; no hardware profile.',
    'Load events complete synchronously; Restart is local model completion only.',
    'Twelve persistent parameter bytes plus three bounded table allocations (6/10/4 bytes).',
    'Table properties expose count-prefixed persistent memory; only allocated memory is writable.',
    'No PID27/CRC device contract is inferred from this model.',
    'Offline model checksum covers every allocation byte, including count headers and opaque tail.',
]


def model_crc16(raw):
    """Independent bitwise model oracle for the builder's binascii checksum.

    Poly 0x1021, init 0xffff, no reflection, xorout zero; not a hardware MCB rule.
    """
    crc = 0xffff
    for value in raw:
        crc ^= value << 8
        for _ in range(8):
            crc = ((crc << 1) ^ (0x1021 if crc & 0x8000 else 0)) & 0xffff
    return crc


def product_bytes():
    """Deterministic virtual fixture; metadata only, contains no device answers."""
    root = E.Element('KNX', SimulationOnly='true')
    app = E.SubElement(root, 'ApplicationProgram', Id=APPLICATION, Name='KNXplain virtual fixture',
                       ApplicationNumber='1', ApplicationVersion='1', MaskVersion='MV-07B0',
                       LoadProcedureStyle='ProductProcedure')
    static = E.SubElement(app, 'Static')
    code = E.SubElement(static, 'Code')
    E.SubElement(code, 'RelativeSegment', Id=SEGMENT, LoadStateMachine='4', Offset='0', Size='12')
    for obj in (1, 2, 3):
        E.SubElement(code, 'RelativeSegment', Id=f'{APPLICATION}_RS-table-{obj}',
                     LoadStateMachine=str(obj), Offset='0', Size=str(len(REGIONS[obj][1])))
    types = E.SubElement(static, 'ParameterTypes')
    for name, bits, values in [('switch', '1', (0, 1)), ('mode', '2', (0, 1, 2))]:
        node = E.SubElement(
            E.SubElement(types, 'ParameterType', Id=name), 'TypeRestriction', Base='Value', SizeInBit=bits
        )
        for value in values:
            E.SubElement(node, 'Enumeration', Value=str(value), Text=str(value))
    E.SubElement(E.SubElement(types, 'ParameterType', Id='delay'), 'TypeNumber',
                 Type='signedInt', SizeInBit='16', minInclusive='-2', maxInclusive='100')
    params, refs = E.SubElement(static, 'Parameters'), E.SubElement(static, 'ParameterRefs')
    dynamic = E.SubElement(app, 'Dynamic')
    channel = E.SubElement(dynamic, 'Channel', Text='Virtual configuration')
    for name, offset, bit in [('switch', '0', '0'), ('mode', '0', '1'), ('delay', '1', '0')]:
        node = E.SubElement(params, 'Parameter', Id=name, Name=name, Text=name, ParameterType=name, Value='0')
        E.SubElement(node, 'Memory', CodeSegment=SEGMENT, Offset=offset, BitOffset=bit)
        E.SubElement(refs, 'ParameterRef', Id=PARAMETERS[name], RefId=name)
        E.SubElement(channel, 'ParameterRefRef', RefId=PARAMETERS[name])
    objects = E.SubElement(static, 'ComObjectTable')
    E.SubElement(objects, 'ComObject', Id='O1', Number='1', Text='Virtual link object',
                 CommunicationFlag='Enabled', WriteFlag='Enabled')
    refs = E.SubElement(static, 'ComObjectRefs')
    E.SubElement(refs, 'ComObjectRef', Id=APPLICATION + '_O-1', RefId='O1')
    E.SubElement(channel, 'ComObjectRefRef', RefId=APPLICATION + '_O-1')
    procedure = E.SubElement(E.SubElement(static, 'LoadProcedures'), 'LoadProcedure')
    E.SubElement(procedure, 'LdCtrlConnect')
    for obj in (4, 1, 2, 3):
        size = str(len(REGIONS[obj][1]))
        E.SubElement(procedure, 'LdCtrlUnload', LsmIdx=str(obj))
        E.SubElement(procedure, 'LdCtrlLoad', LsmIdx=str(obj))
        E.SubElement(procedure, 'LdCtrlRelSegment', LsmIdx=str(obj), Size=size, Mode='0', Fill='0')
        E.SubElement(procedure, 'LdCtrlWriteRelMem', ObjIdx=str(obj), Offset='0', Size=size)
        E.SubElement(procedure, 'LdCtrlLoadCompleted', LsmIdx=str(obj))
    E.SubElement(procedure, 'LdCtrlRestart')
    master = E.Element('KNX', SimulationOnly='true')
    mask = E.SubElement(master, 'MaskVersion', Id='MV-07B0')
    config = E.SubElement(mask, 'HawkConfigurationData')
    resources = E.SubElement(config, 'Resources')
    for ref, name, flavour in [(1, 'GroupAddressTable', 'AddressTable_SystemB'),
                              (2, 'GroupAssociationTable', 'AssociationTable_SystemB'),
                              (3, 'GroupObjectTable', 'GroupObjectTable_SystemB')]:
        resource = E.SubElement(resources, 'Resource', Name=name, Access='remote')
        E.SubElement(
            resource,
            'Location',
            AddressSpace='RelativeMemory',
            InterfaceObjectRef=str(ref),
            PropertyID='7',
            StartAddress='0',
        )
        E.SubElement(resource, 'ResourceType', Flavour=flavour, Length='2')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, value in [(f'M-FFFA/{APPLICATION}.xml', root), ('knx_master.xml', master)]:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            archive.writestr(info, E.tostring(value))
    return buffer.getvalue()


def fixture_application():
    raw = product_bytes()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        app = Application.from_archive(archive, APPLICATION)
    return app, raw, hashlib.sha256(raw).hexdigest()


PROFILE = hashlib.sha256(product_bytes()).hexdigest()


class VirtualDevice:
    """One persistent device per explicit file; sessions are separately owned.

    Reopening reloads stored bytes rather than regenerating an initial fixture.
    Instances are intended for sequential offline work; concurrent users of the
    same file are rejected using an exclusive sidecar lease.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lease = self.path.with_suffix(self.path.suffix + '.session')
        self.owner = None
        self.calls = []
        self.session_count = 0
        self.control = 0
        self.state = self._load() if self.path.exists() else {
            'format': 'knxplain-virtual-device', 'version': 1,
            'simulation_only': True, 'profile_sha256': PROFILE,
            'address': ADDRESS, 'raw_hex': INITIAL.hex(), 'load_state': 1, 'allocated': True,
            'model_restarts': 0, 'revision': 0, 'epoch': uuid.uuid4().hex,
            'table_regions': self._initial_tables(),
        }
        if not self.path.exists():
            with self.path.open('x') as stream:
                stream.write(json.dumps(self.state, sort_keys=True) + '\n')

    def _load(self):
        state = json.loads(self.path.read_text())
        require(state.get('format') == 'knxplain-virtual-device' and state.get('version') == 1
                and state.get('simulation_only') is True and state.get('profile_sha256') == PROFILE
                and state.get('address') == ADDRESS, 'Invalid virtual device provenance')
        require(len(bytes.fromhex(state['raw_hex'])) == 12 and state['load_state'] in {0, 1, 2}
                and type(state['allocated']) is bool and type(state['revision']) is int
                and state['revision'] >= 0 and isinstance(state['epoch'], str)
                and len(state['epoch']) == 32, 'Invalid virtual device state')
        require(set(state['table_regions']) == {'1', '2', '3'}, 'Missing virtual table allocations')
        for obj in (1, 2, 3):
            region = state['table_regions'][str(obj)]
            raw = bytes.fromhex(region['raw_hex'])
            width = 4 if obj == 2 else 2
            require(len(raw) == len(REGIONS[obj][1]) and int.from_bytes(raw[:2], 'big') * width <= len(raw) - 2
                    and region['load_state'] in {0, 1, 2} and type(region['allocated']) is bool,
                    'Invalid virtual table allocation')
        return state

    @staticmethod
    def _initial_tables():
        return {str(obj): {'raw_hex': REGIONS[obj][1].hex(), 'load_state': 1, 'allocated': True}
                for obj in (1, 2, 3)}

    def region(self, obj):
        require(obj in REGIONS, 'Unknown virtual region')
        return self.state if obj == 4 else self.state['table_regions'][str(obj)]

    def _save(self):
        temporary = self.path.with_suffix(self.path.suffix + '.tmp')
        temporary.write_text(json.dumps(self.state, sort_keys=True) + '\n')
        temporary.replace(self.path)

    @property
    def raw(self):
        return bytes.fromhex(self.state['raw_hex'])

    def connect(self, owner):
        require(owner is not None, 'Virtual session owner required')
        require(self.owner is None, 'Virtual device already connected')
        with self.lease.open('x') as stream:
            stream.write('virtual session\n')
        try:
            self.state = self._load()
            self.owner = owner
            self.control = 0
            self.session_count += 1
        except BaseException:
            self.lease.unlink()
            raise

    def disconnect(self, owner):
        if self.owner is owner:
            self.owner = None
            self.control = 0
            self.lease.unlink()

    def reset(self):
        owner = object()
        self.connect(owner)
        try:
            self.state.update(raw_hex=INITIAL.hex(), load_state=1, allocated=True,
                              model_restarts=0, revision=0, epoch=uuid.uuid4().hex,
                              table_regions=self._initial_tables())
            self._save()
        finally:
            self.disconnect(owner)

    def knows(self, obj, pid):
        try:
            self.description(obj, pid)
        except SimulationError:
            return False
        return True

    def description(self, obj, pid):
        kinds = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3}
        require(obj in kinds, 'Unknown virtual object')
        descriptions = {(0, 71): (4, False, 5), (0, 14): (51, True, 1), (0, 56): (4, False, 1),
                        (1, 23): (4, False, 2), (2, 23): (20, False, 2),
                        (3, 23): (18, False, 1), (4, 13): (21, False, 1)}
        if pid == 1: pdt, writable, count = 4, False, 1
        elif pid == 5 and obj > 0: pdt, writable, count = 0, True, 1
        elif pid == 7 and obj > 0: pdt, writable, count = 9, False, 1
        else:
            require((obj, pid) in descriptions, 'Unknown virtual property')
            pdt, writable, count = descriptions[obj, pid]
        return PropertyDescription(obj, pid, 1, pdt, writable, count, 15, 15)

    def dispatch(self, r, owner):
        service = r['service']
        self.calls.append(copy.deepcopy(r))
        require(self.owner is not None and self.owner is owner, 'Inactive virtual session')
        if service == 'Identity': return IDENTITY
        if service == 'Restart':
            require(all(self.region(obj)['load_state'] == 1 for obj in REGIONS), 'Model completion before loaded')
            self.state['model_restarts'] += 1
            self._save()
            self.disconnect(owner)
            return b''
        if service == 'Description':
            d = self.description(r['object_index'], r['property_id'])
            return (
                bytes([d.object_index, d.property_id, 1, d.pdt | (128 if d.writable else 0)])
                + d.max_count.to_bytes(2, 'big')
                + b'\xff'
            )
        if service in {'ReadProperty', 'WriteProperty', 'LoadEvent'}:
            obj, pid, start, count = (r[k] for k in ('object_index', 'property_id', 'start_index', 'count'))
            desc = self.description(obj, pid)
            desc.authorize(start, count, write=service != 'ReadProperty')
            if service == 'LoadEvent':
                event = r['data']
                require(obj in REGIONS and len(event) == 10, 'Invalid virtual load event')
                region = self.region(obj)
                command = event[0]
                if command == 4:
                    region.update(load_state=0, allocated=False)
                elif command == 1:
                    require(region['load_state'] == 0, 'Virtual load requires unload')
                    region['load_state'] = 2
                elif command == 3:
                    require(region['load_state'] == 2 and event[:2] == b'\x03\x0b'
                            and int.from_bytes(event[2:6], 'big') == len(REGIONS[obj][1])
                            and event[6:] == bytes(4), 'Unsupported virtual allocation')
                    region['allocated'] = True
                elif command == 2:
                    require(region['load_state'] == 2 and region['allocated'], 'Incomplete virtual allocation')
                    region['load_state'] = 1
                else: raise ValueError(t("Unsupported virtual load command"))
                self._save()
                return bytes([region['load_state']])
            if service == 'WriteProperty':
                require((obj, pid, start, count) == (0, 14, 1, 1) and len(r['data']) == 1
                        and r['data'][0] in {0, 4}, 'Unsupported virtual property write')
                self.control = r['data'][0]
                return r['data']
            kinds = [0, 1, 2, 9, 3]
            if pid == 1: raw = kinds[obj].to_bytes(2, 'big')
            elif pid == 5: raw = bytes([self.region(obj)['load_state']])
            elif pid == 7: raw = (REGIONS[obj][0] if self.region(obj)['allocated'] else 0).to_bytes(4, 'big')
            elif pid == 13: raw = IDENTITY[2:]
            elif pid == 71: raw = b''.join(k.to_bytes(2, 'big') for k in kinds)
            elif pid == 14: raw = bytes([self.control])
            elif pid == 56: raw = b'\x00\x0f'
            elif pid == 23:
                contents = bytes.fromhex(self.region(obj)['raw_hex'])
                raw = contents[2:2 + int.from_bytes(contents[:2], 'big') * desc.width]
            else: raise ValueError(t("Unknown virtual property"))
            if start == 0:
                require(count == 1, 'Invalid count read')
                return (len(raw) // desc.width).to_bytes(2, 'big')
            data = raw[(start-1)*desc.width:(start-1+count)*desc.width]
            require(len(data) == desc.width * count, 'Virtual property exceeds active extent')
            return data
        if service in {'MemoryRead', 'MemoryWrite', 'UserMemoryRead', 'UserMemoryWrite'}:
            count = r['count']
            matches = [(obj, r['address'] - base) for obj, (base, raw) in REGIONS.items()
                       if base <= r['address'] and r['address'] + count <= base + len(raw)]
            require(len(matches) == 1 and count > 0, 'Virtual memory outside allocation')
            obj, start = matches[0]
            region = self.region(obj)
            require(region['allocated'], 'Virtual memory outside allocation')
            require(service.startswith('Memory'), 'Virtual fixture uses standard memory')
            if service.endswith('Write'):
                require(region['load_state'] == 2 and len(r['data']) == count, 'Virtual write outside loading')
                raw = bytearray.fromhex(region['raw_hex'])
                raw[start:start+count] = r['data']
                region['raw_hex'] = raw.hex()
                self.state['revision'] += 1
                self._save()
                return r['data'] if self.control & 4 else b''
            return bytes.fromhex(region['raw_hex'])[start:start+count]
        raise ValueError(t("Unknown virtual management service"))

    @asynccontextmanager
    async def connection(self, address):
        require(str(address) == ADDRESS, 'Virtual address mismatch')
        conn = VirtualReadConnection(self)
        self.connect(conn)
        try:
            yield conn
        finally:
            self.disconnect(conn)


class VirtualReadConnection:
    """xknx read payload bridge. No write, bus or gateway fallback."""

    def __init__(self, device):
        self.device = device

    async def request(self, payload, **kwargs):
        if type(payload) is apci.DeviceDescriptorRead:
            require(self.device.owner is self, 'Inactive virtual reader')
            response = SimpleNamespace(descriptor=0, value=0x07B0)
        elif type(payload) is apci.MemoryRead:
            data = self.device.dispatch(
                {'service': 'MemoryRead', 'address': payload.address, 'count': payload.count}, self
            )
            response = SimpleNamespace(address=payload.address, data=data)
        elif type(payload) is apci.PropertyDescriptionRead:
            raw = self.device.dispatch(
                {'service': 'Description', 'object_index': payload.object_index, 'property_id': payload.property_id},
                self,
            )
            response = SimpleNamespace(
                object_index=raw[0], property_id=raw[1], type_=raw[3], max_count=int.from_bytes(raw[4:6], 'big')
            )
        elif type(payload) is apci.PropertyValueRead and not self.device.knows(
            payload.object_index, payload.property_id
        ):
            # A real device answers an absent object/property with nr_of_elem 0 (negative response).
            require(self.device.owner is self, 'Inactive virtual reader')
            response = SimpleNamespace(data=b'', count=0)
        elif type(payload) is apci.PropertyValueRead:
            data = self.device.dispatch(
                {
                    'service': 'ReadProperty',
                    **{k: getattr(payload, k) for k in ('object_index', 'property_id', 'start_index', 'count')},
                },
                self,
            )
            response = SimpleNamespace(data=data, count=payload.count)
        else:
            raise ValueError(t("Only virtual read payloads supported"))
        return SimpleNamespace(payload=response)


@dataclass(frozen=True)
class VirtualFault:
    service: str
    kind: str
    occurrence: int = 1

    def __post_init__(self):
        require(self.service in wire.SUPPORTED | {'Connect', 'Disconnect', 'Identity', 'Restart'},
                'Unknown virtual fault service')
        require(self.kind in {'reject', 'timeout_after_apply', 'corrupt', 'wrong_target'},
                'Unknown virtual fault kind')
        require(self.kind != 'corrupt' or self.service not in wire.MEMORY_WRITES,
                'Unconfirmed virtual memory write has no response to corrupt')
        require(type(self.occurrence) is int and self.occurrence > 0, 'Invalid virtual fault occurrence')


def virtual_contract():
    return {'types': {1: 1, 2: 2, 3: 9, 4: 3}, 'lsms': [1, 2, 3, 4],
            'properties': {(obj, pid): {'pdt': pdt, 'width': width}
                           for obj in REGIONS for pid, pdt, width in [(1, 4, 2), (5, 0, 1), (7, 9, 4)]},
            'master_data_sha256': fixture_application()[0].master_data_sha256}


@dataclass(frozen=True)
class VirtualExecution:
    """Explicit capability for one captured virtual revision and exact product.

    It only admits the bound local model adapter. Legacy entry points cannot
    acquire this capability through a JSON flag or model-exception opt-in.
    """
    snapshot_sha256: str
    revision: int
    device_path: Path
    epoch: str
    profile_sha256: str = PROFILE
    mode: str = 'full'

    def validate(self, image, adapter, contract):
        from knxplain.configuration.image import digest, verify_image
        from knxplain.simulation.adapter.virtual_cemi import VirtualCemiAdapter
        from knxplain.simulation.adapter.virtual_download import VirtualDownloadAdapter
        require(type(adapter) in {VirtualDownloadAdapter, VirtualCemiAdapter} and type(adapter.device) is VirtualDevice,
                'Virtual execution requires the bound model adapter')
        require(self.profile_sha256 == PROFILE and image['version'] in {7, 8, 9, 10, 11}
                and image['address'] == ADDRESS and image['application'] == APPLICATION
                and image['product_sha256'] == PROFILE and contract == virtual_contract(),
                'Virtual profile fingerprint mismatch')
        snapshot = image['source_snapshot']
        require(
            snapshot.get('simulation_only') is True
            and snapshot.get('virtual_context')
            == {'profile_sha256': PROFILE, 'revision': self.revision, 'epoch': self.epoch}
            and digest(snapshot) == self.snapshot_sha256,
            'Virtual snapshot fingerprint mismatch',
        )
        device = adapter.device
        require(device.path.resolve() == self.device_path.resolve() and not device.lease.exists(),
                'Virtual device/session mismatch')
        current = device._load()
        require(current['revision'] == self.revision and current['epoch'] == self.epoch and current['load_state'] == 1
                and current['raw_hex'] == snapshot['segments'][0]['data_hex'], 'Stale virtual snapshot')
        require(all(current['table_regions'][str(obj)]['load_state'] == 1
                    and current['table_regions'][str(obj)]['allocated']
                    and current['table_regions'][str(obj)]['raw_hex'] == next(
                        s['data_hex'] for s in snapshot['segments'] if s['object_index'] == obj)
                    for obj in (1, 2, 3)), 'Stale virtual tables')
        app, _, _ = fixture_application()
        verify_image(app, image, address=ADDRESS, product_sha256=PROFILE)
        require(all(s['candidate_crc16_ccitt_false'] == f"{model_crc16(bytes.fromhex(s['data_hex'])):04x}"
                    for s in image['segments']), 'Virtual checksum oracle mismatch')
        require(set(image['parameters']) <= set(PARAMETERS.values()), 'Unsupported virtual parameters')
        require(self.mode in {'full','par','grp','par,grp'}, 'Unsupported virtual mode')
        require(self.mode != 'par' or not image.get('table_additions'), 'Parameter mode cannot change group tables')
        require(self.mode != 'grp' or not image['parameters'], 'Group mode cannot change parameters')
        adapter.expected_context = (self.epoch, self.revision)
        return IDENTITY


async def capture(device):
    from xknx.telegram import IndividualAddress
    from xknx.management.procedures import dmp_interface_object_read_r
    from knxplain.configuration.reader import read_configuration, ReadOnlyConnection

    async def metadata():
        result = {}
        async with device.connection(IndividualAddress(ADDRESS)) as connection:
            guarded = ReadOnlyConnection(connection)
            for obj in REGIONS:
                desc = (await guarded.request(apci.PropertyDescriptionRead(
                    object_index=obj, property_id=5, property_index=0))).payload
                require(desc.object_index == obj and desc.property_id == 5
                        and desc.type_ == 128 and desc.max_count == 1,
                        'Virtual load-control description/rights mismatch')
                state = await dmp_interface_object_read_r(guarded, obj, 5, 1, 1)
                reference = await dmp_interface_object_read_r(guarded, obj, 7, 1, 1)
                require(state == b'\x01' and reference == REGIONS[obj][0].to_bytes(4, 'big'),
                        'Virtual region state/reference mismatch')
                result[str(obj)] = {'load_state_hex': state.hex(), 'reference_hex': reference.hex(),
                                    'load_control_pdt': desc.type_ & 63, 'load_control_writable': True}
            return result, guarded.audit
    app, _, sha = fixture_application()
    before, before_audit = await metadata()
    captured_epoch, captured_revision = device.state['epoch'], device.state['revision']
    snapshot = await read_configuration(device, ADDRESS, app, sha)
    after, after_audit = await metadata()
    require(before == after and (captured_epoch, captured_revision) ==
            (device.state['epoch'], device.state['revision']), 'Unstable virtual capture')
    snapshot.update(simulation_only=True, virtual_context={
        'profile_sha256': PROFILE, 'revision': device.state['revision'], 'epoch': device.state['epoch']})
    snapshot['virtual_region_metadata'] = {'before': before, 'after': after,
                                           'before_audit': before_audit, 'after_audit': after_audit}
    snapshot['virtual_scope'] = {'description': 'Only the four declared synthetic nonvolatile allocations',
                                 'captured_bytes': sum(len(raw) for _, raw in REGIONS.values()),
                                 'region_objects': sorted(REGIONS),
                                 'hardware_backup_complete': False}
    return snapshot


def virtual_draft(device_path, readings):
    """Existing draft service, with an isolated synthetic project and product."""
    from knxplain.configuration.service import ConfigurationDraft
    from knxplain.projects.model import ProjectModel
    device_path = Path(device_path)
    assets = device_path.parent / (device_path.name + '.fixture')
    assets.mkdir(exist_ok=True)
    product = assets / 'virtual.knxprod'
    raw = product_bytes()
    if product.exists():
        require(product.read_bytes() == raw, 'Virtual product fixture changed')
    else:
        with product.open('xb') as stream:
            stream.write(raw)
    model = ProjectModel({'info': {'name': 'Virtual configuration fixture'},
        'locations': {}, 'group_ranges': {}, 'group_addresses': {}, 'communication_objects': {},
        'devices': {DEVICE_ID: {**VIRTUAL_DEVICE, 'name': 'Virtual device', 'application': APPLICATION,
            'hardware_name': 'Synthetic KNXplain model', 'communication_object_ids': []}}})
    return ConfigurationDraft(lambda: model, [assets],
                              device_path.parent / (device_path.name + '.draft.json'),
                              profiles_directory=readings)


@contextmanager
def virtual_operation(path):
    """Cross-process operation lease shared by CLI and virtual API."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lease = path.parent / (path.name + '.operation')
    with lease.open('x') as stream:
        stream.write('virtual configuration operation\n')
    try:
        yield
    finally:
        lease.unlink()


def prepare_candidate(path, parameters, *, table_additions=None, fingerprint=None):
    """Regenerate a reviewable candidate from the saved regular reading."""
    from knxplain.configuration.image import build_image
    from knxplain.configuration.archive import package_image
    path = Path(path)
    app, product, sha = fixture_application()
    readings = path.parent / (path.name + '.readings')
    require(set(parameters) <= set(PARAMETERS), 'Unknown virtual parameter')
    values = {PARAMETERS[k]: v for k, v in parameters.items()}
    draft = virtual_draft(path, readings)
    description = draft.describe(DEVICE_ID, {}, fingerprint)
    draft.save(DEVICE_ID, values, description['fingerprint'])
    image = draft.offline_image(DEVICE_ID, values, description['fingerprint'])
    if table_additions is not None:
        image = build_image(app, image['source_snapshot'], values, address=ADDRESS,
                            product_sha256=sha, table_additions=table_additions)
        archive = package_image(image, product, draft.reading_bytes(DEVICE_ID))
    else:
        archive = draft.offline_archive(DEVICE_ID, values, description['fingerprint'])
    return image, archive, description['fingerprint']


async def run_journey(path, parameters, *, table_additions=None, faults=(), transport_faults=(),
                      cemi=False, memory_verify_mode=False, timeout=.25, mode='full'):
    """Read/build/archive/shared download/fresh read; exclusively local model."""
    from knxplain.configuration.reader import save_reading
    with virtual_operation(path):
        device = VirtualDevice(path)
        app, _, _ = fixture_application()
        before = await capture(device)
        readings = device.path.parent / (device.path.name + '.readings')
        save_reading(readings, before, app, device=VIRTUAL_DEVICE)
        image, archive, fingerprint = prepare_candidate(path, parameters, table_additions=table_additions)
        return await execute_journey(
            path,
            image,
            archive,
            fingerprint,
            faults=faults,
            transport_faults=transport_faults,
            cemi=cemi,
            memory_verify_mode=memory_verify_mode,
            timeout=timeout,
            mode=mode,
        )


async def execute_journey(path, image, archive, fingerprint, *, faults=(), transport_faults=(),
                          cemi=False, memory_verify_mode=False, timeout=.25, mode='full'):
    """Execute an exact reviewed candidate; caller holds virtual_operation."""
    from knxplain.configuration.reader import save_reading
    from knxplain.configuration.image import digest
    from knxplain.configuration.archive import verify_archive
    from knxplain.configuration.decoding import decode_snapshot
    archive_check = verify_archive(archive)
    with zipfile.ZipFile(io.BytesIO(archive)) as packaged:
        require(json.loads(packaged.read('offline-image.json')) == image, 'Reviewed archive/candidate mismatch')
    device = VirtualDevice(path)
    app, _, sha = fixture_application()
    readings = device.path.parent / (device.path.name + '.readings')
    before = image['source_snapshot']
    reverse = {v: k for k, v in PARAMETERS.items()}
    parameters = {reverse[k]: v for k, v in image['parameters'].items()}
    table_additions = image.get('table_additions')
    context = VirtualExecution(digest(before), before['virtual_context']['revision'], device.path,
                               before['virtual_context']['epoch'], mode=mode)
    channel = None
    if cemi:
        from knxplain.simulation.virtual_transport import VirtualCemiLink
        from knxplain.simulation.adapter.virtual_cemi import VirtualCemiAdapter
        channel = VirtualCemiLink(device, faults=transport_faults, model_faults=faults)
        adapter = VirtualCemiAdapter(channel, timeout=timeout, memory_verify_mode=memory_verify_mode)
    else:
        from knxplain.simulation.adapter.virtual_download import VirtualDownloadAdapter
        require(not transport_faults, 'Transport faults require the virtual cEMI channel')
        adapter = VirtualDownloadAdapter(device, faults=faults)
    workflow = DownloadWorkflow(image, adapter, timeout, contract=virtual_contract(), virtual_context=context,
                                memory_verify_mode=memory_verify_mode)
    try:
        report = await workflow.run()
    except asyncio.CancelledError:
        output = device.path.parent / (device.path.name + '.runs') / uuid.uuid4().hex
        output.mkdir(parents=True)
        cancelled = {'simulation_only': True, 'hardware_verified': False, 'spec_conformant': False,
                     'written': False, 'download_ready': False, 'restore_ready': False,
                     'success': False, 'cancelled': True,
                     'simulated_mutation_attempted': workflow.report['mutation_attempted'],
                     'simulated_state_uncertain': workflow.report['state_uncertain'],
                     'workflow': workflow.report}
        (output / 'report.json').write_text(json.dumps(cancelled, indent=2) + '\n')
        raise
    finally:
        adapter.close()
        if channel is not None:
            workflow.report.update(transport_trace=channel.trace, synthetic_actions=channel.synthetic_actions,
                                    channel_closed=channel.closed)
    if report['success'] and any(adapter.counts.get(f.service, 0) < f.occurrence for f in adapter.faults):
        report['success'] = False
        report['state_uncertain'] = report['mutation_attempted']
        report['error'] = {'type': 'ValueError', 'message': 'Requested virtual fault was not exercised',
                           'operation_index': workflow.index}
    if report['success'] and channel is not None and any(
            channel.counts.get(f.service, 0) < f.occurrence for f in transport_faults):
        report.update(success=False, state_uncertain=report['mutation_attempted'],
                      error={'type': 'ValueError', 'message': 'Requested transport fault was not exercised',
                             'operation_index': workflow.index})
    after = None
    readback_error = None
    if report['success']:
        # A new model instance reloads persisted bytes. Never decode the candidate
        # as a substitute for a fresh read of the written device.
        try:
            fresh = VirtualDevice(path)
            after = await capture(fresh)
            save_reading(readings, after, app, device=VIRTUAL_DEVICE)
        except Exception as error:
            readback_error = {'type': type(error).__name__, 'message': str(error)}

    def decoded(snapshot):
        raw = decode_snapshot(app, snapshot, address=ADDRESS, product_sha256=sha)['values']
        return {k: raw.get(v) for k, v in PARAMETERS.items()}
    previous = decoded(before)
    current = decoded(after) if after else {}
    raw_before = before['segments'][0]['data_hex']
    raw_after = after['segments'][0]['data_hex'] if after else None
    # Independent fixture mask oracle; never derive preservation from compiler
    # change records, hashes or its success flags.
    allowed = bytearray(12)
    for key in parameters:
        if key == 'switch': allowed[0] |= 0x80
        elif key == 'mode': allowed[0] |= 0x60
        elif key == 'delay': allowed[1:3] = b'\xff\xff'
    preserved = after is not None and all(
        (old ^ new) & ~mask == 0 for old, new, mask in
        zip(bytes.fromhex(raw_before), bytes.fromhex(raw_after), allowed, strict=True))
    tables_preserved = (
        after is not None
        and before['tables'] == after['tables']
        and before['group_object_table'] == after['group_object_table']
    )

    def table_allocations(snapshot):
        return {s['object_index']: s['data_hex'] for s in snapshot['segments'] if s['object_index'] in {1, 2, 3}}
    allocations_preserved = after is not None and table_allocations(before) == table_allocations(after)
    expected_links = sorted({tuple(row) for row in before['tables']['links']} |
                            {tuple(row) for row in table_additions or []})
    links_verified = after is not None and [tuple(row) for row in after['tables']['links']] == expected_links
    table_bytes_verified = allocations_preserved
    if table_additions is not None and after:
        table_bytes_verified = (before['group_object_table'] == after['group_object_table']
                                and table_allocations(before)[3] == table_allocations(after)[3])
        for obj, key, width in [(1, 'address_hex', 2), (2, 'association_hex', 4)]:
            end = 2 + len(bytes.fromhex(after['tables'][key]))
            old = bytes.fromhex(table_allocations(before)[obj])
            new = bytes.fromhex(table_allocations(after)[obj])
            table_bytes_verified = table_bytes_verified and new[end:] == old[end:] and len(new) == len(old)
    success = (report['success'] and preserved and links_verified and table_bytes_verified
               and all(current[k] == v for k, v in {**previous, **parameters}.items()))
    result = {'format': 'knxplain-virtual-configuration-journey', 'version': 1,
            'download_mode':mode,
            'simulation_only': True, 'profile_sha256': PROFILE, 'model_assumptions': ASSUMPTIONS,
            'hardware_verified': False, 'spec_conformant': False, 'written': False,
            'download_ready': False, 'restore_ready': False, 'success': success,
            'fresh_connection': after is not None, 'before_values': previous, 'after_values': current,
            'unrequested_bits_preserved': preserved, 'tables_preserved': tables_preserved,
            'table_allocations_preserved': allocations_preserved,
            'table_allocations_verified': table_bytes_verified, 'links_verified': links_verified,
            'before_links': before['tables']['links'], 'after_links': after['tables']['links'] if after else None,
            'before_table_allocations': table_allocations(before),
            'after_table_allocations': table_allocations(after) if after else None,
            'before_hex': raw_before, 'after_hex': raw_after, 'image_sha256': image['sha256'],
            'changes': image['changes'], 'archive_check': archive_check, 'workflow': report,
            'draft_fingerprint': fingerprint,
            'simulated_mutation_attempted': report['mutation_attempted'],
            'simulated_state_uncertain': report['state_uncertain'] or (report['mutation_attempted'] and not success),
            'readback_error': readback_error}
    result['model_checksum_contract'] = {
        'simulation_only': True,
        'scope': 'All bytes of each complete allocation, including counts and opaque bytes',
        'polynomial': '1021',
        'init': 'ffff',
        'refin': False,
        'refout': False,
        'xorout': '0000',
        'before': {s['object_index']: f"{model_crc16(bytes.fromhex(s['data_hex'])):04x}" for s in before['segments']},
        'after': {s['object_index']: f"{model_crc16(bytes.fromhex(s['data_hex'])):04x}" for s in after['segments']}
        if after
        else None,
    }
    # These are explicitly virtual artifacts, separate for every run and device.
    output = device.path.parent / (device.path.name + '.runs') / uuid.uuid4().hex
    output.mkdir(parents=True)
    (output / 'candidate.zip').write_bytes(archive)
    (output / 'before.json').write_text(json.dumps(before, indent=2) + '\n')
    if after is not None:
        (output / 'after.json').write_text(json.dumps(after, indent=2) + '\n')
    result['artifacts'] = str(output)
    (output / 'report.json').write_text(json.dumps(result, indent=2) + '\n')
    return result
