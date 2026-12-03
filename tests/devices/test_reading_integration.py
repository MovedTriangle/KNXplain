import copy
import hashlib
import zipfile

import pytest

from knxplain.devices.reading_import import prepare_reading
from cross_cutting.test_parameter_memory import fixture


def products(tmp_path):
    product, app, snapshot = fixture(tmp_path)
    with zipfile.ZipFile(product, 'a') as archive:
        archive.writestr('M-0001/Hardware.xml', '<Hardware/>')
        archive.writestr('M-0001/Baggages/icon.png', b'opaque resource')
        archive.writestr('M-0002/unrelated.xml', '<Unrelated/>')
    snapshot['source_sha256'] = hashlib.sha256(product.read_bytes()).hexdigest()
    selected = tmp_path / 'selected.knxprod'
    with zipfile.ZipFile(product) as source, zipfile.ZipFile(selected, 'w') as target:
        for name in source.namelist():
            if name.startswith('M-0001/'):
                target.writestr(name, source.read(name))
    return product, selected, app, snapshot


def test_same_container_is_validated_and_copied_without_rebinding(tmp_path):
    product, _, snapshot = fixture(tmp_path)
    result = prepare_reading(snapshot, product, product)
    assert result == snapshot and result is not snapshot
    assert result['segments'] is not snapshot['segments']


def test_narrowed_container_keeps_all_capture_bytes_time_and_unknown_values(tmp_path):
    source, target, _, snapshot = products(tmp_path)
    before = copy.deepcopy(snapshot)
    result = prepare_reading(snapshot, source, target)
    assert snapshot == before
    assert result['source_sha256'] == hashlib.sha256(target.read_bytes()).hexdigest()
    proof = result.pop('product_rebinding')
    assert proof['original_product_sha256'] == before['source_sha256']
    assert not proof['new_device_read'] and not proof['signature_verified']
    result['source_sha256'] = before['source_sha256']
    assert result == before


def change_application(entries, app):
    name = f'M-0001/{app.id}.xml'
    entries[name] = entries[name].replace(b'Value="0"', b'Value="1"')


def change_resource(entries, app):
    entries['M-0001/Baggages/icon.png'] = b'changed'


def omit_hardware(entries, app):
    del entries['M-0001/Hardware.xml']


def add_foreign_entry(entries, app):
    entries['P-1234/0.xml'] = b'private'


def target_entries(target):
    with zipfile.ZipFile(target) as archive:
        return {n: archive.read(n) for n in archive.namelist()}


@pytest.mark.parametrize('mutate', [change_application, change_resource, omit_hardware, add_foreign_entry],
                         ids=['application', 'resource', 'omission', 'extra'])
def test_changed_or_missing_manufacturer_resources_cannot_rebind(tmp_path, mutate):
    source, target, app, snapshot = products(tmp_path)
    entries = target_entries(target)
    mutate(entries, app)
    with zipfile.ZipFile(target, 'w') as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    with pytest.raises(ValueError):
        prepare_reading(snapshot, source, target)


def test_a_duplicated_manufacturer_resource_cannot_rebind(tmp_path):
    source, target, _, snapshot = products(tmp_path)
    entries = target_entries(target)
    with zipfile.ZipFile(target, 'w') as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
        with pytest.warns(UserWarning, match='Duplicate'):
            archive.writestr('M-0001/Hardware.xml', '<Hardware/>')
    with pytest.raises(ValueError):
        prepare_reading(snapshot, source, target)


@pytest.mark.parametrize('changes,message', [
    pytest.param({'source_sha256': 'bad'}, 'Prüfsumme', id='bad_source_hash'),
    pytest.param({'complete': False}, None, id='incomplete_capture')])
def test_bad_source_hash_or_incomplete_capture_never_becomes_valid(tmp_path, changes, message):
    source, target, _, snapshot = products(tmp_path)
    with pytest.raises(ValueError, match=message):
        prepare_reading({**snapshot, **changes}, source, target)


def test_omitting_cross_manufacturer_program_association_is_not_equivalent(tmp_path):
    source, target, app, snapshot = products(tmp_path)
    # Application.from_archive also examines associations in other manufacturers.
    # Byte identity of the selected application's XML alone would miss this.
    with zipfile.ZipFile(source, 'a') as archive:
        archive.writestr('M-0002/Hardware.xml',
            f'<Hardware><Hardware2Program><ApplicationProgramRef RefId="{app.id}"/>'
            '</Hardware2Program></Hardware>')
    snapshot['source_sha256'] = hashlib.sha256(source.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='Applikationskontext'):
        prepare_reading(snapshot, source, target)


def test_changed_container_cannot_hide_an_existing_rebinding_chain(tmp_path):
    source, target, _, snapshot = products(tmp_path)
    snapshot['product_rebinding'] = {'earlier_binding': 'unreviewed'}
    with pytest.raises(ValueError, match='zweite Produkt-Umbindung'):
        prepare_reading(snapshot, source, target)
