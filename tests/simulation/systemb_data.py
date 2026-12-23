"""Builders for the System B simulation tests: requests for the in-memory device and load events."""
import asyncio
import io
import json
import zipfile
from types import SimpleNamespace
from xml.etree import ElementTree

from downloads.engine_fakes import MASTER, image, operation
from knxplain.simulation.download import Fault, SimulatedSystemBDevice

APPLICATION, TABLE, ASSOCIATION, GROUP_OBJECTS, SECOND = 4, 1, 2, 3, 5


def run(coroutine):
    return asyncio.run(coroutine)


def device(*faults, connected=True, **options):
    """A model device; `faults` are (service, kind) or (service, kind, occurrence) tuples."""
    built = SimulatedSystemBDevice([Fault(f[0], f[2] if len(f) > 2 else 1, f[1]) for f in faults], **options)
    built.connected = connected
    return built


def send(model, service, **fields):
    return run(model.exchange({'service': service, **fields}))


def data(model, service, **fields):
    return send(model, service, **fields)['data']


def read(model, obj, pid, start=1, count=1):
    return data(model, 'ReadProperty', object_index=obj, property_id=pid, start_index=start, count=count)


def write(model, obj, pid, raw, start=1, count=1):
    return data(model, 'WriteProperty', object_index=obj, property_id=pid, start_index=start, count=count, data=raw)


def describe(model, obj, pid):
    return data(model, 'Description', object_index=obj, property_id=pid)


def event(command, *rest):
    """A ten byte load event."""
    return bytes([command, *rest]).ljust(10, b'\0')


def allocation_event(size, mode=0, fill=0, kind=11):
    return event(3, kind, *size.to_bytes(4, 'big'), mode, fill)


def load(model, obj, event_bytes):
    return data(model, 'LoadEvent', object_index=obj, property_id=5, start_index=1, count=1, data=event_bytes)


def unload(model, obj):
    return load(model, obj, event(4))


def start_loading(model, obj):
    return load(model, obj, event(1))


def complete(model, obj):
    return load(model, obj, event(2))


def allocate(model, obj, size, mode=0, fill=0, kind=11):
    return load(model, obj, allocation_event(size, mode, fill, kind))


def loading(model, obj, size, **options):
    """The object is Loading with an allocation of `size` bytes."""
    start_loading(model, obj)
    return allocate(model, obj, size, **options)


def memory_write(model, address, raw, service='MemoryWrite'):
    return data(model, service, address=address, count=len(raw), data=raw)


def memory_read(model, address, count, service='MemoryRead'):
    return data(model, service, address=address, count=count)


class Clock:
    """Replaces `time` in the simulator: `monotonic` returns the value of `now`."""

    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now


def schneider_contract():
    """Profile contract of the simulated device: the device object 0 and the application program (reference 4)."""
    return {'master_data_sha256': MASTER, 'types': {0: 0, 4: 3}, 'lsms': [4],
            'properties': {(0, 14): {'pdt': 51, 'width': 1}, (0, 71): {'pdt': 4, 'width': 2},
                           (4, 1): {'pdt': 4, 'width': 2}, (4, 5): {'pdt': 0, 'width': 1},
                           (4, 7): {'pdt': 9, 'width': 4}}}


def schneider_image(data_hex='01020304', operations=None):
    """The unchanged restore image of the 1.1.7 fixture: reload the application program and restart."""
    size = len(data_hex) // 2
    plan = operations or [
        operation(0, 'LdCtrlConnect'),
        operation(1, 'LdCtrlUnload', {'LsmIdx': 4}),
        operation(2, 'LdCtrlLoad', {'LsmIdx': 4}),
        operation(3, 'LdCtrlRelSegment', {'LsmIdx': 4, 'Size': size, 'Mode': 0, 'Fill': 0}),
        operation(4, 'LdCtrlWriteRelMem', {'ObjIdx': 4, 'Offset': 0, 'Size': size},
                  image_bindings=[{'offset': 0, 'size': size, 'data_hex': data_hex}],
                  target={'kind': 'runtime_table_reference'}),
        operation(5, 'LdCtrlLoadCompleted', {'LsmIdx': 4}),
        operation(6, 'LdCtrlRestart'),
    ]
    return image(plan)


def stored_archive(offline_image, product=b''):
    """An archive zip with the image and the product file; the verification is replaced in the tests."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as outer:
        outer.writestr('offline-image.json', json.dumps(offline_image))
        outer.writestr('product.knxprod', product or empty_zip())
    return buffer.getvalue()


def empty_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w'):
        pass
    return buffer.getvalue()


def fake_app(app_id='M-0064_A-1841-10-0000', mask=0x07B0, number='6209', version='16', options=None, **context):
    """An application with the attributes the System B model reads."""
    attributes = ''.join(f' {key}="{value}"' for key, value in (options or {}).items())
    program = ElementTree.fromstring(f'<ApplicationProgram ApplicationNumber="{number}" ApplicationVersion="{version}">'
                                     f'<Static><Options{attributes}/></Static></ApplicationProgram>')
    return SimpleNamespace(id=app_id, mask_version=mask, program=program, download_program_context=context)


class Context:
    """Stands in for `SystemBExecution` when the device model is built: the product, its captured image and contract."""

    def __init__(self, *, properties=None, operations=(), io_list=None, load_properties=(), app=None,
                 archive=b'archive', program=None):
        self.archive, self.app = archive, app or fake_app()
        source = {'mask': '0x07B0', 'program': program or {'manufacturer': 100, 'number': 6209, 'version': 16}}
        if io_list is not None:
            source['io_list'] = io_list
        self.original = {'source_snapshot': source, 'address': '1.1.7', 'load_properties': list(load_properties),
                         'bound_load_plan': {'blockers': ['captured blocker']}}
        self.typed = {'properties': properties or {}}
        self.operations = list(operations)

    def source(self):
        return self.app, self.original

    def contract(self):
        return self.typed

    def candidate(self):
        return {'bound_load_plan': {'operations': self.operations}}
