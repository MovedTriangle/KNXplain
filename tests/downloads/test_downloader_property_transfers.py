import asyncio

import pytest


def test_property_compare_combines_explicit_mask_with_known_image_bits():
    from knxplain.downloads.property_transfers import comparison_data
    op={'attributes':{'Mask':'f0ff'},'prepared_data_hex':'ab12','write_mask_hex':'ff0f'}
    assert comparison_data(op)==(bytes.fromhex('ab12'),bytes.fromhex('f00f'))
    with pytest.raises(ValueError):comparison_data({**op,'write_mask_hex':'ff'})

from knxplain.downloads.property_transfers import write_property, plan_write, declaration
from knxplain.downloads.runtime import PropertyDescription
from knxplain.downloads.targets import runtime_mapping, resolve_targets
from knxplain.transport import apdu as wire
from simulation.test_download_core import workflow
from configuration.test_download_plan import application


class PropertyAdapter:
    def __init__(self, fail_at=None):
        self.data = bytearray.fromhex('3c965a123456')
        self.requests = []
        self.fail_at = fail_at
    async def exchange(self, request):
        self.requests.append(dict(request))
        start, count = request['start_index']-1, request['count']
        if request['service'] == 'WriteProperty':
            if sum(r['service'] == 'WriteProperty' for r in self.requests) == self.fail_at:
                raise TimeoutError('Applied/unknown property delivery')
            self.data[start:start+count] = request['data']
        raw = bytes(self.data[start:start+count])
        return {**request, 'data':raw, '_apdu':{
            'request_hex':wire.encode_request(request).hex(),
            'response_hex':wire.encode_response(request, raw).hex()}}
    def close(self): pass


def setup(mask=None, count=6):
    adapter = PropertyAdapter()
    engine = workflow(adapter)
    engine.capacity = wire.APDUCapacity(8, 8)
    engine.contract['properties'][4, 99] = {'pdt':2, 'width':1}
    engine.objects = {4:4}
    engine.descriptions[4, 99] = PropertyDescription(4, 99, 1, 2, True, 6, 15, 15)
    op = {'operation':'LdCtrlWriteProp', 'attributes':{}, 'inline_data_hex':'a50fffabcdef'[:count*2],
          'property_request':{'object_index':4, 'property_id':99, 'start_index':1, 'count':count}}
    if mask is not None: op['write_mask_hex'] = mask
    return engine, adapter, op


def test_property_chunks_and_masks_preserve_bits_and_skip_zero_elements():
    engine, adapter, op = setup('f00f00ffffff')
    asyncio.run(write_property(engine, op))
    assert adapter.data.hex() == 'ac9f5aabcdef'
    writes = [r for r in adapter.requests if r['service'] == 'WriteProperty']
    assert [(r['start_index'], r['count']) for r in writes] == [(1,2),(4,1),(5,2)]
    assert engine.report['property_writes'][0]['completed']
    assert (4,99,3) not in engine.written_properties


def test_property_failure_after_first_chunk_is_not_retried():
    engine, adapter, op = setup(); adapter.fail_at = 2
    with pytest.raises(TimeoutError): asyncio.run(write_property(engine, op))
    assert len([r for r in adapter.requests if r['service']=='WriteProperty']) == 2
    assert engine.report['property_writes'][0]['completed_chunks'] == 1
    assert not engine.report['property_writes'][0]['completed']


def test_atomic_property_never_splits():
    engine, adapter, op = setup()
    engine.contract['properties'][4,99]['atomic'] = True
    with pytest.raises(ValueError): plan_write(op, engine.contract, engine.capacity)


def test_a_short_write_mask_fails_before_io():
    engine, adapter, op = setup()
    op['write_mask_hex']='ff'
    with pytest.raises(ValueError): asyncio.run(write_property(engine, op))
    assert not adapter.requests


def test_property_rights_are_checked_even_for_supported_fixed_types():
    engine, adapter, op = setup()
    engine.descriptions[4,99] = PropertyDescription(4,99,1,2,False,6,15,15)
    with pytest.raises(ValueError): asyncio.run(write_property(engine, op))
    assert not adapter.requests


@pytest.fixture
def two_objects_of_one_type():
    return application('', profile='<MaskVersion><HawkConfigurationData><InterfaceObjects>'
        '<InterfaceObject Index="4" ObjectType="3"/><InterfaceObject Index="8" ObjectType="3"/>'
        '</InterfaceObjects></HawkConfigurationData></MaskVersion>')


def test_object_type_occurrence_is_zero_based_and_preserved_through_resolution(two_objects_of_one_type):
    ops = resolve_targets(two_objects_of_one_type, [{'operation':'LdCtrlWriteProp','attributes':{'ObjType':'3','Occurrence':'1','PropId':'99'}}])
    assert ops[0]['attributes']['ObjIdx']=='8' and ops[0]['source_target']['Occurrence']=='1'


def test_a_negative_object_type_occurrence_is_refused(two_objects_of_one_type):
    with pytest.raises(ValueError):
        resolve_targets(two_objects_of_one_type,[{'operation':'LdCtrlWriteProp','attributes':{'ObjType':'3','Occurrence':'-1','PropId':'99'}}])


def test_runtime_mapping_assigns_the_occurrences_of_the_device_object_list():
    assert runtime_mapping([0,3,9,3], {'types':{4:3,8:3},'occurrences':{4:0,8:1}}) == {4:1,8:3}


def test_runtime_mapping_refuses_an_object_type_without_occurrence_that_the_device_lists_twice():
    with pytest.raises(ValueError): runtime_mapping([0,3,3], {'types':{4:3}})


def test_declaration_expands_a_property_to_every_object_of_its_type():
    desc = declaration({'ObjType':'3','PropId':'99','PropType':'PDT_UNSIGNED_CHAR','MaxElements':'6',
        'ReadAccess':'15','WriteAccess':'2','Writable':'true'}, {4:3,8:3})
    assert [d.object_index for d in desc]==[4,8]


def test_runtime_mapping_reaches_the_adapter_and_property_read_updates_payload():
    from knxplain.downloads.runtime_image import RuntimeImage
    engine,adapter,op=setup(count=2)
    engine.objects={4:7}
    engine.descriptions[7,99]=PropertyDescription(7,99,1,2,True,6,15,15)
    runtime=RuntimeImage()
    read={'operation':'LdCtrlLoadImageProp','attributes':{},'property_request':dict(op['property_request'])}
    runtime.load(read,b'\x12\x34')
    op.pop('inline_data_hex');op['runtime_image_source']=[0]
    asyncio.run(write_property(engine,runtime.materialize(op)))
    assert adapter.data[:2]==b'\x12\x34'
    assert all(r['object_index']==7 for r in adapter.requests)
