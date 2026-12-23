"""Control errors of a load plan: only a typed control error can be mapped or ignored, and never on a mutation."""
import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from downloads.runtime_fakes import engine, policy, run_scope
from knxplain.downloads.error_policy import ControlError, compare, mapping
from knxplain.transport.apdu import APDUError

COMPARES = ('LdCtrlCompareProp', 'LdCtrlCompareMem', 'LdCtrlCompareRelMem',
            'LdCtrlLoadImageProp', 'LdCtrlLoadImageMem', 'LdCtrlLoadImageRelMem')
MUTATIONS = ('LdCtrlWriteProp', 'LdCtrlWriteMem', 'LdCtrlWriteRelMem', 'LdCtrlLoad', 'LdCtrlUnload', 'LdCtrlRestart',
             'LdCtrlLoadCompleted', 'LdCtrlConnect')


def operation(name='LdCtrlCompareProp', *handlers):
    return {'operation': name, 'error_policy': list(handlers)}


def failing(cause='ResourceNotFound', message='no resource', **fields):
    def body():
        raise ControlError(cause, message, **fields)
    return body


class TestControlError:
    @pytest.mark.parametrize('cause', ['ResourceNotFound', 'CompareMismatch'])
    def test_the_two_known_causes_are_accepted(self, cause):
        assert ControlError(cause, 'text').cause == cause

    @pytest.mark.parametrize('cause', ['Timeout', 'Disconnect', '', 'resourcenotfound', None, 5], ids=safe_id)
    def test_any_other_cause_is_refused(self, cause):
        with pytest.raises(APDUError):
            ControlError(cause, 'text')

    def test_the_message_is_the_text_of_the_error(self):
        assert str(ControlError('CompareMismatch', 'differs')) == 'differs'

    def test_the_code_and_the_filter_default_to_none(self):
        error = ControlError('ResourceNotFound', 'x')

        assert error.code is None and error.control_filter is None

    def test_the_code_and_the_filter_are_kept(self):
        error = ControlError('ResourceNotFound', 'x', code=3, control_filter=9)

        assert (error.code, error.control_filter) == (3, 9)

    def test_it_is_a_value_error(self):
        assert isinstance(ControlError('ResourceNotFound', 'x'), ValueError)


class TestCompare:
    def test_a_true_condition_passes(self):
        assert compare(True, 'differs') is None

    @pytest.mark.parametrize('condition', [False, 0, None, '', b''], ids=safe_id)
    def test_a_false_condition_is_a_compare_mismatch(self, condition):
        with pytest.raises(ControlError) as caught:
            compare(condition, 'differs')

        assert caught.value.cause == 'CompareMismatch' and str(caught.value) == 'differs'

    @pytest.mark.parametrize('condition', [1, 'x', b'x', 2.5], ids=safe_id)
    def test_a_truthy_condition_passes(self, condition):
        assert compare(condition, 'differs') is None

    def test_a_mismatch_carries_no_code_and_no_filter(self):
        with pytest.raises(ControlError) as caught:
            compare(False, 'differs')

        assert caught.value.code is None and caught.value.control_filter is None


class TestMapping:
    def test_the_filter_the_original_and_the_mapped_error_are_returned_in_this_order(self):
        assert mapping({'LdCtrlFilter': '5', 'OriginalError': '6', 'MappedError': '7'}) == (5, 6, 7)

    def test_the_applies_to_attribute_is_allowed_and_ignored(self):
        attributes = {'LdCtrlFilter': '0', 'OriginalError': '1', 'MappedError': '2', 'AppliesTo': 'all'}

        assert mapping(attributes) == (0, 1, 2)

    def test_the_filter_may_be_255(self):
        assert mapping({'LdCtrlFilter': '255', 'OriginalError': '1', 'MappedError': '2'})[0] == 255

    def test_a_filter_above_255_is_refused(self):
        with refused():
            mapping({'LdCtrlFilter': '256', 'OriginalError': '1', 'MappedError': '2'})

    def test_the_original_and_the_mapped_error_may_be_large(self):
        assert mapping({'LdCtrlFilter': '1', 'OriginalError': '65536', 'MappedError': '4294967295'}) == (
            1, 65536, 4294967295)

    def test_an_error_above_32_bits_is_refused(self):
        with refused():
            mapping({'LdCtrlFilter': '1', 'OriginalError': '4294967296', 'MappedError': '2'})

    def test_an_unknown_field_is_refused(self):
        with pytest.raises(APDUError):
            mapping({'LdCtrlFilter': '1', 'OriginalError': '1', 'MappedError': '2', 'Extra': '1'})

    @pytest.mark.parametrize('missing', ['LdCtrlFilter', 'OriginalError', 'MappedError'])
    def test_a_missing_field_is_refused(self, missing):
        attributes = {'LdCtrlFilter': '1', 'OriginalError': '1', 'MappedError': '2'}
        del attributes[missing]

        with refused():
            mapping(attributes)

    @pytest.mark.parametrize('bad', ['-1', 'x', '', '1.5', ' 1'], ids=safe_id)
    def test_a_value_that_is_no_number_is_refused(self, bad):
        with refused():
            mapping({'LdCtrlFilter': '1', 'OriginalError': bad, 'MappedError': '2'})


class TestScopeWithoutError:
    def test_a_body_without_error_leaves_the_report_alone(self):
        e = engine()

        run_scope(e, operation(), lambda: None)

        assert e.report == {}

    @pytest.mark.parametrize('error', [ValueError('other'), KeyError('k'), APDUError('wire')])
    def test_an_error_that_is_no_control_error_passes_through(self, error):
        def body():
            raise error

        with pytest.raises(type(error)):
            run_scope(engine(), operation('LdCtrlCompareProp', policy('ResourceNotFound', 'true')), body)


class TestMutationsAreNeverSkipped:
    @pytest.mark.parametrize('name', MUTATIONS)
    def test_a_control_error_of_a_mutation_is_raised_even_when_the_policy_ignores_it(self, name):
        e = engine()

        with pytest.raises(ControlError):
            run_scope(e, operation(name, policy('ResourceNotFound', 'true')), failing())

        assert e.report == {}

    def test_a_mutation_is_not_mapped_either(self):
        e = engine((0, 5, 99))
        error = ControlError('ResourceNotFound', 'x', code=5, control_filter=1)

        def body():
            raise error

        with pytest.raises(ControlError):
            run_scope(e, operation('LdCtrlWriteProp'), body)

        assert error.code == 5

    @pytest.mark.parametrize('name', COMPARES)
    def test_a_comparison_or_image_load_may_be_ignored(self, name):
        e = engine()

        run_scope(e, operation(name, policy('ResourceNotFound', 'true')), failing())

        assert len(e.report['ignored_control_errors']) == 1


class TestIgnorePolicy:
    def test_without_a_policy_the_error_is_raised(self):
        with pytest.raises(ControlError):
            run_scope(engine(), {'operation': 'LdCtrlCompareProp'}, failing())

    def test_an_empty_policy_raises(self):
        with pytest.raises(ControlError):
            run_scope(engine(), operation(), failing())

    @pytest.mark.parametrize('ignore', ['false', 'True', 'TRUE', '1', 'yes', ''], ids=safe_id)
    def test_only_the_text_true_ignores(self, ignore):
        with pytest.raises(ControlError):
            run_scope(engine(), operation('LdCtrlCompareProp', policy('ResourceNotFound', ignore)), failing())

    def test_a_handler_without_ignore_attribute_raises(self):
        with pytest.raises(ControlError):
            run_scope(engine(), operation('LdCtrlCompareProp', policy('ResourceNotFound')), failing())

    def test_a_handler_for_another_cause_does_not_apply(self):
        with pytest.raises(ControlError):
            run_scope(engine(), operation('LdCtrlCompareProp', policy('CompareMismatch', 'true')), failing())

    def test_the_handler_of_the_cause_applies_among_others(self):
        e = engine()
        handlers = (policy('CompareMismatch', 'false'), policy('ResourceNotFound', 'true'))

        run_scope(e, operation('LdCtrlCompareProp', *handlers), failing())

        assert len(e.report['ignored_control_errors']) == 1

    def test_two_handlers_of_the_same_cause_are_ambiguous_and_raise(self):
        handlers = (policy('ResourceNotFound', 'true'), policy('ResourceNotFound', 'true'))

        with pytest.raises(ControlError):
            run_scope(engine(), operation('LdCtrlCompareProp', *handlers), failing())

    def test_a_compare_mismatch_can_be_ignored_too(self):
        e = engine()

        run_scope(e, operation('LdCtrlCompareMem', policy('CompareMismatch', 'true')), failing('CompareMismatch'))

        assert e.report['ignored_control_errors'][0]['cause'] == 'CompareMismatch'

    def test_the_raised_error_is_the_original_one(self):
        error = ControlError('ResourceNotFound', 'x')

        def body():
            raise error

        with pytest.raises(ControlError) as caught:
            run_scope(engine(), operation(), body)

        assert caught.value is error


class TestIgnoredReport:
    def test_the_ignored_error_is_recorded_with_operation_index_cause_code_and_message(self):
        e = engine(index=12)

        run_scope(e, operation('LdCtrlCompareProp', policy('ResourceNotFound', 'true')),
                  failing(message='gone', code=4, control_filter=2))

        assert e.report['ignored_control_errors'] == [
            {'operation_index': 12, 'cause': 'ResourceNotFound', 'code': 4, 'message': 'gone'}]

    def test_an_error_without_code_records_none(self):
        e = engine()

        run_scope(e, operation('LdCtrlCompareProp', policy('ResourceNotFound', 'true')), failing())

        assert e.report['ignored_control_errors'][0]['code'] is None

    def test_a_second_ignored_error_is_appended(self):
        e = engine(index=1)
        handler = operation('LdCtrlCompareProp', policy('ResourceNotFound', 'true'))
        run_scope(e, handler, failing(message='first'))
        e.index = 2

        run_scope(e, handler, failing(message='second'))

        assert [(r['operation_index'], r['message']) for r in e.report['ignored_control_errors']] == [
            (1, 'first'), (2, 'second')]

    def test_an_existing_report_list_is_kept(self):
        e = engine()
        e.report['ignored_control_errors'] = [{'operation_index': 0}]

        run_scope(e, operation('LdCtrlCompareProp', policy('ResourceNotFound', 'true')), failing())

        assert len(e.report['ignored_control_errors']) == 2 and e.report['ignored_control_errors'][0] == {
            'operation_index': 0}

    def test_other_report_fields_stay(self):
        e = engine()
        e.report['status'] = 'running'

        run_scope(e, operation('LdCtrlCompareProp', policy('ResourceNotFound', 'true')), failing())

        assert e.report['status'] == 'running'


class TestErrorMaps:
    def mapped(self, maps, *, code=5, control_filter=2):
        e = engine(*maps)
        run_scope(e, operation('LdCtrlCompareProp', policy('ResourceNotFound', 'true')),
                  failing(code=code, control_filter=control_filter))
        return e.report['ignored_control_errors'][0]['code']

    def test_a_map_of_the_filter_replaces_the_code(self):
        assert self.mapped([(2, 5, 77)]) == 77

    def test_the_filter_zero_applies_to_every_control_filter(self):
        assert self.mapped([(0, 5, 77)], control_filter=200) == 77

    def test_a_map_of_another_filter_does_not_apply(self):
        assert self.mapped([(3, 5, 77)]) == 5

    def test_a_map_of_another_original_code_does_not_apply(self):
        assert self.mapped([(2, 6, 77)]) == 5

    def test_the_first_matching_map_wins(self):
        assert self.mapped([(3, 5, 11), (0, 5, 22), (2, 5, 33)]) == 22

    def test_a_later_map_is_used_when_the_first_does_not_match(self):
        assert self.mapped([(3, 5, 11), (2, 5, 33)]) == 33

    def test_a_map_can_replace_the_code_by_zero(self):
        assert self.mapped([(2, 5, 0)]) == 0

    def test_an_error_without_code_is_not_mapped(self):
        assert self.mapped([(0, 5, 77)], code=None) is None

    def test_a_code_zero_is_mapped(self):
        assert self.mapped([(0, 0, 77)], code=0) == 77

    def test_an_error_without_filter_is_not_mapped(self):
        assert self.mapped([(0, 5, 77)], control_filter=None) == 5

    def test_a_filter_zero_of_the_error_matches_a_map_of_filter_zero(self):
        assert self.mapped([(0, 5, 77)], control_filter=0) == 77

    def test_a_map_of_filter_zero_does_not_match_a_nonzero_filter_of_another_map(self):
        assert self.mapped([(9, 5, 77)], control_filter=0) == 5

    def test_the_mapped_code_is_also_set_on_the_raised_error(self):
        error = ControlError('ResourceNotFound', 'x', code=5, control_filter=2)

        def body():
            raise error

        with pytest.raises(ControlError):
            run_scope(engine((2, 5, 77)), operation('LdCtrlCompareProp'), body)

        assert error.code == 77

    def test_without_maps_the_code_stays(self):
        assert self.mapped([]) == 5
