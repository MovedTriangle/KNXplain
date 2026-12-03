"""Communication tables in the offline image of every mask with a formatter (docs/developer/configuration/communication-tables.md)."""
from fixture_data import current_archive
import copy
import hashlib
from xml.etree import ElementTree

import pytest

from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.image import build_image, inventory, verify_image
from knxplain.configuration.table_formats.base import parse_object
from knxplain.products.application import Application
from knxplain.programming.scope import validate_parameter_scope
from knxplain.simulation.system7 import System7Execution

_ENTRY, _HEADER, _CONFIG = 4, 3, 2


def source(name):
    app, old = System7Execution(current_archive(name)).source()
    return app, old, copy.deepcopy(old['source_snapshot'])


def com_segment(snapshot_or_image):
    return next(s for s in snapshot_or_image['segments'] if s['id'].endswith('_AS-4400'))


def captured_flags(snapshot, number):
    raw = bytes.fromhex(com_segment(snapshot)['data_hex'])
    entry = raw[_HEADER + _ENTRY * number:_HEADER + _ENTRY * (number + 1)]
    return parse_object(number, entry[_CONFIG], 0, False).flags


def build(app, old, snapshot, configuration):
    return build_image(app, snapshot, {}, address=old['address'], product_sha256=old['product_sha256'],
                       table_configuration=configuration)


def test_mdt_flag_change_differs_only_in_the_configuration_byte_of_the_object():
    app, old, snapshot = source('1.1.1')
    flags = captured_flags(snapshot, 7)
    assert flags['communication']
    configuration = {'links': copy.deepcopy(snapshot['tables']['links']),
                     'flags': {'7': {**flags, 'read': not flags['read']}}}
    image = build(app, old, snapshot, configuration)
    verify_image(app, image, address=old['address'], product_sha256=old['product_sha256'])
    before = {s['id']: bytes.fromhex(s['data_hex']) for s in snapshot['segments']}
    after = {s['id']: bytes.fromhex(s['data_hex']) for s in image['segments']}
    changed = {(key, i) for key in before for i, (a, b) in enumerate(zip(before[key], after[key])) if a != b}
    assert changed == {(com_segment(snapshot)['id'], _HEADER + _ENTRY * 7 + _CONFIG)}
    assert image['tables'] == snapshot['tables'] and image['table_segments'] == snapshot.get('table_segments', [])
    with pytest.raises(ValueError):
        validate_parameter_scope(image, {}, '0' * 12)


def test_memory_rebuild_without_captured_object_table_segment_is_rejected():
    from knxplain.configuration.tables import apply_table_configuration
    app, old, snapshot = source('1.1.1')
    segments = [s for s in snapshot['segments'] if s is not com_segment(snapshot)]
    values = inventory(app, snapshot, address=old['address'], product_sha256=old['product_sha256'])
    assert values['group_objects'] == {'status': 'in_code_segment'}
    with pytest.raises(ValueError, match='Speicherblock an Adresse 0x4400'):
        apply_table_configuration(app, snapshot, segments,
                                  {'links': copy.deepcopy(snapshot['tables']['links']), 'flags': {}}, {})


def test_mdt_new_link_of_a_linked_object_stays_non_sending_behind_the_sending_block():
    """1.1.1 holds one link per object, so every captured entry is the sending link of its object. The new link
    7/7/7 (address index 12) of object 7 is not sending (LinkGroupAddressOperation.cs:711) and follows the block."""
    app, old, snapshot = source('1.1.1')
    captured = snapshot['tables']['association_hex']
    links = copy.deepcopy(snapshot['tables']['links']) + [[7, '7/7/7']]
    image = build(app, old, snapshot, {'links': links, 'flags': {}})
    assert image['tables']['association_hex'] == '0d' + captured[2:] + '0d07'
    assert image['tables']['address_hex'] == '0e' + snapshot['tables']['address_hex'][2:] + '3f07'


def test_a_capture_without_a_sending_link_for_a_linked_object_refuses_the_rebuild():
    """Synthetic: the second entry (object 7) is rewritten to object 0. The sending block then ends at entry 2, so
    objects 12 to 98 have no sending entry."""
    from knxplain.configuration.tables import TableConfigurationError
    app, old, snapshot = source('1.1.1')
    association = bytes.fromhex(snapshot['tables']['association_hex'])
    broken = bytes([association[0]]) + association[1:3] + bytes([association[3], 0]) + association[5:]
    from knxplain.devices.table_data import RawTables
    links = RawTables('memory', bytes.fromhex(snapshot['tables']['address_hex']), broken).decode().links
    snapshot['tables'].update(association_hex=broken.hex(), links=sorted([n, g] for n, g in links))
    location = snapshot['tables']['association_location']
    for segment in snapshot['segments'] + snapshot.get('table_segments', []):
        if segment.get('address', -1) <= location < segment.get('address', -1) + segment['size']:
            raw = bytearray.fromhex(segment['data_hex'])
            raw[location - segment['address']:location - segment['address'] + len(broken)] = broken
            segment.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
    with pytest.raises(TableConfigurationError, match='sendende Zuordnung für die Gruppenobjekte 12, 19, 36'):
        build(app, old, snapshot, {'links': [], 'flags': {}})


def test_gira_dynamic_tables_grow_and_load_controls_follow_the_rebuilt_tables():
    app, old, snapshot = source('1.1.4')
    links = copy.deepcopy(snapshot['tables']['links']) + [[10, '2/7/7']]
    image = build(app, old, snapshot, {'links': links, 'flags': {}})
    verify_image(app, image, address=old['address'], product_sha256=old['product_sha256'])
    first, second = sorted(image['table_segments'], key=lambda s: s['object_index'])
    assert first['size'] == 29 and second['address'] == 16384 + 29 and second['size'] == 993
    assert image['tables']['address_hex'] == first['data_hex']
    assert image['tables']['association_location'] == second['address']
    assert [10, '2/7/7'] in image['tables']['links']
    for segment in (first, second):
        assert hashlib.sha256(bytes.fromhex(segment['data_hex'])).hexdigest() == segment['sha256']
    rules = [r for r in image['load_plan']['native_execution_preparation'] if r['rule'] == 'ets_system7_dynamic_table']
    assert [(r['address'], r['size']) for r in rules] == [(16384, 29), (16384 + 29, 993)]


# Synthetic System 1 / System 2 application: addresses at 0x116, associations at 0x11D, objects at 0x200 and a
# header segment at 0x100 that holds the association table pointer 0x111.
A = 'M-0001_A-1'
NS = 'http://knx.org/xml/project/23'


_SEPARATE = f"""<Code>
    <AbsoluteSegment Id="{A}_AS-0100" Address="256" Size="22"/>
    <AbsoluteSegment Id="{A}_AS-0116" Address="278" Size="7"/>
    <AbsoluteSegment Id="{A}_AS-011D" Address="285" Size="9"/>
    <AbsoluteSegment Id="{A}_AS-0200" Address="512" Size="11"/>
  </Code>
  <AddressTable CodeSegment="{A}_AS-0116" Offset="0" MaxEntries="2"/>
  <AssociationTable CodeSegment="{A}_AS-011D" Offset="0" MaxEntries="4"/>
  <ComObjectTable CodeSegment="{A}_AS-0200" Offset="0">"""
# One segment at 0x100: pointer 0x111, addresses at 0x116 (7 bytes), objects at 0x11D (11 bytes), associations
# at 0x128 (9 bytes). MaxEntries leave room so that only the captured allocation limits the tables.
_SHARED = f"""<Code><AbsoluteSegment Id="{A}_AS-0100" Address="256" Size="49"/></Code>
  <AddressTable CodeSegment="{A}_AS-0100" Offset="22" MaxEntries="10"/>
  <AssociationTable CodeSegment="{A}_AS-0100" Offset="40" MaxEntries="10"/>
  <ComObjectTable CodeSegment="{A}_AS-0100" Offset="29">"""


def _memory_app(model, code=_SEPARATE):
    xml = f"""<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0001">
<ApplicationPrograms><ApplicationProgram Id="{A}" Name="Test" ApplicationNumber="1" ApplicationVersion="1"
  MaskVersion="MV-0011" DynamicTableManagement="false"><Static>
  {code}
    <ComObject Id="{A}_O-1" Number="1" Text="Switch" ObjectSize="1 Bit" CommunicationFlag="Enabled" WriteFlag="Enabled"/>
    <ComObject Id="{A}_O-2" Number="2" Text="State" ObjectSize="1 Bit" CommunicationFlag="Enabled" ReadFlag="Enabled"/>
  </ComObjectTable>
  <ComObjectRefs><ComObjectRef Id="{A}_O-1_R-1" RefId="{A}_O-1"/><ComObjectRef Id="{A}_O-2_R-2" RefId="{A}_O-2"/></ComObjectRefs>
  <LoadProcedures><LoadProcedure/></LoadProcedures>
</Static><Dynamic><Channel Text="A"><ComObjectRefRef RefId="{A}_O-1_R-1"/><ComObjectRefRef RefId="{A}_O-2_R-2"/></Channel>
</Dynamic></ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    app = Application(ElementTree.fromstring(xml))
    app.mask_definition = ElementTree.fromstring(
        f'<MaskVersion xmlns="{NS}" Id="MV-0011" ManagementModel="{model}"><HawkConfigurationData><Resources>'
        f'<Resource Name="GroupObjectTable"><ResourceType Length="1" Flavour="GroupObjectTable_Bcu2"/></Resource>'
        f'</Resources></HawkConfigurationData></MaskVersion>')
    return app


def _segment(address, raw):
    raw = bytes.fromhex(raw)
    return {'id': f'{A}_AS-{address:04X}', 'kind': 'absolute', 'address': address, 'size': len(raw),
            'data_hex': raw.hex(), 'sha256': hashlib.sha256(raw).hexdigest()}


def _memory_snapshot(header=True):
    segments = [_segment(0x116, '0111010000ffff'), _segment(0x11D, '00' + 'ff' * 8),
                _segment(0x200, '03ab' + '000000' * 3)]
    if header:
        segments.insert(0, _segment(0x100, '00' * 22))
    return {'address': '1.1.1', 'source_sha256': 'a' * 64, 'segments': segments,
            'tables': {'layout': 'memory', 'address_hex': '011101', 'association_hex': '00',
                       'address_location': 0x116, 'association_location': 0x11D, 'links': []}}


@pytest.fixture
def no_captured_values(monkeypatch):
    monkeypatch.setattr('knxplain.configuration.decoding.decode_snapshot', lambda *args, **kwargs: {'values': {}})


@pytest.mark.parametrize('model', ['Bcu1', 'Bcu2'])
def test_bcu_association_pointer_is_written_to_0x111(model, no_captured_values):
    from knxplain.configuration.tables import apply_table_configuration
    app, snapshot = _memory_app(model), _memory_snapshot()
    on = dict.fromkeys(FLAGS, False) | {'communication': True, 'write': True}
    result = apply_table_configuration(app, snapshot, copy.deepcopy(snapshot['segments']),
                                       {'links': [[1, '1/0/1']], 'flags': {'1': on}}, {})
    segments = {s['address']: bytes.fromhex(s['data_hex']) for s in result[0]}
    assert segments[0x100][0x11] == 0x1D
    assert segments[0x116][:3] == bytes.fromhex('021101') and segments[0x116][3:5] == bytes.fromhex('0801')
    assert result[2]['links'] == [[1, '1/0/1']]


SWITCH = dict.fromkeys(FLAGS, False) | {'communication': True, 'write': True}


@pytest.mark.parametrize('flags', [SWITCH | {'transmit': True}, SWITCH], ids=['transmit', 'no-transmit'])
def test_a_new_link_of_an_object_without_sending_link_is_sending(flags, no_captured_values):
    """LinkGroupAddressOperation.cs:711/796: the transmit flag plays no part. Sending → reserved slot 1."""
    from knxplain.configuration.tables import apply_table_configuration
    app, snapshot = _memory_app('Bcu2'), _memory_snapshot()
    result = apply_table_configuration(app, snapshot, copy.deepcopy(snapshot['segments']),
                                       {'links': [[1, '1/0/1']], 'flags': {'1': flags}}, {})
    assert result[2]['association_hex'] == '03' + 'fe00' + '0101' + 'fe02'


def test_removing_the_captured_sending_link_promotes_the_kept_link(no_captured_values):
    """Captured: 1/0/1 sending in reserved slot 1, 1/0/2 appended. 1/0/1 is removed, so 1/0/2 becomes sending
    (UnlinkGroupAddressOperation.cs:2013-2026) and takes reserved slot 1."""
    from knxplain.configuration.tables import apply_table_configuration
    app, snapshot = _memory_app('Bcu2'), _memory_snapshot()
    snapshot['segments'][1:3] = [_segment(0x116, '03110108010802'), _segment(0x11D, '04fe000101fe020201')]
    snapshot['tables'].update(address_hex='03110108010802', association_hex='04fe000101fe020201',
                              links=[[1, '1/0/1'], [1, '1/0/2']])
    result = apply_table_configuration(app, snapshot, copy.deepcopy(snapshot['segments']),
                                       {'links': [[1, '1/0/2']], 'flags': {'1': SWITCH}}, {})
    assert result[2]['address_hex'] == '0211010802'
    assert result[2]['association_hex'] == '03' + 'fe00' + '0101' + 'fe02'


_WIDE = f"""<Code>
    <AbsoluteSegment Id="{A}_AS-0100" Address="256" Size="22"/>
    <AbsoluteSegment Id="{A}_AS-0116" Address="278" Size="9"/>
    <AbsoluteSegment Id="{A}_AS-011F" Address="287" Size="9"/>
    <AbsoluteSegment Id="{A}_AS-0200" Address="512" Size="11"/>
  </Code>
  <AddressTable CodeSegment="{A}_AS-0116" Offset="0" MaxEntries="3"/>
  <AssociationTable CodeSegment="{A}_AS-011F" Offset="0" MaxEntries="4"/>
  <ComObjectTable CodeSegment="{A}_AS-0200" Offset="0">"""


def test_promotion_takes_the_first_kept_link_in_captured_table_order(no_captured_values):
    """Captured (ETS fill of free slots): slot 0 = 1/0/2, slot 1 = 1/0/1 sending, slot 2 = 1/0/10, all object 1.
    1/0/1 is removed. The captured order puts 1/0/2 before 1/0/10, the project text order the reverse; the captured
    order stands in for the ETS connector order, so 1/0/2 becomes sending (reserved slot 1)."""
    from knxplain.configuration.tables import apply_table_configuration
    app, snapshot = _memory_app('Bcu2', _WIDE), _memory_snapshot()
    address, association = '04110108010802080a', '03020101010301'
    snapshot['segments'][1:3] = [_segment(0x116, address), _segment(0x11F, association + 'ffff')]
    snapshot['tables'].update(address_hex=address, association_hex=association, association_location=0x11F,
                              links=[[1, '1/0/1'], [1, '1/0/10'], [1, '1/0/2']])
    result = apply_table_configuration(app, snapshot, copy.deepcopy(snapshot['segments']),
                                       {'links': [[1, '1/0/10'], [1, '1/0/2']], 'flags': {'1': SWITCH}}, {})
    assert result[2]['address_hex'] == '031101' + '0802' + '080a'
    assert result[2]['association_hex'] == '03' + '0201' + '0101' + 'fe02'


def test_static_rebuild_excludes_the_bytes_ets_invalidates_behind_the_tables(no_captured_values):
    """S2:1630 InvalidateRange(0x119, 2*MaxGA) and S2:1896 InvalidateRange(association, 1+2*MaxZ); the tables
    written afterwards set their mask again. MaxGA 2, MaxZ 4."""
    from knxplain.configuration.tables import apply_table_configuration
    app, snapshot = _memory_app('Bcu2'), _memory_snapshot()
    result = apply_table_configuration(app, snapshot, copy.deepcopy(snapshot['segments']),
                                       {'links': [[1, '1/0/1']], 'flags': {'1': SWITCH}}, {})
    masks = {s['address']: s.get('write_mask_hex') for s in result[0]}
    assert masks[0x116] == 'ff' * 5 + '0000'  # address table 0x116..0x11A, entry 2 at 0x11B invalid
    assert masks[0x11D] == 'ff' * 7 + '0000'  # three reserved slots, entry 4 at 0x124 invalid
    assert masks[0x200] is None and masks[0x100] is None


def test_the_rebuild_record_has_no_priority_warning_for_captured_system_priority(no_captured_values):
    from knxplain.configuration.tables import apply_table_configuration
    app, snapshot = _memory_app('Bcu2'), _memory_snapshot()
    result = apply_table_configuration(app, snapshot, copy.deepcopy(snapshot['segments']),
                                       {'links': [[1, '1/0/1']], 'flags': {'1': SWITCH}}, {})
    assert 'warnings' not in result[5][0]


def test_a_captured_sending_link_stays_sending_without_the_transmit_flag(no_captured_values):
    from knxplain.configuration.tables import apply_table_configuration
    app, snapshot = _memory_app('Bcu2'), _memory_snapshot()
    snapshot['segments'][1:3] = [_segment(0x116, '0211010801ffff'), _segment(0x11D, '03fe000101fe02ffff')]
    snapshot['tables'].update(address_hex='0211010801', association_hex='03fe000101fe02', links=[[1, '1/0/1']])
    result = apply_table_configuration(app, snapshot, copy.deepcopy(snapshot['segments']),
                                       {'links': [[1, '1/0/1']], 'flags': {'1': SWITCH}}, {})
    assert result[2]['association_hex'] == '03' + 'fe00' + '0101' + 'fe02'


def _shared_snapshot():
    raw = bytes.fromhex('00' * 22 + '0111010000ffff' + '03ab' + '000000' * 3 + '00' + 'ff' * 8)
    segment = {**_segment(0x100, raw.hex()), 'id': f'{A}_AS-0100'}
    return {'address': '1.1.1', 'source_sha256': 'a' * 64, 'segments': [segment],
            'tables': {'layout': 'memory', 'address_hex': '011101', 'association_hex': '00',
                       'address_location': 0x116, 'association_location': 0x128, 'links': []}}


def test_tables_sharing_one_segment_are_written_each_into_its_own_range(no_captured_values):
    from knxplain.configuration.tables import apply_table_configuration
    snapshot = _shared_snapshot()
    result = apply_table_configuration(_memory_app('Bcu2', _SHARED), snapshot, copy.deepcopy(snapshot['segments']),
                                       {'links': [[1, '1/0/1'], [2, '1/0/2']], 'flags': {}}, {})
    raw, tables = bytes.fromhex(result[0][0]['data_hex']), result[2]
    assert len(raw) == 49 and raw[0x11] == 0x28
    address, association = bytes.fromhex(tables['address_hex']), bytes.fromhex(tables['association_hex'])
    assert raw[0x16:0x16 + len(address)] == address and address[0] == 3
    assert raw[0x28:0x28 + len(association)] == association and association[0] >= 2
    assert raw[0x1D] == 3 and tables['links'] == [[1, '1/0/1'], [2, '1/0/2']]


def test_an_address_table_growing_into_the_next_table_is_rejected(no_captured_values):
    from knxplain.configuration.tables import TableCapacityError, apply_table_configuration
    snapshot = _shared_snapshot()
    with pytest.raises(TableCapacityError, match='Speicherbereich'):
        apply_table_configuration(_memory_app('Bcu2', _SHARED), snapshot, copy.deepcopy(snapshot['segments']),
                                  {'links': [[1, '1/0/1'], [1, '1/0/2'], [2, '1/0/3']], 'flags': {}}, {})


def test_a_mask_without_formatter_raises_a_table_configuration_error(no_captured_values):
    from knxplain.configuration.tables import TableConfigurationError, apply_table_configuration
    snapshot = _memory_snapshot()
    with pytest.raises(TableConfigurationError, match='Tabellenformatierer'):
        apply_table_configuration(_memory_app('Unknown'), snapshot, copy.deepcopy(snapshot['segments']),
                                  {'links': [], 'flags': {}}, {})


def test_bcu_association_pointer_without_captured_header_is_rejected(no_captured_values):
    from knxplain.configuration.tables import apply_table_configuration
    snapshot = _memory_snapshot(header=False)
    with pytest.raises(ValueError, match='0x111'):
        apply_table_configuration(_memory_app('Bcu1'), snapshot, copy.deepcopy(snapshot['segments']),
                                  {'links': [[1, '1/0/1']], 'flags': {}}, {})
