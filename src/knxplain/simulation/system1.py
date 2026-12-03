"""System 1 (ManagementModel Bcu1, TP 0010-0013 and PL 1011-1013) local rehearsal over the shared System 7 execution.

BCU1 has no load state machines and no interface objects. The mask Load procedure writes the system area, the tables
and two RAM ranges with plain memory writes and restarts. Everything here is read from the mask file; no hardware
evidence. The model assumptions are listed in docs/developer/status.md.
"""
from dataclasses import dataclass

from knxplain.configuration.captured_regions import memory_regions
from knxplain.configuration.state_evidence import rules_for
from knxplain.devices.masks.catalog import profile_for_application
from knxplain.downloads.engine import require
from knxplain.downloads.mask_features import load_controls
from knxplain.i18n import t
from knxplain.products.application import _child
from knxplain.simulation.system2 import (procedure_writes, remote_resource, span_inside, writable_segments,
                                         zero_uncaptured)
from knxplain.simulation.system7 import System7Device, System7Execution


def outside() -> str:
    return t("BCU1 write access outside the mask procedure")


@dataclass(frozen=True)
class System1Execution(System7Execution):
    MODEL = 'Bcu1'
    SNAPSHOT_KINDS = ('segments', 'table_segments', 'procedure_segments')
    # No load controls: the plan has no LSM events, so the engine's PID 5 / M112 branches are never reached
    memory_mapped = False
    device_control = False

    @property
    def native_profile_kind(self):
        return 'bcu1_memory'

    def check_controls(self, app):
        if load_controls(app):
            raise ValueError(t("System 1 expects a mask without load state machines."))

    def contract(self):
        return {'types': {}, 'lsms': [], 'properties': {}, 'master_data_sha256': self.source()[0].master_data_sha256}

    async def discover_objects(self, engine):
        """BCU1 has no interface objects; nothing to map."""
        return {}

    def local_types(self):
        from knxplain.simulation.adapter.system1 import System1Adapter
        return System1Device, (System1Adapter,)


def run_status(app, snapshot):
    """(address, byte) of the family state resource (ApplicationRunStatus) with its captured value."""
    resource = rules_for(profile_for_application(app)).STATE_RESOURCE
    evidence = snapshot.get('application_state_evidence') or {}
    node = remote_resource(app, resource)
    location = _child(node, 'Location') if node is not None else None
    require(location is not None and location.get('AddressSpace') == 'StandardMemory'
            and evidence.get('resource') == resource, t("BCU1 state resource is missing in the mask or the capture"))
    return int(location.get('StartAddress')), bytes.fromhex(evidence['before'])[0]


class System1Device(System7Device):
    """The System 7 device model reduced to BCU1 memory: no LSMs, no properties, procedure-owned writes."""

    def __init__(self, context):
        super().__init__(context)
        app = context.source()[0]
        self.states = {}
        segments = writable_segments(app)
        self.segments = [(start, start + length) for start, length in segments]
        zero_uncaptured(self.memory.memory, segments)
        self.image_bytes = {address + i: b for address, _, data in memory_regions(self.image, context.SNAPSHOT_KINDS)
                            for i, b in enumerate(bytes.fromhex(data))}
        writes = procedure_writes(self.image['bound_load_plan']['operations'])
        self.image_writes = [(start, end) for start, end, inline in writes if inline is None]
        self.inline_writes = [(start, inline) for start, _, inline in writes if inline is not None]
        for start, inline in self.inline_writes:  # assumption: RAM the procedure clears starts as zero
            for address in range(start, start + len(inline)):
                self.memory.memory.setdefault(address, 0)
        address, value = run_status(app, self.original['source_snapshot'])
        self.memory.memory[address] = value

    def _mask_resources(self, app):
        return {}  # BCU1 pointers and identity are plain memory bytes

    def _property_controls(self, app):
        return False  # no load state machines

    def execute(self, r):
        require(r['service'] not in {'ReadProperty', 'Description', 'LoadEvent', 'WriteProperty'},
                t("BCU1 has no interface objects"))
        return super().execute(r)

    def _memory(self, r):
        """Writes the mask procedure owns: the image bytes inside one of its WriteMem ranges and a writable mask
        segment, or exactly the InlineData bytes of one of its WriteMem steps."""
        if r['service'] != 'MemoryWrite':
            return super()._memory(r)
        span = r['address'], r['address'] + r['count']
        require(self._owned(span, bytes(r['data'])), outside())
        self.memory.memory.update({r['address'] + i: b for i, b in enumerate(r['data'])})
        return b''

    def _owned(self, span, data):
        if (span_inside(span, self.image_writes) and span_inside(span, self.segments)
                and all(self.image_bytes.get(span[0] + i) == value for i, value in enumerate(data))):
            return True
        return any(start <= span[0] and span[1] <= start + len(inline)
                   and inline[span[0] - start:span[1] - start] == data for start, inline in self.inline_writes)
