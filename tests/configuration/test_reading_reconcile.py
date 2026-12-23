"""The step of a stored device reading on the project: objects, links and flags follow the device.

The stores of `devices/` and `projects/` have their own tests. Here they are replaced by recorders, so the tests check
which of them runs, with which arguments, in which order, and how the notes are put together.
"""
import pytest

from configuration.conftest import make_app
from knxplain.configuration import reading_reconcile
from knxplain.configuration.reading_reconcile import _resets_unlinked, reconcile_project_with_reading

RAW = {'project': 'raw'}
ADDRESS = '1.1.7'
VALUES = {'p': '1'}


class Collaborators:
    """Recorders for the four collaborators. Every step returns a project that names the step, so the chain shows."""

    def __init__(self, monkeypatch, objects_notes=('object note',), link_notes=('link note',),
                 flag_notes=('flag note',), captured=None):
        self.calls = []
        self.captured = {1: {'read': True}} if captured is None else captured
        self.objects_notes, self.link_notes, self.flag_notes = objects_notes, link_notes, flag_notes
        monkeypatch.setattr(reading_reconcile, 'reconcile_objects', self.reconcile_objects)
        monkeypatch.setattr(reading_reconcile, 'sync_links_from_device', self.sync_links_from_device)
        monkeypatch.setattr(reading_reconcile, 'captured_object_flags', self.captured_object_flags)
        monkeypatch.setattr(reading_reconcile, 'reconcile_flag_changes', self.reconcile_flag_changes)
        monkeypatch.setattr(reading_reconcile, 'fixed_flags', lambda app: 'fixed flags')
        monkeypatch.setattr(reading_reconcile, '_resets_unlinked', lambda app: 'resets')

    def reconcile_objects(self, *args):
        self.calls.append(('objects', *args))
        return {'step': 'objects'}, list(self.objects_notes)

    def sync_links_from_device(self, *args):
        self.calls.append(('links', *args))
        return {'step': 'links'}, list(self.link_notes)

    def captured_object_flags(self, *args):
        self.calls.append(('captured', *args))
        return self.captured

    def reconcile_flag_changes(self, *args):
        self.calls.append(('flags', *args))
        return {'step': 'flags'}, list(self.flag_notes)

    def names(self):
        return [call[0] for call in self.calls]

    def call(self, name):
        return next(call[1:] for call in self.calls if call[0] == name)


@pytest.fixture
def app():
    return make_app()


def reconcile(app, snapshot):
    return reconcile_project_with_reading(RAW, ADDRESS, app, snapshot, VALUES)


class TestObjects:
    def test_the_objects_are_reconciled_first_with_the_project_the_device_and_the_values(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)

        reconcile(app, {'tables': {'links': [[1, '1/0/1']]}})

        assert steps.names()[0] == 'objects'
        assert steps.call('objects') == (RAW, ADDRESS, app, VALUES, {1})

    @pytest.mark.parametrize('snapshot', [{}, {'tables': None}, {'tables': {}}, {'tables': {'layout': 'memory'}}])
    def test_a_reading_without_tables_has_no_link_evidence(self, monkeypatch, app, snapshot):
        steps = Collaborators(monkeypatch, captured=None)

        reconcile(app, snapshot)

        assert steps.call('objects')[4] is None
        assert 'links' not in steps.names()

    def test_the_linked_objects_are_the_numbers_of_the_captured_links(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)

        reconcile(app, {'tables': {'links': [[3, '1/0/1'], [3, '1/0/2'], [1, '1/0/2']]}})

        assert steps.call('objects')[4] == {1, 3}

    def test_a_reading_with_an_empty_link_list_links_no_object(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)

        reconcile(app, {'tables': {'links': []}})

        assert steps.call('objects')[4] == set()
        assert steps.call('links') == ({'step': 'objects'}, ADDRESS, app, VALUES, set())


class TestLinks:
    def test_the_links_follow_the_device_on_the_project_after_the_objects(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)

        reconcile(app, {'tables': {'links': [[3, '1/0/1'], [1, '1/0/2'], [1, '1/0/2']]}})

        assert steps.call('links') == ({'step': 'objects'}, ADDRESS, app, VALUES, {(3, '1/0/1'), (1, '1/0/2')})

    def test_the_captured_links_are_handed_on_as_hashable_pairs(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)

        reconcile(app, {'tables': {'links': [[3, '1/0/1']]}})

        assert steps.call('links')[4] == {(3, '1/0/1')} and isinstance(next(iter(steps.call('links')[4])), tuple)

    def test_without_links_the_links_of_the_project_stay(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)

        reconcile(app, {'tables': {}})

        assert 'links' not in steps.names()


class TestFlags:
    def test_the_flags_follow_the_captured_object_table_after_the_links(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)
        snapshot = {'tables': {'links': [[1, '1/0/1']]}}

        reconcile(app, snapshot)

        assert steps.names() == ['objects', 'links', 'captured', 'flags']
        assert steps.call('captured') == (app, snapshot)
        assert steps.call('flags') == ({'step': 'links'}, ADDRESS, {1: {'read': True}}, 'fixed flags', 'resets')

    def test_a_reading_without_usable_object_table_leaves_the_flags_of_the_project_alone(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)
        steps.captured = None

        project, notes = reconcile(app, {'tables': {'links': [[1, '1/0/1']]}})

        assert 'flags' not in steps.names()
        assert project == {'step': 'links'} and notes == ['object note', 'link note']

    def test_an_empty_captured_object_table_still_reconciles_the_flags(self, monkeypatch, app):
        steps = Collaborators(monkeypatch, captured={})

        project, _ = reconcile(app, {'tables': {}})

        assert steps.call('flags')[2] == {} and project == {'step': 'flags'}

    def test_the_flags_follow_the_objects_when_there_are_no_links(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)

        reconcile(app, {'tables': {}})

        assert steps.call('flags')[0] == {'step': 'objects'}

    def test_the_fixed_flags_come_from_the_mask_of_the_application(self, monkeypatch):
        steps = Collaborators(monkeypatch)
        monkeypatch.setattr(reading_reconcile, 'fixed_flags', lambda app: ('fixed', app.mask_version))

        reconcile(make_app('MV-0020'), {'tables': {}})

        assert steps.call('flags')[3] == ('fixed', 0x0020)


class TestResult:
    def test_the_result_is_the_last_project_and_the_notes_of_the_three_steps_in_order(self, monkeypatch, app):
        Collaborators(monkeypatch)

        project, notes = reconcile(app, {'tables': {'links': [[1, '1/0/1']]}})

        assert project == {'step': 'flags'}
        assert notes == ['object note', 'link note', 'flag note']

    def test_a_step_without_notes_adds_none(self, monkeypatch, app):
        Collaborators(monkeypatch, objects_notes=(), link_notes=(), flag_notes=('flag note',))

        assert reconcile(app, {'tables': {'links': []}})[1] == ['flag note']

    def test_without_any_step_after_the_objects_the_object_notes_are_the_result(self, monkeypatch, app):
        steps = Collaborators(monkeypatch)
        steps.captured = None

        project, notes = reconcile(app, {})

        assert project == {'step': 'objects'} and notes == ['object note']

    def test_the_given_project_is_not_changed(self, monkeypatch, app):
        Collaborators(monkeypatch)
        before = dict(RAW)

        reconcile(app, {'tables': {'links': []}})

        assert RAW == before


class TestResetsUnlinked:
    def test_an_application_without_ex_factory_image_resets_unlinked_objects(self):
        assert _resets_unlinked(make_app()) is True

    def test_an_application_with_an_ex_factory_image_does_not(self):
        app = make_app()
        app.has_ex_factory_image = True

        assert _resets_unlinked(app) is False

    def test_the_real_rule_is_used_for_the_flags(self, monkeypatch):
        steps = Collaborators(monkeypatch)
        monkeypatch.setattr(reading_reconcile, '_resets_unlinked', _resets_unlinked)
        app = make_app()
        app.has_ex_factory_image = True

        reconcile(app, {'tables': {}})

        assert steps.call('flags')[4] is False
