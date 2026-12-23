"""The scope check of real jobs: nothing but the requested parameter bits and reproducible tables may change."""
import copy
import hashlib

import pytest

from configuration.conftest import refused, translated
from configuration.image_snapshots import ADDRESS, linked_device
from knxplain.configuration import decoding
from knxplain.configuration.image import build_image
from knxplain.devices.masks import registry
from knxplain.downloads.engine import SimulationError
from knxplain.downloads.markers import MARKERS
from knxplain.i18n import t, using_language
from knxplain.programming import scope
from knxplain.programming.scope import (NO_TABLES, TABLE_REBUILD, TABLE_TARGET, table_area, validate_job_scope,
                                        validate_parameter_scope, validate_table_scope)

SERIAL = '000c00500FF1'
MARKER = MARKERS[0]


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()
    registry._cache.clear()
    yield
    decoding._CACHE.clear()
    registry._cache.clear()


def rebuild_change(target=TABLE_TARGET):
    return {'kind': TABLE_REBUILD, 'target': list(target)}


def refused_with(start):
    """A translated refusal whose English source starts with `start`, to tell the checks apart."""

    class Check:
        def __enter__(self):
            self.context = refused(SimulationError)
            self.caught = self.context.__enter__()
            return self.caught

        def __exit__(self, *info):
            result = self.context.__exit__(*info)
            assert self.caught.value.args[0].source.startswith(start), self.caught.value.args[0].source
            return result

    return Check()


def read_image(**changes):
    """An image without table configuration that changes nothing."""
    snapshot = {'tables': {'links': []}, 'table_segments': [], 'group_object_table': {'count': 1}, 'segments': []}
    image = {'source_snapshot': snapshot, 'changes': [], 'parameters': {}, 'segments': [],
             'tables': {'links': []}, 'table_segments': [], 'group_object_table': {'count': 1}}
    image.update(changes)
    return image


class TestTablesWithoutConfiguration:
    def test_unchanged_tables_pass(self):
        assert validate_table_scope(None, read_image()) is None

    @pytest.mark.parametrize('key, value', [
        ('changes', 'rebuild'), ('table_segments', 'x'), ('tables', 'x'), ('group_object_table', 'x'),
        ('table_resource_segments', 'x')])
    def test_any_table_difference_is_refused(self, key, value):
        image = read_image(**{key: [rebuild_change()] if value == 'rebuild' else value})

        with refused(SimulationError):
            validate_table_scope(None, image)


@pytest.fixture(scope='module')
def linked():
    product, snapshot = linked_device()
    return product, snapshot


def configured_image(linked_pair):
    """An image with table configuration that rebuilds exactly the reading: the reading already holds the bytes a
    first rebuild writes."""
    product, snapshot = linked_pair
    snapshot = copy.deepcopy(snapshot)

    def build():
        links = copy.deepcopy(snapshot['tables']['links'])
        return build_image(product.app, snapshot, {}, address=ADDRESS, product_sha256=product.sha256,
                           table_configuration={'links': links, 'flags': {}})

    for read, written in zip(snapshot['segments'], build()['segments']):
        raw = bytes.fromhex(written['data_hex'])
        read.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
    return product.app, build()


class TestTablesWithConfiguration:
    def test_a_reproducible_rebuild_passes_the_whole_scope(self, linked):
        app, image = configured_image(linked)

        assert validate_job_scope(app, image, {}, SERIAL) is None

    @pytest.mark.parametrize('key', ['tables', 'table_segments', 'group_object_table', 'table_resource_segments'])
    def test_tables_that_differ_from_the_rebuild_are_refused(self, linked, key):
        app, image = configured_image(linked)
        image[key] = 'other'

        with refused_with('The table bytes'):
            validate_table_scope(app, image)

    def test_segments_that_differ_from_the_rebuild_are_refused(self, linked):
        app, image = configured_image(linked)
        image['segments'] = []

        with refused_with('The segment bytes'):
            validate_table_scope(app, image)

    def test_a_list_of_changes_that_differs_from_the_rebuild_is_refused(self, linked):
        app, image = configured_image(linked)
        image['changes'] = image['changes'] + [{}]

        with refused_with('The list of changes'):
            validate_table_scope(app, image)

    def test_the_rebuild_uses_the_context_of_the_image(self, monkeypatch):
        seen = []
        image = read_image(address='1.1.1', product_sha256='p', load_context={'l': 1}, table_configuration={'t': 1},
                           parameters={'a': '1'})

        def rebuild(app, original, parameters, **options):
            seen.append((app, original, parameters, options))
            return image

        monkeypatch.setattr(scope, 'build_image', rebuild)

        validate_table_scope('app', image)

        assert seen == [('app', image['source_snapshot'], {'a': '1'},
                         {'address': '1.1.1', 'product_sha256': 'p', 'load_context': {'l': 1},
                          'table_configuration': {'t': 1}})]


def unchanged_pair(**changes):
    """(image, rebuild without changes) that agree in every compared part."""
    segment = {'id': 's', 'address': 4, 'object_reference': None, 'data_hex': '0102'}
    links = [[0, '1/0/1']]
    original = {'segments': [segment], 'table_segments': [dict(segment, id='t')], 'tables': {'links': links},
                'group_object_table': {'count': 1}}
    image = {'source_snapshot': original, 'address': '1.1.1', 'product_sha256': 'p', 'load_context': {'x': 1}}
    rebuilt = copy.deepcopy(original)
    rebuilt.update(changes)
    return image, rebuilt


class TestUnchangedRebuild:
    def check(self, monkeypatch, image, rebuilt, seen=None):
        def build(app, original, parameters, **options):
            if seen is not None:
                seen.append((app, original, parameters, options))
            if isinstance(rebuilt, Exception):
                raise rebuilt
            return copy.deepcopy(rebuilt)

        monkeypatch.setattr(scope, 'build_image', build)
        scope._require_unchanged_rebuild('app', image)

    def test_the_rebuild_without_any_change_uses_the_links_of_the_reading(self, monkeypatch):
        image, rebuilt = unchanged_pair()
        seen = []

        self.check(monkeypatch, image, rebuilt, seen)

        assert seen == [('app', image['source_snapshot'], {},
                         {'address': '1.1.1', 'product_sha256': 'p', 'load_context': {'x': 1},
                          'table_configuration': {'links': [[0, '1/0/1']], 'flags': {}}})]
        given, original = seen[0][3]['table_configuration']['links'], image['source_snapshot']['tables']['links']
        assert given is not original and given[0] is not original[0]

    def test_metadata_of_the_segments_is_not_compared(self, monkeypatch):
        image, rebuilt = unchanged_pair()
        rebuilt['segments'][0].update(checksum='x', mask_hex='ff', index=3)

        self.check(monkeypatch, image, rebuilt)

    @pytest.mark.parametrize('key, field', [
        (key, field) for key in ('segments', 'table_segments')
        for field in ('id', 'address', 'object_reference', 'data_hex')])
    def test_another_placement_or_content_is_refused(self, monkeypatch, key, field):
        image, rebuilt = unchanged_pair()
        rebuilt[key][0][field] = 'ffff'

        with refused(SimulationError):
            self.check(monkeypatch, image, rebuilt)

    @pytest.mark.parametrize('key', ['tables', 'group_object_table'])
    def test_other_tables_are_refused(self, monkeypatch, key):
        image, rebuilt = unchanged_pair()
        rebuilt[key] = 'other'

        with refused(SimulationError):
            self.check(monkeypatch, image, rebuilt)

    def test_a_reading_and_a_rebuild_without_table_segments_agree(self, monkeypatch):
        image, rebuilt = unchanged_pair()
        del image['source_snapshot']['table_segments'], rebuilt['table_segments']

        self.check(monkeypatch, image, rebuilt)

    def test_a_rebuild_that_cannot_be_built_is_refused(self, monkeypatch):
        image, _ = unchanged_pair()

        with refused(SimulationError):
            self.check(monkeypatch, image, ValueError('cannot'))

    def test_the_marker_that_the_product_writes_is_left_out_of_the_comparison(self, monkeypatch):
        image, rebuilt = unchanged_pair()
        image['application'] = MARKER.application
        image['source_snapshot']['supplemental_segments'] = [marker_row()]
        rebuilt['segments'].append(marker_segment())

        self.check(monkeypatch, image, rebuilt)

    def test_the_whole_scope_skips_the_second_rebuild_without_table_configuration(self, monkeypatch):
        calls = []
        monkeypatch.setattr(scope, '_require_unchanged_rebuild', lambda app, image: calls.append(image))

        validate_job_scope(None, read_image(), {}, SERIAL)

        assert calls == []

    def test_the_whole_scope_checks_it_with_table_configuration(self, monkeypatch, linked):
        app, image = configured_image(linked)
        calls = []
        monkeypatch.setattr(scope, '_require_unchanged_rebuild', lambda *args: calls.append(args))

        validate_job_scope(app, image, {}, SERIAL)

        assert calls == [(app, image)]

    def test_the_whole_scope_allows_the_table_area_of_the_image(self, monkeypatch):
        seen = []
        monkeypatch.setattr(scope, 'validate_table_scope', lambda app, image: seen.append('tables'))
        monkeypatch.setattr(scope, 'table_area', lambda app, image: ('area', app, image))
        monkeypatch.setattr(scope, 'validate_parameter_scope', lambda *args: seen.append(args))
        image = read_image()

        validate_job_scope('app', image, 'parameters', 'serial')

        assert seen == ['tables', (image, 'parameters', 'serial', ('area', 'app', image))]


def area_image(changes, segments=(), tables=None):
    return {'changes': list(changes), 'source_snapshot': {'segments': list(segments), 'tables': tables}}


class TestTableArea:
    def test_without_rebuild_there_is_no_table_area(self):
        assert table_area(None, area_image([{'kind': None}, {}])) is NO_TABLES

    @pytest.mark.parametrize('target', [('tables', 1, 2), ('tables', 1, 2, 3, 4), ('segment', 'x')])
    def test_an_unknown_table_target_is_refused(self, target):
        with refused(SimulationError):
            table_area(None, area_image([rebuild_change(), rebuild_change(target)]))

    def test_the_relative_segments_of_the_three_tables_are_the_area(self, monkeypatch):
        segments = [{'id': f'r{n}', 'kind': 'relative', 'object_reference': n} for n in (1, 2, 3, 4)]
        segments.append({'id': 'abs', 'kind': 'absolute', 'object_reference': 1})
        seen = []
        monkeypatch.setattr(scope, 'memory_table_ranges',
                            lambda app, snapshot, objects:
                            seen.append((app, snapshot, objects)) or [(10, 12), (20, 21)])
        image = area_image([rebuild_change()], segments)

        ids, addresses = table_area('app', image)

        assert (ids, addresses) == ({'r1', 'r2', 'r3'}, {10, 11, 20})
        assert seen == [('app', image['source_snapshot'], {1, 2, 3})]


def segment(data, *, name='s', address=100):
    return {'id': name, 'address': address, 'data_hex': data}


def parameter_change(offset=0, mask='0f', target='s', **extra):
    return {'target': ['segment', target], 'offset': offset, 'mask_hex': mask, **extra}


def parameter_image(before='0000', after='0100', *, changes=None, parameters=None, supplemental=()):
    return {'parameters': {'p': '1'} if parameters is None else parameters,
            'source_snapshot': {'segments': [segment(before)], 'supplemental_segments': list(supplemental)},
            'segments': [segment(after)], 'changes': [parameter_change()] if changes is None else changes,
            'application': MARKER.application}


def marker_row():
    return {'id': MARKER.segment, 'address': MARKER.address, 'size': MARKER.size}


def marker_segment(**changes):
    return {'id': MARKER.segment, 'address': MARKER.address, 'data_hex': MARKER.written_hex, **changes}


def check(image, area=NO_TABLES, serial=SERIAL, parameters=None):
    return validate_parameter_scope(image, {'p': '1'} if parameters is None else parameters, serial, area)


class TestParameterScope:
    def test_a_change_inside_the_parameter_bits_passes(self):
        assert check(parameter_image()) is None

    @pytest.mark.parametrize('serial', ['', '000c00500ff', '000c00500ff12', '000c00500ffg', '000c-0500ff1',
                                        'X00c00500ff1'])
    def test_the_serial_number_needs_twelve_hex_digits(self, serial):
        with refused_with('The twelve-digit'):
            check(parameter_image(), serial=serial)

    def test_the_image_must_carry_exactly_the_requested_parameters(self):
        with refused_with('The image does not carry'):
            check(parameter_image(), parameters={'p': '2'})

    def test_parameters_may_be_given_as_pairs(self):
        check(parameter_image(), parameters=(('p', '1'),))

    @pytest.mark.parametrize('after', ['1000', '0001', 'f000'])
    def test_a_bit_outside_the_mask_is_refused(self, after):
        with refused_with('The image changes bits'):
            check(parameter_image(after=after))

    def test_the_mask_starts_at_the_offset_of_the_change(self):
        check(parameter_image(after='0001', changes=[parameter_change(offset=1)]))

    def test_the_masks_of_several_changes_add_up(self):
        check(parameter_image(after='3300', changes=[parameter_change(mask='11'), parameter_change(mask='22')]))

    def test_a_longer_mask_covers_the_following_bytes(self):
        check(parameter_image(after='0f0f', changes=[parameter_change(mask='0f0f')]))

    def test_a_bit_outside_in_an_earlier_segment_stays_refused(self):
        image = parameter_image(after='1000')
        image['source_snapshot']['segments'].append(segment('00', name='b', address=200))
        image['segments'].append(segment('00', name='b', address=200))

        with refused_with('The image changes bits'):
            check(image)

    def test_the_table_bytes_may_change_completely(self):
        check(parameter_image(after='00ff', changes=[]), area=(frozenset(), frozenset({101})))

    def test_a_table_segment_is_not_compared_but_the_next_one_is(self):
        image = parameter_image(after='ffffff', changes=[])
        image['source_snapshot']['segments'].append(segment('00', name='b', address=200))
        image['segments'].append(segment('01', name='b', address=200))
        with refused_with('The image changes bits'):
            check(image, area=(frozenset({'s'}), frozenset()))

        image['segments'].pop()
        check(image, area=(frozenset({'s'}), frozenset()))

    def test_a_segment_that_was_not_read_is_refused_even_as_table(self):
        image = parameter_image()
        image['segments'].append(segment('00', name='new'))

        with refused_with('The image writes the memory area') as caught:
            check(image, area=(frozenset({'new'}), frozenset()))
        assert caught.value.args[0].values == {'segment': 'new'}

    def test_a_changed_size_is_refused(self):
        with refused_with('The image changes the size') as caught:
            check(parameter_image(after='010000'))
        assert caught.value.args[0].values == {'segment': 's'}

    def test_the_proven_marker_needs_no_read_area_and_does_not_end_the_check(self):
        image = parameter_image(after='1000', supplemental=[marker_row()])
        image['segments'].insert(0, marker_segment())

        with refused_with('The image changes bits'):
            check(image)

        image['segments'].pop()
        check(image)

    def test_the_default_area_holds_no_table(self):
        with refused_with('The image changes bits'):
            validate_parameter_scope(parameter_image(after='00ff', changes=[]), {'p': '1'}, SERIAL)


class TestMarker:
    def image(self, supplemental=None, application=MARKER.application):
        rows = [marker_row()] if supplemental is None else supplemental
        return {'application': application, 'source_snapshot': {'supplemental_segments': rows}}

    def test_the_exact_bytes_of_the_marker_are_admitted(self):
        assert scope._admitted_marker(self.image(), marker_segment()) is True

    @pytest.mark.parametrize('key, value', [('address', 1), ('data_hex', '0000')])
    def test_other_bytes_for_a_marker_are_refused(self, key, value):
        with refused(SimulationError) as caught:
            scope._admitted_marker(self.image(), marker_segment(**{key: value}))
        assert caught.value.args[0].values == {'segment': MARKER.segment}

    @pytest.mark.parametrize('key, value', [('id', 'x'), ('address', 1), ('size', 3)])
    def test_a_marker_the_reading_does_not_hold_is_not_admitted(self, key, value):
        image = self.image([marker_row() | {key: value}])

        assert scope._admitted_marker(image, marker_segment()) is False

    @pytest.mark.parametrize('application', ['other', None])
    def test_a_product_without_marker_admits_nothing(self, application):
        assert scope._admitted_marker(self.image(application=application), marker_segment()) is False

    def test_an_image_without_supplemental_segments_admits_nothing(self):
        image = {'application': MARKER.application, 'source_snapshot': {}}

        assert scope._admitted_marker(image, marker_segment()) is False

    def test_an_image_without_application_admits_nothing(self):
        assert scope._admitted_marker({'source_snapshot': {}}, marker_segment()) is False


class TestParameterBits:
    def test_a_table_rebuild_is_skipped_and_the_following_change_counts(self):
        image = parameter_image(changes=[rebuild_change(), parameter_change(offset=1)])

        assert scope._parameter_bits(image) == {101: 0x0f}

    def test_each_address_collects_exactly_the_bits_of_its_changes(self):
        changes = [parameter_change(mask='f0'), parameter_change(offset=1, mask='0001'),
                   parameter_change(offset=1, mask='0200')]

        bits = scope._parameter_bits(parameter_image(changes=changes))

        assert bits == {100: 0xf0, 101: 0x02, 102: 0x01}

    @pytest.mark.parametrize('change', ['kind', 'no offset'])
    def test_a_derived_rewrite_is_refused(self, change):
        row = parameter_change(kind='x') if change == 'kind' else {'target': ['segment', 's']}

        with refused(SimulationError):
            scope._parameter_bits(parameter_image(changes=[row]))

    @pytest.mark.parametrize('target', [('property', 's'), ('segment', 'other'), ('segment',)])
    def test_a_parameter_outside_the_read_memory_is_refused(self, target):
        row = parameter_change()
        row['target'] = list(target) if len(target) == 2 else [target[0], None]

        with refused_with('A requested parameter'):
            scope._parameter_bits(parameter_image(changes=[row]))

    def test_a_change_without_target_is_refused(self):
        row = parameter_change()
        del row['target']

        with refused_with('A requested parameter'):
            scope._parameter_bits(parameter_image(changes=[row]))

    def test_a_target_with_more_parts_uses_the_first_two(self):
        row = parameter_change()
        row['target'] += ['more']

        assert scope._parameter_bits(parameter_image(changes=[row])) == {100: 0x0f}


def rewrite_image(before=None, after=None):
    def rows(data):
        return [] if data is None else [segment(data, name='seg 1')]

    return {'source_snapshot': {'segments': rows(before)}, 'segments': rows(after)}


def message(image, **change):
    return scope._policy_rewrite_message(image, change)


class TestRefusalMessage:
    def test_the_refusal_of_a_derived_rewrite_is_translated(self):
        with refused(SimulationError):
            scope._parameter_bits(parameter_image(changes=[parameter_change(kind='ets_parameter_policy')]))

    def test_an_unknown_kind_names_kind_and_target(self):
        text = message(rewrite_image(), kind='odd', target=['segment', 'seg', 7])

        assert text.values == {'kind': 'odd', 'name': 'seg 7'}

    def test_a_target_of_one_part_is_the_name(self):
        assert message(rewrite_image(), kind='odd', target=['seg']).values['name'] == 'seg'

    def test_a_missing_kind_and_target_have_replacement_texts(self):
        with using_language('de'):
            values = message(rewrite_image()).values

            assert translated(values['kind']) and values['name'] == t('unknown')

    @pytest.mark.parametrize('kind', ['ets_parameter_policy', 'project_download_policy'])
    def test_a_policy_names_the_changed_bytes(self, kind):
        text = message(rewrite_image('000000', '010001'), kind=kind, target=['segment', 'seg', 1])

        changed = text.values['changed']
        assert changed.values == {'count': 2, 'name': 'seg 1'} and changed.source == '{count} bytes in {name}'
        assert translated(text.values['policy'])

    def test_one_changed_byte_uses_the_singular(self):
        text = message(rewrite_image('00', '01'), kind='ets_parameter_policy', target=['segment', 'seg', 1])

        assert text.values['changed'].source == '{count} byte in {name}'

    def test_the_two_policies_have_their_own_label(self):
        with using_language('de'):
            labels = [message(rewrite_image(), kind=kind).values['policy']
                      for kind in ('ets_parameter_policy', 'project_download_policy')]

        assert all(translated(label) for label in labels) and labels[0].source != labels[1].source

    @pytest.mark.parametrize('before, after', [(None, '01'), ('00', None), (None, None)])
    def test_without_both_contents_only_the_name_is_given(self, before, after):
        text = message(rewrite_image(before, after), kind='ets_parameter_policy', target=['segment', 'seg', 1])

        assert text.values['changed'] == 'seg 1'
