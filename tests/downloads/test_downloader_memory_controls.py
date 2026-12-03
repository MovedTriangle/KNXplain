"""Explicit memory controls over the existing independent offline backend."""
import asyncio
import copy

import pytest

from knxplain.downloads.resources import memory_control_requests
from knxplain.transport.apdu import APDUCapacity
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from simulation.test_download_core import workflow, ReplayAdapter
from configuration.test_download_plan import application
from knxplain.downloads.plan import compile_load_plan


def add_controls(engine, *, mismatch=False):
    operations = engine.image['bound_load_plan']['operations']
    pos = next(i for i, op in enumerate(operations) if op['operation'] == 'LdCtrlWriteRelMem'
               and op['attributes']['ObjIdx'] == '4') + 1
    source = operations[pos - 1]['image_bindings'][0]['data_hex'][:8]
    # Literal expected values only ignore the low nibble of byte zero.
    expected = bytes.fromhex(source)
    expected = bytes([expected[0] ^ (0x10 if mismatch else 0x0f)]) + expected[1:]
    controls = [
        {'operation': 'LdCtrlCompareRelMem', 'attributes': {'ObjIdx': '4', 'Offset': '0', 'Size': '4', 'Mask': 'f0ffffff'},
         'inline_data_hex': expected.hex()},
        {'operation': 'LdCtrlCompareMem', 'attributes': {'Address': str(0xfffc),
             'Size': '4', 'Mask': 'f0ffffff'}, 'inline_data_hex': expected.hex()},
        {'operation': 'LdCtrlWriteMem', 'attributes': {'Address': str(0xfffc), 'Size': '4'},
         'inline_data_hex': source}]
    operations[pos:pos] = controls
    for index, op in enumerate(operations):
        op['index'] = index
    return engine


def test_explicit_memory_controls_execute_and_verify_in_offline_backend():
    engine = add_controls(workflow(SimulatorAdapter(SimulatedSystemBDevice())))
    result = asyncio.run(engine.run())
    assert result['success'], result['error']
    assert len(result['memory_comparisons']) == 2
    assert result['bytes_verified'] == 299
    assert engine.absolute_requests[0]['address'] == 0xfffc


def test_masked_comparison_mismatch_stops_before_subsequent_write_or_restart():
    engine = add_controls(workflow(SimulatorAdapter(SimulatedSystemBDevice())), mismatch=True)
    result = asyncio.run(engine.run())
    assert not result['success'] and 'Memory comparison mismatch' in result['error']['message']
    assert result['state_uncertain'] and not engine.absolute_requests
    assert not any(r['service'] == 'Restart' for r in result['trace'])


@pytest.mark.parametrize('name,attrs,data', [
    ('LdCtrlWriteMem', {'Size': '1'}, '00'),
    ('LdCtrlWriteMem', {'AddressSpace': 'LcSlave', 'Address': '0', 'Size': '1'}, '00'),
    ('LdCtrlWriteMem', {'Address': '65535', 'Size': '2'}, '0000'),
    ('LdCtrlWriteMem', {'AddressSpace': 'User', 'Address': '1048575', 'Size': '2'}, '0000'),
    ('LdCtrlWriteMem', {'Address': '4096', 'Size': '2'}, '00'),
    ('LdCtrlCompareMem', {'Address': '4096', 'Size': '2', 'Mask': 'ff'}, '0000'),
    ('LdCtrlCompareRelMem', {'ObjIdx': '99', 'Size': '2'}, '0000'),
])
def test_invalid_late_memory_controls_fail_before_connection(name, attrs, data):
    adapter = ReplayAdapter()
    engine = workflow(adapter)
    operations = engine.image['bound_load_plan']['operations']
    operations.insert(-1, {'operation': name, 'attributes': attrs, 'inline_data_hex': data})
    for index, op in enumerate(operations):
        op['index'] = index
    report = asyncio.run(engine.run())
    assert not report['success'] and not adapter.requests


def test_direct_memory_chunking_uses_declared_address_space_and_budget():
    op = {'operation': 'LdCtrlWriteMem', 'attributes': {'AddressSpace': 'User', 'Address': '65530', 'Size': '6'},
          'inline_data_hex': '010203040506'}
    original = copy.deepcopy(op)
    parts = memory_control_requests(op, capacity=APDUCapacity(8, 8))
    assert [(p['service'], p['address'], p['count']) for p in parts] == [
        ('UserMemoryWrite', 65530, 3), ('UserMemoryWrite', 65533, 3)]
    assert op == original


def test_user_memory_never_binds_an_absolute_standard_memory_capture():
    app = application('<LoadProcedure><LdCtrlWriteMem AddressSpace="User" Address="4096" Size="2"/></LoadProcedure>')
    image = {'segments': [{'id': 'standard', 'kind': 'absolute', 'address': 4096, 'size': 2, 'data_hex': 'aabb'}]}
    plan = compile_load_plan(app, image)
    assert not plan['operations'][0]['image_bindings']
    assert 'incomplete_transfer_image' in {b['code'] for b in plan['blockers']}
    image['segments'][0]['address_space'] = 'User'
    assert compile_load_plan(app, image)['operations'][0]['image_bindings'][0]['data_hex'] == 'aabb'
