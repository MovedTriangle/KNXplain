import asyncio
import copy
import pytest

from knxplain.downloads.runtime_image import RuntimeImage, bind_dependencies
from knxplain.downloads.plan import encode_load_event
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from simulation.test_download_core import workflow, ReplayAdapter


def test_fresh_relative_read_supplies_following_write_in_full_workflow():
    device = SimulatedSystemBDevice(); device.memory[0xfffc] = 0xa5
    engine = workflow(SimulatorAdapter(device)); ops = engine.image['bound_load_plan']['operations']
    allocation = next(o for o in ops if o['operation']=='LdCtrlRelSegment' and o['attributes']['LsmIdx']=='4')
    allocation['attributes']['Mode']='0'
    allocation['load_event']=encode_load_event(allocation['operation'],allocation['attributes'])
    pos = next(i for i,o in enumerate(ops) if o['operation']=='LdCtrlWriteRelMem' and o['attributes']['ObjIdx']=='4')
    ops.insert(pos, {'operation':'LdCtrlLoadImageRelMem','attributes':{'ObjIdx':'4','Offset':'0','Size':'207'}})
    for i,o in enumerate(ops): o['index']=i
    engine.image['bound_load_plan']=bind_dependencies(engine.image['bound_load_plan'])
    report = asyncio.run(engine.run())
    assert report['success'],report['error']
    assert device.memory[0xfffc]==0xa5
    assert report['runtime_image_reads'][0]['data_hex'].startswith('a5')


def test_forward_runtime_dependencies_fail_before_connect():
    adapter = ReplayAdapter(); engine = workflow(adapter)
    op = next(o for o in engine.image['bound_load_plan']['operations'] if o['operation']=='LdCtrlWriteRelMem')
    op['runtime_image_source']=[999]
    assert not asyncio.run(engine.run())['success'] and not adapter.requests


def test_runtime_image_is_bounded_and_missing_dependencies_are_not_defaulted():
    image=RuntimeImage(limit=2)
    read={'operation':'LdCtrlLoadImageMem','attributes':{'Address':'4096','Size':'2'}}
    image.load(read,b'\x12\x34')
    write={'operation':'LdCtrlWriteMem','attributes':{'Address':'4096','Size':'2'},'runtime_image_source':[0]}
    assert image.materialize(write)['image_bindings'][0]['data_hex']=='1234'
    with pytest.raises(ValueError): image.load({**read,'attributes':{'Address':'4098','Size':'1'}},b'\0')
    with pytest.raises(ValueError): RuntimeImage().materialize(write)


def test_absolute_bytes_the_image_defines_win_over_an_earlier_device_read():
    """BCU2 mask procedure: LoadImageMem 278, WriteMem 278 = 01, tables, WriteMem 278 from the image. The new
    address count of the image must be written, not the old count the device returned."""
    image = RuntimeImage()
    image.load({'operation': 'LdCtrlLoadImageMem', 'attributes': {'Address': '278', 'Size': '1'}}, b'\x02')
    write = {'operation': 'LdCtrlWriteMem', 'attributes': {'Address': '278', 'Size': '1'}, 'runtime_image_source': [0],
             'image_bindings': [{'source_segment': 'captured-table-1', 'offset': 278, 'size': 1, 'data_hex': '03'}]}
    assert image.materialize(write)['image_bindings'][0]['data_hex'] == '03'
