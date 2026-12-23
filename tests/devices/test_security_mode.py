"""Security mode of a device (KNX Data Secure): the single allowed query, the state and the stored record."""
import pytest

from configuration.conftest import refused
from devices.bus_fakes import audit_row, cases
from downloads.ids import safe_id
from knxplain.devices import security_mode
from knxplain.devices.security_mode import (is_query, security_record, security_state, snapshot_state,
                                            validate_capture)

QUERY = (17, 1, 51, bytes(2))
OFF = {'return_code': 0, 'data_hex': '0000', 'state': 'off'}
ON = {'return_code': 0, 'data_hex': '0001', 'state': 'on'}
SILENT = {'return_code': None, 'data_hex': None, 'state': 'unknown', 'reason': 'no answer'}


def capture(record=None, rows=None):
    """A snapshot with the audit rows and, if given, the stored security mode record."""
    snapshot = {'audit': [audit_row()] if rows is None else rows}
    if record is not None:
        snapshot['security_mode'] = record
    return snapshot


class TestIsQuery:
    def test_the_exact_query_is_allowed(self):
        assert is_query(*QUERY) is True

    @pytest.mark.parametrize('data', cases(bytearray(2), [0, 0]), ids=safe_id)
    def test_the_data_may_be_any_byte_sequence(self, data):
        assert is_query(17, 1, 51, data.value) is True

    def test_the_data_may_be_a_memoryview(self):
        assert is_query(17, 1, 51, memoryview(bytes(2))) is True

    @pytest.mark.parametrize('request_', [
        (18, 1, 51, bytes(2)), (17, 0, 51, bytes(2)), (17, 2, 51, bytes(2)), (17, 1, 50, bytes(2)),
        (17, 1, 52, bytes(2)), (17, 1, 51, b'\x00\x01'), (17, 1, 51, b'\x01\x00'), (17, 1, 51, bytes(1)),
        (17, 1, 51, bytes(3)), (17, 1, 51, b''), (16, 1, 51, bytes(2)),
    ], ids=safe_id)
    def test_every_other_request_stays_forbidden(self, request_):
        assert is_query(*request_) is False


class TestSecurityState:
    @pytest.mark.parametrize('data', [b'\x00\x00', b'\x01\x00', b'\xff\x00'], ids=safe_id)
    def test_a_zero_second_byte_means_off(self, data):
        assert security_state(0, data) == 'off'

    @pytest.mark.parametrize('data', [b'\x00\x01', b'\x00\xff', b'\x01\x01', b'\x00\x80'], ids=safe_id)
    def test_a_second_byte_other_than_zero_means_on(self, data):
        assert security_state(0, data) == 'on'

    @pytest.mark.parametrize('code', [1, 2, 255, -1])
    def test_a_return_code_other_than_zero_means_unknown(self, code):
        assert security_state(code, b'\x00\x00') == 'unknown'

    @pytest.mark.parametrize('data', [b'', b'\x00', b'\x00\x00\x00', bytes(6)], ids=safe_id)
    def test_data_of_another_length_means_unknown(self, data):
        assert security_state(0, data) == 'unknown'


class TestSecurityRecord:
    def test_an_answer_records_code_data_and_state(self):
        assert security_record(0, b'\x00\x01') == {'return_code': 0, 'data_hex': '0001', 'state': 'on'}

    def test_the_data_may_be_a_bytearray(self):
        assert security_record(0, bytearray(b'\x00\x00'))['data_hex'] == '0000'

    def test_no_answer_has_no_code_and_no_data_but_the_state_unknown(self):
        record = security_record(None, None, 'no answer')

        assert record == {'return_code': None, 'data_hex': None, 'state': 'unknown', 'reason': 'no answer'}

    def test_the_reason_is_left_out_when_there_is_none(self):
        assert 'reason' not in security_record(0, b'\x00\x00')

    def test_an_empty_reason_is_still_recorded(self):
        assert security_record(None, None, '')['reason'] == ''

    def test_a_refusing_return_code_keeps_its_data_and_is_unknown(self):
        assert security_record(7, b'\x00\x00') == {'return_code': 7, 'data_hex': '0000', 'state': 'unknown'}

    def test_a_reason_may_accompany_an_answer(self):
        assert security_record(0, b'\x00\x00', 'why')['reason'] == 'why'

    def test_a_code_without_data_is_unknown_with_the_data_left_empty(self):
        record = security_record(None, b'\x00\x00')

        assert (record['state'], record['data_hex']) == ('unknown', '0000')


class TestValidCapture:
    def test_a_capture_without_query_and_without_record_is_valid(self):
        assert validate_capture(False, capture(rows=[])) is None

    def test_a_capture_without_query_is_valid_for_a_secure_capable_product_too(self):
        assert validate_capture(True, capture(rows=[])) is None

    def test_other_audit_rows_are_ignored(self):
        rows = [{'type': 'MemoryRead', 'address': 0}, audit_row()]

        assert validate_capture(True, capture(OFF, rows)) is None

    @pytest.mark.parametrize('record', cases(OFF, ON, SILENT), ids=['off', 'on', 'silent'])
    def test_a_consistent_record_with_one_query_is_valid(self, record):
        assert validate_capture(True, capture(record.value)) is None

    def test_a_record_may_carry_a_reason_next_to_an_answer(self):
        assert validate_capture(True, capture({**OFF, 'reason': 'x'})) is None

    def test_a_refusing_return_code_with_the_state_unknown_is_valid(self):
        record = {'return_code': 9, 'data_hex': '0000', 'state': 'unknown'}

        assert validate_capture(True, capture(record)) is None

    def test_a_missing_return_code_is_the_same_as_none(self):
        assert validate_capture(True, capture({'state': 'unknown', 'reason': 'x'})) is None

    def test_the_largest_return_code_is_valid(self):
        record = {'return_code': 255, 'data_hex': '0000', 'state': 'unknown'}

        assert validate_capture(True, capture(record)) is None


class TestCaptureRefusals:
    @pytest.mark.parametrize('changes', cases(
        {'interface_object_type': 18}, {'object_instance': 0}, {'property_id': 52}, {'data_hex': '0001'},
        {'extra': 1},
    ), ids=safe_id)
    def test_another_function_property_query_is_refused(self, changes):
        rows = [audit_row(**changes.value)]

        with refused() as caught:
            validate_capture(True, capture(OFF, rows))

        assert 'other than the security state' in caught.value.args[0].source

    def test_another_query_is_refused_even_next_to_a_correct_one(self):
        rows = [audit_row(), audit_row(property_id=1)]

        with refused() as caught:
            validate_capture(True, capture(OFF, rows))

        assert 'other than the security state' in caught.value.args[0].source

    def test_another_query_is_refused_without_a_record(self):
        with refused() as caught:
            validate_capture(False, capture(rows=[audit_row(data_hex='ff')]))

        assert 'other than the security state' in caught.value.args[0].source

    def test_a_query_without_a_stored_result_is_refused(self):
        with refused() as caught:
            validate_capture(True, capture())

        assert 'no stored result' in caught.value.args[0].source

    def test_a_record_of_a_product_that_is_not_secure_capable_is_refused(self):
        with refused() as caught:
            validate_capture(False, capture(OFF))

        assert 'exactly one query' in caught.value.args[0].source

    @pytest.mark.parametrize('rows', cases([], [audit_row(), audit_row()]), ids=['none', 'two'])
    def test_a_record_needs_exactly_one_query(self, rows):
        with refused() as caught:
            validate_capture(True, capture(OFF, rows.value))

        assert 'exactly one query' in caught.value.args[0].source

    def test_the_capability_is_checked_before_the_record_is_compared(self):
        with refused() as caught:
            validate_capture(False, capture({'return_code': 0, 'data_hex': '0000', 'state': 'on'}))

        assert 'exactly one query' in caught.value.args[0].source


@pytest.mark.parametrize('record', cases(
    'text', ['return_code'], 5, {'return_code': 0, 'data_hex': '0000', 'state': 'off', 'other': 1},
    {'return_code': 0, 'data_hex': '0000'},
    {'return_code': 0, 'data_hex': '0000', 'state': 'on'},
    {'return_code': 0, 'data_hex': '0001', 'state': 'off'},
    {'return_code': 0, 'data_hex': '000', 'state': 'unknown'},
    {'return_code': 0, 'data_hex': 'zz00', 'state': 'unknown'},
    {'return_code': 0, 'data_hex': b'\x00\x00', 'state': 'off'},
    {'return_code': 0, 'data_hex': None, 'state': 'unknown'},
    {'return_code': 0, 'state': 'unknown'},
    {'return_code': -1, 'data_hex': '0000', 'state': 'unknown'},
    {'return_code': 256, 'data_hex': '0000', 'state': 'unknown'},
    {'return_code': True, 'data_hex': '0000', 'state': 'unknown'},
    {'return_code': 1.0, 'data_hex': '0000', 'state': 'unknown'},
    {'return_code': '0', 'data_hex': '0000', 'state': 'off'},
    {'return_code': 3, 'data_hex': '0000', 'state': 'off'},
    {'return_code': 3, 'data_hex': '0000', 'state': 'on'},
    {'return_code': None, 'data_hex': '0000', 'state': 'unknown', 'reason': 'x'},
    {'return_code': None, 'data_hex': None, 'state': 'off', 'reason': 'x'},
    {'return_code': None, 'data_hex': None, 'state': 'unknown'},
    {'return_code': None, 'data_hex': None, 'state': 'unknown', 'reason': ''},
    {'return_code': None, 'data_hex': None, 'state': 'unknown', 'reason': 5},
    {'return_code': None, 'data_hex': None, 'state': 'unknown', 'reason': None},
    {},
), ids=safe_id)
def test_a_record_that_does_not_match_a_reply_is_refused(record):
    snapshot = {'audit': [audit_row()], 'security_mode': record.value}

    with refused() as caught:
        validate_capture(True, snapshot)

    assert 'does not match the reply' in caught.value.args[0].source


class TestSnapshotState:
    @pytest.mark.parametrize('snapshot', cases(None, {}, {'security_mode': None}, {'security_mode': 'on'},
                                               {'security_mode': ['on']}, {'security_mode': {}}), ids=safe_id)
    def test_a_capture_without_a_usable_record_has_no_state(self, snapshot):
        assert snapshot_state(snapshot.value) is None

    @pytest.mark.parametrize('record', cases(OFF, ON, SILENT), ids=['off', 'on', 'silent'])
    def test_the_state_of_the_record_is_returned(self, record):
        assert snapshot_state({'security_mode': record.value}) == record.value['state']


def test_the_audit_row_constant_matches_the_query():
    assert security_mode.AUDIT_ROW == audit_row()
