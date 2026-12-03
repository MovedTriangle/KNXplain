"""System 300 (ManagementModel PropertyBased) offline execution for both management descriptors, with synthetic
product procedures: the legacy memory tables (LSM 1/2/3, image objects mapped to device objects 1/6/7 by the
ImgLocation of the mask load controls) and the property tables (load controls addressed by object type).

Synthetic products and peers; no hardware evidence and no bus access. The model assumptions are listed in
docs/developer/status.md.
"""
import asyncio

import pytest

from family_archives import archive, offline_run
from family_products import GENERIC_02, GENERIC_04, GENERIC_06, LINKED, legacy, product, property_tables

FLAGS = ('update', 'transmit', 'read_on_init', 'write', 'read', 'communication')


def changed_flags():
    return dict.fromkeys(FLAGS, False) | {'communication': True, 'write': True, 'transmit': True}


def configured(family):
    return archive(*family(), table_configuration={'links': LINKED, 'flags': {'2': changed_flags()}})


def executed(raw):
    from knxplain.programming.offline import OfflineProgrammingBackend, OfflineSystem300Execution
    context = OfflineSystem300Execution(raw)
    backend = OfflineProgrammingBackend(context)
    report = asyncio.run(backend.execute(context, lambda audit: None))
    assert report['success'], report.get('error')
    return context, backend, report


def memory(snapshot):
    regions = {}
    for kind in ('segments', 'table_segments', 'procedure_segments'):
        for segment in snapshot.get(kind, []):
            regions.update({segment['address'] + i: b for i, b in enumerate(bytes.fromhex(segment['data_hex']))})
    return regions


def bound_plan(family):
    from knxplain.configuration.archive import verify_archive
    from knxplain.downloads.candidate import archive_input
    raw = archive(*family())
    verify_archive(raw)
    return archive_input(raw)


def test_the_legacy_contract_maps_image_lsms_to_the_mask_load_controls():
    image, contract = bound_plan(legacy)
    assert contract is not None and contract['lsms'] == [1, 2, 3]
    assert contract['types'] == {1: 1, 2: 2, 3: 3}
    from knxplain.downloads.targets import lsm_locations
    app, _ = legacy()
    assert lsm_locations(app) == {1: ('SystemProperty', 1), 2: ('SystemProperty', 6), 3: ('SystemProperty', 7)}


def test_property_load_controls_addressed_by_object_type_get_load_events():
    image, contract = bound_plan(property_tables)
    bound = image['bound_load_plan']
    assert bound['blockers'] == []
    events = {(o['operation'], o['attributes']['LsmIdx']) for o in bound['operations'] if 'load_event' in o}
    assert events == {(name, ref) for name in ('LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted')
                      for ref in ('1', '2', '3')}
    assert contract['lsms'] == [1, 2, 3] and contract['types'] == {1: 1, 2: 2, 3: 3, 9: 9}
    assert {key: contract['properties'][key] for key in [(1, 23), (2, 23), (9, 51)]} == {
        (1, 23): {'pdt': GENERIC_02, 'width': 2}, (2, 23): {'pdt': GENERIC_04, 'width': 4},
        (9, 51): {'pdt': GENERIC_06, 'width': 6}}


def test_table_types_come_from_the_mask_declarations():
    from knxplain.devices.masks.system300.reader import table_types
    app, _ = property_tables()
    assert table_types(app.mask_definition) == {'GroupAddressTable': (GENERIC_02, 2),
                                                'GroupAssociationTable': (GENERIC_04, 4),
                                                'GroupObjectTable': (GENERIC_06, 6)}


def read_with_address_table_pdt(pdt):
    from knxplain.configuration.reader import read_configuration
    from mask_peers import Management, WirePeer
    app, peer = property_tables()
    peer.descriptions[4, 23] = pdt
    return asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, 'a' * 64))


def test_the_reader_accepts_the_address_table_pdt_the_mask_declares():
    assert read_with_address_table_pdt(GENERIC_02)['tables']['address_hex'] == '0901'


def test_the_reader_refuses_an_address_table_pdt_the_mask_does_not_declare():
    with pytest.raises(ValueError, match='Datentyp'):
        read_with_address_table_pdt(4)


@pytest.mark.parametrize('family', [legacy, property_tables], ids=['legacy', 'property'])
def test_link_and_flag_change_run_offline_and_the_fresh_capture_equals_the_image(family):
    context, report, fresh = offline_run(configured(family))
    assert type(context).__name__ == 'OfflineSystem300Execution'
    assert report['simulation_only'] and not report['hardware_verified']
    image = context.candidate()
    assert fresh['tables'] == image['tables'] and fresh['tables']['links'] == LINKED
    assert fresh.get('group_object_table') == image.get('group_object_table')
    assert fresh['properties'] == image['source_snapshot']['properties']
    assert memory(fresh) == memory(image)


def test_the_legacy_runtime_maps_image_lsm_3_to_device_object_7():
    _, backend, report = executed(configured(legacy))
    assert report['runtime_objects'][0]['mapping'] == {1: 1, 2: 6, 3: 7}
    events = {r['object_index'] for r in report['trace'] if r['service'] == 'LoadEvent'}
    assert events == {1, 6, 7} and backend.device.states == {1: 1, 6: 1, 7: 1}


def test_the_property_runtime_resolves_object_types_through_the_io_list():
    _, _, report = executed(configured(property_tables))
    assert report['runtime_objects'][0]['mapping'] == {1: 4, 2: 3, 3: 2, 9: 1}
    writes = {(r['object_index'], r['property_id']) for r in report['trace'] if r['service'] == 'WriteProperty'}
    assert writes == {(4, 23), (3, 23), (1, 51)}


def test_object_entries_keep_bytes_0_and_2_to_5_of_the_capture():
    _, backend, _ = executed(configured(property_tables))
    entries = bytes.fromhex(asyncio.run(backend.acquire(backend.context))['group_object_table']['data_hex'])
    # object 2: communication, write and transmit (read off) -> only its configuration byte 1 changes
    assert entries.hex() == 'aa1faaaaaaaa' + 'aa57aaaaaaaa'


def connected_device():
    from knxplain.simulation.system300 import System300Device, System300Execution
    device = System300Device(System300Execution(configured(property_tables)))
    device.execute({'service': 'Connect'})
    return device


def write(device, obj, pid, data):
    return device.execute({'service': 'WriteProperty', 'object_index': obj, 'property_id': pid, 'start_index': 1,
                           'count': 1, 'data': data})


def event(device, obj, command):
    return device.execute({'service': 'LoadEvent', 'object_index': obj, 'property_id': 5, 'start_index': 1,
                           'count': 1, 'data': bytes([command]) + bytes(9)})


@pytest.mark.parametrize('obj,pid,data', [(4, 23, b'\x09\x01'), (1, 51, bytes(6))],
                         ids=['address table (own LSM)', 'object table (application LSM)'])
def test_a_table_write_outside_its_loading_lsm_is_refused(obj, pid, data):
    from knxplain.downloads.engine import SimulationError
    device = connected_device()
    with pytest.raises(SimulationError, match='Ladezustand'):
        write(device, obj, pid, data)


def test_unload_clears_the_table_and_writes_set_its_element_count():
    device = connected_device()
    event(device, 4, 4), event(device, 4, 1)
    assert device.execute({'service': 'ReadProperty', 'object_index': 4, 'property_id': 23, 'start_index': 0,
                           'count': 1}) == b'\0\0'
    assert write(device, 4, 23, b'\x08\x01') == b'\x08\x01'
    assert device.execute({'service': 'ReadProperty', 'object_index': 4, 'property_id': 23, 'start_index': 0,
                           'count': 1}) == b'\0\1'


def test_an_io_list_with_a_gap_in_the_captured_object_indexes_is_refused():
    from knxplain.downloads.engine import SimulationError
    device = connected_device()
    device.object_types[7] = 4  # index 5 and 6 unknown
    with pytest.raises(SimulationError, match='IO-Liste'):
        device.execute({'service': 'ReadProperty', 'object_index': 0, 'property_id': 71, 'start_index': 0,
                         'count': 1})


def test_without_a_product_procedure_the_property_variant_stays_blocked():
    from knxplain.simulation.system300 import System300Execution
    with pytest.raises(ValueError, match='mask_without_load_procedure'):
        System300Execution(archive(*property_tables(procedure=''))).candidate()


def test_bare_0300_has_no_formatter_and_no_execution():
    from knxplain.configuration.table_formats import formatter_name
    from knxplain.downloads.execution_profile import execution_model
    app = product('MV-0300', {}, tables=False, property_parameter=True)
    assert formatter_name(app) is None
    with pytest.raises(ValueError, match='0x0300'):
        execution_model(app)


@pytest.mark.parametrize('family', [legacy, property_tables], ids=['legacy', 'property'])
def test_real_system300_execution_stays_refused(family):
    from knxplain.programming.job import context_for
    with pytest.raises(ValueError, match='0x0300.*nicht freigegeben'):
        context_for(archive(*family()), {}, '', simulated=False)
