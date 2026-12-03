"""Plan C6: the validate step of both real executions refuses in German."""
from types import SimpleNamespace

import pytest

from knxplain.programming.adapter.system7 import RealSystem7Execution
from knxplain.programming.adapter.system_b import RealSystemBExecution


@pytest.mark.parametrize('execution', [RealSystem7Execution, RealSystemBExecution])
def test_a_foreign_adapter_is_refused_in_german(execution):
    with pytest.raises(ValueError, match='Die reale Ausführung braucht ihren eigenen gebundenen Geräteadapter.'):
        execution.validate(SimpleNamespace(), {}, None, {})


@pytest.mark.parametrize('execution, adapter', [(RealSystem7Execution, 'RealSystem7Adapter'),
                                                (RealSystemBExecution, 'RealSystemBAdapter')])
def test_a_changed_archive_or_candidate_is_refused_in_german(execution, adapter, monkeypatch):
    module = __import__(execution.__module__, fromlist=[adapter])
    fake = type(adapter, (), {})
    monkeypatch.setattr(module, adapter, fake)
    context = SimpleNamespace(approved=lambda: True, approve_full_download=True, approve_basic_restart=True, archive=b'a',
                              approved_archive_sha256='0' * 64)
    bound = fake(); bound.context = context
    with pytest.raises(ValueError, match='Das freigegebene Archiv hat sich nach der Freigabe geändert.'):
        execution.validate(context, {}, bound, {})
    context.approved_archive_sha256 = __import__('hashlib').sha256(b'a').hexdigest()
    context.candidate, context.contract = (lambda: {'x': 1}), (lambda: {})
    with pytest.raises(ValueError, match='Das Abbild weicht vom freigegebenen Kandidaten ab.'):
        execution.validate(context, {}, bound, {})
