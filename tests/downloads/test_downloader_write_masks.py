"""Literal bit-preservation vectors, independent of the device simulator."""
import asyncio

import pytest

from knxplain.downloads.resources import merge_masked_data, plan_relative_transfer
from knxplain.transport.apdu import APDUCapacity
from downloads.test_download_absolute import prepare
from simulation.test_download_core import ReplayAdapter, workflow
from knxplain.downloads.absolute import bind_absolute_transfers
from knxplain.downloads.plan import encode_load_event
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.adapter.simulator import SimulatorAdapter


def test_literal_partial_mask_preserves_foreign_bits_and_requires_known_baseline():
    assert merge_masked_data(bytes.fromhex('a50fff'), bytes.fromhex('f00f00'),
                             bytes.fromhex('3c965a')).hex() == 'ac9f5a'
    with pytest.raises(ValueError, match='Erhaltungswerte'):
        merge_masked_data(b'\xff', b'\x01')
    with pytest.raises(ValueError):
        merge_masked_data(b'\xff', b'\x01', b'')


def masked_download(wrap=lambda adapter: adapter):
    """A full download on the simulated device whose object 4 segment starts at 0xfffc with the bytes 3c 96 5a, and whose
    image rewrites them as a5 0f ff under the mask f0 0f 00 (the third byte is foreign)."""
    device = SimulatedSystemBDevice()
    device.memory.update({0xfffc: 0x3c, 0xfffd: 0x96, 0xfffe: 0x5a})
    engine = workflow(wrap(SimulatorAdapter(device)))
    operations = engine.image['bound_load_plan']['operations']
    allocation = next(o for o in operations if o['operation'] == 'LdCtrlRelSegment' and o['attributes']['LsmIdx'] == '4')
    allocation['attributes']['Mode'] = '0'
    allocation['load_event'] = encode_load_event(allocation['operation'], allocation['attributes'])
    transfer = next(o for o in operations if o['operation'] == 'LdCtrlWriteRelMem' and o['attributes']['ObjIdx'] == '4')
    binding = transfer['image_bindings'][0]
    binding['data_hex'] = 'a50fff' + binding['data_hex'][6:]
    binding['write_mask_hex'] = 'f00f00' + 'ff' * (binding['size'] - 3)
    return device, engine




def test_all_zero_mask_issues_no_read_or_write():
    adapter = ReplayAdapter()
    engine = workflow(adapter)
    result = asyncio.run(engine.write_masked_memory({'service': 'MemoryWrite', 'address': 4096,
        'count': 2, 'data_hex': 'ffff', 'write_mask_hex': '0000'}))
    assert result == [] and not adapter.requests


def test_unavailable_preservation_read_never_issues_the_affected_write():
    class Unavailable:
        def __init__(self, inner):
            self.inner = inner

        async def exchange(self, request):
            if request['service'] == 'MemoryRead' and request['address'] == 0xfffc:
                raise TimeoutError('No preservation data')
            return await self.inner.exchange(request)

        def close(self):
            self.inner.close()
    device, engine = masked_download(Unavailable)
    report = asyncio.run(engine.run())
    assert not report['success'] and report['error']['type'] == 'TimeoutError'
    assert not any(r['service'] == 'MemoryWrite' and r['address'] == 0xfffc for r in report['trace'])
    assert bytes(device.memory[a] for a in range(0xfffc, 0xffff)).hex() == '3c965a'


def test_relative_masks_survive_binding_and_the_64k_boundary():
    op = {'operation': 'LdCtrlWriteRelMem', 'attributes': {'Size': '4'},
          'target': {'kind': 'runtime_table_reference', 'object_index': 4},
          'image_bindings': [{'offset': 0, 'size': 4, 'data_hex': '01020304', 'write_mask_hex': '00ff0ff0'}]}
    parts = plan_relative_transfer(op, bytes.fromhex('0000fffe'), allocated_size=4, capacity=APDUCapacity())
    assert [(p['service'], p['address'], p['write_mask_hex']) for p in parts] == [
        ('MemoryWrite', 65534, '00ff'), ('UserMemoryWrite', 65536, '0ff0')]


def test_full_workflow_preserves_foreign_bits_through_loaded_and_reconnect():
    device, engine = masked_download()
    report = asyncio.run(engine.run())
    assert report['success'], report['error']
    assert bytes(device.memory[a] for a in range(0xfffc, 0xffff)).hex() == 'ac9f5a'
    at_0xfffc = [(r['service'], r['address'], r['count']) for r in report['trace'] if r.get('address') == 0xfffc]
    assert at_0xfffc[:3] == [('MemoryRead', 0xfffc, 2), ('MemoryWrite', 0xfffc, 2), ('MemoryRead', 0xfffc, 2)]  # preserve, write, verify
    writes = [r for r in report['trace'] if r['service'] in {'MemoryWrite', 'UserMemoryWrite'}]
    assert not any(r['address'] <= 0xfffe < r['address'] + r['count'] for r in writes)
    assert report['bytes_verified'] == 294  # The zero-mask byte is never written.


@pytest.mark.parametrize('kind', ['absolute', 'relative'])
def test_short_masks_block_binding_before_execution(kind):
    controls = ('<LdCtrlLoad LsmIdx="3"/><LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="4096" '
                'Size="3" Access="242" MemType="3" SegFlags="0"/><LdCtrlLoadCompleted LsmIdx="3"/>')
    with pytest.raises(ValueError, match='Schreibmaske'):
        app, image, plan = prepare(controls, [{'id': 'S', 'kind': 'absolute', 'address': 4096,
            'size': 3, 'data_hex': '010203', 'write_mask_hex': 'ff'}])
        if kind == 'absolute':
            bind_absolute_transfers(app, image, plan)
        else:
            plan_relative_transfer({'operation': 'LdCtrlWriteRelMem', 'attributes': {'Size': '3'},
                'target': {'kind': 'runtime_table_reference'}, 'image_bindings': [
                    {'offset': 0, 'size': 3, 'data_hex': '010203', 'write_mask_hex': 'ff'}]},
                bytes.fromhex('00001000'), allocated_size=3, capacity=APDUCapacity())
