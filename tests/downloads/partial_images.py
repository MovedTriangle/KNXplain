"""Images, readings, plans and fake pipeline stages for the tests of the partial download modules.

The partial modules sit on top of a long pipeline (load plan, resources, binding, tasks, absolute transfers, MCB
preparation). The tests of this round own the logic of the partial modules, so `install_pipeline` replaces the stages
with fakes that return a prepared plan. Nothing here opens a socket or talks to a bus.
"""
import copy
import hashlib
from types import SimpleNamespace

from downloads.evidence_readings import hawk, system_b, with_mask
from knxplain.downloads import partial

SEGMENT_ID = 'seg-par'
APPLICATION_OBJECT = 4
SECOND_OBJECT = 5
DEFAULT_DATA = bytes.fromhex('01020304')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def segment(data=DEFAULT_DATA, *, object_index=APPLICATION_OBJECT, offset=0, id=SEGMENT_ID):
    """A relative parameter segment of an image."""
    return {'id': id, 'kind': 'relative', 'object_index': object_index, 'offset': offset, 'size': len(data),
            'data_hex': data.hex(), 'sha256': sha(data)}


def captured_segment(data=DEFAULT_DATA, *, id=SEGMENT_ID):
    """A segment of the reading (the side of the device: `object_reference` instead of `object_index`)."""
    return {'id': id, 'kind': 'relative', 'object_reference': APPLICATION_OBJECT, 'offset': 0, 'size': len(data),
            'data_hex': data.hex(), 'sha256': sha(data)}


def image_of(*, mask='0x07B0', segments=None, snapshot=None):
    """An offline image: the parameter segment of the application object and the reading that it came from."""
    segments = [segment()] if segments is None else segments
    source = {'mask': mask, 'segments': [captured_segment()]} | (snapshot or {})
    return {'application': 'M-0083_A-00B0-32-0B5E', 'address': '1.1.5', 'product_sha256': 'cd' * 32,
            'segments': segments, 'source_snapshot': source, 'download_resources': {}}


def record(reference, pid, data, *, state=None, **extra):
    """One captured property: `before` and `after` of a stable reading. The reader puts the `state` (captured or
    empty) next to them."""
    row = {'object_reference': reference, 'property_id': pid, 'data_hex': data.hex(), 'count': 1} | extra
    wrapper = {'before': row, 'after': dict(row)}
    if state is not None:
        wrapper['state'] = state
    return wrapper


def reference_record(reference, value):
    """A captured table reference (PID 7) with a 4-byte value."""
    return record(reference, 7, value.to_bytes(4, 'big'))


def product(*, second_program=False):
    """A System B product whose mask has the interface objects 4 (type 3) and 5 (type 4). `second_program` gives it
    an expected second program."""
    app = with_mask(system_b(), hawk(objects=[(0, 0), (4, 3), (5, 4)]))
    if second_program:
        app.download_program_context = {'expected_ap2': {'manufacturer': 131, 'number': 7, 'version': 1}}
    return app


def op(name, index, attributes=None, *, source='profile', **extra):
    return {'operation': name, 'index': index, 'attributes': dict(attributes or {}), 'source': source, **extra}


def request_of(object_index, pid, *, count=1, start_index=1):
    return {'object_index': object_index, 'property_id': pid, 'count': count, 'start_index': start_index}


def compare_reference(index=0, object_index=SECOND_OBJECT, *, inline='00000000', source='profile', request=None,
                      name='LdCtrlCompareProp'):
    """The profile comparison of the table reference (PID 7) of an object against a zero placeholder."""
    operation = op(name, index, {'ObjIdx': str(object_index), 'PropId': '7'}, source=source,
                   property_request=request or request_of(object_index, 7))
    if inline is not None:
        operation['inline_data_hex'] = inline
    return operation


def write_property(index, object_index, pid, data, *, key='inline_data_hex', **request):
    return op('LdCtrlWriteProp', index, {'ObjIdx': str(object_index), 'PropId': str(pid)},
              property_request=request_of(object_index, pid, **request), **{key: data.hex()})


def load_event(index, lsm):
    """An operation that loads the object `lsm`; it marks the object as selected."""
    return op('LdCtrlRelSegment', index, {'LsmIdx': str(lsm), 'Size': '4'}, load_event='RelSegment')


def plan_of(*operations, blockers=(), partial_context=None):
    """A bound load plan as the pipeline leaves it for the partial compiler."""
    plan = {'operations': list(operations), 'blockers': [dict(b) for b in blockers], 'bindings': []}
    if partial_context is not None:
        plan['partial_context'] = partial_context
    return plan


class Pipeline:
    """Records the calls of the fake pipeline stages and returns copies of the prepared plan."""

    def __init__(self, plan, *, contract='contract'):
        self.plan, self.contract, self.calls = plan, contract, []
        self.stages = []  # (stage, app, image or candidate): what every stage was given
        self.touch = None  # a function that changes the candidate in `build_resources`, like a careless stage

    def compile_load_plan(self, app, image, **options):
        self.calls.append(('compile_load_plan', options))
        self.stages.append(('compile_load_plan', app, image))
        return {'compiled': True}

    def build_resources(self, app, candidate, **options):
        self.calls.append(('build_resources', candidate, options))
        self.stages.append(('build_resources', app, candidate))
        if self.touch:
            self.touch(candidate)
        return {'resources': True}

    def bind_load_plan(self, app, candidate, resources):
        self.calls.append(('bind_load_plan', candidate, resources))
        self.stages.append(('bind_load_plan', app, candidate))
        return copy.deepcopy(self.plan) | {'trace': ['load']}

    def bind_absolute_transfers(self, app, candidate, plan):
        plan['trace'].append('absolute')
        self.stages.append(('bind_absolute_transfers', app, candidate))
        return plan

    def bind_task_events(self, app, candidate, plan):
        plan['trace'].append('tasks')
        self.stages.append(('bind_task_events', app, candidate))
        return plan

    def contract_or_none(self, app, image):
        self.calls.append(('contract_or_none', image))
        self.stages.append(('contract_or_none', app, image))
        return self.contract


def install_pipeline(monkeypatch, plan, *, contract='contract'):
    """Replace the pipeline stages of `downloads.partial` by fakes that return `plan`."""
    fake = Pipeline(plan, contract=contract)
    for name in ('compile_load_plan', 'build_resources', 'bind_load_plan', 'bind_absolute_transfers',
                 'bind_task_events', 'contract_or_none'):
        monkeypatch.setattr(partial, name, getattr(fake, name))
    return fake


# The difference baseline (downloads/differential.py)
DEVICE_ID = 'ab' * 16
CAPACITY = {'request_limit': 16, 'response_limit': 16}


def session(**changes):
    """A simulation-only session with a connection epoch, route evidence and an APDU capacity."""
    return {'connection_epoch': 'epoch-1', 'simulation_only': True, 'route_evidence_digest': 'ee' * 32,
            'apdu_capacity': dict(CAPACITY)} | changes


def resource_segment(object_index, raw, *, offset=0, mask=None):
    """A relative segment of `download_resources`."""
    row = {'object_index': object_index, 'offset': offset, 'size': len(raw), 'data_hex': raw.hex()}
    return row | ({'write_mask_hex': mask.hex()} if mask is not None else {})


def absolute_transfer(address, raw, *, mask=None):
    row = {'address': address, 'size': len(raw), 'data_hex': raw.hex()}
    return row | ({'write_mask_hex': mask.hex()} if mask is not None else {})


def property_row(object_index, pid, raw, *, start_index=None):
    return {'object_index': object_index, 'property_id': pid, 'data_hex': raw.hex()} | (
        {'start_index': start_index} if start_index is not None else {})


def difference_image(*, relative=(), absolute=(), properties=(), tables=None, group=None, captured_extra=None):
    """An image with a reading that holds exactly the bytes of the resources, so a baseline can be established."""
    captured = {'complete': True, 'segments': [], 'properties': []}
    for s in relative:
        captured['segments'].append({'kind': 'relative', 'object_reference': s['object_index'],
                                     'offset': s.get('offset', 0), 'data_hex': s['data_hex']})
    for t in absolute:
        captured['segments'].append({'kind': 'absolute', 'address': t['address'], 'data_hex': t['data_hex']})
    for p in properties:
        captured['properties'].append({'object_reference': p['object_index'], 'property_id': p['property_id'],
                                       'data_hex': p['data_hex']} | ({'start_index': p['start_index']}
                                                                    if 'start_index' in p else {}))
    captured.update(captured_extra or {})
    if tables is not None:
        captured['tables'] = tables
    if group is not None:
        captured['group_object_table'] = group
    return {'application': 'M-0083_A-00B0-32-0B5E', 'product_sha256': 'cd' * 32, 'source_snapshot': captured,
            'download_resources': {'relative_segments': [dict(s) for s in relative]},
            'bound_load_plan': {'absolute_transfers': [dict(t) for t in absolute]},
            'properties': [dict(p) for p in properties]}


# The execution of a partial download (downloads/partial_runtime.py)
class PartialEngine:
    """The part of the workflow engine that the partial runtime uses, with a device that lives in memory.

    `objects` maps the reference of the profile to the runtime object index. `props` is (object, pid) -> bytes;
    a list of values is read one after the other (the last one repeats), so a test lets the device change.
    `memory` is address -> byte. `log` lists every request in order, nothing leaves the process.
    """

    def __init__(self, *, props=None, memory=None, mcb=(), contract_extra=None, plan=None, mode='par',
                 original=None, capacity=None, source=None):
        from knxplain.transport.apdu import APDUCapacity
        self.objects = {4: 40, 5: 50}
        self.props = dict(props or {})
        self.memory = dict(memory or {})
        self.contract = {'properties': {(ref, 27): {'pdt': 24, 'width': 8} for ref in mcb} | (contract_extra or {})}
        self.capacity = capacity or APDUCapacity(255, 255)
        self.allocations, self.mcb_stamps, self.written_properties = {}, {}, set()
        self.report, self.index, self.log = {}, 11, []
        self.image = {'bound_load_plan': plan if plan is not None else plan_of()}
        self.partial_context = SimpleNamespace(mode=mode, source=source or (
            lambda: ('app', original or {}, self.contract)))

    async def prop(self, obj, pid, start=1, count=1, expected=None):
        self.log.append(('prop', obj, pid, start, count, expected))
        value = self.props[obj, pid]
        if isinstance(value, list):
            current = value.pop(0) if len(value) > 1 else value[0]
        else:
            current = value
        if expected is not None and current != expected:
            raise ValueError('read-back differs')
        return current

    async def call(self, service, **fields):
        self.log.append(('call', service, fields['address'], fields['count']))
        return bytes(self.memory[fields['address'] + n] for n in range(fields['count']))

    async def loaded_mcb(self, obj, previous=None):
        self.log.append(('loaded_mcb', obj, previous))
        self.mcb_stamps[obj] = f'stamp-{obj}'

    async def verify_memory(self, requests):
        self.log.append(('verify_memory', [r['address'] for r in requests]))

    def put(self, address, raw):
        self.memory.update({address + n: b for n, b in enumerate(raw)})
