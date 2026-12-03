"""Family selection never supplies mask evidence or authorization for real hardware."""
from types import SimpleNamespace
from xml.etree.ElementTree import Element

import pytest

from fixture_data import current_archive
from knxplain.downloads.execution_profile import execution_model
from knxplain.products.application import management_model
from knxplain.programming.execution_policy import require_hardware_evidence


def application(mask, model):
    return SimpleNamespace(mask_version=mask, mask_definition=Element('MaskVersion', Id=f'MV-{mask:04X}', ManagementModel=model))


@pytest.mark.parametrize('mask,model', [(0x0705, 'BimM112'), (0x07B0, 'SystemB')])
def test_executor_family_comes_from_the_mask_definition(mask, model):
    assert management_model(application(mask, model)) == model
    assert execution_model(application(mask, model)) == model


@pytest.mark.parametrize('mask,model', [(0x1900, 'BimM112'), (0x2920, 'SystemB')])
def test_a_shared_model_does_not_prove_a_sister_mask(mask, model):
    app = application(mask, model)
    with pytest.raises(ValueError, match=f'{model}.*0x{mask:04X}'):
        execution_model(app)
    with pytest.raises(ValueError, match=f'0x{mask:04X}.*nicht freigegeben'):
        require_hardware_evidence(app)


@pytest.mark.parametrize('mask,model', [(0x0700, 'BimM112'), (0x0701, 'BimM112'), (0x2705, 'BimM112'),
    (0x5705, 'BimM112'), (0x17B0, 'SystemB'), (0x27B0, 'SystemB'), (0x57B0, 'SystemB')])
def test_sister_masks_with_communication_tables_are_offline_only(mask, model):
    app = application(mask, model)
    assert execution_model(app) == model
    with pytest.raises(ValueError, match=f'0x{mask:04X}.*nicht freigegeben'):
        require_hardware_evidence(app)


@pytest.mark.parametrize('model', ['Bcu1', 'Bcu2', 'PropertyBased', '', 'unknown'])
def test_a_known_mask_number_cannot_override_an_unsupported_model(model):
    with pytest.raises(ValueError, match='Verwaltungsmodell.*0x0705'):
        execution_model(application(0x0705, model))


def test_missing_mask_definition_is_not_inferred_from_the_mask_number():
    app = SimpleNamespace(mask_version=0x0705, mask_definition=None)
    assert management_model(app) is None
    with pytest.raises(ValueError, match='None.*0x0705'):
        execution_model(app)


@pytest.mark.usefixtures('unproven_07b0')
def test_an_unproven_system_b_mask_is_blocked_for_real_jobs():
    require_hardware_evidence(application(0x0705, 'BimM112'))
    with pytest.raises(ValueError, match='0x07B0.*nicht freigegeben'):
        require_hardware_evidence(application(0x07B0, 'SystemB'))


@pytest.mark.parametrize('address,expected', [('1.1.1', 'OfflineSystem7Execution'), ('1.1.7', 'OfflineSystemBExecution')])
def test_job_selects_the_executor_by_model(address, expected):  # 1.1.1: MDT 0705 (BimM112), 1.1.7: Schneider 07B0 (SystemB)
    from knxplain.programming.job import context_for
    assert type(context_for(current_archive(address), {}, '', simulated=True)).__name__ == expected
