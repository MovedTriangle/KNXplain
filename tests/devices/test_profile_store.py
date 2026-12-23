"""The profile store: files named by device identity, facts, objects, the reading, its log and the derived cache."""
import copy
import hashlib
import json
import os
import threading

import pytest

from configuration.conftest import refused
from configuration.image_snapshots import ADDRESS, Product, reading
from devices.profile_data import device, hex_id, reading_record, sha
from downloads.ids import safe_id
from knxplain.configuration import decoding
from knxplain.configuration.decoding import DECODER_VERSION
from knxplain.configuration.image import IMAGE_VERSION
from knxplain.devices import facts as facts_module
from knxplain.devices import profile_store
from knxplain.devices.facts import FILE_VERSION, FORMAT, PROBLEM_KEY, digest, facts_of
from knxplain.devices.profile_store import FILE_LOCK, PROFILE_VERSION, DeviceProfileStore
from knxplain.devices.readings import reading_bytes
from knxplain.i18n import using_language

BAD_ID = 'The permanent device ID is missing or invalid.'
BAD_NAME = 'Invalid device profile name.'
NO_READING = 'There is no saved reading.'


@pytest.fixture(autouse=True)
def isolated_caches(monkeypatch):
    """`read_profile` and the decoder keep results per process; a mutated store must read and decode again.
    Fsync is skipped: the tests do not need durability."""
    facts_module._CACHE.clear()
    decoding._CACHE.clear()
    monkeypatch.setattr(os, 'fsync', lambda descriptor: None)
    yield
    facts_module._CACHE.clear()
    decoding._CACHE.clear()


@pytest.fixture
def store(tmp_path):
    return DeviceProfileStore(tmp_path / 'device-profiles')


@pytest.fixture
def dev():
    return device()


@pytest.fixture
def product():
    return Product()


@pytest.fixture
def snapshot(product):
    return reading(product)


@pytest.fixture
def record(dev, snapshot):
    return reading_record(dev, snapshot)


def stored(store, dev):
    return json.loads(store.path(dev).read_text())


def rewrite(store, dev, change, *, derived_checksum=False):
    """Change the profile file of `dev` with a valid file checksum (a damaged cache must be found by its own checks)."""
    data = stored(store, dev)
    change(data)
    if derived_checksum:
        data['derived']['checksum'] = digest({k: v for k, v in data['derived'].items() if k != 'checksum'})
    data['checksum'] = digest({k: v for k, v in data.items() if k != 'checksum'})
    store.path(dev).write_text(json.dumps(data))


class WriteLog:
    """Wraps `durable_write` of the store so that a test sees every write."""

    def __init__(self, monkeypatch):
        self.paths = []
        original = profile_store.durable_write

        def recording(path, raw):
            self.paths.append(path)
            original(path, raw)

        monkeypatch.setattr(profile_store, 'durable_write', recording)


class TestPath:
    def test_the_file_is_named_by_the_profile_name_in_the_store_folder(self, store, dev):
        assert store.path(dev) == store.folder / (dev['profile_name'] + '.json')

    def test_the_folder_may_be_given_as_text(self, tmp_path, dev):
        assert DeviceProfileStore(str(tmp_path)).path(dev).parent == tmp_path

    def test_the_log_folder_is_the_history_of_the_device_readings_beside_the_store(self, store, tmp_path):
        assert store.log_folder == tmp_path / 'device-readings' / 'history'

    @pytest.mark.parametrize('identifier', [None, 7, '', 'A' * 32, 'a' * 31, 'a' * 33, 'g' * 32, ' ' + 'a' * 31,
                                            'a' * 32 + '\n'], ids=safe_id)
    def test_a_device_without_a_valid_permanent_id_is_refused(self, store, dev, identifier):
        with refused() as caught:
            store.path({**dev, 'device_id': identifier})
        assert caught.value.args[0].source == BAD_ID

    def test_a_device_without_an_id_is_refused(self, store, dev):
        with refused() as caught:
            store.path({'profile_name': dev['profile_name']})
        assert caught.value.args[0].source == BAD_ID

    @pytest.mark.parametrize('name', [None, 5, '', 'acme_' + 'b' * 32, '../x_' + 'a' * 32, 'x/y_' + 'a' * 32,
                                      'ACME_' + 'a' * 32, 'acme_' + 'a' * 32 + '\n', 'a' * 101 + '_' + 'a' * 32],
                             ids=safe_id)
    def test_an_invalid_profile_name_is_refused(self, store, dev, name):
        with refused() as caught:
            store.path({**dev, 'profile_name': name})
        assert caught.value.args[0].source == BAD_NAME

    def test_a_name_of_another_device_is_refused(self, store, dev):
        with refused() as caught:
            store.path({**dev, 'profile_name': 'acme_x_' + hex_id(8)})
        assert caught.value.args[0].source == BAD_NAME

    def test_a_name_that_only_ends_with_the_id_without_a_separator_is_refused(self, store):
        identifier = hex_id(7)
        with refused() as caught:
            store.path({'device_id': identifier, 'profile_name': 'acme' + identifier})
        assert caught.value.args[0].source == BAD_NAME

    def test_a_name_of_100_characters_before_the_id_is_valid(self, store):
        identifier = hex_id(7)
        name = 'a' * 100 + '_' + identifier
        assert store.path({'device_id': identifier, 'profile_name': name}).name == name + '.json'

    def test_a_missing_name_is_refused(self, store, dev):
        with refused() as caught:
            store.path({'device_id': dev['device_id']})
        assert caught.value.args[0].source == BAD_NAME


class TestWithoutAFile:
    def test_a_device_without_a_profile_has_no_facts_no_objects_and_no_reading(self, store, dev):
        assert store.facts(dev) == {} and store.objects(dev) == {} and store.reading(dev) is None
        assert store.reading_bytes(dev) is None and store.reading_digest(dev) is None

    def test_reading_the_profile_creates_nothing(self, store, dev):
        store.facts(dev)
        assert not store.folder.exists()


class TestWriteDeviceState:
    def test_the_facts_and_the_objects_are_stored(self, store, dev):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        assert store.facts(dev) == facts_of(dev) and store.objects(dev) == {'O-1_R-1': {'number': 1}}
        assert store.reading(dev) is None

    def test_the_file_is_a_checked_profile_file(self, store, dev):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        data = stored(store, dev)
        assert (data['format'], data['version']) == (FORMAT, FILE_VERSION)
        assert (data['device_id'], data['profile_name']) == (dev['device_id'], dev['profile_name'])
        assert data['checksum'] == digest({k: v for k, v in data.items() if k != 'checksum'})
        assert set(data) == {'format', 'version', 'device_id', 'profile_name', 'device', 'objects', 'checksum'}

    def test_the_folder_is_created(self, store, dev):
        store.write_device_state(dev, {})
        assert store.path(dev).is_file()

    def test_the_reading_and_the_derived_values_stay(self, store, dev, record):
        store.write_reading(dev, record)
        rewrite(store, dev, lambda data: data.update(derived={'marker': 1}))
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        data = stored(store, dev)
        assert data['reading']['snapshot'] == record['snapshot'] and data['derived'] == {'marker': 1}

    def test_nothing_is_written_when_facts_and_objects_are_the_same(self, monkeypatch, store, dev):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        writes = WriteLog(monkeypatch)
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        assert writes.paths == []

    def test_nothing_is_written_twice_for_a_device_without_objects(self, monkeypatch, store, dev):
        store.write_device_state(dev, {})
        writes = WriteLog(monkeypatch)
        store.write_device_state(dev, {})
        assert writes.paths == []

    def test_changed_objects_are_written(self, monkeypatch, store, dev):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        writes = WriteLog(monkeypatch)
        store.write_device_state(dev, {'O-1_R-1': {'number': 2}})
        assert len(writes.paths) == 1 and store.objects(dev) == {'O-1_R-1': {'number': 2}}

    def test_changed_facts_are_written(self, monkeypatch, store, dev):
        store.write_device_state(dev, {})
        writes = WriteLog(monkeypatch)
        store.write_device_state({**dev, 'hardware_name': 'Switch 8'}, {})
        assert len(writes.paths) == 1 and store.facts(dev)['hardware_name'] == 'Switch 8'

    def test_changed_objects_keep_the_derived_values_but_changed_facts_drop_them(self, store, dev, record):
        store.write_reading(dev, record)
        rewrite(store, dev, lambda data: data.update(derived={'marker': 1}))
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        assert stored(store, dev)['derived'] == {'marker': 1}
        store.write_device_state({**dev, 'hardware_name': 'Switch 8'}, {'O-1_R-1': {'number': 1}})
        assert 'derived' not in stored(store, dev)

    def test_new_facts_are_merged_over_the_stored_ones(self, store, dev):
        store.write_device_state(dev, {})
        rewrite(store, dev, lambda data: data['device'].update(extra_fact='kept'))
        store.write_device_state({**dev, 'hardware_name': 'Switch 8'}, {})
        assert store.facts(dev) == {**facts_of({**dev, 'hardware_name': 'Switch 8'}), 'extra_fact': 'kept'}

    def test_a_device_without_facts_is_left_alone(self, store, dev):
        bare = {'device_id': dev['device_id'], 'profile_name': dev['profile_name']}
        store.write_device_state(bare, {'O-1_R-1': {'number': 1}})
        assert not store.path(dev).exists()

    def test_a_device_with_a_profile_problem_is_left_alone(self, store, dev):
        store.write_device_state({**dev, PROBLEM_KEY: {'status': 'missing'}}, {})
        assert not store.path(dev).exists()

    def test_a_device_with_an_invalid_identity_is_refused_and_nothing_is_written(self, store, dev):
        with refused():
            store.write_device_state({**dev, 'device_id': 'bad'}, {})
        assert not store.folder.exists()

    def test_a_damaged_file_is_replaced_and_its_bytes_are_kept_in_the_log(self, store, dev):
        store.folder.mkdir(parents=True)
        store.path(dev).write_bytes(b'{broken')
        store.write_device_state(dev, {})
        name = dev['profile_name'] + '-broken-' + sha(b'{broken') + '.json.broken'
        assert [p.name for p in store.log_folder.iterdir()] == [name]
        assert (store.log_folder / name).read_bytes() == b'{broken' and store.facts(dev) == facts_of(dev)

    def test_an_older_copy_of_the_damaged_file_is_not_overwritten(self, store, dev):
        store.folder.mkdir(parents=True)
        store.path(dev).write_bytes(b'{broken')
        kept = store.log_folder / (dev['profile_name'] + '-broken-' + sha(b'{broken') + '.json.broken')
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b'older copy')
        store.write_device_state(dev, {})
        assert kept.read_bytes() == b'older copy'


class TestWriteFacts:
    def test_only_the_facts_are_stored_and_the_objects_stay(self, store, dev):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        store.write_facts({**dev, 'hardware_name': 'Switch 8'})
        assert store.facts(dev)['hardware_name'] == 'Switch 8' and store.objects(dev) == {'O-1_R-1': {'number': 1}}

    def test_nothing_is_written_when_the_facts_are_the_same(self, monkeypatch, store, dev):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        writes = WriteLog(monkeypatch)
        store.write_facts(dev)
        assert writes.paths == []

    def test_nothing_is_written_when_the_facts_are_the_same_and_the_profile_has_no_objects(self, monkeypatch, store,
                                                                                         dev):
        store.write_facts(dev)
        writes = WriteLog(monkeypatch)
        store.write_facts(dev)
        assert writes.paths == []

    def test_a_device_without_a_file_gets_a_file_without_objects(self, store, dev):
        store.write_facts(dev)
        assert store.facts(dev) == facts_of(dev) and store.objects(dev) == {}

    def test_a_damaged_file_is_replaced_by_a_file_with_the_facts(self, store, dev):
        store.folder.mkdir(parents=True)
        store.path(dev).write_text('not json')
        store.write_facts(dev)
        assert store.facts(dev) == facts_of(dev)
        assert len(list(store.log_folder.glob('*.json.broken'))) == 1


class TestRender:
    def test_the_file_holds_the_facts_the_reading_and_the_objects(self, store, dev, record):
        raw = store.render(dev, record, objects={'O-1_R-1': {'number': 1}})
        data = json.loads(raw)
        assert data['device'] == facts_of(dev) and data['objects'] == {'O-1_R-1': {'number': 1}}
        assert data['reading'] == record and 'derived' not in data

    def test_the_file_is_indented_text_with_a_line_break_at_the_end(self, store, dev, record):
        raw = store.render(dev, record)
        assert raw.endswith(b'}\n') and b'\n  "format"' in raw

    def test_the_checksum_covers_everything_but_itself(self, store, dev, record):
        data = json.loads(store.render(dev, record))
        assert data['checksum'] == digest({k: v for k, v in data.items() if k != 'checksum'})

    def test_the_text_is_not_escaped(self, store, dev, record):
        raw = store.render({**dev, 'hardware_name': 'Schaltaktor f\u00fcr Heizung'}, record)
        assert 'f\u00fcr'.encode() in raw

    def test_the_given_facts_replace_the_facts_of_the_device(self, store, dev, record):
        data = json.loads(store.render(dev, record, facts={'application': 'M-1_A-1'}))
        assert data['device'] == {'application': 'M-1_A-1'}

    def test_empty_facts_leave_the_device_section_out(self, store, dev, record):
        assert 'device' not in json.loads(store.render(dev, record, facts={}))

    def test_a_derived_part_is_stored_when_it_is_given(self, store, dev, record):
        assert json.loads(store.render(dev, record, {'marker': 1}))['derived'] == {'marker': 1}

    @pytest.mark.parametrize('derived', [None, {}], ids=safe_id)
    def test_an_empty_derived_part_is_left_out(self, store, dev, record, derived):
        assert 'derived' not in json.loads(store.render(dev, record, derived))

    def test_without_a_reading_the_reading_section_is_left_out(self, store, dev):
        assert 'reading' not in json.loads(store.render(dev, None))

    def test_the_decoded_part_of_a_reading_is_not_stored(self, store, dev, record):
        data = json.loads(store.render(dev, {**record, 'decoded': {'values': {}}}))
        assert 'decoded' not in data['reading']

    def test_a_reading_in_the_wrong_format_is_refused(self, store, dev, record):
        with refused():
            store.render(dev, {**record, 'version': 1})

    def test_a_device_with_an_invalid_identity_is_refused(self, store, dev, record):
        with refused():
            store.render({**dev, 'profile_name': 'x'}, record)

    def test_rendering_writes_nothing(self, store, dev, record):
        store.render(dev, record)
        assert not store.folder.exists()

    def test_a_rendered_file_is_read_back_by_the_store(self, store, dev, record):
        store.folder.mkdir(parents=True)
        store.path(dev).write_bytes(store.render(dev, record, objects={'O-1_R-1': {'number': 1}}))
        assert store.reading(dev) == record and store.objects(dev) == {'O-1_R-1': {'number': 1}}


class TestWithFactsAndWithReading:
    def test_with_facts_gives_the_file_with_the_current_facts_and_keeps_the_rest(self, store, dev, record):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        store.write_reading(dev, record)
        rewrite(store, dev, lambda data: data.update(derived={'marker': 1}))
        data = json.loads(store.with_facts({**dev, 'hardware_name': 'Switch 8'}))
        assert data['device']['hardware_name'] == 'Switch 8' and data['objects'] == {'O-1_R-1': {'number': 1}}
        assert data['reading']['snapshot'] == record['snapshot'] and data['derived'] == {'marker': 1}

    def test_with_facts_does_not_write(self, store, dev):
        store.with_facts(dev)
        assert not store.folder.exists()

    def test_a_device_without_a_file_gets_a_file_with_only_its_facts(self, store, dev):
        data = json.loads(store.with_facts(dev))
        assert data['device'] == facts_of(dev) and 'reading' not in data and 'objects' not in data

    def test_with_reading_replaces_the_reading_and_drops_the_derived_part(self, store, dev, record, snapshot):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        rewrite(store, dev, lambda data: data.update(derived={'marker': 1}))
        other = reading_record(dev, {**snapshot, 'address': '1.1.9'})
        data = json.loads(store.with_reading(dev, other))
        assert data['reading']['snapshot']['address'] == '1.1.9' and 'derived' not in data
        assert data['objects'] == {'O-1_R-1': {'number': 1}} and data['device'] == facts_of(dev)

    def test_with_reading_replaces_the_objects_when_they_are_given(self, store, dev, record):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        data = json.loads(store.with_reading(dev, record, objects={'O-2_R-1': {'number': 2}}))
        assert data['objects'] == {'O-2_R-1': {'number': 2}}

    def test_with_reading_without_a_file_has_the_facts_and_the_reading(self, store, dev, record):
        data = json.loads(store.with_reading(dev, record))
        assert data['reading'] == record and data['device'] == facts_of(dev)

    def test_a_damaged_file_is_not_hidden(self, store, dev, record):
        store.folder.mkdir(parents=True)
        store.path(dev).write_text('{broken')
        with refused():
            store.with_facts(dev)
        with refused():
            store.with_reading(dev, record)


class TestWriteReading:
    def test_the_reading_is_stored_with_the_facts_of_the_device(self, store, dev, record):
        store.write_reading(dev, record)
        assert store.reading(dev) == record and store.facts(dev) == facts_of(dev)

    def test_the_objects_of_the_profile_stay(self, store, dev, record):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        store.write_reading(dev, record)
        assert store.objects(dev) == {'O-1_R-1': {'number': 1}}

    def test_the_derived_values_are_dropped(self, store, dev, record):
        store.write_reading(dev, record)
        rewrite(store, dev, lambda data: data.update(derived={'marker': 1}))
        store.write_reading(dev, reading_record(dev, {**record['snapshot'], 'address': '1.1.9'}))
        assert 'derived' not in stored(store, dev)

    def test_the_previous_reading_stays_in_the_log_under_its_hash(self, store, dev, record):
        store.write_reading(dev, record)
        newer = reading_record(dev, {**record['snapshot'], 'address': '1.1.9'})
        store.write_reading(dev, newer)
        logged = store.log_folder / (dev['profile_name'] + '-previous-' + sha(reading_bytes(record)) + '.json')
        assert logged.read_bytes() == reading_bytes(record) and store.reading(dev) == newer

    def test_the_same_reading_again_writes_no_log(self, store, dev, record):
        store.write_reading(dev, record)
        store.write_reading(dev, copy.deepcopy(record))
        assert not store.log_folder.exists()

    def test_a_first_reading_writes_no_log(self, store, dev, record):
        store.write_reading(dev, record)
        assert not store.log_folder.exists()

    def test_the_decoded_part_does_not_make_a_reading_different(self, store, dev, record):
        store.write_reading(dev, record)
        store.write_reading(dev, {**record, 'decoded': {'values': {}}})
        assert not store.log_folder.exists()

    def test_every_replaced_reading_is_kept(self, store, dev, record):
        readings = [reading_record(dev, {**record['snapshot'], 'address': f'1.1.{n}'}) for n in (1, 2, 3)]
        for item in readings:
            store.write_reading(dev, item)
        assert len(list(store.log_folder.glob('*-previous-*.json'))) == 2

    def test_a_reading_in_the_wrong_format_is_refused_and_the_old_one_stays(self, store, dev, record):
        store.write_reading(dev, record)
        with refused():
            store.write_reading(dev, {**record, 'version': 1})
        assert store.reading(dev) == record

    def test_a_reading_of_another_device_is_refused_and_the_profile_stays_readable(self, store, dev, record):
        store.write_reading(dev, record)
        foreign = reading_record(device(8), record['snapshot'])
        with refused():
            store.write_reading(dev, foreign)
        assert store.reading(dev) == record

    def test_a_reading_under_another_profile_name_is_refused(self, store, dev, record):
        with refused() as caught:
            store.write_reading(dev, {**record, 'profile_name': 'other_' + record['profile_name']})
        assert caught.value.args[0].source == "The reading belongs to another device."
        assert not store.folder.exists()

    def test_a_reading_of_another_device_is_never_rendered(self, store, dev, record):
        with refused():
            store.render(dev, reading_record(device(8), record['snapshot']))

    def test_a_reading_in_the_wrong_format_is_refused_without_a_file(self, store, dev, record):
        with refused():
            store.write_reading(dev, {**record, 'format': 'other'})
        assert not store.folder.exists()

    def test_a_damaged_file_is_replaced_and_its_bytes_are_kept(self, store, dev, record):
        store.folder.mkdir(parents=True)
        store.path(dev).write_bytes(b'{broken')
        store.write_reading(dev, record)
        assert store.reading(dev) == record
        assert [p.read_bytes() for p in store.log_folder.glob('*.json.broken')] == [b'{broken']

    def test_a_device_without_facts_still_gets_its_reading(self, store, dev, record):
        bare = {'device_id': dev['device_id'], 'profile_name': dev['profile_name']}
        store.write_reading(bare, record)
        assert store.reading(bare) == record and store.facts(bare) == {}

    def test_the_stored_facts_stay_when_the_device_has_none(self, store, dev, record):
        store.write_device_state(dev, {})
        bare = {'device_id': dev['device_id'], 'profile_name': dev['profile_name']}
        store.write_reading(bare, record)
        assert store.facts(dev) == facts_of(dev)


class TestLog:
    def test_a_record_is_kept_under_the_profile_name_and_the_suffix(self, store, dev, record):
        path = store.log(dev, record, name_suffix='-x')
        assert path == store.log_folder / (dev['profile_name'] + '-x.json')
        assert path.read_bytes() == reading_bytes(record)

    def test_an_existing_log_file_is_never_overwritten(self, store, dev, record):
        path = store.log(dev, record, name_suffix='-x')
        other = reading_record(dev, {**record['snapshot'], 'address': '1.1.9'})
        assert store.log(dev, other, name_suffix='-x') == path
        assert path.read_bytes() == reading_bytes(record)

    def test_another_suffix_makes_another_file(self, store, dev, record):
        assert store.log(dev, record, name_suffix='-a') != store.log(dev, record, name_suffix='-b')

    def test_a_record_in_the_wrong_format_is_refused_and_nothing_is_written(self, store, dev, record):
        with refused():
            store.log(dev, {**record, 'version': 3}, name_suffix='-x')
        assert not store.log_folder.exists()


class TestReadChecks:
    @pytest.fixture
    def written(self, store, dev, record):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        store.write_reading(dev, record)
        return dev

    def test_a_good_file_is_read(self, store, written, record):
        assert store.reading(written) == record and store.objects(written) == {'O-1_R-1': {'number': 1}}

    @pytest.mark.parametrize('content', [b'', b'{', b'[]', b'null', b'{"format": "x"}'], ids=safe_id)
    def test_a_file_that_is_no_profile_is_refused_with_a_translated_text(self, store, dev, content):
        store.folder.mkdir(parents=True)
        store.path(dev).write_bytes(content)
        for read in (store.facts, store.reading, store.objects, store.reading_bytes, store.reading_digest):
            with refused():
                read(dev)

    def test_a_file_of_another_device_under_this_name_is_refused(self, store, written, dev):
        rewrite(store, dev, lambda data: data.update(device_id=hex_id(8)))
        with refused():
            store.facts(dev)

    def test_a_file_with_another_profile_name_is_refused(self, store, written, dev):
        rewrite(store, dev, lambda data: data.update(profile_name='acme_other_' + dev['device_id']))
        with refused():
            store.facts(dev)

    def test_a_reading_of_another_device_is_refused(self, store, written, dev):
        rewrite(store, dev, lambda data: data['reading'].update(device_id=hex_id(8)))
        with refused():
            store.reading(dev)

    def test_a_reading_with_another_profile_name_is_refused(self, store, written, dev):
        rewrite(store, dev, lambda data: data['reading'].update(profile_name='acme_other_' + dev['device_id']))
        with refused():
            store.reading(dev)

    @pytest.mark.parametrize('change', [
        lambda data: data['reading'].update(version=1), lambda data: data['reading'].update(format='other'),
        lambda data: data['reading'].update(snapshot=[]), lambda data: data.update(reading='text'),
        lambda data: data['reading'].pop('device_id'), lambda data: data['reading'].pop('snapshot'),
    ], ids=['old_version', 'other_format', 'snapshot_no_dict', 'reading_text', 'no_device_id', 'no_snapshot'])
    def test_a_damaged_reading_makes_the_file_damaged(self, store, written, dev, change):
        rewrite(store, dev, change)
        with refused():
            store.reading(dev)

    def test_a_file_without_a_reading_is_valid(self, store, written, dev):
        rewrite(store, dev, lambda data: data.pop('reading'))
        assert store.reading(dev) is None and store.reading_bytes(dev) is None

    def test_a_file_with_a_wrong_checksum_is_refused(self, store, written, dev):
        data = stored(store, dev)
        data['device']['hardware_name'] = 'changed'
        store.path(dev).write_text(json.dumps(data))
        with refused():
            store.facts(dev)

    def test_the_returned_data_is_a_copy(self, store, written, dev):
        store.facts(dev)['hardware_name'] = 'changed'
        store.objects(dev)['O-1_R-1']['number'] = 99
        store.reading(dev)['snapshot']['address'] = '9.9.9'
        assert store.facts(dev)['hardware_name'] == dev['hardware_name']
        assert store.objects(dev) == {'O-1_R-1': {'number': 1}}
        assert store.reading(dev)['snapshot']['address'] == ADDRESS

    def test_a_file_without_a_device_section_has_no_facts(self, store, written, dev):
        rewrite(store, dev, lambda data: data.pop('device'))
        assert store.facts(dev) == {}

    def test_a_file_without_an_objects_section_has_no_objects(self, store, written, dev):
        rewrite(store, dev, lambda data: data.pop('objects'))
        assert store.objects(dev) == {}

    def test_the_bytes_and_the_digest_of_the_reading_are_stable(self, store, written, record):
        assert store.reading_bytes(written) == reading_bytes(record)
        assert store.reading_digest(written) == hashlib.sha256(reading_bytes(record)).hexdigest()

    def test_the_digest_does_not_change_when_only_the_derived_part_changes(self, store, written, dev):
        before = store.reading_digest(dev)
        rewrite(store, dev, lambda data: data.update(derived={'marker': 1}))
        assert store.reading_digest(dev) == before

    def test_an_invalid_device_identity_is_refused_on_every_read(self, store, dev):
        bad = {**dev, 'device_id': 'bad'}
        for read in (store.facts, store.reading, store.objects, store.reading_bytes, store.reading_digest):
            with refused():
                read(bad)


class TestLock:
    def test_all_stores_share_one_re_entrant_lock(self, tmp_path):
        first, second = DeviceProfileStore(tmp_path / 'a'), DeviceProfileStore(tmp_path / 'b')
        assert first.lock is second.lock is FILE_LOCK
        with FILE_LOCK, FILE_LOCK:
            pass

    def test_a_write_holds_the_lock_so_that_a_second_thread_waits(self, monkeypatch, store, dev):
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        original = profile_store.durable_write

        def slow(path, raw):
            started.set()
            release.wait(5)
            original(path, raw)

        monkeypatch.setattr(profile_store, 'durable_write', slow)
        writer = threading.Thread(target=lambda: store.write_device_state(dev, {}))
        writer.start()
        assert started.wait(5)

        def read():
            store.facts(dev)
            finished.set()

        reader = threading.Thread(target=read)
        reader.start()
        assert not finished.wait(0.2)
        release.set()
        writer.join(5)
        reader.join(5)
        assert finished.is_set()


class TestLoad:
    @pytest.fixture
    def ready(self, store, dev, record):
        store.write_device_state(dev, {'O-1_R-1': {'number': 1}})
        store.write_reading(dev, record)
        return dev

    @staticmethod
    def load(store, product, dev, *, address=ADDRESS, sha256=None):
        return store.load(product.app, address=address, product_sha256=sha256 or product.sha256, device=dev)

    def test_a_device_without_a_file_has_no_saved_reading(self, store, product, dev):
        with refused() as caught:
            self.load(store, product, dev)
        assert caught.value.args[0].source == NO_READING

    def test_a_file_without_a_reading_has_no_saved_reading(self, store, product, dev):
        store.write_device_state(dev, {})
        with refused() as caught:
            self.load(store, product, dev)
        assert caught.value.args[0].source == NO_READING

    def test_the_decoded_reading_and_the_profile_are_returned(self, store, product, ready, snapshot):
        decoded, profile = self.load(store, product, ready)
        assert decoded['values'] and decoded == decoding.decode_snapshot(
            product.app, snapshot, address=ADDRESS, product_sha256=product.sha256)
        assert profile['address'] == ADDRESS and profile['product']['application'] == product.app.id

    def test_the_profile_names_the_device_and_its_file(self, store, product, ready):
        _, profile = self.load(store, product, ready)
        assert profile['device_id'] == ready['device_id'] and profile['profile_name'] == ready['profile_name']
        assert profile['serial_number'] == ready['knx_serial_number']
        assert profile['filename'] == ready['profile_name'] + '.json'

    def test_the_application_of_the_project_is_compared_with_the_product(self, store, product, ready):
        _, profile = self.load(store, product, ready)
        assert profile['project_application'] == ready['application']
        assert profile['project_application_matches'] is True

    def test_a_device_without_a_serial_number_has_none(self, store, product, dev, record):
        bare = {key: value for key, value in dev.items() if key != 'knx_serial_number'}
        store.write_reading(bare, record)
        assert self.load(store, product, bare)[1]['serial_number'] is None

    def test_a_device_without_a_project_application_has_none(self, store, product, dev, record):
        bare = {key: value for key, value in dev.items() if key != 'application'}
        store.write_reading(bare, record)
        profile = self.load(store, product, bare)[1]
        assert profile['project_application'] is None and profile['project_application_matches'] is None

    def test_the_file_then_holds_the_derived_values_with_their_key(self, store, product, ready, snapshot):
        product.app.master_data_sha256 = 'cd' * 32
        self.load(store, product, ready)
        source = stored(store, ready)['derived']['source']
        assert source == {
            'device_id': ready['device_id'], 'profile_name': ready['profile_name'], 'application': product.app.id,
            'project_application': ready['application'], 'product_sha256': product.sha256,
            'master_data_sha256': 'cd' * 32, 'serial_number': ready['knx_serial_number'],
            'reading_sha256': sha(reading_bytes(reading_record(ready, snapshot))), 'address': ADDRESS,
            'decoder_version': DECODER_VERSION, 'image_version': IMAGE_VERSION, 'profile_version': PROFILE_VERSION,
            'language': 'en'}

    def test_the_derived_part_is_checked_by_its_own_checksum(self, store, product, ready):
        self.load(store, product, ready)
        derived = stored(store, ready)['derived']
        assert derived['checksum'] == digest({k: v for k, v in derived.items() if k != 'checksum'})
        assert set(derived) == {'source', 'profile', 'decoded', 'checksum'}

    def test_the_facts_of_the_device_replace_the_stored_ones_when_the_cache_is_written(self, store, product, ready):
        self.load(store, product, {**ready, 'hardware_name': 'Switch 8'})
        assert store.facts(ready)['hardware_name'] == 'Switch 8'

    def test_the_write_keeps_the_facts_the_objects_and_the_reading(self, store, product, ready, record):
        self.load(store, product, ready)
        assert store.facts(ready) == facts_of(ready) and store.objects(ready) == {'O-1_R-1': {'number': 1}}
        assert store.reading(ready) == record

    def test_the_profile_version_is_3(self):
        assert PROFILE_VERSION == 3


class TestLoadCache:
    @pytest.fixture
    def cached(self, store, dev, record, product):
        store.write_device_state(dev, {})
        store.write_reading(dev, record)
        TestLoad.load(store, product, dev)

        def plant():
            """Mark the stored derived part, with valid checksums, so that a later load shows whether it used it."""
            rewrite(store, dev, lambda data: data['derived']['decoded'].update(marker='from the cache'),
                    derived_checksum=True)
        plant()
        return dev

    @staticmethod
    def used_cache(store, product, dev, **kwargs):
        decoded, _ = TestLoad.load(store, product, dev, **kwargs)
        return decoded.get('marker') == 'from the cache'

    def test_a_second_load_uses_the_stored_derived_values(self, store, product, cached):
        assert self.used_cache(store, product, cached)

    def test_a_cache_hit_writes_nothing(self, monkeypatch, store, product, cached):
        writes = WriteLog(monkeypatch)
        self.used_cache(store, product, cached)
        assert writes.paths == []

    def test_a_cache_hit_gives_a_copy_each_time(self, store, product, cached):
        first, profile = TestLoad.load(store, product, cached)
        first['values'].clear()
        profile['address'] = 'changed'
        second, other = TestLoad.load(store, product, cached)
        assert second['values'] and other['address'] == ADDRESS

    def test_a_cache_hit_never_claims_write_rights_or_a_verified_download(self, store, product, cached):
        rewrite(store, cached, lambda data: data['derived']['profile'].update(
            write_authorized=True, hardware_download_verified=True), derived_checksum=True)
        _, profile = TestLoad.load(store, product, cached)
        assert profile['write_authorized'] is False and profile['hardware_download_verified'] is False

    def test_a_cache_hit_returns_the_stored_profile(self, store, product, cached):
        rewrite(store, cached, lambda data: data['derived']['profile'].update(stored_marker=1), derived_checksum=True)
        assert TestLoad.load(store, product, cached)[1]['stored_marker'] == 1

    @pytest.mark.parametrize('change', ['address', 'product', 'language', 'serial', 'application', 'master_data',
                                        'decoder', 'image', 'profile_version', 'reading'])
    def test_a_changed_part_of_the_key_makes_the_cache_unusable(self, monkeypatch, store, product, cached, change):
        kwargs, language = {}, 'en'
        if change == 'address':
            kwargs['address'] = '1.1.9'
        elif change == 'product':
            kwargs['sha256'] = '0' * 64
        elif change == 'language':
            language = 'de'
        elif change == 'serial':
            cached = {**cached, 'knx_serial_number': '0083:00000001'}
        elif change == 'application':
            cached = {**cached, 'application': 'M-1_A-2'}
        elif change == 'master_data':
            product.app.master_data_sha256 = 'ee' * 32
        elif change == 'decoder':
            monkeypatch.setattr(profile_store, 'DECODER_VERSION', 'other')
        elif change == 'image':
            monkeypatch.setattr(profile_store, 'IMAGE_VERSION', 'other')
        elif change == 'profile_version':
            monkeypatch.setattr(profile_store, 'PROFILE_VERSION', PROFILE_VERSION + 1)
        elif change == 'reading':
            later = '2026-02-01T00:00:00+00:00'
            rewrite(store, cached, lambda data: data['reading']['snapshot'].update(finished=later))
        try:
            with using_language(language):
                result = self.used_cache(store, product, cached, **kwargs)
        except ValueError:
            return  # the other address or product is refused by the decoder: the cache was not taken
        assert result is False

    def test_a_tampered_derived_part_is_not_used(self, store, product, cached):
        rewrite(store, cached, lambda data: data['derived']['decoded'].update(marker='from the cache', extra=1))
        assert not self.used_cache(store, product, cached)

    def test_a_derived_part_of_another_device_is_not_used(self, store, product, cached):
        rewrite(store, cached, lambda data: data['derived']['profile'].update(device_id=hex_id(8)),
                derived_checksum=True)
        assert not self.used_cache(store, product, cached)

    def test_a_derived_part_for_another_address_is_not_used(self, store, product, cached):
        rewrite(store, cached, lambda data: data['derived']['profile'].update(address='1.1.9'),
                derived_checksum=True)
        assert not self.used_cache(store, product, cached)

    @pytest.mark.parametrize('change', [
        lambda data: data['derived']['decoded'].update(values=[]),
        lambda data: data['derived']['decoded'].update(values=None),
        lambda data: data['derived']['decoded'].pop('values'),
        lambda data: data['derived'].pop('decoded'),
        lambda data: data['derived'].pop('profile'),
        lambda data: data['derived'].pop('source'),
        lambda data: data['derived'].pop('checksum'),
        lambda data: data.update(derived='text'),
        lambda data: data.update(derived=[]),
    ], ids=['values_list', 'values_none', 'no_values', 'no_decoded', 'no_profile', 'no_source', 'no_checksum',
            'derived_text', 'derived_list'])
    def test_a_damaged_derived_part_is_rebuilt_from_the_reading(self, store, product, cached, change):
        rewrite(store, cached, change)
        decoded, profile = TestLoad.load(store, product, cached)
        assert decoded['values'] and 'marker' not in decoded and profile['address'] == ADDRESS
        assert isinstance(stored(store, cached)['derived'], dict)

    def test_a_derived_part_with_the_stored_hash_of_a_missing_checksum_is_not_used(self, store, product, cached):
        rewrite(store, cached, lambda data: data['derived'].update(checksum='0' * 64))
        assert not self.used_cache(store, product, cached)

    def test_a_file_without_derived_values_is_rebuilt_and_the_file_is_written(self, store, product, cached):
        rewrite(store, cached, lambda data: data.pop('derived'))
        TestLoad.load(store, product, cached)
        assert 'derived' in stored(store, cached)

    def test_when_the_cache_cannot_be_written_the_result_still_comes_with_the_error(self, monkeypatch, store, product,
                                                                                    cached):
        rewrite(store, cached, lambda data: data.pop('derived'))

        def refuse(path, raw):
            raise OSError('disk full')

        monkeypatch.setattr(profile_store, 'durable_write', refuse)
        decoded, profile = TestLoad.load(store, product, cached)
        assert decoded['values'] and profile['cache_write_error'] == 'disk full'

    def test_a_cache_that_was_written_has_no_error_note(self, store, product, cached):
        rewrite(store, cached, lambda data: data.pop('derived'))
        assert 'cache_write_error' not in TestLoad.load(store, product, cached)[1]

    def test_a_reading_that_does_not_fit_the_product_is_refused_and_the_file_stays(self, store, product, dev, record):
        record['snapshot']['program']['version'] ^= 1
        store.write_reading(dev, record)
        before = store.path(dev).read_bytes()
        with pytest.raises(ValueError):
            TestLoad.load(store, product, dev)
        assert store.path(dev).read_bytes() == before
