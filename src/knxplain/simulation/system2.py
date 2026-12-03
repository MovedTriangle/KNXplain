"""System 2 (ManagementModel Bcu2, LSM style) local rehearsal over the shared System 7 property-mode execution.

The BCU2 mask procedure controls the LSMs over PID 5 (LoadControl_Bcu2) and writes the system area and the tables
directly into the mask's EEPROM segment. Everything here is read from the mask file; no hardware evidence.
"""
from dataclasses import dataclass
from functools import cached_property

from knxplain.products.application import _child, _children
from knxplain.downloads.engine import require
from knxplain.downloads.load_rules import resources
from knxplain.i18n import t
from knxplain.simulation.system7 import System7Device, System7Execution, mask_configuration


def remote_resource(app, name, style=None):
    """The one remote mask resource of this name (and management style), else None."""
    nodes = [r for r in resources(app) or [] if r.get('Name') == name and 'remote' in r.get('Access', '').split()
             and (style is None or r.get('MgmtStyle') == style)]
    return nodes[0] if len(nodes) == 1 else None


def _object(app, name):
    resource = remote_resource(app, name, 'lsm')
    location = _child(resource, 'Location') if resource is not None else None
    if location is None or location.get('AddressSpace') != 'SystemProperty':
        raise ValueError(t("BCU2 load control {name} is missing in the mask file.", name=name))
    return int(location.get('InterfaceObjectRef'))


def coupled_lsms(app):
    """SYNTHETIC SIMULATION ASSUMPTION, not hardware evidence (Task 13 ruling, option A).

    The BCU2 mask procedure unloads the group address and association table LSMs and never loads them again; only
    the application LSM reaches LoadCompleted. The simulated BCU2 therefore sets an unloaded table LSM to Loaded
    when the application LSM completes. Real proof needs an approved PID 5 read on a BCU2 after an ETS download
    (docs/developer/status.md)."""
    tables = (_object(app, 'GroupAddressTableLoadControl'), _object(app, 'GroupAssociationTableLoadControl'))
    return {_object(app, 'ApplicationLoadControl'): tables}


def writable_segments(app):
    """(start, length) of the mask MemorySegments in standard memory the configuration may write."""
    result = []
    for segment in _children(_child(mask_configuration(app), 'MemorySegments'), 'MemorySegment'):
        location, rights = _child(segment, 'Location'), _child(segment, 'AccessRights')
        if (location is not None and rights is not None and location.get('AddressSpace') == 'StandardMemory'
                and rights.get('Write') == 'Configuration'):
            result.append((int(location.get('StartAddress')), int(segment.get('Length'))))
    return result


def zero_uncaptured(memory, segments):
    """SIMULATION ASSUMPTION: uncaptured bytes of the (start, length) mask EEPROM segments start as zero (RunError
    269 is only ever written with InlineData and so never captured)."""
    for start, length in segments:
        for address in range(start, start + length):
            memory.setdefault(address, 0)


def procedure_writes(operations):
    """(start, end, inline bytes or None) of each LdCtrlWriteMem of the bound procedure, in order."""
    result = []
    for op in operations:
        if op['operation'] == 'LdCtrlWriteMem':
            attrs = op.get('prepared_attributes', op['attributes'])
            inline = op.get('inline_data_hex')
            start = int(attrs['Address'])
            result.append((start, start + int(attrs['Size']), None if inline is None else bytes.fromhex(inline)))
    return result


def direct_writes(plan, application):
    """(start, end) of the LdCtrlWriteMem ranges after the LoadCompleted of the application LSM."""
    operations = plan['operations']
    done = [o['index'] for o in operations
            if o['operation'] == 'LdCtrlLoadCompleted' and o['attributes'].get('LsmIdx') == str(application)]
    return [(start, end) for start, end, _ in procedure_writes(operations[done[-1] + 1:] if done else [])]


def span_inside(span, ranges):
    """True if the (start, end) span lies within one of the (start, end) ranges."""
    return any(low <= span[0] and span[1] <= high for low, high in ranges)


def _pointer(resource):
    """Reader of a simple-style pointer: Constant address, or 0x100 + byte (Ptr_StandardMemory100)."""
    location, typ = _child(resource, 'Location'), _child(resource, 'ResourceType')
    start = int(location.get('StartAddress'))
    if location.get('AddressSpace') == 'Constant':
        return lambda memory: start
    if location.get('AddressSpace') == 'StandardMemory' and typ.get('Flavour') == 'Ptr_StandardMemory100':
        return lambda memory: 0x100 + memory[start]
    return None


def lsm_pointers(app):
    """PID 7 per object in LSM style -> (width, reader). BCU2 keeps the same pointer as the simple-style resource
    of the same Name (0x111 for the association table), so PID 7 follows the memory the procedure writes."""
    result = {}
    for resource in resources(app) or []:
        location, typ = _child(resource, 'Location'), _child(resource, 'ResourceType')
        if (resource.get('MgmtStyle') != 'lsm' or location is None or location.get('AddressSpace') != 'SystemProperty'
                or location.get('PropertyID') != '7' or 'remote' not in resource.get('Access', '').split()):
            continue
        simple = remote_resource(app, resource.get('Name'), 'simple')
        reader = _pointer(simple) if simple is not None else None
        if reader is not None:
            result[int(location.get('InterfaceObjectRef'))] = int(typ.get('Length')), reader
    return result


@dataclass(frozen=True)
class System2Execution(System7Execution):
    MODEL = 'Bcu2'
    SNAPSHOT_KINDS = ('segments', 'table_segments', 'procedure_segments')

    @property
    def native_profile_kind(self):
        return 'bcu2_property_lsms'

    @cached_property
    def coupled_lsms(self):
        return coupled_lsms(self.source()[0])

    def local_types(self):
        from knxplain.simulation.adapter.system2 import System2Adapter
        return System2Device, (System2Adapter,)


class System2Device(System7Device):
    """The System 7 device model with the BCU2 deltas: EEPROM writes, memory-derived PID 7, coupled LSMs."""

    def __init__(self, context):
        super().__init__(context)
        app = context.source()[0]
        self.segments = writable_segments(app)
        zero_uncaptured(self.memory.memory, self.segments)
        self.pointers = lsm_pointers(app)
        self.coupled = coupled_lsms(app)
        (self.application,) = self.coupled
        self.direct_writes = direct_writes(self.image['bound_load_plan'], self.application)

    def _standard(self, obj, pid):
        if pid == 7 and obj in self.pointers:
            width, reader = self.pointers[obj]
            return {2: 4, 4: 9}[width], width, reader(self.memory.memory).to_bytes(width, 'big')
        return super()._standard(obj, pid)

    def _control(self, kind, command, segment):
        super()._control(kind, command, segment)
        if command == 2 and self.states[kind] == 1:
            for table in self.coupled.get(kind, ()):  # coupled_lsms: synthetic assumption
                if self.states[table] == 0:
                    self.states[table] = 1

    def _memory(self, r):
        """Payload of absolute transfers keeps the System 7 ownership rule (its LSM must be Loading). Other writes
        are only the direct writes the mask procedure performs after the application LoadCompleted: inside one of
        its WriteMem ranges, inside a writable mask segment, with the application LSM Loaded."""
        if r['service'] != 'MemoryWrite' or self._in_transfer(r):
            return super()._memory(r)
        span = r['address'], r['address'] + r['count']
        require(
            self.states[self.application] == 1
            and span_inside(span, self.direct_writes)
            and span_inside(span, [(start, start + length) for start, length in self.segments]),
            t("BCU2 write access outside the mask procedure after load completion"),
        )
        self.memory.memory.update({r['address'] + i: b for i, b in enumerate(r['data'])})
        return b''

    def _in_transfer(self, r):
        return any(t['address'] < r['address'] + r['count'] and r['address'] < t['address'] + t['size']
                   for t in self.image['bound_load_plan']['absolute_transfers'])
