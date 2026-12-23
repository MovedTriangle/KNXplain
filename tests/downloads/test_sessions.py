"""Connection sections of a load plan: every device operation runs inside one explicit connection section."""
import pytest

from downloads.ids import safe_id
from downloads.runtime_fakes import numbered, step
from knxplain.downloads.sessions import LOCAL, unload_only_lsms, validate_sections
from knxplain.transport.apdu import APDUError

CONNECT, DISCONNECT, RESTART = 'LdCtrlConnect', 'LdCtrlDisconnect', 'LdCtrlRestart'
LOAD, UNLOAD, DONE = 'LdCtrlLoad', 'LdCtrlUnload', 'LdCtrlLoadCompleted'


def plan(*names_or_steps):
    return numbered(*(step(n) if isinstance(n, str) else n for n in names_or_steps))


def lsm(name, ref):
    return step(name, LsmIdx=ref)


class TestLocalOperations:
    def test_the_local_operations_are_progress_delay_and_map_error(self):
        assert LOCAL == {'LdCtrlProgressText', 'LdCtrlDelay', 'LdCtrlMapError'}

    @pytest.mark.parametrize('name', sorted(LOCAL))
    def test_a_local_operation_needs_no_connection(self, name):
        operations = plan(name, CONNECT, name, RESTART, name, DISCONNECT)

        assert validate_sections(operations) == set()

    def test_a_device_operation_before_the_connection_is_refused(self):
        with pytest.raises(APDUError):
            validate_sections(plan('LdCtrlWriteProp', CONNECT, RESTART))

    def test_a_device_operation_after_the_disconnect_is_refused(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, DISCONNECT, 'LdCtrlWriteProp', RESTART))

    @pytest.mark.parametrize('name', ['LdCtrlWriteProp', 'LdCtrlCompareMem', 'LdCtrlWriteRelMem',
                                      'LdCtrlLoadImageProp'])
    def test_a_device_operation_inside_the_section_is_allowed(self, name):
        assert validate_sections(plan(CONNECT, name, RESTART)) == set()


class TestConnect:
    def test_a_second_connect_without_disconnect_is_refused(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, CONNECT, RESTART))

    def test_a_connect_after_a_disconnect_opens_a_new_section(self):
        assert validate_sections(plan(CONNECT, DISCONNECT, CONNECT, RESTART)) == set()

    def test_a_plan_without_any_connect_is_incomplete(self):
        with pytest.raises(APDUError):
            validate_sections(plan(RESTART))

    def test_an_empty_plan_is_incomplete(self):
        with pytest.raises(APDUError):
            validate_sections([])

    def test_a_plan_of_only_local_operations_is_incomplete(self):
        with pytest.raises(APDUError):
            validate_sections(plan('LdCtrlDelay', 'LdCtrlProgressText'))


class TestCompletionProtocol:
    def test_a_plan_without_restart_is_incomplete(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, 'LdCtrlWriteProp', DISCONNECT))

    def test_a_disconnect_without_connection_is_refused(self):
        with pytest.raises(APDUError):
            validate_sections(plan(DISCONNECT, CONNECT, RESTART))

    def test_a_second_disconnect_is_refused(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, DISCONNECT, DISCONNECT, RESTART))

    def test_a_restart_without_connection_is_refused(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, DISCONNECT, RESTART))

    def test_a_restart_at_the_end_reconnects_by_itself_and_ends_with_the_disconnect(self):
        assert validate_sections(plan(CONNECT, 'LdCtrlWriteProp', RESTART, DISCONNECT)) == set()

    def test_a_restart_at_the_end_may_stand_alone(self):
        assert validate_sections(plan(CONNECT, RESTART)) == set()

    def test_a_device_operation_after_a_restart_without_connect_is_refused(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, RESTART, 'LdCtrlWriteProp'))

    def test_a_restart_followed_by_another_restart_is_refused(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, RESTART, RESTART))

    def test_a_restart_followed_by_a_device_operation_lacks_the_reconnect(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, RESTART, 'LdCtrlCompareProp', DISCONNECT))

    def test_a_restart_followed_by_connect_is_an_explicit_reconnect_named_by_its_index(self):
        operations = numbered(step(CONNECT), step('LdCtrlWriteProp'), step(RESTART), step(CONNECT), step(RESTART))
        operations[2]['index'] = 40

        assert validate_sections(operations) == {40}

    def test_local_operations_between_restart_and_connect_do_not_hide_the_reconnect(self):
        operations = plan(CONNECT, RESTART, 'LdCtrlDelay', 'LdCtrlProgressText', 'LdCtrlMapError', CONNECT, RESTART)

        assert validate_sections(operations) == {1}

    def test_local_operations_after_the_last_restart_leave_it_a_checked_reconnect(self):
        assert validate_sections(plan(CONNECT, RESTART, 'LdCtrlDelay')) == set()

    def test_two_explicit_reconnects_are_both_named(self):
        operations = plan(CONNECT, RESTART, CONNECT, RESTART, CONNECT, RESTART)

        assert validate_sections(operations) == {1, 3}

    def test_the_explicit_reconnect_opens_its_own_section(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, RESTART, CONNECT, CONNECT, RESTART))

    def test_a_restart_in_the_middle_with_a_following_connect_leaves_the_connection_closed(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, RESTART, 'LdCtrlWriteProp', CONNECT, RESTART))


class TestLoadPhases:
    def test_a_loaded_lsm_may_end_the_section(self):
        operations = plan(CONNECT, lsm(LOAD, 3), lsm(DONE, 3), RESTART)

        assert validate_sections(operations) == set()

    def test_an_lsm_that_is_still_loading_blocks_the_disconnect(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, lsm(LOAD, 3), DISCONNECT, RESTART))

    def test_an_lsm_that_is_still_loading_blocks_the_restart(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, lsm(LOAD, 3), RESTART))

    def test_an_unloaded_lsm_blocks_the_end_of_the_section(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, lsm(UNLOAD, 3), RESTART))

    def test_an_lsm_that_only_is_unloaded_may_end_when_the_plan_names_it_unload_only(self):
        operations = plan(CONNECT, lsm(UNLOAD, 3), RESTART)

        assert validate_sections(operations, unload_only=frozenset({3})) == set()

    def test_another_unload_only_lsm_does_not_help(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, lsm(UNLOAD, 3), RESTART), unload_only=frozenset({4}))

    def test_an_unload_only_lsm_that_is_loading_still_blocks(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, lsm(LOAD, 3), RESTART), unload_only=frozenset({3}))

    def test_an_unloaded_lsm_that_is_loaded_afterwards_may_end(self):
        operations = plan(CONNECT, lsm(UNLOAD, 3), lsm(LOAD, 3), lsm(DONE, 3), RESTART)

        assert validate_sections(operations) == set()

    def test_a_loaded_lsm_that_is_unloaded_again_blocks(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, lsm(LOAD, 3), lsm(DONE, 3), lsm(UNLOAD, 3), RESTART))

    def test_every_lsm_must_finish(self):
        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, lsm(LOAD, 3), lsm(DONE, 3), lsm(LOAD, 4), RESTART))

    def test_the_lsm_number_is_read_as_integer(self):
        operations = plan(CONNECT, lsm(LOAD, '03'), lsm(DONE, 3), RESTART)

        assert validate_sections(operations) == set()

    def test_the_prepared_attributes_win_over_the_plan_attributes(self):
        load = dict(lsm(LOAD, 3), prepared_attributes={'LsmIdx': '8'})
        done = lsm(DONE, 3)

        with pytest.raises(APDUError):
            validate_sections(plan(CONNECT, load, done, RESTART))

    def test_the_prepared_attributes_of_the_end_name_the_lsm_it_completes(self):
        load = dict(lsm(LOAD, 3), prepared_attributes={'LsmIdx': '8'})
        done = dict(lsm(DONE, 3), prepared_attributes={'LsmIdx': '8'})
        other = lsm(DONE, 3)

        assert validate_sections(plan(CONNECT, load, done, other, RESTART)) == set()

    def test_a_phase_check_is_done_at_the_disconnect_of_every_section(self):
        operations = plan(CONNECT, lsm(LOAD, 3), DISCONNECT, CONNECT, lsm(DONE, 3), RESTART)

        with pytest.raises(APDUError):
            validate_sections(operations)

    def test_the_other_operations_do_not_change_a_phase(self):
        operations = plan(CONNECT, lsm(LOAD, 3), 'LdCtrlWriteProp', lsm(DONE, 3), 'LdCtrlCompareProp', RESTART)

        assert validate_sections(operations) == set()


class TestCoupledLsms:
    def test_a_completion_also_completes_the_lsms_that_were_only_unloaded(self):
        operations = plan(CONNECT, lsm(UNLOAD, 2), lsm(LOAD, 3), lsm(DONE, 3), RESTART)

        assert validate_sections(operations, coupled={3: (2,)}) == set()

    def test_without_the_coupling_the_unloaded_lsm_blocks(self):
        operations = plan(CONNECT, lsm(UNLOAD, 2), lsm(LOAD, 3), lsm(DONE, 3), RESTART)

        with pytest.raises(APDUError):
            validate_sections(operations)

    def test_a_coupling_that_names_another_lsm_does_not_help(self):
        operations = plan(CONNECT, lsm(UNLOAD, 2), lsm(LOAD, 3), lsm(DONE, 3), RESTART)

        with pytest.raises(APDUError):
            validate_sections(operations, coupled={4: (2,)})

    def test_a_coupled_lsm_that_is_loading_is_not_completed_by_the_other(self):
        operations = plan(CONNECT, lsm(LOAD, 2), lsm(LOAD, 3), lsm(DONE, 3), RESTART)

        with pytest.raises(APDUError):
            validate_sections(operations, coupled={3: (2,)})

    def test_a_coupled_lsm_that_was_never_touched_does_not_appear(self):
        operations = plan(CONNECT, lsm(LOAD, 3), lsm(DONE, 3), RESTART)

        assert validate_sections(operations, coupled={3: (2,)}) == set()

    def test_the_coupling_applies_only_at_the_completion(self):
        operations = plan(CONNECT, lsm(UNLOAD, 2), lsm(LOAD, 3), RESTART)

        with pytest.raises(APDUError):
            validate_sections(operations, coupled={3: (2,)})

    def test_the_coupling_applies_to_every_coupled_lsm(self):
        operations = plan(CONNECT, lsm(UNLOAD, 1), lsm(UNLOAD, 2), lsm(LOAD, 3), lsm(DONE, 3), RESTART)

        assert validate_sections(operations, coupled={3: (1, 2)}) == set()

    def test_a_coupling_does_not_reach_the_lsms_of_the_unload_command(self):
        operations = plan(CONNECT, lsm(LOAD, 3), lsm(DONE, 3), lsm(UNLOAD, 2), RESTART)

        with pytest.raises(APDUError):
            validate_sections(operations, coupled={2: (3,)})

    def test_an_unload_does_not_complete_the_lsms_coupled_to_it(self):
        operations = plan(CONNECT, lsm(UNLOAD, 2), lsm(UNLOAD, 3), RESTART)

        with pytest.raises(APDUError):
            validate_sections(operations, coupled={3: (2,)}, unload_only=frozenset({3}))

    def test_a_none_coupling_means_no_coupling(self):
        assert validate_sections(plan(CONNECT, RESTART), coupled=None) == set()


class TestUnloadOnlyLsms:
    def test_an_lsm_that_is_only_unloaded_is_named(self):
        assert unload_only_lsms([step(UNLOAD, LsmIdx=3)]) == frozenset({3})

    def test_the_result_is_a_frozenset(self):
        assert type(unload_only_lsms([])) is frozenset

    def test_no_operation_gives_none(self):
        assert unload_only_lsms([]) == frozenset()

    def test_an_lsm_that_is_loaded_afterwards_is_not_named(self):
        assert unload_only_lsms([step(UNLOAD, LsmIdx=3), step(LOAD, LsmIdx=3)]) == frozenset()

    def test_an_lsm_that_is_completed_afterwards_is_not_named(self):
        assert unload_only_lsms([step(UNLOAD, LsmIdx=3), step(DONE, LsmIdx=3)]) == frozenset()

    def test_an_lsm_that_is_only_loaded_is_not_named(self):
        assert unload_only_lsms([step(LOAD, LsmIdx=3), step(DONE, LsmIdx=3)]) == frozenset()

    def test_only_the_lsms_without_load_are_named(self):
        operations = [step(UNLOAD, LsmIdx=1), step(UNLOAD, LsmIdx=2), step(LOAD, LsmIdx=2), step(UNLOAD, LsmIdx=3)]

        assert unload_only_lsms(operations) == frozenset({1, 3})

    def test_an_unload_twice_names_the_lsm_once(self):
        assert unload_only_lsms([step(UNLOAD, LsmIdx=3), step(UNLOAD, LsmIdx=3)]) == frozenset({3})

    def test_a_load_of_another_lsm_does_not_hide_the_unload(self):
        assert unload_only_lsms([step(UNLOAD, LsmIdx=3), step(LOAD, LsmIdx=4)]) == frozenset({3})

    def test_other_operations_are_ignored_even_without_attributes_of_an_lsm(self):
        operations = [step(CONNECT), step('LdCtrlWriteProp', ObjIdx=3), step(UNLOAD, LsmIdx=3)]

        assert unload_only_lsms(operations) == frozenset({3})

    def test_the_lsm_number_is_an_integer(self):
        assert unload_only_lsms([step(UNLOAD, LsmIdx='07')]) == frozenset({7})

    @pytest.mark.parametrize('name', ['LdCtrlRestart', 'LdCtrlCompareProp', 'LdCtrlWriteMem'])
    def test_an_operation_of_another_kind_never_names_an_lsm(self, name):
        assert unload_only_lsms([step(name, LsmIdx=3)]) == frozenset()

    def test_the_plan_attributes_decide_not_the_prepared_ones(self):
        unload = dict(step(UNLOAD, LsmIdx=3), prepared_attributes={'LsmIdx': '9'})

        assert unload_only_lsms([unload]) == frozenset({3})


class TestFirstProgrammingExample:
    """The ETS plan of a first programming unloads the application and ends without loading it."""

    def test_the_unload_only_lsm_set_feeds_the_section_check(self):
        operations = plan(CONNECT, lsm(UNLOAD, 4), RESTART)

        assert validate_sections(operations, unload_only=unload_only_lsms(operations)) == set()
