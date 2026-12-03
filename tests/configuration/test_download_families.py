"""Offline load plans for every mask family with group communication.

Synthetic products and protocol peers (family_products); no hardware evidence and no bus access. Mask procedures
come from the bundled mask files; byte layouts follow docs/developer/configuration/communication-tables.md.
"""
import copy

import pytest

from knxplain.configuration.image import build_image
from family_products import (ADDRESS, ASSOCIATION, MEMORY_OBJECTS, PL_ADDRESS, PROGRAM, M112_OBJECTS, M112_PROCEDURE,
                             LINKED, Peer, block, capture, header, linked_bcu,
                             product, system1, system1_full, system2, system300, system300_legacy, system7, system_b,
                             SYSTEM300_PARAMETER)

LSM_EVENTS = {'LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted'}


def image(app, snapshot, **kwargs):
    return build_image(app, snapshot, {}, address='1.1.1', product_sha256='a' * 64, **kwargs)


def system2_full(style_byte=0):
    """Every byte the BCU2 LSM procedure writes (0x100..0x46F) lies in a captured segment: the association table
    lies in page 1, so the segment with its pointer 0x111 is read too."""
    segments = {'H': (256, 22), 'AT': (278, 20), 'ZT': (298, 20), 'OT': (318, 40), 'S1': (358, 778)}
    app = product('MV-0020', segments)
    memory = {256: header(298 & 0xFF)[:21] + bytes([style_byte]), 278: block(ADDRESS, 20),
              298: block(ASSOCIATION, 20), 318: block(MEMORY_OBJECTS, 40), 358: block(b'\x2a', 778)}
    props = {(3, 13): PROGRAM, (3, 5): b'\1', (1, 5): b'\1', (2, 5): b'\1', (1, 7): b'\1\x16', (2, 7): b'\1\x2a'}
    return app, Peer(memory=memory, properties=props)


def raw_capture(app, peer):
    import asyncio
    from knxplain.configuration.reader import read_configuration
    from family_products import Management, WirePeer
    return asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))


@pytest.mark.parametrize('mask,ranges', [('MV-0011', [(256, 1), (260, 9), (270, 8)]),
                                         ('MV-0020', [(256, 1), (259, 10), (270, 8)])])
def test_capture_records_the_memory_the_mask_procedure_writes_outside_product_segments(mask, ranges):
    app, peer = linked_bcu(mask)
    snapshot = raw_capture(app, peer)
    assert snapshot['tables']['links'] == [[1, '1/0/1']]
    procedure = snapshot['procedure_segments']
    assert [(s['address'], s['size'], s['source']) for s in procedure] == [(*r, 'mask_procedure') for r in ranges]
    assert bytes.fromhex(procedure[-1]['data_hex'])[0x111 - 270] == 0x1B


@pytest.mark.parametrize('mask', ['MV-0011', 'MV-0020'])
def test_a_link_change_moves_the_association_pointer_and_plans_without_gaps(mask):
    from knxplain.configuration.image import verify_image
    app, peer = linked_bcu(mask)
    candidate = image(app, raw_capture(app, peer), table_configuration={'links': LINKED, 'flags': {}})
    verify_image(app, candidate, address='1.1.1', product_sha256='a' * 64)
    bound = candidate['bound_load_plan']
    assert bound['blockers'] == [] and candidate['tables']['links'] == LINKED
    assert candidate['tables']['association_location'] == 285
    write = next(o for o in operations(bound, 'LdCtrlWriteMem') if o['attributes']['Address'] == '270')
    assert bytes.fromhex(write['image_bindings'][0]['data_hex'])[0x111 - 270] == 0x1D


def programmed(peer, candidate):
    """The peer after a download of the candidate: one flat memory block with every image byte written."""
    flat = bytearray(1200)
    for base, data in peer.data.items():
        flat[base:base + len(data)] = data
    for kind in ('segments', 'table_segments', 'procedure_segments'):
        for s in candidate.get(kind, []):
            flat[s['address']:s['address'] + s['size']] = bytes.fromhex(s['data_hex'])
    return Peer(memory={0: bytes(flat)}, properties=peer.props)


def image_memory(snapshot):
    return {s['address'] + i: b for kind in ('segments', 'table_segments', 'procedure_segments')
            for s in snapshot.get(kind, []) for i, b in enumerate(bytes.fromhex(s['data_hex']))}


@pytest.mark.parametrize('mask', ['MV-0011', 'MV-0012'])
def test_system1_recapture_follows_the_moved_association_table(mask):
    app, peer = linked_bcu(mask)
    candidate = image(app, raw_capture(app, peer), table_configuration={'links': LINKED, 'flags': {}})
    fresh = raw_capture(app, programmed(peer, candidate))
    assert fresh['tables'] == candidate['tables'] and fresh['tables']['association_location'] == 285
    assert [(s['address'], s['size'], s['extent_source']) for s in fresh['table_segments']] == \
        [(278, 7, 'device_pointer'), (285, 18, 'device_pointer')]
    assert image_memory(fresh) == image_memory(candidate)
    from knxplain.configuration.decoding import decode_snapshot
    decode_snapshot(app, fresh, address='1.1.1', product_sha256='a' * 64)  # device locations need no MCB evidence


def test_a_dynamic_association_table_outside_the_relocation_rule_is_refused():
    from knxplain.configuration.errors import ConfigurationReadError
    app, peer = linked_bcu('MV-0011')
    peer.patch(0x111, b'\x20')  # 0x120: neither the product location 0x11B nor directly behind the addresses
    peer.patch(0x120, b'\x00')
    with pytest.raises(ConfigurationReadError, match='Zuordnungstabelle liegt außerhalb'):
        raw_capture(app, peer)


def test_without_dynamic_management_a_moved_association_table_is_still_refused():
    from knxplain.configuration.errors import ConfigurationReadError
    app, peer = system1_full()
    peer.patch(0x111, b'\x2c')
    peer.patch(0x12C, b'\x00')
    with pytest.raises(ConfigurationReadError, match='widersprechen sich'):
        raw_capture(app, peer)


def test_a_device_pointer_extent_outside_the_relocation_rule_is_refused_by_the_image():
    app, peer = linked_bcu('MV-0011')
    snapshot = raw_capture(app, peer)
    snapshot['table_segments'][1]['size'] -= 1
    with pytest.raises(ValueError, match='Gerätezeiger'):
        image(app, snapshot)


def test_a_dynamic_snapshot_without_the_0x111_byte_is_refused_by_the_image():
    app, peer = linked_bcu('MV-0020')
    snapshot = raw_capture(app, peer)
    snapshot.pop('procedure_segments')
    with pytest.raises(ValueError, match='0x111 wurde nicht ausgelesen'):
        image(app, snapshot)


def test_a_stored_snapshot_with_a_patched_0x111_byte_is_refused_by_the_image():
    import hashlib
    app, peer = linked_bcu('MV-0020')
    snapshot = raw_capture(app, peer)
    segment = next(s for s in snapshot['procedure_segments'] if s['address'] <= 0x111 < s['address'] + s['size'])
    raw = bytearray.fromhex(segment['data_hex'])
    raw[0x111 - segment['address']] = 0x1D
    segment.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
    with pytest.raises(ValueError, match='0x111 widerspricht'):
        image(app, snapshot)


def test_dynamic_extents_name_the_failed_bound():
    from knxplain.configuration.communication_capture import DynamicTableBounds, dynamic_extents
    app, peer = linked_bcu('MV-0011')
    tables = raw_capture(app, peer)['tables']
    with pytest.raises(DynamicTableBounds, match='Adresstabelle'):
        dynamic_extents(app, dict(tables, address_location=280), [])
    with pytest.raises(DynamicTableBounds, match='weder an ihrer Produktadresse noch direkt hinter'):
        dynamic_extents(app, dict(tables, association_location=288), [])
    with pytest.raises(DynamicTableBounds, match='Reservierung'):
        dynamic_extents(app, dict(tables, association_hex='05' + '00' * 10), [])  # ends at 294 > 0x11B + 1+2·4
    with pytest.raises(DynamicTableBounds, match='Lesesegment'):
        dynamic_extents(app, tables, [{'address': 290, 'size': 2}])


def test_a_procedure_range_that_differs_from_the_mask_procedure_is_refused():
    app, peer = linked_bcu('MV-0011')
    snapshot = raw_capture(app, peer)
    snapshot['procedure_segments'][0]['address'] = 257
    with pytest.raises(ValueError, match='Maskenprozedur'):
        image(app, snapshot)


SYSTEM300_PROCEDURE = """<LoadProcedures><LoadProcedure>
  <LdCtrlConnect/>
  <LdCtrlWriteProp ObjType="1" Occurrence="0" PropId="23" StartElement="1" Count="1"/>
  <LdCtrlWriteProp ObjType="2" Occurrence="0" PropId="23" StartElement="1" Count="1"/>
  <LdCtrlWriteProp ObjType="9" Occurrence="0" PropId="51" StartElement="1" Count="1"/>
  <LdCtrlRestart/>
</LoadProcedure></LoadProcedures>"""


def system300_with(procedure):
    from family_products import system300
    _, peer = system300()
    app = product('MV-0300-01000001000000000000', {}, tables=False, property_parameter=True,
                  extra_static=procedure, attributes='LoadProcedureStyle="ProductProcedure"' if procedure else '')
    return app, peer


def test_system300_capture_records_the_device_objects_of_its_tables():
    app, peer = system300_with('')
    assert capture(app, peer)['table_properties'] == [
        {'resource': 'GroupAddressTable', 'object_type': 1, 'object_index': 4, 'property_id': 23},
        {'resource': 'GroupAssociationTable', 'object_type': 2, 'object_index': 3, 'property_id': 23},
        {'resource': 'GroupObjectTable', 'object_type': 9, 'object_index': 1, 'property_id': 51}]


def test_system300_product_procedure_writes_the_three_table_properties():
    from family_products import PROPERTY_ASSOCIATIONS, PROPERTY_OBJECTS
    app, peer = system300_with(SYSTEM300_PROCEDURE)
    candidate = image(app, capture(app, peer))
    assert candidate['evidence']['tables']['status'] == 'captured'
    assert candidate['evidence']['group_objects'] == {'status': 'captured', 'bytes': 48}
    bound = candidate['bound_load_plan']
    assert bound['blockers'] == []
    written = {(o['source_target']['ObjType'], o['attributes']['PropId']): (o['prepared_attributes']['Count'],
                                                                            o['prepared_data_hex'])
               for o in operations(bound, 'LdCtrlWriteProp')}
    assert written == {('1', '23'): ('2', ADDRESS[3:].hex()), ('2', '23'): ('3', PROPERTY_ASSOCIATIONS.hex()),
                       ('9', '51'): ('8', PROPERTY_OBJECTS.hex())}


def test_system300_without_a_product_procedure_gets_a_clear_blocker():
    app, peer = system300_with('')
    bound = plan(app, capture(app, peer))
    assert {'code': 'mask_without_load_procedure'} in bound['blockers'] and not bound['instruction_graph_complete']


def system300_two_objects():
    """Objects 1 and 2 on 1/1/1; entry byte 1 = communication, read, write, priority low (repacks unchanged)."""
    app = product('MV-0300-01000001000000000000', {}, tables=False, property_parameter=True, com_objects=(1, 2),
                  extra_static=SYSTEM300_PROCEDURE, attributes='LoadProcedureStyle="ProductProcedure"',
                  property_object=SYSTEM300_PARAMETER[0])
    at = SYSTEM300_PARAMETER[1], 80
    props = {(0, 72): bytes.fromhex('01000001000000000000'), (0, 71): (2, bytes.fromhex('00000009000300020001')),
             (2, 13): PROGRAM, (2, 5): b'\1', (4, 5): b'\1', (3, 5): b'\1', (4, 23): (2, bytes.fromhex('0901')),
             (3, 23): (4, bytes.fromhex('0001000100010002')), (1, 51): (6, bytes.fromhex('aa1faaaaaaaa' * 2)),
             at: (1, b'\x2a')}
    descriptions = {(4, 23): 0x12, (3, 23): 20, (1, 51): 0x16, at: 2}  # PDT_GENERIC_02 as the mask declares
    return app, Peer(properties=props, descriptions=descriptions)


def system300_writes(configuration):
    app, peer = system300_two_objects()
    from knxplain.configuration.image import verify_image
    candidate = image(app, raw_capture(app, peer), table_configuration=configuration)
    verify_image(app, candidate, address='1.1.1', product_sha256='a' * 64)
    bound = candidate['bound_load_plan']
    assert bound['blockers'] == []
    return {o['source_target']['ObjType']: (int(o['prepared_attributes']['Count']), o['prepared_data_hex'])
            for o in operations(bound, 'LdCtrlWriteProp')}


def test_system300_flag_change_rewrites_only_byte_1_of_that_object_entry():
    on = {'communication': True, 'read': True, 'write': True, 'transmit': True, 'update': False,
          'read_on_init': False}
    before = system300_writes({'links': [[1, '1/1/1'], [2, '1/1/1']], 'flags': {}})
    after = system300_writes({'links': [[1, '1/1/1'], [2, '1/1/1']], 'flags': {'2': on}})
    assert before['9'] == (2, 'aa1faaaaaaaa' * 2)
    assert after['9'] == (2, 'aa1faaaaaaaa' + 'aa5faaaaaaaa') and after['1'] == before['1']
    assert after['2'] == before['2']


def test_system300_link_change_rewrites_address_and_association_data_and_counts():
    writes = system300_writes({'links': [[1, '1/1/1'], [2, '1/1/2']], 'flags': {}})
    # Both captured links send (one per object). Object 2 loses its sending link, so its new link 1/1/2 is promoted
    assert writes['1'] == (2, '09010902') and writes['2'] == (2, '0001000100020002')


def test_system300_removes_the_write_prop_of_an_empty_table_like_ets():
    """S300:1556 (OT 1) and S300:1609 (OT 2): an empty table removes its WriteProp load control."""
    writes = system300_writes({'links': [], 'flags': {}})
    assert set(writes) == {'9'} and writes['9'][0] == 2
    app, peer = system300_two_objects()
    candidate = image(app, raw_capture(app, peer), table_configuration={'links': [], 'flags': {}})
    removed = [(r['rule'], r['object_type'], r['property_id'])
               for r in candidate['load_plan']['native_execution_preparation'] if r['rule'].startswith('ets_system300')]
    assert removed == [('ets_system300_empty_table', 1, 23), ('ets_system300_empty_table', 2, 23)]


def test_system300_removes_the_write_prop_of_object_type_9_pid_52_without_partial_parameter_load():
    """S300:1481 then S300:1451: OT 9 PID 52 stays only with PartialLoadParameters."""
    procedure = SYSTEM300_PROCEDURE.replace(
        '<LdCtrlRestart/>', '<LdCtrlWriteProp ObjType="9" Occurrence="0" PropId="52" StartElement="1" Count="1" '
                            'InlineData="00"/><LdCtrlRestart/>')
    app, peer = system300_with(procedure)
    bound = plan(app, capture(app, peer))
    assert [o['attributes']['PropId'] for o in operations(bound, 'LdCtrlWriteProp')] == ['23', '23', '51']


PID_52 = {'operation': 'LdCtrlWriteProp', 'source': 'product',
          'attributes': {'ObjType': '9', 'Occurrence': '0', 'PropId': '52', 'StartElement': '1', 'Count': '1'}}


def system300_pid_52_image(objects):
    app, peer = system300_with('')
    snapshot = capture(app, peer)
    group = dict(snapshot['group_object_table'], data_hex=objects.hex())
    return app, {'tables': snapshot['tables'], 'group_object_table': group}


def test_system300_pid_52_with_partial_parameter_load_takes_the_object_count():
    """S300:1976 num4 = 6 * (objects), S300:1730 num4 != 0 and S300:1481 PartialLoadParameters → S300:1713 Count =
    num4 / 6, otherwise S300:1451 removes the control."""
    from knxplain.downloads.load_rules import normalize_controls
    app, image = system300_pid_52_image(bytes(6 * 8))
    result, _ = normalize_controls(app, image, [PID_52], partial_parameters=True)
    assert result[0]['attributes']['Count'] == '8' and result[0]['source_attributes']['Count'] == '1'
    assert normalize_controls(app, image, [PID_52])[0] == []


def test_system300_pid_52_with_partial_parameter_load_is_removed_without_objects():
    from knxplain.downloads.load_rules import normalize_controls
    app, image = system300_pid_52_image(b'')
    result, records = normalize_controls(app, image, [PID_52], partial_parameters=True)
    assert result == [] and records[0]['rule'] == 'ets_system300_partial_object_table'
    assert normalize_controls(app, image, [PID_52])[0] == []


def test_system300_table_objects_must_match_the_mask_resources():
    app, peer = system300_with('')
    snapshot = capture(app, peer)
    snapshot['table_properties'][0]['object_type'] = 2
    with pytest.raises(ValueError, match='Tabellenobjekt'):
        image(app, snapshot)


def plan(app, snapshot):
    return image(app, snapshot)['bound_load_plan']


def operations(bound, name):
    return [o for o in bound['operations'] if o['operation'] == name]


@pytest.mark.parametrize('family', [lambda: system1('MV-0011'), lambda: system1('MV-1011'), system2, system7,
                                    system300_legacy], ids=['0011', '1011', '0020', '0701', '0300-legacy'])
def test_memory_family_images_accept_their_captured_table_code_segments(family):
    app, peer = family()
    evidence = image(app, capture(app, peer))['evidence']
    assert evidence['tables']['status'] == 'captured'
    assert {a['extent_source'] for a in evidence['tables']['allocations']} == {'product_code_segment'}
    assert {a['object_index'] for a in evidence['tables']['allocations']} == {1, 2}


def test_a_table_code_segment_that_differs_from_the_product_extent_is_refused():
    app, peer = system7()
    snapshot = capture(app, peer)
    snapshot['table_segments'][0]['address'] += 1
    with pytest.raises(ValueError, match='Tabellen'):
        image(app, snapshot)


def test_bcu2_capture_records_its_lsm_management_style():
    assert capture(*system2())['management_style'] == 'lsm'


def test_bcu2_lsm_plan_binds_every_write_and_encodes_its_load_events():
    app, peer = system2_full()
    bound = plan(app, capture(app, peer))
    assert bound['blockers'] == [] and bound['resource_binding_complete']
    events = [o for o in bound['operations'] if o['operation'] in LSM_EVENTS]
    assert len(events) == 5 and all(o['load_event']['target']['lsm_index'] == int(o['attributes']['LsmIdx'])
                                    for o in events)
    tables = next(o for o in operations(bound, 'LdCtrlWriteMem') if o['attributes']['Address'] == '281')
    assert [b['source_segment'] for b in tables['image_bindings']] == ['OT', 'S1', 'captured-table-1',
                                                                       'captured-table-2']


def test_bcu2_in_simple_style_gets_no_lsm_procedure():
    app, peer = system2_full()
    snapshot = capture(app, peer)
    snapshot['management_style'] = 'simple'
    bound = plan(app, snapshot)
    assert {'code': 'load_procedure_unavailable_for_management_style', 'management_style': 'simple'} \
        in bound['blockers']
    assert not operations(bound, 'LdCtrlLoad') and not bound['instruction_graph_complete']


def test_bcu2_without_recorded_management_style_is_not_planned():
    app, peer = system2_full()
    snapshot = capture(app, peer)
    del snapshot['management_style']
    assert {'code': 'management_style_unresolved'} in plan(app, snapshot)['blockers']


@pytest.mark.parametrize('mask', ['MV-0011', 'MV-1011'])
def test_system1_plan_is_pure_memory_writes_without_blockers(mask):
    app, peer = system1_full(mask)
    bound = plan(app, capture(app, peer))
    assert bound['blockers'] == [] and bound['resource_binding_complete']
    assert {o['operation'] for o in bound['operations']} <= {'LdCtrlConnect', 'LdCtrlWriteMem', 'LdCtrlLoadImageMem',
                                                              'LdCtrlRestart'}
    assert not any('load_event' in o for o in bound['operations']) and bound['absolute_transfers'] == []


LEGACY_PROCEDURE = """<LoadProcedures><LoadProcedure>
  <LdCtrlConnect/>
  <LdCtrlUnload LsmIdx="1"/><LdCtrlUnload LsmIdx="2"/><LdCtrlUnload LsmIdx="3"/>
  <LdCtrlLoad LsmIdx="1"/>
  <LdCtrlAbsSegment LsmIdx="1" SegType="0" Address="278" Size="9" Access="0" MemType="3" SegFlags="0"/>
  <LdCtrlTaskSegment LsmIdx="1" Address="278"/>
  <LdCtrlLoadCompleted LsmIdx="1"/>
  <LdCtrlLoad LsmIdx="2"/>
  <LdCtrlAbsSegment LsmIdx="2" SegType="0" Address="384" Size="9" Access="0" MemType="3" SegFlags="0"/>
  <LdCtrlTaskSegment LsmIdx="2" Address="384"/>
  <LdCtrlLoadCompleted LsmIdx="2"/>
  <LdCtrlLoad LsmIdx="3"/>
  <LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="416" Size="29" Access="0" MemType="3" SegFlags="0"/>
  <LdCtrlTaskSegment LsmIdx="3" Address="416"/>
  <LdCtrlLoadCompleted LsmIdx="3"/>
  <LdCtrlRestart/>
</LoadProcedure></LoadProcedures>"""


def system7_product_procedure():
    _, peer = system7()
    loaded = product('MV-0701', {'AT': (16384, 9), 'ZT': (16640, 9), 'OT': (16896, 39), 'S1': (4096, 1)},
                     extra_static=M112_PROCEDURE, attributes='LoadProcedureStyle="ProductProcedure"')
    expected = {16384: (1, block(ADDRESS, 9)), 16640: (2, block(ASSOCIATION, 9)), 16896: (3, M112_OBJECTS),
                4096: (3, b'\x2a')}
    return loaded, peer, expected


def system300_legacy_product_procedure():
    """Application LSM 3 lies in device object 7; the task segment still belongs to the application."""
    _, peer = system300_legacy()
    loaded = product('MV-0300-01000000000000000000', {'AT': (278, 9), 'ZT': (384, 9), 'OT': (416, 29)},
                     property_parameter=True, extra_static=LEGACY_PROCEDURE,
                     attributes='LoadProcedureStyle="ProductProcedure"')
    expected = {278: (1, block(ADDRESS, 9)), 384: (2, block(ASSOCIATION, 9)), 416: (3, MEMORY_OBJECTS)}
    return loaded, peer, expected


@pytest.mark.parametrize('family', [system7_product_procedure, system300_legacy_product_procedure],
                         ids=['0701', '0300-legacy'])
def test_absolute_transfers_include_tables_and_the_object_table_segment(family):
    app, peer, expected = family()
    bound = plan(app, capture(app, peer))
    assert bound['blockers'] == []
    transfers = {t['address']: (t['lsm_index'], bytes.fromhex(t['data_hex'])) for t in bound['absolute_transfers']}
    assert transfers == expected
    assert all('load_event' in o for o in bound['operations'] if o['operation'] in LSM_EVENTS)
    task = next(t for t in bound['task_bindings'] if t['operation'] == 'LdCtrlTaskSegment' and
                bound['operations'][t['index']]['attributes']['LsmIdx'] == '3')
    assert task['source'] == 'ets_task_identity' and task['identity']['number'] == 258


def task_segment_plan(app, lsm, application_object):
    from knxplain.downloads.tasks import bind_task_events
    op = {'operation': 'LdCtrlTaskSegment', 'attributes': {'LsmIdx': str(lsm), 'Address': '0'}, 'index': 0}
    snapshot = {'application_object': application_object, 'management_style': 'lsm'}  # style read by BCU2 only
    return bind_task_events(app, {'source_snapshot': snapshot},
                            {'operations': [op], 'blockers': [], 'bindings': []})


@pytest.mark.parametrize('mask,lsm,application_object,resolved', [
    ('MV-07B0', 3, 4, False), ('MV-07B0', 4, 4, True),  # LSM 3 is the System B group object table
    ('MV-0300-01000000000000000000', 3, 7, True),  # ApplicationLoadControl ImgLocation object 3
    ('MV-0020', 3, 3, True), ('MV-0705', 3, 3, True)])
def test_the_application_task_segment_follows_the_mask_application_load_control(mask, lsm, application_object,
                                                                                resolved):
    bound = task_segment_plan(product(mask, {}), lsm, application_object)
    assert (bound['blockers'] == []) is resolved
    if not resolved:
        assert bound['blockers'] == [{'code': 'task_resource_context_unresolved', 'index': 0, 'lsm_index': lsm}]


@pytest.mark.parametrize('controls', [0, 2], ids=['missing', 'ambiguous'])
def test_an_unidentified_application_does_not_bind_an_object_type_task_segment(controls):
    from knxplain.downloads.load_rules import resources
    from knxplain.downloads.tasks import bind_task_events
    from knxplain.products.application import _child, _children
    app = product('MV-0705', {})
    config = next(c for c in _children(app.mask_definition, 'HawkConfigurationData') if c.get('LegacyVersion') is None)
    holder = _child(config, 'Resources')
    control = next(r for r in resources(app) if r.get('Name') == 'ApplicationLoadControl')
    if controls == 0:
        holder.remove(control)
    else:
        holder.append(copy.deepcopy(control))
    op = {'operation': 'LdCtrlTaskSegment', 'attributes': {'ObjType': '4', 'Address': '0'}, 'index': 0}
    bound = bind_task_events(app, {'source_snapshot': {'management_style': 'lsm'}},
                             {'operations': [op], 'blockers': [], 'bindings': []})
    assert bound['blockers'] == [{'code': 'task_resource_context_unresolved', 'index': 0, 'lsm_index': None}]
    assert bound['task_bindings'] == []


@pytest.mark.parametrize('family,storage,lsm', [
    pytest.param(lambda: system1('MV-0011'), 'memory', False, id='system1'),
    pytest.param(system2, 'memory', True, id='system2'),
    pytest.param(system7, 'memory', True, id='system7'),
    pytest.param(system300_legacy, 'memory', True, id='system300_legacy'),
    pytest.param(system300, 'property', True, id='system300'),
    pytest.param(system_b, 'relative', True, id='system_b'),
])
def test_property_mapped_and_relative_masks_keep_their_gates_from_the_mask_file(family, storage, lsm):
    from knxplain.downloads.mask_features import load_controls, table_storage
    app, _ = family()
    assert (table_storage(app), bool(load_controls(app))) == (storage, lsm)


def test_every_system_b_mask_checks_its_captured_group_object_table():
    from knxplain.configuration.image import inventory
    from family_products import system_b
    app, peer = system_b()
    snapshot = capture(app, peer)
    report = inventory(app, snapshot, address='1.1.1', product_sha256='a' * 64)
    assert report['group_objects'] == {'status': 'captured', 'bytes': 16}
    snapshot['group_object_table']['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='Gruppenobjekttabelle'):
        inventory(app, snapshot, address='1.1.1', product_sha256='a' * 64)


def test_memory_families_keep_the_object_table_in_its_code_segment():
    from knxplain.configuration.image import inventory
    app, peer = system7()
    report = inventory(app, capture(app, peer), address='1.1.1', product_sha256='a' * 64)
    assert report['group_objects'] == {'status': 'in_code_segment'}


def dynamic_controls(app, address_count, end):
    """Product LSM 1/2 allocations as ETS adjusts them: addresses at the table base, associations behind."""
    allocation = {'SegType': '0', 'MemType': '3', 'Access': '0', 'SegFlags': '0'}
    ops = [{'operation': 'LdCtrlAbsSegment', 'attributes': {**allocation, 'LsmIdx': '1', 'Address': '278', 'Size': '9'}},
           {'operation': 'LdCtrlAbsSegment', 'attributes': {**allocation, 'LsmIdx': '2', 'Address': '287',
                                                             'Size': str(end - 287)}},
           {'operation': 'LdCtrlTaskSegment', 'attributes': {'LsmIdx': '2', 'Address': '287'}}]
    size = 1 + 2 * address_count
    tables = {'address_hex': ('%02x' % address_count) + '00' * (2 * address_count)}
    segments = [{'object_index': 1, 'address': 278, 'size': size, 'data_hex': '00' * size},
                {'object_index': 2, 'address': 278 + size, 'size': end - 278 - size,
                 'data_hex': '00' * (end - 278 - size)}]
    return ops, {'tables': tables, 'table_segments': segments}


def test_bcu2_dynamic_tables_move_the_lsm_allocations_from_the_table_base():
    from knxplain.downloads.load_rules import normalize_controls
    app = product('MV-0020', {})
    app.program.set('DynamicTableManagement', 'true')
    ops, image_data = dynamic_controls(app, 3, 320)
    result, records = normalize_controls(app, image_data, ops)
    assert [(r['address'], r['size']) for r in records if r['rule'] == 'ets_system2_dynamic_table'] == \
        [(278, 7), (285, 35)]
    assert result[2]['attributes']['Address'] == '285'


@pytest.mark.parametrize('mask', ['MV-0020', 'MV-0705'])
def test_dynamic_tables_without_lsm_allocations_adjust_nothing(mask):
    """BIM M112 too: ETS adjusts only existing LSM 1/2 controls; 0705 used to raise here."""
    from knxplain.downloads.load_rules import normalize_controls
    app = product(mask, {})
    app.program.set('DynamicTableManagement', 'true')
    result, records = normalize_controls(app, {}, [{'operation': 'LdCtrlConnect', 'attributes': {}}])
    assert records == [] and len(result) == 1


@pytest.mark.parametrize('mask', ['MV-07B0', 'MV-17B0', 'MV-27B0', 'MV-57B0'])
def test_every_system_b_mask_reads_its_mapped_program_identities(mask):
    from knxplain.downloads.evidence import identity_read_targets
    assert identity_read_targets(product(mask, {}, tables=False, property_parameter=True)) == [(4, 13), (5, 13)]


@pytest.mark.parametrize('mask', ['MV-0705', 'MV-0020', 'MV-0701', 'MV-0300-01000001000000000000'])
def test_other_models_read_no_system_b_program_identities(mask):
    from knxplain.downloads.evidence import identity_read_targets
    assert identity_read_targets(product(mask, {}, tables=False, property_parameter=True)) == []


def test_unchanged_tables_keep_the_snapshot_copy():
    app, peer = system2_full()
    snapshot = capture(app, peer)
    original = copy.deepcopy(snapshot)
    image(app, snapshot)
    assert snapshot == original
