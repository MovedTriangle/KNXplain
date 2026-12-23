"""Programming: preview, approval, job start, batch, recovery and publication on local models only."""
import asyncio
import contextlib
import copy
import hashlib
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from configuration.conftest import refused, translated
from knxplain import i18n
from knxplain.configuration import decoding
from knxplain.devices import facts
from knxplain.devices.masks import registry
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.i18n import language, using_language
from knxplain.programming import service as sv
from knxplain.programming.offline import OfflineProgrammingBackend
from knxplain.storage import locks
from programming.service_data import ADDRESSES, DEVICE, MODEL_ENDPOINT, OTHER, SERIAL, World

JOB, BATCH = 'c' * 32, 'd' * 32


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', tmp_path / 'bus.lock')
    facts._CACHE.clear()
    registry._cache.clear()
    decoding._CACHE.clear()
    # Speed only: comparing the master data of the product with the mask files fills a report field, not a guard,
    # and the profile of one mask is the same for every call of a test (a job asks for it about ninety times).
    monkeypatch.setattr('knxplain.devices.masks.catalog._deviations', lambda *args: ())
    resolve, profiles = MaskCatalog.resolve, {}

    def cached(self, mask, *, management_descriptor=None):
        key = mask, management_descriptor
        if key not in profiles:
            profiles[key] = resolve(self, mask, management_descriptor=management_descriptor)
        return profiles[key]

    monkeypatch.setattr(MaskCatalog, 'resolve', cached)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / 'world')


@pytest.fixture
def pair(tmp_path):
    return World(tmp_path / 'pair', (DEVICE, OTHER))


def change(world, index=0, value='20'):
    return {world.parameter(index): value}


def nothing_happened(world):
    """No job folder, no task and no execution on the bus."""
    assert world.job_folders() == [] and not world.service.tasks and world.bus.executions == 0


class TestNothingToWriteText:
    ROWS = [{'id': 'local', 'local': True, 'text': 'Label'},
            {'id': 'beta', 'written': False, 'text': 'Beta'},
            {'id': 'alpha', 'written': False, 'text': ''},
            {'id': 'memory', 'written': True, 'text': 'Memory'}]

    @pytest.fixture
    def text(self, monkeypatch):
        monkeypatch.setattr('knxplain.products.parameters.describe_parameters', lambda app: self.ROWS)
        return lambda parameters: sv.nothing_to_write_text(None, parameters)

    def test_each_kind_of_empty_job_has_its_own_translated_reason(self, text):
        reasons = [text({'local': '1'}), text({'beta': '1'}), text({'memory': '1'})]
        assert all(translated(r) for r in reasons) and len({r.source for r in reasons}) == 3

    def test_fields_without_device_memory_are_named_sorted_with_the_id_as_fallback(self, text):
        assert 'Beta, alpha' in text({'beta': '1', 'alpha': '2'})

    @pytest.mark.parametrize('parameters', [(), ('local', 'memory'), ('beta', 'memory'), ('unknown',)],
                             ids=['none', 'local-and-memory', 'unwritten-and-memory', 'unknown'])
    def test_anything_else_means_the_value_is_already_there(self, text, parameters):
        expected = text({'memory': '1'}).source
        assert text(dict.fromkeys(parameters, '1')).source == expected


class TestSmallTexts:
    @pytest.mark.parametrize('name', ['finish_job_first_text', 'confirmation_missing_text',
                                      'tunnel_changed_since_preview_text'])
    def test_refusal_texts_are_translated(self, name):
        with using_language('de'):
            assert translated(getattr(sv, name)())

    def test_scope_names_the_models_without_the_coupler_and_the_proven_masks(self, monkeypatch):
        monkeypatch.setattr('knxplain.programming.execution_policy.HARDWARE_PROVEN_MASKS', {0x07B0, 0x0012})
        text = sv.scope_text()
        assert 'BimM112, SystemB, Bcu2, Bcu1, PropertyBased ' in text and '0x0012, 0x07B0' in text
        assert 'Router' not in text

    def test_digest_ignores_the_key_order(self):
        assert sv.digest({'a': 1, 'b': 2}) == sv.digest({'b': 2, 'a': 1})
        assert sv.digest({'a': 1}) == hashlib.sha256(b'{"a": 1}').hexdigest()


def image(**source):
    base = {'segments': [{'address': 256, 'size': 2, 'data_hex': '0102'}],
            'table_segments': [{'address': 512, 'size': 1, 'data_hex': '03'}],
            'tables': {'links': []}, 'group_object_table': {'data_hex': '04'}}
    return {**copy.deepcopy(base), 'source_snapshot': {**copy.deepcopy(base), **source}}


class TestNothingToWrite:
    def test_equal_content_is_nothing_to_write(self):
        assert sv.nothing_to_write(image()) is True

    def test_absent_and_empty_parts_are_equal(self):
        source = {'segments': []}
        assert sv.nothing_to_write({'segments': [], 'source_snapshot': source}) is True
        assert sv.nothing_to_write({'segments': None, 'table_segments': None, 'group_object_table': None,
                                    'source_snapshot': {**source, 'group_object_table': {}}}) is True

    @pytest.mark.parametrize('key, value', [
        ('segments', ({'address': 257, 'size': 2, 'data_hex': '0102'},)),
        ('segments', ({'address': 256, 'size': 3, 'data_hex': '0102'},)),
        ('segments', ({'address': 256, 'size': 2, 'data_hex': '0103'},)),
        ('table_segments', ({'address': 512, 'size': 1, 'data_hex': '05'},)),
        ('tables', 'other'),
        ('group_object_table', 'other'),
    ], ids=['address', 'size', 'data', 'table-segment', 'tables', 'object-table'])
    def test_any_difference_is_something_to_write(self, key, value):
        replaced = list(value) if type(value) is tuple else {'data_hex': 'ff'}
        assert sv.nothing_to_write(image(**{key: replaced})) is False

    def test_only_address_size_and_bytes_of_a_segment_count(self):
        segments = [{'address': 256, 'size': 2, 'data_hex': '0102', 'id': 'other'}]
        assert sv.nothing_to_write(image(segments=segments)) is True


def operation(name, obj=None, prop=None, data=None, prepared=None):
    op = {'operation': name, 'attributes': {}}
    if obj is not None:
        op['attributes'] = {'ObjIdx': obj, 'PropId': prop, 'LsmIdx': obj}
    if data is not None:
        op['inline_data_hex'] = data
    if prepared:
        op['prepared_attributes'] = prepared
    return op


def plan(*operations):
    return {'bound_load_plan': {'operations': list(operations)}}


CONTRACT = {'types': {2: 4, 1: 4, 3: 3}}


def loaded(obj):
    return {'operation': 'LdCtrlLoadCompleted', 'attributes': {'LsmIdx': str(obj)}}


class TestStateNotes:
    def test_one_note_per_reloaded_ap2_in_object_order(self):
        notes = sv.state_notes(plan(loaded(2), loaded(1), loaded(3)), CONTRACT)
        assert len(notes) == 2 and all(translated(n) for n in notes)
        assert '(object 1)' in notes[0] and '(object 2)' in notes[1]

    def test_an_ap2_that_is_not_loaded_again_has_no_note(self):
        unloaded = {'operation': 'LdCtrlUnload', 'attributes': {'LsmIdx': '1'}}
        assert sv.state_notes(plan(unloaded, loaded(3)), CONTRACT) == []

    def test_the_note_names_the_last_program_identity_the_plan_writes(self):
        writes = [operation('LdCtrlWriteProp', '1', '13', 'aaaa'), operation('LdCtrlWriteProp', '1', '13', 'bbcc')]
        [note] = sv.state_notes(plan(*writes, loaded(1)), CONTRACT)
        assert 'bbcc' in note and 'aaaa' not in note

    def test_prepared_attributes_name_the_target(self):
        write = operation('LdCtrlWriteProp', '9', '9', 'abcd', {'ObjIdx': '1', 'PropId': '13'})
        [note] = sv.state_notes(plan(write, loaded(1)), CONTRACT)
        assert 'abcd' in note

    @pytest.mark.parametrize('write', [
        ('LdCtrlCompareProp', '1', '13', 'abcd'), ('LdCtrlWriteProp', '2', '13', 'abcd'),
        ('LdCtrlWriteProp', '1', '12', 'abcd'), ('LdCtrlWriteProp', '1', '13', '0000'),
    ], ids=['compare', 'other-object', 'other-property', 'zeroes'])
    def test_without_a_program_write_the_identity_is_empty(self, write):
        [note] = sv.state_notes(plan(operation(*write), loaded(1)), CONTRACT)
        [empty] = sv.state_notes(plan(loaded(1)), CONTRACT)
        assert note == empty and 'abcd' not in note


class TestTexts:
    def test_every_sentence_of_the_scope_is_translated(self, monkeypatch):
        parts, real_t = [], sv.t

        def spy(*args, **values):
            parts.append(real_t(*args, **values))
            return parts[-1]

        monkeypatch.setattr(sv, 't', spy)
        with using_language('de'):
            text = sv.scope_text()
        assert len(parts) == 5 and all(translated(part) for part in parts)
        assert text == ' '.join(parts)

    @pytest.mark.parametrize('data', [None, 'bbcc'], ids=['empty', 'written'])
    def test_the_program_identity_of_a_note_is_translated(self, data):
        operations = [operation('LdCtrlWriteProp', '1', '13', data)] if data else []
        with using_language('de'):
            [note] = sv.state_notes(plan(*operations, loaded(1)), CONTRACT)
        assert translated(note.values['program'])


class TestConstruction:
    def test_without_a_project_folder_there_are_no_jobs(self, world):
        service = sv.Programming(SimpleNamespace(store=None), world.configuration, world.draft_path,
                                 lambda: None, None, None)
        assert service.root is None and service.jobs() == [] and service.pending() == []
        assert service.draft is None and service.busy is False and service.batch_running is False
        with refused():
            service.folder(JOB)
        with refused():
            service.batch_folder()
        with refused():
            service.paths(DEVICE)

    def test_the_real_mode_is_offered_with_a_connection_or_a_configured_gateway(self, world):
        assert world.service.bus_available() is True
        world.connected = False
        assert world.service.bus_available() is False
        assert world.new_service(bus_available=lambda: True).bus_available() is True

    def test_the_clock_is_timezone_aware(self, world):
        assert world.service.clock().utcoffset() == timedelta(0)


class TestObservedPath:
    BUS = SimpleNamespace(connection_epoch=7)

    def test_an_observed_path_is_a_copy(self, world):
        path = {'local_interface': {'connection_epoch': '7'}}
        world.service.observe_path(DEVICE, path)
        path['local_interface']['connection_epoch'] = '8'
        assert world.service.observed_paths == {DEVICE: {'local_interface': {'connection_epoch': '7'}}}

    def test_a_path_of_the_current_connection_counts(self):
        path = {'local_interface': {'connection_epoch': '7'}}
        assert sv.Programming._path_of_current_connection(path, self.BUS) is path

    @pytest.mark.parametrize('path, epoch', [
        (None, 7), ((), 7), (('local_interface', None), 7), (('local_interface', ()), 7),
        (('local_interface', (('connection_epoch', '6'),)), 7),
        (('local_interface', (('connection_epoch', 7),)), 7),
        (('local_interface', (('connection_epoch', 'None'),)), None),
        (('local_interface', (('connection_epoch', None),)), 'None'),
    ], ids=['none', 'empty', 'no-interface', 'bad-interface', 'older', 'not-text', 'bus-without', 'path-without'])
    def test_any_other_path_is_ignored(self, path, epoch):
        if path:
            key, value = path
            path = {key: dict(value) if value is not None else None}
        assert sv.Programming._path_of_current_connection(path, SimpleNamespace(connection_epoch=epoch)) is None


class TestTrialGate:
    @pytest.fixture
    def gate(self, world, monkeypatch):
        calls = SimpleNamespace(blockers=['USER_WRITE_APPROVAL'])
        calls.now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        world.service.clock = lambda: calls.now

        def from_project(*args, **kwargs):
            calls.evidence = (args, kwargs)
            return 'evidence'

        def inspect(raw, evidence, now, *, first_hardware_trial):
            calls.inspected = (raw, evidence, now, first_hardware_trial)
            return {'blockers': [{'code': code} for code in calls.blockers], 'trial_evidence': ['t'],
                    'waived_for_first_hardware_trial': ['w'], 'archive_sha256': 'sha'}

        monkeypatch.setattr(sv, 'GateEvidence', SimpleNamespace(from_project=from_project))
        monkeypatch.setattr(sv, 'inspect_release_evidence', inspect)
        monkeypatch.setattr(sv, 'recent_history_snapshots',
                            lambda configuration, address, now: ('history', configuration, address, now))
        world.service.observe_path(DEVICE, {'local_interface': {'connection_epoch': '7'}})
        return calls

    def test_the_gate_is_asked_with_the_evidence_of_this_device_and_connection(self, world, gate):
        result = world.service.trial_gate(DEVICE, b'raw', world.bus)
        args, kwargs = gate.evidence
        assert args == (world.store.data, DEVICE, ('history', world.configuration, DEVICE, gate.now))
        assert kwargs == {'jobs_folder': world.service.root, 'gateway': MODEL_ENDPOINT,
                          'path': {'local_interface': {'connection_epoch': '7'}}}
        assert kwargs['gateway'] is not world.bus.gateway_endpoint
        assert gate.inspected == (b'raw', 'evidence', gate.now, True)
        assert result == {'blockers': ['USER_WRITE_APPROVAL'], 'waived_for_first_hardware_trial': ['w'],
                          'trial_evidence': ['t'], 'archive_sha256': 'sha'}

    def test_the_gate_gets_its_own_deep_copy_of_the_gateway(self, world, gate):
        world.bus.gateway_endpoint['nested'] = []
        world.service.trial_gate(DEVICE, b'raw', world.bus)
        assert gate.evidence[1]['gateway']['nested'] is not world.bus.gateway_endpoint['nested']

    def test_any_other_open_block_refuses_the_trial_and_is_named_sorted(self, world, gate):
        gate.blockers = ['USER_WRITE_APPROVAL', 'REAL_TRANSPORT', 'ACTIVE_PATH']
        with refused() as caught:
            world.service.trial_gate(DEVICE, b'raw', world.bus)
        assert 'ACTIVE_PATH, REAL_TRANSPORT.' in str(caught.value)


class TestPartialEvidence:
    @pytest.fixture
    def proven(self, world, monkeypatch):
        asked = []

        def lookup(address, raw):
            asked.append((address, raw))
            return frozenset({'par'})

        monkeypatch.setattr(world.service, 'proven_partial_modes', lookup)
        return asked

    def evidence(self, world, mode='grp', **options):
        flags = {'simulated': False, 'first_hardware_trial': False, **options}
        return world.service.partial_evidence(DEVICE, b'raw', download_mode=mode, **flags)

    @pytest.mark.parametrize('options', [
        (('simulated', True),), (('mode', 'full'),), (('mode', 'full'), ('first_hardware_trial', True)),
        (('simulated', True), ('first_hardware_trial', True), ('mode', 'par'))],
        ids=['simulation', 'full', 'full-trial', 'simulated-trial'])
    def test_a_simulation_or_a_full_job_needs_no_evidence(self, world, proven, options):
        assert self.evidence(world, **dict(options)) == frozenset() and proven == []

    def test_a_real_partial_job_gets_the_proven_modes_of_the_device(self, world, proven):
        assert self.evidence(world) == {'par'} and proven == [(DEVICE, b'raw')]

    def test_a_first_trial_of_an_unproven_mode_needs_none(self, world, proven):
        assert self.evidence(world, first_hardware_trial=True) == frozenset()
        assert proven == [(DEVICE, b'raw')]

    def test_a_first_trial_of_a_proven_mode_is_refused(self, world, proven):
        with refused() as caught:
            self.evidence(world, 'par', first_hardware_trial=True)
        assert 'par' in str(caught.value)

    def test_a_recovery_admits_the_mode_of_the_job_without_a_lookup(self, world, proven):
        assert self.evidence(world, recovery=True) == {'grp'} and proven == []

    def test_proven_modes_come_from_the_job_reports_of_this_device(self, world, monkeypatch):
        seen = []

        def from_project(*args, **kwargs):
            seen.append((args, kwargs))
            return 'evidence'

        monkeypatch.setattr(sv, 'GateEvidence', SimpleNamespace(from_project=from_project))
        monkeypatch.setattr(sv, 'archive_input', lambda raw: (raw + b'-input', None))
        monkeypatch.setattr(sv, 'proven_partial_modes', lambda evidence, value: (evidence, value))
        assert world.service.proven_partial_modes(DEVICE, b'raw') == ('evidence', b'raw-input')
        assert seen == [((world.store.data, DEVICE), {'jobs_folder': world.service.root})]


class TestJobReports:
    @pytest.mark.parametrize('job_id', ['', 'a' * 31, 'a' * 33, 'g' * 32, 'A' * 32, 'X' * 32, '../' + 'a' * 29])
    def test_an_invalid_job_id_is_refused(self, world, job_id):
        with refused():
            world.service.folder(job_id)

    def test_a_job_folder_lies_below_the_project(self, world):
        job_id = '0123456789abcdef' * 2
        assert world.service.folder(job_id) == world.root / 'programming-jobs' / job_id

    @pytest.mark.parametrize('status', ['queued', 'reading_before', 'programming', 'reading_after', 'resolving'])
    def test_a_running_status_without_a_running_job_means_interrupted(self, world, status):
        world.write_job(JOB, status=status)
        assert world.service.report(JOB)['status'] == 'interrupted'
        world.service.active_job = JOB
        assert world.service.report(JOB)['status'] == status

    @pytest.mark.parametrize('status, expected', [
        ('completed', 'resolving'), ('delivery_unknown', 'resolving'), ('queued', 'queued'),
        ('reading_before', 'reading_before'), ('programming', 'programming'), ('reading_after', 'reading_after')])
    def test_a_started_recovery_counts_as_running(self, world, status, expected):
        world.write_job(JOB, status=status)
        world.service.active_job, world.service.active_recovery = JOB, True
        assert world.service.report(JOB)['status'] == expected

    def test_a_finished_status_of_an_inactive_job_stays(self, world):
        world.write_job(JOB, status='completed')
        world.service.active_job, world.service.active_recovery = BATCH, True
        assert world.service.report(JOB)['status'] == 'completed'

    def test_an_active_job_that_never_recovered_shows_its_stored_status(self, world):
        world.write_job(JOB, status='completed')
        world.service.active_job = JOB
        assert world.service.report(JOB)['status'] == 'completed'

    @pytest.mark.parametrize('audit', ['mutations', 'restart_attempted'])
    def test_the_adapter_journal_proves_a_write_over_a_stale_report(self, world, audit):
        folder = world.write_job(JOB, status='failed_before_write', write_attempted=False, state_uncertain=False)
        (folder / 'adapter-journal.json').write_text(json.dumps({audit: [1] if audit == 'mutations' else True}))
        report = world.service.report(JOB)
        assert (report['status'], report['write_attempted'], report['state_uncertain']) == (
            'delivery_unknown', True, True)

    def test_a_journal_without_a_write_changes_nothing(self, world):
        folder = world.write_job(JOB, status='failed_before_write')
        (folder / 'adapter-journal.json').write_text(json.dumps({'mutations': [], 'restart_attempted': False}))
        report = world.service.report(JOB)
        assert report['status'] == 'failed_before_write' and 'write_attempted' not in report

    def test_a_written_job_keeps_another_status(self, world):
        folder = world.write_job(JOB, status='completed')
        (folder / 'adapter-journal.json').write_text(json.dumps({'restart_attempted': True}))
        report = world.service.report(JOB)
        assert report['status'] == 'completed' and report['write_attempted'] is True
        assert 'state_uncertain' not in report

    def test_the_diagnosis_is_attached(self, world):
        folder = world.write_job(JOB)
        assert 'diagnosis' not in world.service.report(JOB)
        (folder / 'diagnosis.json').write_text('{"read_only": true}')
        assert world.service.report(JOB)['diagnosis'] == {'read_only': True}

    def test_pending_jobs_are_real_and_unfinished(self, world):
        statuses = ['completed', 'simulation_completed', 'failed_before_write', 'original_confirmed',
                    'delivery_unknown', 'local_pending', 'completion_pending']
        for index, status in enumerate(statuses):
            world.write_job(f'{index:032x}', status=status)
        world.write_job('f' * 32, status='delivery_unknown', simulated=True)
        assert [r['status'] for r in world.service.pending()] == statuses[4:]
        assert [r['job_id'] for r in world.service.jobs()][:2] == [f'{0:032x}', f'{1:032x}']


class TestCapabilities:
    def test_newest_jobs_first_and_at_most_twenty(self, world):
        for index in range(22):
            world.write_job(f'{index:032x}', updated_at=f'2026-01-{index + 1:02}')
        world.write_job('f' * 32)
        state = world.service.capabilities()
        assert [r['job_id'] for r in state['jobs']] == [f'{index:032x}' for index in range(21, 1, -1)]
        assert state['pending_jobs'] == [] and state['batch'] is None and state['busy'] is False
        assert state['real_available'] is True and state['simulation_available'] is True
        assert '0x0705' in state['simulation_profiles'] and state['scope'] == sv.scope_text()

    def test_a_job_without_a_time_sorts_last(self, world):
        world.write_job(JOB)
        world.write_job(BATCH, updated_at='2026')
        assert [r['job_id'] for r in world.service.capabilities()['jobs']] == [BATCH, JOB]

    @pytest.mark.parametrize('busy, batch', [(True, False), (False, True)])
    def test_busy_with_a_job_or_a_batch(self, world, busy, batch):
        world.service.busy, world.service.batch_running = busy, batch
        assert world.service.capabilities()['busy'] is True

    def test_the_last_batch_is_reported(self, world):
        world.service.save_batch({'batch_id': BATCH, 'status': 'completed'})
        world.service.last_batch = BATCH
        assert world.service.capabilities()['batch']['batch_id'] == BATCH

    def test_without_a_project_folder_nothing_can_be_simulated(self, world):
        world.service.root = None
        world.connected = False
        state = world.service.capabilities()
        assert state['simulation_available'] is False and state['real_available'] is False


class TestPathsAndBasis:
    def test_project_drafts_links_and_profile(self, world):
        assert world.service.paths(DEVICE) == [world.store.path, world.configuration.path, world.draft_path,
                                               world.configuration.profile_path(DEVICE)]

    @pytest.mark.parametrize('owner, name', [('configuration', 'path'), ('service', 'draft_path'),
                                             ('configuration', 'profile_store')])
    def test_every_file_is_needed(self, world, owner, name):
        setattr(world.configuration if owner == 'configuration' else world.service, name, None)
        with refused():
            world.service.paths(DEVICE)

    def test_two_roles_in_one_file_are_refused(self, world):
        world.service.draft_path = world.configuration.path
        with refused():
            world.service.paths(DEVICE)

    def test_the_basis_covers_the_four_files_and_the_product(self, world):
        basis = world.service.basis(DEVICE)
        paths = world.service.paths(DEVICE)
        product = world.root / 'products' / 'product.knxprod'
        assert set(basis) == {str(p.resolve()) for p in [*paths, product]}
        assert basis[str(product.resolve())] == hashlib.sha256(product.read_bytes()).hexdigest()
        device = world.model.device_configuration_identity(DEVICE)
        assert basis[str(paths[3].resolve())] == world.configuration.profile_store.reading_digest(device)


class TestPrepare:
    def test_a_simulation_preview_states_what_it_will_do(self, world):
        parameters = change(world)
        review = world.prepare(parameters)
        assert (review['device_id'], review['address'], review['serial_number']) == (DEVICE, '1.1.5', SERIAL)
        assert (review['mode'], review['download_mode'], review['parameters']) == ('simulation', 'full', parameters)
        assert review['expires_in_seconds'] == 300 and review['completion_restart'] is True
        assert review['address_change'] is False and review['first_hardware_trial'] is False
        assert review['release_gate'] is None and review['automatic_selection'] is None
        assert review['communication_changes'] == [] and review['not_written'] == []
        assert [c['requested'] for c in review['changes']] == ['20']
        assert review['state_notes'] == [] and review['execution_contract']
        nothing_happened(world)

    def test_the_review_keeps_the_plan_that_the_digest_covers(self, world):
        before = time.monotonic()
        review = world.prepare(change(world), 'real')
        kept = world.service.reviews[review['review_token']]
        stored = kept['plan']
        assert review['approval_digest'] == kept['approval_digest'] == sv.digest(stored)
        assert before + 299 < kept['expires'] < time.monotonic() + 301
        assert kept['epoch'] == 7 and kept['endpoint'] == MODEL_ENDPOINT
        assert kept['endpoint'] is not world.bus.gateway_endpoint
        assert stored['archive_sha256'] == hashlib.sha256(kept['raw']).hexdigest()
        assert stored['basis'] == world.service.basis(DEVICE)
        expected = {'device_id': DEVICE, 'address': '1.1.5', 'serial_number': SERIAL, 'mode': 'real',
                    'download_mode': 'full', 'completion_restart': True, 'address_change': False,
                    'connection_epoch': '7', 'endpoint': MODEL_ENDPOINT, 'first_hardware_trial': False,
                    'release_gate': None, 'language': language(), 'fingerprint': world.fingerprint(),
                    'profile_name': world.store.data['devices'][DEVICE]['profile_name']}
        assert {key: stored[key] for key in expected} == expected
        assert 'download_options' not in stored and 'automatic_selection' not in stored
        assert stored['execution_contract'] == review['execution_contract']

    def test_without_a_connection_the_plan_names_no_gateway(self, world):
        world.connected = False
        review = world.prepare(change(world))
        kept = world.service.reviews[review['review_token']]
        assert kept['plan']['endpoint'] is None and kept['plan']['connection_epoch'] == 'None'
        assert kept['epoch'] is None and kept['endpoint'] is None

    def test_every_preview_has_its_own_token(self, world):
        first, second = world.prepare(change(world)), world.prepare(change(world))
        assert first['review_token'] != second['review_token']
        assert set(world.service.reviews) == {first['review_token'], second['review_token']}

    def test_at_most_64_open_previews(self, world):
        open_review = {'expires': time.monotonic() + 60}
        world.service.reviews = {str(index): open_review for index in range(63)}
        world.service.reviews['old'] = {'expires': time.monotonic() - 1}
        world.prepare(change(world))
        assert len(world.service.reviews) == 64 and 'old' not in world.service.reviews
        with refused():
            world.prepare(change(world))

    def test_a_simulation_of_the_read_state_is_allowed_without_parameters(self, world):
        assert world.prepare()['changes'] == []

    @pytest.mark.parametrize('mode, parameters', [('real', False), ('real', True), ('simulation', True)])
    def test_a_job_that_would_write_nothing_is_refused(self, world, mode, parameters):
        values = change(world, value='10') if parameters else {}
        with refused():
            world.prepare(values, mode)
        assert world.service.reviews == {}

    def test_a_real_preview_needs_a_reading_of_the_last_24_hours(self, world):
        device = world.model.device_configuration_identity(DEVICE)
        record = world.configuration.profile_store
        record.write_reading(device, {
            'format': 'knxplain-device-reading', 'version': 2, 'device_id': DEVICE,
            'profile_name': device['profile_name'],
            'snapshot': {**world.snapshot, 'finished': '2026-01-01T00:00:00+00:00'}})
        with refused():
            world.prepare(change(world), 'real')
        assert world.service.reviews == {}
        assert world.prepare(change(world))['review_token']

    def test_secure_links_of_a_rebuilt_table_are_checked_against_the_project(self, world, monkeypatch):
        seen = []

        class Context:
            def candidate(self):
                return {'table_configuration': {'links': 'links'}}

            def source(self):
                return ['app']

        def refuse(app, links):
            seen.append((app, links))
            raise ValueError('secure')

        monkeypatch.setattr(sv, 'context_for', lambda *a, **k: Context())
        monkeypatch.setattr(world.configuration, 'refuse_secure_links', refuse)
        with pytest.raises(ValueError, match='secure'):
            world.prepare(change(world))
        assert seen == [('app', 'links')] and world.service.reviews == {}

    def test_a_first_trial_skips_the_empty_job_check_and_asks_the_gate(self, world, monkeypatch):
        calls = []
        real_context = sv.context_for

        def context(raw, parameters, serial, **options):
            calls.append(options)
            return real_context(raw, parameters, serial)

        monkeypatch.setattr(sv, 'context_for', context)
        gated = []

        def gate(address, raw, bus):
            gated.append(raw)
            return {'gate': [address, bus.connection_epoch]}

        monkeypatch.setattr(world.service, 'trial_gate', gate)
        simulated = world.prepare(first_hardware_trial=True)
        real = world.prepare(mode='real', first_hardware_trial=1)
        assert gated == [world.service.reviews[real['review_token']]['raw']]
        assert simulated['release_gate'] is None and simulated['first_hardware_trial'] is True
        assert real['release_gate'] == {'gate': [DEVICE, 7]}
        kept = world.service.reviews[real['review_token']]['plan']
        assert kept['first_hardware_trial'] is True and kept['release_gate'] == real['release_gate']
        assert [(c['simulated'], c['first_hardware_trial'], c['download_mode'], c['proven_partial_modes'])
                for c in calls] == [(True, True, 'full', frozenset()), (False, True, 'full', frozenset())]

    def test_a_stale_fingerprint_is_refused(self, world):
        with refused():
            world.service.prepare(DEVICE, 'stale', change(world), 'simulation')
        assert world.service.reviews == {}

    @pytest.mark.parametrize('mode', ['simulation', 'real'])
    def test_the_mode_evidence_is_asked_for_this_job(self, world, monkeypatch, mode):
        asked, original = [], world.service.partial_evidence

        def evidence(*args, **kwargs):
            asked.append((args, kwargs))
            return original(*args, **kwargs)

        monkeypatch.setattr(world.service, 'partial_evidence', evidence)
        review = world.prepare(change(world), mode)
        raw = world.service.reviews[review['review_token']]['raw']
        assert asked == [((DEVICE, raw), {'simulated': mode == 'simulation', 'download_mode': 'full',
                                          'first_hardware_trial': False})]

    def test_download_options_shape_the_archive_the_plan_and_the_changes(self, world, monkeypatch):
        options, seen = {'a': '1'}, []
        parameters, fingerprint = change(world), world.fingerprint()
        archive, describe = world.configuration.offline_archive, world.configuration.describe

        def offline_archive(address, values, token, download_options):
            seen.append(('archive', token, download_options))
            return archive(address, values, token)

        def described(address, values=None, token=None, download_options=None):
            if values:
                seen.append(('describe', token, download_options))
            return describe(address, values, token)

        monkeypatch.setattr(world.configuration, 'offline_archive', offline_archive)
        monkeypatch.setattr(world.configuration, 'describe', described)
        review = world.service.prepare(DEVICE, fingerprint, parameters, 'simulation', options)
        stored = world.service.reviews[review['review_token']]['plan']
        assert stored['download_options'] == options and stored['download_options'] is not options
        assert seen[0] == ('archive', fingerprint, options) and seen[-1] == ('describe', fingerprint, options)

    def test_automatic_scope_refuses_download_options(self, world, monkeypatch):
        parameters, fingerprint = change(world), world.fingerprint()
        archive = world.configuration.offline_archive
        monkeypatch.setattr(world.configuration, 'offline_archive',
                            lambda address, values, token, options: archive(address, values, token))
        with refused():
            world.service.prepare(DEVICE, fingerprint, parameters, 'simulation', {'a': '1'}, 'auto')
        assert world.service.reviews == {}

    def test_the_reason_of_an_empty_job_is_built_from_product_and_parameters(self, world, monkeypatch):
        asked = []

        def reason(app, parameters):
            asked.append((app, parameters))
            return 'why'

        monkeypatch.setattr(sv, 'nothing_to_write_text', reason)
        values = change(world, value='10')
        with pytest.raises(ValueError, match='why'):
            world.prepare(values)
        assert asked == [(world.configuration._catalog(DEVICE)[0], values)]

    def test_automatic_scope_is_chosen_and_recorded(self, world):
        review = world.prepare(change(world), download_mode='auto')
        stored = world.service.reviews[review['review_token']]['plan']
        assert review['download_mode'] == stored['download_mode'] == 'full'
        assert review['automatic_selection']['mode'] == 'full'
        assert stored['automatic_selection'] == review['automatic_selection']


class TestRefusedPreparation:
    def refuse(self, world, **options):
        arguments = {'mode': 'simulation', **options}
        if 'parameters' not in arguments:
            arguments['parameters'] = change(world)
        with refused() as caught:
            world.prepare(**arguments)
        assert world.service.reviews == {}
        nothing_happened(world)
        return caught.value.args[0].source

    def test_unknown_download_mode(self, world):
        self.refuse(world, download_mode='all')

    @pytest.mark.parametrize('download_mode', ['par', 'grp', 'par,grp'])
    def test_partial_modes_pass_the_first_guard(self, world, download_mode):
        assert world.service._require_preparable(
            DEVICE, {}, 'simulation', None, download_mode, batch=False, first_hardware_trial=False) is world.bus

    def test_a_dummy_device(self, world, monkeypatch):
        parameters = change(world)
        monkeypatch.setattr(type(world.model), 'is_dummy', lambda self, address: True)
        assert self.refuse(world, parameters=parameters) == sv.dummy_device_text().source

    def test_an_identity_only_device(self, world, monkeypatch):
        parameters = change(world)
        monkeypatch.setattr(sv, 'is_identity_only', lambda device: bool(device))
        self.refuse(world, parameters=parameters)

    @pytest.mark.parametrize('options', [(('parameters', True),), (('download_options', True),),
                                         (('download_mode', 'auto'),)], ids=['parameters', 'options', 'auto'])
    def test_a_first_trial_takes_no_change(self, world, options):
        chosen = {'parameters': {}, 'first_hardware_trial': True}
        for key, value in options:
            chosen[key] = change(world) if value is True else value
        assert self.refuse(world, **chosen) == sv.first_trial_changes_nothing_text().source

    @pytest.mark.parametrize('case', ['mode', 'excluded-address', 'excluded-device'])
    def test_a_job_that_is_not_released(self, world, monkeypatch, case):
        if case == 'excluded-address':
            monkeypatch.setattr(sv, 'WORK_EXCLUSIONS', {'1.1.5'})
        if case == 'excluded-device':
            world.store.data['devices'][DEVICE]['work_excluded'] = True
        self.refuse(world, mode='other' if case == 'mode' else 'simulation')

    @pytest.mark.parametrize('blocker', ['busy', 'pending', 'batch'])
    def test_an_unfinished_job_blocks_a_new_preview(self, world, blocker):
        parameters = change(world)
        if blocker == 'pending':
            world.write_job(JOB, status='delivery_unknown')
        else:
            setattr(world.service, {'busy': 'busy', 'batch': 'batch_running'}[blocker], True)
        with refused() as caught:
            world.prepare(parameters)
        assert caught.value.args[0].source == sv.finish_job_first_text().source
        assert world.service.reviews == {}

    def test_the_batch_itself_may_prepare_while_it_runs(self, world):
        world.service.batch_running = True
        assert world.service.prepare(DEVICE, world.fingerprint(), change(world), 'simulation',
                                     batch=True)['review_token']

    def test_a_project_changed_on_disk(self, world):
        parameters = change(world)
        world.store.data = copy.deepcopy(world.store.data)
        world.store.data['info']['name'] = 'stale'
        self.refuse(world, parameters=parameters)

    @pytest.mark.parametrize('case', ['offline', 'routing', 'other-port'])
    def test_a_real_job_needs_the_udp_tunnel(self, world, case):
        world.connected = case != 'offline'
        if case == 'routing':
            world.bus.gateway_endpoint['transport'] = 'ROUTING'
        if case == 'other-port':
            world.bus.gateway_endpoint['port'] = 3672
        self.refuse(world, mode='real')
        assert world.prepare(change(world))['review_token']

    def test_a_different_saved_draft_must_be_reconciled(self, world):
        parameters = change(world)
        world.configuration.save(DEVICE, parameters, world.fingerprint())
        self.refuse(world, parameters=change(world, value='30'))
        assert world.prepare(parameters)['review_token']

    def test_saved_download_options_must_match(self, world, monkeypatch):
        parameters = change(world)
        entry = {'parameters': parameters, 'download_options': {'a': '1'}}
        monkeypatch.setattr(world.configuration, 'entries', lambda: {DEVICE: entry})
        self.refuse(world, parameters=parameters)
        bus = world.service._require_preparable(DEVICE, parameters, 'simulation', {'a': '1'}, 'full',
                                                batch=False, first_hardware_trial=False)
        assert bus is world.bus

    def test_a_real_job_takes_no_download_options(self, world):
        self.refuse(world, mode='real', download_options={'a': '1'})


class TestEachGuardOfItsOwn:
    """Later steps refuse some of these inputs too, so the first guard is asked directly."""

    def guard(self, world, mode='simulation', options=None):
        with refused() as caught:
            world.service._require_preparable(DEVICE, {}, mode, options, 'full', batch=False,
                                              first_hardware_trial=False)
        return caught.value.args[0].source

    def test_a_dummy_device(self, world, monkeypatch):
        monkeypatch.setattr(type(world.model), 'is_dummy', lambda self, address: address == DEVICE)
        assert self.guard(world) == sv.dummy_device_text().source

    def test_a_device_excluded_from_work(self, world):
        released = self.guard(world, mode='other')
        world.store.data['devices'][DEVICE]['work_excluded'] = True
        assert self.guard(world) == released

    def test_download_options_of_a_real_job(self, world):
        unchecked = self.guard(world, 'real', {'a': '1'})
        world.connected = False
        assert unchecked != self.guard(world, 'real')


class FrozenClock:
    now = 1000.0

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    frozen = FrozenClock()
    monkeypatch.setattr(sv, 'time', frozen)
    return frozen


class TestLifetimes:
    def test_a_review_lives_300_seconds_and_is_dropped_at_its_end(self, world, clock):
        world.service.reviews = {'ends-now': {'expires': clock.now}}
        review = world.prepare()
        assert world.service.reviews[review['review_token']]['expires'] == 1300.0
        assert 'ends-now' not in world.service.reviews

    def test_a_review_may_be_confirmed_in_its_last_instant(self, world, clock):
        async def flow():
            review = world.prepare()
            clock.now = 1300.0
            queued = world.confirm(review)
            await world.service.close()
            return queued

        assert asyncio.run(flow())['status'] == 'queued'

    def test_a_batch_review_lives_300_seconds_and_is_dropped_at_its_end(self, world, clock):
        world.service.batch_reviews = {'ends-now': {'expires': clock.now}}
        preview = world.service.prepare_batch([world.item()], 'simulation')
        assert world.service.batch_reviews[preview['batch_token']]['expires'] == 1300.0
        assert 'ends-now' not in world.service.batch_reviews

    def test_a_batch_may_be_confirmed_in_its_last_instant(self, world, clock):
        async def flow():
            preview = world.service.prepare_batch([world.item()], 'simulation')
            clock.now = 1300.0
            started = world.service.start_batch(preview['batch_token'], preview['batch_digest'], True)
            await world.service.close()
            return started

        assert asyncio.run(flow())['status'] == 'running'


class TestReviewPlan:
    def test_the_image_digest_is_that_of_the_checked_candidate(self, world):
        parameters = change(world)
        review = world.prepare(parameters)
        kept = world.service.reviews[review['review_token']]
        context = sv.context_for(kept['raw'], parameters, SERIAL, simulated=True)
        assert kept['plan']['image_sha256'] == sv.digest(context.candidate())

    def test_the_review_does_not_share_mutable_values_with_its_sources(self, world):
        world.bus.gateway_endpoint['nested'] = []
        parameters = change(world)
        review = world.prepare(parameters)
        kept = world.service.reviews[review['review_token']]
        parameters.clear()
        world.bus.gateway_endpoint['nested'].append(1)
        assert kept['plan']['parameters'] and kept['plan']['endpoint']['nested'] == []
        assert kept['endpoint']['nested'] == []

    @pytest.mark.parametrize('mode, connected, epoch', [
        ('real', True, '7'), ('simulation', True, 'offline'), ('simulation', False, 'offline')])
    def test_the_execution_preview_gets_the_session_and_the_contract(self, world, monkeypatch, mode, connected, epoch):
        from knxplain.downloads import contracts
        calls, original = [], contracts.execution_preview

        def preview(image, **options):
            calls.append(options)
            return original(image, **options)

        monkeypatch.setattr(contracts, 'execution_preview', preview)
        parameters, world.connected = change(world), connected
        review = world.prepare(parameters, mode)
        raw = world.service.reviews[review['review_token']]['raw']
        assert calls[-1]['session'] == {'connection_epoch': epoch}
        contract = sv.context_for(raw, parameters, SERIAL, simulated=mode == 'simulation').contract()
        same = calls[-1]['contract'] == contract
        assert same


class TestSparseRebuild:
    def test_the_rebuild_keeps_the_load_context_and_the_tables(self, world, monkeypatch):
        from knxplain.configuration import archive, image as imaging
        raw = world.configuration.offline_archive(DEVICE, change(world), world.fingerprint())
        # _automatic_mode only reads the members of the archive: give it an image with both optional parts
        from knxplain.devices.profile import DeviceProfile
        profile = DeviceProfile.from_archive(raw)
        monkeypatch.setattr(DeviceProfile, 'from_archive', staticmethod(lambda data: profile))
        context, tables = {'kept': 1}, {'links': []}
        raw = with_image(raw, load_context=context, table_configuration=tables)
        calls, real_build = [], imaging.build_image

        def build(app, snapshot, values, **options):
            calls.append((values, options))
            return real_build(app, snapshot, values, **options) if not values else 'rebuilt'

        monkeypatch.setattr(imaging, 'build_image', build)
        monkeypatch.setattr(archive, 'package_image', lambda built, product, reading: (built, product[:2]))
        monkeypatch.setattr('knxplain.downloads.partial.partial_modes',
                            lambda app, desired: ('par',) if app.mask_version == 0x0705 else ())
        modes = []
        monkeypatch.setattr('knxplain.downloads.differential.difference_plan',
                            lambda desired, state, **o: modes.append(o['available_modes']) or {'mode': 'par'})
        parameters = change(world)
        chosen = world.service._automatic_mode(DEVICE, raw, parameters, 'simulation', None)[0]
        assert chosen == ('rebuilt', b'PK') and modes == [('full', 'par')]
        values, options = calls[-1]
        assert values == parameters and options['load_context'] == {**context, 'sparse_transfer': True}
        assert options['table_configuration'] == tables


def with_image(raw, **changes):
    """The same archive members with another offline image."""
    import io
    import zipfile
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(result, 'w') as target:
        for name in source.namelist():
            data = source.read(name)
            if name == 'offline-image.json':
                data = json.dumps({**json.loads(data), **changes}).encode()
            target.writestr(name, data)
    return result.getvalue()


class TestAutomaticMode:
    def select(self, world, parameters=None, mode='simulation', options=None):
        parameters = change(world) if parameters is None else parameters
        raw = world.configuration.offline_archive(DEVICE, parameters, world.fingerprint())
        return raw, world.service._automatic_mode(DEVICE, raw, parameters, mode, options)

    @pytest.mark.parametrize('mode, options', [('real', None), ('simulation', (('a', '1'),))],
                             ids=['real', 'options'])
    def test_only_a_simulation_without_options_chooses_by_itself(self, world, mode, options):
        with refused():
            self.select(world, mode=mode, options=dict(options) if options else None)

    def test_no_difference_means_no_job(self, world):
        with refused():
            self.select(world, parameters={})

    def test_a_full_choice_keeps_the_archive(self, world):
        raw, (chosen, mode, selection) = self.select(world)
        # booleans first: pytest would diff two large byte strings for minutes
        kept = chosen is raw
        assert kept and mode == 'full' and selection['mode'] == 'full'

    @pytest.mark.parametrize('picked, rebuilt', [('par', True), ('par,grp', True), ('grp', False)])
    def test_a_parameter_partial_mode_rebuilds_a_sparse_image(self, world, monkeypatch, picked, rebuilt):
        asked = {}

        def difference(desired, state, **options):
            asked.update(options, desired=desired, state=state)
            return {'mode': picked}

        monkeypatch.setattr('knxplain.downloads.differential.difference_plan', difference)
        raw, (chosen, mode, selection) = self.select(world)
        changed = chosen != raw
        assert mode == picked and selection == {'mode': picked} and changed is rebuilt
        assert asked['device_id'] == DEVICE and asked['available_modes'][0] == 'full'
        assert asked['session'] == {
            'connection_epoch': 'offline:' + asked['desired']['snapshot_sha256'],
            'route_evidence_digest': 'local-model-only',
            'apdu_capacity': {'request_limit': 16, 'response_limit': 16}, 'simulation_only': True}
        if rebuilt:
            assert sparse(chosen) is True and sparse(raw) is None


def sparse(raw):
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return json.loads(archive.read('offline-image.json')).get('load_context', {}).get('sparse_transfer')


class TestStart:
    def test_the_job_files_hold_the_approved_review(self, world):
        parameters = change(world)

        async def flow():
            review = world.prepare(parameters, 'real')
            kept = world.service.reviews[review['review_token']]
            queued = world.confirm(review)
            folder = world.service.folder(queued['job_id'])
            files = ((folder / 'candidate.zip').read_bytes(), json.loads((folder / 'source.json').read_text()),
                     json.loads((folder / 'report.json').read_text()))
            state = world.service.busy, world.service.active_job, world.service.active_recovery
            await world.service.close()
            return review, kept, queued, files, state

        review, kept, queued, (raw, source, report), state = asyncio.run(flow())
        same_archive = raw == kept['raw']
        assert same_archive and source == kept['plan'] and report == queued
        assert state == (True, queued['job_id'], False)
        assert datetime.fromisoformat(queued.pop('updated_at')).utcoffset() == timedelta(0)
        assert queued == {
            'job_id': queued['job_id'], 'device_id': DEVICE, 'profile_name': source['profile_name'],
            'address': '1.1.5', 'serial_number': SERIAL, 'parameters': parameters,
            'archive_sha256': source['archive_sha256'], 'approval_digest': review['approval_digest'],
            'download_mode': 'full', 'simulated': False, 'status': 'queued', 'success': False, 'verified': False,
            'hardware_verified': False, 'written': False, 'write_attempted': False, 'restart_attempted': False,
            'restart_dispatched': False, 'state_uncertain': False, 'local_published': False,
            'first_hardware_trial': False, 'endpoint': MODEL_ENDPOINT, 'connection_epoch': '7'}

    def refuse_start(self, world, review, device_id=DEVICE, approval=None, confirmed=True, **options):
        async def flow():
            with refused() as caught:
                world.service.start(device_id, review['review_token'], approval or review['approval_digest'],
                                    confirmed, **options)
            return caught.value.args[0].source

        source = asyncio.run(flow())
        nothing_happened(world)
        return source

    @pytest.mark.parametrize('case', ['unknown', 'expired', 'unconfirmed', 'truthy', 'digest'])
    def test_a_missing_or_old_confirmation(self, world, case):
        review = world.prepare(change(world))
        if case == 'unknown':
            review = {**review, 'review_token': 'x'}
        if case == 'expired':
            world.service.reviews[review['review_token']]['expires'] = time.monotonic() - 1
        source = self.refuse_start(world, review, approval='0' if case == 'digest' else None,
                                   confirmed={'unconfirmed': False, 'truthy': 1}.get(case, True))
        assert source == sv.confirmation_missing_text().source

    def test_a_confirmation_is_single_use(self, world):
        review = world.prepare(change(world))
        self.refuse_start(world, review, confirmed=False)
        assert self.refuse_start(world, review) == sv.confirmation_missing_text().source

    @pytest.mark.parametrize('case', ['busy', 'batch', 'device', 'basis'])
    def test_a_changed_state_after_the_preview(self, world, case):
        review = world.prepare(change(world))
        device = DEVICE
        if case == 'busy':
            world.service.busy = True
        if case == 'batch':
            world.service.batch_running = True
        if case == 'device':
            device = OTHER
        if case == 'basis':
            world.draft_path.write_text('{"changed": 1}')
        self.refuse_start(world, review, device_id=device)

    def test_an_unresolved_job_after_the_preview(self, world):
        review = world.prepare(change(world))
        world.write_job(JOB, status='delivery_unknown')

        async def flow():
            with refused():
                world.confirm(review)

        asyncio.run(flow())
        assert len(world.job_folders()) == 1 and not world.service.tasks

    @pytest.mark.parametrize('case', ['offline', 'epoch', 'endpoint'])
    def test_a_changed_tunnel_refuses_a_real_job(self, world, case):
        review = world.prepare(change(world), 'real')
        if case == 'offline':
            world.connected = False
        if case == 'epoch':
            world.bus.connection_epoch = 8
        if case == 'endpoint':
            world.bus.gateway_endpoint['host'] = 'other.invalid'
        assert self.refuse_start(world, review) == sv.tunnel_changed_since_preview_text().source

    def test_a_simulation_does_not_depend_on_the_tunnel(self, world):
        async def flow():
            review = world.prepare(change(world))
            world.connected = False
            world.confirm(review)
            return await world.service.last_task

        assert asyncio.run(flow())['status'] == 'simulation_completed'

    def test_the_report_names_the_approved_partial_mode(self, world):
        async def flow():
            review = world.prepare(change(world))
            kept = world.service.reviews[review['review_token']]
            kept['plan']['download_mode'] = 'grp'
            queued = world.confirm(review)
            await world.service.close()
            return queued

        assert asyncio.run(flow())['download_mode'] == 'grp'

    def test_download_options_are_part_of_the_report(self, world):
        async def flow():
            review = world.prepare(change(world))
            kept = world.service.reviews[review['review_token']]
            kept['plan']['download_options'] = {'a': '1'}
            review['approval_digest'] = kept['approval_digest']
            queued = world.confirm(review)
            await world.service.close()
            return queued

        assert asyncio.run(flow())['download_options'] == {'a': '1'}


class TestRun:
    def test_a_virtual_job_completes_and_frees_the_service(self, world):
        parameters = change(world)
        before = world.store.path.read_bytes()
        queued, final = world.program(parameters)
        assert final['status'] == 'simulation_completed' and final['actual_values'] == parameters
        assert world.store.path.read_bytes() == before and world.bus.executions == 0
        assert (world.service.busy, world.service.active_job, world.service.active_recovery) == (False, None, False)
        assert world.service.report(queued['job_id'])['status'] == 'simulation_completed'
        assert not world.service.tasks

    def test_a_real_job_publishes_the_verified_reading_and_drops_the_draft(self, world):
        parameters = change(world)
        world.configuration.save(DEVICE, parameters, world.fingerprint())
        queued, final = world.program(parameters, 'real')
        assert final['status'] == 'completed', final.get('error')
        assert final['local_published'] is True and world.bus.executions == 1
        assert world.configuration.entries() == {}
        record = world.configuration.reading(DEVICE)
        verified = json.loads((world.service.folder(queued['job_id']) / 'verified-reading.json').read_text())
        assert record['snapshot'] == verified['snapshot'] and final['project_changes']
        assert world.service.pending() == []

    def test_a_refused_archive_fails_before_any_write(self, world):
        async def flow():
            queued = world.confirm(world.prepare(change(world), 'real'))
            (world.service.folder(queued['job_id']) / 'candidate.zip').write_bytes(b'broken')
            return queued, await world.service.last_task

        queued, final = asyncio.run(flow())
        assert (final['status'], final['state_uncertain']) == ('failed_before_write', False)
        assert final['error'].split(':')[0] and final['error'].count(': ') >= 1
        assert world.service.report(queued['job_id']) == final and world.bus.executions == 0
        assert world.service.busy is False and world.service.active_job is None

    def test_an_error_after_a_write_leaves_the_delivery_unknown(self, world):
        world.write_job(JOB, simulated=False, status='delivery_unknown', write_attempted=True, device_id=DEVICE,
                        parameters={}, serial_number=SERIAL)

        async def flow():
            return await world.service.run(JOB, recovery=True)

        final = asyncio.run(flow())
        assert (final['status'], final['state_uncertain']) == ('delivery_unknown', True)
        assert final['error'].startswith('FileNotFoundError: ')
        assert world.service.report(JOB) == final

    def test_the_job_is_built_with_the_approved_language_mode_and_trial(self, world, monkeypatch):
        seen = {}

        def evidence(address, raw, **options):
            seen['evidence'] = (address, raw, options, language())
            return frozenset({'par'})

        def context(raw, parameters, serial, **options):
            seen['context'] = (parameters, serial, options, language())
            raise ValueError('stop')

        world.write_job(JOB, simulated=True, status='queued', device_id=DEVICE, parameters={'p': '1'},
                        serial_number='s', download_mode='par', first_hardware_trial=True)
        folder = world.service.folder(JOB)
        (folder / 'candidate.zip').write_bytes(b'raw')
        (folder / 'source.json').write_text('{"language": "de"}')
        monkeypatch.setattr(world.service, 'partial_evidence', evidence)
        monkeypatch.setattr(sv, 'context_for', context)
        world.service.active_job = JOB
        final = asyncio.run(world.service.run(JOB))
        options = {'simulated': True, 'download_mode': 'par', 'first_hardware_trial': True}
        assert seen['evidence'] == (DEVICE, b'raw', {**options, 'recovery': False}, 'de')
        assert seen['context'] == ({'p': '1'}, 's', {**options, 'proven_partial_modes': frozenset({'par'})}, 'de')
        assert final['error'] == 'ValueError: stop' and final['status'] == 'failed_before_write'

    def test_an_old_report_defaults_to_a_full_job_without_trial(self, world, monkeypatch):
        seen = []
        world.write_job(JOB, simulated=True, status='queued', device_id=DEVICE)
        folder = world.service.folder(JOB)
        (folder / 'candidate.zip').write_bytes(b'raw')
        (folder / 'source.json').write_text('{}')
        monkeypatch.setattr(world.service, 'partial_evidence', lambda *a, **options: seen.append(options))
        world.service.active_job = JOB
        asyncio.run(world.service.run(JOB))
        assert seen == [{'simulated': True, 'download_mode': 'full', 'first_hardware_trial': False,
                         'recovery': False}]

    def test_only_one_job_runs_at_a_time(self, world):
        world.service.busy = True
        with refused():
            world.service.launch(JOB, recovery=False)
        assert not world.service.tasks and world.service.active_job is None

    def test_a_bus_job_holds_the_lock_file_and_a_model_job_does_not(self, world, monkeypatch):
        held = []

        @contextlib.contextmanager
        def exclusive():
            held.append('lock')
            yield

        monkeypatch.setattr(sv, 'exclusive_bus', exclusive)
        world.program(change(world), 'real')
        assert held == []
        world.bus.xknx = object()
        world.program(change(world, value='30'))
        assert held == []
        queued, final = world.program(change(world, value='40'), 'real')
        assert held == ['lock'] and final['status'] == 'completed', final.get('error')


class TestGuard:
    @pytest.fixture
    def approved(self, world):
        def make(mode):
            folder = world.write_job(JOB)
            (folder / 'source.json').write_text(json.dumps({
                'mode': mode, 'device_id': DEVICE, 'connection_epoch': '7', 'endpoint': MODEL_ENDPOINT,
                'basis': world.service.basis(DEVICE)}))
        return make

    @pytest.mark.parametrize('mode', ['real', 'simulation'])
    def test_an_unchanged_state_passes(self, world, approved, mode):
        approved(mode)
        assert world.service.guard(JOB) is None

    @pytest.mark.parametrize('case', ['offline', 'epoch', 'endpoint'])
    def test_a_changed_tunnel_stops_a_real_job_only(self, world, approved, case):
        approved('real')
        if case == 'offline':
            world.connected = False
        if case == 'epoch':
            world.bus.connection_epoch = 8
        if case == 'endpoint':
            world.bus.gateway_endpoint = {}
        with refused():
            world.service.guard(JOB)
        world.service.guard(JOB, check_connection=False)
        approved('simulation')
        world.service.guard(JOB)

    def test_a_changed_basis_stops_every_job(self, world, approved):
        approved('simulation')
        world.draft_path.write_text('{"changed": 1}')
        with refused():
            world.service.guard(JOB, check_connection=False)


class TestBackend:
    def context(self, world, simulated=True):
        raw = world.configuration.offline_archive(DEVICE, change(world), world.fingerprint())
        return sv.context_for(raw, change(world), SERIAL, simulated=simulated)

    def test_an_offline_context_runs_on_the_local_model(self, world):
        context = self.context(world)
        assert type(world.service.backend(context, True)) is OfflineProgrammingBackend
        assert world.bus.backends == []

    def test_a_simulated_job_never_runs_with_another_context(self, world):
        real = self.context(world, simulated=False)

        with refused():
            world.service.backend(real, True)

        assert world.bus.backends == []

    def test_a_real_job_takes_the_backend_of_the_bus(self, world):
        backend = world.service.backend(self.context(world, simulated=False), False)
        assert world.bus.backends == [backend]

    def test_without_a_bus_only_an_offline_recovery_gets_a_backend(self, world):
        world.connected = False
        backend = world.service.backend(None, False, offline=True)
        assert (backend.xknx, backend.gateway, backend.simulated) == (None, None, False)
        with refused():
            world.service.backend(None, False)


class TestRecover:
    @pytest.mark.parametrize('simulated, status', [(True, 'delivery_unknown'), (False, 'completed'),
                                                   (False, 'failed_before_write'), (False, 'original_confirmed')])
    def test_a_job_without_an_open_real_state_is_refused(self, world, simulated, status):
        world.write_job(JOB, simulated=simulated, status=status)
        with refused():
            world.service.recover(JOB)
        assert not world.service.tasks and world.service.busy is False

    def test_an_open_job_is_started_as_a_read_only_recovery(self, world, monkeypatch):
        launched = []
        world.write_job(JOB, status='delivery_unknown')
        monkeypatch.setattr(world.service, 'launch', lambda job_id, **options: launched.append((job_id, options)))
        assert world.service.recover(JOB) == {'job_id': JOB, 'status': 'resolving', 'read_only': True}
        assert launched == [(JOB, {'recovery': True})]

    def interrupted(self, world, **report):
        """A real job that ran up to the end, then rewritten as if the server stopped."""
        queued, final = world.program(change(world), 'real')
        assert final['status'] == 'completed'
        folder = world.service.folder(queued['job_id'])
        stored = json.loads((folder / 'report.json').read_text())
        stored.update(report)
        (folder / 'report.json').write_text(json.dumps(stored))
        return queued['job_id']

    def resolve(self, world, job_id):
        async def flow():
            world.service.recover(job_id)
            return await world.service.last_task
        return asyncio.run(flow())

    def test_a_verified_job_is_published_without_a_bus(self, world):
        job_id = self.interrupted(world, status='local_pending', local_published=False)
        world.connected = False
        final = self.resolve(world, job_id)
        assert final['status'] == 'completed' and final['local_published'] is True, final.get('error')
        assert world.bus.executions == 1

    def test_a_job_that_never_wrote_is_closed_without_a_bus(self, world):
        job_id = self.interrupted(world, status='queued', verified=False, write_attempted=False)
        (world.service.folder(job_id) / 'adapter-journal.json').unlink()
        world.connected = False
        assert self.resolve(world, job_id)['status'] == 'failed_before_write'

    def test_an_unverified_write_needs_the_bus(self, world):
        job_id = self.interrupted(world, status='delivery_unknown', verified=False, write_attempted=True)
        world.connected = False
        final = self.resolve(world, job_id)
        assert final['status'] == 'delivery_unknown' and final['state_uncertain'] is True
        assert world.bus.executions == 1


class TestPublish:
    @pytest.fixture
    def done(self, world):
        """The job object of a finished real job."""
        jobs = []
        original = world.service.publish

        def keep(job):
            jobs.append(job)
            original(job)

        world.service.publish = keep
        parameters = change(world)
        world.configuration.save(DEVICE, parameters, world.fingerprint())
        _, final = world.program(parameters, 'real')
        assert final['status'] == 'completed', final.get('error')
        return jobs[0]

    @pytest.mark.parametrize('changes', [(('simulated', True),), (('hardware_verified', False),),
                                         (('verified', False),)], ids=['simulated', 'hardware', 'verified'])
    def test_only_a_verified_real_state_is_published(self, world, done, changes):
        done.report.update(dict(changes))
        before = world.store.path.read_bytes(), world.configuration.path.read_bytes()
        with refused():
            world.service.publish(done)
        assert (world.store.path.read_bytes(), world.configuration.path.read_bytes()) == before

    def test_publishing_again_keeps_the_notes_once(self, world, done):
        notes = done.report['project_changes']
        world.service.publish(done)
        assert done.report['project_changes'] == notes

    def test_a_missing_note_list_adds_nothing(self, world, done):
        del done.report['project_changes']
        done.save = lambda **changes: pytest.fail(f'unexpected save {changes}')
        world.service.publish(done)

    def test_a_basis_file_changed_outside_the_transaction_stops_the_takeover(self, world, done):
        world.draft_path.write_text('{"changed": 1}')
        with refused():
            world.service.publish(done)

    def test_draft_notes_of_earlier_edits_are_dropped_and_new_ones_kept(self, world, done, monkeypatch):
        batches = [['old'], ['new']]
        monkeypatch.setattr(world.service, 'take_draft_notes', lambda: batches.pop(0))
        notes = done.report['project_changes']
        world.service.publish(done)
        assert done.report['project_changes'] == notes + ['new'] and batches == []


class TestPublicationParts:
    def test_draft_notes_join_configuration_and_link_drafts(self, world):
        world.configuration.take_notes = lambda: ['a']
        assert world.service.take_draft_notes() == ['a']
        world.service.draft = SimpleNamespace(take_notes=lambda: ['b'])
        assert world.service.take_draft_notes() == ['a', 'b']

    def test_a_reading_the_project_cannot_follow_leaves_the_project(self, world):
        app = world.configuration._catalog(DEVICE)[0]
        current = world.store.data
        project, notes = world.service.project_after_reading(DEVICE, app, {'source_sha256': 'x'})
        assert project is current and len(notes) == 1 and translated(notes[0])

    @pytest.mark.parametrize('new_name, changed', [('House', False), ('Other', True)])
    def test_an_unchanged_reconciliation_keeps_the_project_object(self, world, monkeypatch, new_name, changed):
        def reconcile(current, address, app, snapshot, values):
            assert address == DEVICE and values
            result = copy.deepcopy(current)
            result['info']['name'] = new_name
            return result, ['note']

        monkeypatch.setattr('knxplain.configuration.reading_reconcile.reconcile_project_with_reading', reconcile)
        world.store.data['info']['name'] = 'House'
        app = world.configuration._catalog(DEVICE)[0]
        snapshot = world.configuration.reading(DEVICE)['snapshot']
        project, notes = world.service.project_after_reading(DEVICE, app, snapshot)
        assert (project is not world.store.data) is changed and notes == ['note']

    def test_a_changed_project_is_staged_backed_up_and_published(self, world, monkeypatch):
        def follow(address, app, snapshot):
            project = copy.deepcopy(world.store.data)
            project['info']['name'] = 'Read back'
            return project, ['followed']

        monkeypatch.setattr(world.service, 'project_after_reading', follow)
        before = world.store.path.read_bytes()
        queued, final = world.program(change(world), 'real')
        assert final['status'] == 'completed', final.get('error')
        assert world.store.data['info']['name'] == 'Read back' and final['project_changes'][0] == 'followed'
        backup = world.root / 'backups' / f"project-reading-{queued['job_id']}.json"
        assert backup.read_bytes() == before
        staging = world.service.folder(queued['job_id']) / 'staging'
        assert (staging / 'project.json').is_file() and not (staging / 'backups').exists()

    def test_an_unchanged_project_is_not_staged(self, world, monkeypatch):
        monkeypatch.setattr(world.service, 'project_after_reading', lambda *a: (world.store.data, []))
        queued, final = world.program(change(world), 'real')
        assert final['status'] == 'completed' and 'project_changes' not in final
        assert not (world.service.folder(queued['job_id']) / 'staging').exists()
        assert not (world.root / 'backups').exists()

    def test_a_draft_with_other_values_survives_the_publication(self, world):
        other = change(world, value='30')

        def save_draft():
            entries = {DEVICE: {'fingerprint': 'f', 'parameters': other}}
            world.configuration.entries = lambda: copy.deepcopy(entries)

        parameters = change(world)
        world.bus.before_execute = save_draft
        _, final = world.program(parameters, 'real')
        assert final['status'] == 'completed', final.get('error')
        assert json.loads(world.configuration.path.read_text())['devices'][DEVICE]['parameters'] == other


class TestBatchPreview:
    def test_one_review_for_all_devices(self, pair):
        items = [pair.item(DEVICE, change(pair)), pair.item(OTHER)]
        before = time.monotonic()
        preview = pair.service.prepare_batch(items, 'simulation')
        kept = pair.service.batch_reviews[preview['batch_token']]
        assert preview['mode'] == 'simulation' and preview['expires_in_seconds'] == 300
        assert preview['rejected'] == [] and pair.service.reviews == {}
        assert [(d['device_id'], d['name']) for d in preview['devices']] == [
            (DEVICE, 'Actuator 1.1.5'), (OTHER, 'Actuator 1.1.6')]
        assert not {'review_token', 'approval_digest', 'expires_in_seconds'} & set(preview['devices'][0])
        assert kept['items'] == items and kept['mode'] == 'simulation' and kept['language'] == language()
        assert kept['epoch'] == 7 and kept['endpoint'] == MODEL_ENDPOINT
        assert kept['endpoint'] is not pair.bus.gateway_endpoint
        assert before + 299 < kept['expires'] < time.monotonic() + 301
        assert preview['batch_digest'] == kept['approval_digest'] == sv.digest(
            {'mode': 'simulation', 'devices': kept['summaries'], 'epoch': '7', 'endpoint': MODEL_ENDPOINT})

    def test_the_batch_review_keeps_its_own_copy_of_the_gateway(self, world):
        world.bus.gateway_endpoint['nested'] = []
        preview = world.service.prepare_batch([world.item()], 'simulation')
        world.bus.gateway_endpoint['nested'].append(1)
        assert world.service.batch_reviews[preview['batch_token']]['endpoint']['nested'] == []

    def test_the_summary_binds_the_content_of_each_job(self, world):
        parameters = change(world)
        review = world.prepare(parameters)
        stored = world.service.reviews[review['review_token']]['plan']
        summary = sv.Programming.batch_summary(stored)
        assert summary == {
            'device_id': DEVICE, 'address': '1.1.5', 'serial_number': SERIAL,
            'profile_name': stored['profile_name'], 'parameters': parameters, 'mode': 'simulation',
            'download_mode': 'full', 'download_options': {}, 'image_sha256': stored['image_sha256'],
            'execution_contract': sv.digest(stored['execution_contract'])}
        assert sv.Programming.batch_summary({**stored, 'download_options': {'a': '1'}})['download_options'] == {
            'a': '1'}

    def test_the_options_of_each_item_reach_the_single_preview(self, world, monkeypatch):
        seen = []

        def prepare(*args, **kwargs):
            seen.append((args, kwargs))
            raise KeyError()

        monkeypatch.setattr(world.service, 'prepare', prepare)
        with refused():
            world.service.prepare_batch([{'device_id': DEVICE, 'fingerprint': 'f', 'parameters': {},
                                          'download_options': {'a': '1'}, 'download_mode': 'grp'}], 'real')
        with refused():
            world.service.prepare_batch([{'device_id': DEVICE, 'fingerprint': 'f', 'parameters': {}}], 'real')
        assert seen == [((DEVICE, 'f', {}, 'real', {'a': '1'}, 'grp'), {'batch': True}),
                        ((DEVICE, 'f', {}, 'real', None, 'full'), {'batch': True})]

    def test_a_device_that_cannot_be_checked_is_left_out_with_its_reason(self, pair):
        items = [{'device_id': 'e' * 32, 'fingerprint': 'f', 'parameters': {}}, pair.item(OTHER)]
        preview = pair.service.prepare_batch(items, 'simulation')
        [rejected] = preview['rejected']
        assert rejected['device_id'] == rejected['name'] == 'e' * 32 and rejected['detail']
        assert [d['device_id'] for d in preview['devices']] == [OTHER]
        assert pair.service.batch_reviews[preview['batch_token']]['items'] == items[1:]

    @pytest.mark.parametrize('error', [ValueError('why'), OSError('why'), KeyError('why')],
                             ids=['value', 'os', 'key'])
    def test_no_device_left_is_refused_with_all_reasons(self, world, monkeypatch, error):
        def fail(*args, **kwargs):
            raise error

        monkeypatch.setattr(world.service, 'prepare', fail)
        with refused() as caught:
            world.service.prepare_batch([world.item(), {**world.item(), 'device_id': OTHER}], 'simulation')
        assert f"Actuator 1.1.5: why; {OTHER}: why" in str(caught.value)
        assert world.service.batch_reviews == {}

    def test_an_error_without_text_is_named_by_its_string(self, world, monkeypatch):
        def fail(*args, **kwargs):
            raise OSError()

        monkeypatch.setattr(world.service, 'prepare', fail)
        with refused() as caught:
            world.service.prepare_batch([world.item()], 'simulation')
        assert str(caught.value).endswith('Actuator 1.1.5: ')

    @pytest.mark.parametrize('mode', ['other', ''])
    def test_unknown_mode(self, world, mode):
        with refused():
            world.service.prepare_batch([world.item()], mode)

    @pytest.mark.parametrize('devices', [(), ('a', 'a'), tuple(map(str, range(51)))], ids=['none', 'twice', 'many'])
    def test_the_list_needs_one_to_fifty_different_devices(self, world, devices):
        with refused() as caught:
            world.service.prepare_batch([{'device_id': d} for d in devices], 'simulation')
        assert '50' in str(caught.value)

    def test_fifty_devices_are_accepted_for_checking(self, world, monkeypatch):
        def fail(*args, **kwargs):
            raise ValueError('no')

        monkeypatch.setattr(world.service, 'prepare', fail)
        items = [{'device_id': str(n), 'fingerprint': 'f', 'parameters': {}} for n in range(50)]
        with refused() as caught:
            world.service.prepare_batch(items, 'simulation')
        assert str(caught.value).count(': no') == 50

    @pytest.mark.parametrize('blocker', ['busy', 'batch_running', 'pending'])
    def test_an_unfinished_job_blocks_the_batch_preview(self, world, blocker):
        items = [world.item()]
        if blocker == 'pending':
            world.write_job(JOB, status='delivery_unknown')
        else:
            setattr(world.service, blocker, True)
        with refused() as caught:
            world.service.prepare_batch(items, 'simulation')
        assert caught.value.args[0].source == sv.finish_job_first_text().source

    def test_at_most_eight_open_batch_previews(self, world):
        open_review = {'expires': time.monotonic() + 60}
        world.service.batch_reviews = {str(n): open_review for n in range(7)}
        world.service.batch_reviews['old'] = {'expires': time.monotonic() - 1}
        world.service.prepare_batch([world.item()], 'simulation')
        assert len(world.service.batch_reviews) == 8 and 'old' not in world.service.batch_reviews
        with refused():
            world.service.prepare_batch([world.item()], 'simulation')

    def test_without_a_connection_no_gateway_is_bound(self, world):
        world.connected = False
        preview = world.service.prepare_batch([world.item()], 'simulation')
        kept = world.service.batch_reviews[preview['batch_token']]
        assert kept['epoch'] is None and kept['endpoint'] is None


class TestStartBatch:
    def refuse(self, world, preview, approval=None, confirmed=True):
        async def flow():
            with refused() as caught:
                world.service.start_batch(preview['batch_token'], approval or preview['batch_digest'], confirmed)
            return caught.value.args[0].source

        source = asyncio.run(flow())
        nothing_happened(world)
        assert not (world.root / 'programming-jobs' / 'batches').exists() and world.service.last_batch is None
        return source

    @pytest.mark.parametrize('case', ['unknown', 'expired', 'unconfirmed', 'truthy', 'digest'])
    def test_a_missing_or_old_confirmation(self, world, case):
        preview = world.service.prepare_batch([world.item()], 'simulation')
        if case == 'unknown':
            preview = {**preview, 'batch_token': 'x'}
        if case == 'expired':
            world.service.batch_reviews[preview['batch_token']]['expires'] = time.monotonic() - 1
        source = self.refuse(world, preview, approval='0' if case == 'digest' else None,
                             confirmed={'unconfirmed': False, 'truthy': 1}.get(case, True))
        assert source == sv.confirmation_missing_text().source

    @pytest.mark.parametrize('blocker', ['busy', 'batch_running', 'pending'])
    def test_an_unfinished_job_blocks_the_start(self, world, blocker):
        preview = world.service.prepare_batch([world.item()], 'simulation')
        if blocker == 'pending':
            world.write_job(JOB, status='delivery_unknown')

            async def flow():
                with refused():
                    world.service.start_batch(preview['batch_token'], preview['batch_digest'], True)

            asyncio.run(flow())
            assert not world.service.tasks
        else:
            setattr(world.service, blocker, True)
            self.refuse(world, preview)

    @pytest.mark.parametrize('case', ['offline', 'epoch', 'endpoint'])
    def test_a_changed_tunnel_refuses_a_real_batch(self, world, case):
        preview = world.service.prepare_batch([world.item(parameters=change(world))], 'real')
        if case == 'offline':
            world.connected = False
        if case == 'epoch':
            world.bus.connection_epoch = 8
        if case == 'endpoint':
            world.bus.gateway_endpoint['host'] = 'other.invalid'
        assert self.refuse(world, preview) == sv.tunnel_changed_since_preview_text().source

    def test_the_report_names_every_device_as_waiting(self, pair):
        items = [pair.item(DEVICE), pair.item(OTHER)]
        preview, started, final = pair.batch(items)
        assert (started['mode'], started['status']) == ('simulation', 'running')
        assert started['approval_digest'] == preview['batch_digest']
        assert datetime.fromisoformat(started['created_at']).utcoffset() == timedelta(0)
        assert datetime.fromisoformat(started['updated_at']).utcoffset() == timedelta(0)
        assert started['devices'] == [
            {'device_id': d, 'name': 'Actuator ' + ADDRESSES[d], 'address': ADDRESSES[d], 'status': 'waiting',
             'detail': None, 'job_id': None} for d in (DEVICE, OTHER)]
        assert pair.service.last_batch == final['batch_id'] == started['batch_id']
        assert final['status'] == 'completed' and pair.service.batch_running is False
        assert [d['status'] for d in final['devices']] == ['simulation_completed'] * 2
        assert all(d['job_id'] and d['detail'] is None for d in final['devices'])
        assert not pair.service.tasks

    def test_a_virtual_batch_does_not_depend_on_the_tunnel(self, world):
        preview_and_more = world.batch(before_wait=lambda: setattr(world, 'connected', False))
        assert preview_and_more[2]['status'] == 'completed'


class TestRunBatch:
    def test_a_real_batch_programs_each_device(self, world):
        _, _, final = world.batch([world.item(parameters=change(world))], 'real')
        assert final['status'] == 'completed', final
        assert world.bus.executions == 1 and final['devices'][0]['status'] == 'completed'

    def test_the_first_failure_stops_before_the_next_device(self, pair):
        items = [pair.item(DEVICE, change(pair)), pair.item(OTHER, change(pair))]
        pair.bus.audit = {'mutations': [], 'restart_attempted': False}

        def fail():
            raise OSError('lost')

        pair.bus.before_execute = fail
        _, _, final = pair.batch(items, 'real')
        assert final['status'] == 'stopped' and pair.bus.executions == 1
        first, second = final['devices']
        assert first['status'] == 'failed_before_write' and first['detail'] == 'OSError: lost' and first['job_id']
        assert (second['status'], second['job_id'], second['detail']) == ('not_started', None, None)
        assert len(pair.job_folders()) == 1 and pair.service.batch_running is False

    def test_a_device_whose_job_differs_from_the_release_is_not_started(self, pair):
        items = [pair.item(DEVICE), pair.item(OTHER)]

        async def flow():
            preview = pair.service.prepare_batch(items, 'simulation')
            review = pair.service.batch_reviews[preview['batch_token']]
            review['summaries'][0]['image_sha256'] = 'other'
            started = pair.service.start_batch(preview['batch_token'], preview['batch_digest'], True)
            await asyncio.gather(*list(pair.service.tasks))
            return pair.service.batch_report(started['batch_id'])

        final = asyncio.run(flow())
        assert [d['status'] for d in final['devices']] == ['stopped', 'not_started']
        assert final['devices'][0]['detail'] and final['status'] == 'stopped'
        assert pair.job_folders() == [] and pair.service.reviews == {}

    @pytest.mark.parametrize('case', ['offline', 'epoch', 'endpoint'])
    def test_a_tunnel_change_during_preparation_stops_a_real_batch(self, world, monkeypatch, case):
        prepare = world.service.prepare

        def then_change(*args, **kwargs):
            result = prepare(*args, **kwargs)
            if case == 'offline':
                world.connected = False
            if case == 'epoch':
                world.bus.connection_epoch = 8
            if case == 'endpoint':
                world.bus.gateway_endpoint['host'] = 'other.invalid'
            return result

        items = [world.item(parameters=change(world))]
        _, _, final = world.batch(items, 'real', before_wait=lambda: monkeypatch.setattr(
            world.service, 'prepare', then_change))
        [device] = final['devices']
        assert device['status'] == 'stopped' and device['detail'] and device['job_id'] is None
        # the batch check answers, not the later check of the single start
        assert device['detail'] != str(sv.tunnel_changed_since_preview_text())
        assert world.job_folders() == [] and world.bus.executions == 0 and world.service.reviews == {}

    def test_an_error_of_the_preparation_stops_the_batch(self, pair):
        items = [pair.item(DEVICE), pair.item(OTHER)]
        _, _, final = pair.batch(items, before_wait=lambda: pair.write_job(JOB, status='delivery_unknown'))
        first, second = final['devices']
        assert (first['status'], second['status']) == ('stopped', 'not_started')
        assert first['detail'] == str(sv.finish_job_first_text())

    def test_an_error_without_text_still_has_a_detail(self, world, monkeypatch):
        items = [world.item()]

        def fail(*args, **kwargs):
            raise KeyError()

        _, _, final = world.batch(items, before_wait=lambda: monkeypatch.setattr(world.service, 'prepare', fail))
        assert final['devices'][0] == {**final['devices'][0], 'status': 'stopped', 'detail': ''}

    def test_each_device_is_prepared_with_its_own_options_under_the_edit_lock(self, world, monkeypatch):
        items = [world.item(download_options={}, download_mode='full')]
        seen = []

        def prepare(*args, **kwargs):
            seen.append((args, kwargs, language()))
            raise ValueError('stop')

        async def flow():
            with using_language('de'):
                preview = world.service.prepare_batch(items, 'simulation')
            monkeypatch.setattr(world.service, 'prepare', prepare)
            world.service.start_batch(preview['batch_token'], preview['batch_digest'], True)
            await asyncio.gather(*list(world.service.tasks))

        asyncio.run(flow())
        assert seen == [((DEVICE, items[0]['fingerprint'], {}, 'simulation', {}, 'full'), {'batch': True}, 'de')]

    def test_an_unexpected_error_still_closes_the_batch(self, pair):
        items = [pair.item(DEVICE), pair.item(OTHER)]

        async def flow():
            preview = pair.service.prepare_batch(items, 'simulation')
            pair.service.prepare = None
            started = pair.service.start_batch(preview['batch_token'], preview['batch_digest'], True)
            [result] = await asyncio.gather(*list(pair.service.tasks), return_exceptions=True)
            return result, pair.service.batch_report(started['batch_id'])

        error, final = asyncio.run(flow())
        assert isinstance(error, TypeError) and final['status'] == 'stopped'
        assert [d['status'] for d in final['devices']] == ['preparing', 'not_started']
        assert pair.service.batch_running is False


class TestRunningBatch:
    def test_the_service_is_busy_with_the_batch_from_the_start(self, world):
        async def flow():
            preview = world.service.prepare_batch([world.item()], 'simulation')
            started = world.service.start_batch(preview['batch_token'], preview['batch_digest'], True)
            state = world.service.batch_running, world.service.batch_report(started['batch_id'])['status']
            await asyncio.gather(*list(world.service.tasks))
            return state

        assert asyncio.run(flow()) == (True, 'running')

    def test_the_saved_report_shows_the_running_job(self, world):
        seen = []

        def look():
            seen.append(world.service.batch_report(world.service.last_batch)['devices'][0])

        world.bus.before_execute = look
        _, _, final = world.batch([world.item(parameters=change(world))], 'real')
        assert (seen[0]['status'], seen[0]['job_id']) == ('running', final['devices'][0]['job_id'])

    def test_a_virtual_batch_ignores_another_gateway(self, world, monkeypatch):
        prepare = world.service.prepare

        def then_change(*args, **kwargs):
            result = prepare(*args, **kwargs)
            world.bus.gateway_endpoint['host'] = 'other.invalid'
            return result

        _, _, final = world.batch([world.item()], before_wait=lambda: monkeypatch.setattr(
            world.service, 'prepare', then_change))
        assert final['status'] == 'completed', final

    def test_the_download_mode_of_an_item_is_prepared_again(self, world, monkeypatch):
        seen = []

        def prepare(*args, **kwargs):
            seen.append(args[5])
            raise ValueError('stop')

        async def flow():
            preview = world.service.prepare_batch([world.item()], 'simulation')
            world.service.batch_reviews[preview['batch_token']]['items'][0]['download_mode'] = 'grp'
            monkeypatch.setattr(world.service, 'prepare', prepare)
            world.service.start_batch(preview['batch_token'], preview['batch_digest'], True)
            await asyncio.gather(*list(world.service.tasks))

        asyncio.run(flow())
        assert seen == ['grp']

    def test_the_detail_is_the_bare_text_of_the_error(self, world, monkeypatch):
        items = [world.item()]

        def fail(*args, **kwargs):
            raise KeyError('why')

        _, _, final = world.batch(items, before_wait=lambda: monkeypatch.setattr(world.service, 'prepare', fail))
        assert final['devices'][0]['detail'] == 'why'

    @pytest.mark.parametrize('case', ['differs', 'tunnel'])
    def test_the_batch_checks_speak_for_themselves_in_the_approved_language(self, world, monkeypatch, case):
        texts, real_t, prepare = [], sv.t, world.service.prepare

        def spy(*args, **values):
            texts.append(real_t(*args, **values))
            return texts[-1]

        def then_change(*args, **kwargs):
            result = prepare(*args, **kwargs)
            world.bus.gateway_endpoint['host'] = 'other.invalid'
            return result

        async def flow():
            with using_language('de'):
                preview = world.service.prepare_batch([world.item(parameters=change(world))], 'real')
                if case == 'differs':
                    world.service.batch_reviews[preview['batch_token']]['summaries'][0]['image_sha256'] = 'x'
                else:
                    monkeypatch.setattr(world.service, 'prepare', then_change)
                monkeypatch.setattr(sv, 't', spy)
                started = world.service.start_batch(preview['batch_token'], preview['batch_digest'], True)
            await asyncio.gather(*list(world.service.tasks))
            return world.service.batch_report(started['batch_id'])

        detail = asyncio.run(flow())['devices'][0]['detail']
        assert translated(texts[-1]) and detail == str(texts[-1])
        assert detail != str(sv.tunnel_changed_since_preview_text())


class TestPreviewContent:
    def test_the_preview_lists_table_rebuilds_skipped_fields_and_written_changes(self, world, monkeypatch):
        real_context, real_describe = sv.context_for, world.configuration.describe
        rebuild = {'kind': 'communication_table_rebuild'}

        class Context:
            def __init__(self, inner):
                self.inner = inner

            def candidate(self):
                return {**self.inner.candidate(), 'changes': [{'kind': 'other'}, {}, rebuild],
                        'not_written': [{'text': 'Label'}]}

            def __getattr__(self, name):
                return getattr(self.inner, name)

        def describe(*args, **kwargs):
            result = real_describe(*args, **kwargs)
            result['plan']['edits'] = [{'id': 'a', 'written': False}, {'id': 'b'}, {'id': 'c', 'written': True}]
            return result

        parameters, fingerprint = change(world), world.fingerprint()
        monkeypatch.setattr(sv, 'context_for', lambda *args, **kwargs: Context(real_context(*args, **kwargs)))
        monkeypatch.setattr(world.configuration, 'describe', describe)
        review = world.service.prepare(DEVICE, fingerprint, parameters, 'simulation')
        assert review['communication_changes'] == [rebuild] and review['not_written'] == ['Label']
        assert [edit['id'] for edit in review['changes']] == ['b', 'c']

    def test_an_image_without_changes_or_skipped_fields_lists_none(self, world, monkeypatch):
        real_context = sv.context_for

        class Context:
            def __init__(self, inner):
                self.inner = inner

            def candidate(self):
                image = dict(self.inner.candidate())
                image.pop('changes', None), image.pop('not_written', None)
                return image

            def __getattr__(self, name):
                return getattr(self.inner, name)

        parameters = change(world)
        monkeypatch.setattr(sv, 'context_for', lambda *args, **kwargs: Context(real_context(*args, **kwargs)))
        review = world.prepare(parameters)
        assert review['communication_changes'] == [] and review['not_written'] == []

    def test_the_automatic_choice_gets_the_whole_request(self, world, monkeypatch):
        asked, original = [], world.service._automatic_mode

        def automatic(*args):
            asked.append(args)
            return original(*args)

        monkeypatch.setattr(world.service, '_automatic_mode', automatic)
        parameters = change(world)
        world.prepare(parameters, download_mode='auto')
        assert [(a[0], a[2], a[3], a[4]) for a in asked] == [(DEVICE, parameters, 'simulation', None)]

    def test_every_batch_preview_has_its_own_token(self, world):
        first = world.service.prepare_batch([world.item()], 'simulation')
        second = world.service.prepare_batch([world.item()], 'simulation')
        assert len(first['batch_token']) == 32 and first['batch_token'] != second['batch_token']


class TestJobWiring:
    """What run() hands to the programming job."""

    @pytest.fixture
    def offline(self, world, monkeypatch):
        asked, original = [], world.service.backend

        def backend(context, simulated, *, offline=False):
            asked.append(offline)
            return original(context, simulated, offline=offline)

        monkeypatch.setattr(world.service, 'backend', backend)
        return asked

    def test_the_job_gets_the_guard_the_publisher_and_the_proven_modes(self, world, monkeypatch):
        seen, guarded = {}, []

        class Job:
            def __init__(self, folder, backend, **options):
                seen.update(options, folder=folder)

            async def run(self):
                seen['guard']()
                return {'status': 'simulation_completed'}

        monkeypatch.setattr(sv, 'ProgrammingJob', Job)
        monkeypatch.setattr(world.service, 'partial_evidence', lambda *a, **k: frozenset({'par'}))
        monkeypatch.setattr(world.service, 'guard', guarded.append)
        queued, _ = world.program(change(world))
        assert guarded == [queued['job_id']] and seen['publish'] == world.service.publish
        assert seen['proven_partial_modes'] == {'par'}
        assert seen['folder'] == world.service.folder(queued['job_id'])

    def test_a_basis_changed_before_the_first_write_stops_the_job(self, world):
        world.bus.before_execute = lambda: world.draft_path.write_text('{"changed": 1}')
        _, final = world.program(change(world), 'real')
        assert (final['status'], final['write_attempted']) == ('failed_before_write', False)

    def test_a_normal_run_never_takes_the_offline_backend(self, world, offline):
        async def flow():
            queued = world.confirm(world.prepare(change(world), 'real'))
            world.connected = False
            return queued, await world.service.last_task

        _, final = asyncio.run(flow())
        assert offline == [False] and final['status'] == 'failed_before_write'

    @pytest.mark.parametrize('verified, attempted, expected', [
        (True, True, True), (False, False, True), (False, True, False)])
    def test_a_recovery_is_offline_only_when_nothing_has_to_be_read(self, world, offline, verified, attempted,
                                                                    expected):
        queued, _ = world.program(change(world), 'real')
        folder = world.service.folder(queued['job_id'])
        report = json.loads((folder / 'report.json').read_text())
        report.update(status='delivery_unknown', verified=verified, write_attempted=attempted)
        (folder / 'report.json').write_text(json.dumps(report))
        (folder / 'adapter-journal.json').unlink()
        offline.clear()

        async def flow():
            return await world.service.run(queued['job_id'], recovery=True)

        asyncio.run(flow())
        assert offline == [expected]

    def test_the_proof_of_a_write_is_stored_before_anything_can_fail(self, world):
        folder = world.write_job(JOB, status='delivery_unknown', write_attempted=False, device_id=DEVICE)
        (folder / 'adapter-journal.json').write_text('{"mutations": [1]}')
        final = asyncio.run(world.service.run(JOB, recovery=True))
        assert (final['status'], final['state_uncertain']) == ('delivery_unknown', True)


class TestPublicationSteps:
    @pytest.fixture
    def followed(self, world, monkeypatch):
        """A reconciliation that changes the project."""
        calls = []

        def follow(address, app, snapshot):
            calls.append(address)
            project = copy.deepcopy(world.store.data)
            project['info']['name'] = 'Read back'
            return project, ['followed']

        monkeypatch.setattr(world.service, 'project_after_reading', follow)
        return calls

    def test_nothing_is_replaced_before_the_transaction_commits(self, world, followed, monkeypatch):
        def fail(self):
            raise OSError('disk')

        monkeypatch.setattr(sv.ProjectTransaction, 'commit', fail)

        # the derived cache of the profile is rebuilt on its own; the reading is what the takeover replaces
        def state():
            stored = json.loads(world.configuration.profile_path(DEVICE).read_text())['reading']
            return stored, world.store.path.read_bytes()
        before = state()
        _, final = world.program(change(world), 'real')
        unchanged = before == state()
        assert unchanged and followed == [DEVICE]
        assert final['status'] == 'local_pending' and final['project_changes'] == ['followed']

    def test_the_staged_project_is_saved_like_an_edit_without_touching_the_profiles(self, world, followed,
                                                                                   monkeypatch):
        opened, saved, profiled = [], [], []
        real_open, real_save = sv.ProjectStore.open, sv.ProjectStore.save

        def open_store(path, **options):
            opened.append(options)
            return real_open(path, **options)

        def save(self, action, messages, data=None, meta_update=None):
            saved.append((action, messages, meta_update, data))
            return real_save(self, action, messages, data, meta_update)

        monkeypatch.setattr(sv, 'ProjectStore', SimpleNamespace(open=open_store))
        monkeypatch.setattr(real_open.__self__, 'save', save)
        store = world.configuration.profile_store
        real_with_reading = store.with_reading

        def with_reading(device, record, objects=None):
            profiled.append(objects)
            return real_with_reading(device, record, objects)

        monkeypatch.setattr(store, 'with_reading', with_reading)
        _, final = world.program(change(world), 'real')
        assert final['status'] == 'completed', final.get('error')
        assert opened == [{'profiles_folder': world.store.device_profiles_folder, 'write_profiles': False}]
        [(action, messages, meta, project)] = saved
        assert action == 'reading_reconcile' and messages == ['followed']
        assert meta == sv.settings_update(project, world.store.settings)
        assert profiled == [sv.objects_of(project, DEVICE)]

    def test_a_tunnel_lost_after_the_readback_does_not_stop_the_takeover(self, world):
        publish = world.service.publish

        def lost(job):
            world.connected = False
            publish(job)

        world.service.publish = lost
        _, final = world.program(change(world), 'real')
        assert final['status'] == 'completed', final.get('error')

    def test_a_draft_with_download_options_is_not_the_fulfilled_one(self, world):
        parameters = change(world)

        def save_draft():
            entry = {'fingerprint': 'f', 'parameters': parameters, 'download_options': {'a': '1'}}
            world.configuration.entries = lambda: {DEVICE: copy.deepcopy(entry)}

        world.bus.before_execute = save_draft
        _, final = world.program(parameters, 'real')
        assert final['status'] == 'completed', final.get('error')
        assert DEVICE in json.loads(world.configuration.path.read_text())['devices']

    def test_the_note_of_a_project_that_cannot_follow_names_the_error(self, world):
        app = world.configuration._catalog(DEVICE)[0]
        _, [note] = world.service.project_after_reading(DEVICE, app, {'source_sha256': 'x'})
        assert note.values['error'] is not None


class TestBatchReport:
    @pytest.mark.parametrize('batch_id', ['', 'a' * 31, 'a' * 33, 'g' * 32, 'X' * 32])
    def test_an_invalid_batch_id_is_refused(self, world, batch_id):
        with refused():
            world.service.batch_report(batch_id)

    def test_a_saved_batch_gets_a_time_and_lies_in_the_batch_folder(self, world):
        world.service.save_batch({'batch_id': BATCH, 'status': 'completed'})
        stored = json.loads((world.root / 'programming-jobs' / 'batches' / f'{BATCH}.json').read_text())
        assert datetime.fromisoformat(stored['updated_at']).utcoffset() == timedelta(0)
        assert world.service.batch_report(BATCH) == stored

    @pytest.mark.parametrize('running, last, expected', [
        (True, BATCH, 'running'), (False, BATCH, 'interrupted'), (True, JOB, 'interrupted')])
    def test_only_the_running_batch_stays_running(self, world, running, last, expected):
        world.service.save_batch({'batch_id': BATCH, 'status': 'running'})
        world.service.batch_running, world.service.last_batch = running, last
        assert world.service.batch_report(BATCH)['status'] == expected


class TestClose:
    def test_close_cancels_every_task_and_frees_the_service(self, world):
        async def flow():
            queued = world.confirm(world.prepare(change(world)))
            task = world.service.last_task
            world.service.busy = True
            await world.service.close()
            return queued, task, task.done()

        _, task, ended_with_close = asyncio.run(flow())
        assert ended_with_close and task.cancelled() and not world.service.tasks
        assert world.service.busy is False and world.service.active_job is None

    def test_close_without_tasks(self, world):
        world.service.busy, world.service.active_job = True, JOB
        asyncio.run(world.service.close())
        assert world.service.busy is False and world.service.active_job is None


def test_job_ids_are_random(world):
    first, _ = world.program(change(world))
    second, _ = world.program(change(world))
    assert first['job_id'] != second['job_id'] and uuid.UUID(first['job_id']).version == 4
    assert i18n.catalog('de')
