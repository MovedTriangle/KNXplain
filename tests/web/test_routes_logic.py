"""Logic routes: project documents and their facts, logic simulation and stored test cases."""
import io
import os
import zipfile

import pytest

from knxplain.i18n import using_language
from knxplain.web.routes import logic
from projects.storage_data import ACTOR, ACTOR_SWITCH, BUTTON, BUTTON_SEND, KITCHEN, create, house, model, space
from web.project_data import (FOREIGN, Rig, german, isolated, pending, refusal, translated_text)  # noqa: F401

CASE_ID = 'a' * 32
CASE = {'name': 'Switch on', 'stimulus': {'sender_object_id': BUTTON_SEND, 'value': 'on'},
        'expect': [{'object_id': ACTOR_SWITCH, 'value': 'on'}]}
NAMES = ['room-book', 'function-list', 'button-list', 'terminal-plan', 'address-list', 'bill-of-materials',
         'handover']
LONG, TOO_LONG = 'x' * 200, 'y' * 201


def raw_house():
    """The house with two further rooms whose identifiers are at and over the limit of the routes."""
    raw = house()
    raw['info']['name'] = 'Villa'
    ground = raw['locations']['House']['spaces']['Ground']['spaces']
    ground['At limit'] = space(LONG, 'Room')
    ground['Over limit'] = space(TOO_LONG, 'Room')
    return raw


def rig_for(tmp_path):
    return Rig(tmp_path, logic, store=create(tmp_path, raw_house()))


def read_only(tmp_path):
    return Rig(tmp_path, logic, model=model())


def put(rig, case_id=CASE_ID, case=None, **options):
    return rig.client.put(f'/api/logic-sim/cases/{case_id}', json=case or CASE, **options)


class TestDocumentHead:
    def test_it_names_the_time_of_the_file_the_version_and_the_project(self, tmp_path):
        rig = rig_for(tmp_path)
        os.utime(rig.store.path, (0, 1_700_000_000.75))
        rig.store.meta['history'] = [{}, {}, {}]

        head = logic.document_head(rig.web)

        assert head['as_of'] == '2023-11-14T22:13:20+00:00' and head['project_name'] == 'Villa'
        assert head['version'].endswith(' 3')

    def test_a_project_without_history_and_name_is_version_zero(self, tmp_path):
        rig = rig_for(tmp_path)
        del rig.store.meta['history']
        del rig.web.ctx.model.info['name']

        head = logic.document_head(rig.web)

        assert head['version'].endswith(' 0') and head['project_name'] == ''


class TestHandoverFacts:
    def test_without_reading_plans_and_drafts_every_fact_is_empty(self, tmp_path):
        rig = rig_for(tmp_path)

        facts = logic.handover_facts(rig.web)

        empty = {'reading': None, 'plans': 0, 'configuration_draft': False}
        assert facts == {ACTOR: empty, BUTTON: empty}

    @pytest.mark.parametrize(('snapshot', 'expected'), [
        (lambda: {'finished': 'F', 'started': 'S'}, 'F'), (lambda: {'started': 'S'}, 'S'), (lambda: None, None)],
        ids=['finished', 'started', 'no-snapshot'])
    def test_the_reading_is_the_time_it_finished_or_started(self, tmp_path, snapshot, expected):
        rig = rig_for(tmp_path)
        rig.web.configuration.reading = lambda device_id: {'snapshot': snapshot()}

        assert logic.handover_facts(rig.web)[ACTOR]['reading'] == expected

    def test_each_device_counts_the_plans_that_link_its_objects_and_its_draft(self, tmp_path):
        rig = rig_for(tmp_path)
        rig.web.draft.plans = lambda: [
            {'changes': [{'object_id': f'{ACTOR}/O-1'}, {'object_id': f'{ACTOR}/O-2'}, {'address': '1/1/1'}]},
            {'changes': [{'object_id': f'{ACTOR}/O-1'}, {'object_id': 5}]},
            {}]
        rig.web.configuration.entries = lambda: {BUTTON: {}}

        facts = logic.handover_facts(rig.web)

        assert (facts[ACTOR]['plans'], facts[BUTTON]['plans']) == (2, 0)
        assert (facts[ACTOR]['configuration_draft'], facts[BUTTON]['configuration_draft']) == (False, True)

    def test_the_device_id_is_the_part_before_the_first_slash(self, tmp_path):
        rig = rig_for(tmp_path)
        rig.web.draft.plans = lambda: [{'changes': [{'object_id': f'{ACTOR}/MD-1/O-1'}]}]

        assert logic.handover_facts(rig.web)[ACTOR]['plans'] == 1


class TestDocuments:
    @pytest.mark.parametrize('name', NAMES)
    def test_every_document_comes_as_json_with_its_head(self, tmp_path, name):
        rig = rig_for(tmp_path)

        body = rig.client.get(f'/api/documents/{name}').json()

        with using_language('de'):
            head = logic.document_head(rig.web)
        assert (body['name'], body['project_name'], body['as_of']) == (name, 'Villa', head['as_of'])
        assert body['project_version'] == head['version'] and translated_text(body['project_version'])

    def test_the_handover_report_knows_the_facts(self, tmp_path):
        rig = rig_for(tmp_path)
        rig.web.configuration.reading = lambda device_id: {'snapshot': {'finished': '2026-05-04T10:00:00+00:00'}}

        rows = rig.client.get('/api/documents/handover').json()['rows']

        assert [row['reading'] for row in rows] == ['2026-05-04', '2026-05-04']

    def test_a_csv_is_a_download_under_the_name_of_the_document(self, tmp_path):
        rig = rig_for(tmp_path)

        answer = rig.client.get('/api/documents/address-list?format=csv')

        assert answer.headers['content-type'] == 'text/csv; charset=utf-8'
        assert answer.headers['content-disposition'] == 'attachment; filename="knxplain-adressliste.csv"'
        assert answer.content.startswith(b'\xef\xbb\xbf') and b'1/1/10' in answer.content

    def test_the_room_book_can_be_limited_to_one_room(self, tmp_path):
        rig = rig_for(tmp_path)

        body = rig.client.get(f'/api/documents/room-book?space={KITCHEN}').json()

        assert [room['name'] for room in body['rooms']] == ['Kitchen']

    def test_the_archive_holds_every_document_as_its_single_download(self, tmp_path):
        rig = rig_for(tmp_path)
        rig.web.configuration.reading = lambda device_id: {'snapshot': {'finished': '2026-05-04T10:00:00+00:00'}}

        answer = rig.client.get('/api/documents-archive')

        assert answer.headers['content-type'] == 'application/zip'
        assert answer.headers['content-disposition'] == 'attachment; filename="knxplain-dokumente.zip"'
        archive = zipfile.ZipFile(io.BytesIO(answer.content))
        assert len(archive.namelist()) == len(NAMES) + 1
        for name in ('knxplain-uebergabeprotokoll.csv', 'knxplain-raumbuch.csv'):
            document = 'handover' if 'uebergabe' in name else 'room-book'
            assert archive.read(name) == rig.client.get(f'/api/documents/{document}?format=csv').content

    @pytest.mark.parametrize(('url', 'status', 'source'), [
        ('/api/documents/nothing', 404, 'Document not found.'),
        ('/api/documents/room-book?format=xml', 422, 'The format must be json or csv.'),
        (f'/api/documents/room-book?space={TOO_LONG}', 422, 'Room or area not found.'),
        (f'/api/logic-sim/senders?space={TOO_LONG}', 422, 'Room or area not found.'),
        ('/api/documents/room-book?space=nowhere', 422, 'Room or area not found.'),
        ('/api/logic-sim/senders?space=nowhere', 422, 'Room or area not found.'),
    ], ids=['name', 'format', 'long-document', 'long-senders', 'unknown-document', 'unknown-senders'])
    def test_an_unknown_document_format_or_space_is_refused(self, tmp_path, url, status, source):
        rig = rig_for(tmp_path)

        detail = refusal(rig, status, lambda: rig.client.get(url))

        assert detail == german(source)

    @pytest.mark.parametrize('url', [f'/api/documents/room-book?space={LONG}',
                                     f'/api/logic-sim/senders?space={LONG}'], ids=['document', 'senders'])
    def test_a_space_id_at_the_limit_is_accepted(self, tmp_path, url):
        rig = rig_for(tmp_path)

        assert rig.client.get(url).status_code == 200


class TestSimulation:
    def test_senders_can_be_searched_and_limited_to_a_room(self, tmp_path):
        rig = rig_for(tmp_path)

        all_of_them = rig.client.get('/api/logic-sim/senders').json()
        found = rig.client.get('/api/logic-sim/senders?q=rocker').json()
        elsewhere = rig.client.get(f'/api/logic-sim/senders?space={LONG}').json()

        assert {item['id'] for item in all_of_them['items']} > {BUTTON_SEND}
        assert [item['id'] for item in found['items']] == [BUTTON_SEND] and elsewhere['items'] == []

    def test_a_value_is_played_through_the_project_without_saving(self, tmp_path):
        rig = rig_for(tmp_path)
        before = rig.saved()

        answer = rig.client.post('/api/logic-sim/run', json={'sender_object_id': BUTTON_SEND, 'value': 'on'})

        assert answer.status_code == 200
        assert [r['object_id'] for r in answer.json()['reactions']] == [ACTOR_SWITCH]
        assert rig.saved() == before

    def test_a_stimulus_that_cannot_happen_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: rig.client.post(
            '/api/logic-sim/run', json={'sender_object_id': 'nobody', 'value': 'on'}))

        assert translated_text(detail)


class TestTestCases:
    def test_a_stored_case_is_returned_with_its_result(self, tmp_path):
        rig = rig_for(tmp_path)

        body = put(rig).json()

        assert body['case']['name'] == 'Switch on' and body['case']['id'] == CASE_ID
        assert body['case']['result']['status'] == 'passed' and body['dropped_plans'] == []
        assert rig.actions()[-1] == 'put_test_case' and not rig.web.edit_lock.locked()

    def test_the_list_holds_labels_and_results(self, tmp_path):
        rig = rig_for(tmp_path)
        put(rig)

        case, = rig.client.get('/api/logic-sim/cases').json()

        assert case['result']['status'] == 'passed' and case['stimulus_label']
        assert case['expect'][0]['label']

    def test_a_case_is_deleted(self, tmp_path):
        rig = rig_for(tmp_path)
        put(rig)

        answer = rig.client.delete(f'/api/logic-sim/cases/{CASE_ID}')

        assert answer.status_code == 200 and rig.client.get('/api/logic-sim/cases').json() == []
        assert rig.actions()[-1] == 'delete_test_case'

    def test_deleting_an_unknown_case_is_not_found(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 404, lambda: rig.client.delete(f'/api/logic-sim/cases/{CASE_ID}'))

        assert translated_text(detail)

    def test_an_invalid_case_is_refused(self, tmp_path):
        rig = rig_for(tmp_path)

        detail = refusal(rig, 422, lambda: put(rig, 'short'))

        assert translated_text(detail)

    @pytest.mark.parametrize('headers', FOREIGN, ids=['origin', 'fetch-site'])
    def test_another_website_cannot_change_cases(self, tmp_path, headers):
        rig = rig_for(tmp_path)
        put(rig)

        refusal(rig, 403, lambda: put(rig, headers=headers))
        refusal(rig, 403, lambda: rig.client.delete(f'/api/logic-sim/cases/{CASE_ID}', headers=headers))

    def test_a_read_only_project_refuses_changes(self, tmp_path):
        rig = read_only(tmp_path)

        refusal(rig, 409, lambda: put(rig))
        refusal(rig, 409, lambda: rig.client.delete(f'/api/logic-sim/cases/{CASE_ID}'))


class TestReadOnlyViews:
    @pytest.mark.parametrize('url', ['/api/documents/room-book', '/api/documents-archive'],
                             ids=['document', 'archive'])
    def test_a_project_without_a_file_has_no_documents(self, tmp_path, url):
        rig = read_only(tmp_path)

        assert translated_text(refusal(rig, 409, lambda: rig.client.get(url)))

    def test_a_project_without_a_file_lists_its_test_cases(self, tmp_path):
        answer = read_only(tmp_path).client.get('/api/logic-sim/cases')

        assert (answer.status_code, answer.json()) == (200, [])
