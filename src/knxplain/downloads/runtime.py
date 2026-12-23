"""Source profile contracts and bounded runtime management metadata."""
from dataclasses import dataclass
from enum import Enum
import asyncio
import math

from knxplain.devices.masks.system300.reader import table_types
from knxplain.i18n import t
from knxplain.products.application import _child, _children
from knxplain.transport.apdu import APDUError, PropertyAccessError, PropertyDescriptionProblem, check, integer


class PropertyDataLengthError(APDUError):
    """Write payload disagrees with count and the declared directional PDT size."""

    def __init__(self, property_id, pdt, count, element_size, actual_length):
        self.property_id, self.pdt, self.count = property_id, pdt, count
        self.element_size, self.actual_length = element_size, actual_length
        self.expected_length = count * element_size
        super().__init__(f'PID {property_id}: Count={count}, PDT={pdt}, '
                         f'expected {self.expected_length} write bytes, got {actual_length}')

    def as_dict(self):
        return {'valid': False, 'reason': 'property_data_length_mismatch',
                'property_id': self.property_id, 'pdt': self.pdt, 'count': self.count,
                'element_size': self.element_size, 'expected_length': self.expected_length,
                'actual_length': self.actual_length}


@dataclass(frozen=True)
class PropertyDescription:
    object_index: int
    property_id: int
    property_index: int
    pdt: int
    writable: bool
    max_count: int
    read_level: int
    write_level: int

    @classmethod
    def parse(cls, raw):
        check(isinstance(raw, bytes) and len(raw) == 7, 'Invalid property description data')
        # Application Layer §3.4.3.1 footnote 4: ignore legacy array bit 6.
        check(not raw[4] & 0xf0, 'Reserved description capacity bits')
        count = int.from_bytes(raw[4:6], 'big')
        if count == 0:
            check(raw[3] & 0xbf == 0 and raw[6] == 0, 'Inconsistent negative description metadata')
            raise PropertyDescriptionProblem(t("Negative Property Description: cause unspecified"))
        return cls(raw[0], raw[1], raw[2], raw[3] & 63, bool(raw[3] & 128), count, raw[6] >> 4, raw[6] & 15)

    @property
    def width(self):
        if self.pdt == 0: return 1  # PDT_CONTROL: one byte read, ten written.
        if self.pdt == 2: return 1  # PDT_UNSIGNED_CHAR.
        if self.pdt == 4: return 2  # PDT_UNSIGNED_INT
        if self.pdt == 9: return 4  # PDT_UNSIGNED_LONG
        if self.pdt == 51: return 1  # PDT_BITSET8, e.g. PID_DEVICE_CONTROL.
        if 17 <= self.pdt <= 36: return self.pdt - 16
        # Application Layer Table 6: fixed octet widths; no variable/function
        # PDT is inferred from a payload or admitted through this table.
        fixed = {1:1, 3:2, 5:2, 6:3, 7:3, 8:4, 10:4, 11:8, 12:10,
                 13:3, 14:5, 15:8, 48:2, 49:6, 50:1, 52:2, 53:1, 54:1}
        if self.pdt in fixed: return fixed[self.pdt]
        raise APDUError('Unsupported/variable property datatype')  # i18n-ok: technical

    @property
    def write_width(self):
        # PDT_CONTROL is directional: one byte read, ten bytes written.
        # This exception cannot change the size of PDT_GENERIC_08 (24).
        return 10 if self.pdt == 0 else self.width

    def validate_write_data(self, data, count):
        """Check length without guessing Count, slicing data or granting rights."""
        check(type(data) is bytes, 'Property write data must be bytes')
        integer(count, self.max_count, 'property write count', 1)
        size = self.write_width
        if len(data) != count * size:
            raise PropertyDataLengthError(self.property_id, self.pdt, count, size, len(data))
        return {'valid': True, 'property_id': self.property_id, 'pdt': self.pdt,
                'count': count, 'element_size': size,
                'expected_length': count * size, 'actual_length': len(data)}

    def authorize(self, start, count, *, write=False, level=15):
        """Check the described access level against the session level.

        `level=None` means the session level is unknown (the spec grants an unauthorized session the
        free access level, which depends on the device). A read is then sent and the device answers.
        A write right can never be shown for an unknown level.
        """
        integer(start, 4095, 'property start')
        integer(count, 4096, 'logical property count', 1)
        check(start + count - 1 <= self.max_count, 'Property exceeds described capacity')
        if level is None:
            if write:
                raise PropertyAccessError(
                    'Unknown session access level, no write right can be shown'
                )  # i18n-ok: technical
        elif level > (self.write_level if write else self.read_level):
            raise PropertyAccessError('Insufficient property access level')  # i18n-ok: technical
        if write: check(self.writable, 'Property is not writable')


class CapacityProbeStatus(str, Enum):
    PRESENT = 'present'
    DESCRIPTION_PROBLEM = 'description_problem'
    ACCESS_DENIED = 'access_denied'
    TIMEOUT = 'timeout'
    DISCONNECTED = 'disconnected'
    PROTOCOL_ERROR = 'protocol_error'
    UNSUPPORTED_VALUE = 'unsupported_value'


@dataclass(frozen=True)
class CapacityProbe:
    status: CapacityProbeStatus
    value: int | None = None
    detail: str = ''


async def probe_pid56(call, *, timeout, level=15):
    """Read Device Object PID56 through an APDU-validating call function.

    A negative Description is not an exclusive absence proof (AL §3.4.3.1).
    Therefore no error result in this probe authorizes the absent-PID fallback.
    This does not discover the local interface or any in-between routers.
    """
    check(type(timeout) in {float, int} and math.isfinite(timeout) and timeout > 0, 'Invalid probe timeout')
    if level is not None:
        integer(level, 15, 'authorization level')
    try:
        async with asyncio.timeout(timeout):
            raw = await call('Description', object_index=0, property_id=56)
            check(
                isinstance(raw, bytes) and len(raw) == 7 and raw[:2] == b'\x00\x38', 'Description target/width mismatch'
            )
            desc = PropertyDescription.parse(raw)
            check(desc.pdt == 4 and desc.max_count == 1, 'Invalid PID56 description')
            desc.authorize(1, 1, level=level)
            value = await call('ReadProperty', object_index=0, property_id=56,
                               start_index=1, count=1, element_width=2)
            check(isinstance(value, bytes) and len(value) == 2, 'Invalid PID56 value width')
            number = int.from_bytes(value, 'big')
            if not 15 <= number <= 254:
                return CapacityProbe(CapacityProbeStatus.UNSUPPORTED_VALUE, number,
                                     'Not a supported normal management APDU limit; 255 is an escape')
            return CapacityProbe(CapacityProbeStatus.PRESENT, number)
    except PropertyDescriptionProblem as error:
        return CapacityProbe(CapacityProbeStatus.DESCRIPTION_PROBLEM, detail=str(error))
    except PropertyAccessError as error:
        return CapacityProbe(CapacityProbeStatus.ACCESS_DENIED, detail=str(error))
    except TimeoutError as error:
        return CapacityProbe(CapacityProbeStatus.TIMEOUT, detail=str(error))
    except ConnectionError as error:
        return CapacityProbe(CapacityProbeStatus.DISCONNECTED, detail=str(error))
    except (APDUError, ValueError) as error:
        return CapacityProbe(CapacityProbeStatus.PROTOCOL_ERROR, detail=str(error))


@dataclass(frozen=True)
class WaitPolicy:
    timeout: float = 30.0
    interval: float = .1
    max_polls: int = 4096

    @property
    def normative_transition_deadline(self):
        # Resources §4.23.2.1 requires at least 30 s before transition failure.
        return self.timeout >= 30

    def __post_init__(self):
        for value in (self.timeout, self.interval):
            check(type(value) in {int, float} and math.isfinite(value) and value > 0, 'Invalid state wait timing')
        integer(self.max_polls, 10000, 'state poll limit', 1)


def snapshot_identity(snapshot):
    """Mask and program id as the Identity service reports them: two bytes mask, then manufacturer, number, version."""
    program = snapshot['program']
    return (int(snapshot['mask'], 16).to_bytes(2, 'big') + program['manufacturer'].to_bytes(2, 'big')
            + program['number'].to_bytes(2, 'big') + bytes([program['version']]))


def _declared_objects(config, type_addressed):
    """Declared property PDTs by (reference, PID); type-addressed masks (System 300) key them by object type."""
    declared_pdts = {}
    for n in _children(_child(config, 'InterfaceObjects'), 'InterfaceObject'):
        if n.get('Index') is None and not type_addressed:
            continue  # 27B0 ObjectType 19: declared without fixed position; no resource can reference it
        ref = int(n.get('ObjectType') if n.get('Index') is None else n.get('Index'))
        for prop in _children(n, 'Property'):
            key = (ref, int(prop.get('PropertyID')))
            check(key not in declared_pdts, 'Duplicate property PDT declaration')
            declared_pdts[key] = prop.get('PropertyDataType')
    return declared_pdts


def _property_resources(config, type_addressed):
    """Remote property resources by (reference, PID); the `Property` space only where objects are type-addressed."""
    spaces = {'SystemProperty', 'Property'} if type_addressed else {'SystemProperty'}
    resources = {}
    for n in _children(_child(config, 'Resources'), 'Resource'):
        if 'remote' not in n.get('Access', '').split(): continue
        loc, typ, rights = _child(n, 'Location'), _child(n, 'ResourceType'), _child(n, 'AccessRights')
        if loc is None or typ is None or rights is None or loc.get('AddressSpace') not in spaces: continue
        if loc.get('InterfaceObjectRef') is None: continue
        key = (int(loc.get('InterfaceObjectRef')), int(loc.get('PropertyID')))
        resources.setdefault(key, []).append({'name': n.get('Name'), 'width': int(typ.get('Length')),
                                             'read': rights.get('Read'), 'write': rights.get('Write'),
                                             'start': int(loc.get('StartAddress', '0'))})
    return resources


def _lsm_properties(app, types, resources, lsms):
    """PID 1 and PID 5 of every LSM, after checking the control/status pair at its device location (ImgLocation ->
    Location of the mask load control, targets.lsm_locations)."""
    from knxplain.downloads.targets import lsm_locations
    locations = lsm_locations(app)
    properties = {}
    for ref in lsms:
        check(ref in types, 'LSM object absent from profile')
        device = locations.get(ref, (None, ref))[1]
        controls = [r for r in resources.get((device, 5), []) if r['name'].endswith('LoadControl')]
        statuses = [r for r in resources.get((device, 5), []) if r['name'].endswith('LoadStatus')]
        check(len(controls) == len(statuses) == 1 and controls[0]['width'] == 10 and statuses[0]['width'] == 1
              and controls[0]['write'] == 'Configuration' and statuses[0]['read'] == 'Runtime'
              and controls[0]['start'] == statuses[0]['start'] == 0, 'Unverified LSM resource pair')
        properties[ref, 1] = {'pdt': 4, 'width': 2}
        properties[ref, 5] = {'pdt': 0, 'width': 1}
    return properties


def _declared_plan(plan, types):
    """Session declarations (LdCtrlDeclarePropDesc) of the plan by (reference, PID)."""
    from knxplain.downloads.property_transfers import declaration
    declared = {}
    for op in plan:
        if op['operation']=='LdCtrlDeclarePropDesc':
            for desc in declaration(op['attributes'],types):
                key=desc.object_index,desc.property_id
                check(key not in declared or declared[key].pdt==desc.pdt,'Property declaration changes datatype')
                declared[key]=desc
    return declared


def _writes(plan, ref, pid):
    return any(o['operation'] == 'LdCtrlWriteProp' and o.get('property_request', {}).get('object_index') == ref
               and o['property_request']['property_id'] == pid for o in plan)


def _resource_property(r, ref, pid, plan, declared_pdts, tables):
    """{'pdt', 'width'} of one checked resource property; `tables` are the property table types of a type-addressed
    mask (System 300), else empty."""
    if pid == 27:
        check(r['width'] == 8 and r['read'] == 'Runtime' and r['write'] == 'None', 'Unexpected stamp resource')
        check(declared_pdts.get((ref, pid)) == 'PDT_GENERIC_08', 'Unexpected stamp PDT declaration')
        return {'pdt': 24, 'width': 8}
    expected = {7: (4, 9), 13: (5, 21), 12:(2,4), 78:(6,22)}.get(pid)
    if r['name'] == _ACKNOWLEDGE:
        return _acknowledge_property(r, ref, pid, declared_pdts)
    if expected is None and r['name'] in tables:
        # System 300 property tables: resource Length 0 (element array); PDT and element width from the mask file
        pdt, width = tables[r['name']]
        check(
            r['width'] == 0 and r['read'] == 'Runtime' and r['write'] == 'Configuration', 'Unsupported table resource'
        )
        return {'pdt': pdt, 'width': width}
    if expected is None:
        from xknx.profile.const import PropertyDataType
        token = declared_pdts.get((ref, pid))
        check(token in PropertyDataType.__members__, 'Missing declared property datatype')
        pdt = PropertyDataType[token].value
        expected = PropertyDescription(ref, pid, 0, pdt, False, 1, 15, 15).width, pdt
        if _writes(plan, ref, pid):
            check(r['write'] == 'Configuration', 'Property resource is not configuration-writable')
    check(r['width'] == expected[0] and r['read'] == 'Runtime', 'Unsupported property resource')
    if pid == 13: check(r['write'] == 'Configuration', 'Program ID resource not writable')
    if pid == 7: check(declared_pdts.get((ref, pid)) == 'PDT_UNSIGNED_LONG', 'Pointer PDT declaration conflict')
    return {'pdt': expected[1], 'width': r['width']}


_ACKNOWLEDGE = 'GroupAcknowledgeTable'


def _acknowledge_property(r, ref, pid, declared_pdts):
    """System B PL responder bitfield: one byte per element (ETS SB:1516 Count = bytes, SB:1626 image of that many
    bytes). The resource Length is no element width, the declared PDT (17B0: PDT_BITSET8) is."""
    from xknx.profile.const import PropertyDataType
    token = declared_pdts.get((ref, pid))
    check(token == 'PDT_BITSET8' and r['read'] == 'Runtime' and r['write'] == 'Configuration',
          'Unsupported acknowledge table resource')
    return {'pdt': PropertyDataType[token].value, 'width': 1}


def _table_types(app):
    """Property table types from the mask file where the tables are properties (System 300 descriptor 01000001…)."""
    from knxplain.downloads.mask_features import table_storage
    return table_types(app.mask_definition) if table_storage(app) == 'property' else {}


def _compare_only(plan, ref, pid):
    """The plan only compares the property (LdCtrlCompareProp) and never writes or loads it."""
    users = {o['operation'] for o in plan if o.get('property_request', {}).get('object_index') == ref
             and o['property_request']['property_id'] == pid}
    return users == {'LdCtrlCompareProp'}


def _runtime_property(plan, ref, pid):
    """A read-only comparison the mask does not list: the device describes it at runtime, as the ETS does (GVS 1.1.5,
    PID 66). Only the element width is known offline, from the comparison data."""
    from knxplain.downloads.property_transfers import comparison_data
    widths = set()
    for o in plan:
        r = o.get('property_request', {})
        if o['operation'] == 'LdCtrlCompareProp' and (r.get('object_index'), r.get('property_id')) == (ref, pid):
            expected, _ = comparison_data(o)
            check(r['count'] > 0 and len(expected) % r['count'] == 0, 'Property comparison width mismatch')
            widths.add(len(expected) // r['count'])
    check(len(widths) == 1, 'Ambiguous runtime property width')
    return {'pdt': None, 'width': widths.pop(), 'runtime': True}


def _required_properties(plan, types, resources, declared_pdts, tables, runtime_compares=False):
    """Properties the plan reads or writes (relative bases PID 7 and every property request), checked against the
    mask resources or a session declaration. `runtime_compares` (first programming only): a compared property the
    mask does not list is described by the device at runtime."""
    declared = _declared_plan(plan, types)
    required = {
        (int(o['attributes']['ObjIdx']), 7)
        for o in plan
        if o['operation'] in {'LdCtrlWriteRelMem', 'LdCtrlCompareRelMem', 'LdCtrlLoadImageRelMem'}
    }
    required |= {
        (o['property_request']['object_index'], o['property_request']['property_id'])
        for o in plan
        if 'property_request' in o
    }
    properties = {}
    for ref, pid in sorted(required):
        records = resources.get((ref, pid), [])
        if not records and (ref,pid) in declared:
            desc=declared[ref,pid]
            check(ref in types and desc.pdt!=0,'Unverified declared control property')
            if _writes(plan, ref, pid):
                check(desc.writable,'Declared property is not writable')
            properties[ref,pid]={'pdt':desc.pdt,'width':desc.width}
            continue
        if not records and runtime_compares and ref in types and _compare_only(plan, ref, pid):
            properties[ref, pid] = _runtime_property(plan, ref, pid)
            continue
        check(ref in types and len(records) == 1 and records[0]['start'] == 0, 'Ambiguous/missing property resource')
        properties[ref, pid] = _resource_property(records[0], ref, pid, plan, declared_pdts, tables)
    return properties, {ref for ref, _ in required}


def profile_contract(app, image, *, runtime_compares=False):
    """Contract of a mask with property-mapped LSMs: object types, LSMs and checked property types of the plan.
    `runtime_compares` is for a first programming only, see `_required_properties`."""
    from knxplain.downloads.targets import profile_objects
    configs = [n for n in _children(app.mask_definition, 'HawkConfigurationData') if n.get('LegacyVersion') is None]
    check(len(configs) == 1, 'Ambiguous Hawk profile')
    config = configs[0]
    features = [n for n in _children(_child(config, 'Features'), 'Feature') if n.get('Name') == 'PropertyMappedLsms']
    check(len(features) == 1 and features[0].get('Value') == '1', 'Unsupported LSM mapping model')
    types = profile_objects(app)
    type_addressed = not any(n.get('Index') is not None
                             for n in _children(_child(config, 'InterfaceObjects'), 'InterfaceObject'))
    declared_pdts = _declared_objects(config, type_addressed)
    resources = _property_resources(config, type_addressed)
    plan = image['bound_load_plan']['operations']
    lsms = sorted({int(o['attributes']['LsmIdx']) for o in plan if 'load_event' in o})
    properties = _lsm_properties(app, types, resources, lsms)
    required, required_refs = _required_properties(plan, types, resources, declared_pdts,
                                                   _table_types(app) if type_addressed else {}, runtime_compares)
    properties.update(required)
    refs=set(lsms)|required_refs
    for ref in refs:
        properties.setdefault((ref,1),{'pdt':4,'width':2})
    result = {'types': {ref: types[ref] for ref in sorted(refs)}, 'lsms': lsms, 'properties': properties,
              'mcb_crc_owner': 'device_on_loaded', 'master_data_sha256': app.master_data_sha256}
    if len(set(types.values())) != len(types):
        from knxplain.downloads.targets import occurrences
        result['occurrences'] = {ref: value for ref, value in occurrences(types).items() if ref in refs}
    return result
