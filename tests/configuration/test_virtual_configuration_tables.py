"""Independent byte vectors for the supported bounded virtual link change."""
import asyncio
import copy
import io
import zipfile
from pathlib import Path

import pytest

from knxplain.configuration.archive import verify_archive
from knxplain.configuration.image import build_image, verify_image
from knxplain.configuration.tables import apply_link_additions
from knxplain.products.application import Application
from knxplain.simulation.virtual_device import (ADDRESS, APPLICATION, VirtualDevice, capture, fixture_application,
                                                product_bytes, run_journey)


def test_parameter_and_link_change_are_written_and_freshly_read_together(tmp_path):
    result = asyncio.run(run_journey(tmp_path / 'model.json', {'delay': '7'},
                                    table_additions=[[1, '1/1/2']]))
    assert result['success'], result['workflow']['error']
    assert result['after_hex'] == 'a50007deadbeef0123456789'
    assert result['before_links'] == [[1, '1/1/1']]
    assert result['after_links'] == [[1, '1/1/1'], [1, '1/1/2']]
    assert result['after_table_allocations'] == {
        1: '000209010902', 2: '00020001000100020001', 3: '00010080'}
    assert result['links_verified'] and result['table_allocations_verified']
    assert not result['table_allocations_preserved'] and result['unrequested_bits_preserved']
    assert any(row.get('kind') == 'group_link_addition' for row in result['changes'])
    assert verify_archive((Path(result['artifacts']) / 'candidate.zip').read_bytes())['checks']
    second = asyncio.run(run_journey(tmp_path / 'model.json', {}))
    assert second['success'] and second['after_links'] == result['after_links']
    assert second['table_allocations_preserved']


@pytest.mark.parametrize('additions', [[], [[0, '1/1/2']], [[2, '1/1/2']], [[True, '1/1/2']],
    [[1, '0/0/0']], [[1, '32/1/1']], [[1, '1/8/1']], [[1, '1/1/256']],
    [[1, '1/1/1']], [[1, '1/1/02']], [[1, '1/1/2'], [1, '1/1/2']],
    [[1, '1/1/2'], [1, '1/1/3']], [[1, 'bad']], {'object': 0}])
def test_invalid_or_oversized_links_cannot_mutate_model(tmp_path, additions):
    path = tmp_path / 'model.json'
    with pytest.raises(ValueError):
        asyncio.run(run_journey(path, {}, table_additions=additions))
    state = VirtualDevice(path)
    assert state.state['revision'] == 0 and state.state['load_state'] == 1
    assert state.state['table_regions']['1']['raw_hex'] == '00010901cafe'
    assert not state.lease.exists()


@pytest.mark.parametrize('mutate', [
    pytest.param(lambda image: image.update(table_additions=[[1, '1/1/3']]), id='table_additions'),
    pytest.param(lambda image: image['tables'].update(address_hex='09010903'), id='table_bytes'),
])
def test_candidate_regeneration_binds_actual_table_additions_and_bytes(tmp_path, mutate):
    async def scenario():
        snapshot = await capture(VirtualDevice(tmp_path / 'model.json'))
        app, _, sha = fixture_application()
        image = build_image(app, snapshot, {}, address=ADDRESS, product_sha256=sha,
                            table_additions=[[1, '1/1/2']])
        assert verify_image(app, image, address=ADDRESS, product_sha256=sha)
        assert image['source_snapshot'] == snapshot
        assert not image['bound_load_plan']['blockers']
        bad = copy.deepcopy(image)
        mutate(bad)
        with pytest.raises(ValueError, match='Offline-Abbild stimmt nicht mit Rohaufnahme'): verify_image(app, bad, address=ADDRESS, product_sha256=sha)
    asyncio.run(scenario())


def test_model_crc16_matches_the_known_check_vector():
    from knxplain.simulation.virtual_device import model_crc16
    assert model_crc16(b'123456789') == 0x29b1


def test_journey_reports_the_simulation_only_model_checksum_contract(tmp_path):
    result = asyncio.run(run_journey(tmp_path / 'model.json', {'delay': '7'},
                                    table_additions=[[1, '1/1/2']]))
    contract = result['model_checksum_contract']
    assert contract['simulation_only'] and contract['init'] == 'ffff'
    assert contract['before'][3] == contract['after'][3]
    assert all(contract['before'][obj] != contract['after'][obj] for obj in (1, 2, 4))


def test_unrelated_empty_unknown_branch_does_not_block_a_proven_candidate_or_mutate_model(tmp_path):
    from xml.etree import ElementTree as E
    from knxplain.simulation.virtual_device import PARAMETERS
    async def scenario():
        device = VirtualDevice(tmp_path / 'model.json')
        snapshot = await capture(device)
        app, _, sha = fixture_application()
        choice = E.SubElement(app.program.find('Dynamic'), 'choose', ParamRefId='unknown_selector')
        E.SubElement(choice, 'when', test='1')
        image=build_image(app, snapshot, {PARAMETERS['delay']: '7'}, address=ADDRESS, product_sha256=sha)
        assert image['parameters']=={PARAMETERS['delay']:'7'}
        assert not image['written'] and image['source_snapshot']==snapshot
        assert device.state['revision'] == 0 and not device.lease.exists()
    asyncio.run(scenario())


def link_range_case(tmp_path):
    """The captured object table holds 1 object; the product declares the always active objects 0, 1 and 2."""
    objects = ''.join(f'<ComObject Id="O{n}" Number="{n}" Text="O{n}" CommunicationFlag="Enabled" WriteFlag="Enabled"/>'
                      for n in (0, 2))
    refs = ''.join(f'<ComObjectRef Id="{APPLICATION}_O-{n}" RefId="O{n}"/>' for n in (0, 2))
    uses = ''.join(f'<ComObjectRefRef RefId="{APPLICATION}_O-{n}"/>' for n in (0, 2))
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(product_bytes())) as source, zipfile.ZipFile(buffer, 'w') as target:
        for name in source.namelist():
            data = source.read(name).decode()
            for tag, extra in (('</ComObjectTable>', objects), ('</ComObjectRefs>', refs), ('</Channel>', uses)):
                data = data.replace(tag, extra + tag)
            target.writestr(name, data)
    with zipfile.ZipFile(buffer) as archive:
        app = Application.from_archive(archive, APPLICATION)
    snapshot = asyncio.run(capture(VirtualDevice(tmp_path / 'model.json')))
    assert snapshot['group_object_table']['count'] == 1
    return app, snapshot, [s for s in snapshot['segments'] if s.get('kind') == 'relative']


def test_a_link_addition_to_object_1_of_the_captured_object_table_is_accepted(tmp_path):
    app, snapshot, segments = link_range_case(tmp_path)
    assert apply_link_additions(app, snapshot, segments, [[1, '1/1/2']], {})


@pytest.mark.parametrize('number', [0, 2], ids=['zero', 'past-the-count'])
def test_link_additions_use_object_numbers_1_to_count_like_the_table_rebuild(tmp_path, number):
    app, snapshot, segments = link_range_case(tmp_path)
    with pytest.raises(ValueError, match='erfassten Objekttabelle'):
        apply_link_additions(app, snapshot, segments, [[number, '1/1/2']], {})
