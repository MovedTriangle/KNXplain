"""The load plan of a first programming: the product procedure bound to the tables of the project image."""
import copy
import hashlib

import pytest

from configuration.conftest import make_app
from downloads.partial_images import op, request_of, segment
from knxplain.downloads import first_programming as module
from knxplain.downloads.runtime import profile_contract
from knxplain.transport.apdu import APDUError
from knxplain.downloads.first_programming import (first_programming_contract, first_programming_plan, _drop,
                                                  _is_unload_only_step, _reference, _resources,
                                                  _unload_only, _without_unload_only_loads)

ADDRESS_TABLE = bytes.fromhex('0211050801')
ASSOCIATION_TABLE = bytes.fromhex('0200010002')
OBJECT_TABLE = bytes.fromhex('0201')


def tables_of(**changes):
    return {'address_hex': ADDRESS_TABLE.hex(), 'association_hex': ASSOCIATION_TABLE.hex(),
            'objects_hex': OBJECT_TABLE.hex()} | changes


def image_of(*, tables='default', segments=None, blockers=(), operations=()):
    return {'segments': [segment()] if segments is None else segments,
            'tables': tables_of() if tables == 'default' else tables,
            'blockers': [dict(b) for b in blockers],
            'load_plan': {'operations': list(operations), 'blockers': []}}


def step(name, index, **attributes):
    return op(name, index, attributes)


class TestReference:
    def test_the_load_state_machine_names_the_reference(self):
        assert _reference(step('LdCtrlLoad', 0, LsmIdx='5')) == '5'

    def test_the_object_index_names_it_without_load_state_machine(self):
        assert _reference(step('LdCtrlWriteProp', 0, ObjIdx='4')) == '4'

    def test_the_load_state_machine_wins_over_the_object_index(self):
        assert _reference(step('LdCtrlLoad', 0, LsmIdx='5', ObjIdx='4')) == '5'

    def test_a_control_without_reference_has_none(self):
        assert _reference(step('LdCtrlConnect', 0)) is None


class TestUnloadOnly:
    """A load state machine that the procedure loads without segment and data is only unloaded."""

    def plain(self, ref='5', *, program_id=True):
        steps = [step('LdCtrlUnload', 0, LsmIdx=ref), step('LdCtrlLoad', 1, LsmIdx=ref),
                 step('LdCtrlLoadCompleted', 3, LsmIdx=ref)]
        if program_id:
            steps.insert(2, step('LdCtrlWriteProp', 2, ObjIdx=ref, PropId='13'))
        return steps

    def test_a_machine_with_only_unload_load_identity_and_completion_is_unload_only(self):
        assert _unload_only(self.plain()) == {'5'}

    def test_without_identity_write_it_is_unload_only_too(self):
        assert _unload_only(self.plain(program_id=False)) == {'5'}

    def test_a_machine_that_is_never_loaded_is_not_unload_only(self):
        assert _unload_only([step('LdCtrlUnload', 0, LsmIdx='5')]) == set()

    def test_a_machine_with_a_segment_is_not_unload_only(self):
        steps = self.plain() + [step('LdCtrlRelSegment', 4, LsmIdx='5')]

        assert _unload_only(steps) == set()

    @pytest.mark.parametrize('name', ['LdCtrlWriteRelMem', 'LdCtrlCompareProp', 'LdCtrlAbsSegment',
                                      'LdCtrlLoadImageProp'])
    def test_any_other_step_of_the_machine_keeps_it_loaded(self, name):
        steps = self.plain() + [step(name, 4, LsmIdx='5')]

        assert _unload_only(steps) == set()

    def test_a_write_of_another_property_keeps_it_loaded(self):
        steps = self.plain()
        steps.insert(2, step('LdCtrlWriteProp', 9, ObjIdx='5', PropId='27'))

        assert _unload_only(steps) == set()

    def test_a_write_without_property_keeps_it_loaded(self):
        steps = self.plain(program_id=False) + [step('LdCtrlWriteProp', 9, ObjIdx='5')]

        assert _unload_only(steps) == set()

    def test_the_writes_of_another_machine_do_not_matter(self):
        steps = self.plain('5') + [step('LdCtrlWriteProp', 9, ObjIdx='4', PropId='27')]

        assert _unload_only(steps) == {'5'}

    def test_a_write_of_another_machine_with_the_identity_is_no_obstacle(self):
        steps = self.plain('5') + [step('LdCtrlWriteProp', 9, ObjIdx='4', PropId='13')]

        assert _unload_only(steps) == {'5'}

    def test_steps_without_reference_are_ignored(self):
        steps = [step('LdCtrlConnect', 0), step('LdCtrlRestart', 9)] + self.plain()

        assert _unload_only(steps) == {'5'}

    def test_two_machines_are_judged_one_by_one(self):
        steps = self.plain('5') + self.plain('4') + [step('LdCtrlRelSegment', 9, LsmIdx='4')]

        assert _unload_only(steps) == {'5'}

    def test_a_write_names_its_machine_by_the_object_index(self):
        steps = self.plain(program_id=False)
        steps.append(step('LdCtrlWriteProp', 7, ObjIdx='5', PropId='13'))

        assert _unload_only(steps) == {'5'}

    def test_no_steps_give_no_machine(self):
        assert _unload_only([]) == set()

    def test_the_step_that_unloads_stays(self):
        assert _is_unload_only_step(step('LdCtrlUnload', 0, LsmIdx='5'), {'5'}) is False

    @pytest.mark.parametrize('name', ['LdCtrlLoad', 'LdCtrlLoadCompleted', 'LdCtrlWriteProp'])
    def test_load_completion_and_identity_of_such_a_machine_are_dropped(self, name):
        assert _is_unload_only_step(step(name, 0, LsmIdx='5'), {'5'}) is True

    def test_a_step_of_another_machine_is_kept(self):
        assert _is_unload_only_step(step('LdCtrlLoad', 0, LsmIdx='4'), {'5'}) is False

    def test_a_step_without_reference_is_kept(self):
        assert _is_unload_only_step(step('LdCtrlConnect', 0), {'5'}) is False


class TestDrop:
    def plan(self):
        operations = [step('LdCtrlConnect', n) for n in range(6)]
        return {'operations': operations, 'blockers': [
            {'code': 'a', 'index': 0}, {'code': 'b', 'index': 2}, {'code': 'c', 'index': 4},
            {'code': 'd', 'index': 5}, {'code': 'global'}]}

    def test_the_rest_is_numbered_again_without_gaps(self):
        plan = self.plan()

        _drop(plan, {1, 3})

        assert [o['index'] for o in plan['operations']] == [0, 1, 2, 3]

    def test_the_operations_keep_their_order(self):
        plan = self.plan()
        for n, operation in enumerate(plan['operations']):
            operation['attributes']['Tag'] = f'op{n}'

        _drop(plan, {0, 2})

        assert [o['attributes']['Tag'] for o in plan['operations']] == ['op1', 'op3', 'op4', 'op5']

    def test_a_blocker_follows_its_operation_to_the_new_index(self):
        plan = self.plan()

        _drop(plan, {1, 3})

        assert [(b['code'], b.get('index')) for b in plan['blockers']] == [
            ('a', 0), ('b', 1), ('c', 2), ('d', 3), ('global', None)]

    def test_a_blocker_of_a_dropped_operation_is_removed(self):
        plan = self.plan()

        _drop(plan, {2, 4})

        assert [b['code'] for b in plan['blockers']] == ['a', 'd', 'global']

    def test_a_blocker_without_index_stays_untouched(self):
        plan = self.plan()

        _drop(plan, {0})

        assert plan['blockers'][-1] == {'code': 'global'}

    def test_a_blocker_at_index_zero_is_kept_and_renumbered(self):
        plan = {'operations': [step('LdCtrlConnect', 0), step('LdCtrlConnect', 1)],
                'blockers': [{'code': 'a', 'index': 1}]}

        _drop(plan, {0})

        assert plan['blockers'] == [{'code': 'a', 'index': 0}]

    def test_the_operations_are_copies(self):
        plan = self.plan()
        original = plan['operations'][2]

        _drop(plan, {0})

        assert plan['operations'][1] is not original
        assert original['index'] == 2


class TestWithoutUnloadOnlyLoads:
    """The ETS rule: the second program (LSM 5) is only unloaded; nothing else of it is sent."""

    def operations(self):
        return [step('LdCtrlConnect', 0),
                step('LdCtrlUnload', 1, LsmIdx='4'), step('LdCtrlLoad', 2, LsmIdx='4'),
                step('LdCtrlRelSegment', 3, LsmIdx='4'), step('LdCtrlLoadCompleted', 4, LsmIdx='4'),
                step('LdCtrlUnload', 5, LsmIdx='5'), step('LdCtrlLoad', 6, LsmIdx='5'),
                step('LdCtrlWriteProp', 7, ObjIdx='5', PropId='13'), step('LdCtrlLoadCompleted', 8, LsmIdx='5'),
                step('LdCtrlRestart', 9)]

    def test_only_the_unload_of_the_second_program_remains(self):
        image = image_of(operations=self.operations())

        result = _without_unload_only_loads(image)

        assert [(o['operation'], o['attributes'].get('LsmIdx')) for o in result['load_plan']['operations']] == [
            ('LdCtrlConnect', None), ('LdCtrlUnload', '4'), ('LdCtrlLoad', '4'), ('LdCtrlRelSegment', '4'),
            ('LdCtrlLoadCompleted', '4'), ('LdCtrlUnload', '5'), ('LdCtrlRestart', None)]

    def test_the_remaining_operations_are_numbered_again(self):
        result = _without_unload_only_loads(image_of(operations=self.operations()))

        assert [o['index'] for o in result['load_plan']['operations']] == list(range(7))

    def test_the_image_of_the_caller_is_not_changed(self):
        image = image_of(operations=self.operations())
        before = copy.deepcopy(image)

        _without_unload_only_loads(image)

        assert image == before

    def test_the_other_fields_of_the_image_are_the_same_objects(self):
        image = image_of(operations=self.operations())

        result = _without_unload_only_loads(image)

        assert result['segments'] is image['segments']
        assert result['tables'] is image['tables']

    def test_a_plan_without_such_machine_is_a_copy_of_the_plan(self):
        operations = self.operations()[:5]
        image = image_of(operations=operations)

        result = _without_unload_only_loads(image)

        assert result['load_plan'] == image['load_plan']
        assert result['load_plan'] is not image['load_plan']

    def test_the_operations_of_the_copy_are_copies_too(self):
        image = image_of(operations=self.operations()[:5])

        result = _without_unload_only_loads(image)
        result['load_plan']['operations'][0]['attributes']['Tag'] = 'changed'

        assert 'Tag' not in image['load_plan']['operations'][0]['attributes']

    def test_the_blockers_of_the_plan_follow_the_new_numbers(self):
        image = image_of(operations=self.operations())
        image['load_plan']['blockers'] = [{'code': 'x', 'index': 9}, {'code': 'y', 'index': 7}]

        blockers = _without_unload_only_loads(image)['load_plan']['blockers']

        assert blockers == [{'code': 'x', 'index': 6}]


class TestResources:
    def app(self):
        return make_app('MV-07B0')

    def test_the_tables_become_relative_segments_of_their_own(self):
        result = _resources(self.app(), image_of(segments=[]))

        assert result['relative_segments'] == [
            {'id': f'knxplain-table-{n}', 'kind': 'relative', 'object_index': n, 'offset': 0, 'size': len(raw),
             'data_hex': raw.hex(), 'sha256': hashlib.sha256(raw).hexdigest()}
            for n, raw in ((1, ADDRESS_TABLE), (2, ASSOCIATION_TABLE), (3, OBJECT_TABLE))]

    def test_every_table_is_recorded_with_its_resource_and_source(self):
        result = _resources(self.app(), image_of(segments=[]))

        assert result['tables'] == [
            {'resource': name, 'object_index': n, 'segment_id': f'knxplain-table-{n}', 'size': size,
             'source': 'project_tables'}
            for n, name, size in ((1, 'GroupAddressTable', 5), (2, 'GroupAssociationTable', 5),
                                  (3, 'GroupObjectTable', 2))]

    def test_the_record_has_no_blocker_no_property_and_is_not_written(self):
        result = _resources(self.app(), image_of())

        assert (result['version'], result['properties'], result['blockers'], result['written']) == (1, [], [], False)

    def test_the_relative_segments_of_the_image_stay_in_front(self):
        result = _resources(self.app(), image_of())

        assert [s['id'] for s in result['relative_segments']] == [
            'seg-par', 'knxplain-table-1', 'knxplain-table-2', 'knxplain-table-3']

    def test_a_segment_that_is_not_relative_is_not_taken(self):
        absolute = {'id': 'abs', 'kind': 'absolute', 'address': 256}
        unnamed = {'id': 'none'}

        result = _resources(self.app(), image_of(segments=[segment(), absolute, unnamed]))

        assert [s['id'] for s in result['relative_segments']][:1] == ['seg-par']
        assert len(result['relative_segments']) == 4

    def test_the_segments_of_the_image_are_copied(self):
        image = image_of()

        result = _resources(self.app(), image)
        result['relative_segments'][0]['data_hex'] = 'ff'

        assert image['segments'][0]['data_hex'] == '01020304'

    def test_the_bytes_come_from_the_key_of_each_table(self):
        tables = tables_of(address_hex='aa', association_hex='bb', objects_hex='cc')

        result = _resources(self.app(), image_of(tables=tables, segments=[]))

        assert [s['data_hex'] for s in result['relative_segments']] == ['aa', 'bb', 'cc']
        assert [s['size'] for s in result['relative_segments']] == [1, 1, 1]

    def test_the_checksum_covers_the_bytes(self):
        result = _resources(self.app(), image_of(tables=tables_of(address_hex='aabb'), segments=[]))

        assert result['relative_segments'][0]['sha256'] == hashlib.sha256(b'\xaa\xbb').hexdigest()

    def test_an_image_without_tables_is_a_blocker(self):
        result = _resources(self.app(), image_of(tables=None))

        assert result['blockers'] == [{'code': 'first_programming_tables_missing'}]
        assert result['tables'] == []
        assert [s['id'] for s in result['relative_segments']] == ['seg-par']

    def test_a_product_without_relative_tables_is_a_blocker(self):
        result = _resources(make_app('MV-0020'), image_of())

        assert result['blockers'] == [{'code': 'first_programming_table_storage_unsupported'}]
        assert result['tables'] == []

    def test_the_storage_is_checked_before_the_tables(self):
        result = _resources(make_app('MV-0020'), image_of(tables=None))

        assert result['blockers'] == [{'code': 'first_programming_table_storage_unsupported'}]

    def test_a_table_without_verified_resource_is_a_blocker_and_the_others_go_on(self, monkeypatch):
        real = module._table_resource
        monkeypatch.setattr(module, '_table_resource', lambda app, index: None if index == 2 else real(app, index))

        result = _resources(self.app(), image_of(segments=[]))

        assert result['blockers'] == [{'code': 'table_resource_mapping_unverified', 'object_index': 2}]
        assert [t['object_index'] for t in result['tables']] == [1, 3]
        assert [s['object_index'] for s in result['relative_segments']] == [1, 3]

    def test_the_image_is_not_changed(self):
        image = image_of()
        before = copy.deepcopy(image)

        _resources(self.app(), image)

        assert image == before


class TestFirstProgrammingPlan:
    """The pipeline stages are faked: the plan, its blockers and the flags are the unit."""

    def stages(self, monkeypatch, plan):
        seen = {}

        def bind_load_plan(app, image, resources):
            seen['bind'] = (app, image, resources)
            return copy.deepcopy(plan)

        def bind_absolute(app, image, bound):
            seen['absolute'] = (app, image, bound)
            return bound | {'absolute': True}

        monkeypatch.setattr(module, 'bind_load_plan', bind_load_plan)
        monkeypatch.setattr(module, 'bind_absolute_transfers', bind_absolute)
        return seen

    def test_the_binding_gets_the_resources_made_from_the_project_image(self, monkeypatch):
        seen = self.stages(monkeypatch, {'blockers': []})
        app, image = make_app('MV-07B0'), image_of()

        first_programming_plan(app, image)

        assert seen['bind'][0] is app
        assert seen['bind'][2] == _resources(app, image)

    def test_the_absolute_transfers_are_bound_after_the_load_plan(self, monkeypatch):
        seen = self.stages(monkeypatch, {'blockers': []})

        app = make_app('MV-07B0')

        plan = first_programming_plan(app, image_of())

        assert plan['absolute'] is True
        assert seen['absolute'][0] is app
        assert seen['absolute'][2] == {'blockers': []}

    def test_the_plan_is_built_from_the_load_plan_without_unload_only_machines(self, monkeypatch):
        seen = self.stages(monkeypatch, {'blockers': []})
        operations = [step('LdCtrlLoad', 0, LsmIdx='5'), step('LdCtrlUnload', 1, LsmIdx='5')]
        image = image_of(operations=operations)

        first_programming_plan(make_app('MV-07B0'), image)

        assert [o['operation'] for o in seen['bind'][1]['load_plan']['operations']] == ['LdCtrlUnload']
        assert seen['absolute'][1] is seen['bind'][1]

    def test_a_plan_without_any_blocker_is_executable_and_complete(self, monkeypatch):
        self.stages(monkeypatch, {'blockers': []})

        plan = first_programming_plan(make_app('MV-07B0'), image_of())

        assert plan['blockers'] == []
        assert plan['executable'] is True
        assert plan['resource_binding_complete'] is True

    def test_a_blocker_of_the_plan_closes_it(self, monkeypatch):
        self.stages(monkeypatch, {'blockers': [{'code': 'plan'}]})

        plan = first_programming_plan(make_app('MV-07B0'), image_of())

        assert plan['executable'] is False
        assert plan['resource_binding_complete'] is False

    def test_a_blocker_of_the_image_closes_it(self, monkeypatch):
        self.stages(monkeypatch, {'blockers': []})

        plan = first_programming_plan(make_app('MV-07B0'), image_of(blockers=[{'code': 'image'}]))

        assert plan['blockers'] == [{'code': 'image'}]
        assert plan['executable'] is False
        assert plan['resource_binding_complete'] is False

    def test_the_blockers_of_the_plan_come_first_then_those_of_the_image(self, monkeypatch):
        self.stages(monkeypatch, {'blockers': [{'code': 'plan'}]})

        plan = first_programming_plan(make_app('MV-07B0'), image_of(blockers=[{'code': 'image'}]))

        assert [b['code'] for b in plan['blockers']] == ['plan', 'image']

    def test_a_blocker_that_both_name_is_listed_once(self, monkeypatch):
        self.stages(monkeypatch, {'blockers': [{'code': 'both', 'index': 1}]})

        plan = first_programming_plan(make_app('MV-07B0'), image_of(blockers=[{'code': 'both', 'index': 1}]))

        assert plan['blockers'] == [{'code': 'both', 'index': 1}]

    def test_the_blockers_of_the_image_are_copies(self, monkeypatch):
        self.stages(monkeypatch, {'blockers': []})
        image = image_of(blockers=[{'code': 'image'}])

        plan = first_programming_plan(make_app('MV-07B0'), image)
        plan['blockers'][0]['code'] = 'changed'

        assert image['blockers'] == [{'code': 'image'}]

    def test_the_image_is_never_changed(self, monkeypatch):
        self.stages(monkeypatch, {'blockers': []})
        image = image_of(operations=[step('LdCtrlLoad', 0, LsmIdx='5'), step('LdCtrlUnload', 1, LsmIdx='5')])
        before = copy.deepcopy(image)

        first_programming_plan(make_app('MV-07B0'), image)

        assert image == before


class TestFirstProgrammingContract:
    def test_the_contract_allows_runtime_compares(self, monkeypatch):
        seen = []

        def profile_contract(app, image, **options):
            seen.append((app, image, options))
            return {'contract': True}

        monkeypatch.setattr('knxplain.downloads.runtime.profile_contract', profile_contract)
        app, image = make_app('MV-07B0'), {'bound_load_plan': {'operations': []}}

        assert first_programming_contract(app, image) == {'contract': True}
        assert seen == [(app, image, {'runtime_compares': True})]

    def compare(self, pid):
        operation = op('LdCtrlCompareProp', 0, {'ObjIdx': '4', 'PropId': str(pid)},
                       property_request=request_of(4, pid), inline_data_hex='01', prepared_data_hex='01')
        return {'bound_load_plan': {'operations': [operation]}}

    def test_a_compare_of_a_property_that_the_mask_lacks_is_described_by_the_device(self):
        contract = first_programming_contract(make_app('MV-07B0'), self.compare(66))

        assert contract['properties'][4, 66] == {'pdt': None, 'width': 1, 'runtime': True}

    def test_the_same_plan_has_no_contract_in_a_download(self):
        with pytest.raises(APDUError):
            profile_contract(make_app('MV-07B0'), self.compare(66))

    def test_a_written_property_that_the_mask_lacks_is_never_described_at_runtime(self):
        write = op('LdCtrlWriteProp', 0, {'ObjIdx': '4', 'PropId': '66'}, property_request=request_of(4, 66),
                   inline_data_hex='01', prepared_data_hex='01')

        with pytest.raises(APDUError):
            first_programming_contract(make_app('MV-07B0'), {'bound_load_plan': {'operations': [write]}})
