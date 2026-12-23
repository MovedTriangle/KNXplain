"""The link and draft routes: link previews, connection batches, the draft of planned links and its removal."""
import pytest

from configuration.service_fixtures import DEVICE, OTHER
from knxplain.i18n import t
from knxplain.web.routes import links as routes
from web.devices_data import missing_fields, site_of

SENDER = f'{DEVICE}/O-1_R-1'
SECOND_SENDER = f'{DEVICE}/O-2_R-1'
RECEIVER = f'{OTHER}/O-1_R-1'
SECOND_RECEIVER = f'{OTHER}/O-2_R-1'
RESERVED = '2/3/5'
FREE = '2/3/20'
FOREIGN = {'origin': 'http://evil.example'}
CROSS = {'sec-fetch-site': 'cross-site'}
# one entry per condition of the running or unresolved job
JOBS = (('commissioning', 'busy', False), ('commissioning', 'jobs', True), ('programming', 'busy', False),
        ('programming', 'pending', True))
JOB_IDS = ('commissioning-busy', 'commissioning-jobs', 'programming-busy', 'programming-pending')


def switches(raw):
    """Objects 1 and 2 of the first device send, those of the second receive. All are switches."""
    for object_id, obj in raw['communication_objects'].items():
        obj['dpts'] = [{'main': 1, 'sub': 1}]
        obj['flags']['transmit'] = object_id.startswith(DEVICE)
        obj['flags']['write'] = object_id.startswith(OTHER)


@pytest.fixture
def make(tmp_path, monkeypatch):
    opened = []

    def build(**options):
        options.setdefault('prepare', switches)
        options.setdefault('links', ())
        context = site_of(routes, tmp_path, monkeypatch, readings=(), **options)
        opened.append(context)
        return context.__enter__()

    yield build
    for context in reversed(opened):
        context.__exit__(None, None, None)


@pytest.fixture
def site(make):
    return make()


@pytest.fixture
def wired(make):
    """The first sender is already on 1/1/1, so linking it to a receiver adds one link."""
    return make(links=(('1/1/1', 1),))


def link(sender=SENDER, receiver=RECEIVER, **extra):
    return {'sender': sender, 'receiver': receiver, **extra}


def own(address=FREE, name='Lamp', dpt='1.001', **extra):
    return link(custom_address=address, name=name, dpt=dpt, **extra)


def entries(*requests):
    return {'entries': [{'kind': 'connection', 'request': request} for request in requests]}


def busy(site, monkeypatch, job):
    owner, name, is_method = job
    value = (lambda: [{'job_id': '1'}]) if is_method else True
    monkeypatch.setattr(getattr(site.web, owner), name, value)


def post_link(site, body, **options):
    return site.client.post('/api/draft/links', json=body, **options)


def reviewed(site, *requests):
    preview = site.client.post('/api/connections/preview', json=entries(*requests)).json()
    return {**entries(*requests), 'preview_token': preview['preview_token']}


def commit(site, body, **options):
    return site.client.post('/api/draft/connections', json=body, **options)


class TestPreviewLink:
    def test_a_preview_plans_the_link_and_saves_nothing(self, wired):
        before = wired.files()

        answer = wired.client.post('/api/links/preview', json=link()).json()

        assert (answer['ok'], answer['address'], answer['sender'], answer['receiver']) == (
            True, '1/1/1', SENDER, RECEIVER)
        assert wired.files() == before

    def test_name_address_and_type_of_an_own_address_are_planned(self, make):
        def untyped(raw):
            switches(raw)
            for obj in raw['communication_objects'].values():
                obj['dpts'] = []

        site = make(prepare=untyped)
        answer = site.client.post('/api/links/preview', json=own(address=FREE, dpt='1.002')).json()

        assert answer['ok'] and answer['address'] == FREE and len(answer['preview_token']) == 64
        create = answer['changes'][0]
        assert (create['name'], create['dpt']) == ('Lamp', {'main': 1, 'sub': 2})

    def test_the_preview_sees_the_links_of_the_draft(self, wired):
        post_link(wired, link())

        answer = wired.client.post('/api/links/preview', json=link()).json()

        assert not answer['ok'] and answer['errors']


class TestPreviewConnections:
    def test_the_entries_are_planned_one_after_the_other(self, wired):
        answer = wired.client.post('/api/connections/preview', json=entries(link(), link())).json()

        assert not answer['ok'] and [row['ok'] for row in answer['entries']] == [True, False]
        assert len(answer['preview_token']) == 64

    def test_the_entries_are_planned_under_the_edit_lock(self, site, monkeypatch):
        seen = []
        monkeypatch.setattr(routes, 'plan_connections',
                            lambda model, rows: seen.append((model, rows, site.web.edit_lock.locked()))
                            or ([], {'ok': True}))

        answer = site.client.post('/api/connections/preview', json=entries(link()))

        assert answer.json() == {'ok': True}
        (model, rows, locked), = seen
        assert model is site.web.draft.model and locked
        assert rows[0]['kind'] == 'connection' and rows[0]['request']['sender'] == SENDER


class TestAddConnections:
    def test_a_reviewed_set_is_added_to_the_draft(self, wired):
        body = reviewed(wired, link())

        answer = commit(wired, body)

        assert answer.status_code == 201, answer.text
        assert answer.json()['plans'] == wired.web.draft.plans() and len(answer.json()['plans']) == 1
        assert not wired.web.edit_lock.locked()

    def test_a_set_that_cannot_be_planned_is_refused_with_the_preview(self, wired):
        body = reviewed(wired, link(), link())

        answer = commit(wired, body)

        assert answer.status_code == 422
        assert answer.json()['detail']['ok'] is False and len(answer.json()['detail']['entries']) == 2
        assert wired.web.draft.plans() == [] and not wired.web.edit_lock.locked()

    def test_a_token_of_another_state_is_refused(self, wired):
        body = {**reviewed(wired, link()), 'preview_token': '0' * 64}

        answer = commit(wired, body)

        assert wired.refusal(answer, 409) == t('The project state changed. Please create a new preview.')
        assert wired.web.draft.plans() == []

    def test_a_reserved_address_must_be_confirmed(self, site):
        body = reviewed(site, own(address=RESERVED))
        before = site.files()

        answer = commit(site, body)

        assert site.refusal(answer, 422) == t('Please confirm explicitly every exception in reserved blocks.')
        assert site.files() == before and site.web.draft.plans() == []

    def test_a_confirmed_reserved_address_is_added(self, site):
        body = reviewed(site, own(address=RESERVED))
        warning, = site.client.post('/api/connections/preview',
                                    json=entries(own(address=RESERVED))).json()['entries'][0]['reservation_warnings']

        answer = commit(site, {**body, 'confirmed_reservations': [warning['id']]})

        assert answer.status_code == 201, answer.text
        assert answer.json()['plans'][0]['address'] == RESERVED

    @pytest.mark.parametrize('headers', (FOREIGN, CROSS), ids=('origin', 'cross-site'))
    def test_another_site_adds_nothing(self, wired, headers):
        body = reviewed(wired, link())

        answer = commit(wired, body, headers=headers)

        wired.refusal(answer, 403)
        assert wired.web.draft.plans() == []

    @pytest.mark.parametrize('job', JOBS, ids=JOB_IDS)
    def test_a_job_blocks_the_set(self, wired, monkeypatch, job):
        body = reviewed(wired, link())
        busy(wired, monkeypatch, job)

        answer = commit(wired, body)

        wired.refusal(answer, 409)
        assert wired.web.draft.plans() == []

    def test_a_job_that_starts_while_waiting_for_the_lock_still_blocks(self, wired, monkeypatch):
        body = reviewed(wired, link())
        answers = iter(([], [{'job_id': '1'}]))
        monkeypatch.setattr(wired.web.programming, 'pending', lambda: next(answers))

        answer = commit(wired, body)

        wired.refusal(answer, 409)
        assert wired.web.draft.plans() == []

    def test_a_read_only_project_takes_no_set(self, make):
        site = make(read_only=True, links=(('1/1/1', 1),))
        body = reviewed(site, link())

        answer = commit(site, body)

        site.refusal(answer, 409)
        assert site.web.draft.plans() == []


class TestAddLink:
    def test_a_link_is_added_and_listed(self, wired):
        answer = post_link(wired, link())

        assert answer.status_code == 201, answer.text
        assert wired.client.get('/api/draft').json() == [answer.json()]
        assert answer.json()['address'] == '1/1/1' and not wired.web.edit_lock.locked()

    def test_a_link_that_cannot_be_planned_is_refused_with_the_plan(self, site):
        before = site.files()

        answer = post_link(site, link(sender=SENDER, receiver=SENDER))

        assert answer.status_code == 422
        assert answer.json()['detail']['ok'] is False and answer.json()['detail']['errors']
        assert site.files() == before and not site.web.edit_lock.locked()

    @pytest.mark.parametrize('job', JOBS, ids=JOB_IDS)
    def test_a_job_blocks_a_new_link(self, wired, monkeypatch, job):
        busy(wired, monkeypatch, job)
        before = wired.files()

        answer = post_link(wired, link())

        assert wired.refusal(answer, 409) == t('Finish the address job first.')
        assert wired.files() == before

    def test_the_chosen_type_of_an_own_address_is_planned(self, make):
        def untyped(raw):
            switches(raw)
            for obj in raw['communication_objects'].values():
                obj['dpts'] = []

        site = make(prepare=untyped)
        token = site.client.post('/api/links/preview', json=own(dpt='1.002')).json()['preview_token']

        answer = post_link(site, own(dpt='1.002', preview_token=token))

        assert answer.status_code == 201, answer.text
        assert site.web.draft.model.group_addresses[FREE].dpt == '1.002'

    def test_a_plain_link_needs_no_project_write_permission(self, wired):
        answer = post_link(wired, link(), headers=FOREIGN)

        assert answer.status_code == 201

    def test_an_own_address_with_its_token_is_added(self, site):
        token = site.client.post('/api/links/preview', json=own()).json()['preview_token']

        answer = post_link(site, own(preview_token=token))

        assert answer.status_code == 201, answer.text
        assert answer.json()['address'] == FREE and site.web.draft.model.group_addresses[FREE].name == 'Lamp'

    @pytest.mark.parametrize('headers', (FOREIGN, CROSS), ids=('origin', 'cross-site'))
    def test_another_site_creates_no_own_address(self, site, headers):
        token = site.client.post('/api/links/preview', json=own()).json()['preview_token']

        answer = post_link(site, own(preview_token=token), headers=headers)

        site.refusal(answer, 403)
        assert site.web.draft.plans() == []

    @pytest.mark.parametrize('token', (None, '0' * 64), ids=('missing', 'wrong'))
    def test_an_own_address_needs_the_token_of_its_preview(self, site, token):
        answer = post_link(site, own(preview_token=token))

        assert site.refusal(answer, 409) == t('Please create a new preview for the own address.')
        assert site.web.draft.plans() == []

    def test_a_reserved_own_address_must_be_confirmed(self, site):
        preview = site.client.post('/api/links/preview', json=own(address=RESERVED)).json()
        body = own(address=RESERVED, preview_token=preview['preview_token'])

        refused = post_link(site, body)

        text = t('Please confirm explicitly the use of the address in the reserved block.')
        assert site.refusal(refused, 422) == text
        assert site.web.draft.plans() == []
        warning, = preview['reservation_warnings']
        assert post_link(site, {**body, 'confirmed_reservations': [warning['id']]}).status_code == 201


class TestContractFields:
    def test_the_answers_hold_the_fields_of_the_contract(self, wired):
        preview = wired.client.post('/api/connections/preview', json=entries(link()))
        added = commit(wired, reviewed(wired, link()))
        listed = wired.client.get('/api/draft')

        assert missing_fields('connections.preview', preview.json()) == []
        assert missing_fields('draft.connections.add', added.json()) == []
        assert missing_fields('draft.list', listed.json()) == []


class TestRemovePlan:
    def test_a_planned_link_is_removed(self, wired):
        plan_id = post_link(wired, link()).json()['id']

        answer = wired.client.delete(f'/api/draft/{plan_id}')

        assert answer.status_code == 204 and wired.web.draft.plans() == []
        assert not wired.web.edit_lock.locked()

    def test_an_unknown_plan_is_not_found(self, site):
        answer = site.client.delete('/api/draft/unknown')

        assert site.refusal(answer, 404) == t('Unknown plan')

    def test_a_plan_that_others_need_stays(self, site):
        token = site.client.post('/api/links/preview', json=own()).json()['preview_token']
        first = post_link(site, own(preview_token=token)).json()['id']
        second = post_link(site, link(receiver=SECOND_RECEIVER))
        assert second.status_code == 201, second.text

        answer = site.client.delete(f'/api/draft/{first}')

        assert answer.status_code == 409 and FREE in answer.json()['detail']
        assert len(site.web.draft.plans()) == 2 and not site.web.edit_lock.locked()

    @pytest.mark.parametrize('job', JOBS, ids=JOB_IDS)
    def test_a_job_keeps_the_plan(self, wired, monkeypatch, job):
        plan_id = post_link(wired, link()).json()['id']
        busy(wired, monkeypatch, job)

        answer = wired.client.delete(f'/api/draft/{plan_id}')

        assert wired.refusal(answer, 409) == t('Finish the address job first.')
        assert len(wired.web.draft.plans()) == 1


class TestClearDraft:
    def test_every_plan_is_removed(self, wired):
        post_link(wired, link())

        answer = wired.client.delete('/api/draft')

        assert answer.status_code == 204 and wired.web.draft.plans() == []

    @pytest.mark.parametrize('job', JOBS, ids=JOB_IDS)
    def test_a_job_keeps_the_draft(self, wired, monkeypatch, job):
        post_link(wired, link())
        busy(wired, monkeypatch, job)

        answer = wired.client.delete('/api/draft')

        assert wired.refusal(answer, 409) == t('Finish the address job first.')
        assert len(wired.web.draft.plans()) == 1
