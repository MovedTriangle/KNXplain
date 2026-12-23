"""A guard that refuses a write before anything is sent ends the job as rejected, never as delivery_unknown."""
import asyncio
from dataclasses import replace

import pytest

from commissioning.test_coupler import plan_for
from commissioning.test_new_devices import BUTTON_PLAN, SERIAL_PLAN, ButtonDevice, SerialDevice
from commissioning.test_serial import PLAN, Device
from knxplain.commissioning.adapter.virtual import VirtualGatewayAdapter
from knxplain.commissioning.coupler import GatewaySelfJob
from knxplain.commissioning.new_device_button import NewDeviceButtonJob
from knxplain.commissioning.new_devices import NewDeviceSerialJob
from knxplain.commissioning.serial import AddressJob, WriteNotSent


def refusing(adapter_class):
    class Refusing(adapter_class):
        async def write(self):
            raise WriteNotSent('The local basis was changed during the check.')
    return Refusing


@pytest.mark.parametrize('make_job', [
    lambda journal: AddressJob(PLAN, refusing(Device)(), journal),
    lambda journal: NewDeviceSerialJob(SERIAL_PLAN, refusing(SerialDevice)(SERIAL_PLAN), journal),
    lambda journal: NewDeviceButtonJob(replace(BUTTON_PLAN, current_address='1.1.5'),
                                       refusing(ButtonDevice)(replace(BUTTON_PLAN, current_address='1.1.5')),
                                       journal),
])
def test_refused_single_write_ends_the_job_as_rejected(journal, make_job):
    job = make_job(journal)
    with pytest.raises(WriteNotSent):
        asyncio.run(job.run(job.plan.digest))
    final = journal[-1]
    assert (final['status'], final['write_attempted'], final['verified']) == ('rejected', False, False)
    assert final['error'] == 'WriteNotSent: The local basis was changed during the check.'


class GuardedGateway(VirtualGatewayAdapter):
    """Refuses the write of one named step, as the web guard does when the basis changed."""

    def __init__(self, plan, refuse_step):
        super().__init__(plan, project_groups=['1/1/1'])
        self.refuse_step = refuse_step

    async def write_step(self, name):
        if name == self.refuse_step:
            raise WriteNotSent('The local basis was changed during the check.')
        return await super().write_step(name)


def test_refused_first_gateway_step_ends_the_job_as_rejected(journal):
    plan = plan_for(path='device_management', tunnel_strategy='move')
    adapter = GuardedGateway(plan, 'tunnel_addresses')
    with pytest.raises(WriteNotSent):
        asyncio.run(GatewaySelfJob(plan, adapter, journal).run(plan.digest))
    final = journal[-1]
    assert (final['status'], final['write_attempted'], final['writes']) == ('rejected', False, [])
    assert adapter.steps == []


def test_refused_later_gateway_step_stays_delivery_unknown(journal):
    # The tunnel addresses were already written; only the router address was held back.
    plan = plan_for(path='device_management', tunnel_strategy='move')
    adapter = GuardedGateway(plan, 'router_address')
    with pytest.raises(WriteNotSent):
        asyncio.run(GatewaySelfJob(plan, adapter, journal).run(plan.digest))
    final = journal[-1]
    assert (final['status'], final['write_attempted']) == ('delivery_unknown', True)
    assert [w['step'] for w in final['writes']] == ['tunnel_addresses'] and adapter.steps == ['tunnel_addresses']


def test_other_write_errors_keep_delivery_unknown(journal):
    class Broken(Device):
        async def write(self):
            raise OSError('tunnel lost while sending')
    with pytest.raises(OSError):
        asyncio.run(AddressJob(PLAN, Broken(), journal).run(PLAN.digest))
    assert (journal[-1]['status'], journal[-1]['write_attempted']) == ('delivery_unknown', True)
