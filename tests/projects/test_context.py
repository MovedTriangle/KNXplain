"""The open project: the model and the store stay in step, and the listeners hear about every change."""
import pytest

from configuration.conftest import refused
from knxplain.projects.context import ProjectContext, ProjectReadOnly
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from projects.storage_data import ACTOR, BUTTON, create, fresh_caches, house  # noqa: F401

pytestmark = pytest.mark.usefixtures('fresh_caches')


def opened(tmp_path):
    store = create(tmp_path)
    return ProjectContext(ProjectModel(store.data), store), store


def renamed(context, name='Renamed'):
    raw = context.model.project_data()
    raw['devices'][ACTOR]['name'] = name
    return raw


class TestEditable:
    def test_a_context_with_a_store_is_editable(self, tmp_path):
        context, _ = opened(tmp_path)

        assert context.editable is True

    def test_a_context_without_a_store_is_read_only(self):
        context = ProjectContext(ProjectModel(house()))

        assert context.editable is False
        assert context.store is None


class TestApply:
    def test_a_change_is_saved_with_its_history_entry(self, tmp_path):
        context, store = opened(tmp_path)

        context.apply('rename', ['one', 'two'], renamed(context))

        saved = ProjectStore.open(store.path).data
        assert saved['devices'][ACTOR]['name'] == 'Renamed'
        assert saved['knxplain']['history'][-1]['action'] == 'rename'
        assert saved['knxplain']['history'][-1]['detail'] == 'one; two'

    def test_the_new_model_is_built_from_the_saved_data_and_returned(self, tmp_path):
        context, store = opened(tmp_path)

        model = context.apply('rename', [], renamed(context))

        assert model is context.model
        assert model.device_name(ACTOR) == 'Renamed'
        assert context.store.data['devices'][ACTOR]['name'] == 'Renamed'

    def test_the_meta_update_reaches_the_file(self, tmp_path):
        context, store = opened(tmp_path)

        context.apply('settings', [], context.model.project_data(), meta_update={'name': 'Other'})

        assert ProjectStore.open(store.path).meta['name'] == 'Other'

    def test_every_listener_gets_the_new_model_in_the_order_of_registration(self, tmp_path):
        context, _ = opened(tmp_path)
        heard = []
        context.on_change(lambda model: heard.append(('first', model)))
        context.on_change(lambda model: heard.append(('second', model)))

        model = context.apply('rename', [], renamed(context))

        assert heard == [('first', model), ('second', model)]

    def test_a_read_only_project_refuses_and_tells_no_listener(self):
        context = ProjectContext(ProjectModel(house()))
        heard = []
        context.on_change(heard.append)

        with refused(ProjectReadOnly):
            context.apply('rename', [], house())

        assert heard == []

    def test_a_project_that_cannot_be_built_is_never_saved(self, tmp_path):
        context, store = opened(tmp_path)
        before = store.path.read_bytes()
        broken = renamed(context)
        # The store accepts it, only the model refuses an object under the key of another device.
        stray = broken['communication_objects'].pop(f'{ACTOR}/O-2_R-1')
        broken['communication_objects'][f'{BUTTON}/O-9'] = stray
        broken['devices'][ACTOR]['communication_object_ids'] = [f'{ACTOR}/O-1_R-1', f'{BUTTON}/O-9']
        broken['group_addresses']['1/1/11']['communication_object_ids'] = [f'{BUTTON}/O-9']
        broken['function_units'] = {}
        heard = []
        context.on_change(heard.append)

        with pytest.raises(ValueError):
            context.apply('rename', [], broken)

        assert store.path.read_bytes() == before
        assert heard == []
        assert context.model.device_name(ACTOR) == 'Actor'


class TestReload:
    def test_the_data_on_disk_replace_the_model_and_the_store_data(self, tmp_path):
        context, store = opened(tmp_path)
        other = ProjectStore.open(store.path)
        raw = other.data
        raw['devices'][ACTOR]['name'] = 'From disk'
        other.save('rename', [], data=raw)

        model = context.reload()

        assert model is context.model
        assert model.device_name(ACTOR) == 'From disk'
        assert context.store.data['devices'][ACTOR]['name'] == 'From disk'

    def test_reloading_creates_no_history_entry(self, tmp_path):
        context, store = opened(tmp_path)
        before = len(ProjectStore.open(store.path).meta['history'])

        context.reload()

        assert len(ProjectStore.open(store.path).meta['history']) == before

    def test_the_hook_runs_before_the_listeners_with_the_new_model(self, tmp_path):
        context, _ = opened(tmp_path)
        order = []
        context.on_change(lambda model: order.append('listener'))

        model = context.reload(lambda new: order.append(('hook', new)))

        assert order == [('hook', model), 'listener']

    def test_without_a_hook_the_listeners_still_run(self, tmp_path):
        context, _ = opened(tmp_path)
        heard = []
        context.on_change(heard.append)

        model = context.reload()

        assert heard == [model]

    def test_a_read_only_project_cannot_be_reloaded(self):
        context = ProjectContext(ProjectModel(house()))

        with refused(ProjectReadOnly):
            context.reload()
