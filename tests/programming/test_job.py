"""Programming jobs: reading age, approvals, the comparison of a fresh reading, the durable run and the recovery.

The job runs against a recording backend in memory; nothing reaches a bus.
"""
import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from configuration.conftest import refused, translated
from knxplain.configuration import decoding as configuration_decoding
from knxplain.configuration import legacy_image, parameter_context
from knxplain.devices import profile
from knxplain.devices.keys import profile_name
from knxplain.downloads import differential, execution_profile
from knxplain.products import parameters as product_parameters
from knxplain.programming import execution_policy, execution_registry, job
from knxplain.programming.job import (ProgrammingJob, check_snapshot, context_for, expected_values,
                                      require_recent_reading, require_unchanged, same_float)
from programming.job_data import DEVICE_ID, SERIAL, task_archive
from simulation.system7_data import system7_archive

NOW = datetime(2026, 5, 2, 12, tzinfo=timezone.utc)
RAW = b'archive bytes'
NAME = profile_name({'manufacturer_name': 'MDT', 'order_number': 'AKK'}, DEVICE_ID)


@pytest.fixture(autouse=True)
def fresh_caches():
    configuration_decoding._CACHE.clear()


class TestRecentReading:
    @pytest.mark.parametrize('age', [timedelta(0), timedelta(hours=23), timedelta(hours=24)],
                             ids=('now', 'hours', 'bound'))
    def test_a_reading_of_the_last_day_is_accepted(self, age):
        assert require_recent_reading({'finished': (NOW - age).isoformat()}, NOW) is None

    @pytest.mark.parametrize('age', [timedelta(seconds=-1), timedelta(hours=24, seconds=1)],
                             ids=('future', 'old'))
    def test_another_age_is_refused(self, age):
        with refused():
            require_recent_reading({'finished': (NOW - age).isoformat()}, NOW)

    @pytest.mark.parametrize('snapshot', [lambda: {}, lambda: None, lambda: {'finished': 'yesterday'},
                                          lambda: {'finished': '2026-05-02T12:00:00'}, lambda: {'finished': None}],
                             ids=('missing', 'no-dict', 'text', 'naive', 'none'))
    def test_an_unreadable_time_is_refused(self, snapshot):
        with refused():
            require_recent_reading(snapshot(), NOW)

    def test_the_current_time_is_the_default(self):
        assert require_recent_reading({'finished': datetime.now(timezone.utc).isoformat()}) is None


def segment(**changes):
    return {'id': 's', 'address': 256, 'size': 2, 'data_hex': '0102', **changes}


def prop(**changes):
    return {'object_reference': 3, 'property_id': 5, 'data_hex': '0A', **changes}


def reading_content():
    return {'segments': [segment()], 'properties': [prop()], 'table_segments': [segment(id='t')],
            'tables': {'links': []}, 'group_object_table': {'sha256': 'x'}}


def image_with(operations=(), snapshot=None, **changes):
    snapshot = snapshot if snapshot is not None else reading_content()
    return {**reading_content(), 'source_snapshot': snapshot,
            'bound_load_plan': {'operations': list(operations)}, **changes}


def write(target=('3', '5'), data='0a', key='inline_data_hex', name='LdCtrlWriteProp', **attributes):
    return {'operation': name, 'attributes': {'ObjIdx': target[0], 'PropId': target[1], **attributes}, key: data}


class TestRequireUnchanged:
    def test_an_image_equal_to_the_reading_passes(self):
        assert require_unchanged(image_with([write()])) is None

    def test_an_image_without_the_optional_parts_passes(self):
        image = {'source_snapshot': {}, 'bound_load_plan': {'operations': []}}

        assert require_unchanged(image) is None

    def test_missing_lists_count_as_empty(self):
        image = {'source_snapshot': {'segments': [], 'properties': [], 'table_segments': None,
                                     'group_object_table': None},
                 'table_segments': [], 'bound_load_plan': {'operations': []}}

        assert require_unchanged(image) is None

    @pytest.mark.parametrize('changes', [
        lambda: {'parameters': {'p': 1}}, lambda: {'changes': [1]},
        lambda: {'segments': [segment(data_hex='0103')]}, lambda: {'segments': [segment(address=257)]},
        lambda: {'segments': [segment(size=3)]}, lambda: {'segments': [segment(id='other')]},
        lambda: {'properties': [prop(data_hex='0B')]}, lambda: {'properties': [prop(object_reference=4)]},
        lambda: {'properties': [prop(property_id=6)]},
        lambda: {'table_segments': [segment(id='t', data_hex='ff')]},
        lambda: {'table_segments': [segment(id='u')]},
        lambda: {'table_segments': [segment(id='t', address=1)]},
        lambda: {'table_segments': [segment(id='t', size=1)]},
        lambda: {'tables': {'links': [1]}}, lambda: {'group_object_table': {'sha256': 'y'}},
    ], ids=('parameters', 'changes', 'data', 'address', 'size', 'id', 'property-data', 'property-object',
            'property-id', 'table-data', 'table-id', 'table-address', 'table-size', 'tables', 'group-objects'))
    def test_every_difference_is_refused(self, changes):
        with refused():
            require_unchanged(image_with(**changes()))


class TestPlannedWrites:
    def test_other_operations_are_not_compared(self):
        ops = [{'operation': 'LdCtrlLoad', 'attributes': {}},
               {'operation': 'LdCtrlWriteRelMem', 'attributes': {}}, write()]

        assert require_unchanged(image_with(ops)) is None

    @pytest.mark.parametrize('name', ['LdCtrlWriteMem', 'LdCtrlWriteRelMem'])
    def test_memory_data_from_the_product_is_refused(self, name):
        with refused():
            require_unchanged(image_with([{'operation': name, 'attributes': {}, 'inline_data_hex': '00'}]))

    def test_a_memory_write_of_the_image_is_compared_with_the_segments(self):
        op = {'operation': 'LdCtrlWriteMem', 'attributes': {}, 'inline_data_hex': None}

        assert require_unchanged(image_with([op])) is None

    def test_the_refusal_of_product_data_comes_before_later_operations(self):
        ops = [{'operation': 'LdCtrlWriteMem', 'attributes': {}, 'inline_data_hex': '00'}, write(data='ff')]

        with refused() as caught:
            require_unchanged(image_with(ops))

        assert caught.value.args[0].source != job.first_trial_changes_nothing_text().source

    def test_a_property_with_another_value_is_refused(self):
        with refused() as caught:
            require_unchanged(image_with([write(data='0b')]))

        assert caught.value.args[0].source == job.first_trial_changes_nothing_text().source

    def test_a_later_write_is_checked_too(self):
        with refused():
            require_unchanged(image_with([{'operation': 'LdCtrlLoad', 'attributes': {}}, write(),
                                          write(data='0b')]))

    @pytest.mark.parametrize('operation', [
        lambda: write(target=('3', '6')), lambda: write(target=('4', '5')), lambda: write(StartElement='2'),
    ], ids=('property', 'object', 'start-element'))
    def test_a_property_that_the_reading_lacks_is_refused(self, operation):
        with refused() as caught:
            require_unchanged(image_with([operation()]))

        assert caught.value.args[0].values == {'object_index': operation()['attributes']['ObjIdx'],
                                               'property_id': operation()['attributes']['PropId']}

    def test_the_first_element_may_be_named(self):
        assert require_unchanged(image_with([write(StartElement='1')])) is None

    def test_prepared_attributes_and_data_replace_the_product_ones(self):
        op = write(target=('9', '9'), data='ff')
        op.update(prepared_attributes={'ObjIdx': '3', 'PropId': '5'}, prepared_data_hex='0a')

        assert require_unchanged(image_with([op])) is None

    @pytest.mark.parametrize('key', ['resource_properties', 'write_properties'])
    def test_other_captures_of_the_reading_count(self, key):
        snapshot = {**reading_content(), key: [
            {'state': 'empty'}, {'after': {'object_reference': 7, 'property_id': 8, 'data_hex': 'AB'}}]}

        image = image_with([write(target=('7', '8'), data='ab')], snapshot)

        assert require_unchanged(image) is None

    def test_an_empty_capture_gives_no_value(self):
        snapshot = {**reading_content(), 'resource_properties': [
            {'state': 'empty', 'after': {'object_reference': 7, 'property_id': 8, 'data_hex': 'ab'}}]}

        with refused():
            require_unchanged(image_with([write(target=('7', '8'), data='ab')], snapshot))

    def test_the_load_recipe_of_a_captured_load_property_is_not_compared(self):
        snapshot = {**reading_content(), 'load_properties': [{'after': {'object_reference': 3}}]}

        assert require_unchanged(image_with([write(target=('3', '27'), data='ff')], snapshot)) is None

    def test_a_memory_control_block_of_another_object_is_compared(self):
        snapshot = {**reading_content(), 'load_properties': [{'after': {'object_reference': 4}}]}

        with refused():
            require_unchanged(image_with([write(target=('3', '27'))], snapshot))

    def test_a_write_after_the_load_recipe_is_still_compared(self):
        snapshot = {**reading_content(), 'load_properties': [{'after': {'object_reference': 3}}]}

        with refused():
            require_unchanged(image_with([write(target=('3', '27')), write(data='ff')], snapshot))

    def test_only_the_memory_control_block_of_a_load_property_is_skipped(self):
        snapshot = {**reading_content(), 'load_properties': [{'after': {'object_reference': 3}}]}

        with refused():
            require_unchanged(image_with([write(data='ff')], snapshot))


@dataclass(frozen=True)
class Partial:
    raw: bytes
    parameters: tuple
    serial_number: str | None = None
    approved_archive_sha256: str = ''
    approve_full_download: bool = False
    approve_basic_restart: bool = False
    download_mode: str = 'full'
    approved_download_mode: str = ''

    def candidate(self):
        return {'image': 'candidate'}

    def validate_scope(self, image):
        Seen.scopes.append(image)


@dataclass(frozen=True)
class FullOnly:
    raw: bytes
    parameters: tuple
    serial_number: str | None = None
    approved_archive_sha256: str = ''
    approve_full_download: bool = False
    approve_basic_restart: bool = False

    candidate = Partial.candidate
    validate_scope = Partial.validate_scope


class Simulated(Partial):
    pass


class Seen:
    scopes = []


@pytest.fixture
def factory(monkeypatch):
    """The product of the archive, the executions and the trial image check as recorders."""
    seen = SimpleNamespace(executions=[], evidence=[], trials=[], unchanged=[], executor=Partial)
    Seen.scopes = []
    app = SimpleNamespace(mask_version=0x0705)
    monkeypatch.setattr(profile, 'archive_application', lambda raw: (app, {}, ''))
    monkeypatch.setattr(execution_profile, 'execution_model', lambda a: 'Model')
    monkeypatch.setattr(execution_policy, 'require_hardware_evidence',
                        lambda a, **k: seen.evidence.append((a is app, k)))
    monkeypatch.setattr(execution_policy, 'require_trial_mask', lambda a, mode: seen.trials.append((a is app, mode)))
    monkeypatch.setattr(job, 'require_unchanged', seen.unchanged.append)

    def execution_for(model, *, real):
        seen.executions.append((model, real))
        return seen.executor if real else Simulated

    monkeypatch.setattr(execution_registry, 'execution_for', execution_for)
    return seen


class TestSimulatedContext:
    def test_the_offline_execution_gets_sorted_parameters(self, factory):
        context = context_for(RAW, {'b': '2', 'a': '1'}, SERIAL, simulated=True)

        assert context == Simulated(RAW, (('a', '1'), ('b', '2')), serial_number=SERIAL, download_mode='full')
        assert factory.executions == [('Model', False)] and factory.evidence == []
        assert factory.trials == [] and factory.unchanged == []

    def test_a_partial_simulation_needs_no_evidence(self, factory):
        assert context_for(RAW, {}, None, simulated=True, download_mode='grp').download_mode == 'grp'

    def test_a_first_trial_checks_the_mask_and_the_image(self, factory):
        context_for(RAW, {}, None, simulated=True, first_hardware_trial=True, download_mode='par')

        assert factory.trials == [(True, 'par')] and factory.unchanged == [{'image': 'candidate'}]


class TestRealContext:
    def test_a_full_download_binds_the_approval_to_the_archive(self, factory):
        context = context_for(RAW, {'b': '2', 'a': '1'}, SERIAL)

        assert context == Partial(RAW, (('a', '1'), ('b', '2')), serial_number=SERIAL,
                                  approved_archive_sha256=hashlib.sha256(RAW).hexdigest(),
                                  approve_full_download=True, approve_basic_restart=True)
        assert factory.executions == [('Model', True)] and factory.unchanged == []
        assert factory.evidence == [(True, {'first_hardware_trial': False, 'download_mode': 'full'})]
        assert Seen.scopes == [{'image': 'candidate'}]

    def test_an_unknown_serial_number_is_empty(self, factory):
        assert context_for(RAW, {}, None).serial_number == ''

    def test_a_proven_partial_mode_is_approved_alone(self, factory):
        context = context_for(RAW, {}, SERIAL, download_mode='par', proven_partial_modes=frozenset({'par'}))

        assert (context.approve_full_download, context.download_mode, context.approved_download_mode) == (
            False, 'par', 'par')

    @pytest.mark.parametrize('proven', [frozenset(), frozenset({'grp'})], ids=('none', 'other'))
    def test_an_unproven_partial_mode_is_refused_before_any_execution(self, factory, proven):
        with refused() as caught:
            context_for(RAW, {}, SERIAL, download_mode='par', proven_partial_modes=proven)

        assert caught.value.args[0].values == {'mode': 'par'} and factory.executions == []

    def test_partial_modes_are_unproven_by_default(self, factory):
        with refused():
            context_for(RAW, {}, SERIAL, download_mode='par')

    def test_a_first_partial_trial_needs_no_mode_evidence(self, factory):
        context = context_for(RAW, {}, SERIAL, download_mode='par', first_hardware_trial=True)

        assert context.approved_download_mode == 'par' and factory.trials == [(True, 'par')]
        assert factory.evidence == [(True, {'first_hardware_trial': True, 'download_mode': 'par'})]
        assert factory.unchanged == [{'image': 'candidate'}]

    def test_an_execution_without_partial_mode_is_refused(self, factory):
        factory.executor = FullOnly

        with refused():
            context_for(RAW, {}, SERIAL, download_mode='par', first_hardware_trial=True)

        assert Seen.scopes == []

    def test_an_execution_without_partial_mode_runs_a_full_download(self, factory):
        factory.executor = FullOnly

        assert context_for(RAW, {}, SERIAL).approve_full_download is True


class TestContextOfAnArchive:
    def test_a_real_job_of_the_offline_archive(self):
        context = context_for(system7_archive(), {}, SERIAL)

        assert type(context).__name__ == 'RealSystem7Execution'
        assert context.approve_full_download and context.approve_basic_restart

    def test_a_simulation_of_the_offline_archive(self):
        context = context_for(system7_archive(), {}, SERIAL, simulated=True)

        assert type(context).__name__ == 'OfflineSystem7Execution' and context.serial_number == SERIAL


@dataclass
class Reading:
    """A context whose memory regions are a field of the reading."""
    parameters: tuple = ()
    derived: dict | None = None

    def __post_init__(self):
        self.original = {'product_sha256': 'sha', 'source_snapshot': state('old')}
        self.image = {**state('new'), 'source_snapshot': state('old', program='p'), 'address': '1.1.4'}
        if self.derived is not None:
            self.image['derived_parameters'] = self.derived
        self.groups = []
        self.regions = []

    def source(self):
        return 'app', self.original

    def candidate(self):
        return self.image

    def snapshot_regions(self, source, expected):
        self.regions.append((source, expected))
        return source['memory']

    def check_group_objects(self, snapshot, expected):
        self.groups.append((snapshot, expected))


def state(memory, **changes):
    return {'memory': memory, 'tables': {'t': memory}, 'address': '1.1.4', 'program': 'p', **changes}


@pytest.fixture
def decoding(monkeypatch):
    """Decoded parameters of a reading by its memory state."""
    seen = SimpleNamespace(calls=[], fields=[], unwritten=set(), encoded=[], states={})

    def decode_snapshot(app, snapshot, **options):
        seen.calls.append((app, snapshot['memory'], options))
        values, rows = seen.states.get(snapshot['memory'], ({}, []))
        return {'values': dict(values), 'parameters': [dict(row) for row in rows]}

    def encoded(field, value, *, text_encoding=None):
        seen.encoded.append((field['id'], text_encoding))
        return int.from_bytes(value.encode(text_encoding), 'big') if text_encoding else value.strip()

    monkeypatch.setattr(job, 'decode_snapshot', decode_snapshot)
    monkeypatch.setattr(parameter_context, 'contexts', lambda app: [{'fields': seen.fields}])
    monkeypatch.setattr(legacy_image, '_encoded', encoded)
    monkeypatch.setattr(product_parameters, 'unwritten_parameter_ids', lambda app: seen.unwritten)
    return seen


def field(identifier, kind, **more):
    return {'id': identifier, 'info': {'kind': kind}, **more}


class TestCheckSnapshot:
    def test_a_coupler_compares_its_filter_table(self):
        context = SimpleNamespace(check_reading=lambda snapshot, *, desired: (snapshot, desired))

        assert check_snapshot(context, 'reading', desired=True) == ('reading', True)

    def test_the_state_before_the_job(self, decoding):
        context = Reading()

        check_snapshot(context, state('old'), desired=False)

        expected = context.image['source_snapshot']
        assert context.regions == [(state('old'), expected), (expected, expected)]
        assert context.groups == [(state('old'), context.image['source_snapshot'])]
        assert decoding.calls == [('app', 'old', {'address': '1.1.4', 'product_sha256': 'sha',
                                                  'decode_text': True})] * 2

    def test_the_state_after_the_job(self, decoding):
        context = Reading()

        assert check_snapshot(context, state('new'), desired=True) == {'values': {}, 'parameters': []}
        assert context.groups == [(state('new'), context.image)]

    @pytest.mark.parametrize('snapshot', [
        lambda: state('old', address='1.1.5'), lambda: state('old', program='q'),
        lambda: state('other'), lambda: state('old', tables={'t': 'x'}),
    ], ids=('address', 'program', 'memory', 'tables'))
    def test_a_foreign_reading_is_refused(self, decoding, snapshot):
        with refused():
            check_snapshot(Reading(), snapshot(), desired=False)

    @pytest.mark.parametrize('desired', [True, False])
    def test_the_other_state_is_refused(self, decoding, desired):
        with refused():
            check_snapshot(Reading(), state('old' if desired else 'new'), desired=desired)

    def test_the_old_values_must_still_be_there_before_the_job(self, decoding):
        image = Reading()
        image.image['source_snapshot'] = state('base')
        decoding.states = {'base': ({'a': 1}, []), 'old': ({'a': 2}, [])}
        image.snapshot_regions = lambda source, expected: None
        image.image['source_snapshot']['tables'] = {'t': 'old'}

        with refused():
            check_snapshot(image, state('old'), desired=False)

    def test_requested_values_must_read_back(self, decoding):
        decoding.states = {'old': ({'a': '1', 'b': '2'}, []), 'new': ({'a': '1', 'b': '2'}, [])}

        with refused():
            check_snapshot(Reading((('a', '9'),)), state('new'), desired=True)

    def test_unrequested_values_keep_the_value_of_the_reading(self, decoding):
        decoding.states = {'old': ({'a': '1', 'b': '2'}, []), 'new': ({'a': '9', 'b': '3'}, [])}

        with refused():
            check_snapshot(Reading((('a', '9'),)), state('new'), desired=True)

    def test_derived_values_are_expected_from_a_real_execution(self, decoding):
        decoding.states = {'old': ({'a': '1', 'd': '1'}, []), 'new': ({'a': '9', 'd': '5'}, [])}

        assert check_snapshot(Reading((('a', '9'),), {'d': '5'}), state('new'), desired=True)

    def test_an_offline_execution_expects_only_the_requested_values(self, decoding, monkeypatch):
        monkeypatch.setattr(execution_registry, 'offline_executions', lambda: frozenset({Reading}))
        decoding.states = {'old': ({'a': '1', 'b': '2'}, []), 'new': ({'a': '9', 'b': '3'}, [])}

        assert check_snapshot(Reading((('a', '9'),), {'b': '7'}), state('new'), desired=True)

    def test_fields_without_device_memory_are_not_expected(self, decoding):
        decoding.unwritten = {'local'}
        decoding.states = {'new': ({'a': '9'}, [])}

        assert check_snapshot(Reading((('a', '9'), ('local', 'name'))), state('new'), desired=True)

    def test_a_float_compares_by_its_value(self, decoding):
        decoding.fields = [field('f', 'float')]
        decoding.states = {'new': ({'f': '1.50'}, [])}

        assert check_snapshot(Reading((('f', '1.5'),)), state('new'), desired=True)

    def test_a_missing_float_is_refused(self, decoding):
        decoding.fields = [field('f', 'float')]

        with refused():
            check_snapshot(Reading((('f', '1.5'),)), state('new'), desired=True)

    def text(self, decoding, raw, requested='Ab', encoding='latin-1'):
        decoding.fields = [field('x', 'text')]
        decoding.states = {'new': ({'x': 'other'}, [{'id': 'x', 'raw_hex': raw}])}
        context = Reading((('x', requested),))
        context.image['load_context'] = {'text_encoding': encoding}
        return context

    def test_a_text_that_has_the_bytes_of_the_request_is_the_request(self, decoding):
        context = self.text(decoding, b'Ab'.hex())

        decoded = check_snapshot(context, state('new'), desired=True)

        assert decoded['values'] == {'x': 'Ab'} and decoding.encoded == [('x', 'latin-1')]

    @pytest.mark.parametrize('raw,encoding', [('4142', 'latin-1'), (None, 'latin-1'), ('4162', None),
                                              ('4162', '')], ids=('bytes', 'no-bytes', 'no-encoding', 'empty'))
    def test_another_text_is_refused(self, decoding, raw, encoding):
        with refused():
            check_snapshot(self.text(decoding, raw, encoding=encoding), state('new'), desired=True)

    def test_a_text_without_a_row_is_refused(self, decoding):
        context = self.text(decoding, None)
        decoding.states = {'new': ({'x': 'other'}, [])}

        with refused():
            check_snapshot(context, state('new'), desired=True)

    def test_a_text_without_a_load_context_is_refused(self, decoding):
        context = self.text(decoding, '4162')
        del context.image['load_context']

        with refused():
            check_snapshot(context, state('new'), desired=True)

    def test_a_text_before_the_job_is_not_compared_by_bytes(self, decoding):
        decoding.fields = [field('x', 'text')]
        decoding.states = {'base': ({'x': 'Ab'}, []), 'old': ({'x': 'zz'}, [{'id': 'x', 'raw_hex': '4162'}])}
        context = Reading()
        context.image['source_snapshot'] = state('base', tables={'t': 'old'})
        context.image['load_context'] = {'text_encoding': 'latin-1'}
        context.snapshot_regions = lambda source, expected: None

        with refused():
            check_snapshot(context, state('old'), desired=False)


def row(identifier, address=0, size=8, offset=None, segment_name='s', backed=True, **more):
    return {'id': identifier, 'memory_backed': backed, 'address': address, 'size_in_bit': size,
            'bit_offset': offset, 'code_segment': segment_name, **more}


class TestExpectedValues:
    def test_requested_values_win_over_derived_and_baseline_values(self):
        baseline = {'values': {'a': 1, 'b': 2, 'c': 3}, 'parameters': []}

        assert expected_values(baseline, {'a': 10}, {'a': 11, 'b': 12}) == {'a': 10, 'b': 12, 'c': 3}

    def test_values_derived_from_memory_are_not_expected_unless_requested(self):
        rows = [row('d', 1, derivation='x'), row('r', 2, derivation='x')]
        baseline = {'values': {'d': 1, 'r': 2, 'k': 3}, 'parameters': rows}

        assert expected_values(baseline, {'r': 5}, {}) == {'r': 5, 'k': 3}

    def test_a_derivation_without_a_value_is_ignored(self):
        baseline = {'values': {}, 'parameters': [row('d', derivation='x')]}

        assert expected_values(baseline, {}, {}) == {}

    @pytest.mark.parametrize('other,alias', [
        (lambda: row('o', 0), True),
        (lambda: row('o', 1), False),
        (lambda: row('o', 0, 8, 0, segment_name='t'), False),
        (lambda: row('o', 0, 4, 4), True),
        (lambda: row('o', 0, 4, 0, backed=False), False),
        (lambda: row('o', None), False),
        (lambda: row('o', 0, 0), False),
    ], ids=('same-byte', 'next-byte', 'other-segment', 'bits', 'no-memory', 'no-address', 'no-size'))
    def test_a_parameter_that_shares_memory_with_a_request_is_not_expected(self, other, alias):
        rows = [row('a', 0), other()]
        baseline = {'values': {'a': 1, 'o': 2}, 'parameters': rows}

        assert ('o' not in expected_values(baseline, {'a': 5}, {})) is alias

    @pytest.mark.parametrize('target,other,alias', [
        ((0, 4, 4), (0, 4, 0), False), ((0, 4, 0), (0, 4, 4), False),
        ((0, 5, 0), (0, 4, 4), True), ((0, 4, 4), (0, 5, 0), True),
        ((1, 8, 0), (0, 9, 0), True), ((0, 9, 0), (1, 8, 0), True), ((1, 8, 0), (0, 8, 0), False),
    ], ids=('below', 'above', 'overlap-above', 'overlap-below', 'long-other', 'long-target', 'byte-before'))
    def test_only_overlapping_bits_are_aliases(self, target, other, alias):
        rows = [row('a', *target), row('o', *other)]
        baseline = {'values': {'o': 2}, 'parameters': rows}

        assert ('o' not in expected_values(baseline, {'a': 5}, {})) is alias

    def test_an_alias_without_a_value_is_no_error(self):
        baseline = {'values': {}, 'parameters': [row('a'), row('o')]}

        assert expected_values(baseline, {'a': 1}, {}) == {'a': 1}

    def test_derived_values_remove_their_aliases_too(self):
        baseline = {'values': {'o': 2}, 'parameters': [row('d'), row('o')]}

        assert expected_values(baseline, {}, {'d': 7}) == {'d': 7}

    def test_a_requested_parameter_is_never_its_own_alias(self):
        baseline = {'values': {'a': 1, 'b': 2}, 'parameters': [row('a'), row('b')]}

        assert expected_values(baseline, {'a': 3, 'b': 4}, {}) == {'a': 3, 'b': 4}

    def test_a_request_without_memory_has_no_alias(self):
        baseline = {'values': {'o': 2}, 'parameters': [row('a', backed=False), row('o')]}

        assert expected_values(baseline, {'a': 1, 'unknown': 2}, {}) == {'o': 2, 'a': 1, 'unknown': 2}


class TestSameFloat:
    def test_memory_backed_floats_compare_by_their_encoding(self, monkeypatch):
        fields = []
        monkeypatch.setattr(legacy_image, '_encoded', lambda f, value: fields.append(f) or round(float(value)))
        backed = {'memory_backed': True, 'bits': 16}

        assert same_float(backed, '1.1', '1.2') is True and same_float(backed, '1', '2') is False
        assert fields == [backed] * 4

    @pytest.mark.parametrize('spec', [lambda: {}, lambda: {'memory_backed': True}, lambda: {'bits': 16}],
                             ids=('none', 'no-bits', 'not-backed'))
    def test_other_floats_compare_as_numbers(self, monkeypatch, spec):
        monkeypatch.setattr(legacy_image, '_encoded', lambda f, value: 0)

        assert same_float(spec(), '1.50', 1.5) is True and same_float(spec(), '1', '2') is False

    def test_values_that_are_no_numbers_compare_as_they_are(self):
        assert same_float({}, 'x', 'x') is True and same_float({}, 'x', 'y') is False


class Backend:
    """Records every call; `fail` names the call that raises."""

    def __init__(self, *, simulated=False, result=None, fail=None, audit=None, error=None):
        self.simulated, self.calls, self.fail = simulated, [], fail
        self.result = result or {'success': True, 'bytes_verified': 7}
        self.audit, self.error = audit, error or RuntimeError('link lost')

    def call(self, name):
        self.calls.append(name)
        if self.fail == name:
            raise self.error

    async def identity(self, context):
        self.call('identity')
        return {'call': len(self.calls)}

    async def acquire(self, context):
        self.call('acquire')
        return {'snapshot': len(self.calls)}

    async def execute(self, context, journal):
        self.calls.append('execute')
        if self.audit:
            journal(self.audit)
        if self.fail == 'execute':
            raise self.error
        return self.result

    async def diagnose(self, context):
        self.diagnosed = context
        self.call('diagnose')
        return {'diagnosis': True}


AUDIT = {'mutations': [1, 2], 'restart_attempted': True, 'restart_dispatched': True}
KEYS = ('device_id', 'profile_name', 'address', 'serial_number', 'parameters', 'archive_sha256')


def stored_job(folder, *, mode='real', source=None, report=None, archive=RAW):
    """A job folder as the service writes it; `source` changes the approved data, `report` only the report."""
    approved = {'device_id': DEVICE_ID, 'profile_name': NAME, 'address': '1.1.4', 'serial_number': SERIAL,
                'parameters': {'a': '9'}, 'archive_sha256': hashlib.sha256(archive).hexdigest(), 'mode': mode,
                **(source or {})}
    stored = {**{key: approved[key] for key in KEYS if key in approved},
              'approval_digest': hashlib.sha256(json.dumps(approved, sort_keys=True).encode()).hexdigest(),
              'simulated': mode == 'simulation', 'status': 'queued',
              **{key: approved[key] for key in ('download_mode', 'download_options', 'first_hardware_trial')
                 if key in approved}, **(report or {})}
    folder.mkdir(exist_ok=True)
    (folder / 'source.json').write_text(json.dumps(approved))
    (folder / 'report.json').write_text(json.dumps(stored))
    (folder / 'candidate.zip').write_bytes(archive)
    return folder


@pytest.fixture
def world(monkeypatch, tmp_path):
    """The job folder, a recording context and a comparison that fails on request."""
    seen = SimpleNamespace(folder=tmp_path / 'job', contexts=[], checks=[], wrong=set(), published=[], guarded=[])
    seen.context = SimpleNamespace(parameters=(('a', '9'),), difference_baseline=lambda s, *, device_id: None)

    def context_for_job(raw, parameters, serial, **options):
        seen.contexts.append((raw, parameters, serial, options))
        return seen.context

    def check(context, snapshot, *, desired):
        assert context is seen.context
        seen.checks.append((snapshot, desired))
        if desired in seen.wrong:
            raise ValueError('mismatch')
        return {'values': {'a': '9'}}

    monkeypatch.setattr(job, 'context_for', context_for_job)
    monkeypatch.setattr(job, 'check_snapshot', check)

    def open_job(backend=None, *, guard=None, publish=None, mode='real', source=None, report=None):
        stored_job(seen.folder, mode=mode, source=source, report=report)
        backend = backend or Backend(simulated=mode == 'simulation')
        return ProgrammingJob(seen.folder, backend, guard=guard or (lambda: seen.guarded.append(len(backend.calls))),
                              publish=publish or (lambda j: seen.published.append(j.report['status'])))

    seen.open = open_job
    return seen


def stored(folder, name='report.json'):
    return json.loads((folder / name).read_text())


class TestStoredJob:
    def test_the_context_is_rebuilt_from_the_approved_data(self, world):
        opened = world.open()

        assert world.contexts == [(RAW, {'a': '9'}, SERIAL, {
            'simulated': False, 'download_mode': 'full', 'first_hardware_trial': False,
            'proven_partial_modes': frozenset()})]
        assert opened.context is world.context

    def test_the_approved_scope_and_evidence_reach_the_context(self, world):
        approved = {'download_mode': 'par', 'download_options': {'o': 1}, 'first_hardware_trial': True}
        stored_job(world.folder, source=approved)

        ProgrammingJob(world.folder, Backend(), proven_partial_modes=frozenset({'par'}))

        options = world.contexts[0][3]
        assert (options['download_mode'], options['first_hardware_trial'], options['proven_partial_modes']) == (
            'par', True, frozenset({'par'}))

    @pytest.mark.parametrize('report', [
        lambda: {'approval_digest': '0' * 64}, lambda: {'device_id': 'd' * 32}, lambda: {'profile_name': 'x'},
        lambda: {'address': '1.1.5'}, lambda: {'serial_number': 'x'}, lambda: {'parameters': {'a': '8'}},
        lambda: {'archive_sha256': 'x'}, lambda: {'simulated': True},
    ], ids=('digest', 'device', 'profile', 'address', 'serial', 'parameters', 'archive', 'simulated'))
    def test_a_report_that_differs_from_the_approval_is_refused(self, world, report):
        stored_job(world.folder, report=report())

        with refused():
            ProgrammingJob(world.folder, Backend())

        assert world.contexts == []

    @pytest.mark.parametrize('key,approved,reported', [
        ('download_mode', 'par', 'grp'), ('download_mode', None, 'par'), ('download_mode', 'par', None),
        ('download_options', {'o': 1}, {'o': 2}), ('download_options', None, {'o': 2}),
        ('download_options', {'o': 1}, None), ('first_hardware_trial', True, False),
        ('first_hardware_trial', None, True),
    ], ids=('mode', 'mode-added', 'mode-removed', 'options', 'options-added', 'options-removed', 'trial',
            'trial-added'))
    def test_a_changed_scope_is_refused(self, world, key, approved, reported):
        stored_job(world.folder, source={} if approved is None else {key: approved})
        report = stored(world.folder)
        report.pop(key, None)
        if reported is not None:
            report[key] = reported
        (world.folder / 'report.json').write_text(json.dumps(report))

        with refused():
            ProgrammingJob(world.folder, Backend())

        assert world.contexts == []

    def test_the_report_may_state_the_defaults(self, world):
        world.open(report={'download_mode': 'full', 'download_options': {}, 'first_hardware_trial': False})

        assert len(world.contexts) == 1

    def test_an_unknown_device_identifier_is_refused(self, world):
        with refused():
            world.open(source={'device_id': '1.1.4'})

    @pytest.mark.parametrize('gate', [{'archive_sha256': 'x'}, {}], ids=('other', 'none'))
    def test_the_gate_of_a_trial_must_belong_to_the_archive(self, world, gate):
        with refused():
            world.open(source={'first_hardware_trial': True, 'release_gate': gate})

    @pytest.mark.parametrize('source', [
        lambda: {'release_gate': {'archive_sha256': 'x'}},
        lambda: {'first_hardware_trial': True, 'release_gate': 'text'},
        lambda: {'first_hardware_trial': True,
                 'release_gate': {'archive_sha256': hashlib.sha256(RAW).hexdigest()}},
    ], ids=('no-trial', 'no-gate', 'own-archive'))
    def test_other_gates_are_accepted(self, world, source):
        world.open(source=source())

        assert len(world.contexts) == 1

    def test_a_changed_archive_is_refused(self, world):
        stored_job(world.folder)
        (world.folder / 'candidate.zip').write_bytes(b'changed')

        with refused():
            ProgrammingJob(world.folder, Backend())

        assert world.contexts == []

    @pytest.mark.parametrize('mode,simulated', [('real', True), ('simulation', False)])
    def test_the_counterpart_must_match_the_kind_of_the_job(self, world, mode, simulated):
        backend = Backend(simulated=simulated)

        with refused():
            world.open(backend, mode=mode)

        assert backend.calls == []

    def test_saving_adds_the_time(self, world):
        opened = world.open()

        opened.save(status='x')

        report = stored(world.folder)
        assert report['status'] == 'x' and datetime.fromisoformat(report['updated_at']).utcoffset() == timedelta(0)


class TestJournal:
    def test_a_conflict_blocks_before_the_intent_is_saved(self, world):
        def guard():
            raise RuntimeError('conflict')

        opened = world.open(guard=guard)

        with pytest.raises(RuntimeError):
            opened.journal(AUDIT)

        assert not (world.folder / 'adapter-journal.json').exists() and 'write_attempted' not in stored(world.folder)

    def test_the_intent_is_durable(self, world):
        world.open().journal(AUDIT)

        report = stored(world.folder)
        assert stored(world.folder, 'adapter-journal.json') == AUDIT
        assert (report['write_attempted'], report['restart_attempted'], report['restart_dispatched'],
                report['mutation_intent_count']) == (True, True, True, 2)

    @pytest.mark.parametrize('mutations,restart,attempted', [([1], False, True), ([], True, True),
                                                             ([], False, False)],
                             ids=('write', 'restart', 'nothing'))
    def test_a_write_or_a_restart_is_an_attempt(self, world, mutations, restart, attempted):
        world.open().journal({'mutations': mutations, 'restart_attempted': restart})

        report = stored(world.folder)
        assert report['write_attempted'] is attempted and report['restart_dispatched'] is False


def run(opened):
    return asyncio.run(opened.run())


class TestRun:
    def test_a_real_job_is_read_written_read_again_and_published(self, world):
        backend = Backend(audit=AUDIT)
        opened = world.open(backend)

        report = run(opened)

        assert backend.calls == ['identity', 'acquire', 'identity', 'execute', 'identity', 'acquire', 'identity']
        assert world.checks == [({'snapshot': 2}, False), ({'snapshot': 6}, True)]
        assert world.published == ['device_verified']
        assert world.guarded == [0, 3, 4]
        assert report == stored(world.folder) and report['status'] == 'completed'
        assert (report['success'], report['local_published'], report['verified'], report['written'],
                report['hardware_verified'], report['state_uncertain'], report['bytes_verified'],
                report['actual_values']) == (True, True, True, True, True, False, 7, {'a': '9'})
        assert report['identity_before_capture'] == {'call': 5} and report['identity_after_capture'] == {'call': 7}
        assert stored(world.folder, 'before.json') == {'snapshot': 2}
        assert stored(world.folder, 'after.json') == {'snapshot': 6}
        assert stored(world.folder, 'workflow.json') == backend.result
        reading = stored(world.folder, 'verified-reading.json')
        assert reading == {'format': 'knxplain-device-reading', 'version': 2, 'device_id': DEVICE_ID,
                           'profile_name': NAME, 'snapshot': {'snapshot': 6}}

    def test_the_status_follows_the_phases(self, world):
        statuses = []

        class Watching(Backend):
            async def identity(self, context):
                statuses.append(stored(world.folder)['status'])
                return await super().identity(context)

            async def execute(self, context, journal):
                statuses.append(stored(world.folder)['status'])
                return await super().execute(context, journal)

        run(world.open(Watching()))

        assert statuses == ['reading_before', 'reading_before', 'programming', 'reading_after', 'reading_after']

    def test_the_returned_report_is_a_copy(self, world):
        opened = world.open()

        report = run(opened)
        report['actual_values']['a'] = 'changed'

        assert opened.report['actual_values'] == {'a': '9'}

    def test_a_job_runs_only_once(self, world):
        backend = Backend()

        with refused():
            run(world.open(backend, report={'status': 'completed'}))

        assert backend.calls == []

    def test_a_conflict_at_the_start_reads_nothing(self, world):
        backend = Backend()

        def guard():
            raise RuntimeError('busy')

        report = run(world.open(backend, guard=guard))

        assert backend.calls == ['diagnose'] and report['status'] == 'failed_before_write'

    def test_a_conflict_after_the_first_reading_writes_nothing(self, world):
        backend = Backend()
        guards = iter([None, RuntimeError('busy')])

        def guard():
            error = next(guards)
            if error:
                raise error

        report = run(world.open(backend, guard=guard))

        assert 'execute' not in backend.calls and report['status'] == 'failed_before_write'

    def test_a_changed_device_is_not_written(self, world):
        world.wrong = {False}
        backend = Backend()

        report = run(world.open(backend))

        assert 'execute' not in backend.calls and report['status'] == 'failed_before_write'
        assert report['error'] == 'ValueError: mismatch' and world.published == []

    @pytest.mark.parametrize('audit,status,uncertain', [
        (None, 'failed_before_write', False), (AUDIT, 'delivery_unknown', True)], ids=('nothing', 'written'))
    def test_a_failed_execution_is_never_repeated(self, world, audit, status, uncertain):
        backend = Backend(result={'success': False, 'error': 'refused by device'}, audit=audit)

        report = run(world.open(backend))

        assert backend.calls.count('execute') == 1 and backend.calls[-1] == 'diagnose'
        assert backend.diagnosed is world.context
        assert (report['status'], report['state_uncertain'], report['success'], report['automatic_write_retry']) == (
            status, uncertain, False, False)
        assert report['error'] == 'ValueError: refused by device' and world.published == []
        assert stored(world.folder, 'diagnosis.json') == {'diagnosis': True}
        assert stored(world.folder, 'workflow.json') == backend.result

    def test_a_wrong_reading_after_the_write_is_uncertain(self, world):
        world.wrong = {True}

        report = run(world.open(Backend(audit=AUDIT)))

        assert report['status'] == 'delivery_unknown' and world.published == []
        assert not (world.folder / 'verified-reading.json').exists()

    def test_a_failed_publication_stays_pending_without_a_new_diagnosis(self, world):
        backend = Backend(audit=AUDIT)

        def publish(opened):
            raise OSError('disk full')

        report = run(world.open(backend, publish=publish))

        assert (report['status'], report['state_uncertain'], report['success']) == ('local_pending', False, False)
        assert report['verified'] is True and 'diagnose' not in backend.calls

    def test_a_failed_diagnosis_is_recorded_and_keeps_the_first_error(self, world):
        class NoDiagnosis(Backend):
            async def diagnose(self, context):
                raise KeyError('pid')

        report = run(world.open(NoDiagnosis(result={'success': False})))

        assert report['diagnostic_error'] == "KeyError: 'pid'" and report['error'] == 'ValueError: None'
        assert not (world.folder / 'diagnosis.json').exists()

    @pytest.mark.parametrize('audit,status,uncertain', [
        (None, 'failed_before_write', False), (AUDIT, 'delivery_unknown', True)], ids=('nothing', 'written'))
    def test_a_cancelled_job_keeps_the_last_intent(self, world, audit, status, uncertain):
        backend = Backend(fail='execute', audit=audit, error=asyncio.CancelledError())
        opened = world.open(backend)

        with pytest.raises(asyncio.CancelledError):
            run(opened)

        report = stored(world.folder)
        assert (report['status'], report['state_uncertain']) == (status, uncertain)
        assert translated(opened.report['error']) and 'diagnose' not in backend.calls


class TestSimulatedRun:
    def test_a_simulation_publishes_nothing(self, world):
        report = run(world.open(mode='simulation'))

        assert world.published == [] and report['status'] == 'simulation_completed'
        assert (report['success'], report['local_published'], report['written'], report['hardware_verified']) == (
            True, False, False, False)
        assert 'difference_baseline' not in report and 'difference_baseline_error' not in report

    def test_a_difference_baseline_is_stored_in_the_job(self, world, monkeypatch):
        seen, saved = [], []
        world.context.difference_baseline = lambda s, *, device_id: seen.append((s, device_id)) or {'sha256': 'h'}
        monkeypatch.setattr(differential, 'save_state',
                            lambda folder, state: saved.append(state) or seen.append(folder) or folder / 'state.json')

        report = run(world.open(mode='simulation'))

        assert saved == [{'sha256': 'h'}]
        assert seen == [({'snapshot': 6}, DEVICE_ID), world.folder / 'difference-baselines']
        assert report['difference_baseline'] == {'sha256': 'h', 'path': 'difference-baselines/state.json',
                                                 'simulation_only': True, 'hardware_evidence': False}

    @pytest.mark.parametrize('error', [ValueError, OSError])
    def test_a_baseline_error_does_not_fail_the_simulation(self, world, error):
        def fail(snapshot, *, device_id):
            raise error('no baseline')

        world.context.difference_baseline = fail

        report = run(world.open(mode='simulation'))

        assert report['difference_baseline_error'] == 'no baseline' and report['status'] == 'simulation_completed'

    def test_a_field_without_a_value_is_reported_as_none(self, world):
        world.context.parameters = (('a', '9'), ('local', 'x'))

        assert run(world.open(mode='simulation'))['actual_values'] == {'a': '9', 'local': None}


def recover(opened):
    return asyncio.run(opened.recover())


def verified_job(world, backend, **options):
    opened = world.open(backend, report={'status': 'local_pending', 'verified': True, 'write_attempted': True},
                        **options)
    (world.folder / 'verified-reading.json').write_text(json.dumps({'snapshot': {'kept': 1}}))
    return opened


class TestRecover:
    """Recovery reads, compares and publishes. It never executes."""

    def unknown(self, world, backend, **report):
        return world.open(backend, report={'status': 'delivery_unknown', 'write_attempted': True, **report})

    def test_a_simulation_confirms_no_device_state(self, world, monkeypatch):
        backend, failures = Backend(simulated=True), []
        opened = world.open(backend, mode='simulation')
        failure = opened.failure

        async def record(error):
            failures.append(error)
            await failure(error)

        monkeypatch.setattr(opened, 'failure', record)

        report = recover(opened)

        assert translated(failures[0].args[0])

        assert backend.calls == ['diagnose'] and report['status'] == 'failed_before_write'
        assert report['success'] is False and world.published == [] and world.checks == []

    def test_a_verified_job_publishes_the_stored_reading_without_the_bus(self, world):
        backend = Backend()

        report = recover(verified_job(world, backend))

        assert backend.calls == [] and world.checks == [({'kept': 1}, True)]
        assert world.published == ['local_pending']
        assert (report['status'], report['success'], report['local_published']) == ('completed', True, True)

    def test_a_verified_reading_that_does_not_match_is_not_published(self, world):
        world.wrong = {True}
        backend = Backend()

        report = recover(verified_job(world, backend))

        assert world.published == [] and backend.calls == [] and report['status'] == 'local_pending'

    def test_a_job_without_a_write_attempt_is_closed_without_the_bus(self, world):
        backend = Backend()

        report = recover(world.open(backend, report={'status': 'interrupted'}))

        assert backend.calls == [] and world.published == []
        assert (report['status'], report['state_uncertain']) == ('failed_before_write', False)

    def test_the_original_state_is_confirmed(self, world):
        world.wrong = {True}
        backend = Backend()

        report = recover(self.unknown(world, backend))

        assert backend.calls == ['identity', 'acquire', 'identity']
        assert world.checks == [({'snapshot': 2}, True), ({'snapshot': 2}, False)]
        assert (report['status'], report['state_uncertain'], report['target_applied'], report['success'],
                report['written']) == ('original_confirmed', False, False, False, False)
        assert stored(world.folder, 'resolution.json') == {'snapshot': 2} and world.published == []

    def test_a_state_that_is_neither_stays_unknown(self, world):
        world.wrong = {True, False}
        backend = Backend()

        report = recover(self.unknown(world, backend))

        assert 'execute' not in backend.calls and backend.calls[-1] == 'diagnose'
        assert (report['status'], report['state_uncertain']) == ('delivery_unknown', True)

    def test_a_target_state_without_restart_waits_for_completion(self, world):
        backend = Backend()

        report = recover(self.unknown(world, backend))

        assert backend.calls == ['identity', 'acquire', 'identity'] and world.published == []
        assert (report['status'], report['content_verified'], report['target_applied'],
                report['completion_restart_required'], report['state_uncertain'], report['success']) == (
            'completion_pending', True, True, True, False, False)

    def test_a_target_state_after_the_restart_is_published(self, world):
        backend = Backend()

        report = recover(self.unknown(world, backend, restart_dispatched=True))

        assert backend.calls == ['identity', 'acquire', 'identity']
        assert world.published == ['device_verified'] and report['status'] == 'completed'
        assert report['verified'] is True and report['success'] is True

    def test_the_status_while_reading_is_resolving(self, world):
        statuses = []

        class Watching(Backend):
            async def acquire(self, context):
                statuses.append(stored(world.folder)['status'])
                return await super().acquire(context)

        recover(self.unknown(world, Watching()))

        assert statuses == ['resolving']

    def test_the_earlier_error_is_kept_aside(self, world):
        report = recover(self.unknown(world, Backend(), error='TimeoutError: lost'))

        assert report['previous_error'] == 'TimeoutError: lost' and report['error'] is None

    def test_a_job_without_an_error_gets_no_previous_error(self, world):
        assert 'previous_error' not in recover(self.unknown(world, Backend()))

    def test_a_failed_reading_is_reported_and_nothing_is_written(self, world):
        backend = Backend(fail='acquire')

        report = recover(self.unknown(world, backend))

        assert backend.calls == ['identity', 'acquire', 'diagnose']
        assert report['status'] == 'delivery_unknown' and report['error'] == 'RuntimeError: link lost'

    def test_a_cancelled_recovery_stays_uncertain(self, world):
        backend = Backend(fail='acquire', error=asyncio.CancelledError())
        opened = self.unknown(world, backend)

        with pytest.raises(asyncio.CancelledError):
            recover(opened)

        report = stored(world.folder)
        assert (report['status'], report['state_uncertain']) == ('delivery_unknown', True)
        assert 'execute' not in backend.calls

    def test_the_returned_report_is_a_copy(self, world):
        opened = world.open(report={'status': 'interrupted', 'list': [1]})

        recover(opened)['list'].append(2)

        assert opened.report['list'] == [1]


class TestLocalJob:
    """One whole job against the local model of a System 7 device."""

    def test_the_virtual_device_is_programmed_and_published(self, tmp_path):
        from programming.virtual_tunnel import VirtualProgrammingBackend
        raw = task_archive()
        folder = stored_job(tmp_path / 'job', source={'parameters': {}}, archive=raw)
        backend = VirtualProgrammingBackend(context_for(raw, {}, SERIAL))
        backend.simulated = False
        published = []

        report = asyncio.run(ProgrammingJob(folder, backend, publish=published.append).run())

        assert report['status'] == 'completed' and len(published) == 1 and report['mutation_intent_count'] > 0
