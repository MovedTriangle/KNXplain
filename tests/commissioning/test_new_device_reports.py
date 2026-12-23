"""What the jobs and recoveries of a new device report. The interface and the next steps decide on these fields.

The report must say `delivery_unknown` before the write goes out, and `verified` only after the check at the target.
"""
import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from xknx.telegram import apci

from commissioning.conftest import refused
from commissioning.test_new_devices import BUTTON_PLAN, SERIAL_PLAN, ButtonDevice, SerialDevice
from devices.bus_fakes import FakeBroadcast
from knxplain.commissioning import new_devices
from knxplain.commissioning.new_device_button import NewDeviceButtonJob, read_programming_mode, recover_button
from knxplain.commissioning.new_devices import NewDeviceSerialJob, next_free_address, recover_serial
from knxplain.i18n import catalog, using_language

BUTTON = replace(BUTTON_PLAN, current_address='1.1.5')
TARGET = '1.1.20'
PATHS = pytest.mark.parametrize('kind', ['serial', 'button'])


def job_of(kind, journal, **options):
    plan, device, job = ((SERIAL_PLAN, SerialDevice, NewDeviceSerialJob) if kind == 'serial'
                         else (BUTTON, ButtonDevice, NewDeviceButtonJob))
    adapter = device(plan, **options)
    return plan, adapter, job(plan, adapter, journal)


class TestJobReport:
    @PATHS
    def test_a_prepared_job_claims_nothing(self, journal, kind):
        plan, _, job = job_of(kind, journal)

        assert job.report == {
            'plan': plan.preview()['plan'], 'plan_kind': 'new_device', 'approval_digest': plan.digest,
            'status': 'prepared', 'write_attempted': False, 'verified': False, 'project_address_updated': False,
            'simulated': True}
        assert journal == []

    @PATHS
    def test_the_unknown_delivery_is_saved_before_the_write_goes_out(self, journal, kind):
        plan, adapter, job = job_of(kind, journal)
        saved, write = [], adapter.write

        async def watched():
            saved.append(dict(journal[-1]))
            await write()
        adapter.write = watched

        asyncio.run(job.run(plan.digest))

        assert [(row['status'], row['write_attempted'], row['verified']) for row in saved] == [
            ('delivery_unknown', True, False)]

    @PATHS
    def test_a_finished_job_is_verified_and_names_the_identity(self, journal, kind):
        plan, adapter, job = job_of(kind, journal)

        report = asyncio.run(job.run(plan.digest))

        assert (report['status'], report['verified'], report['write_attempted']) == ('verified', True, True)
        assert report['identity_after'] == asyncio.run(adapter.identity(TARGET))
        assert journal[-1] == report

    def test_the_button_path_also_names_serial_number_and_mask(self, journal):
        plan, adapter, job = job_of('button', journal)

        report = asyncio.run(job.run(plan.digest))

        assert (report['serial_number'], report['mask']) == (adapter.serial, '0x0705')

    @pytest.mark.parametrize('options', [{'leaves_programming': False}, {'answers_after_restart': False}],
                             ids=['still in programming mode', 'silent after the restart'])
    def test_an_open_end_after_the_restart_is_told_in_german(self, journal, options):
        plan, _, job = job_of('button', journal, **options)

        with using_language('de'):
            report = asyncio.run(job.run(plan.digest))

        assert report['error'].removeprefix('ValueError: ') in catalog('de').values()

    @PATHS
    def test_a_job_that_was_rejected_is_not_verified(self, journal, kind):
        plan, adapter, job = job_of(kind, journal)

        async def occupied(address):
            return True
        adapter.occupied = occupied

        with refused():
            asyncio.run(job.run(plan.digest))

        assert (journal[-1]['status'], journal[-1]['verified']) == ('rejected', False)
        assert journal[-1]['error'].startswith('ValueError: ') and adapter.writes == []

    def test_a_job_ends_after_its_time_limit(self, journal, monkeypatch):
        monkeypatch.setattr(new_devices, 'JOB_TIMEOUT_SECONDS', .01)
        plan, adapter, job = job_of('serial', journal)

        async def hang():
            await asyncio.Event().wait()
        adapter.serial_responders = hang

        with pytest.raises(TimeoutError):
            asyncio.run(job.run(plan.digest))

        assert (journal[-1]['status'], adapter.writes) == ('rejected', [])


class TestRecoveryReport:
    @staticmethod
    def recover(kind, *, moved, programming=False):
        plan, adapter, _ = job_of(kind, None)
        adapter.programming = programming
        if moved:
            adapter.address = TARGET
        recovery = recover_serial if kind == 'serial' else recover_button
        return adapter, asyncio.run(recovery(adapter, plan, {'job': 1}))

    @PATHS
    def test_a_device_at_the_target_is_verified(self, kind):
        adapter, report = self.recover(kind, moved=True)

        assert (report['job'], report['status'], report['verified']) == (1, 'verified', True)
        assert report['identity_after'] == asyncio.run(adapter.identity(TARGET))
        assert adapter.writes == []

    def test_a_device_that_kept_its_address_is_named_with_its_answers(self):
        adapter, report = self.recover('serial', moved=False)

        assert report == {'job': 1, 'status': 'confirmed_at_original_address', 'verified': False,
                          'resolution_responses': [{'source_address': '15.15.255', 'serial_number': adapter.serial}]}
        assert adapter.writes == []

    def test_a_button_device_that_kept_its_address_is_not_verified(self):
        adapter, report = self.recover('button', moved=False, programming=True)

        assert report == {'job': 1, 'status': 'confirmed_at_original_address', 'verified': False}
        assert adapter.writes == []


class TestProgrammingModeRequest:
    def test_one_round_sends_an_address_read_and_waits_three_seconds(self):
        broadcast = FakeBroadcast()

        assert asyncio.run(read_programming_mode(SimpleNamespace(broadcast=broadcast))) == []

        (payload, timeout), = broadcast.calls
        assert type(payload) is apci.IndividualAddressRead and timeout == 3


def test_a_full_line_is_named_in_the_refusal():
    with refused() as caught:
        next_free_address('1.1', {f'1.1.{number}' for number in range(1, 255)})

    assert '1.1' in str(caught.value)
