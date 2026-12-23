"""Load-plan gates that the mask file declares: load controls, table storage, management style and procedure."""
from xml.etree import ElementTree

import pytest

from configuration.conftest import NS, make_app, refused, translated
from downloads.evidence_readings import hawk, procedure, resource, style_resource, system_b, with_mask
from knxplain.downloads.mask_features import (ACCESS, M112_STATUS_BASE, StyleUnresolved, load_controls,
                                              management_style, m112_status_type, procedure_image_ranges,
                                              profile_procedure, property_table_location, table_storage)


def parsed(xml):
    return ElementTree.fromstring(xml.replace('<Resource ', f'<Resource xmlns="{NS}" ', 1))


def m112(start, *, flavour='LoadControl_M112', space='StandardMemory'):
    return parsed(resource('ApplicationLoadStatus', space=space, start=start, flavour=flavour, length=1))


def app_with(*resources, model='SystemB', mask='MV-07B0', procedures='', **parts):
    return with_mask(make_app(mask, **parts), hawk(resources, procedures), model=model)


class TestM112StatusType:
    @pytest.mark.parametrize('kind', [1, 2, 3, 4])
    def test_the_status_of_lsm_type_n_lies_at_b6e9_plus_n(self, kind):
        assert m112_status_type(m112(str(M112_STATUS_BASE + kind))) == kind

    @pytest.mark.parametrize('offset', [-1, 0, 5, 100])
    def test_an_address_outside_the_four_types_is_no_status(self, offset):
        assert m112_status_type(m112(str(M112_STATUS_BASE + offset))) is None

    def test_another_flavour_is_no_m112_status(self):
        assert m112_status_type(m112(str(M112_STATUS_BASE + 1), flavour='LoadControl_Bcu2')) is None

    def test_a_status_without_flavour_is_no_m112_status(self):
        assert m112_status_type(m112(str(M112_STATUS_BASE + 1), flavour=None)) is None

    def test_a_status_in_another_address_space_is_no_m112_status(self):
        assert m112_status_type(m112(str(M112_STATUS_BASE + 1), space='SystemProperty')) is None

    def test_a_resource_without_location_is_no_status(self):
        xml = parsed('<Resource Name="x"><ResourceType Flavour="LoadControl_M112"/></Resource>')

        assert m112_status_type(xml) is None

    def test_a_resource_without_type_is_no_status(self):
        xml = parsed(f'<Resource Name="x"><Location AddressSpace="StandardMemory" StartAddress="{M112_STATUS_BASE + 1}"'
                     f'/></Resource>')

        assert m112_status_type(xml) is None


class TestLoadControls:
    def test_the_remote_load_controls_are_listed_by_name(self):
        app = app_with(resource('GroupAddressTableLoadControl'), resource('ApplicationLoadControl'),
                       resource('GroupAddressTable'))

        assert load_controls(app) == ['ApplicationLoadControl', 'GroupAddressTableLoadControl']

    def test_a_name_is_listed_once(self):
        app = app_with(resource('ApplicationLoadControl'), resource('ApplicationLoadControl'))

        assert load_controls(app) == ['ApplicationLoadControl']

    def test_a_control_without_remote_access_is_not_listed(self):
        app = app_with(resource('ApplicationLoadControl', access='local2'),
                       resource('GroupAddressTableLoadControl', access=None),
                       resource('PeiprogLoadControl', access='notremote'))

        assert load_controls(app) == []

    def test_the_remote_token_may_stand_among_others(self):
        app = app_with(resource('ApplicationLoadControl', access='local2 remote'))

        assert load_controls(app) == ['ApplicationLoadControl']

    @pytest.mark.parametrize('name', ['LoadControlTable', 'ApplicationLoadStatus', 'loadcontrol'])
    def test_only_names_that_end_with_load_control_count(self, name):
        assert load_controls(app_with(resource(name))) == []

    def test_a_resource_without_name_is_not_a_control(self):
        assert load_controls(app_with('<Resource Access="remote"/>')) == []

    def test_a_mask_without_resources_has_no_control(self):
        assert load_controls(with_mask(system_b())) == []

    def test_a_mask_without_current_configuration_has_none(self):
        app = with_mask(system_b(), hawk([resource('ApplicationLoadControl')], legacy='1'))

        assert load_controls(app) == []

    def test_the_bundled_system_b_mask_has_a_load_control_for_every_table_and_program(self):
        names = load_controls(system_b())

        assert 'ApplicationLoadControl' in names and names == sorted(names)


class TestTableStorage:
    def test_a_memory_formatter_keeps_its_tables_in_memory(self):
        app = with_mask(make_app('MV-0020'), hawk([]), model='Bcu2')

        assert table_storage(app) == 'memory'

    @pytest.mark.parametrize(('space', 'storage'), [('RelativeMemory', 'relative'), ('Property', 'property'),
                                                    ('SystemProperty', 'property'), ('Constant', None),
                                                    ('StandardMemory', None)])
    def test_the_address_space_of_the_address_table_selects_the_storage(self, space, storage):
        app = app_with(resource('GroupAddressTable', space=space, ref=1, pid=7))

        assert table_storage(app) == storage

    def test_a_mask_without_address_table_has_no_storage(self):
        assert table_storage(app_with(resource('Other'))) is None

    def test_two_address_tables_are_ambiguous(self):
        table = resource('GroupAddressTable', space='RelativeMemory', ref=1, pid=7)

        assert table_storage(app_with(table, table)) is None

    def test_an_address_table_without_remote_access_does_not_count(self):
        app = app_with(resource('GroupAddressTable', access='local2', space='RelativeMemory', ref=1, pid=7))

        assert table_storage(app) is None

    def test_an_address_table_without_location_has_no_storage(self):
        assert table_storage(app_with(resource('GroupAddressTable'))) is None

    def test_the_bundled_masks_know_their_storage(self):
        assert [table_storage(make_app(m)) for m in ('MV-0020', 'MV-07B0', 'MV-0300-01000001000000000000')] \
            == ['memory', 'relative', 'property']


class TestPropertyTableLocation:
    def test_a_table_in_the_property_space_gives_object_type_and_property(self):
        app = app_with(resource('GroupObjectTable', space='Property', ref=9, pid=51))

        assert property_table_location(app, 'GroupObjectTable') == (9, 51)

    def test_the_numbers_are_integers(self):
        app = app_with(resource('GroupObjectTable', space='Property', ref=9, pid=51))

        assert all(type(n) is int for n in property_table_location(app, 'GroupObjectTable'))

    @pytest.mark.parametrize('space', ['SystemProperty', 'RelativeMemory', 'StandardMemory'])
    def test_another_address_space_gives_none(self, space):
        app = app_with(resource('GroupObjectTable', space=space, ref=9, pid=51))

        assert property_table_location(app, 'GroupObjectTable') is None

    def test_another_table_name_gives_none(self):
        app = app_with(resource('GroupObjectTable', space='Property', ref=9, pid=51))

        assert property_table_location(app, 'GroupAddressTable') is None

    def test_two_tables_of_that_name_give_none(self):
        table = resource('GroupObjectTable', space='Property', ref=9, pid=51)

        assert property_table_location(app_with(table, table), 'GroupObjectTable') is None

    def test_a_table_without_location_gives_none(self):
        assert property_table_location(app_with(resource('GroupObjectTable')), 'GroupObjectTable') is None

    def test_a_table_without_remote_access_gives_none(self):
        app = app_with(resource('GroupObjectTable', access='local2', space='Property', ref=9, pid=51))

        assert property_table_location(app, 'GroupObjectTable') is None


class TestManagementStyle:
    @pytest.mark.parametrize(('start', 'style'), [('1', 'simple'), ('2', 'lsm'), ('0', None), ('3', None)])
    def test_a_constant_resource_gives_the_style_of_the_mask(self, start, style):
        app = app_with(style_resource('Constant', start))

        assert management_style(app, None) == style

    def test_a_constant_style_ignores_the_recorded_style(self):
        app = app_with(style_resource('Constant', '1'))

        assert management_style(app, {'management_style': 'lsm'}) == 'simple'

    @pytest.mark.parametrize('recorded', ['simple', 'lsm'])
    def test_a_memory_resource_takes_the_style_that_the_capture_recorded(self, recorded):
        app = app_with(style_resource('StandardMemory', '100'))

        assert management_style(app, {'management_style': recorded}) == recorded

    @pytest.mark.parametrize('snapshot', [None, {}, {'management_style': None}, {'management_style': 'other'},
                                          {'management_style': 'local1'}, {'management_style': ''}], ids=repr)
    def test_a_memory_resource_without_a_usable_record_is_unresolved(self, snapshot):
        app = app_with(style_resource('StandardMemory', '100'))

        with refused(StyleUnresolved):
            management_style(app, snapshot)

    def test_a_resource_without_location_needs_the_recorded_style(self):
        app = app_with(resource('ManagementStyle'))

        assert management_style(app, {'management_style': 'lsm'}) == 'lsm'
        with refused(StyleUnresolved):
            management_style(app, None)

    def test_the_unresolved_error_is_a_value_error_with_a_translated_text(self):
        app = app_with(style_resource('StandardMemory', '100'))

        with refused(ValueError) as caught:
            management_style(app, None)

        assert isinstance(caught.value, StyleUnresolved) and translated(caught.value.args[0])

    def test_a_mask_without_style_resource_has_none(self):
        assert management_style(app_with(resource('Other')), None) is None

    def test_two_style_resources_are_ambiguous(self):
        app = app_with(style_resource(), style_resource('Constant', '1'))

        assert management_style(app, None) is None

    def test_a_style_resource_without_remote_access_does_not_count(self):
        assert management_style(app_with(style_resource(access='local2')), None) is None

    def test_the_access_tokens_follow_the_style(self):
        assert ACCESS == {'simple': 'local1', 'lsm': 'local2'}


def body(*operations):
    return ''.join(operations)


class TestProfileProcedure:
    LOAD = procedure()

    def run(self, app, *, snapshot=None, mode='full'):
        blockers = []
        found = profile_procedure(app, {'source_snapshot': snapshot}, mode, blockers)
        return found, blockers

    def test_the_unique_remote_load_procedure_of_the_mode_is_chosen(self):
        app = app_with(procedures=procedure(sub='all') + procedure(sub='cfg'))

        found, blockers = self.run(app, mode='cfg')

        assert (found.get('ProcedureSubType'), blockers) == ('cfg', [])

    def test_the_full_mode_takes_the_procedure_for_all(self):
        app = app_with(procedures=procedure(sub='all') + procedure(sub='full'))

        found, _ = self.run(app, mode='full')

        assert found.get('ProcedureSubType') == 'all'

    def test_the_image_without_snapshot_key_is_accepted(self):
        app = app_with(procedures=self.LOAD)
        blockers = []

        assert profile_procedure(app, {}, 'full', blockers) is not None and blockers == []

    def test_a_procedure_of_another_type_is_no_load_procedure(self):
        app = app_with(procedures=procedure(kind='Unload') + self.LOAD)

        found, blockers = self.run(app)

        assert found.get('ProcedureType') == 'Load' and blockers == []

    def test_a_procedure_without_remote_access_is_not_chosen(self):
        app = app_with(procedures=procedure(access='local2') + procedure(sub='cfg'))

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'profile_load_procedure_missing_or_ambiguous'}]

    def test_the_remote_token_may_stand_among_others(self):
        app = app_with(procedures=procedure(access='local2 remote'))

        assert self.run(app)[0] is not None

    def test_a_procedure_without_access_is_not_remote(self):
        app = app_with(procedures=procedure(access=None) + procedure(sub='cfg'))

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'profile_load_procedure_missing_or_ambiguous'}]

    def test_a_procedure_with_a_similar_token_is_not_remote(self):
        app = app_with(procedures=procedure(access='notremote') + procedure(sub='cfg'))

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'profile_load_procedure_missing_or_ambiguous'}]

    def test_two_procedures_for_the_mode_are_ambiguous(self):
        app = app_with(procedures=self.LOAD + self.LOAD)

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'profile_load_procedure_missing_or_ambiguous'}]

    def test_a_mask_with_load_procedures_but_none_for_the_mode_is_missing(self):
        app = app_with(procedures=procedure(sub='cfg') + procedure(sub='par'))

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'profile_load_procedure_missing_or_ambiguous'}]

    def test_a_mask_without_any_load_procedure_loads_with_the_product_procedure(self):
        app = app_with(procedures=procedure(kind='Unload'))

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'mask_without_load_procedure'}]

    def test_a_mask_without_procedures_loads_with_the_product_procedure(self):
        app = with_mask(system_b(), '<HawkConfigurationData/>')

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'mask_without_load_procedure'}]

    def test_a_mask_without_configuration_is_missing_not_product_procedure(self):
        app = with_mask(system_b())

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'profile_load_procedure_missing_or_ambiguous'}]

    def test_two_current_configurations_are_refused_by_the_resource_list(self):
        app = with_mask(system_b(), hawk(), hawk())

        with refused():
            self.run(app)

    def test_a_legacy_configuration_is_ignored(self):
        app = with_mask(system_b(), hawk(procedures=procedure(kind='Unload')), hawk(procedures=self.LOAD, legacy='1'))

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'mask_without_load_procedure'}]

    def test_the_load_procedure_of_a_legacy_configuration_does_not_count(self):
        app = with_mask(system_b(), hawk(procedures=self.LOAD), hawk(procedures=procedure(sub='cfg'), legacy='1'))

        assert self.run(app)[0] is not None

    def test_an_unresolved_style_is_a_blocker(self):
        app = app_with(style_resource('StandardMemory', '100'), procedures=self.LOAD)

        found, blockers = self.run(app)

        assert found is None and blockers == [{'code': 'management_style_unresolved'}]

    def test_a_recorded_style_resolves_the_memory_style(self):
        app = app_with(style_resource('StandardMemory', '100'), procedures=procedure(access='remote local2'))

        found, blockers = self.run(app, snapshot={'management_style': 'lsm'})

        assert found is not None and blockers == []

    @pytest.mark.parametrize(('start', 'access', 'chosen'), [
        ('1', 'remote local1', True), ('1', 'remote local2', False), ('2', 'remote local2', True),
        ('2', 'remote local1', False), ('1', 'remote', True), ('2', 'remote', True),
        ('1', 'remote local1 local2', True), ('2', 'remote local1 local2', True)])
    def test_a_procedure_serves_only_the_style_it_names(self, start, access, chosen):
        app = app_with(style_resource('Constant', start), procedures=procedure(access=access))

        found, blockers = self.run(app)

        assert (found is not None) is chosen

    def test_a_procedure_for_the_other_style_gives_the_unavailable_blocker_with_the_style(self):
        app = app_with(style_resource('Constant', '1'), procedures=procedure(access='remote local2'))

        found, blockers = self.run(app)

        assert found is None
        assert blockers == [{'code': 'load_procedure_unavailable_for_management_style',
                             'management_style': 'simple'}]

    def test_without_a_style_every_remote_procedure_serves(self):
        app = app_with(procedures=procedure(access='remote local1'))

        assert self.run(app)[0] is not None

    def test_a_procedure_that_names_an_unknown_style_token_serves_a_device_in_that_style(self):
        app = app_with(style_resource('Constant', '2'), procedures=procedure(access='remote local2 localx'))

        assert self.run(app)[0] is not None

    def test_two_procedures_for_different_styles_choose_the_one_of_the_device(self):
        app = app_with(style_resource('Constant', '1'),
                       procedures=procedure(access='remote local1', body='<A/>') +
                       procedure(access='remote local2', body='<B/>'))

        found, _ = self.run(app)

        assert [c.tag.rsplit('}')[-1] for c in found] == ['A']

    def test_the_blockers_are_appended_to_the_given_list(self):
        blockers = [{'code': 'earlier'}]
        app = app_with(procedures=procedure(kind='Unload'))

        profile_procedure(app, {}, 'full', blockers)

        assert blockers == [{'code': 'earlier'}, {'code': 'mask_without_load_procedure'}]


def segment(address, size):
    return f'<AbsoluteSegment Id="S{address}" Address="{address}" Size="{size}"/>'


def write(address, size, **extra):
    attributes = ''.join(f' {k}="{v}"' for k, v in extra.items())
    return f'<LdCtrlWriteMem Address="{address}" Size="{size}"{attributes}/>'


def load_image(address, size, **extra):
    attributes = ''.join(f' {k}="{v}"' for k, v in extra.items())
    return f'<LdCtrlLoadImageMem Address="{address}" Size="{size}"{attributes}/>'


class TestProcedureImageRanges:
    def ranges(self, *operations, code=segment(0, 4), program='', snapshot=None, procedures=None):
        app = app_with(procedures=procedures or procedure(body=''.join(operations)), code=code, program=program)
        return procedure_image_ranges(app, snapshot)

    def test_a_write_outside_the_product_code_is_a_run(self):
        assert self.ranges(write(1000, 8)) == [(1000, 8)]

    def test_a_load_of_the_image_is_a_run_too(self):
        assert self.ranges(load_image(1000, 8)) == [(1000, 8)]

    def test_neighbouring_writes_join_to_one_run(self):
        assert self.ranges(write(1000, 4), write(1004, 4)) == [(1000, 8)]

    def test_a_gap_splits_the_runs(self):
        assert self.ranges(write(1000, 4), write(1005, 2)) == [(1000, 4), (1005, 2)]

    def test_overlapping_writes_count_each_address_once(self):
        assert self.ranges(write(1000, 6), write(1004, 4)) == [(1000, 8)]

    def test_the_runs_are_sorted_whatever_the_order_of_the_writes(self):
        assert self.ranges(write(2000, 1), write(1000, 1)) == [(1000, 1), (2000, 1)]

    def test_addresses_that_the_product_code_covers_are_removed(self):
        assert self.ranges(write(1000, 8), code=segment(1002, 3)) == [(1000, 2), (1005, 3)]

    def test_a_segment_that_covers_the_write_completely_leaves_no_run(self):
        assert self.ranges(write(1000, 8), code=segment(1000, 8)) == []

    def test_the_first_address_after_a_segment_is_not_covered(self):
        assert self.ranges(write(1000, 4), code=segment(996, 4)) == [(1000, 4)]

    def test_the_last_address_of_a_segment_is_covered(self):
        assert self.ranges(write(1000, 4), code=segment(1003, 1)) == [(1000, 3)]

    def test_all_product_segments_cover(self):
        code = segment(1000, 2) + segment(1006, 2)

        assert self.ranges(write(1000, 8), code=code) == [(1002, 4)]

    def test_a_write_with_inline_data_is_not_a_run(self):
        assert self.ranges(write(1000, 8, InlineData='00' * 8)) == []

    def test_a_write_in_another_address_space_is_not_a_run(self):
        assert self.ranges(write(1000, 8, AddressSpace='SystemProperty')) == []

    def test_the_standard_address_space_may_be_named(self):
        assert self.ranges(write(1000, 8, AddressSpace='Standard')) == [(1000, 8)]

    def test_other_load_controls_are_not_runs(self):
        assert self.ranges('<LdCtrlCompareMem Address="1000" Size="8"/><LdCtrlWriteRelMem Address="1000" Size="8"/>') \
            == []

    def test_a_write_of_size_0_gives_no_run(self):
        assert self.ranges(write(1000, 0)) == []

    @pytest.mark.parametrize('style', ['DefaultProcedure', 'MergedProcedure'])
    def test_the_default_and_merged_styles_use_the_mask_procedure(self, style):
        assert self.ranges(write(1000, 2), program=f'LoadProcedureStyle="{style}"') == [(1000, 2)]

    @pytest.mark.parametrize('style', ['ProductProcedure', 'Other', ''])
    def test_the_product_procedure_style_uses_no_mask_procedure(self, style):
        assert self.ranges(write(1000, 2), program=f'LoadProcedureStyle="{style}"') == []

    def test_without_a_unique_mask_procedure_there_are_no_runs(self):
        assert self.ranges(procedures=procedure(body=write(1000, 2)) + procedure(body=write(2000, 2))) == []

    def test_a_procedure_of_another_mode_is_not_read(self):
        assert self.ranges(procedures=procedure(sub='cfg', body=write(1000, 2))) == []

    def test_the_unresolved_style_gives_no_runs(self):
        app = app_with(style_resource('StandardMemory', '100'), procedures=procedure(body=write(1000, 2)),
                       code=segment(0, 4))

        assert procedure_image_ranges(app, None) == []

    def test_the_recorded_style_selects_the_procedure(self):
        app = app_with(style_resource('StandardMemory', '100'), code=segment(0, 4),
                       procedures=procedure(access='remote local2', body=write(1000, 2))
                       + procedure(access='remote local1', body=write(2000, 2)))

        assert procedure_image_ranges(app, {'management_style': 'lsm'}) == [(1000, 2)]
        assert procedure_image_ranges(app, {'management_style': 'simple'}) == [(2000, 2)]

    def test_a_product_without_code_segments_covers_nothing(self):
        app = app_with(procedures=procedure(body=write(1000, 2)), code='')

        assert procedure_image_ranges(app, None) == [(1000, 2)]

    def test_a_relative_segment_does_not_cover_standard_memory(self):
        code = '<RelativeSegment Id="R" Offset="0" Size="4096"/>'

        assert self.ranges(write(1000, 2), code=code) == [(1000, 2)]
