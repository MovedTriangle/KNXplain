from device_fixtures import key
"""Read-gap regressions: retain contradictory evidence without guessing a length."""
import asyncio
from types import SimpleNamespace

import pytest
from xknx.telegram import apci

from knxplain.configuration import reader as reader
from configuration.test_configuration_reader import Connection, Management, tables
from cross_cutting.test_parameter_memory import fixture
from configuration.test_production_configuration_read import module


class PropertyConnection:
    def __init__(self, count_raw):
        self.count_raw = count_raw
        self.sent = []

    async def request(self, payload, **kwargs):
        self.sent.append(payload)
        if isinstance(payload, apci.PropertyDescriptionRead):
            return SimpleNamespace(payload=SimpleNamespace(property_id=23, type_=146, max_count=255))
        if isinstance(payload, apci.PropertyValueRead) and payload.start_index == 0:
            return SimpleNamespace(payload=SimpleNamespace(data=self.count_raw, count=1))
        raise AssertionError('A contradictory count must stop before any element-data read')


# 73 00 is no longer invalid: the MDT SCN-IP100.03 sends 115 little endian (see tests/configuration/test_property_element_count.py).
@pytest.mark.parametrize('count_raw', [b'\x01', b'\x00\x00\x01', bytes.fromhex('7373')])
def test_invalid_count_retains_raw_description_and_never_reads_guessed_range(count_raw):
    conn = PropertyConnection(count_raw)
    with pytest.raises(reader.ConfigurationReadError) as caught:
        asyncio.run(reader._property(reader.ReadOnlyConnection(conn), 3, 23))
    assert caught.value.details == {
        'code': 'property_element_count_invalid', 'object_index': 3, 'property_id': 23,
        'count_hex': count_raw.hex(), 'count': int.from_bytes(count_raw, 'big'),
        'max_count': 255, 'data_type': 18,
    }
    assert len(conn.sent) == 2


def test_zero_count_is_valid_without_requesting_data():
    conn = PropertyConnection(b'\x00\x00')
    result = asyncio.run(reader._property(reader.ReadOnlyConnection(conn), 3, 23))
    assert result['count'] == 0 and result['data_hex'] == ''
    assert len(conn.sent) == 2


def test_structured_failure_survives_partial_snapshot(tmp_path, monkeypatch):
    _, app, sample = fixture(tmp_path)
    details = {'code': 'property_element_count_invalid', 'object_index': 3, 'property_id': 23}

    class Failing(Connection):
        async def request(self, payload, **kwargs):
            if isinstance(payload, apci.MemoryRead):
                raise reader.ConfigurationReadError('diagnostic failure', details=details)
            return await super().request(payload, **kwargs)

    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    with pytest.raises(reader.ConfigurationReadError) as caught:
        asyncio.run(reader.read_configuration(Management(Failing()), '1.1.1', app, sample['source_sha256']))
    assert caught.value.snapshot['error_details'] == details
    assert not caught.value.snapshot['complete']
    assert not caught.value.snapshot['written']


def test_retry_filter_keeps_known_order_and_refuses_removed_targets():
    m = module()
    known = [('1.1.8', {'device_id':key('1.1.8')}), ('1.1.9', {'device_id':key('1.1.9')})]
    assert m.selected_targets(known, [key('1.1.9'), key('1.1.8'), key('1.1.8')]) == known
    assert m.selected_targets(known, [key('1.1.9')]) == [known[1]]
    with pytest.raises(ValueError, match='removed target'):
        m.selected_targets(known, ['1.1.21'])
@pytest.mark.integration


def test_selected_product_extraction_omits_other_applications_and_project_data(tmp_path):
    import zipfile
    from products.test_extract_product_data import module as extractor, project
    from application_fixtures import A
    from knxplain.products.application import Application, list_applications

    source = project(tmp_path)
    other = A.replace('M-0001', 'M-0002')
    with zipfile.ZipFile(source, 'a') as archive:
        archive.writestr('M-0002/' + other + '.xml', archive.read('M-0001/' + A + '.xml').replace(A.encode(), other.encode()))
        archive.writestr('M-0002/Hardware.xml', '<Hardware/>')
    target = tmp_path / 'selected.knxprod'
    extractor.extract_product_data(source, target, [A])
    assert [h['Id'] for h in list_applications(target)] == [A]
    assert Application.load(target, A).name == 'Test'
    with zipfile.ZipFile(source) as before, zipfile.ZipFile(target) as after:
        assert not any(n.startswith(('M-0002', 'P-')) for n in after.namelist())
        assert all(before.read(n) == after.read(n) for n in after.namelist())


@pytest.mark.integration
def test_missing_selected_application_cannot_publish_a_partial_product_file(tmp_path):
    from products.test_extract_product_data import module as extractor, project
    from application_fixtures import A
    from knxplain.products.database import ProductDatabaseError

    target = tmp_path / 'missing.knxprod'
    with pytest.raises(ProductDatabaseError):
        extractor.extract_product_data(project(tmp_path), target, [A, 'M-0001_A-FFFF-01-ABCD'])
    assert not target.exists() and not target.with_suffix('.provenance.json').exists()


def test_unloaded_application_retains_its_state_and_stops_before_memory(tmp_path, monkeypatch):
    _, app, sample = fixture(tmp_path)

    class Unloaded(Connection):
        async def request(self, payload, **kwargs):
            response = await super().request(payload, **kwargs)
            if isinstance(payload, apci.PropertyValueRead) and payload.property_id == 5:
                response.payload.data = b'\x00'
            return response

    conn = Unloaded()
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    with pytest.raises(reader.ConfigurationReadError) as caught:
        asyncio.run(reader.read_configuration(Management(conn), '1.1.1', app, sample['source_sha256']))
    assert caught.value.snapshot['error_details'] == {
        'code': 'application_not_loaded', 'object_index': 3, 'state_hex': '00'}
    assert not any(isinstance(p, apci.MemoryRead) for p in conn.sent)


def test_erased_identity_is_not_reported_as_just_a_missing_product_version():
    with pytest.raises(ValueError, match='FFFFFFFFFF'):
        module().select_product([], {'manufacturer': 65535, 'number': 65535, 'version': 255}, None)
