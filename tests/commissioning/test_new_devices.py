import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from xknx.telegram import GroupAddress, IndividualAddress, Telegram, apci

from commissioning.conftest import refused
from knxplain import i18n
from knxplain.i18n import using_language
from knxplain.commissioning.adapter.virtual import SIMULATED_SERIAL, VirtualNewDeviceAdapter
from knxplain.commissioning.new_device_button import NewDeviceButtonJob, detect_programming_mode, recover_button
from knxplain.commissioning.new_devices import (NewDevicePlan, NewDeviceSerialJob, _busiest_line,
                                                _check_against_project, _judge, check_new_identity,
                                                check_single_responder, next_free_address, recover_serial)

SERIAL_PLAN = NewDevicePlan('15.15.255', '1.1.20', '00c5f0e1d2c3', '10.10.1.61', '1.1.250', 'serial')
BUTTON_PLAN = NewDevicePlan('15.15.255', '1.1.20', None, '10.10.1.61', '1.1.250', 'button')


class TestPlan:
    @pytest.mark.parametrize('change', [
        dict(method='usb'), dict(target_address='1.2.20'), dict(target_address='1.1.250'),
        dict(target_address='15.15.255', local_address='15.15.250'), dict(serial_number=None),
        dict(serial_number='00C5F0E1D2C3'), dict(target_address='1.1.0'),
    ])
    def test_inconsistent_serial_plans_are_refused(self, change):
        with refused():
            replace(SERIAL_PLAN, **change)

    @pytest.mark.parametrize('gateway', ['gw', 'fe80::1', None])
    def test_gateway_must_be_an_ipv4_address(self, gateway):
        with refused():
            replace(SERIAL_PLAN, gateway=gateway)

    def test_button_plan_learns_the_serial_number_only_after_the_write(self):
        with refused():
            replace(BUTTON_PLAN, serial_number='00c5f0e1d2c3')
        preview = BUTTON_PLAN.preview()
        assert preview['service'] == 'IndividualAddressWrite' and preview['restart_after_write'] is True
        assert SERIAL_PLAN.preview()['programming_button_required_by_workflow'] is False
        assert BUTTON_PLAN.digest != SERIAL_PLAN.digest


class TestJudgement:
    def test_one_device_answering_from_the_factory_address_is_single(self):
        responses = [{'source_address': '15.15.255', 'serial_number': '00c5f0e1d2c3'}]
        result = _judge({'mask': '0x07B0'}, '00c5f0e1d2c3', responses)
        assert result['state'] == 'single' and result['serial_number'] == '00c5f0e1d2c3'
        assert result['mask'] == '0x07B0' and result['reason'] is None

    @pytest.mark.parametrize('responses', [
        [],
        [{'source_address': '15.15.255', 'serial_number': '00c5f0e1d2c3'},
         {'source_address': '15.15.255', 'serial_number': '00c5f0e1d2c4'}],
        [{'source_address': '1.1.9', 'serial_number': '00c5f0e1d2c3'}],
    ])
    def test_none_two_devices_or_another_address_is_ambiguous(self, responses):
        result = _judge({}, '00c5f0e1d2c3', responses)
        assert result['state'] == 'ambiguous' and result['reason'] and result['serial_number'] is None

    def test_new_identity_needs_the_planned_serial_at_the_target(self):
        good = {'address': '1.1.20', 'complete': True, 'read_only': True, 'written': False,
                'serial_number': '00c5f0e1d2c3', 'serial_repeat_hex': '00c5f0e1d2c3',
                'serial_address_read': {'addresses': ['1.1.20'],
                                        'responses': [{'source_address': '1.1.20', 'serial_number': '00c5f0e1d2c3'}]}}
        check_new_identity(good, SERIAL_PLAN, '1.1.20')
        for change in (dict(address='1.1.21'), dict(serial_repeat_hex=None), dict(written=True),
                       dict(serial_address_read={'addresses': ['1.1.20'], 'responses': []})):
            with refused():
                check_new_identity({**good, **change}, SERIAL_PLAN, '1.1.20')
        with refused():
            check_new_identity(good, BUTTON_PLAN, '1.1.20')  # no serial known yet and none given

    def test_exactly_one_responder_at_the_current_address(self):
        one = [{'source_address': '15.15.255', 'serial_number': '00c5f0e1d2c3'}]
        check_single_responder(one, SERIAL_PLAN)
        for responses in ([], one + [{'source_address': '1.1.3', 'serial_number': '00c5f0e1d2c3'}],
                          [{'source_address': '15.15.255', 'serial_number': '00c5f0e1d2c4'}]):
            with refused():
                check_single_responder(responses, SERIAL_PLAN)


class TestFreeAddress:
    def test_lowest_free_device_number_of_the_line(self):
        assert next_free_address('1.1', {'1.1.1', '1.1.2', '1.1.4'}) == '1.1.3'
        assert next_free_address('1.2', set()) == '1.2.1'
        assert next_free_address('1.1', {f'1.1.{n}' for n in range(1, 254)}) == '1.1.254'

    def test_full_line_is_refused(self):
        with refused():
            next_free_address('1.1', {f'1.1.{n}' for n in range(1, 255)})

    def test_busiest_line_with_default(self):
        devices = [{'individual_address': '1.2.1'}, {'individual_address': '1.2.2'},
                   {'individual_address': '1.1.4'}, {'individual_address': None}, {}]
        assert _busiest_line(devices) == '1.2'
        assert _busiest_line([]) == '1.1'

    @pytest.mark.parametrize('devices', [[{'individual_address': '1.1.20'}], [{'individual_address': '15.15.255'}],
                                         [{'individual_address': '1.1.3', 'knx_serial_number': '00C5F0E1D2C3'}]])
    def test_project_devices_are_never_source_or_target(self, devices):
        with refused():
            _check_against_project(SERIAL_PLAN, devices)
        _check_against_project(BUTTON_PLAN, [{'individual_address': '1.1.3', 'knx_serial_number': None}])


class SerialDevice(VirtualNewDeviceAdapter):
    def __init__(self, plan, *, others=(), occupied=(), moves=True):
        super().__init__(plan)
        self.others, self.extra, self.moves = list(others), set(occupied), moves

    async def serial_responders(self):
        return await super().serial_responders() + self.others

    async def occupied(self, address):
        return await super().occupied(address) or address in self.extra

    async def write(self):
        old = self.address
        await super().write()
        if not self.moves:
            self.address = old


class TestSerialJob:
    def test_verified_with_delivery_unknown_saved_before_the_write(self, journal):
        adapter = SerialDevice(SERIAL_PLAN)
        report = asyncio.run(NewDeviceSerialJob(SERIAL_PLAN, adapter, journal).run(SERIAL_PLAN.digest))
        assert journal.statuses == ['checking', 'delivery_unknown', 'verified']
        assert report['identity_after']['address'] == '1.1.20' and len(adapter.writes) == 1
        assert report['plan_kind'] == 'new_device' and report['simulated'] is True

    @pytest.mark.parametrize('make', [
        lambda: SerialDevice(SERIAL_PLAN, others=[{'source_address': '1.1.3', 'serial_number': '00c5f0e1d2c3'}]),
        lambda: SerialDevice(SERIAL_PLAN, occupied={'1.1.20'}),
    ])
    def test_second_responder_or_occupied_target_rejects_without_write(self, journal, make):
        adapter = make()
        with refused():
            asyncio.run(NewDeviceSerialJob(SERIAL_PLAN, adapter, journal).run(SERIAL_PLAN.digest))
        assert adapter.writes == [] and journal[-1]['status'] == 'rejected'

    def test_device_not_moved_stays_delivery_unknown(self, journal):
        adapter = SerialDevice(SERIAL_PLAN, moves=False)
        with pytest.raises(TimeoutError):
            asyncio.run(NewDeviceSerialJob(SERIAL_PLAN, adapter, journal).run(SERIAL_PLAN.digest))
        assert journal[-1]['status'] == 'delivery_unknown' and len(adapter.writes) == 1

    def test_wrong_approval_and_second_run_are_refused(self, journal):
        job = NewDeviceSerialJob(SERIAL_PLAN, SerialDevice(SERIAL_PLAN), journal)
        with refused():
            asyncio.run(job.run(BUTTON_PLAN.digest))
        with refused():
            asyncio.run(job.run(SERIAL_PLAN.digest))
        assert journal == []

    def test_recovery_finds_the_device_at_the_target_or_at_the_origin(self):
        moved = SerialDevice(SERIAL_PLAN)
        moved.address = '1.1.20'
        assert asyncio.run(recover_serial(moved, SERIAL_PLAN, {}))['status'] == 'verified'
        result = asyncio.run(recover_serial(SerialDevice(SERIAL_PLAN), SERIAL_PLAN, {}))
        assert result['status'] == 'confirmed_at_original_address' and result['verified'] is False
        lost = SerialDevice(SERIAL_PLAN)
        lost.address = '1.1.99'
        with refused():
            asyncio.run(recover_serial(lost, SERIAL_PLAN, {}))


class ButtonDevice(VirtualNewDeviceAdapter):
    def __init__(self, plan, *, leaves_programming=True, answers_after_restart=True):
        super().__init__(plan)
        self.leaves, self.answers = leaves_programming, answers_after_restart

    async def restart(self, address):
        if self.leaves:
            await super().restart(address)
        if not self.answers:
            self.address = '0.0.0'


class TestButtonJob:
    PLAN = replace(BUTTON_PLAN, current_address='1.1.5')

    def test_write_verify_and_restart_end_programming_mode(self, journal):
        adapter = ButtonDevice(self.PLAN)
        report = asyncio.run(NewDeviceButtonJob(self.PLAN, adapter, journal).run(self.PLAN.digest))
        assert report['status'] == 'verified' and report['serial_number'] == SIMULATED_SERIAL
        assert adapter.programming is False and apci.IndividualAddressWrite.from_knx(
            bytes.fromhex(adapter.writes[0])).address == IndividualAddress('1.1.20')

    @pytest.mark.parametrize('options', [dict(leaves_programming=False), dict(answers_after_restart=False)])
    def test_problem_after_the_restart_keeps_the_verified_address(self, journal, options):
        adapter = ButtonDevice(self.PLAN, **options)
        report = asyncio.run(NewDeviceButtonJob(self.PLAN, adapter, journal).run(self.PLAN.digest))
        assert report['status'] == 'verified_programming_mode_open' and report['verified'] is True
        assert report['error']

    def test_programming_mode_must_follow_the_device_to_the_target(self, journal):
        class Lost(ButtonDevice):
            async def write(self):
                await super().write()
                self.programming = False  # the device left programming mode during the write
        adapter = Lost(self.PLAN)
        with refused():
            asyncio.run(NewDeviceButtonJob(self.PLAN, adapter, journal).run(self.PLAN.digest))
        assert journal[-1]['status'] == 'delivery_unknown' and journal[-1]['verified'] is False

    def test_problem_after_the_restart_is_recorded_in_the_user_language(self, journal):
        adapter = ButtonDevice(self.PLAN, leaves_programming=False)
        with using_language('de'):
            report = asyncio.run(NewDeviceButtonJob(self.PLAN, adapter, journal).run(self.PLAN.digest))
        assert report['error'].removeprefix('ValueError: ') in i18n.catalog('de').values()

    def test_device_not_in_programming_mode_is_rejected(self, journal):
        adapter = ButtonDevice(self.PLAN)
        adapter.programming = False
        with refused():
            asyncio.run(NewDeviceButtonJob(self.PLAN, adapter, journal).run(self.PLAN.digest))
        assert adapter.writes == [] and journal[-1]['status'] == 'rejected'

    def test_recovery_after_a_lost_answer(self):
        moved = ButtonDevice(self.PLAN)
        moved.address = '1.1.20'
        assert asyncio.run(recover_button(moved, self.PLAN, {}))['status'] == 'verified_programming_mode_open'
        moved.programming = False
        assert asyncio.run(recover_button(moved, self.PLAN, {}))['status'] == 'verified'
        origin = asyncio.run(recover_button(ButtonDevice(self.PLAN), self.PLAN, {}))
        assert origin['status'] == 'confirmed_at_original_address'


class Broadcast:
    """IndividualAddressRead rounds: each round yields the listed responders."""

    def __init__(self, rounds):
        self.rounds, self.asked = list(rounds), 0

    async def request(self, payload, timeout):
        self.asked += 1
        broadcast = GroupAddress(0)
        for source in (self.rounds.pop(0) if self.rounds else []):
            yield Telegram(broadcast, source_address=IndividualAddress(source),
                           payload=apci.IndividualAddressResponse())
        # Our own read request comes back as well and must not count as an answer.
        yield Telegram(broadcast, source_address=IndividualAddress('1.1.250'), payload=apci.IndividualAddressRead())


class TestProgrammingModeDetection:
    def detect(self, rounds, window=9):
        broadcast = Broadcast(rounds)
        result = asyncio.run(detect_programming_mode(SimpleNamespace(broadcast=broadcast), window=window))
        return result, broadcast.asked

    def test_single_device_found_in_a_later_round(self):
        result, asked = self.detect([[], ['1.1.5']])
        assert result == {'state': 'single', 'address': '1.1.5', 'responders': ['1.1.5']} and asked == 2

    def test_two_devices_answering_the_same_round_are_multiple(self):
        result, _ = self.detect([['15.15.255', '15.15.255']])
        assert result['state'] == 'multiple' and result['address'] is None

    def test_nobody_within_the_window(self):
        result, asked = self.detect([], window=9)
        assert result['state'] == 'none' and asked == 3
        assert self.detect([], window=0)[1] == 1
        assert result['responders'] == [] and result['address'] is None

    def test_multiple_answers_name_all_responders(self):
        result, _ = self.detect([['15.15.255', '1.1.5']])
        assert result['responders'] == ['15.15.255', '1.1.5']


class TestDetails:
    def test_judgement_reports_who_answered(self):
        one = [{'source_address': '15.15.255', 'serial_number': '00c5f0e1d2c3'}]
        assert _judge({}, '00c5f0e1d2c3', one)['responders'] == ['15.15.255']
        other = [{'source_address': '1.1.9', 'serial_number': '00c5f0e1d2c3'}]
        result = _judge({'mask': '0x07B0'}, '00c5f0e1d2c3', other)
        assert result['responders'] == ['1.1.9'] and result['mask'] == '0x07B0'

    def test_previews_state_service_and_effects_of_each_path(self):
        serial, button = SERIAL_PLAN.preview(), BUTTON_PLAN.preview()
        assert serial['service'] == 'IndividualAddressSerialWrite' and serial['restart_after_write'] is False
        for preview in (serial, button):
            assert preview['address_change'] is True and preview['device_support_verified'] is False
            assert preview['plan_kind'] == 'new_device'
        assert button['programming_button_required_by_workflow'] is True

    @pytest.mark.parametrize('change', [
        dict(complete=False), dict(read_only=False), dict(written=True), dict(serial_number='00c5f0e1d2c4'),
        dict(serial_address_read={'addresses': ['1.1.20'],
                                  'responses': [{'source_address': '1.1.21', 'serial_number': '00c5f0e1d2c3'}]}),
        dict(serial_address_read={'addresses': ['1.1.20'],
                                  'responses': [{'source_address': '1.1.20', 'serial_number': '00c5f0e1d2c4'}]}),
    ])
    def test_each_identity_field_must_match(self, change):
        good = {'address': '1.1.20', 'complete': True, 'read_only': True, 'written': False,
                'serial_number': '00c5f0e1d2c3', 'serial_repeat_hex': '00c5f0e1d2c3',
                'serial_address_read': {'addresses': ['1.1.20'],
                                        'responses': [{'source_address': '1.1.20', 'serial_number': '00c5f0e1d2c3'}]}}
        with refused():
            check_new_identity({**good, **change}, SERIAL_PLAN, '1.1.20')

    def test_a_new_job_starts_unpublished_and_records_a_cancellation(self, journal):
        class Cancelled(SerialDevice):
            async def identity(self, address):
                raise asyncio.CancelledError()
        job = NewDeviceSerialJob(SERIAL_PLAN, Cancelled(SERIAL_PLAN), journal)
        assert job.report['project_address_updated'] is False
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(job.run(SERIAL_PLAN.digest))
        assert journal[-1]['status'] == 'delivery_unknown' and journal[-1]['error'].startswith('CancelledError')


class TestButtonDetails:
    PLAN = replace(BUTTON_PLAN, current_address='1.1.5')

    def test_occupied_target_rejects_the_button_job_before_writing(self, journal):
        class Taken(ButtonDevice):
            async def occupied(self, address):
                return address == '1.1.20' or await super().occupied(address)
        adapter = Taken(self.PLAN)
        with refused():
            asyncio.run(NewDeviceButtonJob(self.PLAN, adapter, journal).run(self.PLAN.digest))
        assert adapter.writes == [] and journal[-1]['error'].startswith('ValueError: ')

    def test_recovery_stops_when_another_device_answers_at_the_target(self):
        class Foreign(ButtonDevice):
            async def occupied(self, address):
                return address == '1.1.20' or await super().occupied(address)
        with pytest.raises(TimeoutError):
            asyncio.run(recover_button(Foreign(self.PLAN), self.PLAN, {}))

    def test_open_programming_mode_is_recorded_with_its_reason(self, journal):
        adapter = ButtonDevice(self.PLAN, leaves_programming=False)
        report = asyncio.run(NewDeviceButtonJob(self.PLAN, adapter, journal).run(self.PLAN.digest))
        assert report['error'].startswith('ValueError: ') and report['serial_number'] == SIMULATED_SERIAL
