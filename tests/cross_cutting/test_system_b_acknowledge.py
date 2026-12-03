"""System B GroupAcknowledgeTable (PL group responders) on a synthetic 17B0 (docs/developer/configuration/communication-tables.md §SystemB).

ETS: SB:1684 resource, SB:1516 byte count ceil(GA/8), SB:1411/1462 bit j of byte i, SB:1369 WriteProp Count,
SB:1634 removal at 0. No hardware evidence and no bus access.
"""
import pytest

from family_products import capture, product, system_b
from knxplain.configuration.image import build_image, verify_image

ACKNOWLEDGE = (1, 53)  # mask 17B0: SystemProperty, InterfaceObjectRef 1, PropertyID 53


def synthetic_17b0(acknowledge=b'\x02'):
    """Addresses 1/1/1 (index 0) and 2/2/52 (index 1); bit 1 marks 2/2/52 as PL group responder."""
    _, peer = system_b()
    peer.props[ACKNOWLEDGE] = (1, acknowledge)
    peer.descriptions[ACKNOWLEDGE] = 51  # PDT_BITSET8, as the mask declares
    return product('MV-17B0', {}, tables=False, property_parameter=True, com_objects=(4, 7, 8)), peer


def rebuilt(links):
    app, peer = synthetic_17b0()
    snapshot = capture(app, peer)
    image = build_image(app, snapshot, {}, address='1.1.1', product_sha256='a' * 64,
                        table_configuration={'links': links, 'flags': {}})
    verify_image(app, image, address='1.1.1', product_sha256='a' * 64)
    return image


def acknowledge_writes(image):
    return [o for o in image['bound_load_plan']['operations'] if o['operation'] == 'LdCtrlWriteProp'
            and (o['property_request']['object_index'], o['property_request']['property_id']) == ACKNOWLEDGE]


def test_the_capture_reads_the_acknowledge_table_where_the_mask_declares_it():
    assert capture(*synthetic_17b0())['tables']['acknowledge_hex'] == '02'


def test_masks_without_the_resource_capture_no_acknowledge_table():
    from family_archives import property_system_b
    assert 'acknowledge_hex' not in capture(*property_system_b('MV-27B0', procedure=''))['tables']


def test_kept_links_keep_the_captured_responder_bit_and_the_write_prop_gets_its_count():
    image = rebuilt([[4, '1/1/1'], [7, '2/2/52'], [8, '1/1/1']])
    assert image['tables']['acknowledge_hex'] == '02'
    write, = acknowledge_writes(image)
    assert (write['attributes']['Count'], write['source_attributes']['Count']) == ('1', '0')
    assert (write['property_request']['count'], write['prepared_data_hex']) == (1, '02')
    assert not [b for b in image['bound_load_plan']['blockers'] if b.get('index') == write['index']]


def test_a_new_address_is_no_responder():
    image = rebuilt([[4, '1/1/1'], [7, '1/1/2'], [8, '1/1/1']])
    assert image['tables']['acknowledge_hex'] == '00'


def test_the_mask_procedure_plan_writes_inline_property_data_as_given():
    """ETS writes the InlineData of a mask WriteProp as given: object 0 PID 73 FF binds, the plan has no blocker."""
    image = rebuilt([[4, '1/1/1'], [7, '2/2/52'], [8, '1/1/1']])
    plan = image['bound_load_plan']
    assert plan['blockers'] == []
    write, = [o for o in plan['operations'] if o['operation'] == 'LdCtrlWriteProp'
              and o['attributes'].get('PropId') == '73']
    assert write['inline_data_hex'] == 'ff' and write['source'] == 'profile'


def test_the_mask_procedure_run_stops_at_the_typed_contract_of_object_0_pid_73():
    """Separate blocker: mask 17B0 declares two resources at object 0 PID 73 (ReConfig, FrequencyChannel) and no
    PropertyDataType for it, so the typed contract of the run cannot type the PID 73 write."""
    from family_archives import archive, offline_run
    from knxplain.transport.apdu import APDUError
    raw = archive(*synthetic_17b0(), table_configuration={'links': [[4, '1/1/1'], [7, '1/1/2'], [8, '1/1/1']],
                                                          'flags': {}})
    with pytest.raises(APDUError, match='Ambiguous/missing property resource'):
        offline_run(raw)


def product_procedure_17b0():
    """Synthetic product procedure: the System B sequence of family_archives plus the 17B0 mask write of PID 53."""
    from family_archives import SYSTEM_B_PROCEDURE
    procedure = SYSTEM_B_PROCEDURE.replace(
        '<LdCtrlWriteProp ObjIdx="4" PropId="13"',
        '<LdCtrlWriteProp ObjIdx="1" PropId="53" Count="0" Verify="true"/>\n  <LdCtrlWriteProp ObjIdx="4" PropId="13"')
    _, peer = synthetic_17b0()
    app = product('MV-17B0', {}, tables=False, property_parameter=True, com_objects=(4, 7, 8), extra_static=procedure,
                  attributes='LoadProcedureStyle="ProductProcedure"')
    return app, peer


def test_the_simulator_writes_the_rebuilt_acknowledge_table_through_the_procedure():
    """2/2/52 is replaced by the new 1/1/2: index 1 is no responder any more, the device then holds 00."""
    from family_archives import archive, offline_run
    raw = archive(*product_procedure_17b0(), table_configuration={'links': [[4, '1/1/1'], [7, '1/1/2'], [8, '1/1/1']],
                                                                  'flags': {}})
    _, report, fresh = offline_run(raw)
    writes = [r for r in report['trace'] if r['service'] == 'WriteProperty' and r.get('property_id') == 53]
    assert [(w['object_index'], w['count'], w['data']) for w in writes] == [(1, 1, '00')]
    assert fresh['tables']['acknowledge_hex'] == '00'


def test_without_addresses_the_acknowledge_write_prop_is_removed():
    image = rebuilt([])
    assert image['tables']['acknowledge_hex'] == '' and acknowledge_writes(image) == []
    assert {'rule': 'ets_system_b_acknowledge_removed', 'object_index': 1, 'property_id': 53}.items() <= next(
        r for r in image['load_plan']['native_execution_preparation']
        if r['rule'] == 'ets_system_b_acknowledge_removed').items()
