"""Schneider 1.1.7 restore rehearsal, entirely in memory.

No bus imports, API endpoint or real-device adapter. The shared workflow uses
a strictly model-only adapter. Requests
include offline APCI/data byte round-trips. No TPDU/cEMI transport is used.
Archive v5 stays unchanged.
"""
from __future__ import annotations

import asyncio
import copy
import math
import time
from dataclasses import dataclass

from knxplain.transport import apdu as wire
from knxplain.downloads.runtime import PropertyDescription
from knxplain.downloads.candidate import archive_input
from knxplain.downloads.engine import SimulationError, require
from knxplain.configuration.crc import crc16_ccitt_augmented_register
from knxplain.configuration.mcb import parse_mcb_records
from knxplain.i18n import t


class SimulationDisconnected(SimulationError, ConnectionError):
    """Explicit model connection loss, distinct from a negative response."""


@dataclass(frozen=True)
class Fault:
    """Inject one response fault at a numbered occurrence of a service."""
    service: str
    occurrence: int = 1
    kind: str = 'reject'

    def __post_init__(self):
        require(type(self.occurrence) is int and self.occurrence > 0, 'Invalid fault occurrence')
        require(self.service in {'Connect', 'Disconnect', 'Identity', 'ObjectType', 'Description',
                                 'RestartModel', 'LoadEvent', 'ReadProperty', 'WriteProperty',
                                 'MemoryRead', 'MemoryWrite', 'UserMemoryRead', 'UserMemoryWrite'},
                'Unknown fault service')
        if self.kind in {'wrong_apci', 'wrong_count', 'trailing_bytes', 'reserved_bits'}:
            require(self.service in wire.SUPPORTED - wire.MEMORY_WRITES, 'Fault needs an APDU response')
        require(self.kind in {'reject', 'timeout', 'disconnect', 'wrong_target',
                             'short', 'corrupt', 'wrong_state', 'null_reference', 'timeout_after_apply',
                             'wrong_apci', 'wrong_count', 'trailing_bytes', 'reserved_bits'}, 'Unknown fault')


class SimulatedSystemBDevice:
    """Independent stateful System B device model; starts with no candidate bytes.

    The state machine is not tied to one product. The bare constructor starts from the fixture of the
    Schneider 1.1.7 (object types, program ids, eight PID27 records). A model of another product comes from
    its product data and capture, see SystemBDevice and SystemBReading. PID27 records use
    eight bytes; the peer computes CRCs from its memory when entering Loaded.
    Fresh allocation starts across 64 KiB to exercise both memory services.
    """
    mask_version = 0x07B0  # the historical Schneider 1.1.7 fixture; SystemBDevice takes its mask from the capture
    # Writable element arrays such as the 17B0 GroupAcknowledgeTable (object 1 PID 53), seeded by SystemBReading
    element_arrays: frozenset = frozenset()
    # Answer to the ETS security mode query (object type 17, PID 51): 'off', 'on' or 'unsupported' (no answer)
    security_mode = 'off'
    _SECURITY_ANSWERS = {'off': b'\0\0\0', 'on': b'\0\0\1'}

    def __init__(
        self,
        faults=(),
        *,
        bases=None,
        capacity=None,
        object_indices=None,
        transition_delay=0,
        stuck_transitions=False,
        memory_verify_mode=False,
        unloaded=False,
        manufacturer=0x0064,
        device_properties=None,
        free_authorize_level=None,
    ):
        require(
            type(transition_delay) in {int, float} and math.isfinite(transition_delay) and transition_delay >= 0,
            'Invalid transition delay',
        )
        self.transition_delay, self.stuck_transitions = transition_delay, stuck_transitions
        self.pending = {}
        require(type(memory_verify_mode) is bool, 'Invalid memory Verify Mode')
        self.requested_memory_verify_mode = memory_verify_mode
        self.device_control = 0
        self.object_indices = dict(object_indices or {i: i for i in range(1, 6)})
        require(
            set(self.object_indices) == set(range(1, 6)) and set(self.object_indices.values()) == set(range(1, 6)),
            'Invalid model object permutation',
        )
        self.object_types = {0: 0, **{self.object_indices[r]: t for r, t in {1: 1, 2: 2, 3: 9, 4: 3, 5: 4}.items()}}
        self.table_objects = {self.object_indices[i] for i in (1, 2, 3)}
        self.session_level = 15
        self.descriptions = {}
        for obj in range(6):
            self.descriptions[obj, 1] = (4, False, 1, 255)
        self.descriptions[0, 71] = (4, False, 6, 255)
        self.descriptions[0, 14] = (51, True, 1, 255)
        self.descriptions[0, 56] = (4, False, 1, 255)
        for ref, obj in self.object_indices.items():
            self.descriptions[obj, 5] = (0, True, 1, 255)
            self.descriptions[obj, 7] = (9, False, 1, 255)
            if ref in {4, 5}: self.descriptions[obj, 13] = (21, True, 1, 255)
            if ref != 5: self.descriptions[obj, 27] = (24, ref == 4, 8 if ref == 4 else 1, 255)
        self.capacity = capacity if capacity is not None else wire.APDUCapacity()
        require(type(self.capacity) is wire.APDUCapacity, 'Invalid APDU capacity context')
        self.faults = tuple(faults)
        self.bases = {
            self.object_indices[r]: b
            for r, b in (bases if bases is not None else {4: 0xFFFC, 3: 0x12000, 1: 0x13000, 2: 0x14000}).items()
        }
        require(type(unloaded) is bool and type(manufacturer) is int and 0 <= manufacturer <= 0xFFFF,
                'Invalid model program state')
        # A new device: every load state machine Unloaded, the program identity an empty program (number FFFF, FF)
        self.states = {i: 0 if unloaded else 1 for i in range(1, 6)}  # Loaded=1, Loading=2, Unloaded=0
        self.allocations = {}
        self.memory = {}
        program = bytes.fromhex('ffffff' if unloaded else '184110')
        self.properties = {
            (self.object_indices[4], 13, 1): manufacturer.to_bytes(2, 'big') + program,
            (self.object_indices[5], 13, 1): bytes(5),
        }
        self.properties[0, 56, 1] = b'\x00\x0f'  # Independent standard fixture, not path discovery.
        # The level A_Authorize with the free key gives (GVS 1.1.5: 0). None: the model knows no A_Authorize.
        require(free_authorize_level is None or type(free_authorize_level) is int and 0 <= free_authorize_level <= 15,
                'Invalid free access level')
        self.free_authorize_level = free_authorize_level
        # Properties of another product, from its evidence: {(ref, pid): ((pdt, writable, count, access), value)}.
        for (ref, pid), (description, value) in (device_properties or {}).items():
            obj = self.object_indices[ref] if ref else 0
            self.descriptions[obj, pid] = description
            self.properties[obj, pid, 1] = bytes(value)
        self.connected = False
        self.calls = []
        self.counts = {}

    @property
    def memory_verify_mode(self):
        return bool(self.device_control & 4)

    def close_connection(self):
        self.connected = False
        self.device_control &= ~4

    async def exchange(self, request):
        request = copy.deepcopy(request)
        self.calls.append(request)
        service = request['service']
        self.counts[service] = self.counts.get(service, 0) + 1
        fault = next((f for f in self.faults if f.service == service and f.occurrence == self.counts[service]), None)
        if fault and fault.kind == 'timeout':
            # No mutation here; timeout_after_apply separately models uncertain
            # completion. Neither case permits automatic replay.
            await asyncio.Future()
        if fault and fault.kind == 'disconnect':
            self.close_connection()
            raise SimulationDisconnected(t("Simulated connection lost"))
        if fault and fault.kind == 'reject':
            raise SimulationError(t("Simulated negative response"))
        wire_request = None
        dispatch_request = request
        if service in wire.SUPPORTED:
            wire_request = wire.encode_request(request, limit=self.capacity.request_limit)
            dispatch_request = wire.decode_request(wire_request, limit=self.capacity.request_limit)
            if dispatch_request['service'] == 'WriteProperty' and dispatch_request['property_id'] == 5:
                dispatch_request['service'] = 'LoadEvent'
        data = self._dispatch(dispatch_request)
        if fault and fault.kind == 'timeout_after_apply':
            await asyncio.Future()
        response = {**request, 'data': data}
        if fault:
            if fault.kind == 'wrong_target': response['object_index'] = 255
            elif fault.kind == 'short': response['data'] = data[:-1]
            elif fault.kind == 'corrupt': response['data'] = bytes([data[0] ^ 255]) + data[1:] if data else b'!'
            elif fault.kind == 'wrong_state': response['data'] = b'\x03'
            elif fault.kind == 'null_reference': response['data'] = bytes(4)
        if wire_request is not None:
            response_apdu = wire.encode_response(
                response, response['data'], limit=self.capacity.response_limit, verify_mode=self.memory_verify_mode
            )
            if fault and response_apdu is not None:
                if fault.kind == 'wrong_apci': response_apdu = bytes(2) + response_apdu[2:]
                elif fault.kind == 'wrong_count':
                    changed = bytearray(response_apdu)
                    pos = (
                        4
                        if service in {'ReadProperty', 'WriteProperty', 'LoadEvent', 'ObjectType'}
                        else (2 if service.startswith('User') else 1)
                    )
                    changed[pos] ^= 0x10 if pos == 4 else 1
                    response_apdu = bytes(changed)
                elif fault.kind == 'trailing_bytes': response_apdu += b'\x00'
                elif fault.kind == 'reserved_bits': response_apdu = bytes([response_apdu[0] | 4]) + response_apdu[1:]
            response['_apdu'] = {'request_hex': wire_request.hex(),
                                 'response_hex': response_apdu.hex() if response_apdu is not None else None}
        return response

    def _authorize(self, obj, pid, start, count, write=False):
        pdt, writable, capacity, access = self.descriptions[obj, pid]
        desc = PropertyDescription(obj, pid, 1, pdt, writable, capacity, access >> 4, access & 15)
        desc.authorize(start, count, write=write, level=self.session_level)
        return desc

    def _write_elements(self, obj, pid, start, count, data, width):
        """An element array written from `start` on while its object is Loading; the array ends with the write."""
        require(self.states[obj] == 2 and start == 1, 'Property write outside Loading')
        require(len(data) == count * width, 'Property data width mismatch')
        for key in [k for k in self.properties if k[:2] == (obj, pid)]:
            del self.properties[key]
        for n in range(count):
            self.properties[obj, pid, n + 1] = data[n * width:(n + 1) * width]
        return data

    def _complete_mcb(self, obj):
        """Peer-side model only: CRCs come from allocated device memory."""
        if obj not in self.allocations:
            return
        _, memory = self.allocations[obj]
        # A table, or an object whose plan wrote no PID 27: the device makes one record over the whole memory
        # (GVS 1.1.5, ETS log: 000024000033dc47 for the application program).
        if obj in self.table_objects or not any(key[:2] == (obj, 27) for key in self.properties):
            self.properties[obj, 27, 1] = len(memory).to_bytes(4, 'big') + b'\0\xff\0\0'
        entries = sorted((key[2], data) for key, data in self.properties.items() if key[:2] == (obj, 27))
        require([start for start, _ in entries] == list(range(1, len(entries) + 1)), 'Invalid model MCB indices')
        cursor = 0
        for start, data in entries:
            record = parse_mcb_records(data, count=1)[0]
            require(record.size > 0 and cursor + record.size <= len(memory), 'Model MCB outside memory')
            checksum = crc16_ccitt_augmented_register(bytes(memory[cursor:cursor + record.size]))
            self.properties[obj, 27, start] = data[:6] + checksum.to_bytes(2, 'big')
            cursor += record.size
        require(cursor == len(memory), 'Model MCB coverage mismatch')

    def _dispatch(self, r):
        for obj, (target, ready) in list(self.pending.items()):
            if not self.stuck_transitions and time.monotonic() >= ready:
                if target == 1:
                    self._complete_mcb(obj)
                self.states[obj] = target
                del self.pending[obj]
        service = r['service']
        if service == 'Connect':
            require(not self.connected, 'Already connected')
            self.device_control &= ~4
            self.connected = True
            return b''
        if service == 'Disconnect':
            self.close_connection()
            return b''
        require(self.connected, 'Not connected')
        if service == 'Identity':
            return self.mask_version.to_bytes(2, 'big') + self.properties[self.object_indices[4], 13, 1]
        if service == 'Authorize':  # A_Authorize with the free key, only when the model names the level
            require(self.free_authorize_level is not None, 'Unknown service')
            self.session_level = self.free_authorize_level
            return bytes([self.free_authorize_level])
        if service == 'SecurityModeRead':
            require(self.security_mode in {*self._SECURITY_ANSWERS, 'unsupported'}, 'Invalid model security mode')
            if self.security_mode == 'unsupported':
                raise SimulationError(t("Model device does not answer the security mode query"))
            return self._SECURITY_ANSWERS[self.security_mode]  # return code 0 and two data bytes
        if service == 'Description':
            obj, pid = r['object_index'], r['property_id']
            if (obj, pid) not in self.descriptions: return bytes([obj, pid, 1, 0, 0, 0, 0])
            pdt, writable, count, access = self.descriptions[obj, pid]
            return bytes([obj, pid, 1, pdt | (128 if writable else 0)]) + count.to_bytes(2, 'big') + bytes([access])
        if service == 'RestartModel':
            absent_pei = (
                self.object_indices[5] if self.properties.get((self.object_indices[5], 13, 1)) == bytes(5) else None
            )
            require(all(s == 1 for obj,s in self.states.items() if obj != absent_pei), 'Restart before Loaded')
            self.close_connection()
            return b''
        if service == 'LoadEvent':
            obj, event = r['object_index'], r['data']
            require(len(event) == 10, 'Wrong event width')
            self._authorize(obj, 5, 1, 1, write=True)
            command = event[0]
            if command == 4:
                self.states[obj] = 4 if self.transition_delay or self.stuck_transitions else 0
                if self.states[obj] == 4: self.pending[obj] = (0, time.monotonic() + self.transition_delay)
                self.allocations.pop(obj, None)
            elif command == 1:
                if self.states[obj] not in {0, 1, 2}: return bytes([self.states[obj]])
                self.states[obj] = 2
            elif command == 3:
                if event[1] != 11: return bytes([self.states[obj]])
                if self.states[obj] != 2: return bytes([self.states[obj]])
                self.allocations.pop(obj, None)
                size = int.from_bytes(event[2:6], 'big')
                base = self.bases[obj]
                if not (0 < base and 0 < size and base + size <= 0x100000 and
                        all(base + size <= b or b + len(raw) <= base for b, raw in self.allocations.values())):
                    self.states[obj] = 3
                    return b'\x03'
                # Management Procedures §3.31.3.4: mode 0 preserves physical bytes.
                contents = (
                    bytearray([event[7]]) * size
                    if event[6] & 1
                    else bytearray(self.memory.get(base + i, 0) for i in range(size))
                )
                self.memory.update({base+i: value for i, value in enumerate(contents)})
                self.allocations[obj] = (base, contents)
            elif command == 2:
                if self.states[obj] != 2: return bytes([self.states[obj]])
                if not self.transition_delay and not self.stuck_transitions:
                    self._complete_mcb(obj)
                self.states[obj] = 5 if self.transition_delay or self.stuck_transitions else 1
                if self.states[obj] == 5: self.pending[obj] = (1, time.monotonic() + self.transition_delay)
            else:
                return bytes([self.states[obj]])  # Unknown events are ignored by new implementations.
            return bytes([self.states[obj]])
        if service in {'ReadProperty', 'WriteProperty'}:
            obj, pid, start, count = (r[k] for k in ('object_index', 'property_id', 'start_index', 'count'))
            desc = self._authorize(
                obj,
                pid,
                start,
                1 if start == 0 and service == 'ReadProperty' else count,
                write=service == 'WriteProperty',
            )
            if service == 'ReadProperty' and start == 0:
                counted = pid == 27 or (obj, pid) in self.element_arrays
                size = (
                    len(self.object_types)
                    if pid == 71
                    else (len([k for k in self.properties if k[:2] == (obj, pid)]) if counted else 1)
                )
                return size.to_bytes(2, 'big')
            if service == 'WriteProperty':
                if (obj, pid) == (0, 14):
                    require(start == count == 1 and len(r['data']) == 1, 'Invalid Device Control write')
                    self.device_control = r['data'][0]
                    return r['data']
                if (obj, pid) in self.element_arrays:
                    return self._write_elements(obj, pid, start, count, r['data'], desc.width)
                require(self.states[obj] == 2 and count == 1 and pid in {13, 27}, 'Property write outside Loading')
                require(len(r['data']) == count * desc.width, 'Property data width mismatch')
                self.properties[obj, pid, start] = r['data']
                return r['data']
            if pid == 1: return self.object_types[obj].to_bytes(2, 'big')
            if (obj, pid) == (0, 14): return bytes([self.device_control])
            if pid == 71:
                return b''.join(self.object_types[j].to_bytes(2, 'big') for j in range(start - 1, start - 1 + count))
            if pid == 5: return bytes([self.states[obj]])
            if pid == 7: return self.allocations.get(obj, (0, b''))[0].to_bytes(4, 'big')
            return b''.join(self.properties[obj, pid, j] for j in range(start, start + count))
        if service in {'MemoryWrite', 'UserMemoryWrite', 'MemoryRead', 'UserMemoryRead'}:
            address, count = r['address'], r['count']
            require(0 < count <= (63 if service.startswith('Memory') else 15)
                    and (address < 65536) == service.startswith('Memory'), 'Wrong memory service')
            require(address >= 65536 or address + count <= 65536, 'Memory request crosses 64 KiB')
            matches = [(obj, base, raw) for obj, (base, raw) in self.allocations.items()
                       if base <= address and address + count <= base + len(raw)]
            require(len(matches) == 1, 'Memory access outside allocation')
            obj, base, raw = matches[0]
            if service.endswith('Write'):
                require(self.states[obj] == 2 and len(r['data']) == count, 'Memory write outside Loading')
                raw[address-base:address-base+count] = r['data']
                self.memory.update({address+i: value for i, value in enumerate(r['data'])})
                return bytes(raw[address-base:address-base+count]) if self.memory_verify_mode else b''
            return bytes(raw[address-base:address-base+count])
        raise SimulationError(t("Unsupported simulation service"))


def simulation_input(raw):
    return archive_input(raw)
