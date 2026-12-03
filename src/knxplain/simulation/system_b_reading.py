"""Read-only capture bridge for exact in-memory System-B devices.

Initialization uses captured bytes, never desired parameters. PID23 reads are
views of current allocated model memory, not copies of the candidate image.
"""
from contextlib import asynccontextmanager
from types import SimpleNamespace

from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import apci

from knxplain.devices.security_mode import INSTANCE, OBJECT_TYPE, PROPERTY_ID, is_query as is_security_query
from knxplain.downloads.engine import SimulationError
from knxplain.i18n import t
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.system_b import SystemBDevice
from knxplain.downloads.resources import build_resources

_BITSET8 = 51  # PropertyDataType.PDT_BITSET8, as mask 17B0 declares the GroupAcknowledgeTable property
_ACKNOWLEDGE_CAPACITY = 32  # bytes for 255 group addresses


class SystemBReading:
    def __init__(self, device, app, original):
        if type(device) not in {SimulatedSystemBDevice, SystemBDevice}:
            raise ValueError(t("Only local System-B devices accepted"))
        self.device, self.address = device, original['address']
        self.layout = original['source_snapshot']['tables']['layout']
        captured = original['source_snapshot']
        # Captured records carry runtime indexes: they only fit a model with the same object list
        model_list = [device.object_types[i] for i in range(len(device.object_types))]
        if 'io_list' in captured and captured['io_list'] != model_list:
            raise ValueError(t("The object list of the reading differs from the device model."))
        baseline = {**original, **{key: captured.get(key, [] if key in {'segments', 'properties'} else None)
                    for key in ('segments', 'properties', 'tables', 'group_object_table')}}
        baseline.pop('table_resource_segments', None)
        resources = build_resources(app, baseline)
        captured_segments = {s['id']: s for s in captured['segments']}
        for segment in resources['relative_segments']:
            obj = segment['object_index']
            if segment.get('offset', 0) != 0 or obj in device.allocations:
                raise ValueError(t("Ambiguous captured System-B allocation"))
            base = captured_segments.get(segment['id'], {}).get('base_address', 0x10000 * obj)
            raw = bytearray.fromhex(segment['data_hex'])
            device.bases[obj] = base
            device.allocations[obj] = (base, raw)
            device.memory.update({base + i: value for i, value in enumerate(raw)})
        for record in (captured.get('load_properties', []) + captured.get('resource_properties', [])
                       + captured.get('reference_properties', []) + captured.get('write_properties', [])):
            if record.get('before') != record.get('after'):
                raise ValueError(t("Unstable captured model metadata"))
            self.seed_property(record['before'])
        for record in captured.get('reference_properties', []):
            self.seed_reference(record['before'])
        for record in captured.get('properties', []):
            self.seed_property(record)
        self.seed_acknowledge(app, captured['tables'])
        table_types = {1: (4, 2), 2: (18, 2) if self.layout == 'property_compact' else (20, 4), 3: (18, 2)}
        self.table_types = {device.object_indices[ref]: kind for ref, kind in table_types.items()}

    def seed_reference(self, record):
        """A captured table reference gives the object a base address. Its memory was not captured."""
        obj, base = record['object_index'], int.from_bytes(bytes.fromhex(record['data_hex']), 'big')
        if record['property_id'] != 7 or obj in self.device.allocations:
            raise ValueError(t("Ambiguous captured table reference"))
        self.device.bases[obj] = base
        self.device.allocations[obj] = (base, bytearray())

    def seed_acknowledge(self, app, tables):
        """The captured GroupAcknowledgeTable bitfield (PDT_BITSET8) at the property of its mask resource."""
        if 'acknowledge_hex' not in tables:
            return
        from knxplain.devices.masks.catalog import profile_for_application
        from knxplain.devices.masks.system_b.configuration import acknowledge_property
        obj, pid = acknowledge_property(profile_for_application(app))
        raw = bytes.fromhex(tables['acknowledge_hex'])
        self.seed_property({'object_index': obj, 'property_id': pid, 'count': len(raw), 'data_hex': raw.hex(),
                            'data_type': _BITSET8})
        # Configuration-writable like the mask resource; room for the bitfield of 255 group addresses (assumption)
        self.device.descriptions[obj, pid] = (_BITSET8, True, _ACKNOWLEDGE_CAPACITY, 255)
        self.device.element_arrays = self.device.element_arrays | {(obj, pid)}

    def seed_property(self, record):
        from xknx.profile.const import PropertyDataType
        obj, pid, count = (record[k] for k in ('object_index', 'property_id', 'count'))
        raw = bytes.fromhex(record['data_hex'])
        width = PropertyDataType(record['data_type']).size
        if width is None or len(raw) != width * count:
            raise ValueError(t("Invalid captured model property"))
        # Write access comes from the device model (standard configuration properties), never from the capture:
        # a reading holds values only, so it neither grants nor removes write access.
        declared = self.device.descriptions.get((obj, pid))
        writable = pid in {13, 27} or bool(declared and declared[1])
        self.device.descriptions[obj, pid] = (record['data_type'], writable, max(count, 1), 255)
        for n in range(count):
            self.device.properties[obj, pid, n + 1] = raw[n * width:(n + 1) * width]

    @asynccontextmanager
    async def connection(self, address):
        if str(address) != self.address:
            raise ValueError(t("Local System-B address mismatch"))
        await self.device.exchange({'service': 'Connect'})
        try:
            yield self
        finally:
            await self.device.exchange({'service': 'Disconnect'})

    async def security_mode(self, payload):
        """The model's answer to the ETS security mode query; a model without the service does not answer."""
        if not is_security_query(
            payload.interface_object_type, payload.object_instance, payload.property_id, payload.data
        ):
            raise ValueError(t("Only the security mode query is answered"))
        try:
            data = (await self.device.exchange({'service': 'SecurityModeRead'}))['data']
        except SimulationError as error:
            raise ManagementConnectionTimeout(str(error)) from error
        return SimpleNamespace(interface_object_type=OBJECT_TYPE, object_instance=INSTANCE, property_id=PROPERTY_ID,
                               return_code=apci.ReturnCode(data[0]), data=data[1:])

    async def request(self, payload, **kwargs):
        device = self.device
        if type(payload) is apci.DeviceDescriptorRead:
            reply = SimpleNamespace(descriptor=0, value=device.mask_version)
        elif type(payload) in {apci.MemoryRead, apci.MemoryExtendedRead}:
            service = 'MemoryRead' if payload.address < 65536 else 'UserMemoryRead'
            # The capture API's extended read can request eight bytes; the local
            # user-memory codec supports that size and checks allocated bounds.
            result = await device.exchange({'service': service, 'address': payload.address, 'count': payload.count})
            reply = SimpleNamespace(address=payload.address, data=result['data'], return_code=0)
        elif type(payload) is apci.PropertyDescriptionRead:
            obj, pid = payload.object_index, payload.property_id
            if pid == 23 and obj in self.table_types:
                pdt, width = self.table_types[obj]
                data = device.allocations[obj][1]
                reply = SimpleNamespace(
                    object_index=obj, property_id=pid, type_=pdt, max_count=(len(data) - 2) // width
                )
            else:
                if (obj, pid) not in device.descriptions:
                    raise ManagementConnectionError('Property absent from local System-B model')  # i18n-ok: technical
                result = await device.exchange({'service': 'Description', 'object_index': obj, 'property_id': pid})
                raw = result['data']
                reply = SimpleNamespace(
                    object_index=obj, property_id=pid, type_=raw[3], max_count=int.from_bytes(raw[4:6], 'big')
                )
        elif type(payload) is apci.PropertyValueRead:
            obj, pid, start, count = (
                getattr(payload, k) for k in ('object_index', 'property_id', 'start_index', 'count')
            )
            if pid == 23 and obj in self.table_types:
                _, width = self.table_types[obj]
                memory = device.allocations[obj][1]
                elements = int.from_bytes(memory[:2], 'big')
                if (start == 0 and count != 1) or (start > 0 and start - 1 + count > elements):
                    raise ValueError(t("Model table read outside extent"))
                raw = bytes(
                    memory[:2] if start == 0 else memory[2 + (start - 1) * width : 2 + (start - 1 + count) * width]
                )
            else:
                if (obj, pid) not in device.descriptions:
                    raise ManagementConnectionError('Property absent from local System-B model')  # i18n-ok: technical
                result = await device.exchange({'service': 'ReadProperty', 'object_index': obj, 'property_id': pid,
                                                'start_index': start, 'count': count})
                raw = result['data']
            reply = SimpleNamespace(object_index=obj, property_id=pid, start_index=start, count=count, data=raw)
        elif type(payload) is apci.FunctionPropertyExtStateRead:
            reply = await self.security_mode(payload)
        elif type(payload) is apci.AuthorizeRequest:
            # The reader's free-key level query (the reader lets only that key through). The model has no access
            # levels, so like a device without the service it does not answer and the level stays unknown.
            raise ManagementConnectionTimeout(t("The local System-B model has no access levels"))
        else:
            raise ValueError(t("Only read requests accepted by the System-B capture bridge"))
        return SimpleNamespace(payload=reply)
