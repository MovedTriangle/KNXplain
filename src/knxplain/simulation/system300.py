"""System 300 (ManagementModel PropertyBased) local rehearsal over the shared System 7 property-mode execution.

Both management descriptors load with a product procedure (the masks have no Load procedure) over PID 5 load
controls (LoadControl_Bcu2):
- legacy (01000000…): memory tables through absolute LSM segments; the image LSMs map to device objects through the
  ImgLocation and Location of the mask load controls (image LSM 3 -> device object 7);
- property (01000001…): load controls and tables addressed by object type, resolved over the device IO list; the
  tables are interface object properties (OT 1/2 PID 23, OT 9 PID 51).
Everything here is read from the mask file and the capture; no hardware evidence. The model assumptions are listed in
docs/developer/status.md.
"""
from dataclasses import dataclass

from knxplain.devices.masks.system300.reader import table_types
from knxplain.downloads.engine import require
from knxplain.downloads.mask_features import table_storage
from knxplain.downloads.runtime import profile_contract
from knxplain.downloads.targets import lsm_locations
from knxplain.i18n import t
from knxplain.products.application import _child
from knxplain.simulation.system2 import remote_resource
from knxplain.simulation.system7 import System7Device, System7Execution

# SIMULATION ASSUMPTION: the capture does not record the capacity of the property tables; the model reports the
# protocol maximum of a property element count (12 bits)
TABLE_CAPACITY = 0xFFF
UNSIGNED_CHAR, GENERIC_10 = 2, 26  # PDT of the legacy byte tables and of the management descriptor PID 72
_TABLES = ('GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable')


def fixed_objects(app):
    """Image LSM -> device object index for load controls in the SystemProperty space (legacy); {} otherwise."""
    locations = lsm_locations(app)
    if not locations or any(space != 'SystemProperty' for space, _ in locations.values()):
        return {}
    return {lsm: index for lsm, (_, index) in locations.items()}


def _location(app, name):
    """(address space, reference, PID) of the remote mask resource."""
    resource = remote_resource(app, name)
    location = _child(resource, 'Location') if resource is not None else None
    require(location is not None, t("System 300 resource {name} is missing in the mask file.", name=name))
    return location.get('AddressSpace'), int(location.get('InterfaceObjectRef')), int(location.get('PropertyID'))


def object_types(app, snapshot):
    """Device object index -> object type. Legacy: the image LSM number is the object type (targets.resource_objects).
    Property: the object indexes the capture resolved over the IO list (tables and application object)."""
    fixed = fixed_objects(app)
    if fixed:
        return {0: 0} | {index: lsm for lsm, index in fixed.items()}
    _, application, _ = _location(app, 'ApplicationLoadControl')
    result = {0: 0, snapshot['application_object']: application}
    for record in snapshot['table_properties']:
        require(result.setdefault(record['object_index'], record['object_type']) == record['object_type'],
                t("Contradicting object types in the capture"))
    return result


@dataclass(frozen=True)
class System300Execution(System7Execution):
    MODEL = 'PropertyBased'
    memory_mapped = False  # PID 5 load controls of both descriptors

    @property
    def native_profile_kind(self):
        return 'system300_property_lsms'

    def check_controls(self, app):
        """PID 5 load controls and a table storage of the descriptor; bare 0300 has neither formatter nor tables."""
        if not lsm_locations(app) or table_storage(app) not in {'memory', 'property'}:
            raise ValueError(t("System 300 expects PID 5 load controls and tables of the management descriptor."))

    def contract(self):
        return profile_contract(self.source()[0], self.candidate())

    async def discover_objects(self, engine):
        """Legacy controls sit at fixed object indexes of the mask file (their object types are checked over PID 1
        by the engine); type-addressed controls resolve over the device IO list."""
        fixed = fixed_objects(self.source()[0])
        if not fixed:
            return await engine.io_list_mapping()
        require(set(engine.contract['types']) <= set(fixed), t("System 300 object without a fixed mask position"))
        return {ref: fixed[ref] for ref in engine.contract['types']}

    def check_group_objects(self, snapshot, expected):
        """The property descriptor holds its object table in OT 9 PID 51 (none for the legacy descriptor)."""
        def group(source):
            record = source.get('group_object_table')
            return None if record is None else (record['count'], record['data_hex'])
        if group(snapshot) != group(expected):
            raise ValueError(t("The group object table changed."))

    def local_types(self):
        from knxplain.simulation.adapter.system300 import System300Adapter
        return System300Device, (System300Adapter,)


class System300Device(System7Device):
    """The System 7 device model with System 300 objects: LSMs at their mask locations, property tables."""

    def __init__(self, context):
        super().__init__(context)
        app = context.source()[0]
        snapshot = self.original['source_snapshot']
        self.object_types = object_types(app, snapshot)
        self.lsms = {lsm: self._index(app, space, ref) for lsm, (space, ref) in lsm_locations(app).items()}
        self.states = {obj: 1 for obj in self.lsms.values()}
        self.application = self._index(app, *_location(app, 'ApplicationLoadControl')[:2])
        self.descriptor = bytes.fromhex(app.mask_definition.get('MgmtDescriptor01'))
        self.tables, self.owners = self._property_tables(app, snapshot)
        self.memory_tables = self._memory_tables(app, snapshot) if not self.tables else {}

    def _index(self, app, space, ref):
        if space == 'SystemProperty':
            return ref
        matches = [obj for obj, kind in self.object_types.items() if kind == ref]
        require(len(matches) == 1, t("System 300 object type is not unique"))
        return matches[0]

    def _property_tables(self, app, snapshot):
        """(object, PID) -> [PDT, width, element bytes] with the types of the mask file, and the device object of its
        owning LSM (SIMULATION ASSUMPTION: the object table, without own load control, belongs to the application)."""
        records = snapshot.get('table_properties', [])
        if not records:
            return {}, {}
        types, tables, owners = table_types(app.mask_definition), {}, {}
        data = {'GroupAddressTable': snapshot['tables']['address_hex'],
                'GroupAssociationTable': snapshot['tables']['association_hex'],
                'GroupObjectTable': (snapshot.get('group_object_table') or {}).get('data_hex')}
        for record in records:
            key = record['object_index'], record['property_id']
            tables[key] = [*types[record['resource']], bytearray.fromhex(data[record['resource']])]
            owners[key] = key[0] if key[0] in self.states else self.application
        return tables, owners

    def _memory_tables(self, app, snapshot):
        """Legacy (object, PID) -> memory address of the byte table it shows (the captured table location)."""
        locations = {'GroupAddressTable': 'address_location', 'GroupAssociationTable': 'association_location'}
        result = {}
        for name, key in locations.items():
            space, ref, pid = _location(app, name)
            require(space == 'SystemProperty', t("System 300 byte table without a fixed object position"))
            result[ref, pid] = snapshot['tables'][key]
        return result

    def _byte_table(self, address):
        """A legacy count byte table as the device memory holds it: count, then two bytes per entry."""
        size = 1 + 2 * self.memory.memory[address]
        return bytes(self.memory.memory[p] for p in range(address, address + size))

    def _property_controls(self, app):
        return True  # LoadControl_Bcu2 at PID 5, checked by System300Execution.check_controls

    def _lsm_object(self, lsm):
        return self.lsms[lsm]

    def _writable(self, obj, pid):
        return (obj, pid) in self.tables or super()._writable(obj, pid)

    def _standard(self, obj, pid):
        if pid == 1 and obj in self.object_types:
            return 4, 2, self.object_types[obj].to_bytes(2, 'big')
        if (obj, pid) == (0, 71) and not self.memory_tables:
            require(sorted(self.object_types) == list(range(len(self.object_types))),
                    t("IO list: the captured object indexes have gaps"))
            return 4, 2, b''.join(self.object_types[i].to_bytes(2, 'big') for i in range(len(self.object_types)))
        if (obj, pid) == (0, 72):
            return GENERIC_10, 10, self.descriptor
        if pid == 13:
            return (21, 5, self._program()) if obj == self.application else None
        if (obj, pid) in self.tables:
            pdt, width, data = self.tables[obj, pid]
            return pdt, width, bytes(data)
        if (obj, pid) in self.memory_tables:
            return UNSIGNED_CHAR, 1, self._byte_table(self.memory_tables[obj, pid])
        return super()._standard(obj, pid)

    def _describe(self, obj, pid):
        if (obj, pid) in self.tables:
            return self.tables[obj, pid][0], TABLE_CAPACITY
        return super()._describe(obj, pid)

    def _read_property(self, r):
        key = r['object_index'], r['property_id']
        if key in self.tables and r['start_index'] > 0:
            _, width, data = self.tables[key]
            require(r['count'] >= 1 and (r['start_index'] - 1 + r['count']) * width <= len(data),
                    t("Table property read outside the element count"))
        return super()._read_property(r)

    def execute(self, r):
        if r['service'] == 'WriteProperty' and (r.get('object_index'), r.get('property_id')) in self.tables:
            require(self.connected, 'System300 model not connected')
            return self._write_table(r)
        return super().execute(r)

    def _write_table(self, r):
        """SIMULATION ASSUMPTION: element writes need the owning LSM in Loading, follow the elements without a gap
        and set the element count to the last written element."""
        key = r['object_index'], r['property_id']
        _, width, data = self.tables[key]
        require(self.states[self.owners[key]] == 2, t("System 300 table write outside the load state Loading"))
        start, raw = r['start_index'], bytes(r['data'])
        require(start >= 1 and len(raw) == r['count'] * width and (start - 1) * width <= len(data),
                t("Invalid System 300 table write"))
        data[(start - 1) * width:] = raw
        return raw

    def _control(self, kind, command, segment):
        """SIMULATION ASSUMPTION: Unload clears the property tables the LSM owns (element count 0)."""
        super()._control(kind, command, segment)
        if command == 4:
            for key, owner in self.owners.items():
                if owner == kind:
                    del self.tables[key][2][:]
