"""Shared, bounded download workflow with explicit execution profile gates.

The adapter supplies semantic management exchanges and raw APCI/data evidence.
No bus imports or real transport are provided. Model configuration and fault
accounting belong to the simulator wrapper, never to this workflow. Archive
verification remains the caller's responsibility (simulation_input verifies it).
The legacy Schneider path stays unchanged-only. A separate typed capability
admits the fingerprinted local virtual fixture and its strictly bound adapter;
it verifies the complete candidate before any connection.
PartialExecution additionally admits reproduced partial candidates on those
strictly local model adapters; observations are re-read before mutations.
A real native execution may carry its own partial selection; it validates
approval, adapter, candidate and contract itself.
"""
from __future__ import annotations

import asyncio
import copy
import math
from dataclasses import dataclass, field

from knxplain.devices.security_mode import security_state
from knxplain.i18n import t
from knxplain.downloads.adapter.protocol import DownloadAdapter
from knxplain.downloads.markers import accepted_after_restart
from knxplain.downloads.plan import encode_load_event, delay_milliseconds, progress_context, MAX_RECIPE_DELAY_MS
from knxplain.downloads.resources import (
    plan_relative_transfer,
    masked_memory_requests,
    merge_masked_data,
    write_mask,
    memory_control_requests,
)
from knxplain.transport import apdu as wire
from knxplain.transport.apdu import PropertyDescriptionProblem, PropertyReadRefused
from knxplain.downloads.runtime import PropertyDescription, WaitPolicy, probe_pid56, snapshot_identity
from knxplain.downloads.system_b import (
    RelativeBaseCache,
    prepare_mcb_plan,
    mcb_ranges,
    validate_loaded_mcb,
    validate_mcb_stamp,
)


# Task controls act only through the archive context of an offline execution
TASK_CONTROLS = frozenset({'LdCtrlTaskSegment', 'LdCtrlTaskPtr', 'LdCtrlTaskCtrl1', 'LdCtrlTaskCtrl2'})


@dataclass
class _PlanChecks:
    """State of the offline operation checks: a validation runtime image, allocation sizes, the total delay and
    the property declarations of the current session."""
    image: object
    sizes: dict = field(default_factory=dict)
    delay_total: int = 0
    declarations: dict = field(default_factory=dict)


class SimulationError(ValueError):
    """Rejected workflow/model invariant; historical public exception name."""


def require(condition, message):
    if not condition:
        raise SimulationError(message)


def last_written(requests):
    """Memory writes for the final check with the last value written to each byte; a write whose bytes all were
    written again later is dropped (BCU2: 269 gets 00, later FF)."""
    latest, last = {}, {}
    for n, r in enumerate(requests):
        for i, value in enumerate(bytes.fromhex(r['data_hex'])):
            latest[r['address'] + i], last[r['address'] + i] = value, n
    result = []
    for n, r in enumerate(requests):
        addresses = range(r['address'], r['address'] + r['count'])
        if all(last[a] > n for a in addresses):
            continue
        data = bytes(latest[a] for a in addresses).hex()
        result.append(
            {**r, 'data_hex': data, **({'expected_readback_hex': data} if 'expected_readback_hex' in r else {})}
        )
    return result


# Properties the workflow reads and interprets itself: object type, load state, table reference, program id, MCB
INTERPRETED_PIDS = frozenset({1, 5, 7, 13, 27})

# restore: the device holds a program (Loaded). first_programming: a new device, every load state machine Unloaded.
OPERATING_CASES = frozenset({'restore', 'first_programming'})


def _require_simulation_only(adapter, *contexts):
    """In this phase a first programming runs only on the in-memory simulator, never on a real or archive context."""
    from knxplain.simulation.adapter.simulator import SimulatorAdapter
    if type(adapter) is not SimulatorAdapter or any(c is not None for c in contexts):
        # i18n-ok: a caller bug, no interface path builds this
        raise RuntimeError('First programming runs only on the in-memory simulator in this phase')  # i18n-ok


class DownloadWorkflow:
    def __init__(self, image, adapter: DownloadAdapter, timeout, *, contract=None,
                 capacity=None, memory_verify_mode=False, wait_policy=None,
                 virtual_context=None, partial_context=None, archive_context=None, operating_case='restore'):
        require(type(timeout) in {int, float} and math.isfinite(timeout) and timeout > 0, 'Invalid timeout')
        require(type(memory_verify_mode) is bool, 'Invalid memory Verify Mode')
        require(operating_case in OPERATING_CASES, 'Unknown operating case')
        self.first_programming = operating_case == 'first_programming'
        if self.first_programming:
            _require_simulation_only(adapter, virtual_context, partial_context, archive_context)
        # First programming: the identities come from the plan in preflight; the initial states are checked once.
        self.target_identity, self.identity_write, self.initial_states_checked = None, None, False
        self.unload_only = frozenset()  # set in preflight, first programming only
        self.virtual_context = virtual_context
        self.partial_context = partial_context
        self.archive_context = archive_context
        self.absolute_requests = []
        self.runtime_task_events = {}
        self.explicit_reconnects = set()
        self.error_maps = []
        self.partial_baseline, self.partial_identities = {}, {}
        self.identity = None if self.first_programming else snapshot_identity(image['source_snapshot'])
        self.contract = copy.deepcopy(contract)
        self.wait_policy = wait_policy if wait_policy is not None else WaitPolicy()
        require(type(self.wait_policy) is WaitPolicy, 'Invalid wait policy')
        self.capacity = capacity if capacity is not None else wire.APDUCapacity()
        require(type(self.capacity) is wire.APDUCapacity, 'Invalid APDU capacity context')
        self.memory_verify_mode = memory_verify_mode
        self.objects, self.descriptions = {}, {}
        self.declared_descriptions = {}
        from knxplain.downloads.runtime_image import RuntimeImage
        self.runtime_image = RuntimeImage()
        # Assumed access level of the session. A read-only workflow sets None: the device decides on reads.
        self.session_level = 15
        # A read-only workflow reports the state of the second program instead of requiring it to be Loaded.
        self.observe_second_program = False
        self.base_cache = RelativeBaseCache()
        self.mcb_stamps = {}
        self.image, self.adapter, self.timeout = copy.deepcopy(image), adapter, timeout
        self._connection_attempted = False
        self._started = False
        self.report = {
            'format': 'knxplain-download-workflow',
            'version': 6,
            'address': image['address'],
            'image_sha256': image['sha256'],
            'request_deadline_seconds': timeout,
            'success': False,
            'apdu_capacity': {
                **vars(self.capacity),
                'source': 'explicit_adapter_context',
                'units': 'APCI/data bytes including two APCI octets',
            },
            'property_reads': [],
            'runtime_objects': [],
            'property_descriptions': [],
            'state_waits': [],
            'state_wait_policy': {
                **vars(self.wait_policy),
                'normative_transition_deadline': self.wait_policy.normative_transition_deadline,
            },
            'memory_verify_mode': self.memory_verify_mode,
            'mcb_crc_owner': contract.get('mcb_crc_owner') if contract else None,
            'mcb_recipe_preparations': [],
            'device_mcb_stamps': [],
            'base_cache_events': [],
            'completion_policy': {
                'loaded_state_required': True,
                'positive_restart_ping_required': False,
                'reconnect_identity_and_readback': 'KNXplain local stricter policy',
            },
            'verify_mode_checks': [],
            'spec_conformant': False,
            'specification_blockers': ['CONNECTION-001', 'APDU-CAP-001', 'IMAGE-001', 'MEMORY-MODE-001'],
            'written': False,
            'download_ready': False,
            'restore_ready': False,
            'rollback_guaranteed': False,
            'mutation_attempted': False,
            'state_uncertain': False,
            'completed_operations': [],
            'trace': [],
            'bytes_verified': 0,
            'read_image_properties': [],
            'error': None,
        }
        self.allocations, self.transfers, self.written_properties = {}, [], {}
        self.index = None

    async def call(self, service, expected=None, *, element_width=None, **fields):
        request = {'service': service, **fields}
        entry = {'operation_index': self.index, **request}
        entry = {k: (v.hex() if isinstance(v, bytes) else v) for k, v in entry.items()}
        self.report['trace'].append(entry)
        # Invalidate before handing off a possibly effective operation, including
        # timeouts after delivery. Never carry a base across a new session.
        if service == 'LoadEvent':
            self.base_cache.invalidate(fields['object_index'])
            self.mcb_stamps.pop(fields['object_index'], None)
            self.report['base_cache_events'].append({'operation_index': self.index,
                'action': 'invalidate', 'object_index': fields['object_index']})
        elif service in {'Connect', 'Disconnect', 'Restart'}:
            self.declared_descriptions.clear()
            self.base_cache.invalidate()
            self.report['base_cache_events'].append(
                {'operation_index': self.index, 'action': 'clear', 'service': service}
            )
        if service in {'LoadEvent', 'WriteProperty', 'MemoryWrite', 'UserMemoryWrite', 'Restart'}:
            self.report['mutation_attempted'] = True
        if service == 'Connect':
            # Even a lost Connect response may have opened the remote session.
            self._connection_attempted = True
            if self.session_level is not None:
                self.session_level = 15  # an authorization lasts one connection only
        try:
            if service in wire.SUPPORTED:
                entry['apdu'] = {
                    'request_hex': wire.encode_request(request, limit=self.capacity.request_limit).hex(),
                    'response_hex': None,
                    'response_expected': service not in wire.MEMORY_WRITES or self.memory_verify_mode,
                }
            response = await asyncio.wait_for(self.adapter.exchange(copy.deepcopy(request)), self.timeout)
            response = copy.deepcopy(response)
            apdu = response.pop('_apdu', None)
            require((apdu is not None) == (service in wire.SUPPORTED), 'Missing or unexpected APDU exchange')
            if apdu is not None:
                require(apdu['request_hex'] == entry['apdu']['request_hex'], 'Adapter request APDU mismatch')
                entry['apdu'].update(apdu)
                packet = bytes.fromhex(apdu['response_hex']) if apdu['response_hex'] is not None else None
                desc = self.descriptions.get((request.get('object_index'), request.get('property_id')))
                width = element_width if element_width is not None else desc.width if desc else None
                if service == 'ObjectType': width = 2
                response['data'] = wire.decode_response(
                    request,
                    packet,
                    element_width=width,
                    limit=self.capacity.response_limit,
                    verify_mode=self.memory_verify_mode,
                )
            require({k: v for k, v in response.items() if k != 'data'} ==
                    {k: v for k, v in request.items() if k != 'data'}, 'Response target/service mismatch')
            data = response['data']
            require(isinstance(data, bytes), 'Invalid response data')
            if expected is not None: require(data == expected, 'Response/readback mismatch')
            if service in {'Disconnect', 'Restart'}:
                self._connection_attempted = False
            entry['response_hex'] = data.hex()
            return data
        except (Exception, asyncio.CancelledError) as error:
            entry['error'] = type(error).__name__ + ': ' + str(error)
            raise

    def _authorize(self, desc, start, count, *, write=False):
        """Reads and writes use the session level: 15 until A_Authorize names it, None (unknown) in read-only runs."""
        desc.authorize(start, count, write=write, level=self.session_level)

    def _plan_reloads(self, ref):
        """The bound plan unloads, loads and completes this load state machine itself."""
        names = {op['operation'] for op in self.image['bound_load_plan']['operations']
                 if op['attributes'].get('LsmIdx') == str(ref)}
        return {'LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted'} <= names

    async def authorize_session(self):
        """A_Authorize with the public free key once per connection, when the adapter offers it (A4, 1.1.7).

        The answer is the level an unauthorized session has; no other key exists here. Without an answer the
        adapter fails and the run stops before any write.
        """
        if not getattr(self.adapter, 'free_authorize', False):
            return
        level = (await self.call('Authorize'))[0]
        require(0 <= level <= 15, 'Invalid access level in A_Authorize response')
        self.session_level = level
        self.report['session_access_level'] = {'source': 'a_authorize_free_key', 'level': level}

    async def prop(self, obj, pid, start=1, count=1, expected=None):
        desc = self.descriptions[obj, pid]
        self._authorize(desc, start, count)
        width = 2 if start == 0 else desc.width
        requests = wire.property_read_requests(obj, pid, start, count, element_width=width, capacity=self.capacity)
        if expected is not None:
            require(len(expected) == width * count, 'Expected property data width mismatch')
        record = {'operation_index': self.index, 'object_index': obj, 'property_id': pid,
                  'start_index': start, 'count': count, 'element_width': width,
                  'chunks': len(requests), 'completed': False}
        self.report['property_reads'].append(record)
        parts = []
        for request in requests:
            offset = (request['start_index'] - start) * width
            size = request['count'] * width
            expected_part = expected[offset:offset+size] if expected is not None else None
            parts.append(await self.call('ReadProperty', expected_part, element_width=width,
                                         **{k: v for k, v in request.items() if k != 'service'}))
        data = b''.join(parts)
        require(len(data) == count * width, 'Incomplete logical property read')
        record['completed'] = True
        if pid == 7 and start == count == 1:
            self.base_cache.observe(obj, data)
        return data

    async def describe(self, obj, pid):
        raw = await self.call('Description', object_index=obj, property_id=pid)
        desc = PropertyDescription.parse(raw)
        require((desc.object_index, desc.property_id) == (obj, pid), 'Description target mismatch')
        self.descriptions[obj, pid] = desc
        self.report['property_descriptions'].append({'operation_index': self.index, **vars(desc)})
        return desc

    def _check_datatype(self, ref, obj, pid, desc, expected):
        """The device describes the property like the mask contract. A different datatype code of the same element
        width is accepted and recorded only for a property the plan writes as image bytes (LdCtrlWriteProp) and the
        workflow never interprets. Example (A5 Step 3): Resources 4.3.3 and mask 07B0 give PID_MAX_RETRY_COUNT as
        PDT_GENERIC_01, Busch-Jaeger 1.1.11 describes it as PDT_UNSIGNED_CHAR. PDT_CONTROL never counts.
        A runtime entry (first programming, read-only comparison the mask does not list) takes the device's datatype
        when the element width matches."""
        if expected.get('runtime'):
            require(self.first_programming and desc.width == expected['width'] and desc.pdt != 0,
                    'Runtime described property conflicts with the plan')
            self.report.setdefault('runtime_descriptions', []).append(
                {'object_index': obj, 'property_id': pid, 'device_pdt': desc.pdt, 'width': desc.width})
            return
        if desc.pdt == expected['pdt'] and desc.width == expected['width']:
            return
        written_bytes = pid not in INTERPRETED_PIDS and any(
            op['operation'] == 'LdCtrlWriteProp' and op.get('property_request', {}).get('object_index') == ref
            and op['property_request']['property_id'] == pid for op in self.image['bound_load_plan']['operations'])
        require(written_bytes and desc.width == expected['width'] and 0 not in (desc.pdt, expected['pdt']),
                'Property datatype conflicts with profile/model contract')
        self.report.setdefault('declared_descriptions', []).append(
            {'object_index': obj, 'property_id': pid, 'declared_pdt': expected['pdt'], 'device_pdt': desc.pdt})

    async def probe_target_capacity(self):
        # Explicit diagnostic only; configured rehearsal budgets are not
        # silently relabelled as a discovered complete path capability.
        result = await probe_pid56(self.call, timeout=self.timeout, level=self.session_level)
        self.report.setdefault('target_capacity_probes', []).append(vars(result))
        return result

    async def discover(self, *, authorize_writes=True):
        # Bootstrap only standardized IO_LIST/PID_OBJECT_TYPE semantics. All
        # transfer properties are described and checked before any load event.
        previous = dict(self.objects)
        self.descriptions.clear()
        if self.archive_context is not None and hasattr(self.archive_context, 'discover_objects'):
            mapping = await self.archive_context.discover_objects(self)
        else:
            mapping = await self.io_list_mapping()
        require(len(set(mapping.values())) == len(mapping), 'Aliased runtime objects')
        require(not previous or mapping == previous, 'Runtime mapping changed after reconnect')
        self.objects = mapping
        self.report['runtime_objects'].append({'operation_index': self.index, 'mapping': dict(mapping),
                                               'master_data_sha256': self.contract['master_data_sha256']})
        for (ref, pid), expected in sorted(self.contract['properties'].items()):
            obj = mapping[ref]
            desc = await self.describe(obj, pid)
            self._check_datatype(ref, obj, pid, desc, expected)
            self._authorize(desc, 1, 1)
            if pid == 5:
                require(desc.max_count == 1, 'Invalid load-control description')
                if authorize_writes: self._authorize(desc, 1, 1, write=True)
            if pid == 1: await self.prop(obj, pid, expected=self.contract['types'][ref].to_bytes(2, 'big'))
        for op in self.image['bound_load_plan']['operations']:
            if 'property_request' in op:
                r = op['property_request']
                self._authorize(
                    self.descriptions[mapping[r['object_index']], r['property_id']],
                    r['start_index'],
                    r['count'],
                    write=authorize_writes and op['operation'] == 'LdCtrlWriteProp',
                )
        if self.first_programming:
            return await self._first_programming_states(mapping)
        for ref,obj in mapping.items():
            if ref not in self.contract['lsms']:continue
            # An absent AP2 is evaluated separately by partial preliminaries;
            # it need not be Loaded merely because its interface object exists.
            second_program = self.contract['types'][ref] == 4
            # A4 (1.1.7): AP2 may be Unloaded when the plan itself unloads, loads and completes it, as ETS does.
            observed = second_program and (self.partial_context is not None or self.observe_second_program
                                           or self._plan_reloads(ref))
            expected = None if observed else b'\x01'
            if self.archive_context is not None:
                state = await self.archive_context.state(self, obj)
                require(expected is None or state == expected, 'Unexpected initial load state')
            else:
                state = await self.prop(obj, 5, expected=expected)
            if observed and (self.observe_second_program or state != b'\x01'):
                self.report.setdefault('state_observations', []).append(
                    {'object_index': obj, 'object_type': 4, 'state_hex': state.hex(), 'required_loaded': False})

    async def _first_programming_states(self, mapping):
        """A new device is Unloaded before the first load event; at a later connection it must be Loaded."""
        initial = not self.initial_states_checked
        for ref, obj in mapping.items():
            if ref not in self.contract['lsms']:
                continue
            state = await self.prop(obj, 5)
            require(state == (b'\x00' if initial or ref in self.unload_only else b'\x01'),
                    'Unexpected initial load state' if initial else 'Unexpected load state')
        self.initial_states_checked = True

    def _first_programming_identities(self):
        """Identity before: the empty program (number FFFF, version FF) of the manufacturer. After: the PID 13
        the plan writes to the application program. The mask is that of the product (image mask_version)."""
        from knxplain.downloads.property_transfers import data_bytes
        writes = [op for op in self.image['bound_load_plan']['operations'] if op['operation'] == 'LdCtrlWriteProp'
                  and op['property_request']['property_id'] == 13
                  and self.contract['types'].get(op['property_request']['object_index']) == 3]
        require(len(writes) == 1, 'First programming needs exactly one program identity write')
        program, mask = data_bytes(writes[0]), self.image.get('mask_version')
        require(len(program) == 5 and type(mask) is int and 0 <= mask <= 0xFFFF, 'Invalid first programming identity')
        self.identity = mask.to_bytes(2, 'big') + program[:2] + b'\xff\xff\xff'
        self.target_identity, self.identity_write = mask.to_bytes(2, 'big') + program, writes[0]['index']

    async def verify_security_mode(self):
        """ETS VerifySecurityModeAsync (LoadDeviceTask.cs:29752, 29839) for secure-capable products: the plain
        connection reads PID_SECURITY_MODE and continues only with security off. No key is ever tried."""
        if self.image.get('security_mode_required') is None:
            return
        require(self.image['security_mode_required'] == 'off', 'Unsupported security mode requirement')
        data = await self.call('SecurityModeRead')
        state = security_state(data[0], data[1:])
        self.report.setdefault('security_mode_checks', []).append(
            {'operation_index': self.index, 'return_code': data[0], 'data_hex': data[1:].hex(), 'state': state})
        require(
            state != 'on', t("Secure active: the device reports a security mode that is switched on, no write access.")
        )
        require(state == 'off', t("Security state unknown: the device does not report that Secure is switched off."))

    async def io_list_mapping(self):
        """Profile reference -> object index from the device IO list (PID_IO_LIST of object 0) and the contract types.
        A device that describes PID_IO_LIST as absent gives the same list through PID 1 (A5 Step 3, 1.1.11)."""
        from knxplain.downloads.targets import runtime_mapping
        try:
            desc = await self.describe(0, 71)
        except PropertyDescriptionProblem:
            return runtime_mapping(await self.object_type_scan(), self.contract)
        require(desc.pdt == 4 and desc.width == 2 and desc.max_count <= 256, 'Unsupported IO list description')
        count = int.from_bytes(await self.prop(0, 71, start=0), 'big')
        require(0 < count <= min(desc.max_count, 256), 'Invalid IO list count')
        raw = await self.prop(0, 71, start=1, count=count)
        return runtime_mapping([int.from_bytes(raw[i:i+2], 'big') for i in range(0, len(raw), 2)], self.contract)

    async def object_type_scan(self):
        """PID 1 at index 0, 1, 2 ... until the device refuses the read: the object list without PID_IO_LIST."""
        types = []
        for index in range(256):
            try:
                types.append(int.from_bytes(await self.call('ObjectType', object_index=index), 'big'))
            except PropertyReadRefused:
                break
        require(types and types[0] == 0, 'Object 0 is not the device object')
        return types

    async def refresh_object_types(self):
        """Invalidate only object-type resolution; do not demand Loaded mid-load."""
        if self.archive_context is not None and hasattr(self.archive_context, 'discover_objects'):
            mapping = await self.archive_context.discover_objects(self)
        else:
            mapping = await self.io_list_mapping()
        require(mapping == self.objects, 'Runtime mapping changed inside session')
        await self.call('Identity', self.identity)
        self.report.setdefault('object_cache_events', []).append(
            {'operation_index': self.index, 'mapping': dict(mapping)}
        )

    @property
    def device_control(self):
        """False only for an execution whose device has no Device Control property (BCU1: no interface objects)."""
        return self.archive_context is None or self.archive_context.device_control

    async def establish_verify_mode(self):
        """MP §§3.16/3.19; RES §4.2.14.7. Confirmation is a local stricter rule."""
        if not self.device_control:
            return await self.check_verify_mode()
        desc = await self.describe(0, 14)
        require(desc.pdt in {17, 51} and desc.max_count == 1, 'Invalid Device Control description')
        self._authorize(desc, 1, 1)
        current = await self.prop(0, 14)
        # A fresh connection must start with Verify Mode disabled. Do not hide
        # an unexpected mode by clearing it and continuing a download.
        require(not current[0] & 4, 'Verify Mode unexpectedly active on new connection')
        if self.memory_verify_mode:
            self._authorize(desc, 1, 1, write=True)
            updated = bytes([current[0] | 4])
            await self.call('WriteProperty', updated, object_index=0, property_id=14,
                            start_index=1, count=1, data=updated)
            await self.prop(0, 14, expected=updated)
        await self.check_verify_mode()

    async def check_verify_mode(self):
        if not self.device_control:
            require(not self.memory_verify_mode, 'Memory Verify Mode needs the Device Control property')
            self.report['verify_mode_checks'].append({'operation_index': self.index, 'device_control_hex': None,
                                                      'enabled': False})
            return
        current = await self.prop(0, 14)
        require(bool(current[0] & 4) == self.memory_verify_mode, 'Verify Mode state differs from selected procedure')
        self.report['verify_mode_checks'].append({'operation_index': self.index,
            'device_control_hex': current.hex(), 'enabled': self.memory_verify_mode})

    async def wait_state(self, obj, expected, initial, intermediate, *, clock=None):
        clock = asyncio if clock is None else clock
        record = {'operation_index': self.index, 'object_index': obj, 'expected': expected,
                  'observed': [initial.hex()], 'completed': False}
        self.report['state_waits'].append(record)
        require(len(initial) == 1 and initial[0] in intermediate | {expected}, 'Unexpected load-event state')
        archive=getattr(self,'archive_context',None)
        if archive is not None and archive.memory_mapped:
            record['procedure']='DMP_LoadStateMachineWrite_RCo_Mem'
            # The initial value already came from the mandatory memory read.
            # §3.31.2 permits at most three state reads in this procedure.
            if initial[0]==expected:
                record['completed']=True
                return
            for _ in range(2):
                await clock.sleep(self.wait_policy.interval)
                current=await archive.state(self,obj)
                record['observed'].append(current.hex())
                require(len(current)==1 and current[0] in intermediate|{expected},'Unexpected System7 state')
                if current[0]==expected:
                    record['completed']=True
                    return
            raise SimulationError(t("The System 7 state is not confirmed after three memory reads."))
        # One deadline spans every read and sleep, including a slow response.
        deadline = clock.get_running_loop().time() + self.wait_policy.timeout
        async with clock.timeout(self.wait_policy.timeout):
            for _ in range(self.wait_policy.max_polls):
                current = await self.prop(obj, 5)
                record['observed'].append(current.hex())
                require(
                    len(current) == 1 and current[0] in intermediate | {expected}, 'Unexpected load state while waiting'
                )
                if current[0] == expected:
                    record['completed'] = True
                    return
                await clock.sleep(self.wait_policy.interval)
            if self.wait_policy.normative_transition_deadline:
                # A poll budget cannot turn a slow transition into an early error.
                await clock.sleep(max(0, deadline - clock.get_running_loop().time()))
        raise SimulationError(t("The state poll count is used up (accelerated model timing)."))

    def _require_fixture_restore(self):
        """The context-free route targets the simulated Schneider 1.1.7 fixture.

        Only its unchanged restore image is accepted. Other devices, including
        virtual candidates, must supply their own validated execution context.
        """
        from knxplain.configuration.image import IMAGE_VERSION
        image = self.image
        require(image['version'] == IMAGE_VERSION and image['address'] == '1.1.7'
                and image['source_snapshot']['mask'] == '0x07B0'
                and image['source_snapshot']['program'] == {'manufacturer': 100, 'number': 6209, 'version': 16},
                'Unsupported fixture')
        require(not image['parameters'] and not image['changes'], 'Only unchanged restore candidates supported')

    def _real_partial(self):
        """A real native execution with a partial selection (programming.backend): the selection is its own."""
        from knxplain.programming.execution_registry import real_executions
        return (self.partial_context is not None and type(self.archive_context) in real_executions()
                and getattr(self.archive_context, 'download_mode', 'full') == self.partial_context.mode)

    def _validate_archive_context(self):
        from knxplain.programming.execution_registry import native_executions, real_executions

        require(
            type(self.archive_context) in native_executions()
            and (self.partial_context is None or self._real_partial())
            and self.virtual_context is None
            and (not self.archive_context.memory_mapped or not self.memory_verify_mode),
            'Invalid native execution context',
        )
        self.identity=self.archive_context.validate(self.image,self.adapter,self.contract)
        self.report.update(simulation_only=type(self.archive_context) not in real_executions(),hardware_verified=False,
            native_profile_kind=self.archive_context.native_profile_kind)

    def _validate_partial_context(self):
        """The simulator path validates the partial capability itself; a real execution has already validated its
        approval, adapter, candidate and contract and must hold the very same partial candidate."""
        from knxplain.downloads.partial import PartialExecution
        from knxplain.downloads.partial_runtime import validate_template
        require(type(self.partial_context) is PartialExecution and self.virtual_context is None,
                'Invalid partial execution context')
        if self._real_partial():
            require(self.partial_context.candidate() == self.image and self.partial_context.contract() == self.contract,
                    'Real partial candidate changed')
        else:
            self.partial_context.validate(self.image, self.adapter, self.contract)
        validate_template(self)

    def preflight(self):
        """Check contract, execution kind, plan, sessions and every operation offline, before any bus access."""
        require(self.contract is not None, 'Verified profile contract required')
        if self.archive_context is not None:
            self._validate_archive_context()
        partial = self.partial_context is not None
        if partial:
            self._validate_partial_context()
        if self.contract.get('mcb_crc_owner') == 'device_on_loaded':
            plan, records = prepare_mcb_plan(self.image['bound_load_plan'], self.contract)
            self.image['bound_load_plan'] = plan
            self.report['mcb_recipe_preparations'] = records
        p = self._select_execution(partial)
        self._require_plan(p, partial)
        allowed = self._allowed_operations(p, partial)
        from knxplain.downloads.runtime_image import RuntimeImage
        checks = _PlanChecks(RuntimeImage())
        self._check_sessions(p, checks)
        for op in p['operations']:
            self._validate_operation(op, allowed, checks)

    def _select_execution(self, partial):
        """The bound plan of this execution: fixture restore, archive, partial, or the virtual device's own mode."""
        i, p = self.image, self.image['bound_load_plan']
        if self.first_programming:
            self._first_programming_identities()
            self.report.update(simulation_only=True, hardware_verified=False, operating_case='first_programming')
        elif self.virtual_context is None and not partial and self.archive_context is None:
            self._require_fixture_restore()
        elif self.virtual_context is not None:
            from knxplain.simulation.virtual_device import VirtualExecution
            require(type(self.virtual_context) is VirtualExecution, 'Invalid virtual execution context')
            self.identity = self.virtual_context.validate(i, self.adapter, self.contract)
            self.report.update(simulation_only=True, hardware_verified=False,
                               virtual_profile_sha256=self.virtual_context.profile_sha256)
            if self.virtual_context.mode != 'full':
                from knxplain.simulation.virtual_partial import selected_plan
                self.image['bound_load_plan'] = p = selected_plan(i,self.virtual_context.mode)
                self.report['partial_mode'] = self.virtual_context.mode
        return p

    def _require_plan(self, p, partial):
        require(
            (partial or not p['blockers'] and p['resource_binding_complete'])
            and p['instruction_graph_complete']
            and p['mode']
            == (self.partial_context.mode if partial else self.virtual_context.mode if self.virtual_context else 'full')
            and (self.archive_context is not None or not p['absolute_transfers']),
            'Incomplete/unsupported load plan',
        )

    def _allowed_operations(self, p, partial) -> set:
        allowed = {
            'LdCtrlConnect',
            'LdCtrlUnload',
            'LdCtrlLoad',
            'LdCtrlRelSegment',
            'LdCtrlWriteProp',
            'LdCtrlWriteRelMem',
            'LdCtrlLoadCompleted',
            'LdCtrlLoadImageProp',
            'LdCtrlRestart',
            'LdCtrlProgressText',
            'LdCtrlDelay',
            'LdCtrlWriteMem',
            'LdCtrlCompareMem',
            'LdCtrlCompareRelMem',
            'LdCtrlDeclarePropDesc',
            'LdCtrlClearCachedObjectTypes',
            'LdCtrlLoadImageMem',
            'LdCtrlLoadImageRelMem',
            'LdCtrlMapError',
        }
        if self.first_programming:
            allowed.add('LdCtrlCompareProp')  # the product checks the program version of the device (GVS: PID 66)
        if partial:
            allowed.add('LdCtrlCompareProp')
            self.report.update(simulation_only=self.archive_context is None or self.report['simulation_only'],
                               hardware_verified=False, partial_mode=p['mode'])
        if self.archive_context is not None:
            allowed.update({'LdCtrlAbsSegment', *TASK_CONTROLS, 'LdCtrlCompareProp','LdCtrlDisconnect'})
        return allowed

    def _check_sessions(self, p, checks):
        """Timing policy, capacity, sessions, runtime image dependencies, absolute transfers and the operation frame."""
        if not self.wait_policy.normative_transition_deadline:
            from knxplain.simulation.adapter.simulator import SimulatorAdapter
            require(type(self.adapter) is SimulatorAdapter,
                    'LSM-TIME-001: accelerated waits are restricted to the in-memory simulator')
            self.report['accelerated_model_timing'] = True
        self.capacity.memory_chunk_size()
        self.capacity.memory_chunk_size('MemoryWrite')
        wire.bounded(bytes(9), self.capacity.response_limit)  # Description response.
        operations = p['operations']
        from knxplain.downloads.sessions import unload_only_lsms, validate_sections
        # A first programming may leave an LSM unloaded that the plan only unloads (ETS on the GVS 1.1.5).
        self.unload_only = unload_only_lsms(operations) if self.first_programming else frozenset()
        self.explicit_reconnects = validate_sections(
            operations, self.archive_context.coupled_lsms if self.archive_context is not None else None,
            self.unload_only)
        from knxplain.downloads.runtime_image import preflight_dependencies
        preflight_dependencies(operations)
        for transfer in p.get('absolute_transfers', []):
            raw = bytes.fromhex(transfer['data_hex'])
            require(len(raw) == transfer['size'] and 0 < len(raw) <= 65536
                    and type(transfer['address']) is int and 0 <= transfer['address']
                    and transfer['address'] + len(raw) <= 65536, 'Invalid absolute transfer extent')
            write_mask(transfer, len(raw))
        from knxplain.downloads.sessions import LOCAL
        # validate_sections refused a plan without LdCtrlRestart, which is not LOCAL: the list is never empty.
        connected_operations=[o for o in operations if o['operation'] not in LOCAL]
        require(
            connected_operations[0]['operation'] == 'LdCtrlConnect'
            and (
                connected_operations[-1]['operation'] == 'LdCtrlRestart'
                or self.archive_context is not None
                and [o['operation'] for o in connected_operations[-2:]] == ['LdCtrlRestart', 'LdCtrlDisconnect']
            ),
            'Incomplete connection/completion procedure',
        )
        require([op['index'] for op in operations] == list(range(len(operations))), 'Invalid operation indices')

    def _validate_operation(self, op, allowed, checks):
        """Fail the complete plan before connection if an operation, its wire requests or its ranges cannot work."""
        if op.get('runtime_image_source'):
            width = (
                self.contract['properties'][
                    op['property_request']['object_index'], op['property_request']['property_id']
                ]['width']
                if 'property_request' in op
                else 1
            )
            op = checks.image.materialize(op, width=width)
        require(op['operation'] in allowed and not op.get('handlers'), 'Unsupported operation/handler')
        name = op['operation']
        attrs = op.get('prepared_attributes', op['attributes'])
        if name.startswith('LdCtrlLoadImage'):
            from knxplain.downloads.runtime_image import location

            width = (
                self.contract['properties'][
                    op['property_request']['object_index'], op['property_request']['property_id']
                ]['width']
                if 'property_request' in op
                else 1
            )
            _, _, count = location(op)
            checks.image.load(op, bytes(count * width), width=width)
        if name in {'LdCtrlLoadImageMem', 'LdCtrlLoadImageRelMem'}:
            self.image_read_requests(op, reference=b'\0\0\0\1' if name.endswith('RelMem') else None)
        if name == 'LdCtrlDelay':
            checks.delay_total += delay_milliseconds(attrs)
            require(checks.delay_total <= MAX_RECIPE_DELAY_MS, 'Total recipe delay exceeds local limit')
        if name == 'LdCtrlProgressText':
            progress_context(attrs)
        if name == 'LdCtrlDeclarePropDesc':
            from knxplain.downloads.property_transfers import declaration
            for desc in declaration(attrs, self.contract['types']):
                checks.declarations[desc.object_index,desc.property_id]=desc
        if name == 'LdCtrlConnect':
            checks.declarations.clear()
        if name == 'LdCtrlMapError':
            from knxplain.downloads.error_policy import mapping
            mapping(attrs)
        self._validate_load_control(op, name, attrs, checks.sizes)
        # Fail the complete plan before connection if an indivisible write
        # or one property element cannot fit; never discover this after Unload.
        if 'load_event' in op:
            self._validate_event_wire(op)
        if 'property_request' in op:
            self._validate_property_request(op, checks.declarations)

    def _validate_load_control(self, op, name, attrs, sizes):
        """Load events encode as planned; relative transfers and comparisons fit an allocation (placeholder base)."""
        if name in {'LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlRelSegment', 'LdCtrlLoadCompleted','LdCtrlAbsSegment'}:
            ref = int(attrs['LsmIdx'])
            require(ref in self.contract['types'], 'Unknown load-control object')
            event = encode_load_event(name, attrs)
            require(event['data_hex'] == op['load_event']['data_hex'], 'Event encoding mismatch')
            if name == 'LdCtrlUnload': sizes.pop(ref, None)
            if name == 'LdCtrlRelSegment': sizes[ref] = int(attrs['Size'])
        if name == 'LdCtrlWriteRelMem':
            # A placeholder base validates all offline bytes/ranges. The
            # actual address, overlap and boundary split need fresh PID7.
            ref = int(attrs['ObjIdx'])
            require(ref in sizes, 'Relative transfer without allocation')
            plan_relative_transfer(op, bytes.fromhex('00000001'),
                                   allocated_size=sizes[ref], capacity=self.capacity)
        if name in {'LdCtrlWriteMem', 'LdCtrlCompareMem', 'LdCtrlCompareRelMem'}:
            ref = int(attrs['ObjIdx']) if name == 'LdCtrlCompareRelMem' else None
            require(ref is None or ref in sizes, 'Relative comparison without allocation')
            memory_control_requests(op, capacity=self.capacity,
                reference=bytes.fromhex('00000001') if ref is not None else None,
                allocated_size=sizes.get(ref))

    def _validate_event_wire(self, op):
        event = op['load_event']
        if self.archive_context is not None and self.archive_context.memory_mapped:
            from knxplain.simulation.system7 import memory_control
            raw=memory_control(bytes.fromhex(event['data_hex']),self.contract['types'][int(op['attributes']['LsmIdx'])])
            wire.encode_request(
                {'service': 'MemoryWrite', 'address': 260, 'count': 11, 'data': raw}, limit=self.capacity.request_limit
            )
        else:wire.encode_request({'service': 'LoadEvent', 'object_index': int(op['attributes']['LsmIdx']),
                             'property_id': 5, 'start_index': 1, 'count': 1,
                             'data': bytes.fromhex(event['data_hex'])}, limit=self.capacity.request_limit)
        wire.bounded(bytes(7), self.capacity.response_limit)

    def _validate_property_request(self, op, declarations):
        r = op['property_request']
        if (r['object_index'],r['property_id']) in declarations:
            declarations[r['object_index'], r['property_id']].authorize(
                r['start_index'], r['count'], write=op['operation'] == 'LdCtrlWriteProp'
            )
        wire.property_read_requests(
            r['object_index'],
            r['property_id'],
            r['start_index'],
            r['count'],
            element_width=self.contract['properties'][r['object_index'], r['property_id']]['width'],
            capacity=self.capacity,
        )
        if op['operation'] == 'LdCtrlWriteProp':
            from knxplain.downloads.property_transfers import plan_write
            plan_write(op, self.contract, self.capacity)
        if op['operation'] == 'LdCtrlCompareProp':
            from knxplain.downloads.property_transfers import comparison_data
            expected,mask=comparison_data(op)
            width=self.contract['properties'][r['object_index'],r['property_id']]['width']
            require(len(expected)==r['count']*width and len(mask)==len(expected),'Property comparison width mismatch')

    async def verify_memory(self, requests):
        for r in requests:
            await self.call(
                r['service'].replace('Write', 'Read'),
                bytes.fromhex(r['data_hex']),
                address=r['address'],
                count=r['count'],
            )

    async def verify_memory_after_restart(self, requests):
        """The firmware may reset a proven ETS download marker at the restart; both values count (markers.py)."""
        application = self.image.get('application')
        for r in requests:
            accepted = accepted_after_restart(application, r['address'], r['count'], r['data_hex'])
            if r['service'] != 'MemoryWrite' or len(accepted) == 1:
                await self.verify_memory([r])
                continue
            data = await self.call('MemoryRead', address=r['address'], count=r['count'])
            require(data.hex() in accepted, 'Response/readback mismatch')

    def image_read_requests(self, op, *, reference=None):
        attrs = op.get('prepared_attributes', op['attributes'])
        relative = op['operation'].endswith('RelMem')
        size = int(attrs['Size'])
        require(0 < size <= 65536, 'Invalid image read size')
        extent = None
        if relative:
            ref = int(attrs['ObjIdx'])
            segments = list(self.image.get('download_resources', {}).get('relative_segments', []))
            segments += self.image.get('segments', [])
            extent = max(
                (
                    s.get('offset', 0) + s['size']
                    for s in segments
                    if s.get('kind') == 'relative' and s['object_index'] == ref
                ),
                default=0,
            )
            require(ref in self.contract['types'] and extent > 0, 'Missing relative image extent contract')
        synthetic = {**op, 'operation':'LdCtrlCompareRelMem' if relative else 'LdCtrlCompareMem',
                     'inline_data_hex': bytes(size).hex()}
        return memory_control_requests(synthetic, capacity=self.capacity, reference=reference, allocated_size=extent)

    async def memory_write_policy(self,op,*,relative=False):
        controls=op.get('control_state')
        if controls is None:return 1  # Historical exact fixture has no current control context.
        from knxplain.downloads.load_rules import memory_write_option
        verify=op['attributes'].get('Verify','false')=='true'
        option=memory_write_option(controls,verify=verify,relative=relative,
            supports_verify_mode=self.contract.get('supports_memory_verify_mode',self.memory_verify_mode))
        desired=option==3
        if verify and desired!=self.memory_verify_mode:
            require(
                not self.archive_context or not self.archive_context.memory_mapped,
                'Memory-mapped System 7 execution does not implement Memory Verify Mode',
            )
            await self.check_verify_mode()
            desc=self.descriptions[0,14];self._authorize(desc,1,1,write=True)
            current=await self.prop(0,14)
            updated=bytes([(current[0]&~4)|(4 if desired else 0)])
            await self.call('WriteProperty',updated,object_index=0,property_id=14,start_index=1,count=1,data=updated)
            await self.prop(0,14,expected=updated)
            self.memory_verify_mode=desired
            if hasattr(self.adapter,'memory_verify_mode'):self.adapter.memory_verify_mode=desired
            await self.check_verify_mode()
        return option

    async def write_memory(self,request,*,option=1):
        """SDK WriteOptions with mandatory transaction readback in every mode."""
        await self.check_verify_mode()
        data=bytes.fromhex(request['data_hex'])
        skip=False
        if option==2:
            skip = (
                await self.call(
                    request['service'].replace('Write', 'Read'), address=request['address'], count=request['count']
                )
                == data
            )
        if not skip:
            require(option!=3 or self.memory_verify_mode,'AutoVerify requires confirmed Memory Verify Mode')
            await self.call(
                request['service'],
                data if self.memory_verify_mode else b'',
                address=request['address'],
                count=request['count'],
                data=data,
            )
        await self.verify_memory([request])
        self.report.setdefault('memory_write_options', []).append(
            {'address': request['address'], 'option': option, 'write_skipped': skip}
        )

    async def write_masked_memory(self, request, *, option=1):
        """Skip zero masks and preserve foreign bits with a fresh read per run.

        Return the actual merged bytes for final verification after reconnect.
        Read failure stops before the affected write; mutations are never retried.
        """
        completed = []
        for part in masked_memory_requests(request):
            data = bytes.fromhex(part['data_hex'])
            mask = bytes.fromhex(part.pop('write_mask_hex'))
            baseline = None
            if any(m != 255 for m in mask):
                baseline = await self.call(part['service'].replace('Write', 'Read'),
                                           address=part['address'], count=part['count'])
            data = merge_masked_data(data, mask, baseline)
            part.update(data_hex=data.hex(), expected_readback_hex=data.hex())
            await self.write_memory(part, option=option)
            self.report['bytes_verified'] += part['count']
            completed.append(part)
        return completed

    async def loaded_mcb(self, obj, *, previous=None):
        """Capture device-generated CRCs only after a confirmed Loaded state."""
        desc = self.descriptions[obj, 27]
        require(desc.pdt == 24 and desc.width == 8, 'MCB wire type must be PDT_GENERIC_08')
        count = int.from_bytes(await self.prop(obj, 27, start=0), 'big')
        require(0 < count <= desc.max_count, 'Invalid current MCB element count')
        raw = await self.prop(obj, 27, count=count)
        expected = [(start, data) for (target, pid, start), data in self.written_properties.items()
                    if target == obj and pid == 27]
        if expected:
            elements = {start + i // 8: data[i:i + 8] for start, data in expected
                        for i in range(0, len(data), 8)}
            require(sorted(elements) == list(range(1, count + 1)), 'Incomplete intended MCB descriptors')
            validate_loaded_mcb(raw, b''.join(elements[i] for i in sorted(elements)), count=count)
        else:
            validate_loaded_mcb(raw, None, count=count)
        if previous:
            require(previous['count'] == count, 'Current MCB count changed')
            validate_mcb_stamp(raw, previous['raw'], count=count)
        _, size, reference = self.allocations[obj]
        await self.prop(obj, 7, expected=reference)
        ranges = mcb_ranges(raw, count=count, base=int.from_bytes(self.base_cache.get(obj), 'big'), allocated_size=size)
        if previous is None:
            self.mcb_stamps[obj] = {'count': count, 'raw': raw}
            self.report['device_mcb_stamps'].append({'operation_index': self.index, 'object_index': obj,
                'count': count, 'data_hex': raw.hex(), 'ranges': ranges,
                'source': 'device_after_loaded', 'independent_payload_crc_verified': False})
        return raw

    async def final_check(self):
        for ref,obj in self.objects.items():
            if ref not in self.contract['lsms']:continue
            expected = (bytes([self.report['partial_preliminaries']['ap2_state']])
                        if self.partial_context is not None and self.contract['types'][ref] == 4
                        else b'\x00' if ref in self.unload_only else b'\x01')
            if self.archive_context is not None:
                require(await self.archive_context.state(self, obj) == expected, 'System7 final state mismatch')
            else:await self.prop(obj, 5, expected=expected)
        if self.absolute_requests:await self.verify_memory_after_restart(last_written(self.absolute_requests))
        for obj, reference, requests in self.transfers:
            await self.prop(obj, 7, expected=reference)
            await self.verify_memory(requests)
        for (obj, pid, start), data in self.written_properties.items():
            if pid == 27 and self.contract.get('mcb_crc_owner') == 'device_on_loaded':
                continue  # CRC placeholders cease to be expected values at Loaded.
            await self.prop(obj, pid, start, expected=data)
        for obj, stamp in self.mcb_stamps.items():
            await self.loaded_mcb(obj, previous=stamp)
        for record in self.report['read_image_properties']:
            if record['property_id'] == 27 and self.contract.get('mcb_crc_owner') == 'device_on_loaded':
                continue
            await self.prop(
                record['object_index'],
                record['property_id'],
                record['start_index'],
                record['count'],
                bytes.fromhex(record['data_hex']),
            )
        if self.partial_context is not None:
            from knxplain.downloads.partial_runtime import verify_retention
            await verify_retention(self)
        if self.virtual_context is not None:
            from knxplain.simulation.virtual_partial import verify_retention
            await verify_retention(self)

    def record_error(self, error):
        self.report['error'] = {'operation_index': self.index, 'type': type(error).__name__, 'message': str(error)}
        if self.report['trace']:
            self.report['trace'][-1].setdefault('error', type(error).__name__ + ': ' + str(error))

    async def cleanup(self):
        if not self._connection_attempted:
            return
        try:
            await self.call('Disconnect', b'')
        except (Exception, asyncio.CancelledError) as error:
            self.report['success'] = False
            self.report['cleanup_error'] = type(error).__name__ + ': ' + str(error)
            if isinstance(error, asyncio.CancelledError):
                raise
        finally:
            try:
                self.adapter.close()
            except Exception as error:
                self.report['success'] = False
                self.report['cleanup_error'] = type(error).__name__ + ': ' + str(error)
            self._connection_attempted = False
            self.base_cache.invalidate()

    async def run(self):
        require(not self._started, 'Workflow is single-use; create a fresh execution after a new preflight')
        self._started = True
        try:
            self.preflight()
            for op in self.image['bound_load_plan']['operations']:
                await self._run_operation(op)
            self.report['success'] = True
        except asyncio.CancelledError as error:
            self.record_error(error)
            raise
        except Exception as error:
            self.record_error(error)
        finally:
            try:
                await self.cleanup()
            finally:
                self.report['state_uncertain'] = (not self.report['success'] and
                                                   self.report['mutation_attempted'])
                self.report['request_count'] = len(self.report['trace'])
        return self.report

    async def _run_operation(self, op):
        """One load control under its error policy; a runtime image source is materialized first."""
        self.index = op['index']
        if op.get('runtime_image_source'):
            width = (
                self.contract['properties'][
                    op['property_request']['object_index'], op['property_request']['property_id']
                ]['width']
                if 'property_request' in op
                else 1
            )
            op = self.runtime_image.materialize(op, width=width)
        name = op['operation']
        attrs = op.get('prepared_attributes', op['attributes'])
        from knxplain.downloads.error_policy import operation_scope
        async with operation_scope(self, op):
            if self.archive_context is not None and name in TASK_CONTROLS:
                await self._ld_task(op, attrs)
            elif name in self._OPERATIONS:
                await self._OPERATIONS[name](self, op, attrs)
        self.report['completed_operations'].append(self.index)

    async def _ld_connect(self, op, attrs):
        await self.call('Connect', b'')
        await self.call('Identity', self.identity)
        await self.authorize_session()
        await self.verify_security_mode()
        await self.discover()
        if self.partial_context is not None:
            from knxplain.downloads.partial_runtime import begin
            await begin(self)
        if self.virtual_context is not None:
            from knxplain.simulation.virtual_partial import verify_retention
            await verify_retention(self)
        if self.archive_context is not None and hasattr(self.archive_context,'prepare_online'):
            await self.archive_context.prepare_online(self)
        await self.establish_verify_mode()

    async def _ld_disconnect(self, op, attrs):
        await self.call('Disconnect',b'')

    async def _ld_progress_text(self, op, attrs):
        self.report.setdefault('progress_contexts', []).append({
            'operation_index': self.index, **progress_context(attrs)})

    async def _ld_delay(self, op, attrs):
        milliseconds = delay_milliseconds(attrs)
        record = {'operation_index': self.index, 'milliseconds': milliseconds, 'completed': False}
        self.report.setdefault('recipe_delays', []).append(record)
        await asyncio.sleep(milliseconds / 1000)
        record['completed'] = True

    async def _ld_map_error(self, op, attrs):
        from knxplain.downloads.error_policy import mapping
        item=mapping(attrs)
        self.error_maps=[m for m in self.error_maps if m[:2]!=item[:2]]
        if item[1]!=item[2]:self.error_maps.append(item)

    async def _ld_clear_cached_object_types(self, op, attrs):
        await self.refresh_object_types()

    async def _ld_declare_prop_desc(self, op, attrs):
        from dataclasses import replace
        from knxplain.downloads.property_transfers import declaration
        for declared in declaration(attrs, self.contract['types']):
            obj = self.objects[declared.object_index]
            observed = await self.describe(obj, declared.property_id)
            require(observed.pdt == declared.pdt and declared.max_count <= observed.max_count
                    and (not declared.writable or observed.writable), 'Declaration conflicts with device description')
            bounded = replace(declared, object_index=obj,
                read_level=min(declared.read_level, observed.read_level),
                write_level=min(declared.write_level, observed.write_level))
            self.descriptions[obj, declared.property_id] = bounded
            self.declared_descriptions[obj, declared.property_id] = bounded

    async def _ld_load_image_mem(self, op, attrs):
        reference = None
        if op['operation'].endswith('RelMem'):
            reference = await self.prop(self.objects[int(attrs['ObjIdx'])], 7)
        data = b''.join([await self.call(r['service'], address=r['address'], count=r['count'])
                         for r in self.image_read_requests(op, reference=reference)])
        self.runtime_image.load(op, data)
        self.report.setdefault('runtime_image_reads', []).append({'operation_index':self.index, 'data_hex':data.hex()})

    async def _ld_task(self, op, attrs):
        obj=self.objects[int(attrs['LsmIdx'])]
        response_state=await self.archive_context.event(self,op)
        await self.wait_state(obj,2,response_state,set())

    async def _ld_state(self, op, attrs):
        """Unload, Load, RelSegment, AbsSegment and LoadCompleted: load event, wait for the state, then follow-ups."""
        name = op['operation']
        obj = self.objects[int(attrs['LsmIdx'])]
        if name == 'LdCtrlLoadCompleted':
            for target, _, requests in self.transfers:
                if target == obj: await self.verify_memory(requests)
            if self.archive_context is not None:await self.archive_context.load_data(self,self.index)
        event = encode_load_event(name, attrs)
        require(event['data_hex'] == op['load_event']['data_hex'], 'Event encoding mismatch')
        state = {
            'LdCtrlUnload': 0,
            'LdCtrlLoad': 2,
            'LdCtrlRelSegment': 2,
            'LdCtrlAbsSegment': 2,
            'LdCtrlLoadCompleted': 1,
        }[name]
        if self.archive_context is not None:response_state=await self.archive_context.event(self,op)
        else:response_state = await self.call('LoadEvent', object_index=obj, property_id=5,
                        start_index=1, count=1, data=bytes.fromhex(event['data_hex']))
        await self.wait_state(
            obj,
            state,
            response_state,
            {4} if name == 'LdCtrlUnload' else {5} if name == 'LdCtrlLoadCompleted' else set(),
        )
        if name == 'LdCtrlUnload': self.allocations.pop(obj, None)
        if name == 'LdCtrlRelSegment':
            await self._relative_allocation(obj, attrs)
        if (name == 'LdCtrlLoadCompleted' and self.contract.get('mcb_crc_owner') == 'device_on_loaded'
                and (obj, 27) in self.descriptions):
            await self.loaded_mcb(obj)

    async def _relative_allocation(self, obj, attrs):
        """The PID 7 base of a new allocation: inside memory, not overlapping, and unchanged in a partial job."""
        reference = await self.prop(obj, 7)
        base, size = int.from_bytes(reference, 'big'), int(attrs['Size'])
        require(len(reference) == 4 and 0 < base < 0x100000 and base + size <= 0x100000, 'Invalid PID7 reference')
        require(all(base+size <= b or b+s <= base for other, (b, s, _) in self.allocations.items()
                    if other != obj or self.partial_context is None), 'Overlapping PID7 allocations')
        if self.partial_context is not None:
            before = self.partial_baseline[obj]
            table_rebuild = bool(self.image.get('table_configuration')) and self.contract['types'][
                int(attrs['LsmIdx'])
            ] in {1, 2, 9}
            if not table_rebuild:
                require(
                    int(attrs['Mode']) == 0 and reference == before['reference'],
                    'Partial allocation relocated or filled memory',
                )
                require(size == sum(r['count'] for r in before['requests']), 'Partial allocation size changed')
                await self.verify_memory(before['requests'])
        self.allocations[obj] = (base, size, reference)

    async def _ld_write_rel_mem(self, op, attrs):
        obj = self.objects[int(attrs['ObjIdx'])]
        _, size, reference = self.allocations[obj]
        await self.prop(obj, 7, expected=reference)  # Re-read immediately before transfer.
        reference = self.base_cache.get(obj)
        requests = plan_relative_transfer(op, reference, allocated_size=size, capacity=self.capacity)
        option=await self.memory_write_policy(op,relative=True)
        completed = []
        for r in requests:
            completed.extend(await self.write_masked_memory(r,option=option))
        self.transfers.append((obj, reference, completed))

    async def _ld_write_mem(self, op, attrs):
        requests = memory_control_requests(op, capacity=self.capacity)
        option = await self.memory_write_policy(op)
        for request in requests:
            self.absolute_requests.extend(await self.write_masked_memory(request, option=option))

    async def _ld_compare_mem(self, op, attrs):
        reference, size = None, None
        if op['operation'] == 'LdCtrlCompareRelMem':
            obj = self.objects[int(attrs['ObjIdx'])]
            _, size, reference = self.allocations[obj]
            await self.prop(obj, 7, expected=reference)
            reference = self.base_cache.get(obj)
        requests = memory_control_requests(op, capacity=self.capacity,
                                           reference=reference, allocated_size=size)
        for request in requests:
            mask = bytes.fromhex(request['write_mask_hex'])
            if not any(mask):
                continue
            actual = await self.call(request['service'], address=request['address'], count=request['count'])
            expected = bytes.fromhex(request['data_hex'])
            from knxplain.downloads.error_policy import compare
            compare(len(actual) == len(expected) and all((a ^ b) & m == 0 for a, b, m in zip(actual, expected, mask)),
                    op.get('error_messages', {}).get('CompareMismatch', {}).get('text', 'Memory comparison mismatch'))
        self.report.setdefault('memory_comparisons', []).append({'operation_index': self.index, 'matched': True})

    async def _ld_write_prop(self, op, attrs):
        from knxplain.downloads.property_transfers import write_property
        await write_property(self, op)
        if self.first_programming and self.index == self.identity_write:
            self.identity = self.target_identity  # from here on the device reports the written program

    async def _ld_compare_prop(self, op, attrs):
        r = dict(op['property_request'])
        r['object_index'] = self.objects[r['object_index']]
        from knxplain.downloads.property_transfers import comparison_data
        expected,mask=comparison_data(op)
        require(len(mask)==len(expected),'Property comparison mask width mismatch')
        actual=await self.prop(r['object_index'],r['property_id'],r['start_index'],r['count'])
        matches=len(actual)==len(expected) and all((a^b)&m==0 for a,b,m in zip(actual,expected,mask))
        message=op.get('error_messages',{}).get('CompareMismatch',{}).get('text','Property comparison mismatch')
        from knxplain.downloads.error_policy import compare
        compare(matches,message)
        self.report.setdefault('partial_comparisons',[]).append({'operation_index':self.index, **r, 'matched':True})

    async def _ld_load_image_prop(self, op, attrs):
        r = {k: op['property_request'][k] for k in ('object_index', 'property_id', 'start_index', 'count')}
        r['object_index'] = self.objects[r['object_index']]
        data = await self.prop(r['object_index'], r['property_id'], r['start_index'], r['count'])
        require(
            len(data) == self.descriptions[r['object_index'], r['property_id']].width * r['count'],
            'Invalid metadata width',
        )
        if (
            r['property_id'] == 27
            and self.contract.get('mcb_crc_owner') == 'device_on_loaded'
            and r['object_index'] in self.mcb_stamps
        ):
            stamp = self.mcb_stamps[r['object_index']]
            offset = (r['start_index'] - 1) * 8
            validate_mcb_stamp(data, stamp['raw'][offset:offset + r['count'] * 8], count=r['count'])
        self.report['read_image_properties'].append({**r, 'data_hex': data.hex(), 'source': 'device_read'})
        self.runtime_image.load(op, data, width=self.descriptions[r['object_index'], r['property_id']].width)

    async def _ld_restart(self, op, attrs):
        await self.final_check()
        await self.call('Restart', b'')
        if self.index not in self.explicit_reconnects:
            await self.call('Connect', b'')
            await self.call('Identity', self.identity)
            await self.authorize_session()
            await self.discover()
            await self.establish_verify_mode()
            await self.final_check()

    _OPERATIONS = {
        'LdCtrlConnect': _ld_connect,
        'LdCtrlDisconnect': _ld_disconnect,
        'LdCtrlProgressText': _ld_progress_text,
        'LdCtrlDelay': _ld_delay,
        'LdCtrlMapError': _ld_map_error,
        'LdCtrlClearCachedObjectTypes': _ld_clear_cached_object_types,
        'LdCtrlDeclarePropDesc': _ld_declare_prop_desc,
        'LdCtrlLoadImageMem': _ld_load_image_mem,
        'LdCtrlLoadImageRelMem': _ld_load_image_mem,
        **dict.fromkeys(
            ('LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlRelSegment', 'LdCtrlLoadCompleted', 'LdCtrlAbsSegment'), _ld_state
        ),
        'LdCtrlWriteRelMem': _ld_write_rel_mem,
        'LdCtrlWriteMem': _ld_write_mem,
        'LdCtrlCompareMem': _ld_compare_mem,
        'LdCtrlCompareRelMem': _ld_compare_mem,
        'LdCtrlWriteProp': _ld_write_prop,
        'LdCtrlCompareProp': _ld_compare_prop,
        'LdCtrlLoadImageProp': _ld_load_image_prop,
        'LdCtrlRestart': _ld_restart,
    }
