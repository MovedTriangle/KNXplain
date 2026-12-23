"""Conditional-dependency evidence of a decoded reading against the Dynamic tree of the product."""
import pytest

from configuration.activation_xml import assign, block, choose, otherwise, rid, when
from configuration.conftest import APP, make_app, refused
from knxplain.diagnostics.activation import inspect_activation


def decoded(*rows, application=APP, values=None, **extra):
    """A decoder report with one row per (n, status, value) tuple."""
    parameters = [{'id': rid(n), 'status': status, 'value': value} for n, status, value in rows]
    if values is None:
        values = {rid(n): value for n, _, value in rows}
    return {'application': application, 'parameters': parameters, 'values': values,
            'visibility_reliable': False} | extra


def app_with(dynamic):
    return make_app(dynamic=dynamic)


def inspect(dynamic, report=None):
    return inspect_activation(app_with(dynamic), report or decoded())


def statuses(result):
    return [(row['selector'], row['status']) for row in result['occurrences']]


KNOWN = (1, 'decoded', '1')
NESTED = choose(1, when('1', choose(2, when('0'))), otherwise(choose(3, when('0'))))


class TestReport:
    def test_an_empty_tree_is_resolved_and_changes_nothing(self):
        result = inspect('', decoded(unverified_selectors=['a', 'b']))

        assert result == {
            'format': 'knxplain-activation-diagnostics', 'version': 1, 'application': APP,
            'scope': 'main Dynamic conditional dependencies; no module expansion or Assign evaluation',
            'global_unverified_selector_count': 2, 'encountered_unknown_selectors': [],
            'occurrence_status_counts': {}, 'occurrences': [], 'unsupported': [],
            'diagnostic_dependencies_resolved': True, 'decoder_visibility_reliable': False,
            'decoder_gate_changed': False, 'download_ready': False, 'written': False}

    def test_the_decoder_verdict_is_passed_on(self):
        report = decoded()
        report['visibility_reliable'] = True

        result = inspect('', report)

        assert result['decoder_visibility_reliable'] is True
        assert result['global_unverified_selector_count'] == 0

    def test_another_application_is_refused(self):
        with refused():
            inspect('', decoded(application='M-0001'))


class TestKnownSelector:
    def test_the_selected_branch_is_walked_and_the_others_are_excluded(self):
        result = inspect(block(NESTED), decoded(KNOWN, (2, 'decoded', '0')))

        guard = {'selector': rid(1), 'value': '1'}
        assert result['occurrences'] == [
            {'occurrence': 1, 'selector': rid(1), 'status': 'evaluated', 'guards': [], 'value': '1',
             'value_source': 'decoded_value'},
            {'occurrence': 2, 'selector': rid(2), 'status': 'evaluated', 'guards': [guard], 'value': '0',
             'value_source': 'decoded_value'},
            {'occurrence': 3, 'selector': rid(3), 'status': 'excluded_by_known_condition', 'guards': [guard],
             'blocked_by': rid(1)}]
        assert result['occurrence_status_counts'] == {'evaluated': 2, 'excluded_by_known_condition': 1}
        assert result['diagnostic_dependencies_resolved'] is True

    def test_nested_guards_are_listed_from_the_outside_in(self):
        inner = choose(3, when('1'))
        tree = choose(1, when('1', choose(2, when('0', inner))))

        result = inspect(tree, decoded(KNOWN, (2, 'decoded', '0'), (3, 'decoded', '1')))

        assert result['occurrences'][2]['guards'] == [{'selector': rid(1), 'value': '1'},
                                                      {'selector': rid(2), 'value': '0'}]


class TestUnknownSelector:
    def test_a_value_that_is_no_reading_is_not_used(self):
        report = decoded((1, 'unverified', '1'))

        result = inspect(choose(1, when('1')), report)

        assert statuses(result) == [(rid(1), 'unresolved')]
        assert result['diagnostic_dependencies_resolved'] is False

    def test_a_value_that_differs_from_its_row_is_not_used(self):
        report = decoded(KNOWN, values={rid(1): '2'})

        assert statuses(inspect(choose(1, when('1')), report)) == [(rid(1), 'unresolved')]

    def test_a_value_without_row_is_not_used(self):
        report = decoded(values={rid(1): None})

        assert statuses(inspect(choose(1, when('1')), report)) == [(rid(1), 'unresolved')]

    def test_its_descendants_are_blocked_and_it_is_listed_once(self):
        report = decoded()
        report['parameters'] = [{'id': rid(1), 'status': 'unread', 'parameter_id': 'P-1', 'name': 'n',
                                 'reason': 'r', 'memory_backed': True}]
        app = app_with(choose(1, when('1', choose(2, when('0'))), otherwise(choose(3, when('0')))) + choose(1))
        app.defaults[rid(1)] = '1'

        result = inspect_activation(app, report)

        assert statuses(result) == [(rid(1), 'unresolved'), (rid(2), 'blocked_by_unknown_parent'),
                                    (rid(3), 'blocked_by_unknown_parent'), (rid(1), 'unresolved')]
        assert result['occurrences'][1]['blocked_by'] == rid(1)
        assert result['occurrences'][1]['guards'] == []
        assert result['encountered_unknown_selectors'] == [
            {'id': rid(1), 'parameter_id': 'P-1', 'name': 'n', 'reason': 'r', 'memory_backed': True,
             'manufacturer_default': '1', 'default_used': False}]

    def test_every_unknown_selector_is_listed(self):
        result = inspect(choose(1) + choose(2))

        assert [row['id'] for row in result['encountered_unknown_selectors']] == [rid(1), rid(2)]


class TestFixedSelector:
    def test_a_storage_free_constant_uses_the_product_default(self):
        report = decoded()
        report['parameters'] = [{'id': rid(1), 'fixed_selector': True}]
        app = app_with(choose(1, when('1')))
        app.defaults[rid(1)] = '1'

        result = inspect_activation(app, report)

        assert result['occurrences'][0]['value'] == '1'
        assert result['occurrences'][0]['value_source'] == 'storage_free_TypeNone_constant'

    def test_without_a_default_it_stays_unknown(self):
        report = decoded()
        report['parameters'] = [{'id': rid(1), 'fixed_selector': True}]

        assert statuses(inspect(choose(1, when('1')), report)) == [(rid(1), 'unresolved')]


class TestUnsupported:
    def test_a_module_is_listed_and_its_conditions_are_blocked(self):
        tree = choose(1, when('1', f'<Module Id="M-1">{choose(2, when("0"))}</Module>'))

        result = inspect(tree, decoded(KNOWN))

        assert result['unsupported'] == [{'kind': 'Module', 'id': 'M-1'}]
        assert result['occurrences'][1] == {
            'occurrence': 2, 'selector': rid(2), 'status': 'blocked_by_unsupported_module',
            'guards': [{'selector': rid(1), 'value': '1'}], 'blocked_by': 'M-1'}
        assert result['diagnostic_dependencies_resolved'] is False

    def test_any_assign_blocks_the_whole_tree(self):
        tree = choose(1, when('1', assign(5, '1'))) + assign(6, '2')

        result = inspect(tree, decoded(KNOWN))

        assert result['unsupported'] == [{'kind': 'Assign', 'target': rid(5)}, {'kind': 'Assign', 'target': rid(6)}]
        assert result['occurrences'] == [
            {'occurrence': 1, 'selector': rid(1), 'status': 'blocked_by_unsupported_assign', 'guards': [],
             'blocked_by': 'Assign semantics not evaluated'}]
        assert result['diagnostic_dependencies_resolved'] is False

    def test_a_product_without_dynamic_tree(self):
        app = app_with('')
        app.program.remove(next(n for n in app.program if n.tag.endswith('}Dynamic')))

        result = inspect_activation(app, decoded())

        assert result['unsupported'] == [{'kind': 'missing_Dynamic'}]
        assert result['diagnostic_dependencies_resolved'] is False


class TestLimit:
    @pytest.mark.parametrize('count', [4096])
    def test_the_last_allowed_occurrence(self, count):
        assert len(inspect(choose(1) * count)['occurrences']) == count

    def test_one_more_is_refused(self):
        with refused():
            inspect(choose(1) * 4097)
