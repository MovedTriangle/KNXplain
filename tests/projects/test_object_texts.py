"""The values of the text parameters that fill `{{0}}` in object texts."""
import pytest

from configuration.conftest import APP
from downloads.ids import safe_id
from knxplain.projects.model import ProjectModel
from knxplain.projects.object_texts import object_text_values
from projects.parameter_data import (
    FakeConfiguration, FakeStore, device_record, hex_id, object_record, product_file, program, project_raw, ref)

A, B = hex_id(1), hex_id(2)
TEXT_REF = ref(9)
PARAMETERS = ((9, 'T', 'Product name', 'Channel name', 'ChannelName'), (8, 'T', 'Other default', 'Other', 'Other'))


def object_app(*, texts=(1, 2), default_parameter=True):
    """An application whose objects 1 and 2 take their text from the text parameter 9 (default 'Product name')."""
    attributes = {number: f'TextParameterRefId="{TEXT_REF}"' for number in texts}
    return program(PARAMETERS if default_parameter else PARAMETERS[:1], objects=(1, 2, 3), object_attributes=attributes)


def project(*, text='Channel {{0}}', function='', second_text='Channel {{0}}', hardware='Switch Actuator'):
    """Devices A and B (both with the application), each with the objects O-1_R-1 and O-2_R-1 and one without a
    placeholder (O-3_R-1)."""
    devices, objects = [], {}
    for identifier in (A, B):
        ids = [f'{identifier}/O-{n}_R-1' for n in (1, 2, 3)]
        devices.append(device_record(identifier, '1.1.1' if identifier == A else '1.1.2', f'Device {identifier[-1]}',
                                     hardware, objects=ids))
        for n, object_id in enumerate(ids, start=1):
            objects[object_id] = object_record(identifier, n, text if n == 1 else second_text if n == 2 else 'Plain',
                                               write=True)
            objects[object_id]['function_text'] = function if n == 1 else ''
    return ProjectModel(project_raw(devices, objects))


class Configuration(FakeConfiguration):
    """A `ConfigurationDraft` of two devices with the same application. A device that is in `broken` raises its error
    when it is looked up."""

    def __init__(self, app, path, *, draft=None, report=None, broken=None, store_error=None):
        store = FakeStore(report, store_error) if report is not None or store_error is not None else None
        super().__init__(app, path, entries={} if draft is None else {A: {}, B: {}}, described=draft, store=store)
        self.broken = broken or {}

    def _catalog(self, device_id):
        if device_id in self.broken:
            raise self.broken[device_id]
        self.device = {'individual_address': '1.1.1' if device_id == A else '1.1.2', 'device_id': device_id}
        return super()._catalog(device_id)


@pytest.fixture
def path(tmp_path):
    return product_file(tmp_path)


def values(config, model=None, device=None):
    return object_text_values(config, model or project(), device)


class TestWhichObjectsWait:
    def test_an_object_with_the_placeholder_in_its_text_gets_the_default_of_its_parameter(self, path):
        found = values(Configuration(object_app(), path))

        assert found == {f'{A}/O-1_R-1': 'Product name', f'{A}/O-2_R-1': 'Product name',
                         f'{B}/O-1_R-1': 'Product name', f'{B}/O-2_R-1': 'Product name'}

    def test_an_object_without_the_placeholder_is_left_out(self, path):
        assert f'{A}/O-3_R-1' not in values(Configuration(object_app(), path))

    def test_the_placeholder_in_the_function_text_counts_too(self, path):
        model = project(text='Channel', second_text='Channel', function='Switch {{0}}')

        assert set(values(Configuration(object_app(), path), model)) == {f'{A}/O-1_R-1', f'{B}/O-1_R-1'}

    def test_a_placeholder_with_an_inline_default_counts(self, path):
        model = project(text='Channel {{0:fallback}}', second_text='x')

        assert set(values(Configuration(object_app(), path), model)) == {f'{A}/O-1_R-1', f'{B}/O-1_R-1'}

    def test_a_placeholder_that_only_arises_from_joining_text_and_function_does_not_count(self, path):
        model = project(text='Channel {{', second_text='Channel', function='0}}')

        assert values(Configuration(object_app(), path), model) == {}

    def test_other_placeholders_do_not_count(self, path):
        model = project(text='Channel {{ChNo}}', second_text='Channel {{1}}')

        assert values(Configuration(object_app(), path), model) == {}

    def test_a_project_without_placeholders_has_no_values_and_asks_nothing(self, path):
        config = Configuration(object_app(), path)

        assert values(config, project(text='Plain', second_text='Plain')) == {} and config.calls == []

    def test_one_device_can_be_asked_alone(self, path):
        found = values(Configuration(object_app(), path), device=A)

        assert set(found) == {f'{A}/O-1_R-1', f'{A}/O-2_R-1'}

    def test_a_device_without_objects_that_wait_gives_nothing(self, path):
        assert values(Configuration(object_app(), path), device='f' * 32) == {}

    def test_a_dummy_device_is_never_asked(self, path):
        config = Configuration(object_app(), path)

        assert values(config, project(hardware='Dummy')) == {} and config.calls == []

    def test_a_dummy_does_not_stop_the_other_devices(self, path):
        raw = project()._raw
        raw['devices'][B]['hardware_name'] = 'Dummy'

        found = values(Configuration(object_app(), path), ProjectModel(raw))

        assert set(found) == {f'{A}/O-1_R-1', f'{A}/O-2_R-1'}


class TestTheValue:
    def test_the_reading_replaces_the_default(self, path):
        report = {'values': {TEXT_REF: 'Kitchen'}}

        found = values(Configuration(object_app(), path, report=report))

        assert set(found.values()) == {'Kitchen'}

    def test_the_draft_wins_over_the_reading(self, path):
        config = Configuration(object_app(), path, draft={'proposals': {TEXT_REF: 'Hall'}},
                               report={'values': {TEXT_REF: 'Kitchen'}})

        assert set(values(config).values()) == {'Hall'}

    def test_an_empty_text_of_the_draft_is_a_value_and_not_the_default(self, path):
        config = Configuration(object_app(), path, draft={'proposals': {TEXT_REF: ''}})

        assert set(values(config).values()) == {''}

    def test_a_value_that_is_no_text_is_converted(self, path):
        report = {'values': {TEXT_REF: 5}}

        assert set(values(Configuration(object_app(), path, report=report)).values()) == {'5'}

    def test_a_parameter_without_a_default_and_without_a_value_gives_none(self, path):
        app = program(((9, 'T', None, 'Channel name', 'ChannelName'),), objects=(1, 2, 3),
                      object_attributes={1: f'TextParameterRefId="{TEXT_REF}"'})

        found = values(Configuration(app, path))

        assert found == {f'{A}/O-1_R-1': None, f'{B}/O-1_R-1': None}

    def test_an_object_without_a_text_parameter_is_left_out(self, path):
        app = object_app(texts=(1,))

        assert set(values(Configuration(app, path))) == {f'{A}/O-1_R-1', f'{B}/O-1_R-1'}

    def test_the_default_belongs_to_the_text_parameter_of_the_object(self, path):
        app = program(PARAMETERS, objects=(1, 2, 3), object_attributes={1: f'TextParameterRefId="{ref(8)}"',
                                                                        2: f'TextParameterRefId="{TEXT_REF}"'})

        found = values(Configuration(app, path))

        assert found[f'{A}/O-1_R-1'] == 'Other default' and found[f'{A}/O-2_R-1'] == 'Product name'

    def test_an_object_that_the_application_does_not_know_is_left_out(self, path):
        raw = project()._raw
        raw['communication_objects'][f'{A}/O-7_R-1'] = object_record(A, 7, 'Channel {{0}}')
        raw['devices'][A]['communication_object_ids'].append(f'{A}/O-7_R-1')

        found = values(Configuration(object_app(), path), ProjectModel(raw), A)

        assert f'{A}/O-7_R-1' not in found and f'{A}/O-1_R-1' in found

    def test_the_reading_is_asked_for_the_application_of_the_device(self, path):
        config = Configuration(object_app(), path, report={'values': {}})

        values(config)

        assert config.profile_store.apps and all(app is config.app for app in config.profile_store.apps)

    def test_the_object_is_found_by_the_application_id_and_the_local_key(self, path):
        assert object_app().object_ref(f'{APP}_O-1_R-1').text_parameter == TEXT_REF
        assert f'{A}/O-1_R-1' in values(Configuration(object_app(), path))


class TestWhenAProductCannotBeRead:
    @pytest.mark.parametrize('error', [KeyError, ValueError, OSError], ids=safe_id)
    def test_a_device_whose_product_cannot_be_read_has_no_values(self, path, error):
        config = Configuration(object_app(), path, broken={A: error('x')})

        assert set(values(config)) == {f'{B}/O-1_R-1', f'{B}/O-2_R-1'}

    def test_other_errors_are_not_hidden(self, path):
        config = Configuration(object_app(), path, broken={A: RuntimeError('broken')})

        with pytest.raises(RuntimeError):
            values(config)

    def test_a_draft_that_describe_refuses_is_ignored_and_the_reading_counts(self, path):
        config = Configuration(object_app(), path, draft=ValueError('stale'), report={'values': {TEXT_REF: 'Kitchen'}})

        assert set(values(config).values()) == {'Kitchen'}

    @pytest.mark.parametrize('error', [KeyError, TypeError, ValueError, OSError], ids=safe_id)
    def test_a_reading_that_cannot_be_used_leaves_the_default(self, path, error):
        config = Configuration(object_app(), path, store_error=error('x'))

        assert set(values(config).values()) == {'Product name'}

    def test_a_device_that_is_missing_in_the_catalog_has_no_values_and_the_others_are_kept(self, path):
        config = Configuration(object_app(), path, broken={B: KeyError(B)})

        assert set(values(config)) == {f'{A}/O-1_R-1', f'{A}/O-2_R-1'}
