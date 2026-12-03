from device_fixtures import key, reading_device, reading_filename
import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from knxplain.configuration import reader as configuration_reader
from configuration.test_configuration_reader import Connection, Management, tables
from cross_cutting.test_parameter_memory import fixture

pytestmark = pytest.mark.research


def module():
    spec = importlib.util.spec_from_file_location('production_read', 'scripts/diagnostics/read_production_configurations.py')
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def test_targets_use_known_physical_devices_and_only_confirmed_extra_discoveries():
    m = module()
    project = {'devices': {'0.0.240': {'hardware_name': 'Dummy', 'individual_address':'0.0.240', 'profile_name':'dummy'}, key('1.1.1'): {'hardware_name': 'Actuator', 'individual_address':'1.1.1', 'profile_name':'fixture'}}}
    discovery = {'present': ['1.1.27'], 'devices': [{'address': '1.1.27', 'product': None}, {'address': '1.1.5'}]}
    assert [address for address, _ in m.targets(project, discovery)] == ['1.1.1']


def two_candidate_products():
    row = (Path('product'), {'Id': 'M-0001_A-0001-10-AAAA', 'ApplicationNumber': '1', 'ApplicationVersion': '16'})
    second = (Path('other'), {**row[1], 'Id': 'M-0001_A-0001-10-BBBB'})
    return row, second


def test_a_product_with_another_version_than_the_fresh_reading_is_refused():
    row, _ = two_candidate_products()
    p = {'manufacturer': 1, 'number': 1, 'version': 17}
    with pytest.raises(ValueError): module().select_product([row], p, row[1]['Id'])


def test_two_candidate_descriptions_without_an_explicit_id_are_never_guessed():
    row, second = two_candidate_products()
    p = {'manufacturer': 1, 'number': 1, 'version': 16}
    with pytest.raises(ValueError): module().select_product([row, second], p, None)


def test_an_explicit_id_selects_one_of_two_candidate_descriptions():
    row, second = two_candidate_products()
    p = {'manufacturer': 1, 'number': 1, 'version': 16}
    assert module().select_product([row, second], p, row[1]['Id']) == row


def test_entire_acquisition_with_local_reader_preserves_previous_files(tmp_path, monkeypatch):
    m = module()
    product, app, snapshot = fixture(tmp_path)
    source = tmp_path / 'project.json'
    source.write_text('{}')
    previous = tmp_path / 'device-readings' / 'untouched.txt'
    previous.parent.mkdir(); previous.write_text('keep')
    connection = Connection()
    manager = Management(connection)
    class LocalXKNX:
        def __init__(self, **kwargs): self.management = manager
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
    monkeypatch.setattr(m, 'XKNX', LocalXKNX)
    monkeypatch.setattr(m, 'read_raw_tables', tables)
    monkeypatch.setattr(configuration_reader, 'read_raw_tables', tables)
    args = SimpleNamespace(output=tmp_path / 'new-run', gateway='local-fixture', project=source)
    known = [('1.1.1', {**reading_device(snapshot), 'name':'fixture', 'project_application':app.id})]
    asyncio.run(m.acquire(args, known, [(product, {'Id': app.id, 'ApplicationNumber': '1', 'ApplicationVersion': '16'})]))
    report = json.loads((args.output / 'report.json').read_text())
    assert report['complete'] and not report['written']
    assert report['devices'][0]['status'] == 'captured_and_decoded'
    assert (args.output / 'readings' / reading_filename('1.1.1')).exists()
    assert all(type(payload) in configuration_reader.READ_APCI for payload in connection.sent)
    assert previous.read_text() == 'keep' and source.read_text() == '{}'


def test_inventory_resolves_canonical_project_product_data_without_bus(tmp_path, monkeypatch, capsys):
    m = module()
    project = tmp_path / 'project.json'
    monkeypatch.setattr(m, 'read_project', lambda path: {'devices': {}})
    searched = []
    def catalog(directories):
        searched.extend(directories)
        return []
    monkeypatch.setattr(m, 'catalog', catalog)
    monkeypatch.setattr(m, 'XKNX', lambda **kwargs: pytest.fail('Offline inventory must not open a bus'))
    monkeypatch.setattr(m.sys, 'argv', ['read_production_configurations', '--project', str(project),
        '--discovery', str(tmp_path / 'absent.json'), '--output', str(tmp_path / 'unused'), '--inventory'])
    m.main()
    assert searched == [tmp_path / 'product-data']
    assert json.loads(capsys.readouterr().out)['product_descriptions'] == 0
    assert not (tmp_path / 'unused').exists()
