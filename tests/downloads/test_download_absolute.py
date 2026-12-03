from fixture_data import fixture_path
import copy
import json
from pathlib import Path
from xml.etree import ElementTree as E

import pytest

from knxplain.products.application import Application
from knxplain.configuration.image import build_image
from knxplain.downloads.absolute import bind_absolute_transfers
from knxplain.downloads.plan import compile_load_plan
from knxplain.downloads.resources import build_resources, bind_load_plan
from configuration.test_download_plan import application


def prepare(controls,segments):
    app=application('<LoadProcedure>'+controls+'</LoadProcedure>')
    app.program.set('MaskVersion','MV-0705');app=Application(app.program)
    image={'segments':segments}
    image['load_plan']=compile_load_plan(app,image)
    return app,image,bind_load_plan(app,image,build_resources(app,image))


LOAD='''<LdCtrlLoad LsmIdx="3"/><LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="4096" Size="3" Access="242" MemType="3" SegFlags="128"/>
<LdCtrlTaskCtrl1 LsmIdx="3" Address="4096" Count="1"/><LdCtrlLoadCompleted LsmIdx="3"/>'''


def test_absolute_data_phase_is_bound_before_completion_and_task_control_encoded():
    app,image,source=prepare(LOAD,[{'id':'S','kind':'absolute','address':4096,'size':3,'data_hex':'010203'}])
    original=copy.deepcopy(source)
    plan=bind_absolute_transfers(app,image,source)
    transfer=plan['absolute_transfers'][0]
    assert transfer['before_operation']==3 and transfer['allocation_index']==1
    assert transfer['data_hex']=='010203' and transfer['source_segment_ids']==['S']
    assert plan['operations'][2]['prepared_load_event']['data_hex']=='03041000010000000000'
    assert not plan['blockers'] and source==original and not plan['executable']


def test_background_and_supplemental_unverified_bytes_cannot_fill_missing_transfer():
    app,image,source=prepare(LOAD,[])
    image['supplemental_segments']=[{'id':'S','address':4096,'size':3,'data_hex':'010203'}]
    image['manufacturer_background']={'segments':[{'id':'S','size':3,'data_hex':'010203'}]}
    plan=bind_absolute_transfers(app,image,source)
    assert not plan['absolute_transfers']
    assert any(b['rule']=='ets_abs_segment_without_image_no_transfer' for b in plan['bindings'])


def test_neighbour_table_bytes_never_fill_a_mismatched_allocation_window():
    controls=LOAD.replace('LsmIdx="3"','LsmIdx="1"')
    app,image,source=prepare(controls,[])
    image['table_segments']=[{'object_index':1,'address':4096,'size':1,'data_hex':'01'},
                             {'object_index':2,'address':4097,'size':2,'data_hex':'0203'}]
    plan=bind_absolute_transfers(app,image,source)
    assert not plan['absolute_transfers']
    assert any(b['code']=='absolute_table_geometry_mismatch' for b in plan['blockers'])


SEGMENT={'id':'S','kind':'absolute','address':4096,'size':3,'data_hex':'010203'}
OVERLAPPING_ALLOCATION='<LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="4097" Size="2" Access="242" MemType="3" SegFlags="128"/>'


@pytest.mark.parametrize('controls,segments',[
    pytest.param(LOAD.replace('<LdCtrlLoad LsmIdx="3"/>',''),[SEGMENT],id='without_load'),
    pytest.param(LOAD.replace('<LdCtrlLoadCompleted LsmIdx="3"/>',''),[SEGMENT],id='without_complete'),
    pytest.param(LOAD,[SEGMENT,dict(SEGMENT,id='DUP')],id='overlapping_sources'),
    pytest.param(LOAD.replace('<LdCtrlTaskCtrl1',OVERLAPPING_ALLOCATION+'<LdCtrlTaskCtrl1'),[SEGMENT],id='overlapping_allocations')])
def test_inconsistent_absolute_phases_stay_blocked(controls,segments):
    app,image,source=prepare(controls,copy.deepcopy(segments))
    plan=bind_absolute_transfers(app,image,source)
    assert plan['blockers'] and not plan['absolute_transfers']


def test_real_gira_binds_captured_ranges_and_explicitly_derived_hidden_defaults():
    product=fixture_path('projects/haus/products/Gira_ETS6_product_data.knxprod')
    reading=fixture_path('projects/haus/device-readings/1.1.4.json')
    snapshot=json.loads(reading.read_text())['snapshot'];app=Application.load(product,snapshot['application'])
    image=build_image(app,snapshot,{},address='1.1.4',product_sha256=snapshot['source_sha256'])
    plan=image['bound_load_plan']
    assert [(t['address'],t['size']) for t in plan['absolute_transfers']]==[(0x4000,27),(0x401b,995),(0x43ff,875),(0x476a,1091),(0x4bad,2),(0x4baf,134)]
    assert sum(t['size'] for t in plan['absolute_transfers'])==3124
    assert not plan['blockers']
    hidden=next(s for s in image['segments'] if s['address']==19373)
    assert hidden['data_hex']=='0101' and hidden['source']=='ets_parameter_policy' and not hidden['device_values']
    assert not plan['executable'] and not image['download_ready']
