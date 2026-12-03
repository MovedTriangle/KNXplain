"""Partial programming follows the product data and the capture. No device is named in the code."""
from fixture_data import current_archive
import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from reference_evidence import BUSCH_JAEGER_OUTSIDE_WRITES, archive_with_properties, archive_with_reference
from knxplain.devices.profile import DeviceProfile
from knxplain.downloads.candidate import archive_input
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.downloads.typed_contract import STANDARD_CONFIGURATION_PROPERTIES, typed_contract
from partial_checks import captured_property
from knxplain.downloads.partial import (has_partial_variant, parameter_segments, partial_modes,
                                        partial_profile, write_is_covered)
from knxplain.downloads.partial_runtime import has_mcb
from knxplain.downloads.runtime import profile_contract, snapshot_identity
from knxplain.programming.job import context_for
from knxplain.products.application import Application

SCHNEIDER, BUSCH_JAEGER, ENERTEX, MDT_0705 = '1.1.7', '1.1.11', '1.1.19', '1.1.1'


def archive(address):
    return current_archive(address)


def source_of(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            return Application.from_archive(product, image['application']), image


def source(address):
    return source_of(archive(address))


@pytest.mark.parametrize('address,expected', [(SCHNEIDER, '07b00064184110'), (ENERTEX, '07b000a6002610')])
def test_identity_comes_from_the_capture_not_from_a_constant(address, expected):
    _, image = source(address)
    assert snapshot_identity(image['source_snapshot']) == bytes.fromhex(expected)
    assert DownloadWorkflow(image, None, 3).identity == bytes.fromhex(expected)


@pytest.mark.parametrize('address', [SCHNEIDER, ENERTEX, BUSCH_JAEGER])
def test_the_profile_contract_is_derived_for_every_system_b_archive(address):
    image, contract = archive_input(archive(address))
    assert contract is not None and contract['types'][4] == 3 and contract['lsms']


def test_an_archive_of_another_mask_has_no_profile_contract():
    assert archive_input(archive(MDT_0705))[1] is None


@pytest.mark.parametrize('address', [SCHNEIDER, ENERTEX])
def test_standard_configuration_properties_of_a_full_plan_equal_the_typed_ones(address):
    app, image = source(address)
    assert typed_contract(app, image)['properties'] == profile_contract(app, image)['properties']


def test_standard_configuration_properties_are_typed_only_when_the_plan_writes_them():
    app, image = source(BUSCH_JAEGER)
    with pytest.raises(ValueError):
        profile_contract(app, image)
    properties = typed_contract(app, image)['properties']
    assert all(key in properties for key in STANDARD_CONFIGURATION_PROPERTIES)
    assert properties[(0, 51)] == {'pdt': 2, 'width': 1}


@pytest.mark.parametrize('address,modes', [(SCHNEIDER, ['par', 'grp', 'par,grp']), (ENERTEX, ['par', 'grp', 'par,grp']),
                                           (BUSCH_JAEGER, ['grp']), (MDT_0705, [])])
def test_partial_modes_follow_the_product_and_the_capture(address, modes):
    app, image = source(address)
    assert partial_modes(app, image) == modes
    assert (partial_profile(app, image) is not None) is bool(modes)


def test_a_real_second_program_without_its_captured_table_reference_leaves_only_the_group_mode():
    app, image = source(BUSCH_JAEGER)
    assert not captured_property(image, 5, 7) and captured_property(image, 5, 13)
    assert partial_profile(app, image)['modes'] == ['grp']


@pytest.mark.parametrize('address', [SCHNEIDER, ENERTEX])
def test_the_application_object_is_taken_from_the_contract(address):
    app, image = source(address)
    profile = partial_profile(app, image)
    assert profile['contract']['types'][profile['application_object']] == 3
    assert len(parameter_segments(image, profile['application_object'])) == 1


def test_a_product_without_partial_load_steps_has_no_partial_variant():
    assert has_partial_variant(source(SCHNEIDER)[0]) and has_partial_variant(source(ENERTEX)[0])
    assert not has_partial_variant(source(MDT_0705)[0])


@pytest.mark.parametrize('address,modes', [(SCHNEIDER, ['full', 'par', 'grp', 'par,grp']),
                                           (ENERTEX, ['full', 'par', 'grp', 'par,grp']),
                                           (BUSCH_JAEGER, ['full', 'grp'])])
def test_the_profile_offers_only_the_modes_it_can_run(address, modes):
    assert DeviceProfile.from_archive(archive(address)).describe()['usage']['simulation_download_modes'] == modes


def test_the_memory_control_step_depends_on_the_contract():
    declared = SimpleNamespace(contract={'properties': {(4, 27): {'pdt': 24, 'width': 8}}})
    absent = SimpleNamespace(contract={'properties': {(4, 1): {'pdt': 4, 'width': 2}}})
    assert has_mcb(declared, 4) and not has_mcb(declared, 5) and not has_mcb(absent, 4)
    assert has_mcb(SimpleNamespace(contract=archive_input(archive(SCHNEIDER))[1]), 4)
    assert not has_mcb(SimpleNamespace(contract=archive_input(archive(ENERTEX))[1]), 4)


@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_a_mode_the_capture_cannot_carry_is_refused_before_any_run(mode):
    with pytest.raises(ValueError, match='Teiladapter nicht belegt'):
        context_for(archive(BUSCH_JAEGER), {}, None, simulated=True, download_mode=mode)


def test_the_group_mode_of_a_profile_with_a_second_program_is_accepted():
    assert context_for(archive(BUSCH_JAEGER), {}, None, simulated=True, download_mode='grp').download_mode == 'grp'


def test_a_profile_with_a_different_mask_has_no_partial_adapter():
    with pytest.raises(ValueError):
        context_for(archive(MDT_0705), {}, None, simulated=True, download_mode='par')


@pytest.mark.parametrize('address', [SCHNEIDER, ENERTEX])
def test_partial_modes_never_reach_the_real_context(address):
    with pytest.raises(ValueError, match='Teilprogrammierung'):
        context_for(archive(address), {}, None, download_mode='par')


# Step 1 (compile_partial_download of 1.1.11, modes par and par,grp, selected objects 4 and 5).
# Property writes outside the selected objects, all in object 0, none captured by the shipped reading:
#   (0, 86) = 0064   (0, 52) = 33   (0, 51) = 60   (0, 85) = 4268
# Inside the selected objects: (4, 16) = ff, PID 13 of objects 4 and 5. PID 13 is exempt, its write
# of 0007312030 meets 0007312032 on the device (identity check of the load plan, not a reading gap).
OUTSIDE_WRITES = BUSCH_JAEGER_OUTSIDE_WRITES
ALL_MODES = ['par', 'grp', 'par,grp']


def test_busch_jaeger_offers_parameter_modes():
    raw = archive_with_properties(archive(BUSCH_JAEGER), OUTSIDE_WRITES)
    app, image = source_of(raw)
    assert all(captured_property(image, *key) for key in OUTSIDE_WRITES)
    assert partial_modes(app, image) == ALL_MODES
    assert DeviceProfile.from_archive(raw).describe()['usage']['simulation_download_modes'] == ['full', *ALL_MODES]


@pytest.mark.parametrize('missing', list(OUTSIDE_WRITES), ids=str)
def test_uncaptured_outside_property_still_blocks_parameter_modes(missing):
    """The reading must hold every outside property: one missing keeps both parameter modes closed."""
    captured = {key: value for key, value in OUTSIDE_WRITES.items() if key != missing}
    app, image = source_of(archive_with_properties(archive(BUSCH_JAEGER), captured))
    assert not captured_property(image, *missing)
    assert partial_modes(app, image) == ['grp']


def test_a_reference_archive_of_busch_jaeger_offers_only_the_group_mode():
    app, image = source_of(archive_with_reference(archive(BUSCH_JAEGER)))
    assert partial_modes(app, image) == ['grp']


def write_op(object_index, property_id, data_hex, **fields):
    return {'operation': 'LdCtrlWriteProp', 'property_request': {'object_index': object_index,
            'property_id': property_id}, 'inline_data_hex': data_hex, **fields}


@pytest.mark.parametrize('captured,pid,written,admitted', [
    ('0064', 86, '0064', True), (None, 86, '0064', False), ('0064', 27, '0064', False),
    ('0065', 86, '0064', False), ('0064', 86, '00', False)])
def test_an_outside_write_must_repeat_a_captured_property_that_the_readback_compares(captured, pid, written, admitted):
    """PID 27 completes on the device with its own CRC, so a capture does not admit it. A changed value is no
    unchanged property of the capture and stays refused."""
    record = {'object_index': 0, 'object_reference': 0, 'property_id': pid, 'data_hex': captured}
    image = {'source_snapshot': {'properties': [record] if captured else []}}
    assert write_is_covered(image, write_op(0, pid, written), selected={4, 5}) is admitted


@pytest.mark.parametrize('operation', [write_op(4, 16, 'ff'), write_op(0, 13, '0000000000')], ids=['selected', 'pid-13'])
def test_a_write_into_the_selection_or_to_pid_13_needs_no_capture(operation):
    assert write_is_covered({'source_snapshot': {'properties': []}}, operation, selected={4, 5})


def test_a_prepared_value_decides_not_the_product_constant():
    image = {'source_snapshot': {'properties': [{'object_index': 0, 'object_reference': 0, 'property_id': 86,
                                                 'data_hex': '0065'}]}}
    assert write_is_covered(image, write_op(0, 86, '0064', prepared_data_hex='0065'), selected={4, 5})


def test_a_captured_outside_property_with_another_value_blocks_parameter_modes():
    """1.1.11 writes 0064 to (0, 86). A reading holding 0065 there is no unchanged property."""
    changed = {**OUTSIDE_WRITES, (0, 86): ('0065', 4)}
    app, image = source_of(archive_with_properties(archive(BUSCH_JAEGER), changed))
    assert captured_property(image, 0, 86) and partial_modes(app, image) == ['grp']
