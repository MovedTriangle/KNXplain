from device_fixtures import key
import asyncio
import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx.telegram import IndividualAddress, apci
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout

from knxplain.commissioning.serial import AddressJob, AddressPlan
from knxplain.commissioning.adapter.virtual import VirtualAddressAdapter
from knxplain.commissioning.adapter.xknx import XknxAddressAdapter


def plan(**changes):
    fields = dict(current_address='1.1.10', target_address='1.1.250', serial_number='00837b821459',
                  device_id=key('1.1.10'), mask=0x705, manufacturer=131, program_number=110, program_version=67,
                  gateway='10.10.1.61', local_address='1.1.240')
    return AddressPlan(**(fields | changes))


def run(adapter=None, p=None, approval=None, journal=None):
    p = p or plan()
    adapter = adapter or VirtualAddressAdapter(p)
    reports = []
    job = AddressJob(p, adapter, journal or reports.append)
    result = asyncio.run(job.run(p.digest if approval is None else approval))
    return result, adapter, job, reports


def cli_module():
    spec = importlib.util.spec_from_file_location('commission_serial_address',
        Path(__file__).resolve().parents[2] / 'src/knxplain/commissioning/cli.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('changes', [dict(current_address='0.0.0'), dict(target_address='1.1.0'),
    dict(target_address='1.2.10'), dict(target_address='1.1.240'), dict(local_address='1.1.10'),
    dict(serial_number='000000000000'), dict(serial_number='ffffffffffff'),
    dict(serial_number='00837B821459'), dict(serial_number='0083'), dict(mask=True),
    dict(manufacturer=-1), dict(program_version=256), dict(gateway='bad'), dict(target_address=123),
    dict(target_address='1.1.256'), dict(target_address='1/1/10')])
def test_invalid_or_unsupported_plan_never_creates_a_transport(changes):
    with pytest.raises((ValueError, TypeError)):
        plan(**changes)


def test_wire_payload_has_serial_address_and_four_zero_reserved_octets():
    preview = plan().preview()
    raw = bytes.fromhex(preview['apdu_hex'])
    assert raw[2:] == bytes.fromhex('00837b82145911fa00000000')
    assert apci.IndividualAddressSerialWrite.from_knx(raw).address == IndividualAddress('1.1.250')
    assert preview['device_support_verified'] is False
    assert preview['approval_digest'] != plan(target_address='1.1.249').digest
    assert preview['approval_digest'] != plan(gateway='10.10.1.62').digest
    assert preview['approval_digest'] != plan(local_address='1.1.241').digest


def test_virtual_device_changes_address_without_programming_mode_and_without_replay():
    result, adapter, job, reports = run()
    assert result['status'] == 'verified' and result['verified'] and result['simulated']
    assert not adapter.programming_mode
    assert adapter.address == '1.1.250'
    assert len(adapter.writes) == 1
    assert [r['status'] for r in reports] == ['checking', 'delivery_unknown', 'verified']
    assert reports[1]['verified'] is False  # snapshots, not mutable references
    assert result['project_address_updated'] is False
    with pytest.raises(ValueError, match='erneut'):
        asyncio.run(job.run(plan().digest))
    assert len(adapter.writes) == 1


def test_same_address_only_checks_identity_and_does_not_claim_write_support():
    result, adapter, _, _ = run(p=plan(target_address='1.1.10'))
    assert result['status'] == 'already_at_target'
    assert not result['write_attempted'] and adapter.writes == []


@pytest.mark.parametrize('approval', [
    pytest.param('', id='missing'), pytest.param('wrong', id='wrong'),
    pytest.param(plan(target_address='1.1.249').digest, id='stale_digest')])
def test_missing_or_stale_approval_stops_before_first_identity_read(approval):
    class Unreachable:
        simulated = True
        async def identity(self, address):
            pytest.fail('No request permitted before approval')
    with pytest.raises(ValueError, match='Freigabe'):
        run(Unreachable(), approval=approval)


def test_occupied_target_is_rejected_without_sending():
    adapter = VirtualAddressAdapter(plan(), occupied_addresses=['1.1.250'])
    reports = []
    with pytest.raises(ValueError, match='belegt'):
        run(adapter, journal=reports.append)
    assert adapter.writes == []
    assert reports[-1]['status'] == 'rejected'


@pytest.mark.parametrize('field,value', [('serial_number', '00837b821450'),
    ('serial_after_probe_hex', '00837b821450'), ('mask', '0x0701'),
    ('program', {}), ('complete', False), ('written', True)])
def test_unstable_or_wrong_identity_prevents_write(field, value):
    class Changed(VirtualAddressAdapter):
        async def identity(self, address):
            result = await super().identity(address)
            result[field] = value
            return result
    adapter = Changed(plan())
    with pytest.raises(ValueError, match='Geräteidentität'):
        run(adapter)
    assert adapter.writes == []


def test_conflicting_broadcast_source_is_not_hidden_by_correct_first_response():
    class Conflicting(VirtualAddressAdapter):
        async def identity(self, address):
            result = await super().identity(address)
            result['serial_address_read']['responses'].append(
                {'source_address': '1.1.99', 'serial_number': self.plan.serial_number})
            return result
    adapter = Conflicting(plan())
    with pytest.raises(ValueError):
        run(adapter)
    assert adapter.writes == []


def test_device_changed_during_vacancy_check_prevents_write():
    class Changed(VirtualAddressAdapter):
        async def occupied(self, address):
            self.address = '1.1.99'
            return False
    adapter = Changed(plan())
    with pytest.raises(TimeoutError):
        run(adapter)
    assert adapter.writes == []


@pytest.mark.parametrize('cancel', [False, True])
def test_unknown_delivery_is_journaled_and_never_repeated(cancel):
    class Lost(VirtualAddressAdapter):
        async def write(self):
            await super().write()  # Device changed; sender does not know that.
            if cancel:
                raise asyncio.CancelledError()
            raise TimeoutError('confirmation lost')
    adapter = Lost(plan()); reports = []
    job = AddressJob(plan(), adapter, reports.append)
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        asyncio.run(job.run(plan().digest))
    assert len(adapter.writes) == 1 and adapter.address == '1.1.250'
    assert reports[-1]['status'] == 'delivery_unknown' and not reports[-1]['verified']
    with pytest.raises(ValueError):
        asyncio.run(job.run(plan().digest))
    assert len(adapter.writes) == 1


def test_ignored_write_cannot_be_reported_as_verified():
    class Unsupported(VirtualAddressAdapter):
        async def write(self):
            self.writes.append('ignored')
    adapter = Unsupported(plan()); reports = []
    with pytest.raises(TimeoutError):
        run(adapter, journal=reports.append)
    assert reports[-1]['status'] == 'delivery_unknown'
    assert not reports[-1]['verified'] and len(adapter.writes) == 1


def test_journal_failure_before_send_prevents_write():
    adapter = VirtualAddressAdapter(plan())
    def unavailable(report):
        if report['write_attempted']:
            raise OSError('disk full')
    with pytest.raises(OSError):
        run(adapter, journal=unavailable)
    assert adapter.writes == []


def test_durable_journal_refuses_reuse_and_captures_the_bound_plan(tmp_path):
    module = cli_module()
    folder = tmp_path / 'job'
    journal = module.Journal(folder)
    result, *_ = run(journal=journal)
    assert json.loads((folder / 'report.json').read_text()) == result
    assert not (folder / 'report.pending').exists()
    with pytest.raises(FileExistsError):
        module.Journal(folder)


@pytest.fixture
def project_with_one_device():
    p = plan()
    return {'devices': {key('1.1.10'): {'device_id':key('1.1.10'), 'individual_address':'1.1.10', 'knx_serial_number': p.serial_number,
        'application': 'M-0083_A-006E-43-AEDC',
        'knx_identity': {'serial_number': p.serial_number, 'mask': '0x0705', 'program': p.program}}}}


def test_project_plan_of_a_free_target_matches_the_plan_and_leaves_the_project_unchanged(project_with_one_device):
    module = cli_module()
    p = plan()
    before = copy.deepcopy(project_with_one_device)
    assert module.project_plan(project_with_one_device, 'e853ca55d7c359e0963e1b093bc4ecef', '1.1.250', p.gateway, p.local_address) == p
    assert project_with_one_device == before


@pytest.mark.parametrize('excluded', ['1.1.14', '1.1.15', '1.1.16', '1.1.17', '1.1.18', '1.1.20', '1.1.25', '1.1.27'])
def test_project_plan_rejects_a_house_excluded_target(project_with_one_device, excluded):
    module = cli_module()
    p = plan()
    with pytest.raises(ValueError, match='ausgeschlossen'):
        module.project_plan(project_with_one_device, 'e853ca55d7c359e0963e1b093bc4ecef', excluded, p.gateway, p.local_address)


def test_project_plan_rejects_a_target_address_another_device_already_uses(project_with_one_device):
    module = cli_module()
    p = plan()
    project_with_one_device['devices']['09412718982b512885f3f0dbf68c36a8'] = {'individual_address':'1.1.250'}
    with pytest.raises(ValueError, match='belegt'):
        module.project_plan(project_with_one_device, 'e853ca55d7c359e0963e1b093bc4ecef', '1.1.250', p.gateway, p.local_address)


def test_project_plan_rejects_a_serial_number_that_another_device_also_carries(project_with_one_device):
    module = cli_module()
    p = plan()
    project_with_one_device['devices']['09412718982b512885f3f0dbf68c36a8'] = {'individual_address':'1.1.250',
        'knx_serial_number': p.serial_number}
    with pytest.raises(ValueError, match='mehrfach'):
        module.project_plan(project_with_one_device, 'e853ca55d7c359e0963e1b093bc4ecef', '1.1.249', p.gateway, p.local_address)


def test_wrong_tunnel_binding_prevents_real_adapter_requests():
    xknx = SimpleNamespace(current_address=IndividualAddress('1.1.241'))
    adapter = XknxAddressAdapter(xknx, plan())
    for action in [adapter.write(), adapter.identity('1.1.10'), adapter.occupied('1.1.250')]:
        with pytest.raises(ValueError, match='Tunneladresse'):
            asyncio.run(action)


def test_reconnected_real_adapter_cannot_send_under_the_old_session():
    xknx = SimpleNamespace(current_address=IndividualAddress('1.1.240'),
                          connection_manager=SimpleNamespace(connected_since='first'))
    adapter = XknxAddressAdapter(xknx, plan())
    xknx.connection_manager.connected_since = 'second'
    with pytest.raises(ValueError, match='neu aufgebaut'):
        asyncio.run(adapter.write())


def occupancy_adapter(error):
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def connection(address):
        assert str(address) == '1.1.250'
        if error:
            raise error
        async def request(payload):
            assert type(payload) is apci.DeviceDescriptorRead
        yield SimpleNamespace(request=request)
    x = SimpleNamespace(current_address=IndividualAddress('1.1.240'),
                        management=SimpleNamespace(connection=connection))
    return XknxAddressAdapter(x, plan())


@pytest.mark.parametrize('error,occupied', [(None, True), (ManagementConnectionRefused('refused'), True),
    (ManagementConnectionTimeout('timeout'), False)])
def test_real_occupancy_distinguishes_timeout_from_refusal(error, occupied):
    assert asyncio.run(occupancy_adapter(error).occupied('1.1.250')) is occupied


def test_real_occupancy_does_not_swallow_a_network_failure():
    with pytest.raises(OSError):
        asyncio.run(occupancy_adapter(OSError('network failure')).occupied('1.1.250'))


def test_real_adapter_sends_only_serial_write_and_does_not_touch_programming_mode():
    sent = []
    async def send(payload):
        sent.append(payload)
    x = SimpleNamespace(current_address=IndividualAddress('1.1.240'),
                        management=SimpleNamespace(broadcast=SimpleNamespace(send=send)))
    asyncio.run(XknxAddressAdapter(x, plan()).write())
    assert len(sent) == 1 and type(sent[0]) is apci.IndividualAddressSerialWrite
    assert sent[0].serial.hex() == plan().serial_number
    assert str(sent[0].address) == '1.1.250'


def test_cli_defaults_to_offline_preview_and_refuses_missing_execution_approval(monkeypatch, capsys, tmp_path):
    module = cli_module()
    p = plan()
    project = {'devices': {key('1.1.10'): {'device_id':key('1.1.10'), 'individual_address':'1.1.10', 'knx_serial_number': p.serial_number,
        'application': 'M-0083_A-006E-43-AEDC',
        'knx_identity': {'serial_number': p.serial_number, 'mask': '0x0705', 'program': p.program}}}}
    monkeypatch.setattr(module, 'read_project', lambda path: project)
    def forbidden(*args):
        pytest.fail('Preview and missing approval must never enter execution')
    monkeypatch.setattr(module, 'execute', forbidden)
    arguments = ['commission', '--project', 'unused', '--device-id', p.device_id,
                 '--target', p.target_address, '--gateway', p.gateway, '--local-address', p.local_address]
    monkeypatch.setattr(module.sys, 'argv', arguments)
    assert module.main() == 0
    assert json.loads(capsys.readouterr().out)['approval_digest'] == p.digest
    folder = tmp_path / 'not-created'
    monkeypatch.setattr(module.sys, 'argv', arguments + ['--execute', '--output', str(folder)])
    assert module.main() == 1
    assert not folder.exists()


def test_failed_post_write_identity_cannot_change_project_or_mark_success():
    class Replaced(VirtualAddressAdapter):
        async def identity(self, address):
            result = await super().identity(address)
            if self.writes:
                result['serial_number'] = '008300000001'
            return result
    adapter = Replaced(plan()); reports = []
    with pytest.raises(ValueError):
        run(adapter, journal=reports.append)
    assert len(adapter.writes) == 1
    assert reports[-1]['status'] == 'delivery_unknown'
    assert not reports[-1]['verified'] and not reports[-1]['project_address_updated']
