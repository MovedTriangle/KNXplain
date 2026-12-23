import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout

from knxplain.transport.answers import is_negative_answer
from knxplain.transport.apdu import APDUError
from knxplain.transport.restart import basic_restart_contract, encode_basic_restart, validate_basic_restart


@pytest.mark.parametrize('error, negative', [
    (ManagementConnectionError('Property read for 0/11 returned nr_of_elem=0'), True),
    (ManagementConnectionError('No response received'), False),
    (ManagementConnectionTimeout('returned nr_of_elem=0'), False),
    (ValueError('returned nr_of_elem=0'), False),
])
def test_only_the_plain_xknx_zero_elements_error_is_a_negative_answer(error, negative):
    assert is_negative_answer(error) is negative


def test_basic_restart_is_exactly_0380():
    assert encode_basic_restart() == bytes.fromhex('0380')
    validate_basic_restart(bytes.fromhex('0380'))


@pytest.mark.parametrize('raw', [bytes.fromhex('0381'), bytes.fromhex('038000'), bytearray.fromhex('0380'), '0380'])
def test_master_reset_and_other_variants_are_refused(raw):
    with pytest.raises(APDUError):
        validate_basic_restart(raw)


def test_restart_contract_never_claims_completion_or_authorization():
    contract = basic_restart_contract()
    assert contract['request_apci_data_hex'] == '0380'
    assert contract['transport_confirmation_is_completion_proof'] is False
    assert contract['execution_authorized'] is False
    assert contract['master_reset_supported'] is False
    contract['local_requirements_still_open'].clear()
    assert basic_restart_contract()['local_requirements_still_open']
