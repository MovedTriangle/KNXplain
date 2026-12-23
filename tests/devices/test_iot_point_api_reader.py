"""Point API reader: read-only JSON resources and CoRE link tables through an explicitly bound CoAP session."""
import ast

import pytest

from configuration.conftest import refused
from devices.bus_fakes import cases
from devices.classic_data import JSON, LIMIT, LINK_FORMAT, Coap, json_answer, links, padded_json, profile_of, run
from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks.errors import UnsupportedLayout, UnsupportedMask
from knxplain.devices.masks.iot_point_api import reader

ROOT = '/fp/g'
INVALID_LINKS = 'Invalid link format.'


def paths(payload, root=ROOT):
    return reader.collection_paths(payload, root)


def refusal(payload, root=ROOT):
    """The English source of the translated refusal of a link collection."""
    with refused(UnsupportedLayout) as caught:
        paths(payload, root)
    return caught.value.args[0].source


def refusal_json(payload):
    with refused(UnsupportedLayout) as caught:
        reader.decode_json(payload)
    return caught.value.args[0].source


def all_resources():
    return {path: json_answer('"v"') for path in reader.RESOURCES.values()}


class TestCollectionPaths:
    def test_each_link_is_a_child_resource_of_the_table(self):
        assert paths(links('/fp/g/1', '/fp/g/2', '/fp/g/x_y-9')) == ['/fp/g/1', '/fp/g/2', '/fp/g/x_y-9']

    def test_a_relative_link_is_resolved_below_the_table(self):
        assert paths(links('1', 'b')) == ['/fp/g/1', '/fp/g/b']

    def test_an_empty_collection_has_no_entries(self):
        assert paths(b'') == []
        assert paths(b' \n\t ') == []

    def test_white_space_around_the_links_and_the_commas_is_allowed(self):
        assert paths(b' </fp/g/1> , </fp/g/2>\n,\t</fp/g/3> ') == ['/fp/g/1', '/fp/g/2', '/fp/g/3']

    def test_link_attributes_are_skipped(self):
        payload = b'</fp/g/1>;ct=50;title="a, b";if=x;rt="\\"q\\"",</fp/g/2>;obs'

        assert paths(payload) == ['/fp/g/1', '/fp/g/2']

    def test_a_percent_encoded_link_is_decoded_before_it_is_checked(self):
        assert paths(links('/fp/g/%41b')) == ['/fp/g/Ab']

    def test_an_encoded_slash_makes_the_link_a_foreign_one(self):
        assert refusal(links('/fp/g%2F1/2')) == 'Foreign or duplicate IoT table link.'

    @pytest.mark.parametrize('payload', (b'</fp/g/1>', b'</fp/g/1>,</fp/g/2>'), ids=safe_id)
    def test_the_last_link_needs_no_comma(self, payload):
        assert len(paths(payload)) == len(payload.split(b','))

    def test_a_trailing_comma_is_an_incomplete_collection(self):
        assert refusal(b'</fp/g/1>,') == 'Incomplete link collection.'
        assert refusal(b'</fp/g/1>, \n') == 'Incomplete link collection.'

    @pytest.mark.parametrize('payload', (None, 'text', 5, *cases(bytearray(b'</fp/g/1>'), [b'</fp/g/1>'])),
                             ids=safe_id)
    def test_a_payload_that_is_not_bytes_is_refused(self, payload):
        assert refusal(getattr(payload, 'value', payload)) == 'Invalid IoT link collection.'

    def test_the_payload_limit_is_65536_bytes(self):
        ok = b' ' * (LIMIT - 9) + b'</fp/g/1>'
        assert len(ok) == LIMIT
        assert paths(ok) == ['/fp/g/1']

        assert refusal(b' ' + ok) == 'Invalid IoT link collection.'

    def test_bytes_that_are_no_utf8_are_refused(self):
        assert refusal(b'</fp/g/\xff>') == INVALID_LINKS

    @pytest.mark.parametrize('payload', (b'/fp/g/1', b'<>', b'</fp/g/1', b'<</fp/g/1>>', b'</fp/g/1> </fp/g/2>',
                                        b'</fp/g/1>;', b'</fp/g/1>;ct=', b'</fp/g/1>;a="b', b'</fp/g/1>,,</fp/g/2>',
                                        b',</fp/g/1>', b'</fp/g/1>;a=b c', b'x</fp/g/1>'), ids=safe_id)
    def test_a_text_that_is_no_link_list_is_refused(self, payload):
        assert refusal(payload) == INVALID_LINKS

    def test_a_second_link_that_is_broken_is_refused_too(self):
        assert refusal(b'</fp/g/1>,garbage') == INVALID_LINKS

    @pytest.mark.parametrize('href', ('/fp/g/a.b', '/fp/g/a b', '/fp/g/a?x', '/fp/g/a#x', '/fp/g/a:b', '/fp/g/ä',
                                      '/fp/g/..', '/fp/g/%2e%2e', '/fp/g/a+b', '/fp/g/a=b'),
                             ids=safe_id)
    def test_a_character_outside_the_local_path_alphabet_is_refused(self, href):
        assert refusal(links(href)) == 'The IoT link is not an allowed local resource path.'

    @pytest.mark.parametrize('href', ('/fp/x/1', '/fp/gx', '/fp/g', '/fp', '/other/g/1', '/fp/g/1/2', '/fp/g/',
                                      'a/b', '/', '//fp/g/1'), ids=safe_id)
    def test_a_link_that_is_no_direct_child_of_the_table_is_refused(self, href):
        assert refusal(links(href)) == 'Foreign or duplicate IoT table link.'

    def test_a_duplicate_link_is_refused_also_when_written_relative(self):
        assert refusal(links('/fp/g/1', '1')) == 'Foreign or duplicate IoT table link.'
        assert refusal(links('/fp/g/1', '/fp/g/2', '/fp/g/1')) == 'Foreign or duplicate IoT table link.'

    def test_the_root_decides_what_a_child_is(self):
        assert paths(links('/p/1'), '/p') == ['/p/1']
        assert refusal(links('/fp/g/1'), '/p') == 'Foreign or duplicate IoT table link.'

    def test_256_links_are_read(self):
        targets = [f'/fp/g/{number}' for number in range(256)]

        assert paths(links(*targets)) == targets

    def test_257_links_exceed_the_read_limit(self):
        targets = [f'/fp/g/{number}' for number in range(257)]

        assert refusal(links(*targets)) == 'The IoT collection exceeds the read limit.'


class TestDecodeJson:
    @pytest.mark.parametrize(('payload', 'python'), ((b'{}', '{}'), (b'[]', '[]'), (b'5', '5'),
                                                     (b'"text"', "'text'"), (b'null', 'None'), (b'true', 'True'),
                                                     (b'1.5', '1.5'),
                                                     (b'{"a": [1, {"b": 2}], "c": "d"}',
                                                      "{'a': [1, {'b': 2}], 'c': 'd'}"),
                                                     ('"\u00e4"'.encode(), "'\\u00e4'")), ids=safe_id)
    def test_a_json_document_is_decoded(self, payload, python):
        assert reader.decode_json(payload) == ast.literal_eval(python)

    @pytest.mark.parametrize('payload', (None, '{}', 5, *cases(bytearray(b'{}'), {})), ids=safe_id)
    def test_a_payload_that_is_not_bytes_is_refused(self, payload):
        assert refusal_json(getattr(payload, 'value', payload)) == 'Invalid or too large IoT representation.'

    def test_the_payload_limit_is_65536_bytes(self):
        assert reader.decode_json(padded_json(LIMIT)) == {}

        assert refusal_json(padded_json(LIMIT + 1)) == 'Invalid or too large IoT representation.'

    @pytest.mark.parametrize('payload', (b'', b'{', b'{"a":}', b"{'a': 1}", b'[1,]', b'\xff', b'{"a": "\xff"}',
                                        b'nope', b'{} {}'), ids=safe_id)
    def test_a_document_that_is_no_json_is_refused(self, payload):
        assert refusal_json(payload) == 'Invalid IoT JSON representation.'

    @pytest.mark.parametrize('payload', (b'NaN', b'Infinity', b'-Infinity', b'[NaN]', b'{"a": Infinity}'),
                             ids=safe_id)
    def test_a_number_that_json_does_not_know_is_refused(self, payload):
        assert refusal_json(payload) == 'Invalid IoT JSON representation.'

    @pytest.mark.parametrize('payload', (b'{"a": 1, "a": 2}', b'{"a": {"b": 1, "b": 1}}', b'[{"a": 1, "a": 1}]'),
                             ids=safe_id)
    def test_a_repeated_key_is_refused_on_every_level(self, payload):
        with refused(UnsupportedLayout):
            reader.decode_json(payload)

    def test_a_repeated_key_is_named_as_such(self):
        assert refusal_json(b'{"a": 1, "a": 2}') == 'Duplicate JSON key.'

    def test_equal_keys_in_different_objects_are_allowed(self):
        assert reader.decode_json(b'[{"a": 1}, {"a": 2}]') == [{'a': 1}, {'a': 2}]

    def test_a_document_nested_too_deep_is_refused(self):
        assert refusal_json(b'[' * 30000 + b']' * 30000) == 'Invalid IoT JSON representation.'


class TestReadJson:
    def test_the_json_representation_is_requested_and_returned_with_its_raw_bytes(self):
        coap = Coap({'/dev/sn': (JSON, b'{"a": 1}')})

        entry = run(reader.read_json(coap.get_resource, '/dev/sn'))

        assert entry == {'path': '/dev/sn', 'content_format': 50, 'raw': b'{"a": 1}'.hex(), 'value': {'a': 1}}
        assert coap.requests == [('/dev/sn', 50)]

    @pytest.mark.parametrize('content_format', (0, 40, 51, 60, None), ids=safe_id)
    def test_another_content_format_is_refused_with_the_path(self, content_format):
        coap = Coap({'/dev/sn': (content_format, b'{}')})

        with refused(UnsupportedLayout) as caught:
            run(reader.read_json(coap.get_resource, '/dev/sn'))

        assert caught.value.args[0].source == '{path}: the requested JSON representation is missing.'
        assert caught.value.args[0].values == {'path': '/dev/sn'}

    def test_the_format_is_checked_before_the_payload_is_decoded(self):
        coap = Coap({'/dev/sn': (40, b'not json')})

        with refused(UnsupportedLayout) as caught:
            run(reader.read_json(coap.get_resource, '/dev/sn'))

        assert caught.value.args[0].source == '{path}: the requested JSON representation is missing.'

    def test_a_payload_that_is_no_json_is_refused(self):
        coap = Coap({'/dev/sn': (JSON, b'not json')})

        with refused(UnsupportedLayout) as caught:
            run(reader.read_json(coap.get_resource, '/dev/sn'))

        assert caught.value.args[0].source == 'Invalid IoT JSON representation.'


class TestReadResources:
    def test_a_session_without_get_resource_is_refused_before_anything_is_read(self):
        with refused(UnsupportedMask):
            run(reader.read_resources(object(), {'a': '/a'}))

    def test_an_attribute_that_cannot_be_called_is_no_session(self):
        class Broken:
            get_resource = 'not callable'

        with refused(UnsupportedMask):
            run(reader.read_resources(Broken(), {'a': '/a'}))

    def test_the_resources_are_read_in_order_as_json(self):
        coap = Coap({'/dev/sn': json_answer('"123"'), '/dev/ia': json_answer('4353')})

        result = run(reader.read_resources(coap, {'serial_number': '/dev/sn', 'individual_address': '/dev/ia'}))

        assert coap.requests == [('/dev/sn', 50), ('/dev/ia', 50)]
        assert list(result['resources']) == ['serial_number', 'individual_address']
        assert result['resources']['serial_number']['value'] == '123'
        assert result['resources']['individual_address'] == {
            'path': '/dev/ia', 'content_format': 50, 'raw': b'4353'.hex(), 'value': 4353}

    def test_the_report_names_the_transport_and_says_that_nothing_was_written(self):
        result = run(reader.read_resources(Coap({}), {}))

        assert result == {'transport': 'coap', 'resources': {}, 'written': False}

    def test_a_resource_with_another_format_stops_the_reading(self):
        coap = Coap({'/a': json_answer('1'), '/b': (0, b'1'), '/c': json_answer('3')})

        with refused(UnsupportedLayout):
            run(reader.read_resources(coap, {'a': '/a', 'b': '/b', 'c': '/c'}))

        assert coap.requests == [('/a', 50), ('/b', 50)]

    def test_a_table_is_read_as_link_format_and_its_entries_as_json(self):
        coap = Coap({'/fp/g': (LINK_FORMAT, links('/fp/g/1', '2')), '/fp/g/1': json_answer('{"n": 1}'),
                     '/fp/g/2': json_answer('{"n": 2}'), '/dev/sn': json_answer('"s"')})

        result = run(reader.read_resources(coap, {'serial_number': '/dev/sn'}, {'group_objects': '/fp/g'}))

        assert coap.requests == [('/dev/sn', 50), ('/fp/g', 40), ('/fp/g/1', 50), ('/fp/g/2', 50)]
        table = result['resources']['group_objects']
        assert (table['path'], table['content_format']) == ('/fp/g', 40)
        assert table['raw'] == links('/fp/g/1', '2').hex()
        assert [entry['value'] for entry in table['value']] == [{'n': 1}, {'n': 2}]
        assert [entry['path'] for entry in table['value']] == ['/fp/g/1', '/fp/g/2']

    def test_an_empty_table_has_no_entries(self):
        coap = Coap({'/fp/g': (LINK_FORMAT, b'')})

        result = run(reader.read_resources(coap, {}, {'group_objects': '/fp/g'}))

        assert result['resources']['group_objects'] == {'path': '/fp/g', 'content_format': 40, 'raw': '', 'value': []}

    def test_several_tables_are_read_in_order(self):
        coap = Coap({'/fp/g': (LINK_FORMAT, b''), '/fp/r': (LINK_FORMAT, links('/fp/r/1')),
                     '/fp/r/1': json_answer('1')})

        result = run(reader.read_resources(coap, {}, {'group_objects': '/fp/g', 'recipients': '/fp/r'}))

        assert list(result['resources']) == ['group_objects', 'recipients']
        assert coap.requests == [('/fp/g', 40), ('/fp/r', 40), ('/fp/r/1', 50)]

    @pytest.mark.parametrize('content_format', (0, 50, 60, None), ids=safe_id)
    def test_a_table_in_another_format_is_refused_with_the_path(self, content_format):
        coap = Coap({'/fp/g': (content_format, links('/fp/g/1'))})

        with refused(UnsupportedLayout) as caught:
            run(reader.read_resources(coap, {}, {'group_objects': '/fp/g'}))

        assert caught.value.args[0].source == '{path}: the CoRE link representation is missing.'
        assert caught.value.args[0].values == {'path': '/fp/g'}
        assert coap.requests == [('/fp/g', 40)]

    def test_a_table_with_a_foreign_link_is_refused_before_an_entry_is_read(self):
        coap = Coap({'/fp/g': (LINK_FORMAT, links('/fp/g/1', '/other/1'))})

        with refused(UnsupportedLayout):
            run(reader.read_resources(coap, {}, {'group_objects': '/fp/g'}))

        assert coap.requests == [('/fp/g', 40)]

    def test_an_entry_that_is_no_json_stops_the_reading(self):
        coap = Coap({'/fp/g': (LINK_FORMAT, links('/fp/g/1', '/fp/g/2')), '/fp/g/1': (JSON, b'{'),
                     '/fp/g/2': json_answer('2')})

        with refused(UnsupportedLayout):
            run(reader.read_resources(coap, {}, {'group_objects': '/fp/g'}))

        assert coap.requests == [('/fp/g', 40), ('/fp/g/1', 50)]


class TestTableReadLimit:
    """The link payload and the entry payloads of one table together must not exceed 65536 bytes."""

    @staticmethod
    def table(prefix, *entry_sizes):
        targets = [f'{prefix}/{number}' for number in range(len(entry_sizes))]
        answers = {prefix: (LINK_FORMAT, links(*targets))}
        answers |= {target: (JSON, padded_json(size)) for target, size in zip(targets, entry_sizes)}
        return answers

    @classmethod
    def budget(cls, count):
        """The bytes that `count` entries may hold together next to their link payload."""
        return LIMIT - len(cls.table('/fp/g', *[2] * count)['/fp/g'][1])

    def read(self, answers, *prefixes):
        names = {'/fp/g': 'group_objects', '/fp/r': 'recipients'}
        return run(reader.read_resources(Coap(answers), {}, {names[prefix]: prefix for prefix in prefixes}))

    def test_a_table_of_exactly_the_limit_is_read(self):
        answers = self.table('/fp/g', self.budget(1))

        assert len(self.read(answers, '/fp/g')['resources']['group_objects']['value']) == 1

    def test_a_table_one_byte_over_the_limit_is_refused(self):
        answers = self.table('/fp/g', self.budget(1) + 1)

        with refused(UnsupportedLayout) as caught:
            self.read(answers, '/fp/g')

        assert caught.value.args[0].source == 'The IoT table data exceed the read limit.'

    def test_the_entries_add_up(self):
        half = self.budget(2) // 2 + 1
        answers = self.table('/fp/g', half, half)

        with refused(UnsupportedLayout) as caught:
            self.read(answers, '/fp/g')

        assert caught.value.args[0].source == 'The IoT table data exceed the read limit.'

    def test_the_entries_up_to_the_limit_add_up_without_a_refusal(self):
        total = self.budget(2)
        answers = self.table('/fp/g', total // 2, total - total // 2)

        assert len(self.read(answers, '/fp/g')['resources']['group_objects']['value']) == 2

    def test_every_table_has_its_own_budget(self):
        answers = self.table('/fp/g', self.budget(1)) | self.table('/fp/r', self.budget(1))

        result = self.read(answers, '/fp/g', '/fp/r')

        assert list(result['resources']) == ['group_objects', 'recipients']


class TestReadInfo:
    def test_every_resource_and_every_table_of_the_point_api_is_requested(self):
        answers = all_resources() | {path: (LINK_FORMAT, b'') for path in reader.COLLECTIONS.values()}
        coap = Coap(answers)

        info = run(reader.read_info(coap, profile_of(0x6800)))

        assert coap.requests == [(path, 50) for path in reader.RESOURCES.values()] + [
            (path, 40) for path in reader.COLLECTIONS.values()]
        assert list(info['resources']) == [*reader.RESOURCES, *reader.COLLECTIONS]
        assert info['transport'] == 'coap'
        assert info['written'] is False

    def test_the_resources_follow_the_iot_resources_of_the_falcon(self):
        assert reader.RESOURCES == {
            'serial_number': '/dev/sn', 'individual_address': '/dev/ia', 'manufacturer': '/dev/mid',
            'model': '/dev/model', 'firmware_version': '/dev/fwv', 'hardware_version': '/dev/hwv',
            'application_program': '/ap/pv', 'load_state': '/a/lsm'}
        assert reader.COLLECTIONS == {
            'group_objects': '/fp/g', 'recipients': '/fp/r', 'publishers': '/fp/p', 'parameters': '/p',
            'group_address_mapping': '/fp/gm'}

    def test_a_session_without_get_resource_is_refused(self):
        with refused(UnsupportedMask):
            run(reader.read_info(object(), profile_of(0x6800)))

    def test_a_table_entry_is_read_below_its_table(self):
        answers = all_resources() | {path: (LINK_FORMAT, b'') for path in reader.COLLECTIONS.values()}
        answers['/fp/r'] = (LINK_FORMAT, links('7'))
        answers['/fp/r/7'] = json_answer('{"x": 1}')

        info = run(reader.read_info(Coap(answers), None))

        assert info['resources']['recipients']['value'][0]['value'] == {'x': 1}
