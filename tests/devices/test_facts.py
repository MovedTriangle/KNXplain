"""Facts, objects and links of a device in the profile file: reading and checking it, joining it to the project."""
import copy
import hashlib
import json
import os

import pytest

from configuration.conftest import refused, translated
from devices.adoption_fakes import KNOWN_ID, OLD_ID
from downloads.ids import safe_id
from knxplain.devices import facts
from knxplain.devices.facts import (
    FACT_KEYS, PROBLEM_KEY, corrupt_text, digest, dummy_device_text, facts_of, identity_only_text, is_identity_only,
    links_of, merge_device_state, objects_of, read_profile, strip_facts)

DEVICE = {'manufacturer_name': 'Acme', 'hardware_name': 'Actuator', 'order_number': 'A4', 'application': 'M-0001_A-1'}
OBJECT = {'number': 1, 'text': 'Switch', 'function_text': '', 'dpts': [{'main': 1, 'sub': 1}],
          'flags': {'read': False, 'write': True, 'communication': True, 'update': False, 'read_on_init': False,
                    'transmit': False}}


@pytest.fixture(autouse=True)
def fresh_cache():
    """`read_profile` remembers files in a module dictionary. mutmut forks every mutant with a filled one."""
    facts._CACHE.clear()
    yield
    facts._CACHE.clear()


def checksum(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def profile_record(identifier=OLD_ID, *, device=DEVICE, objects=None, **changes):
    payload = {'format': 'knxplain-device-profile', 'version': 2, 'device_id': identifier, 'device': device,
               'objects': {'O-1_R-1': OBJECT} if objects is None else objects} | changes
    return payload | {'checksum': checksum(payload)}


def write(path, record):
    path.write_text(json.dumps(record))
    return path


def stored_device(identifier, **changes):
    return {'name': 'Name', 'individual_address': '1.1.1', 'device_id': identifier,
            'profile_name': 'acme_a4_' + identifier, 'communication_object_ids': []} | changes


def project_of(*identifiers):
    return {'devices': {i: stored_device(i) for i in identifiers}, 'communication_objects': {}}


class TestTexts:
    @pytest.mark.parametrize('text', [identity_only_text, dummy_device_text, corrupt_text])
    def test_every_text_for_the_user_is_translated(self, text):
        assert translated(text())


class TestDigest:
    def test_the_digest_is_the_sha256_of_the_sorted_compact_json(self):
        assert digest({'b': 1, 'a': [1, 2]}) == hashlib.sha256(b'{"a": [1, 2], "b": 1}').hexdigest()

    def test_the_order_of_the_keys_does_not_matter(self):
        assert digest({'a': 1, 'b': {'x': 1, 'y': 2}}) == digest({'b': {'y': 2, 'x': 1}, 'a': 1})

    def test_non_ascii_text_is_digested_as_utf8(self):
        assert digest({'a': 'ä'}) == hashlib.sha256('{"a": "ä"}'.encode()).hexdigest()


class TestFactsOfADevice:
    def test_only_the_fact_keys_are_facts_and_they_are_copied(self):
        device = {**DEVICE, 'name': 'Name', 'individual_address': '1.1.1', 'table_capacity': {'address_max': 5}}

        result = facts_of(device)

        assert result == {**DEVICE, 'table_capacity': {'address_max': 5}}
        assert result['table_capacity'] is not device['table_capacity']

    def test_a_nested_fact_is_copied_deeply(self):
        device = {'knxnetip_description': {'secure': {'supports': False}, 'tunnelling_slots': [{'address': '1.1.50'}]}}

        facts_of(device)['knxnetip_description']['secure']['supports'] = True
        facts_of(device)['knxnetip_description']['tunnelling_slots'][0]['address'] = 'changed'

        assert device['knxnetip_description'] == {'secure': {'supports': False},
                                                  'tunnelling_slots': [{'address': '1.1.50'}]}

    def test_missing_facts_are_left_out(self):
        assert facts_of({'manufacturer_name': 'Acme'}) == {'manufacturer_name': 'Acme'}

    def test_a_fact_with_an_empty_value_is_still_a_fact(self):
        assert facts_of({'order_number': ''}) == {'order_number': ''}

    def test_a_device_with_a_profile_problem_has_no_facts_even_if_it_holds_placeholders(self):
        assert facts_of({**DEVICE, PROBLEM_KEY: {'status': 'missing', 'detail': 'x'}}) == {}

    @pytest.mark.parametrize('key', FACT_KEYS)
    def test_every_fact_key_is_taken(self, key):
        assert facts_of({key: 'value'}) == {key: 'value'}


class TestIdentityOnly:
    @pytest.mark.parametrize('device, expected', [
        ({'product_source': 'identity'}, True),
        ({'product_source': 'product'}, False),
        ({'product_source': 'device'}, False),
        ({'product_source': None}, False),
        ({}, False),
    ], ids=safe_id)
    def test_only_the_source_identity_marks_an_identity_device(self, device, expected):
        assert is_identity_only(device) is expected


class TestStripFacts:
    def test_the_facts_and_the_problem_go_and_the_projects_own_view_stays(self):
        device = {**DEVICE, 'name': 'Name', 'individual_address': '1.1.1', PROBLEM_KEY: {'status': 'x'},
                  'communication_object_ids': ['a']}

        assert strip_facts(device) == {'name': 'Name', 'individual_address': '1.1.1', 'communication_object_ids': ['a']}

    def test_the_given_device_is_not_changed(self):
        device = {**DEVICE, 'name': 'Name'}

        strip_facts(device)

        assert device == {**DEVICE, 'name': 'Name'}

    @pytest.mark.parametrize('key', FACT_KEYS + (PROBLEM_KEY,))
    def test_each_fact_key_is_removed(self, key):
        assert strip_facts({key: 1, 'name': 'x'}) == {'name': 'x'}


class TestReadProfile:
    def test_a_missing_file_gives_none(self, tmp_path):
        assert read_profile(tmp_path / 'none.json') is None

    def test_a_valid_file_gives_its_record(self, tmp_path):
        record = profile_record()

        assert read_profile(write(tmp_path / 'p.json', record)) == record

    def test_the_path_may_be_a_string(self, tmp_path):
        record = profile_record()

        assert read_profile(str(write(tmp_path / 'p.json', record))) == record

    def test_a_record_without_device_and_objects_is_valid(self, tmp_path):
        payload = {'format': 'knxplain-device-profile', 'version': 2}
        record = payload | {'checksum': checksum(payload)}

        assert read_profile(write(tmp_path / 'p.json', record)) == record

    @pytest.mark.parametrize('damage', [
        lambda r: r | {'format': 'other'},
        lambda r: r | {'version': 1},
        lambda r: r | {'version': 3},
        lambda r: {k: v for k, v in r.items() if k != 'format'},
        lambda r: {k: v for k, v in r.items() if k != 'version'},
        lambda r: r | {'device': []},
        lambda r: r | {'objects': []},
        lambda r: r | {'device': None},
        lambda r: r | {'objects': 'x'},
    ], ids=['format', 'old_version', 'new_version', 'no_format', 'no_version', 'device_list', 'objects_list',
            'device_none', 'objects_text'])
    def test_a_record_with_a_wrong_structure_is_refused_even_with_a_valid_checksum(self, tmp_path, damage):
        payload = damage({k: v for k, v in profile_record().items() if k != 'checksum'})

        with refused():
            read_profile(write(tmp_path / 'p.json', payload | {'checksum': checksum(payload)}))

    @pytest.mark.parametrize('checksum_change', [{'checksum': 'x' * 64}, {'checksum': None}, {'checksum': 5}],
                             ids=safe_id)
    def test_a_wrong_checksum_is_refused(self, tmp_path, checksum_change):
        with refused():
            read_profile(write(tmp_path / 'p.json', profile_record() | checksum_change))

    def test_a_record_without_checksum_is_refused(self, tmp_path):
        payload = {k: v for k, v in profile_record().items() if k != 'checksum'}

        with refused():
            read_profile(write(tmp_path / 'p.json', payload))

    @pytest.mark.parametrize('content', ['', 'not json', '[]', '"text"', '5', 'null', '{"format": 1}'], ids=safe_id)
    def test_a_file_that_is_no_profile_is_refused(self, tmp_path, content):
        path = tmp_path / 'p.json'
        path.write_text(content)

        with refused():
            read_profile(path)

    def test_a_change_of_the_content_after_the_checksum_is_refused(self, tmp_path):
        record = profile_record()
        record['device'] = {**DEVICE, 'order_number': 'tampered'}

        with refused():
            read_profile(write(tmp_path / 'p.json', record))

    def test_a_folder_instead_of_a_file_is_refused(self, tmp_path):
        with refused():
            read_profile(tmp_path)

    def test_the_refusal_is_the_text_about_the_damaged_profile(self, tmp_path):
        path = tmp_path / 'p.json'
        path.write_text('not json')

        with refused() as caught:
            read_profile(path)

        assert caught.value.args[0].source == corrupt_text().source

    def test_the_result_is_a_copy_of_the_remembered_record(self, tmp_path):
        path = write(tmp_path / 'p.json', profile_record())

        first = read_profile(path)
        first['device']['order_number'] = 'changed by the caller'
        second = read_profile(path)
        second['objects'].clear()

        assert read_profile(path) == profile_record()

    def test_an_unchanged_file_is_not_read_again(self, tmp_path):
        path = write(tmp_path / 'p.json', profile_record())
        stamp = path.stat().st_mtime_ns
        assert read_profile(path) is not None
        other = profile_record(device={**DEVICE, 'order_number': 'A5'})
        path.write_text(json.dumps(other))  # a different file with the same size ...
        assert path.stat().st_size == len(json.dumps(profile_record()))
        os.utime(path, ns=(stamp, stamp))  # ... and the same time stamp

        assert read_profile(path)['device']['order_number'] == 'A4'

    def test_a_changed_time_stamp_reads_the_file_again(self, tmp_path):
        path = write(tmp_path / 'p.json', profile_record())
        stamp = path.stat().st_mtime_ns
        read_profile(path)
        path.write_text(json.dumps(profile_record(device={**DEVICE, 'order_number': 'A5'})))
        os.utime(path, ns=(stamp + 10_000_000, stamp + 10_000_000))

        assert read_profile(path)['device']['order_number'] == 'A5'

    def test_a_changed_size_reads_the_file_again(self, tmp_path):
        path = write(tmp_path / 'p.json', profile_record())
        stamp = path.stat().st_mtime_ns
        read_profile(path)
        path.write_text(json.dumps(profile_record(device={**DEVICE, 'order_number': 'A55'})))
        os.utime(path, ns=(stamp, stamp))

        assert read_profile(path)['device']['order_number'] == 'A55'

    def test_a_file_that_became_damaged_is_refused_even_if_it_was_valid_before(self, tmp_path):
        path = write(tmp_path / 'p.json', profile_record())
        read_profile(path)
        path.write_text('damaged')

        with refused():
            read_profile(path)

    def test_a_damaged_file_is_not_remembered(self, tmp_path):
        path = tmp_path / 'p.json'
        path.write_text('damaged')
        with refused():
            read_profile(path)

        assert path not in facts._CACHE

    def test_each_file_is_remembered_by_its_path(self, tmp_path):
        first = write(tmp_path / 'a.json', profile_record())
        second = write(tmp_path / 'b.json', profile_record(device={**DEVICE, 'order_number': 'B1'}))

        assert read_profile(first)['device']['order_number'] == 'A4'
        assert read_profile(second)['device']['order_number'] == 'B1'
        assert read_profile(first)['device']['order_number'] == 'A4'

    def test_the_memory_is_emptied_when_it_holds_256_files(self, tmp_path):
        facts._CACHE.update({f'file-{i}': ((0, 0), {}) for i in range(256)})

        read_profile(write(tmp_path / 'p.json', profile_record()))

        assert list(facts._CACHE) == [tmp_path / 'p.json']

    def test_the_memory_keeps_255_files_and_adds_the_new_one(self, tmp_path):
        facts._CACHE.update({f'file-{i}': ((0, 0), {}) for i in range(255)})

        read_profile(write(tmp_path / 'p.json', profile_record()))

        assert len(facts._CACHE) == 256 and tmp_path / 'p.json' in facts._CACHE


class TestObjectsAndLinksOfADevice:
    @staticmethod
    def raw():
        return {
            'devices': {OLD_ID: {'communication_object_ids': [OLD_ID + '/O-1_R-1', OLD_ID + '/O-2_R-2']}},
            'communication_objects': {
                OLD_ID + '/O-1_R-1': {**OBJECT, 'device_id': OLD_ID, 'group_address_links': ['1/1/1', '1/1/2']},
                OLD_ID + '/O-2_R-2': {**OBJECT, 'number': 2, 'device_id': OLD_ID, 'group_address_links': []},
            },
        }

    def test_the_objects_are_stored_by_local_key_without_links_and_owner(self):
        assert objects_of(self.raw(), OLD_ID) == {'O-1_R-1': OBJECT, 'O-2_R-2': {**OBJECT, 'number': 2}}

    def test_the_stored_objects_are_copies(self):
        raw = self.raw()

        objects_of(raw, OLD_ID)['O-1_R-1']['flags']['read'] = True

        assert raw['communication_objects'][OLD_ID + '/O-1_R-1']['flags']['read'] is False

    def test_the_stored_objects_are_copied_deeply(self):
        raw = self.raw()

        objects_of(raw, OLD_ID)['O-1_R-1']['dpts'][0]['main'] = 99

        assert raw['communication_objects'][OLD_ID + '/O-1_R-1']['dpts'] == [{'main': 1, 'sub': 1}]

    def test_only_the_first_slash_splits_the_local_key(self):
        raw = self.raw()
        raw['devices'][OLD_ID]['communication_object_ids'] = [OLD_ID + '/O-1/x']
        raw['communication_objects'] = {OLD_ID + '/O-1/x': {**OBJECT, 'group_address_links': ['1/1/1']}}

        assert list(objects_of(raw, OLD_ID)) == ['O-1/x']
        assert links_of(raw, OLD_ID) == {'O-1/x': ['1/1/1']}

    def test_the_links_are_listed_by_local_key_and_objects_without_link_are_left_out(self):
        assert links_of(self.raw(), OLD_ID) == {'O-1_R-1': ['1/1/1', '1/1/2']}

    def test_the_listed_links_are_copies(self):
        raw = self.raw()

        links_of(raw, OLD_ID)['O-1_R-1'].append('9/9/9')

        assert raw['communication_objects'][OLD_ID + '/O-1_R-1']['group_address_links'] == ['1/1/1', '1/1/2']

    def test_a_device_without_objects_has_none(self):
        raw = {'devices': {OLD_ID: {'communication_object_ids': []}}, 'communication_objects': {}}

        assert objects_of(raw, OLD_ID) == {} and links_of(raw, OLD_ID) == {}


class TestMergeDeviceState:
    @staticmethod
    def folder(tmp_path, **records):
        for identifier, record in records.items():
            write(tmp_path / f'acme_a4_{identifier}.json', record)
        return tmp_path

    def test_facts_and_objects_of_the_profile_join_the_project_data(self, tmp_path):
        raw = project_of(OLD_ID)

        merged = merge_device_state(raw, self.folder(tmp_path, **{OLD_ID: profile_record()}),
                                    {OLD_ID: {'O-1_R-1': ['1/1/1']}})

        device = merged['devices'][OLD_ID]
        assert device == {'name': 'Name', 'individual_address': '1.1.1', 'device_id': OLD_ID,
                          'profile_name': 'acme_a4_' + OLD_ID, **DEVICE,
                          'communication_object_ids': [OLD_ID + '/O-1_R-1']}
        assert merged['communication_objects'] == {
            OLD_ID + '/O-1_R-1': {**OBJECT, 'device_id': OLD_ID, 'group_address_links': ['1/1/1']}}

    def test_the_given_project_object_is_filled_in_place(self, tmp_path):
        raw = project_of(OLD_ID)

        merged = merge_device_state(raw, self.folder(tmp_path, **{OLD_ID: profile_record()}), {})

        assert merged is raw

    def test_the_folder_may_be_a_string(self, tmp_path):
        merged = merge_device_state(project_of(OLD_ID), str(self.folder(tmp_path, **{OLD_ID: profile_record()})), {})

        assert PROBLEM_KEY not in merged['devices'][OLD_ID]

    def test_an_object_of_the_profile_without_links_gets_an_empty_link_list(self, tmp_path):
        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: profile_record()}), {})

        assert merged['communication_objects'][OLD_ID + '/O-1_R-1']['group_address_links'] == []

    def test_the_links_of_a_device_are_copied(self, tmp_path):
        links = {OLD_ID: {'O-1_R-1': ['1/1/1']}}

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: profile_record()}), links)
        merged['communication_objects'][OLD_ID + '/O-1_R-1']['group_address_links'].append('9/9/9')

        assert links == {OLD_ID: {'O-1_R-1': ['1/1/1']}}

    def test_the_stored_objects_are_copied(self, tmp_path):
        record = profile_record()
        write(tmp_path / ('acme_a4_' + OLD_ID + '.json'), record)

        merged = merge_device_state(project_of(OLD_ID), tmp_path, {})
        merged['communication_objects'][OLD_ID + '/O-1_R-1']['flags']['read'] = True

        assert read_profile(tmp_path / ('acme_a4_' + OLD_ID + '.json')) == record

    def test_the_owner_of_a_stored_object_is_the_device_of_the_project(self, tmp_path):
        record = profile_record(objects={'O-1_R-1': {**OBJECT, 'device_id': 'someone else'}})

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: record}), {})

        assert merged['communication_objects'][OLD_ID + '/O-1_R-1']['device_id'] == OLD_ID

    def test_a_missing_profile_leaves_placeholders_and_a_problem(self, tmp_path):
        merged = merge_device_state(project_of(OLD_ID), tmp_path, {})

        device = merged['devices'][OLD_ID]
        assert device[PROBLEM_KEY]['status'] == 'missing' and translated(device[PROBLEM_KEY]['detail'])
        assert (device['manufacturer_name'], device['hardware_name'], device['order_number']) == ('', '', '')
        assert device['communication_object_ids'] == []

    def test_without_a_folder_every_profile_is_missing(self):
        merged = merge_device_state(project_of(OLD_ID, KNOWN_ID), None, {})

        assert [d[PROBLEM_KEY]['status'] for d in merged['devices'].values()] == ['missing', 'missing']

    def test_the_placeholders_keep_what_the_project_already_knows(self, tmp_path):
        raw = project_of(OLD_ID)
        raw['devices'][OLD_ID]['manufacturer_name'] = 'Known'

        merged = merge_device_state(raw, tmp_path, {})

        assert merged['devices'][OLD_ID]['manufacturer_name'] == 'Known'
        assert merged['devices'][OLD_ID]['hardware_name'] == ''

    def test_a_damaged_profile_is_reported_as_corrupt_with_its_text(self, tmp_path):
        (tmp_path / ('acme_a4_' + OLD_ID + '.json')).write_text('damaged')

        merged = merge_device_state(project_of(OLD_ID), tmp_path, {})

        problem = merged['devices'][OLD_ID][PROBLEM_KEY]
        assert problem['status'] == 'corrupt' and problem['detail'] == corrupt_text()

    def test_the_detail_of_a_corrupt_profile_keeps_its_source_text(self, tmp_path):
        (tmp_path / ('acme_a4_' + OLD_ID + '.json')).write_text('damaged')

        merged = merge_device_state(project_of(OLD_ID), tmp_path, {})

        assert translated(merged['devices'][OLD_ID][PROBLEM_KEY]['detail'])

    def test_a_profile_of_another_device_is_corrupt(self, tmp_path):
        record = profile_record(KNOWN_ID)

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: record}), {})

        problem = merged['devices'][OLD_ID][PROBLEM_KEY]
        assert problem['status'] == 'corrupt' and problem['detail'] == corrupt_text()
        assert 'application' not in merged['devices'][OLD_ID] and merged['communication_objects'] == {}

    def test_a_profile_without_a_device_id_is_corrupt(self, tmp_path):
        payload = {'format': 'knxplain-device-profile', 'version': 2, 'device': DEVICE, 'objects': {}}
        record = payload | {'checksum': checksum(payload)}

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: record}), {})

        assert merged['devices'][OLD_ID][PROBLEM_KEY]['status'] == 'corrupt'

    @pytest.mark.parametrize('missing', ['manufacturer_name', 'hardware_name', 'order_number'])
    def test_a_profile_that_lacks_a_required_fact_is_incomplete(self, tmp_path, missing):
        record = profile_record(device={k: v for k, v in DEVICE.items() if k != missing})

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: record}), {})

        device = merged['devices'][OLD_ID]
        assert device[PROBLEM_KEY]['status'] == 'incomplete' and translated(device[PROBLEM_KEY]['detail'])
        assert device[missing] == ''
        assert device['communication_object_ids'] == [OLD_ID + '/O-1_R-1']  # its objects are still shown

    def test_a_required_fact_with_an_empty_value_is_complete(self, tmp_path):
        record = profile_record(device={**DEVICE, 'order_number': ''})

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: record}), {})

        assert PROBLEM_KEY not in merged['devices'][OLD_ID]

    def test_the_other_facts_of_an_incomplete_profile_are_kept(self, tmp_path):
        record = profile_record(device={'manufacturer_name': 'Acme', 'application': 'M-0001_A-1'})

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: record}), {})

        device = merged['devices'][OLD_ID]
        assert (device['manufacturer_name'], device['application']) == ('Acme', 'M-0001_A-1')
        assert (device['hardware_name'], device['order_number']) == ('', '')

    def test_a_profile_without_a_device_section_is_incomplete(self, tmp_path):
        payload = {'format': 'knxplain-device-profile', 'version': 2, 'device_id': OLD_ID}
        record = payload | {'checksum': checksum(payload)}

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: record}), {})

        assert merged['devices'][OLD_ID][PROBLEM_KEY]['status'] == 'incomplete'

    def test_links_to_objects_that_the_profile_lacks_show_as_placeholder_objects(self, tmp_path):
        links = {OLD_ID: {'O-1_R-1': ['1/1/1'], 'O-12_R-3': ['1/1/2', '1/1/3'], 'X-5': ['1/1/4']}}

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: profile_record()}), links)

        assert merged['devices'][OLD_ID]['communication_object_ids'] == [
            OLD_ID + '/O-1_R-1', OLD_ID + '/O-12_R-3', OLD_ID + '/X-5']
        placeholder = merged['communication_objects'][OLD_ID + '/O-12_R-3']
        assert placeholder['number'] == 12 and placeholder['group_address_links'] == ['1/1/2', '1/1/3']
        assert placeholder['text'].values == {'number': 12} and translated(placeholder['text'])
        assert placeholder['function_text'] == '' and placeholder['dpts'] == [] and placeholder['device_id'] == OLD_ID
        assert placeholder['flags'] == {'read': False, 'write': False, 'communication': False, 'update': False,
                                        'read_on_init': False, 'transmit': False}
        assert merged['communication_objects'][OLD_ID + '/X-5']['number'] == 0

    def test_a_placeholder_object_of_a_device_without_profile_keeps_its_links(self, tmp_path):
        merged = merge_device_state(project_of(OLD_ID), tmp_path, {OLD_ID: {'O-4': ['1/1/1']}})

        assert merged['devices'][OLD_ID][PROBLEM_KEY]['status'] == 'missing'
        assert merged['communication_objects'][OLD_ID + '/O-4']['number'] == 4

    def test_the_number_of_a_placeholder_is_read_from_the_start_of_the_key(self, tmp_path):
        merged = merge_device_state(project_of(OLD_ID), tmp_path, {OLD_ID: {'X-O-4': ['1/1/1'], 'O-x': ['1/1/1']}})

        assert merged['communication_objects'][OLD_ID + '/X-O-4']['number'] == 0
        assert merged['communication_objects'][OLD_ID + '/O-x']['number'] == 0

    def test_a_placeholder_copies_its_links(self, tmp_path):
        links = {OLD_ID: {'O-4': ['1/1/1']}}

        merged = merge_device_state(project_of(OLD_ID), tmp_path, links)
        merged['communication_objects'][OLD_ID + '/O-4']['group_address_links'].append('9/9/9')

        assert links == {OLD_ID: {'O-4': ['1/1/1']}}

    def test_a_damaged_profile_does_not_affect_another_device(self, tmp_path):
        (tmp_path / ('acme_a4_' + OLD_ID + '.json')).write_text('damaged')
        write(tmp_path / ('acme_a4_' + KNOWN_ID + '.json'), profile_record(KNOWN_ID))

        merged = merge_device_state(project_of(OLD_ID, KNOWN_ID), tmp_path, {})

        assert merged['devices'][OLD_ID][PROBLEM_KEY]['status'] == 'corrupt'
        assert PROBLEM_KEY not in merged['devices'][KNOWN_ID]
        assert merged['devices'][KNOWN_ID]['communication_object_ids'] == [KNOWN_ID + '/O-1_R-1']
        assert merged['devices'][OLD_ID]['communication_object_ids'] == []

    def test_the_links_of_another_device_are_not_used(self, tmp_path):
        merged = merge_device_state(project_of(OLD_ID), tmp_path, {KNOWN_ID: {'O-4': ['1/1/1']}})

        assert merged['communication_objects'] == {}

    def test_a_device_without_problem_has_no_problem_key(self, tmp_path):
        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: profile_record()}), {})

        assert PROBLEM_KEY not in merged['devices'][OLD_ID]

    def test_the_objects_are_listed_in_the_order_of_the_profile(self, tmp_path):
        record = profile_record(objects={'O-2_R-2': {**OBJECT, 'number': 2}, 'O-1_R-1': OBJECT})

        merged = merge_device_state(project_of(OLD_ID), self.folder(tmp_path, **{OLD_ID: record}), {})

        assert merged['devices'][OLD_ID]['communication_object_ids'] == [OLD_ID + '/O-2_R-2', OLD_ID + '/O-1_R-1']

    def test_a_second_merge_of_the_same_project_gives_the_same_result(self, tmp_path):
        folder = self.folder(tmp_path, **{OLD_ID: profile_record()})
        once = merge_device_state(project_of(OLD_ID), folder, {OLD_ID: {'O-9': ['1/1/1']}})

        twice = merge_device_state(copy.deepcopy(once), folder, {OLD_ID: {'O-9': ['1/1/1']}})

        assert twice == once
