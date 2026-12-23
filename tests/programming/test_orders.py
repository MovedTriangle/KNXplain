"""Jobs per device, derived from drafts, link changes and programming reports."""
from types import SimpleNamespace

import pytest

from configuration.conftest import translated
from knxplain.programming import orders
from knxplain.programming.orders import Change, derive_orders, link_changes, link_times

A, B, C = 'a' * 32, 'b' * 32, 'c' * 32
EARLY, SAVED, LATE = '2026-01-01T00:00:00', '2026-02-01T00:00:00', '2026-03-01T00:00:00'


def obj(device, addresses, ident='o1', label='Object 1'):
    return SimpleNamespace(device=device, id=ident, label=label, group_addresses=addresses)


def edit(**changes):
    return {'id': 'p1', 'label': 'Delay', 'device_value': 5, 'requested': 7, **changes}


def draft(device=A, *, edits=None, saved_at=SAVED, **more):
    return {'device': device, 'saved_at': saved_at, 'plan': {'edits': [edit()] if edits is None else edits}, **more}


def report(status='completed', *, device=A, updated_at=LATE, simulated=False, **more):
    return {'device_id': device, 'status': status, 'updated_at': updated_at, 'simulated': simulated,
            'job_id': f'job-{status}', 'error': None, **more}


def derive(configs=(), reports=(), links=None, spaces=None, **options):
    return derive_orders(list(configs), links or {}, list(reports), spaces or {}, **options)


def only(*args, **kwargs):
    [order] = derive(*args, **kwargs)
    return order


class TestLinkChanges:
    def test_a_changed_object_of_the_device_is_one_change_with_names(self):
        before = {'k': obj(A, ('1/1/1', '1/1/2'))}
        after = {'k': obj(A, ('1/1/3', '1/1/4'))}
        plans = [{'id': 'plan-1', 'changes': ['junk', {'object_id': 'o1'}], 'descriptions': ['why']}]

        result = link_changes(before, after, A, plans, {'1/1/3': 'Light'})

        assert result == [Change('link', 'Object 1', '1/1/1, 1/1/2', '1/1/3 Light, 1/1/4', 'plan-1', 'why')]

    def test_objects_of_other_devices_and_unchanged_objects_are_skipped(self):
        before = {'same': obj(A, ('1/1/1',)), 'other': obj(B, ('1/1/1',)), 'z': obj(A, (), 'z')}
        after = {'same': obj(A, ('1/1/1',)), 'other': obj(B, ('2/2/2',)), 'z': obj(A, ('1/1/2',), 'z')}

        result = link_changes(before, after, A, [])

        assert [(c.label, c.before, c.after, c.plan_id, c.note) for c in result] == [
            ('Object 1', '–', '1/1/2', None, None)]

    def test_a_new_object_has_no_address_before(self):
        [change] = link_changes({}, {'k': obj(A, ('1/1/1',))}, A, [])

        assert (change.before, change.after) == ('–', '1/1/1')

    def test_a_removed_link_shows_no_address_after(self):
        [change] = link_changes({'k': obj(A, ('1/1/1',))}, {'k': obj(A, ())}, A, [])

        assert change.after == '–'

    @pytest.mark.parametrize('plan', [{'changes': None}, {'changes': [{'object_id': 'other'}]}, {}],
                             ids=('no-changes', 'foreign', 'empty'))
    def test_a_plan_without_the_object_is_not_used(self, plan):
        [change] = link_changes({}, {'k': obj(A, ('1/1/1',))}, A, [{'id': 'p', **plan}])

        assert change.plan_id is None

    def test_the_first_plan_with_the_object_wins(self):
        plans = [{'id': name, 'changes': [{'object_id': 'o1'}]} for name in ('first', 'second')]

        [change] = link_changes({}, {'k': obj(A, ('1/1/1',))}, A, plans)

        assert change.plan_id == 'first'


class TestPlanNote:
    def test_the_function_name_is_a_translated_note(self):
        note = orders._note({'function': {'name': 'Hall light'}, 'descriptions': ['text']})

        assert translated(note) and 'Hall light' in note

    @pytest.mark.parametrize('plan,expected', [
        (lambda: None, None), (lambda: {}, None), (lambda: {'function': 'name', 'descriptions': None}, None),
        (lambda: {'function': {}, 'descriptions': [3, '  ', ' first ', 'second']}, 'first'),
        (lambda: {'descriptions': []}, None),
    ], ids=('none', 'empty', 'function-no-dict', 'first-text', 'no-texts'))
    def test_otherwise_the_first_description_is_the_note(self, plan, expected):
        assert orders._note(plan()) == expected


class TestLinkTimes:
    def test_only_dated_plans_of_the_changes_count(self):
        changes = [Change('link', 'x', 'a', 'b', plan, None) for plan in ('p1', 'p3', None)]
        plans = [{'id': 'p1', 'created': 'T1'}, {'id': 'p2', 'created': 'T2'}, {'id': 'p3'}, {'created': 'T4'}]

        assert link_times(changes, plans) == ['T1']


class TestParameterChanges:
    def test_an_edit_shows_the_device_value_and_the_request(self):
        [change] = only([draft(edits=[edit()])]).changes

        assert change == Change('parameter', 'Delay', '5', '7', None, None, True)

    @pytest.mark.parametrize('fields,label,before', [
        ({'label': '', 'device_value': None, 'default': 3}, 'p1', '3'),
        ({'label': None, 'id': None, 'device_value': None, 'default': 0}, '', '–'),
        ({'device_value': 0, 'default': 3}, 'Delay', '0'),
    ], ids=('default', 'nothing', 'zero'))
    def test_fallbacks_of_label_and_old_value(self, fields, label, before):
        [change] = only([draft(edits=[edit(**fields)])]).changes

        assert (change.label, change.before) == (label, before)

    def test_local_texts_are_left_out(self):
        edits = [edit(local=True), edit(label='Kept', local=False)]

        assert [c.label for c in only([draft(edits=edits)]).changes] == ['Kept']

    def test_a_field_without_device_memory_is_marked(self):
        edits = [edit(), edit(written=False)]

        assert [c.written for c in only([draft(edits=edits)]).changes] == [True, False]

    @pytest.mark.parametrize('plan', [None, {}, {'edits': None}], ids=('none', 'empty', 'no-edits'))
    def test_a_draft_without_edits_but_flags_has_no_parameter_change(self, plan):
        order = only([{'device': A, 'plan': plan, 'flag_changes': ['f']}])

        assert order.changes == () and order.status == 'created'


class TestStaleLinks:
    def test_the_old_links_of_an_object_are_removed_by_one_change_per_object(self):
        stale = [(12, '1/1/1'), (3, '2/2/2'), (12, '1/1/2')]

        changes = only([draft(edits=[], stale_links=stale)]).changes

        assert [(c.kind, c.before, c.after, c.plan_id) for c in changes] == [
            ('link', '2/2/2', '–', None), ('link', '1/1/1, 1/1/2', '–', None)]
        assert all(translated(c.label) and translated(c.note) for c in changes)
        assert '3' in changes[0].label and '12' in changes[1].label


class TestWhatIsAJob:
    @pytest.mark.parametrize('config', [
        lambda: draft(), lambda: draft(edits=[], stale_links=[(1, '1/1/1')]),
        lambda: draft(edits=[], flag_changes=['f']),
    ], ids=('written-parameter', 'stale-link', 'flag'))
    def test_something_that_reaches_the_device_makes_a_job(self, config):
        assert only([config()]).status == 'created'

    def test_a_link_change_alone_makes_a_job(self):
        change = Change('link', 'x', 'a', 'b', None, None)

        order = only([draft(edits=[])], links={A: [change]})

        assert order.changes == (change,)

    def test_unwritten_fields_alone_make_no_job(self):
        assert derive([draft(edits=[edit(written=False), edit(local=True)])]) == []

    @pytest.mark.parametrize('config', [None, 'text', {}, {'device': ''}],
                             ids=('none', 'text', 'no-device', 'empty-device'))
    def test_damaged_drafts_are_ignored(self, config):
        assert derive([config]) == []

    @pytest.mark.parametrize('entry', [None, {}, {'device_id': ''}], ids=('none', 'no-device', 'empty-device'))
    def test_damaged_reports_are_ignored(self, entry):
        assert derive(reports=[entry]) == []

    def test_a_report_of_a_simulation_only_is_no_job(self):
        assert derive(reports=[report('simulation_completed', simulated=True)]) == []


class TestStatus:
    @pytest.mark.parametrize('status', sorted(orders.RUNNING))
    def test_a_running_newest_report_wins(self, status):
        assert only([draft()], [report(status, simulated=True)]).status == 'running'

    def test_only_the_newest_report_decides_about_running(self):
        reports = [report('programming', updated_at=EARLY), report('completed', updated_at=LATE)]

        assert only(reports=reports).status == 'done'

    def test_a_report_without_a_time_is_the_oldest(self):
        reports = [report('failed_before_write', updated_at=None), report('completed', updated_at=EARLY)]

        assert only(reports=reports).status == 'done'

    @pytest.mark.parametrize('reports,expected', [
        (lambda: [report('completed', updated_at=LATE)], 'created'),
        (lambda: [report('delivery_unknown', updated_at=LATE)], 'failed'),
        (lambda: [report('delivery_unknown', updated_at=EARLY)], 'created'),
        (lambda: [report('delivery_unknown', updated_at=SAVED)], 'created'),
        (lambda: [report('delivery_unknown', updated_at=None)], 'created'),
        (lambda: [report('delivery_unknown', updated_at=LATE, simulated=True)], 'created'),
    ], ids=('success', 'failed-after-draft', 'failed-before-draft', 'same-time', 'no-time', 'simulated'))
    def test_a_draft_with_reports(self, reports, expected):
        assert only([draft()], reports()).status == expected

    def test_a_draft_without_a_save_time_shows_the_real_failure(self):
        order = only([draft(saved_at=None)], [report('interrupted', updated_at=EARLY)])

        assert order.status == 'failed'

    @pytest.mark.parametrize('status,expected', [('completed', 'done'), ('delivery_unknown', 'failed')])
    def test_without_a_draft_the_real_report_decides(self, status, expected):
        assert only(reports=[report(status)]).status == expected

    def test_a_later_simulation_does_not_hide_the_real_result(self):
        reports = [report('delivery_unknown', updated_at=EARLY),
                   report('simulation_completed', simulated=True, updated_at=LATE)]

        assert only(reports=reports).status == 'failed'


class TestJob:
    def test_a_draft_without_reports_has_no_job(self):
        assert only([draft()]).job is None

    def test_the_job_names_the_newest_report(self):
        reports = [report('completed', updated_at=EARLY), report('local_pending', error='lost')]

        job = only(reports=reports).job

        assert job == {'id': 'job-local_pending', 'detail': 'lost', 'checked': False, 'recover': True}

    @pytest.mark.parametrize('status', ['interrupted', 'delivery_unknown', 'local_pending', 'device_verified'])
    def test_an_uncertain_real_job_can_be_recovered(self, status):
        assert only(reports=[report(status)]).job['recover'] is True

    def test_a_finished_job_and_a_simulation_cannot_be_recovered(self):
        assert only(reports=[report('completed')]).job['recover'] is False
        simulated = [report('delivery_unknown', simulated=True)]
        assert only([draft()], simulated).job['recover'] is False

    @pytest.mark.parametrize('simulation,checked', [
        ({'updated_at': LATE}, True), ({'updated_at': EARLY}, False), ({'updated_at': SAVED}, False),
        ({'updated_at': LATE, 'status': 'failed_before_write'}, False),
    ], ids=('after-draft', 'before-draft', 'same-time', 'failed'))
    def test_checked_means_a_successful_simulation_after_the_draft(self, simulation, checked):
        entry = {**report('simulation_completed', simulated=True), **simulation}

        assert only([draft()], [entry]).job['checked'] is checked

    def test_a_real_success_is_no_check(self):
        assert only([draft()], [report('simulation_completed', simulated=False)]).job['checked'] is False

    def test_the_newest_simulation_decides_about_the_check(self):
        reports = [report('simulation_completed', simulated=True, updated_at='2026-03-01'),
                   report('failed_before_write', simulated=True, updated_at='2026-04-01')]

        assert only([draft()], reports).job['checked'] is False


class TestTimes:
    def test_the_update_time_is_the_newest_of_draft_links_and_report(self):
        change = Change('link', 'x', 'a', 'b', 'p1', None)
        plans = [{'id': 'p1', 'created': '2026-05-01'}]

        order = only([draft()], [report()], links={A: [change]}, plans=plans)

        assert order.updated_at == '2026-05-01'

    def test_a_newer_link_plan_is_the_change_time_of_the_draft(self):
        change = Change('link', 'x', 'a', 'b', 'p1', None)
        plans = [{'id': 'p1', 'created': '2026-05-01'}]

        order = only([draft()], [report('simulation_completed', simulated=True)], links={A: [change]}, plans=plans)

        assert order.job['checked'] is False

    def test_a_job_without_any_time_has_none(self):
        order = only([draft(saved_at=None)], [report(updated_at=None)])

        assert order.updated_at is None

    def test_reports_without_a_draft_carry_no_changes_and_their_time(self):
        order = only(reports=[report()])

        assert order.changes == () and order.updated_at == LATE


class TestList:
    def test_name_and_room(self):
        order = only([draft(name='Draft name')], spaces={A: 'room'}, names={A: 'Project name'})

        assert (order.device, order.name, order.space_id) == (A, 'Draft name', 'room')

    def test_the_name_of_the_project_or_the_device_is_the_fallback(self):
        assert only([draft(name='')], names={A: 'Project name'}).name == 'Project name'
        assert only([draft()]).name == A and only([draft()]).space_id is None

    def test_reports_of_one_device_are_one_job(self):
        order = only(reports=[report(updated_at=EARLY), report(updated_at=LATE)])

        assert order.updated_at == LATE

    def test_jobs_are_sorted_by_status_and_then_newest_first(self):
        d, e = 'd' * 32, 'e' * 32
        reports = [report('completed', device=A, updated_at='2026-09-01'),
                   report('delivery_unknown', device=B, updated_at=EARLY),
                   report('delivery_unknown', device=C, updated_at=LATE),
                   report('programming', device=d, updated_at=EARLY)]

        result = derive([draft(e)], reports)

        assert [o.device for o in result] == [d, C, B, e, A]

    def test_a_job_without_a_time_sorts_last_in_its_status(self):
        result = derive([draft(A, saved_at=None), draft(B, saved_at=EARLY)])

        assert [o.device for o in result] == [B, A]

    def test_the_status_order_is_running_failed_created_done(self):
        assert orders.STATUS_ORDER == ('running', 'failed', 'created', 'done')
