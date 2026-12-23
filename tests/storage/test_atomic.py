import hashlib
import json
from functools import partial

import pytest

from knxplain import i18n
from knxplain.i18n import using_language
from knxplain.storage import atomic
from knxplain.storage.atomic import Journal, ProjectTransaction, durable_write, file_digest

OLD = b'{"devices": [{"address": "1.1.4"}]}'
NEW = b'{"devices": [{"address": "1.1.7"}]}'


@pytest.fixture
def project(tmp_path):
    target = tmp_path / 'project' / 'project.json'
    target.parent.mkdir()
    target.write_bytes(OLD)
    work = tmp_path / 'job-0001'
    return target, work, ProjectTransaction(work, [target])


def record(work):
    return json.loads((work / 'project-transaction.json').read_text())


class TestFileHelpers:
    def test_digest_is_sha256_of_content_and_none_for_missing_file(self, tmp_path):
        path = tmp_path / 'a.json'
        assert file_digest(path) is None
        path.write_bytes(OLD)
        assert file_digest(path) == hashlib.sha256(OLD).hexdigest()

    def test_durable_write_creates_parents_replaces_content_and_leaves_no_temporary(self, tmp_path):
        path = tmp_path / 'deep' / 'folder' / 'file.json'
        durable_write(path, OLD)
        durable_write(path, NEW)
        assert path.read_bytes() == NEW
        assert sorted(p.name for p in path.parent.iterdir()) == ['file.json']

    def test_journal_writes_report_and_refuses_an_existing_folder(self, tmp_path):
        # commissioning/publishing.py reads exactly '<job>/report.json'.
        folder = tmp_path / 'address-jobs' / 'job-0001'
        journal = Journal(folder)
        journal({'step': 'read', 'ok': True})
        assert [p.name for p in folder.iterdir()] == ['report.json']
        assert json.loads((folder / 'report.json').read_text()) == {'step': 'read', 'ok': True}
        with pytest.raises(FileExistsError):
            Journal(folder)


class TestPrepare:
    def test_prepare_stages_both_states_without_touching_the_target(self, project):
        target, work, transaction = project
        transaction.prepare({target: NEW})
        assert target.read_bytes() == OLD
        # commissioning/publishing.py finds open transactions by this exact manifest name.
        assert sorted(p.name for p in work.iterdir()) == ['after-0.json', 'before-0.json', 'project-transaction.json']
        assert (work / 'before-0.json').read_bytes() == OLD
        assert (work / 'after-0.json').read_bytes() == NEW
        assert record(work) == {'phase': 'prepared', 'entries': [{
            'target': str(target.resolve()), 'before': file_digest(target),
            'after': hashlib.sha256(NEW).hexdigest(), 'stage': 'after-0.json'}]}

    def test_prepare_of_a_new_file_records_no_before_state(self, tmp_path):
        target = tmp_path / 'new.json'
        transaction = ProjectTransaction(tmp_path / 'job', [target])
        transaction.prepare({target: NEW})
        assert record(tmp_path / 'job')['entries'][0]['before'] is None
        assert not (tmp_path / 'job' / 'before-0.json').exists()

    def test_prepare_refuses_a_path_outside_the_allowed_set(self, project, tmp_path):
        _, work, transaction = project
        with pytest.raises(ValueError, match='not allowed'):
            transaction.prepare({tmp_path / 'other.json': NEW})
        assert not (work / 'project-transaction.json').exists()

    def test_prepare_refuses_a_second_transaction(self, project):
        target, _, transaction = project
        transaction.prepare({target: NEW})
        with pytest.raises(ValueError, match='already exists'):
            transaction.prepare({target: NEW})


class TestCommit:
    def test_commit_publishes_every_file_and_marks_complete(self, tmp_path):
        first, second = tmp_path / 'a.json', tmp_path / 'b.json'
        first.write_bytes(OLD)
        transaction = ProjectTransaction(tmp_path / 'job', [first, second])
        transaction.prepare({first: NEW, second: b'{}'})
        transaction.commit()
        assert first.read_bytes() == NEW
        assert second.read_bytes() == b'{}'
        assert record(tmp_path / 'job')['phase'] == 'complete'

    def test_commit_rolls_forward_after_a_crash_with_the_target_already_published(self, project):
        target, work, transaction = project
        transaction.prepare({target: NEW})
        target.write_bytes(NEW)  # crash after the publish, before the manifest said complete
        ProjectTransaction(work, [target]).commit()
        assert target.read_bytes() == NEW
        assert record(work)['phase'] == 'complete'

    def test_crash_while_publishing_leaves_a_committing_manifest_that_a_retry_finishes(self, tmp_path, monkeypatch):
        first, second = tmp_path / 'a.json', tmp_path / 'b.json'
        first.write_bytes(OLD)
        second.write_bytes(OLD)
        work = tmp_path / 'job'
        ProjectTransaction(work, [first, second]).prepare({first: NEW, second: NEW})
        real_write = atomic.durable_write

        def crash_on_second(path, raw):
            if path == second.resolve():
                raise OSError('power lost')
            real_write(path, raw)
        monkeypatch.setattr(atomic, 'durable_write', crash_on_second)
        with pytest.raises(OSError):
            ProjectTransaction(work, [first, second]).commit()
        assert record(work)['phase'] == 'committing'
        assert (first.read_bytes(), second.read_bytes()) == (NEW, OLD)

        monkeypatch.setattr(atomic, 'durable_write', real_write)
        ProjectTransaction(work, [first, second]).commit()
        assert (first.read_bytes(), second.read_bytes()) == (NEW, NEW)
        assert record(work)['phase'] == 'complete'

    @pytest.mark.parametrize('break_it', ['tamper_stage', 'change_target', 'second_prepare', 'foreign_path'])
    def test_every_refusal_reaches_the_user_translated(self, project, tmp_path, break_it):
        target, work, transaction = project
        if break_it == 'foreign_path':
            act = partial(transaction.prepare, {tmp_path / 'x.json': NEW})
        elif break_it == 'second_prepare':
            transaction.prepare({target: NEW})
            act = partial(transaction.prepare, {target: NEW})
        else:
            transaction.prepare({target: NEW})
            (work / 'after-0.json' if break_it == 'tamper_stage' else target).write_bytes(b'{}')
            act = transaction.commit
        with using_language('de'), pytest.raises(ValueError) as caught:
            act()
        assert str(caught.value) in i18n.catalog('de').values()

    def test_commit_of_a_complete_transaction_changes_nothing(self, project):
        target, work, transaction = project
        transaction.prepare({target: NEW})
        transaction.commit()
        target.write_bytes(b'edited later')
        transaction.commit()
        assert target.read_bytes() == b'edited later'

    def test_commit_refuses_a_target_changed_outside_the_job(self, project):
        target, work, transaction = project
        transaction.prepare({target: NEW})
        target.write_bytes(b'{"devices": []}')
        with pytest.raises(ValueError, match='outside the address job'):
            transaction.commit()
        assert target.read_bytes() == b'{"devices": []}'
        assert record(work)['phase'] == 'prepared'

    def test_commit_refuses_a_tampered_stage_file(self, project):
        target, work, transaction = project
        transaction.prepare({target: NEW})
        (work / 'after-0.json').write_bytes(b'{"evil": true}')
        with pytest.raises(ValueError, match='was changed'):
            transaction.commit()
        assert target.read_bytes() == OLD

    @pytest.mark.parametrize('mutation', ['target', 'stage'])
    def test_commit_refuses_a_manifest_that_points_elsewhere(self, project, tmp_path, mutation):
        target, work, transaction = project
        transaction.prepare({target: NEW})
        manifest = record(work)
        if mutation == 'target':
            manifest['entries'][0]['target'] = str(tmp_path / 'elsewhere.json')
        else:
            manifest['entries'][0]['stage'] = '../after-0.json'
        (work / 'project-transaction.json').write_text(json.dumps(manifest))
        with using_language('de'), pytest.raises(ValueError) as caught:
            transaction.commit()
        assert str(caught.value) == i18n.catalog('de')['The recovery path is not allowed.']
        assert target.read_bytes() == OLD
