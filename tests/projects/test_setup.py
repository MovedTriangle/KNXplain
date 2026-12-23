"""The state of the guided setup in `meta.settings.setup`: reading a stored entry and the allowed changes."""
import copy

import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.projects.editing import EditError
from knxplain.projects.setup import ALLOWED, NEW_LINK_STARTS, START_MODES, STEPS, STATES, change_setup, setup_state
from projects.storage_data import fresh_caches  # noqa: F401

pytestmark = pytest.mark.usefixtures('fresh_caches')

ALLOWED_CHANGES = (('new', 'running'), ('new', 'declined'), ('running', 'running'), ('running', 'done'),
                   ('running', 'declined'), ('declined', 'running'), ('done', 'running'))
FORBIDDEN_CHANGES = tuple((old, new) for old in STATES for new in STATES if (old, new) not in ALLOWED_CHANGES)
NEW = {'state': 'new', 'step': None, 'start_mode': None}


def meta_with(state, step=None, start_mode=None, **other):
    """A metadata block whose setup entry has the given values. `state` None leaves the entry out."""
    entry = {key: value for key, value in (('state', state), ('step', step), ('start_mode', start_mode))
             if value is not None}
    return {'settings': {**other, **({'setup': entry} if state is not None else {})}}


class TestSetupState:
    def test_a_project_without_an_entry_is_new(self):
        assert setup_state({}) == NEW
        assert setup_state({'settings': {}}) == NEW
        assert setup_state({'settings': None}) == NEW

    @pytest.mark.parametrize('meta', [None, 'text', 5, ()], ids=safe_id)
    def test_a_metadata_block_that_is_no_dict_is_new(self, meta):
        assert setup_state(meta) == NEW

    @pytest.mark.parametrize('entry', ['running', 5, None, (), 'new'], ids=safe_id)
    def test_an_entry_that_is_no_dict_reads_as_new(self, entry):
        assert setup_state({'settings': {'setup': entry}}) == NEW

    @pytest.mark.parametrize('state', ['', 'finished', None, 5])
    def test_an_entry_with_an_unknown_state_reads_as_new_whatever_else_it_holds(self, state):
        meta = {'settings': {'setup': {'state': state, 'step': 'gateway', 'start_mode': 'fresh'}}}

        assert setup_state(meta) == NEW

    def test_a_running_entry_keeps_its_step_and_start_mode(self):
        assert setup_state(meta_with('running', 'search', 'fresh')) == {
            'state': 'running', 'step': 'search', 'start_mode': 'fresh'}

    @pytest.mark.parametrize('step', STEPS)
    def test_every_known_step_is_kept_while_running(self, step):
        assert setup_state(meta_with('running', step))['step'] == step

    def test_an_unknown_step_is_dropped(self):
        assert setup_state(meta_with('running', 'dancing'))['step'] is None

    @pytest.mark.parametrize('state', ['new', 'declined', 'done'])
    def test_only_a_running_setup_has_a_step(self, state):
        assert setup_state(meta_with(state, 'search', 'adopt')) == {'state': state, 'step': None, 'start_mode': 'adopt'}

    @pytest.mark.parametrize('mode', START_MODES)
    def test_every_known_start_mode_is_kept(self, mode):
        assert setup_state(meta_with('done', start_mode=mode))['start_mode'] == mode

    def test_an_unknown_start_mode_is_dropped(self):
        assert setup_state(meta_with('done', start_mode='surprise'))['start_mode'] is None

    def test_a_step_given_as_a_non_text_is_dropped(self):
        meta = {'settings': {'setup': {'state': 'running', 'step': ['gateway'], 'start_mode': ['fresh']}}}

        assert setup_state(meta) == {'state': 'running', 'step': None, 'start_mode': None}


class TestAllowedChanges:
    @pytest.mark.parametrize(('old', 'new'), ALLOWED_CHANGES)
    def test_a_permitted_change_gives_the_wanted_state(self, old, new):
        settings = change_setup(meta_with(old, 'gateway'), {'state': new})

        assert settings['setup']['state'] == new

    @pytest.mark.parametrize(('old', 'new'), FORBIDDEN_CHANGES)
    def test_every_other_change_is_refused_as_a_state_error(self, old, new):
        with refused(EditError) as caught:
            change_setup(meta_with(old, 'gateway'), {'state': new})

        assert caught.value.args[0].source.startswith('Unknown setup state')
        assert caught.value.args[0].values == {'current': old, 'wanted': new}

    def test_the_table_lists_exactly_the_documented_changes(self):
        assert {(old, new) for old, targets in ALLOWED.items() for new in targets} == set(ALLOWED_CHANGES)

    @pytest.mark.parametrize('make', [lambda: {}, lambda: {'state': None}, lambda: {'state': 'bogus'},
                                      lambda: {'state': 5}, lambda: {'step': 'gateway'}],
                             ids=['empty', 'none', 'unknown', 'number', 'step_only'])
    def test_a_missing_or_unknown_wanted_state_is_refused(self, make):
        with refused(EditError) as caught:
            change_setup(meta_with('running', 'gateway'), make())

        assert caught.value.args[0].source.startswith('Unknown setup state')

    def test_a_state_error_wins_over_a_step_error(self):
        with refused(EditError) as caught:
            change_setup(meta_with('new'), {'state': 'done', 'step': 'dancing'})

        assert caught.value.args[0].source.startswith('Unknown setup state')

    def test_an_unknown_step_is_refused_with_its_own_text(self):
        with refused(EditError) as caught:
            change_setup(meta_with('new'), {'state': 'running', 'step': 'dancing'})

        assert caught.value.args[0].source.startswith('Unknown setup step')
        assert caught.value.args[0].values == {'step': 'dancing'}

    def test_a_project_without_an_entry_may_start_the_setup(self):
        assert change_setup({}, {'state': 'running'})['setup']['state'] == 'running'

    def test_a_metadata_block_that_is_broken_counts_as_new(self):
        settings = change_setup({'settings': {'setup': 'broken'}}, {'state': 'declined'})

        assert settings == {'setup': {'state': 'declined'}}


class TestEntry:
    def test_a_running_setup_takes_the_wanted_step(self):
        settings = change_setup(meta_with('running', 'search'), {'state': 'running', 'step': 'adopt'})

        assert settings['setup'] == {'state': 'running', 'step': 'adopt'}

    def test_a_running_setup_without_a_wanted_step_keeps_its_step(self):
        settings = change_setup(meta_with('running', 'search'), {'state': 'running'})

        assert settings['setup']['step'] == 'search'

    def test_a_setup_that_starts_without_a_step_begins_at_the_first_step(self):
        settings = change_setup(meta_with('new'), {'state': 'running'})

        assert settings['setup']['step'] == STEPS[0] == 'gateway'

    @pytest.mark.parametrize('old', ['declined', 'done'])
    def test_a_restart_from_the_settings_begins_at_the_first_step(self, old):
        settings = change_setup(meta_with(old, start_mode='adopt'), {'state': 'running'})

        assert settings['setup'] == {'state': 'running', 'step': 'gateway', 'start_mode': 'adopt'}

    def test_a_wanted_step_is_not_a_step_of_a_state_that_is_not_running(self):
        settings = change_setup(meta_with('running', 'search'), {'state': 'done', 'step': 'adopt'})

        assert 'step' not in settings['setup']

    def test_every_known_step_is_accepted(self):
        for step in STEPS:
            assert change_setup(meta_with('new'), {'state': 'running', 'step': step})['setup']['step'] == step


class TestStartMode:
    def test_a_given_start_mode_is_stored(self):
        settings = change_setup(meta_with('running', 'adopt'), {'state': 'running'}, 'fresh')

        assert settings['setup']['start_mode'] == 'fresh'

    def test_a_given_start_mode_wins_over_the_stored_one(self):
        settings = change_setup(meta_with('running', 'adopt', 'adopt'), {'state': 'running'}, 'relink')

        assert settings['setup']['start_mode'] == 'relink'

    def test_without_a_start_mode_the_stored_one_stays(self):
        settings = change_setup(meta_with('running', 'adopt', 'relink'), {'state': 'done'})

        assert settings['setup']['start_mode'] == 'relink'

    def test_an_empty_start_mode_counts_as_none_given(self):
        settings = change_setup(meta_with('running', 'adopt', 'relink'), {'state': 'done'}, '')

        assert settings['setup']['start_mode'] == 'relink'

    def test_without_any_start_mode_the_entry_has_none(self):
        settings = change_setup(meta_with('running', 'adopt'), {'state': 'done'})

        assert 'start_mode' not in settings['setup']

    def test_the_modes_that_drop_the_links_are_fresh_and_relink(self):
        assert NEW_LINK_STARTS == {'fresh', 'relink'}
        assert NEW_LINK_STARTS < set(START_MODES)


class TestOtherSettings:
    def test_every_other_setting_stays(self):
        meta = meta_with('running', 'gateway', communication={'type': 'ip', 'host': '10.0.0.1'},
                         view={'advanced': True})

        settings = change_setup(meta, {'state': 'done'})

        assert settings['communication'] == {'type': 'ip', 'host': '10.0.0.1'}
        assert settings['view'] == {'advanced': True}
        assert settings['setup'] == {'state': 'done'}

    def test_the_metadata_block_stays_as_it_was(self):
        meta = meta_with('running', 'gateway', language='de')
        before = copy.deepcopy(meta)

        settings = change_setup(meta, {'state': 'done'})

        assert meta == before
        assert settings is not meta['settings']

    def test_a_project_without_settings_gets_only_the_setup_entry(self):
        assert change_setup({}, {'state': 'declined'}) == {'setup': {'state': 'declined'}}
        assert change_setup({'settings': None}, {'state': 'declined'}) == {'setup': {'state': 'declined'}}
