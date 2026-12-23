"""Button path for new devices: read-only detection of programming mode and the address write with restart."""
import math

from xknx.telegram import apci

from knxplain.commissioning.new_devices import NewDeviceJob, check_new_identity
from knxplain.commissioning.serial import send_once
from knxplain.i18n import t

BUTTON_WINDOW_SECONDS = 60
ROUND_SECONDS = 3  # KNX timeout of IndividualAddressRead, as in xknx nm_individual_address_read


async def read_programming_mode(management, timeout=ROUND_SECONDS):
    """One IndividualAddressRead round. Every reply counts: two devices can answer from the same address."""
    replies = []
    async for reply in management.broadcast.request(apci.IndividualAddressRead(), timeout=timeout):
        if type(reply.payload) is apci.IndividualAddressResponse:
            replies.append(str(reply.source_address))
    return replies


async def detect_programming_mode(management, window=BUTTON_WINDOW_SECONDS):
    """Repeat read rounds until a device answers or the window ends. Read-only."""
    for _ in range(max(1, math.ceil(window / ROUND_SECONDS))):
        replies = await read_programming_mode(management)
        if len(replies) == 1:
            return {'state': 'single', 'address': replies[0], 'responders': replies}
        if replies:
            return {'state': 'multiple', 'address': None, 'responders': replies}
    return {'state': 'none', 'address': None, 'responders': []}


def _check_detected(found, plan):
    if found != [plan.current_address]:
        raise ValueError(t('Exactly one device must be in programming mode at the detected address.'))


def _identity_facts(after):
    return {'identity_after': after, 'serial_number': after.get('serial_number'), 'mask': after.get('mask')}


class NewDeviceButtonJob(NewDeviceJob):
    """Write, verify at the target, then restart. Restart and its check never undo a verified write."""

    identity_verified = False

    async def _transact(self):
        _check_detected(await self.adapter.programming_mode(), self.plan)
        if await self.adapter.occupied(self.plan.target_address):
            raise ValueError(t('The requested physical address is occupied.'))
        self.report.update(status='delivery_unknown', write_attempted=True)
        self.save()
        await send_once(self.adapter.write, self.report)
        after = await self.adapter.identity(self.plan.target_address)
        check_new_identity(after, self.plan, self.plan.target_address, serial=after.get('serial_number'))
        if await self.adapter.programming_mode() != [self.plan.target_address]:
            raise ValueError(t('Exactly one device must be in programming mode at the target address.'))
        self.report.update(_identity_facts(after))
        self.identity_verified = True
        self.save()
        try:
            await self.adapter.restart(self.plan.target_address)
            if not await self.adapter.occupied(self.plan.target_address):
                raise ValueError(t('The device does not answer at the target address after the restart.'))
            if await self.adapter.programming_mode():
                raise ValueError(t('The device is still in programming mode.'))
        except Exception as error:
            self._fail(error)
            return
        self.report.update(status='verified', verified=True)
        self.save()

    def _fail(self, error):
        if not self.identity_verified:
            return super()._fail(error)
        self.report.update(status='verified_programming_mode_open', verified=True,
                           error=f'{type(error).__name__}: {error}')
        self.save()


async def recover_button(adapter, plan, report):
    """Read at the target, else look for the device in programming mode at its old address. Never writes or restarts."""
    try:
        after = await adapter.identity(plan.target_address)
        check_new_identity(after, plan, plan.target_address, serial=after.get('serial_number'))
    except Exception:
        if await adapter.occupied(plan.target_address):
            raise
        _check_detected(await adapter.programming_mode(), plan)
        report.update(status='confirmed_at_original_address', verified=False)
        return report
    report.update(_identity_facts(after), verified=True)
    report['status'] = 'verified_programming_mode_open' if await adapter.programming_mode() else 'verified'
    return report
