"""The projects of this installation: finding, listing, creating and importing them, all in `tmp_path`."""
import json

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.projects import catalog
from knxplain.projects.catalog import (
    MAX_IMPORT_BYTES, PROJECT_FILE, ProjectNotFound, _empty_project, _free_slug, _slugify, create_project,
    import_file, import_folder, list_projects, project_file)
from knxplain.projects.details import ADDRESS_FIELDS
from knxplain.projects.editing import EditError
from knxplain.projects.format import read_project
from knxplain.projects.function_templates import trades
from knxplain.projects.storage import ProjectStore
from projects.storage_data import ACTOR, create, fresh_caches, house  # noqa: F401

pytestmark = pytest.mark.usefixtures('fresh_caches')

NO_ADDRESS = dict.fromkeys(ADDRESS_FIELDS, '')


def write_project(projects_dir, slug, document, *, text=None):
    folder = projects_dir / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / PROJECT_FILE).write_text(text if text is not None else json.dumps(document), encoding='utf-8')
    return folder


def seed(tmp_path, name='Seed'):
    """A real project file in its own folder, with the device profiles next to it."""
    store = ProjectStore.create(tmp_path / 'seed' / PROJECT_FILE, house(), name)
    return store.path.parent


def slugs(projects_dir):
    return sorted(entry.name for entry in projects_dir.iterdir())


class TestProjectFile:
    def test_the_project_file_of_an_existing_folder_is_found(self, tmp_path):
        write_project(tmp_path, 'haus', {})

        assert project_file(tmp_path, 'haus') == tmp_path / 'haus' / PROJECT_FILE

    def test_the_slug_may_hold_dots_dashes_and_underscores(self, tmp_path):
        write_project(tmp_path, '_a.b-c_1', {})

        assert project_file(tmp_path, '_a.b-c_1').parent.name == '_a.b-c_1'

    def test_a_slug_of_100_characters_is_found_and_one_of_101_is_not(self, tmp_path):
        write_project(tmp_path, 'a' * 100, {})
        write_project(tmp_path, 'b' * 101, {})

        assert project_file(tmp_path, 'a' * 100).parent.name == 'a' * 100
        with refused(ProjectNotFound):
            project_file(tmp_path, 'b' * 101)

    @pytest.mark.parametrize('slug', ['..', '.', '', '../haus', 'haus/', 'haus/..', '-haus', '.haus', 'haus ',
                                      'haus.\n', 'ha us', 'Haus', 'HAUS', 'haus.', 'ha\x00us'], ids=safe_id)
    def test_a_name_that_is_not_exactly_the_name_of_a_folder_is_not_found(self, tmp_path, slug):
        write_project(tmp_path, 'haus', {})

        with refused(ProjectNotFound):
            project_file(tmp_path, slug)

    def test_another_letter_case_is_not_found_even_on_a_case_insensitive_disk(self, tmp_path):
        write_project(tmp_path, 'Haus', {})

        with refused(ProjectNotFound):
            project_file(tmp_path, 'haus')
        assert project_file(tmp_path, 'Haus').parent.name == 'Haus'

    def test_a_folder_without_a_project_file_is_not_found(self, tmp_path):
        (tmp_path / 'empty').mkdir()

        with refused(ProjectNotFound):
            project_file(tmp_path, 'empty')

    def test_a_project_file_that_is_a_folder_is_not_found(self, tmp_path):
        (tmp_path / 'odd' / PROJECT_FILE).mkdir(parents=True)

        with refused(ProjectNotFound):
            project_file(tmp_path, 'odd')

    def test_a_plain_file_with_the_name_of_a_project_is_not_found(self, tmp_path):
        (tmp_path / 'file').write_text('x')

        with refused(ProjectNotFound):
            project_file(tmp_path, 'file')

    def test_a_missing_projects_folder_finds_nothing(self, tmp_path):
        with refused(ProjectNotFound):
            project_file(tmp_path / 'nowhere', 'haus')

    def test_the_refusal_is_an_edit_error(self):
        assert issubclass(ProjectNotFound, EditError)


class TestListProjects:
    def test_a_missing_projects_folder_lists_nothing(self, tmp_path):
        assert list_projects(tmp_path / 'nowhere') == []

    def test_a_file_instead_of_the_projects_folder_lists_nothing(self, tmp_path):
        (tmp_path / 'file').write_text('x')

        assert list_projects(tmp_path / 'file') == []

    def test_a_native_project_shows_its_name_time_devices_and_address(self, tmp_path):
        document = {'metadata': {'name': 'Home', 'modified': '2026-01-02T03:04:05+00:00',
                                 'extensions': {'address': {'street': 'Main 1', 'city': 'Town', 'planet': 'Mars'}}},
                    'info': {'name': 'Info name'}, 'devices': {'a': {}, 'b': {}}}
        write_project(tmp_path, 'home', document)

        assert list_projects(tmp_path) == [{
            'slug': 'home', 'name': 'Home', 'modified': '2026-01-02T03:04:05+00:00', 'devices': 2,
            'address': {'street': 'Main 1', 'postal_code': '', 'city': 'Town', 'country': ''}}]

    def test_a_project_in_the_data_model_form_shows_its_metadata(self, tmp_path):
        document = {'knxplain': {'name': 'Model', 'modified': 'm', 'address': {'country': 'Utopia'}},
                    'devices': {'a': {}}}
        write_project(tmp_path, 'model', document)

        project = list_projects(tmp_path)[0]

        assert project['name'] == 'Model' and project['modified'] == 'm' and project['devices'] == 1
        assert project['address'] == {**NO_ADDRESS, 'country': 'Utopia'}

    def test_the_address_of_the_metadata_wins_over_the_one_in_the_extensions(self, tmp_path):
        document = {'metadata': {'address': {'city': 'Direct'}, 'extensions': {'address': {'city': 'Extension'}}}}
        write_project(tmp_path, 'p', document)

        assert list_projects(tmp_path)[0]['address']['city'] == 'Direct'

    def test_the_native_metadata_win_over_the_model_form(self, tmp_path):
        write_project(tmp_path, 'p', {'metadata': {'name': 'Native'}, 'knxplain': {'name': 'Model'}})

        assert list_projects(tmp_path)[0]['name'] == 'Native'

    def test_a_project_without_a_name_in_its_metadata_takes_the_name_of_its_info(self, tmp_path):
        write_project(tmp_path, 'p', {'metadata': {}, 'info': {'name': 'From info'}})

        assert list_projects(tmp_path)[0]['name'] == 'From info'

    def test_a_project_without_any_name_takes_its_slug(self, tmp_path):
        write_project(tmp_path, 'plain', {})
        write_project(tmp_path, 'blank', {'metadata': {'name': ''}, 'info': {'name': ''}})

        assert [project['name'] for project in list_projects(tmp_path)] == ['blank', 'plain']

    @pytest.mark.parametrize('document', [None, 0, '', ()], ids=safe_id)
    def test_an_empty_part_of_a_document_counts_as_missing(self, tmp_path, document):
        write_project(tmp_path, 'p', {'metadata': document, 'info': document, 'devices': document,
                                      'knxplain': document})

        project = list_projects(tmp_path)[0]

        assert project == {'slug': 'p', 'name': 'p', 'modified': '', 'devices': 0, 'address': NO_ADDRESS}

    def test_an_address_in_the_metadata_that_is_not_a_dict_is_ignored_for_the_extensions(self, tmp_path):
        write_project(tmp_path, 'p', {'metadata': {'address': None, 'extensions': {'address': {'city': 'Ext'}}}})

        assert list_projects(tmp_path)[0]['address']['city'] == 'Ext'

    def test_empty_extensions_give_no_address(self, tmp_path):
        write_project(tmp_path, 'p', {'metadata': {'extensions': None}})

        assert list_projects(tmp_path)[0]['address'] == NO_ADDRESS

    def test_the_projects_are_sorted_by_name_without_regard_to_case(self, tmp_path):
        for slug, name in (('one', 'beta'), ('two', 'Alpha'), ('three', 'Gamma'), ('four', 'alpha2')):
            write_project(tmp_path, slug, {'metadata': {'name': name}})

        assert [project['name'] for project in list_projects(tmp_path)] == ['Alpha', 'alpha2', 'beta', 'Gamma']

    @pytest.mark.parametrize('text', ['{broken', '', '[]', '5', 'null', '"text"'], ids=safe_id)
    def test_a_file_that_cannot_be_read_is_listed_with_an_error(self, tmp_path, text):
        write_project(tmp_path, 'bad', None, text=text)

        (project,) = list_projects(tmp_path)

        assert project['slug'] == 'bad' and project['name'] == 'bad' and project['modified'] == ''
        assert project['devices'] == 0 and project['address'] == NO_ADDRESS
        assert translated(project['error'])

    def test_a_file_in_another_encoding_is_listed_with_an_error(self, tmp_path):
        folder = tmp_path / 'latin'
        folder.mkdir()
        (folder / PROJECT_FILE).write_bytes('{"metadata": {"name": "M\xfc"}}'.encode('latin-1'))

        assert 'error' in list_projects(tmp_path)[0]

    def test_a_project_file_that_is_a_folder_is_listed_with_an_error(self, tmp_path):
        (tmp_path / 'odd' / PROJECT_FILE).mkdir(parents=True)

        assert 'error' in list_projects(tmp_path)[0]

    def test_a_project_that_can_be_read_has_no_error_entry(self, tmp_path):
        write_project(tmp_path, 'ok', {})

        assert 'error' not in list_projects(tmp_path)[0]

    def test_a_bad_project_does_not_hide_the_good_ones(self, tmp_path):
        write_project(tmp_path, 'bad', None, text='{')
        write_project(tmp_path, 'good', {'metadata': {'name': 'Good'}})

        assert [project['slug'] for project in list_projects(tmp_path)] == ['bad', 'good']

    @pytest.mark.parametrize('slug', ['.hidden', '-dash', 'with space', 'a' * 101, 'umlaut-\u00e4'], ids=safe_id)
    def test_a_folder_that_could_not_be_opened_by_name_is_not_listed(self, tmp_path, slug):
        write_project(tmp_path, slug, {})
        write_project(tmp_path, 'fine', {})

        assert [project['slug'] for project in list_projects(tmp_path)] == ['fine']

    def test_a_slug_of_100_characters_is_listed(self, tmp_path):
        write_project(tmp_path, 'a' * 100, {})

        assert [project['slug'] for project in list_projects(tmp_path)] == ['a' * 100]

    def test_folders_without_a_project_file_and_files_are_not_listed(self, tmp_path):
        (tmp_path / 'empty').mkdir()
        (tmp_path / 'file.txt').write_text('x')
        write_project(tmp_path, 'real', {})

        assert [project['slug'] for project in list_projects(tmp_path)] == ['real']

    def test_a_project_file_two_levels_down_is_not_listed(self, tmp_path):
        write_project(tmp_path / 'outer', 'inner', {})

        assert list_projects(tmp_path) == []

    def test_every_project_has_all_four_address_fields_in_order(self, tmp_path):
        write_project(tmp_path, 'p', {'metadata': {'address': {'country': 'a', 'street': 'b'}}})

        assert list(list_projects(tmp_path)[0]['address']) == list(ADDRESS_FIELDS)


class TestSlugify:
    @pytest.mark.parametrize(('name', 'slug'), [
        ('Haus', 'haus'), ('My House', 'my-house'), ('  Many   Blanks ', 'many-blanks'),
        ('Mueller', 'mueller'), ('M\u00fcller Stra\u00dfe', 'mueller-strasse'), ('\u00c4\u00d6\u00dc', 'aeoeue'),
        ('\u00e4\u00f6\u00fc\u00df', 'aeoeuess'), ('Caf\u00e9', 'cafe'), ('a--b', 'a-b'), ('--a--', 'a'),
        ('House #1 (new)', 'house-1-new'), ('A1', 'a1'), ('Ab_Cd', 'ab-cd'),
        ('\u65e5\u672c', 'projekt'), ('', 'projekt'), ('!!!', 'projekt')], ids=safe_id)
    def test_a_name_becomes_a_plain_folder_name(self, name, slug):
        assert _slugify(name) == slug

    def test_a_long_name_is_cut_to_60_characters(self):
        assert _slugify('a' * 59) == 'a' * 59
        assert _slugify('a' * 60) == 'a' * 60
        assert _slugify('a' * 61) == 'a' * 60
        assert _slugify('a' * 200) == 'a' * 60

    def test_every_slug_is_accepted_by_the_lookup(self):
        for name in ('x', 'M\u00fcller', '!!!', 'a' * 200):
            assert catalog.SLUG.fullmatch(_slugify(name))


class TestFreeSlug:
    def test_a_free_name_is_used_as_it_is(self, tmp_path):
        assert _free_slug(tmp_path, 'My House') == 'my-house'

    def test_a_taken_name_gets_the_number_two(self, tmp_path):
        (tmp_path / 'my-house').mkdir()

        assert _free_slug(tmp_path, 'My House') == 'my-house-2'

    def test_the_number_goes_up_until_a_name_is_free(self, tmp_path):
        for slug in ('my-house', 'my-house-2', 'my-house-3'):
            (tmp_path / slug).mkdir()

        assert _free_slug(tmp_path, 'My House') == 'my-house-4'

    def test_a_gap_in_the_numbers_is_used(self, tmp_path):
        for slug in ('x', 'x-3'):
            (tmp_path / slug).mkdir()

        assert _free_slug(tmp_path, 'x') == 'x-2'

    def test_a_file_with_the_name_blocks_it_too(self, tmp_path):
        (tmp_path / 'x').write_text('x')

        assert _free_slug(tmp_path, 'x') == 'x-2'


class TestEmptyProject:
    def test_the_project_has_its_name_and_no_content(self):
        raw = _empty_project('Home')

        assert raw['info'] == {'name': 'Home', 'group_address_style': 'ThreeLevel'}
        for key in ('devices', 'communication_objects', 'group_addresses', 'locations', 'function_units'):
            assert raw[key] == {}

    def test_every_trade_has_a_main_range_with_a_cross_area_middle_range(self):
        raw = _empty_project('Home')

        assert list(raw['group_ranges']) == [str(trade) for trade in trades()]
        for trade, label in trades().items():
            main = raw['group_ranges'][str(trade)]
            assert main['name'] == label
            assert list(main['group_ranges']) == [f'{trade}/7']
            middle = main['group_ranges'][f'{trade}/7']
            assert translated(middle['name']) and middle['name'].source == 'Cross-area'
            assert middle['group_ranges'] == {}

    def test_the_addressing_scheme_and_the_function_groups_are_the_defaults(self):
        raw = _empty_project('Home')

        assert raw['addressing'] == {'scheme': 'trade-area-function', 'version': 1, 'areas': {}}
        assert sorted(group['main_group'] for group in raw['function_groups'].values()) == sorted(trades())

    def test_two_projects_share_no_data(self):
        first, second = _empty_project('a'), _empty_project('b')

        first['group_ranges']['0']['name'] = 'changed'

        assert second['group_ranges']['0']['name'] == trades()[0]


class TestCreateProject:
    def test_a_new_project_can_be_read_back_with_its_name(self, tmp_path):
        slug = create_project(tmp_path, 'My House')

        assert slug == 'my-house'
        raw = read_project(tmp_path / slug / PROJECT_FILE)
        assert raw['knxplain']['name'] == 'My House' and raw['info']['name'] == 'My House'
        assert raw['devices'] == {} and raw['group_addresses'] == {}

    def test_the_project_has_its_folders_and_a_history_entry(self, tmp_path):
        slug = create_project(tmp_path, 'My House')

        assert (tmp_path / slug / 'product-data').is_dir() and (tmp_path / slug / 'device-profiles').is_dir()
        history = read_project(tmp_path / slug / PROJECT_FILE)['knxplain']['history']
        assert [entry['action'] for entry in history] == ['create']
        assert read_project(tmp_path / slug / PROJECT_FILE)['knxplain']['sources'] == []

    def test_the_name_is_cleaned(self, tmp_path):
        slug = create_project(tmp_path, '  Big    House  ')

        assert read_project(tmp_path / slug / PROJECT_FILE)['knxplain']['name'] == 'Big House'

    def test_the_projects_folder_is_created_when_it_is_missing(self, tmp_path):
        slug = create_project(tmp_path / 'new' / 'folder', 'x')

        assert (tmp_path / 'new' / 'folder' / slug / PROJECT_FILE).is_file()

    def test_the_same_name_twice_gives_two_projects(self, tmp_path):
        first, second = create_project(tmp_path, 'House'), create_project(tmp_path, 'House')

        assert (first, second) == ('house', 'house-2')
        assert sorted(project['slug'] for project in list_projects(tmp_path)) == ['house', 'house-2']

    @pytest.mark.parametrize('name', ['', '   ', 'a' * 121], ids=safe_id)
    def test_an_invalid_name_is_refused_and_creates_nothing(self, tmp_path, name):
        with refused(EditError):
            create_project(tmp_path, name)

        assert list(tmp_path.iterdir()) == []

    def test_a_new_project_is_found_by_its_slug(self, tmp_path):
        slug = create_project(tmp_path, 'Found')

        assert project_file(tmp_path, slug) == tmp_path / slug / PROJECT_FILE


class TestImportFile:
    def test_a_project_file_becomes_a_new_project_with_the_name_of_the_project(self, tmp_path):
        content = (create(tmp_path / 'src', name='Imported House').path).read_bytes()
        target = tmp_path / 'projects'

        slug = import_file(target, content)

        assert slug == 'imported-house'
        assert (target / slug / PROJECT_FILE).read_bytes() == content
        assert (target / slug / 'product-data').is_dir() and (target / slug / 'device-profiles').is_dir()

    @staticmethod
    def renamed(tmp_path, meta_name, info_name):
        document = json.loads(create(tmp_path / 'src').path.read_text(encoding='utf-8'))
        document['metadata']['name'], document['info']['name'] = meta_name, info_name
        return json.dumps(document).encode('utf-8')

    def test_the_folder_is_named_after_the_name_in_the_metadata(self, tmp_path):
        content = self.renamed(tmp_path, 'From meta', 'From info')

        assert import_file(tmp_path / 'p', content) == 'from-meta'

    def test_without_a_name_in_the_metadata_the_name_of_the_info_is_used(self, tmp_path):
        content = self.renamed(tmp_path, '', 'From info')

        assert import_file(tmp_path / 'p', content) == 'from-info'

    def test_a_project_without_any_name_is_called_an_imported_project(self, tmp_path):
        content = self.renamed(tmp_path, '', '')

        assert import_file(tmp_path / 'p', content) == 'imported-project'

    def test_the_imported_project_can_be_opened_and_keeps_its_devices(self, tmp_path):
        content = create(tmp_path / 'src').path.read_bytes()

        slug = import_file(tmp_path / 'projects', content)

        assert ACTOR in ProjectStore.open(tmp_path / 'projects' / slug / PROJECT_FILE).data['devices']

    def test_a_name_that_is_taken_gets_a_number(self, tmp_path):
        content = create(tmp_path / 'src', name='Same').path.read_bytes()

        first, second = import_file(tmp_path / 'p', content), import_file(tmp_path / 'p', content)

        assert (first, second) == ('same', 'same-2')

    def test_nothing_but_the_project_file_is_taken_over(self, tmp_path):
        source = create(tmp_path / 'src').path
        (source.parent / 'notes.txt').write_text('x')

        slug = import_file(tmp_path / 'p', source.read_bytes())

        assert not (tmp_path / 'p' / slug / 'notes.txt').exists()
        assert not any((tmp_path / 'p' / slug / 'device-profiles').iterdir())

    @pytest.mark.parametrize('content', [b'', b'{', b'[]', b'{}', b'\xff\xfe', b'{"format": "knxplain-project"}'],
                             ids=safe_id)
    def test_content_that_is_no_project_is_refused_and_leaves_no_folder(self, tmp_path, content):
        (tmp_path / 'p').mkdir()

        with refused(EditError) as caught:
            import_file(tmp_path / 'p', content)

        assert caught.value.args[0].source.startswith('This is not a readable')
        assert list((tmp_path / 'p').iterdir()) == []

    def test_an_old_project_format_is_refused(self, tmp_path):
        content = json.dumps({'format': 'knxplain-project', 'schema_version': 5}).encode()

        with refused(EditError):
            import_file(tmp_path / 'p', content)

        assert not (tmp_path / 'p').exists()

    def test_the_limit_is_fifty_mebibytes(self):
        assert MAX_IMPORT_BYTES == 50 * 1024 * 1024

    def test_a_file_above_the_limit_is_refused_before_it_is_read(self, tmp_path, monkeypatch):
        monkeypatch.setattr(catalog, 'MAX_IMPORT_BYTES', 100)

        with refused(EditError) as caught:
            import_file(tmp_path / 'p', b'x' * 101)

        assert caught.value.args[0].source.startswith('The file is too large')
        assert not (tmp_path / 'p').exists()

    def test_a_file_of_exactly_the_limit_is_still_looked_at(self, tmp_path, monkeypatch):
        monkeypatch.setattr(catalog, 'MAX_IMPORT_BYTES', 100)

        with refused(EditError) as caught:
            import_file(tmp_path / 'p', b'x' * 100)

        assert caught.value.args[0].source.startswith('This is not a readable')

    def test_a_valid_file_larger_than_the_limit_is_refused_as_too_large(self, tmp_path, monkeypatch):
        content = create(tmp_path / 'src').path.read_bytes()
        monkeypatch.setattr(catalog, 'MAX_IMPORT_BYTES', len(content) - 1)

        with refused(EditError) as caught:
            import_file(tmp_path / 'p', content)

        assert caught.value.args[0].source.startswith('The file is too large')

    def test_a_valid_file_of_exactly_the_limit_is_imported(self, tmp_path, monkeypatch):
        content = create(tmp_path / 'src').path.read_bytes()
        monkeypatch.setattr(catalog, 'MAX_IMPORT_BYTES', len(content))

        assert import_file(tmp_path / 'p', content) == 'house'


class TestImportFolder:
    def test_a_project_folder_is_copied_with_its_profiles_but_without_backups(self, tmp_path):
        source = seed(tmp_path, 'Seed House')
        (source / 'backups').mkdir()
        (source / 'backups' / 'project-1.json').write_text('{}')
        (source / 'scan.json').write_text('{}')
        projects = tmp_path / 'projects'

        slug = import_folder(projects, source)

        copied = projects / slug
        assert slug == 'seed-house'
        assert (copied / PROJECT_FILE).read_bytes() == (source / PROJECT_FILE).read_bytes()
        assert (copied / 'scan.json').is_file()
        assert sorted(p.name for p in (copied / 'device-profiles').iterdir()) == sorted(
            p.name for p in (source / 'device-profiles').iterdir())
        assert not (copied / 'backups').exists()

    def test_temporary_files_are_not_copied_at_any_depth(self, tmp_path):
        source = seed(tmp_path)
        (source / 'project.tmp').write_text('x')
        (source / 'product-data' / 'upload.tmp').write_text('x')
        (source / 'product-data' / 'keep.knxprod').write_text('x')

        slug = import_folder(tmp_path / 'projects', source)

        copied = tmp_path / 'projects' / slug
        assert not (copied / 'project.tmp').exists() and not (copied / 'product-data' / 'upload.tmp').exists()
        assert (copied / 'product-data' / 'keep.knxprod').is_file()

    def test_the_folders_of_a_project_exist_after_the_import(self, tmp_path):
        source = seed(tmp_path)
        (source / 'product-data').rmdir()

        slug = import_folder(tmp_path / 'projects', source)

        assert (tmp_path / 'projects' / slug / 'product-data').is_dir()

    def test_the_source_stays_as_it_was(self, tmp_path):
        source = seed(tmp_path)
        before = sorted(str(p.relative_to(source)) for p in source.rglob('*'))

        import_folder(tmp_path / 'projects', source)

        assert sorted(str(p.relative_to(source)) for p in source.rglob('*')) == before

    def test_the_same_folder_twice_gives_two_projects(self, tmp_path):
        source = seed(tmp_path, 'Twice')

        first, second = import_folder(tmp_path / 'p', source), import_folder(tmp_path / 'p', source)

        assert (first, second) == ('twice', 'twice-2')

    def test_a_home_folder_in_the_path_is_expanded(self, tmp_path, monkeypatch):
        source = seed(tmp_path)
        monkeypatch.setenv('HOME', str(tmp_path))

        slug = import_folder(tmp_path / 'projects', type(source)('~/seed'))

        assert (tmp_path / 'projects' / slug / PROJECT_FILE).is_file()

    def test_a_relative_path_is_resolved(self, tmp_path, monkeypatch):
        source = seed(tmp_path)
        monkeypatch.chdir(tmp_path)

        slug = import_folder(tmp_path / 'projects', type(source)('seed/../seed'))

        assert (tmp_path / 'projects' / slug / PROJECT_FILE).is_file()

    def test_a_folder_without_a_project_file_is_refused_with_its_name(self, tmp_path):
        (tmp_path / 'plain').mkdir()

        with refused(EditError) as caught:
            import_folder(tmp_path / 'projects', tmp_path / 'plain')

        assert caught.value.args[0].values == {'file': PROJECT_FILE, 'folder': (tmp_path / 'plain').resolve()}
        assert not (tmp_path / 'projects').exists()

    def test_a_missing_folder_is_refused(self, tmp_path):
        with refused(EditError):
            import_folder(tmp_path / 'projects', tmp_path / 'nowhere')

    def test_a_project_file_that_is_a_folder_is_refused(self, tmp_path):
        (tmp_path / 'odd' / PROJECT_FILE).mkdir(parents=True)

        with refused(EditError) as caught:
            import_folder(tmp_path / 'projects', tmp_path / 'odd')

        assert 'file' in caught.value.args[0].values

    def test_the_projects_folder_itself_cannot_be_copied(self, tmp_path):
        projects = tmp_path / 'projects'
        write_project(projects, 'one', {})
        (projects / PROJECT_FILE).write_text('{}')

        with refused(EditError) as caught:
            import_folder(projects, projects)

        assert caught.value.args[0].source.startswith('This folder holds')
        assert slugs(projects) == ['one', PROJECT_FILE]

    def test_a_folder_that_holds_the_projects_folder_cannot_be_copied(self, tmp_path):
        (tmp_path / PROJECT_FILE).write_text('{}')
        (tmp_path / 'projects').mkdir()

        with refused(EditError) as caught:
            import_folder(tmp_path / 'projects', tmp_path)

        assert caught.value.args[0].source.startswith('This folder holds')

    def test_a_link_to_the_projects_folder_is_refused_too(self, tmp_path):
        projects = tmp_path / 'projects'
        projects.mkdir()
        (projects / PROJECT_FILE).write_text('{}')
        (tmp_path / 'link').symlink_to(projects, target_is_directory=True)

        with refused(EditError) as caught:
            import_folder(projects, tmp_path / 'link')

        assert caught.value.args[0].source.startswith('This folder holds')

    def test_a_project_folder_inside_the_projects_folder_can_be_copied(self, tmp_path):
        projects = tmp_path / 'projects'
        ProjectStore.create(projects / 'inside' / PROJECT_FILE, house(), 'Inside')

        slug = import_folder(projects, projects / 'inside')

        assert slug == 'inside-2' and (projects / slug / PROJECT_FILE).is_file()

    def test_a_sibling_folder_of_the_projects_folder_can_be_copied(self, tmp_path):
        source = seed(tmp_path)

        slug = import_folder(tmp_path / 'projects', source)

        assert (tmp_path / 'projects' / slug / PROJECT_FILE).is_file()

    @pytest.mark.parametrize('text', ['{', '[]', '{}', '{"format": "knxplain-project", "schema_version": 4}'],
                             ids=safe_id)
    def test_a_folder_with_a_broken_project_file_is_refused_and_not_copied(self, tmp_path, text):
        write_project(tmp_path, 'broken', None, text=text)

        with refused(EditError) as caught:
            import_folder(tmp_path / 'projects', tmp_path / 'broken')

        assert caught.value.args[0].source.startswith('This is not a readable')
        assert not (tmp_path / 'projects').exists()

    def test_the_reason_of_a_broken_project_is_part_of_the_message(self, tmp_path):
        write_project(tmp_path, 'broken', None, text='{"format": "knxplain-project", "schema_version": 4}')

        with refused(EditError) as caught:
            import_folder(tmp_path / 'projects', tmp_path / 'broken')

        assert isinstance(caught.value.args[0].values['error'], Exception)
        assert caught.value.__cause__ is caught.value.args[0].values['error']
