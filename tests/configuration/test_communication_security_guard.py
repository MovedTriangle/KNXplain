"""ETS adds Data Secure, security proxy and RF multi data to rebuilt communication tables; knxplain refuses them.

The products are synthetic variants of a fixture product: only the application's IsSecureEnabled and the
Hardware2Program RF capabilities change. Pure parameter images stay as before.
"""
from fixture_data import current_archive
import copy
import io
import zipfile

import pytest

from knxplain.configuration.image import build_image, verify_image
from knxplain.configuration.tables import TableConfigurationError, apply_link_additions
from knxplain.products.application import Application, application_entry
from knxplain.simulation.system7 import System7Execution

CODE = 'communication_security_not_supported'


def fixture():
    raw = current_archive('1.1.1')
    app, old = System7Execution(raw).source()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        product = archive.read('product.knxprod')
    return app, old, product


def variant(product, app_id, program='', mapping=''):
    """Product archive with extra ApplicationProgram and Hardware2Program attributes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(product)) as source, zipfile.ZipFile(buffer, 'w') as target:
        for name in source.namelist():
            data = source.read(name)
            if name == application_entry(app_id):
                data = data.replace(f'<ApplicationProgram Id="{app_id}"'.encode(),
                                    f'<ApplicationProgram Id="{app_id}" {program}'.encode(), 1)
            elif name.endswith('Hardware.xml'):
                data = data.replace(b'<Hardware2Program ', f'<Hardware2Program {mapping} '.encode())
            target.writestr(name, data)
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
        return Application.from_archive(archive, app_id)


def flag_change(snapshot):
    return {'links': copy.deepcopy(snapshot['tables']['links']),
            'flags': {'7': {'communication': True, 'read': True, 'write': True, 'transmit': True,
                            'update': False, 'read_on_init': False}}}


def build(app, old, configuration=None):
    return build_image(app, copy.deepcopy(old['source_snapshot']), {}, address=old['address'],
                       product_sha256=old['product_sha256'], table_configuration=configuration)


def codes(image):
    return {b['code'] for b in image['blockers']} | {b['code'] for b in image['bound_load_plan']['blockers']}


@pytest.mark.parametrize('value', ['true', '1'])
def test_both_xs_boolean_spellings_of_is_secure_enabled_refuse_and_mark_the_parameter_image(value):
    app, old, product = fixture()
    secure = variant(product, app.id, program=f'IsSecureEnabled="{value}"')
    with pytest.raises(TableConfigurationError, match='KNX Data Secure'):
        build(secure, old, flag_change(old['source_snapshot']))
    assert 'security_mode_and_restore_requirements_unverified' in codes(build(secure, old))


def test_is_secure_enabled_false_keeps_the_rebuild_and_has_no_security_gap():
    app, old, product = fixture()
    plain = variant(product, app.id, program='IsSecureEnabled="false"')
    image = build(plain, old, flag_change(old['source_snapshot']))
    assert any(c.get('kind') == 'communication_table_rebuild' for c in image['changes'])
    assert 'security_mode_and_restore_requirements_unverified' not in codes(image)


def test_secure_rf_multi_device_names_both_reasons_and_object_activation():
    app, old, product = fixture()
    both = variant(product, app.id, program='IsSecureEnabled="true"', mapping='RFRxCapabilities="Slow"')
    with pytest.raises(TableConfigurationError) as error:
        build(both, old, flag_change(old['source_snapshot']))
    text = str(error.value)
    assert 'KNX Data Secure und KNX RF Multi werden nicht unterstützt' in text
    assert 'Aktivierung von Gruppenobjekten' in text
    assert 'RF-Multi-Daten' in text


def test_secure_application_refuses_link_additions():
    app, old, product = fixture()
    secure = variant(product, app.id, program='IsSecureEnabled="true"')
    snapshot = copy.deepcopy(old['source_snapshot'])
    with pytest.raises(TableConfigurationError, match='KNX Data Secure'):
        apply_link_additions(secure, snapshot, snapshot['segments'], [[1, '2/7/7']], {})


def test_secure_parameter_only_image_is_unchanged():
    app, old, product = fixture()
    secure = variant(product, app.id, program='IsSecureEnabled="true"')
    image = build(secure, old)
    verify_image(secure, image, address=old['address'], product_sha256=old['product_sha256'])
    plain = build(variant(product, app.id), old)
    assert 'security_mode_and_restore_requirements_unverified' in codes(image)
    assert CODE not in codes(image)
    assert codes(image) - codes(plain) == {'security_mode_and_restore_requirements_unverified'}
    assert image['bound_load_plan'] == plain['bound_load_plan'] and image['segments'] == plain['segments']


def with_security_mode(snapshot, state):
    """The capture of a secure-capable device with its stored ETS security mode answer (devices.security_mode)."""
    snapshot = copy.deepcopy(snapshot)
    snapshot['audit'].append({'type': 'FunctionPropertyExtStateRead', 'interface_object_type': 17,
                              'object_instance': 1, 'property_id': 51, 'data_hex': '0000'})
    snapshot['security_mode'] = ({'return_code': None, 'data_hex': None, 'state': 'unknown', 'reason': 'Timeout'}
                                 if state == 'unknown' else
                                 {'return_code': 0, 'data_hex': '0000' if state == 'off' else '0001', 'state': state})
    return snapshot


def build_with(app, old, snapshot, configuration=None):
    return build_image(app, snapshot, {}, address=old['address'], product_sha256=old['product_sha256'],
                       table_configuration=configuration)


def test_a_secure_capable_device_with_security_off_gets_the_non_secure_rebuild():
    app, old, product = fixture()
    secure, plain = variant(product, app.id, program='IsSecureEnabled="true"'), variant(product, app.id)
    snapshot = with_security_mode(old['source_snapshot'], 'off')
    image = build_with(secure, old, snapshot, flag_change(snapshot))
    expected = build_with(plain, old, copy.deepcopy(old['source_snapshot']), flag_change(snapshot))
    assert any(c.get('kind') == 'communication_table_rebuild' for c in image['changes'])
    for key in ('tables', 'table_segments', 'segments', 'group_object_table', 'table_resource_segments'):
        assert image[key] == expected[key]
    assert image['bound_load_plan']['operations'] == expected['bound_load_plan']['operations']
    assert not any(op.get('attributes', {}).get('ObjType') == '17' for op in image['bound_load_plan']['operations'])
    verify_image(secure, image, address=old['address'], product_sha256=old['product_sha256'])


@pytest.mark.parametrize('state,reason', [('on', 'Secure aktiv'), ('unknown', 'Sicherheitszustand unbekannt'),
                                          (None, 'Sicherheitszustand unbekannt')])
def test_a_secure_capable_device_without_proven_security_off_refuses_the_rebuild(state, reason):
    app, old, product = fixture()
    secure = variant(product, app.id, program='IsSecureEnabled="true"')
    snapshot = old['source_snapshot'] if state is None else with_security_mode(old['source_snapshot'], state)
    with pytest.raises(TableConfigurationError, match='KNX Data Secure') as error:
        build_with(secure, old, snapshot, flag_change(snapshot))
    assert error.value.code == CODE and reason in str(error.value)
    assert 'Kommunikationstabellen' in str(error.value)
    if state != 'on':
        assert 'neu auslesen' in str(error.value)


def test_security_off_keeps_the_rf_multi_refusal():
    app, old, product = fixture()
    both = variant(product, app.id, program='IsSecureEnabled="true"', mapping='RFRxCapabilities="Slow"')
    snapshot = with_security_mode(old['source_snapshot'], 'off')
    with pytest.raises(TableConfigurationError, match=r'nicht neu aufgebaut werden: KNX RF Multi wird nicht unterstützt\.'):
        build_with(both, old, snapshot, flag_change(snapshot))


def test_link_additions_refuse_a_device_with_secure_active():
    app, old, product = fixture()
    secure = variant(product, app.id, program='IsSecureEnabled="true"')
    snapshot = with_security_mode(old['source_snapshot'], 'on')
    with pytest.raises(TableConfigurationError, match='Secure aktiv'):
        apply_link_additions(secure, snapshot, snapshot['segments'], [[1, '2/7/7']], {})


def test_a_linked_data_secure_group_address_refuses_the_rebuild_of_a_secure_capable_device():
    from knxplain.configuration.tables import refuse_secure_group_links
    app, _, product = fixture()
    secure, plain = variant(product, app.id, program='IsSecureEnabled="true"'), variant(product, app.id)
    links = [[1, '1/1/1'], [2, '1/1/2']]
    with pytest.raises(TableConfigurationError, match='1/1/2') as error:
        refuse_secure_group_links(secure, links, {'1/1/2', '3/3/3'})
    assert error.value.code == CODE and 'KNX Data Secure' in str(error.value) and '3/3/3' not in str(error.value)
    refuse_secure_group_links(secure, links, {'3/3/3'})
    refuse_secure_group_links(plain, links, {'1/1/2'})


def test_the_project_draft_refuses_a_rebuild_with_a_data_secure_project_link(tmp_path, monkeypatch):
    from knxplain.configuration.service import ConfigurationError
    from cross_cutting.test_object_flag_editing import flag_draft
    draft, device, fingerprint = flag_draft(tmp_path, {'links': []})
    built = []
    monkeypatch.setattr('knxplain.configuration.service.build_image', lambda *a, **k: built.append(k))
    monkeypatch.setattr('knxplain.configuration.tables.is_secure_enabled', lambda app: True)
    draft.model()._raw['group_addresses']['1/1/1']['data_secure'] = True
    with pytest.raises(ConfigurationError, match='1/1/1'):
        draft.offline_image(device, {}, fingerprint)
    assert built == []


@pytest.mark.parametrize('mapping', ['RFTxCapabilities="ReadyFastSlow"', 'RFRxCapabilities="Slow"',
                                     'RFRxCapabilities="ReadyFast"'])
def test_rf_multi_device_refuses_a_table_rebuild(mapping):
    app, old, product = fixture()
    rf_multi = variant(product, app.id, mapping=mapping)
    assert rf_multi.rf_multi_device is True
    with pytest.raises(TableConfigurationError, match='KNX RF Multi') as error:
        build(rf_multi, old, flag_change(old['source_snapshot']))
    assert error.value.code == CODE


def test_rf_ready_and_non_secure_device_keeps_its_table_rebuild():
    app, old, product = fixture()
    ready = variant(product, app.id, mapping='RFTxCapabilities="Ready" RFRxCapabilities="Ready"')
    assert ready.rf_multi_device is False
    image = build(ready, old, flag_change(old['source_snapshot']))
    assert any(c.get('kind') == 'communication_table_rebuild' for c in image['changes'])
    assert CODE not in codes(image)


def test_rf_medium_without_product_mapping_refuses_a_table_rebuild():
    from family_archives import archive, property_system_b
    app, peer = property_system_b('MV-27B0', '')
    assert app.rf_multi_device is None
    with pytest.raises(TableConfigurationError, match='KNX RF') as error:
        archive(app, peer, table_configuration={'links': [], 'flags': {}})
    assert error.value.code == CODE
