"""The bounded read-only sample of the System B group object table, on a fake connection."""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest
from xknx.telegram import apci

from configuration.conftest import refused
from knxplain.i18n import using_language
from knxplain.diagnostics.properties import read_system_b_group_object_sample as read_sample


class Device:
    """Answers like a System B device. `change` can replace the answer to a request."""

    def __init__(self, *, count=3, max_count=10, change=None):
        self.count, self.max_count, self.change = count, max_count, change
        self.requests = []

    def answer(self, request):
        if isinstance(request, apci.DeviceDescriptorRead):
            return apci.DeviceDescriptorResponse(descriptor=0, value=0x07B0)
        if isinstance(request, apci.PropertyDescriptionRead):
            return apci.PropertyDescriptionResponse(object_index=3, property_id=23, property_index=7, type_=0x80 | 18,
                                                    max_count=self.max_count, access=0x21)
        pid, start = request.property_id, request.start_index
        if pid == 1:
            data = b'\x00\x09'
        elif pid == 5:
            data = b'\x01'
        else:
            data = self.count.to_bytes(2, 'big') if start == 0 else bytes([0xA0, start])
        return apci.PropertyValueResponse(object_index=3, property_id=pid, count=1, start_index=start, data=data)

    async def request(self, payload):
        self.requests.append(payload)
        response = self.answer(payload)
        if self.change:
            response = self.change(self, payload, response)
        return SimpleNamespace(payload=response)


def sample(device=None, **kwargs):
    return asyncio.run(read_sample(device or Device(), **kwargs))


def value_reads(device, pid=23):
    return [r.start_index for r in device.requests
            if isinstance(r, apci.PropertyValueRead) and r.property_id == pid]


def replaced(match, build):
    """A change hook: `build(response)` for the requests that `match`."""
    def change(device, request, response):
        return build(response) if match(request) else response
    return change


def is_value(pid, start=None):
    return lambda r: (isinstance(r, apci.PropertyValueRead) and r.property_id == pid
                      and start in (None, r.start_index))


def response_with(**changes):
    def build(response):
        fields = {'object_index': response.object_index, 'property_id': response.property_id,
                  'count': response.count, 'start_index': response.start_index, 'data': response.data} | changes
        return apci.PropertyValueResponse(**fields)
    return build


def description_with(**changes):
    def build(response):
        fields = {'object_index': 3, 'property_id': 23, 'property_index': 7, 'type_': 18, 'max_count': 10,
                  'access': 1} | changes
        return apci.PropertyDescriptionResponse(**fields)
    return build


class TestStableSample:
    def test_the_report_holds_the_metadata_and_two_passes(self):
        report = sample(Device(count=2))

        assert report['status'] == 'stable_diagnostic_sample'
        assert report['mask'] == '0x07B0'
        metadata = {'object_type_hex': '0009', 'load_state_hex': '01', 'description_type': 0x80 | 18,
                    'max_count': 10, 'property_index': 7, 'access': 0x21, 'count_data_hex': '0002',
                    'reported_count': 2, 'count_exceeds_maximum': False}
        assert report['metadata_before'] == report['metadata_after'] == metadata
        elements = [{'index': 1, 'data_hex': 'a001'}, {'index': 2, 'data_hex': 'a002'}]
        assert report['samples'] == [{'pass': 1, 'elements': elements}, {'pass': 2, 'elements': elements}]
        assert report['sample_bound'] == 2
        assert report['metadata_stable'] is True and report['sample_stable'] is True
        assert 'error' not in report

    def test_the_fixed_fields_claim_nothing(self):
        report = sample()

        assert {k: report[k] for k in ('format', 'version', 'object_index', 'property_id', 'element_limit',
                                       'complete', 'configuration_complete', 'written', 'diagnostic_only',
                                       'count_corrected')} == {
            'format': 'knxplain-property-diagnostic', 'version': 1, 'object_index': 3, 'property_id': 23,
            'element_limit': 16, 'complete': False, 'configuration_complete': False, 'written': False,
            'diagnostic_only': True, 'count_corrected': False}

    def test_start_and_finish_are_utc_times(self):
        report = sample()

        started, finished = (datetime.fromisoformat(report[k]) for k in ('started', 'finished'))
        assert started.utcoffset().total_seconds() == 0 and finished >= started

    def test_every_exchange_and_the_audit_are_recorded(self):
        device = Device(count=1)

        report = sample(device)

        assert len(report['exchanges']) == len(device.requests) == len(report['audit'])
        first = report['exchanges'][0]
        assert first['request_hex'] == bytes(apci.DeviceDescriptorRead().to_knx()).hex()
        assert first['response_type'] == 'DeviceDescriptorResponse'
        assert first['response_hex'] == bytes(
            apci.DeviceDescriptorResponse(descriptor=0, value=0x07B0).to_knx()).hex()

    def test_the_given_capture_is_filled_in_place(self):
        capture = {'own': 1}

        report = sample(capture=capture)

        assert report is capture and capture['own'] == 1 and capture['status'] == 'stable_diagnostic_sample'

    def test_every_value_is_read_one_element_at_a_time(self):
        device = Device(count=2)

        sample(device)

        values = [r for r in device.requests if isinstance(r, apci.PropertyValueRead)]
        assert {(r.object_index, r.count) for r in values} == {(3, 1)}
        assert value_reads(device) == [0, 1, 2, 1, 2, 0]
        assert value_reads(device, 1) == [1, 1] and value_reads(device, 5) == [1, 1]
        described = [r for r in device.requests if isinstance(r, apci.PropertyDescriptionRead)]
        assert {(r.object_index, r.property_id, r.property_index) for r in described} == {(3, 23, 0)}


class TestBound:
    @pytest.mark.parametrize('count, max_count, limit, bound, exceeds', [
        (3, 10, 16, 3, False), (10, 10, 16, 10, False), (30, 40, 16, 16, False), (5, 40, 1, 1, False),
        (11, 10, 16, 10, True), (500, 100, 64, 64, True), (0, 10, 16, 0, False), (2, 0, 16, 0, True)])
    def test_the_bound_is_the_smallest_valid_number(self, count, max_count, limit, bound, exceeds):
        report = sample(Device(count=count, max_count=max_count), element_limit=limit)

        assert report['sample_bound'] == bound
        assert report['metadata_before']['count_exceeds_maximum'] is exceeds
        assert len(report['samples'][0]['elements']) == bound
        assert report['status'] == 'stable_diagnostic_sample'

    def test_the_largest_array_is_accepted(self):
        assert sample(Device(max_count=4095))['status'] == 'stable_diagnostic_sample'

    @pytest.mark.parametrize('limit', [0, 65, -1, 1.0, True, '1', None], ids=['zero', 'over', 'negative', 'float',
                                                                             'bool', 'text', 'none'])
    def test_a_wrong_limit_is_refused_before_any_request(self, limit):
        device = Device()

        with refused():
            sample(device, element_limit=limit)

        assert device.requests == []

    @pytest.mark.parametrize('limit', [1, 64])
    def test_the_limits_themselves_are_valid(self, limit):
        assert sample(element_limit=limit)['element_limit'] == limit


class TestChanges:
    def test_a_changed_element_is_reported(self):
        def change(device, request, response):
            if is_value(23, 1)(request) and len(value_reads(device)) > 2:
                return response_with(data=b'\x00\x00')(response)
            return response

        report = sample(Device(count=1, change=change))

        assert report['status'] == 'changed_during_diagnosis'
        assert report['metadata_stable'] is True and report['sample_stable'] is False

    def test_changed_metadata_is_reported(self):
        def change(device, request, response):
            if is_value(23, 0)(request) and len(value_reads(device)) > 1:
                return response_with(data=b'\x00\x02')(response)
            return response

        report = sample(Device(count=1, change=change))

        assert report['status'] == 'changed_during_diagnosis'
        assert report['metadata_stable'] is False and report['sample_stable'] is True


def failed(match, build):
    report = sample(Device(change=replaced(match, build)))
    assert report['status'] == 'diagnostic_failed'
    assert report['error'].startswith('ValueError: ')
    assert 'finished' in report
    return report


def descriptor_request(request):
    return isinstance(request, apci.DeviceDescriptorRead)


class TestRefusedAnswers:
    @pytest.mark.parametrize('answer', [
        lambda: apci.DeviceDescriptorResponse(descriptor=0, value=0x07B1),
        lambda: apci.DeviceDescriptorResponse(descriptor=2, value=0x07B0),
        lambda: apci.Restart()], ids=['other_mask', 'other_descriptor', 'other_service'])
    def test_only_the_system_b_mask_is_sampled(self, answer):
        report = failed(descriptor_request, lambda _: answer())

        assert 'mask' not in report and len(report['exchanges']) == 1

    @pytest.mark.parametrize('build', [
        response_with(object_index=4), response_with(property_id=5), response_with(start_index=2),
        response_with(count=2), response_with(data=b'\x09'), response_with(data=b'\x00\x00\x09'),
        lambda _: apci.Restart()], ids=['object', 'property', 'start', 'count', 'short', 'long', 'service'])
    def test_a_value_answer_must_match_the_request(self, build):
        report = failed(is_value(1), build)

        assert 'metadata_before' not in report

    @pytest.mark.parametrize('pid, data', [(1, b'\x00\x08'), (5, b'\x02')], ids=['other_type', 'not_loaded'])
    def test_the_object_must_be_a_loaded_group_object_table(self, pid, data):
        report = failed(is_value(pid), response_with(data=data))

        assert 'metadata_before' not in report

    @pytest.mark.parametrize('build', [
        description_with(object_index=4), description_with(property_id=24), description_with(type_=17),
        lambda _: apci.Restart()], ids=['object', 'property', 'type', 'service'])
    def test_the_description_must_be_the_expected_array(self, build):
        report = failed(lambda r: isinstance(r, apci.PropertyDescriptionRead), build)

        assert report['samples'] == []

    def test_a_communication_error_is_recorded(self):
        def change(device, request, response):
            raise OSError('lost')

        report = sample(Device(change=change))

        assert report['status'] == 'diagnostic_failed' and report['error'] == 'OSError: lost'

    def test_a_cancelled_sample_is_marked_and_passed_on(self):
        def change(device, request, response):
            raise asyncio.CancelledError

        capture = {}
        with pytest.raises(asyncio.CancelledError):
            sample(Device(change=change), capture=capture)

        assert capture['status'] == 'diagnostic_interrupted' and 'finished' in capture


class TestReportShape:
    def test_a_report_holds_exactly_these_fields(self):
        report = sample()

        assert set(report) == {
            'format', 'version', 'started', 'finished', 'object_index', 'property_id', 'element_limit', 'complete',
            'configuration_complete', 'written', 'diagnostic_only', 'count_corrected', 'status', 'exchanges',
            'samples', 'audit', 'limitation', 'mask', 'metadata_before', 'metadata_after', 'sample_bound',
            'metadata_stable', 'sample_stable'}

    @pytest.mark.parametrize('match, build', [
        ('descriptor', None), ('value', response_with(count=2)), ('object', response_with(data=b'\x00\x08')),
        ('description', description_with(type_=17))], ids=['mask', 'answer', 'object_type', 'description'])
    def test_the_reason_of_a_failure_reaches_the_user_translated(self, match, build):
        matches = {'descriptor': descriptor_request, 'value': is_value(1), 'object': is_value(1),
                   'description': lambda r: isinstance(r, apci.PropertyDescriptionRead)}
        build = build or (lambda _: apci.Restart())
        errors = {}
        for language in ('en', 'de'):
            with using_language(language):
                errors[language] = sample(Device(change=replaced(matches[match], build)))['error']

        assert errors['de'] != errors['en']
        assert 'None' not in errors['en']
        assert errors['de'].startswith('ValueError: ')
