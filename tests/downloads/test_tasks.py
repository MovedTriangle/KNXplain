"""Offline task controls of a load plan (Management Procedures 3.31.3.4): encoding and binding of the task identity."""
import copy
from xml.etree import ElementTree

import pytest

from configuration.conftest import make_app, refused, translated
from downloads.ids import safe_id
from downloads.evidence_readings import hawk, identity_resource, resource, style_resource, system_b, with_mask
from knxplain.downloads.mask_features import M112_STATUS_BASE
from knxplain.downloads.tasks import TASKS, application_lsm, bind_task_events, encode_task_event

IDENTITY = {'pei_type': 7, 'manufacturer': 0x0102, 'number': 0x0304, 'version': 5}
PROGRAM = 'ApplicationNumber="176" ApplicationVersion="11"'


def element(xml):
    return ElementTree.fromstring(xml)


def control(**changes):
    values = {'space': 'SystemProperty', 'ref': 4, 'pid': 5, 'length': 10, 'flavour': 'LoadControl_Bcu2'} | changes
    return element(resource('ApplicationLoadControl', **values))


def m112_control():
    return element(resource('ApplicationLoadControl', space='SystemProperty', ref=4, pid=5, flavour='LoadControl_M112'))


def m112_status(address, access='remote'):
    return element(resource('ApplicationLoadStatus', access=access, space='StandardMemory', start=address,
                            flavour='LoadControl_M112'))


class TestApplicationLsm:
    def test_the_object_of_the_control_is_the_lsm(self):
        assert application_lsm([control()]) == 4

    def test_the_image_location_wins_over_the_location(self):
        assert application_lsm([element(resource('ApplicationLoadControl', space='SystemProperty', ref=7, pid=5,
                                                  image=3))]) == 3

    def test_the_result_is_an_integer(self):
        assert type(application_lsm([control()])) is int

    def test_a_control_in_another_address_space_has_no_lsm(self):
        assert application_lsm([control(space='StandardMemory')]) is None

    def test_a_control_without_object_reference_has_no_lsm(self):
        assert application_lsm([control(ref=None)]) is None

    def test_a_control_without_location_has_no_lsm(self):
        assert application_lsm([element(resource('ApplicationLoadControl', length=10))]) is None

    def test_an_image_location_without_system_property_space_is_not_replaced_by_the_location(self):
        resource_xml = ('<Resource Name="ApplicationLoadControl" Access="remote">'
                        '<Location AddressSpace="SystemProperty" InterfaceObjectRef="4" PropertyID="5"/>'
                        '<ImgLocation AddressSpace="Constant" InterfaceObjectRef="3"/></Resource>')

        assert application_lsm([element(resource_xml)]) is None

    def test_no_control_gives_none(self):
        assert application_lsm([]) is None

    def test_a_control_of_another_name_is_not_the_application_control(self):
        assert application_lsm([element(resource('PeiprogLoadControl', space='SystemProperty', ref=5, pid=5))]) is None

    def test_a_control_without_remote_access_is_ignored(self):
        assert application_lsm([control(access='local2')]) is None

    def test_a_control_without_access_is_ignored(self):
        assert application_lsm([control(access=None)]) is None

    def test_the_remote_token_may_stand_among_others(self):
        assert application_lsm([control(access='local2 remote')]) == 4

    def test_two_controls_are_ambiguous(self):
        assert application_lsm([control(), control(ref=5)]) is None

    @pytest.mark.parametrize('kind', [1, 2, 3, 4])
    def test_a_memory_mapped_m112_control_takes_the_lsm_type_of_its_status(self, kind):
        declared = [m112_control(), m112_status(M112_STATUS_BASE + kind)]

        assert application_lsm(declared) == kind

    def test_an_m112_control_without_a_status_has_no_lsm(self):
        assert application_lsm([m112_control()]) is None

    def test_an_m112_control_with_an_unmapped_status_has_no_lsm(self):
        assert application_lsm([m112_control(), m112_status(M112_STATUS_BASE + 9)]) is None

    def test_an_m112_control_with_a_local_status_has_no_lsm(self):
        assert application_lsm([m112_control(), m112_status(M112_STATUS_BASE + 2, access='local2')]) is None

    def test_an_m112_control_with_two_statuses_has_no_lsm(self):
        status = m112_status(M112_STATUS_BASE + 2)

        assert application_lsm([m112_control(), status, copy.deepcopy(status)]) is None

    def test_an_m112_status_without_access_is_ignored(self):
        status = element(resource('ApplicationLoadStatus', access=None, space='StandardMemory',
                                  start=M112_STATUS_BASE + 2, flavour='LoadControl_M112'))

        assert application_lsm([m112_control(), status]) is None

    def test_an_m112_control_ignores_its_own_object_reference(self):
        declared = [m112_control(), m112_status(M112_STATUS_BASE + 3)]

        assert application_lsm(declared) != 4

    def test_a_status_of_another_name_is_not_used(self):
        other = element(resource('PeiprogLoadStatus', space='StandardMemory', start=M112_STATUS_BASE + 2,
                                 flavour='LoadControl_M112'))

        assert application_lsm([m112_control(), other]) is None


class TestEncodeTaskEventTargets:
    def test_the_tasks_are_the_four_documented_commands(self):
        assert TASKS == {'LdCtrlTaskSegment', 'LdCtrlTaskPtr', 'LdCtrlTaskCtrl1', 'LdCtrlTaskCtrl2'}

    @pytest.mark.parametrize('name', ['LdCtrlLoad', 'LdCtrlTaskSegments', '', 'ldctrltaskptr', 'TaskPtr'])
    def test_an_unknown_command_is_refused(self, name):
        with refused():
            encode_task_event(name, {'LsmIdx': '1'})

    def test_the_unknown_command_is_refused_before_the_addressing_is_checked(self):
        with refused() as caught:
            encode_task_event('Other', {})

        assert caught.value.args[0].source != encode_refusal_for({})

    def test_an_lsm_target_is_addressed_by_the_index(self):
        event = encode_task_event('LdCtrlTaskPtr', {'LsmIdx': '12', 'InitPtr': '1', 'SavePtr': '2', 'SerialPtr': '3'})

        assert event['target'] == {'kind': 'runtime_lsm_object', 'lsm_index': 12}

    def test_an_object_type_target_names_type_and_occurrence(self):
        attrs = {'ObjType': '300', 'Occurrence': '2', 'InitPtr': '1', 'SavePtr': '2', 'SerialPtr': '3'}

        event = encode_task_event('LdCtrlTaskPtr', attrs)

        assert event['target'] == {'kind': 'runtime_object_type', 'object_type': 300, 'occurrence': 2}

    def test_the_occurrence_defaults_to_the_first_object(self):
        attrs = {'ObjType': '300', 'InitPtr': '1', 'SavePtr': '2', 'SerialPtr': '3'}

        assert encode_task_event('LdCtrlTaskPtr', attrs)['target']['occurrence'] == 0

    @pytest.mark.parametrize('attrs', [{}, {'LsmIdx': '1', 'ObjType': '3'}], ids=['neither', 'both'])
    def test_exactly_one_addressing_is_needed(self, attrs):
        with refused():
            encode_task_event('LdCtrlTaskPtr', attrs | {'InitPtr': '1', 'SavePtr': '2', 'SerialPtr': '3'})

    @pytest.mark.parametrize(('key', 'value', 'ok'), [
        ('LsmIdx', '255', True), ('LsmIdx', '256', False), ('LsmIdx', '-1', False), ('LsmIdx', '', False),
        ('LsmIdx', '1.5', False), ('LsmIdx', 'x', False), ('LsmIdx', '٣', False), ('LsmIdx', ' 1', False),
        ('ObjType', '65535', True), ('ObjType', '65536', False),
        ('Occurrence', '255', True), ('Occurrence', '256', False), ('Occurrence', '-1', False)], ids=safe_id)
    def test_the_target_numbers_are_bounded(self, key, value, ok):
        attrs = {'InitPtr': '1', 'SavePtr': '2', 'SerialPtr': '3'}
        attrs |= {key: value} if key != 'Occurrence' else {'ObjType': '3', 'Occurrence': value}

        if ok:
            encode_task_event('LdCtrlTaskPtr', attrs)
        else:
            with refused():
                encode_task_event('LdCtrlTaskPtr', attrs)

    def test_the_lowest_values_are_valid(self):
        attrs = {'ObjType': '0', 'Occurrence': '0', 'InitPtr': '0', 'SavePtr': '0', 'SerialPtr': '0'}

        assert encode_task_event('LdCtrlTaskPtr', attrs)['data_hex'] == '0303' + '00' * 8

    def test_the_event_is_a_write_of_the_load_control_property_without_object_resolution(self):
        event = encode_task_event('LdCtrlTaskCtrl1', {'LsmIdx': '3', 'Address': '1', 'Count': '1'})

        assert {k: v for k, v in event.items() if k not in {'target', 'data_hex'}} == {
            'procedure': 'DMP_LoadStateMachineWrite_RCo_IO', 'property_id': 5, 'start_index': 1, 'count': 1,
            'object_resolved': False, 'response_validation_required': True}


def encode_refusal_for(attrs):
    """The source text of the refusal for an addressing that is not exactly one."""
    with refused() as caught:
        encode_task_event('LdCtrlTaskPtr', attrs)
    return caught.value.args[0].source


class TestEncodeTaskEventPayloads:
    def test_task_segment_holds_address_and_program_identity(self):
        event = encode_task_event('LdCtrlTaskSegment', {'LsmIdx': '3', 'Address': '4660'}, identity=IDENTITY)

        assert event['data_hex'] == '0302' '1234' '07' '0102' '0304' '05'

    def test_task_pointer_holds_the_three_pointers_and_two_reserved_bytes(self):
        attrs = {'LsmIdx': '3', 'InitPtr': '4097', 'SavePtr': '8194', 'SerialPtr': '12291'}

        assert encode_task_event('LdCtrlTaskPtr', attrs)['data_hex'] == '0303' '1001' '2002' '3003' '0000'

    def test_task_control_1_holds_address_count_and_five_reserved_bytes(self):
        attrs = {'LsmIdx': '3', 'Address': '4660', 'Count': '9'}

        assert encode_task_event('LdCtrlTaskCtrl1', attrs)['data_hex'] == '0304' '1234' '09' + '00' * 5

    def test_task_control_2_holds_callback_address_and_two_segments(self):
        attrs = {'LsmIdx': '3', 'Callback': '4097', 'Address': '8194', 'Seg0': '12291', 'Seg1': '16388'}

        assert encode_task_event('LdCtrlTaskCtrl2', attrs)['data_hex'] == '0305' '1001' '2002' '3003' '4004'

    @pytest.mark.parametrize(('name', 'key'), [('LdCtrlTaskSegment', 'Address'), ('LdCtrlTaskPtr', 'InitPtr'),
                                               ('LdCtrlTaskPtr', 'SavePtr'), ('LdCtrlTaskPtr', 'SerialPtr'),
                                               ('LdCtrlTaskCtrl1', 'Address'), ('LdCtrlTaskCtrl2', 'Callback'),
                                               ('LdCtrlTaskCtrl2', 'Address'), ('LdCtrlTaskCtrl2', 'Seg0'),
                                               ('LdCtrlTaskCtrl2', 'Seg1')])
    def test_every_word_is_bounded_to_16_bits(self, name, key):
        attrs = {'LsmIdx': '3', 'Address': '1', 'InitPtr': '1', 'SavePtr': '1', 'SerialPtr': '1', 'Count': '1',
                 'Callback': '1', 'Seg0': '1', 'Seg1': '1'}

        encode_task_event(name, attrs | {key: '65535'}, identity=IDENTITY)
        with refused():
            encode_task_event(name, attrs | {key: '65536'}, identity=IDENTITY)

    @pytest.mark.parametrize(('name', 'key'), [('LdCtrlTaskSegment', 'Address'), ('LdCtrlTaskPtr', 'InitPtr'),
                                               ('LdCtrlTaskPtr', 'SavePtr'), ('LdCtrlTaskPtr', 'SerialPtr'),
                                               ('LdCtrlTaskCtrl1', 'Address'), ('LdCtrlTaskCtrl1', 'Count'),
                                               ('LdCtrlTaskCtrl2', 'Callback'), ('LdCtrlTaskCtrl2', 'Address'),
                                               ('LdCtrlTaskCtrl2', 'Seg0'), ('LdCtrlTaskCtrl2', 'Seg1')])
    def test_a_missing_field_is_an_error(self, name, key):
        attrs = {'LsmIdx': '3', 'Address': '1', 'InitPtr': '1', 'SavePtr': '1', 'SerialPtr': '1', 'Count': '1',
                 'Callback': '1', 'Seg0': '1', 'Seg1': '1'}
        del attrs[key]

        with refused():
            encode_task_event(name, attrs, identity=IDENTITY)

    def test_the_count_of_task_control_1_is_one_byte(self):
        attrs = {'LsmIdx': '3', 'Address': '1', 'Count': '255'}

        assert encode_task_event('LdCtrlTaskCtrl1', attrs)['data_hex'].endswith('ff' + '00' * 5)
        with refused():
            encode_task_event('LdCtrlTaskCtrl1', attrs | {'Count': '256'})

    def test_other_tasks_ignore_the_identity(self):
        attrs = {'LsmIdx': '3', 'Address': '1', 'Count': '1'}

        assert encode_task_event('LdCtrlTaskCtrl1', attrs, identity=None) == encode_task_event(
            'LdCtrlTaskCtrl1', attrs, identity=IDENTITY)

    def test_an_unused_attribute_is_ignored(self):
        attrs = {'LsmIdx': '3', 'Address': '1', 'Count': '1', 'Extra': 'x'}

        assert encode_task_event('LdCtrlTaskCtrl1', attrs)['data_hex'].startswith('0304')


class TestTaskSegmentIdentity:
    attrs = {'LsmIdx': '3', 'Address': '1'}

    def encode(self, identity):
        return encode_task_event('LdCtrlTaskSegment', self.attrs, identity=identity)

    @pytest.mark.parametrize('identity', [None, [], 'x', 5, (1, 2)], ids=safe_id)
    def test_an_identity_that_is_no_dict_is_refused(self, identity):
        with refused():
            self.encode(identity)

    @pytest.mark.parametrize('key', ['pei_type', 'manufacturer', 'number', 'version'])
    def test_a_missing_part_of_the_identity_is_refused(self, key):
        with refused():
            self.encode({k: v for k, v in IDENTITY.items() if k != key})

    @pytest.mark.parametrize(('key', 'limit'), [('pei_type', 255), ('manufacturer', 65535), ('number', 65535),
                                                ('version', 255)])
    def test_every_part_is_bounded(self, key, limit):
        assert self.encode(IDENTITY | {key: limit})
        assert self.encode(IDENTITY | {key: 0})
        for bad in (limit + 1, -1):
            with refused():
                self.encode(IDENTITY | {key: bad})

    @pytest.mark.parametrize('bad', [True, '1', 1.0, None])
    def test_a_part_that_is_no_integer_is_refused(self, bad):
        for key in IDENTITY:
            with refused():
                self.encode(IDENTITY | {key: bad})

    def test_the_numbers_are_big_endian(self):
        data = self.encode({'pei_type': 0, 'manufacturer': 1, 'number': 256, 'version': 0})['data_hex']

        assert data == '0302' '0001' '00' '0001' '0100' '00'


def program_app(*, style='2', patch=None, pei='5', resources=(), mask_resources=None, static=None):
    """A System B product with an application load control at object 4 and the given management style.
    `static` replaces the Options element that `patch` would write."""
    program = PROGRAM + (f' PeiType="{pei}"' if pei is not None else '')
    if static is None:
        static = (f'<Options LegacyPatchManufacturerIdInTaskSegment="{patch}"/>' if patch is not None else '')
    base = [style_resource('Constant', style)] if style is not None else []
    base += [resource('ApplicationLoadControl', space='SystemProperty', ref=4, pid=5, length=10,
                      flavour='LoadControl_Bcu2')]
    return with_mask(make_app(program=program, static=static), hawk(mask_resources or [*base, *resources]))


def segment_op(index=0, **attributes):
    return {'operation': 'LdCtrlTaskSegment', 'attributes': {'LsmIdx': '4', 'Address': '4096'} | attributes,
            'index': index}


def plan_of(*operations, blockers=()):
    return {'operations': [copy.deepcopy(o) for o in operations], 'blockers': list(blockers)}


def bound(app, *operations, image=None, blockers=()):
    return bind_task_events(app, {} if image is None else image, plan_of(*operations, blockers=blockers))


class TestBindingOfTheApplicationTask:
    def test_a_device_in_lsm_style_gets_the_program_identity_of_the_product(self):
        result = bound(program_app(style='2'), segment_op())

        assert result['task_bindings'][0]['identity'] == {'manufacturer': 0x83, 'number': 176, 'version': 11,
                                                          'pei_type': 5}

    def test_the_event_carries_that_identity(self):
        result = bound(program_app(style='2'), segment_op())

        assert result['operations'][0]['prepared_load_event']['data_hex'] == '0302' '1000' '05' '0083' '00b0' '0b'

    def test_the_binding_names_index_operation_and_source(self):
        result = bound(program_app(style='2'), segment_op(index=7))

        assert result['task_bindings'] == [{
            'index': 7, 'operation': 'LdCtrlTaskSegment', 'source': 'ets_task_identity',
            'identity': {'manufacturer': 0x83, 'number': 176, 'version': 11, 'pei_type': 5},
            'online_context_supplied': False, 'online_context_required': False}]

    def test_the_plan_is_complete_without_blockers(self):
        assert bound(program_app(), segment_op())['resource_binding_complete'] is True

    def test_a_device_in_simple_style_gets_the_legacy_identity(self):
        result = bound(program_app(style='1'), segment_op())

        assert result['task_bindings'][0]['identity'] == {'manufacturer': 2, 'number': 0, 'version': 255,
                                                          'pei_type': 5}

    def test_the_pei_type_of_the_program_is_part_of_the_identity(self):
        result = bound(program_app(pei='200'), segment_op())

        assert result['task_bindings'][0]['identity']['pei_type'] == 200

    def test_the_pei_type_is_one_byte(self):
        assert bound(program_app(pei='255'), segment_op())['task_bindings']
        with refused():
            bound(program_app(pei='256'), segment_op())

    def test_a_program_without_pei_type_is_refused(self):
        with refused():
            bound(program_app(pei=None), segment_op())

    def test_the_object_type_3_names_the_application_too(self):
        op = segment_op()
        op['attributes'] = {'ObjType': '3', 'Address': '4096'}

        result = bound(program_app(), op)

        assert result['task_bindings'][0]['source'] == 'ets_task_identity'

    def test_the_input_plan_is_not_changed(self):
        plan = plan_of(segment_op())
        before = copy.deepcopy(plan)

        bind_task_events(program_app(), {}, plan)

        assert plan == before

    def test_blockers_of_the_input_plan_stay(self):
        result = bound(program_app(), segment_op(), blockers=[{'code': 'earlier'}])

        assert result['blockers'] == [{'code': 'earlier'}] and result['resource_binding_complete'] is False

    def test_an_existing_binding_list_is_replaced(self):
        plan = plan_of(segment_op())
        plan['task_bindings'] = [{'stale': True}]

        result = bind_task_events(program_app(), {}, plan)

        assert len(result['task_bindings']) == 1 and 'stale' not in result['task_bindings'][0]

    def test_the_lsm_of_the_snapshot_serves_when_the_mask_has_no_control(self):
        app = program_app(mask_resources=[style_resource('Constant', '2')])
        image = {'source_snapshot': {'application_object': 4}}

        result = bound(app, segment_op(), image=image)

        assert result['task_bindings'][0]['source'] == 'ets_task_identity'

    def test_the_lsm_of_the_mask_wins_over_the_snapshot(self):
        image = {'source_snapshot': {'application_object': 9}}

        result = bound(program_app(), segment_op(), image=image)

        assert result['task_bindings'][0]['source'] == 'ets_task_identity'

    @pytest.mark.parametrize('index', ['0', '5'])
    def test_another_lsm_is_an_unresolved_resource_context(self, index):
        result = bound(program_app(), segment_op(LsmIdx=index))

        assert result['blockers'] == [{'code': 'task_resource_context_unresolved', 'index': 0,
                                       'lsm_index': int(index)}]
        assert result['task_bindings'] == [] and result['resource_binding_complete'] is False

    def test_an_object_type_other_than_the_application_is_an_unresolved_resource_context(self):
        op = segment_op()
        op['attributes'] = {'ObjType': '9', 'Address': '1'}

        result = bound(program_app(), op)

        assert result['blockers'] == [{'code': 'task_resource_context_unresolved', 'index': 0, 'lsm_index': None}]

    def test_an_unresolved_resource_context_does_not_stop_the_following_operations(self):
        result = bound(program_app(), segment_op(index=1, LsmIdx='5'), segment_op(index=2, LsmIdx='1'))

        assert [b['index'] for b in result['task_bindings']] == [2]

    def test_a_blocked_operation_gets_no_prepared_event(self):
        result = bound(program_app(), segment_op(LsmIdx='5'))

        assert 'prepared_load_event' not in result['operations'][0]

    def test_a_blocker_names_the_position_of_the_operation(self):
        result = bound(program_app(), segment_op(index=11, LsmIdx='5'))

        assert result['blockers'][0]['index'] == 11


class TestBindingOfTheTableTasks:
    @pytest.mark.parametrize('field', [{'LsmIdx': '1'}, {'LsmIdx': '2'}, {'ObjType': '1'}, {'ObjType': '2'}])
    def test_table_tasks_need_no_identity(self, field):
        op = {'operation': 'LdCtrlTaskSegment', 'attributes': field | {'Address': '4096'}, 'index': 3}

        result = bound(program_app(), op)

        assert result['task_bindings'][0]['source'] == 'table_task_identity_not_applicable'
        assert result['task_bindings'][0]['identity'] == {'manufacturer': 0, 'number': 0, 'version': 0,
                                                          'pei_type': 0}

    def test_the_table_task_event_has_the_zero_identity(self):
        op = segment_op(LsmIdx='1')

        result = bound(program_app(), op)

        assert result['operations'][0]['prepared_load_event']['data_hex'] == '0302' '1000' '00' '0000' '0000' '00'

    def test_a_table_task_does_not_need_a_pei_type(self):
        result = bound(program_app(pei=None), segment_op(LsmIdx='1'))

        assert result['resource_binding_complete'] is True

    def test_a_table_task_does_not_need_a_resolved_management_style(self):
        app = program_app(style=None)

        assert bound(app, segment_op(LsmIdx='2'))['resource_binding_complete'] is True

    def test_a_table_task_binds_even_with_an_unresolved_application_lsm(self):
        app = program_app(mask_resources=[style_resource('Constant', '2')])

        assert bound(app, segment_op(LsmIdx='2'))['task_bindings']

    @pytest.mark.parametrize('operation', ['LdCtrlTaskPtr', 'LdCtrlTaskCtrl1', 'LdCtrlTaskCtrl2'])
    def test_other_tasks_keep_their_explicit_fields(self, operation):
        attrs = {'LsmIdx': '9', 'InitPtr': '1', 'SavePtr': '2', 'SerialPtr': '3', 'Address': '4', 'Count': '5',
                 'Callback': '6', 'Seg0': '7', 'Seg1': '8'}
        op = {'operation': operation, 'attributes': attrs, 'index': 2}

        result = bound(program_app(), op)

        assert result['task_bindings'] == [{'index': 2, 'operation': operation, 'source': 'explicit_control_fields',
                                            'identity': None, 'online_context_supplied': False,
                                            'online_context_required': False}]
        assert result['operations'][0]['prepared_load_event']['data_hex'].startswith('03')

    def test_a_task_with_an_invalid_field_is_a_blocker_with_its_detail(self):
        op = {'operation': 'LdCtrlTaskCtrl1', 'attributes': {'LsmIdx': '3', 'Address': 'x', 'Count': '1'},
              'index': 4}

        result = bound(program_app(), op)

        blocker = result['blockers'][0]
        assert (blocker['code'], blocker['index']) == ('task_fields_unresolved', 4)
        assert blocker['detail'] not in ('', 'None') and result['task_bindings'] == []
        assert 'prepared_load_event' not in result['operations'][0]

    def test_a_task_without_addressing_is_a_blocker(self):
        op = {'operation': 'LdCtrlTaskPtr', 'attributes': {'InitPtr': '1', 'SavePtr': '2', 'SerialPtr': '3'},
              'index': 4}

        result = bound(program_app(), op)

        assert result['blockers'][0]['code'] == 'task_fields_unresolved'

    def test_an_invalid_field_does_not_stop_the_following_operations(self):
        bad = {'operation': 'LdCtrlTaskCtrl1', 'attributes': {'LsmIdx': '3'}, 'index': 1}
        good = {'operation': 'LdCtrlTaskCtrl1', 'attributes': {'LsmIdx': '3', 'Address': '1', 'Count': '1'},
                'index': 2}

        result = bound(program_app(), bad, good)

        assert [b['index'] for b in result['task_bindings']] == [2]

    def test_operations_that_are_no_tasks_stay_unchanged(self):
        op = {'operation': 'LdCtrlLoad', 'attributes': {'LsmIdx': '3'}, 'index': 0}

        result = bound(program_app(), op)

        assert result['operations'] == [op] and result['task_bindings'] == []

    def test_an_operation_that_is_no_task_does_not_stop_the_following_tasks(self):
        other = {'operation': 'LdCtrlLoad', 'attributes': {'LsmIdx': '3'}, 'index': 0}

        result = bound(program_app(), other, segment_op(index=1, LsmIdx='1'))

        assert [b['index'] for b in result['task_bindings']] == [1]

    def test_every_task_is_bound_in_order(self):
        first = segment_op(index=1, LsmIdx='1')
        second = {'operation': 'LdCtrlTaskCtrl1', 'attributes': {'LsmIdx': '3', 'Address': '1', 'Count': '1'},
                  'index': 2}

        result = bound(program_app(), first, second)

        assert [b['index'] for b in result['task_bindings']] == [1, 2]

    def test_a_plan_without_operations_has_no_bindings(self):
        result = bound(program_app())

        assert result['task_bindings'] == [] and result['resource_binding_complete'] is True


class TestUnresolvedManagementStyle:
    @pytest.mark.parametrize('style', [None, '3'], ids=['no style resource', 'unknown constant'])
    def test_an_application_task_without_a_known_style_is_blocked(self, style):
        result = bound(program_app(style=style), segment_op(index=6))

        assert result['blockers'] == [{'code': 'task_management_style_unresolved', 'index': 6}]
        assert result['resource_binding_complete'] is False and result['task_bindings'] == []

    def test_a_memory_style_without_a_recorded_style_is_blocked(self):
        app = program_app(mask_resources=[style_resource('StandardMemory', '100'),
                                          resource('ApplicationLoadControl', space='SystemProperty', ref=4, pid=5)])

        result = bound(app, segment_op())

        assert result['blockers'][0]['code'] == 'task_management_style_unresolved'

    @pytest.mark.parametrize(('recorded', 'manufacturer'), [('simple', 2), ('lsm', 0x83)])
    def test_a_recorded_memory_style_is_used(self, recorded, manufacturer):
        app = program_app(mask_resources=[style_resource('StandardMemory', '100'),
                                          resource('ApplicationLoadControl', space='SystemProperty', ref=4, pid=5)])
        image = {'source_snapshot': {'management_style': recorded}}

        result = bound(app, segment_op(), image=image)

        assert result['task_bindings'][0]['identity']['manufacturer'] == manufacturer

    def test_a_blocked_operation_does_not_stop_the_next_one(self):
        result = bound(program_app(style=None), segment_op(index=1), segment_op(index=2, LsmIdx='1'))

        assert [b['index'] for b in result['task_bindings']] == [2]


ONLINE = bytes.fromhex('0123' '000b5e0b')[:5]


def patched_app(*, resources=None, patch='true'):
    declared = [identity_resource()] if resources is None else resources
    return program_app(style='1', patch=patch, resources=declared)


class TestLegacyManufacturerPatch:
    def test_the_option_is_ignored_by_a_device_in_lsm_style(self):
        app = program_app(style='2', patch='true', resources=[identity_resource()])

        result = bound(app, segment_op(), image={'load_context': {'online_task_identity_hex': ONLINE.hex()}})

        assert result['task_bindings'][0]['identity']['manufacturer'] == 0x83
        assert 'task_context_request' not in result['operations'][0]

    def test_without_the_option_the_online_identity_is_not_read(self):
        app = program_app(style='1', patch='false', resources=[identity_resource()])

        result = bound(app, segment_op())

        assert 'task_context_request' not in result['operations'][0]
        assert result['task_bindings'][0]['online_context_required'] is False

    def test_an_options_element_without_the_attribute_means_no_patch(self):
        app = program_app(style='1', static='<Options/>', resources=[identity_resource()])

        result = bound(app, segment_op())

        assert result['resource_binding_complete'] is True
        assert 'task_context_request' not in result['operations'][0]

    def test_a_missing_option_means_no_patch(self):
        app = program_app(style='1', patch=None, resources=[identity_resource()])

        assert 'task_context_request' not in bound(app, segment_op())['operations'][0]

    @pytest.mark.parametrize('value', ['TRUE', '1', '', 'yes'])
    def test_an_invalid_option_is_refused(self, value):
        with refused():
            bound(program_app(patch=value), segment_op())

    def test_the_option_is_checked_even_without_task_operations(self):
        with refused():
            bound(program_app(patch='maybe'))

    def test_the_patch_requests_the_application_id_property_of_the_device(self):
        result = bound(patched_app(), segment_op())

        assert result['operations'][0]['task_context_request'] == {'object_index': 4, 'property_id': 13,
                                                                   'start_index': 1, 'count': 1}
        assert result['task_bindings'][0]['online_context_required'] is True
        assert result['task_bindings'][0]['online_context_supplied'] is False
        assert 'expected_online_task_identity_hex' not in result['operations'][0]

    def test_the_request_names_the_object_of_the_resource(self):
        app = patched_app(resources=[identity_resource(ref='9')])

        assert bound(app, segment_op())['operations'][0]['task_context_request']['object_index'] == 9

    def test_the_manufacturer_of_the_device_replaces_the_legacy_manufacturer(self):
        image = {'load_context': {'online_task_identity_hex': ONLINE.hex()}}

        result = bound(patched_app(), segment_op(), image=image)

        assert result['task_bindings'][0]['identity'] == {'manufacturer': 0x0123, 'number': 0, 'version': 255,
                                                          'pei_type': 5}
        assert result['operations'][0]['expected_online_task_identity_hex'] == ONLINE.hex()
        assert result['task_bindings'][0]['online_context_supplied'] is True

    @pytest.mark.parametrize('online', ['', '0123', '0123000b5e0b', '012300'])
    def test_an_online_identity_of_another_length_keeps_the_legacy_manufacturer(self, online):
        image = {'load_context': {'online_task_identity_hex': online}}

        result = bound(patched_app(), segment_op(), image=image)

        assert result['task_bindings'][0]['identity']['manufacturer'] == 2
        assert result['operations'][0]['expected_online_task_identity_hex'] == online

    def test_an_online_identity_with_odd_hex_is_an_error(self):
        image = {'load_context': {'online_task_identity_hex': 'abc'}}

        with pytest.raises(ValueError):
            bound(patched_app(), segment_op(), image=image)

    def test_an_image_without_online_identity_supplies_none(self):
        image = {'load_context': {}}

        result = bound(patched_app(), segment_op(), image=image)

        assert result['task_bindings'][0]['online_context_supplied'] is False

    @pytest.mark.parametrize('resources', [
        [], [identity_resource(), identity_resource()], [identity_resource(access='local2')],
        [identity_resource(access=None)], [identity_resource('PeiprogId')]],
        ids=['none', 'two', 'not remote', 'no access', 'other name'])
    def test_without_one_remote_application_id_resource_the_patch_cannot_be_resolved(self, resources):
        result = bound(patched_app(resources=resources), segment_op(index=3))

        assert result['blockers'] == [{'code': 'online_task_identity_resource_unresolved', 'index': 3}]
        assert result['task_bindings'] == [] and 'task_context_request' not in result['operations'][0]

    @pytest.mark.parametrize('changes', [{'space': 'Constant'}, {'space': None}, {'pid': '14'}, {'pid': None}],
                             ids=repr)
    def test_a_resource_that_is_no_system_property_13_cannot_be_resolved(self, changes):
        result = bound(patched_app(resources=[identity_resource(**changes)]), segment_op(index=3))

        assert result['blockers'] == [{'code': 'online_task_identity_resource_unresolved', 'index': 3}]
        assert result['task_bindings'] == []

    def test_a_resource_without_location_cannot_be_resolved(self):
        app = patched_app(resources=[resource('ApplicationId', length=5)])

        assert bound(app, segment_op())['blockers'][0]['code'] == 'online_task_identity_resource_unresolved'

    def test_the_patch_applies_to_the_application_task_only(self):
        result = bound(patched_app(resources=[]), segment_op(index=1, LsmIdx='1'))

        assert result['blockers'] == [] and result['task_bindings'][0]['index'] == 1

    def test_an_unresolved_patch_does_not_stop_the_following_operations(self):
        result = bound(patched_app(resources=[]), segment_op(index=1), segment_op(index=2, LsmIdx='1'))

        assert [b['index'] for b in result['task_bindings']] == [2]

    def test_a_resource_without_system_property_location_does_not_stop_the_following_operations(self):
        app = patched_app(resources=[identity_resource(space='Constant')])

        result = bound(app, segment_op(index=1), segment_op(index=2, LsmIdx='1'))

        assert [b['index'] for b in result['task_bindings']] == [2]

    def test_the_legacy_identity_does_not_leak_between_operations(self):
        image = {'load_context': {'online_task_identity_hex': ONLINE.hex()}}

        first, second = bound(patched_app(), segment_op(index=1), segment_op(index=2), image=image)['task_bindings']

        assert first['identity'] is not second['identity']


class TestProductProjectImage:
    """A product project image has no captured reading: its `source_snapshot` is `None`."""

    def test_the_application_task_binds_without_a_snapshot(self):
        result = bound(program_app(), segment_op(), image={'source_snapshot': None})

        assert result['task_bindings'][0]['source'] == 'ets_task_identity'

    def test_a_task_of_an_unknown_lsm_is_a_blocker_when_the_mask_has_no_application_control(self):
        app = program_app(mask_resources=[style_resource('Constant', '2')])

        result = bound(app, segment_op(LsmIdx='5'), image={'source_snapshot': None})

        assert result['blockers'][0]['code'] == 'task_resource_context_unresolved'
