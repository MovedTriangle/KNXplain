"""Address plan for a coupler or IP router without programming button, planning only.

No socket, bus or device access: the plan checks the project, the KNXnet/IP description, the local
device-management reading and the router state it is given, and binds them into an approval digest.
Filter tables and router properties are never part of a plan (K10).
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
import hashlib
import json

from xknx.cemi import CEMIFrame, CEMIMessageCode, CEMIMPropInfo, CEMIMPropWriteRequest
from xknx.exceptions import CouldNotParseAddress
from xknx.profile.const import ResourceObjectType
from xknx.telegram import IndividualAddress, apci

from knxplain.commissioning.project_update import HOUSE_EXCLUSIONS
from knxplain.commissioning.serial import AddressJob, WriteNotSent, gateway_address
from knxplain.devices.facts import is_identity_only
from knxplain.devices.identity import serial_hex
from knxplain.devices.keys import require_device_id
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.router_state import forwarding_effect
from knxplain.i18n import t
from knxplain.transport.group_observation import compare_observations
from knxplain.transport.knxnetip_description import description_problem, secure_problem
from knxplain.transport.local_identity import ADDITIONAL_INDIVIDUAL_ADDRESSES, KNX_INDIVIDUAL_ADDRESS, PARAMETER_OBJECT

OBSERVATION_S = 60
PATHS = ('serial', 'device_management')
STRATEGIES = ('keep', 'move')
ACCEPTANCE = ('router_state_unreadable', 'tunnel_slots_unknown', 'tunnel_slots_contradicted')


def unreadable_note() -> str:
    return t("Forwarding state not readable.")


def coupler_address_name() -> str:
    return t("coupler address")


def _address(value, what=None):
    what = what or t("address")
    if type(value) is not str:
        raise ValueError(t("A canonical {what} is required.", what=what))
    try:
        address = IndividualAddress(value)
    except CouldNotParseAddress as error:
        raise ValueError(t("Invalid {what}.", what=what)) from error
    if str(address) != value:
        raise ValueError(t("A canonical {what} is required.", what=what))
    return address


def coupler_address(value):
    """Line coupler `area.line.0` with area and line at least 1; no area coupler `a.0.0`."""
    address = _address(value, coupler_address_name())
    area, line, device = value.split('.')
    if device != '0' or int(area) < 1 or int(line) < 1:
        raise ValueError(t("Only line couplers a.l.0 with a, l ≥ 1 are allowed as target."))
    return address


def device_address(value, what=None):
    what = what or t("tunnel address")
    address = _address(value, what)
    if value.endswith('.0'):
        raise ValueError(t("The {what} must not be a coupler address.", what=what))
    return address


def _serial(value):
    try:
        return serial_hex(bytes.fromhex(value))
    except (TypeError, ValueError):
        raise ValueError(t("The serial number must be twelve hex characters.")) from None


def address_unchanged_text() -> str:
    return t("The coupler address would not change.")


@dataclass(frozen=True)
class CouplerAddressPlan:
    current_address: str
    target_address: str
    serial_number: str
    mask: int
    gateway: str
    tunnel_address: str
    router_local_address: str | None
    tunnel_targets: tuple[tuple[str, str], ...]
    gateway_self: bool
    path: str
    device_id: str
    restart_ms: int
    router_state_digest: str
    tunnel_slots: tuple[tuple[str, bool], ...]
    observation_s: int
    forwarding_effect: tuple[str, ...] = ()
    acceptance_required: tuple[str, ...] = ()

    plan_kind = 'coupler'

    @classmethod
    def from_report(cls, plan):
        """Rebuild the plan from a journal report, where tuples came back as lists."""
        plan = dict(plan)
        for name in ('tunnel_targets', 'tunnel_slots'):
            plan[name] = tuple(tuple(item) for item in plan[name])
        for name in ('forwarding_effect', 'acceptance_required'):
            plan[name] = tuple(plan[name])
        return cls(**plan)

    def __post_init__(self):
        require_device_id(self.device_id)
        coupler_address(self.current_address)
        coupler_address(self.target_address)
        device_address(self.tunnel_address)
        if self.router_local_address is not None:
            coupler_address(self.router_local_address)
        if self.current_address == self.target_address:
            raise ValueError(address_unchanged_text())
        if self.serial_number != _serial(self.serial_number):
            raise ValueError(t("The serial number must be in canonical form as twelve hex characters."))
        gateway_address(self.gateway)
        if self.path not in PATHS or not set(self.acceptance_required) <= set(ACCEPTANCE):
            raise ValueError(t("Unknown path or unknown acceptance in the coupler job."))
        for old, new in self.tunnel_targets:
            device_address(old), device_address(new)
        if (type(self.mask) is not int or not 0 <= self.mask <= 65535 or type(self.restart_ms) is not int
                or self.restart_ms < 0 or type(self.observation_s) is not int or self.observation_s <= 0):
            raise ValueError(t("Invalid mask, restart or observation value."))

    @property
    def digest(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def preview(self):
        result = {'plan': asdict(self), 'approval_digest': self.digest, 'address_change': True,
                  'network_impact': self._impact(), 'acceptance_required': list(self.acceptance_required),
                  'programming_button_required_by_workflow': False, 'device_support_verified': False}
        if self.path == 'serial':
            payload = apci.IndividualAddressSerialWrite(serial=bytes.fromhex(self.serial_number),
                                                       address=IndividualAddress(self.target_address))
            return result | {'service': 'IndividualAddressSerialWrite', 'apdu_hex': bytes(payload.to_knx()).hex()}
        result |= {'service': 'M_PropWrite', 'cemi_hex': _write_hex(KNX_INDIVIDUAL_ADDRESS, [self.target_address])}
        if self.tunnel_targets:
            result['tunnel_cemi_hex'] = _write_hex(
                ADDITIONAL_INDIVIDUAL_ADDRESSES, [new for _, new in self.tunnel_targets]
            )
        return result

    def write_steps(self):
        """Order of the writes: tunnel addresses first (K14), then the router address. The serial path is one
        broadcast."""
        if self.path == 'serial':
            return ['serial_write']
        return (['tunnel_addresses'] if self.tunnel_targets else []) + ['router_address']

    def _impact(self):
        old, new = ('.'.join(a.split('.')[:2]) for a in (self.current_address, self.target_address))
        lines = [t("Role {old} → {new}: address {current} → {target}.", old=old, new=new, current=self.current_address,
                   target=self.target_address), *self.forwarding_effect]
        if self.gateway_self:
            lines.append(t("The HA tunnel is disconnected and must reconnect."))
            lines.append(self._sender_line())
        lines.append(t("The effect of the filter on the tunnel is checked afterwards."))
        lines.append(t("Filter table and router settings are not written."))
        lines.append(t("Restart manually if needed: knxplain sends no restart."))
        return lines

    def _sender_line(self):
        if not self.tunnel_targets:
            return t(
                "Tunnel addresses stay unchanged; the forwarding to the tunnel stays as before. ACTIVE_PATH stays "
                "closed as long as the tunnel address is not on the target line."
            )
        return t("HA sender address changes from {old} to {new}.", old=', '.join(old for old, _ in self.tunnel_targets),
                 new=', '.join(new for _, new in self.tunnel_targets))


def _write_hex(pid, addresses):
    info = CEMIMPropInfo(object_type=ResourceObjectType(PARAMETER_OBJECT), object_instance=1, property_id=pid,
                         number_of_elements=len(addresses), start_index=1)
    data = b''.join(IndividualAddress(a).raw.to_bytes(2, 'big') for a in addresses)
    request = CEMIMPropWriteRequest(property_info=info, data=data)
    return CEMIFrame(code=CEMIMessageCode.M_PROP_WRITE_REQ, data=request).to_knx().hex()


def _coupler_row(project, device_id):
    require_device_id(device_id)
    row = project['devices'].get(device_id)
    if row is None:
        raise ValueError(t("The device does not exist in the project."))
    if not is_identity_only(row):
        raise ValueError(t("Only an identity device without application can be addressed as a coupler."))
    if not isinstance(row.get('knx_serial_number'), str) or not isinstance(row.get('knx_identity'), dict):
        raise ValueError(t("The identity device lacks the serial number or the stored identity."))
    return row


def _is_rollback(row, serial, target):
    return any(change.get('previous_address') == target and _serial(change.get('serial_number', '')) == serial
               for change in row.get('address_changes', []))


def _other_devices(project, device_id):
    return [row for key, row in project['devices'].items() if key != device_id]


def _project_addresses(project, device_id):
    used = set()
    for row in _other_devices(project, device_id):
        used.add(row.get('individual_address'))
        used.update(row.get('tunnel_addresses') or [])
    return used


def _check_target(project, device_id, row, serial, target):
    others = _other_devices(project, device_id)
    if target in _project_addresses(project, device_id):
        raise ValueError(t("The target address {target} is taken in the project.", target=target))
    if any(isinstance(d.get('knx_serial_number'), str) and _serial(d['knx_serial_number']) == serial for d in others):
        raise ValueError(t("The serial number is assigned more than once in the project."))
    area, line, _ = target.split('.')
    # A device at area.line.0 already took the target above, so only devices of the line remain here.
    if not _is_rollback(row, serial, target) and not any(
        str(d.get('individual_address')).startswith(f'{area}.{line}.')
        and isinstance(d.get('knx_serial_number'), str)
        for d in others
    ):
        raise ValueError(
            t(
                "The line {area}.{line} is not in use in the project (no device with a serial number).",
                area=area,
                line=line,
            )
        )


def _check_gateway(description, local, current, serial):
    """Own gateway only when the description reports this serial number. Returns whether it is the own gateway."""
    if description is None:
        return False
    if (problem := secure_problem(description)):
        raise ValueError(problem)
    if description['serial_number'] != serial:
        return False
    if (problem := description_problem(description, address=current)):
        raise ValueError(problem)
    local = local or {}
    if local.get('serial_number') != serial:
        raise ValueError(t("The local device management does not report the serial number of the coupler."))
    addresses = {local.get('router_address_device_object'), local.get('router_address_parameter_object')} - {None}
    if addresses != {current}:
        raise ValueError(t("The router address read locally ({addresses}) does not match {current}.",
                           addresses=sorted(addresses) or t("not readable"), current=current))
    return True


def _restart_ms(profile, mask):
    value = (profile or MaskCatalog().resolve(mask)).features.get('RestartTime')
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(t("The mask file names no RestartTime; the wait after the change is unknown.")) from None


def _slots(description, tunnel_address):
    slots = description.get('tunnelling_slots')
    if slots is None:
        return (), ('tunnel_slots_unknown',)
    result = tuple((slot['address'], bool(slot['free'])) for slot in slots)
    if any(free and address != tunnel_address for address, free in result):
        return result, ()
    own = next((slot for slot in slots if slot['address'] == tunnel_address), None)
    if tunnel_address is not None and (own is None or not own['usable']):
        return result, ('tunnel_slots_contradicted',)
    raise ValueError(
        t("No free tunnel slot besides KNXplain: Home Assistant might not be able to connect after the change.")
    )


def _tunnel_targets(project, device_id, target, local, description, strategy, path):
    if strategy == 'keep':
        return ()
    if path != 'device_management':
        raise ValueError(t("Tunnel addresses can only be moved through the local device management."))
    current = local.get('additional_addresses')
    if current is None:
        current = sorted(slot['address'] for slot in description.get('tunnelling_slots') or [])
    if not current:
        raise ValueError(t("The current tunnel addresses are unknown; they cannot be moved."))
    prefix = target.rsplit('.', 1)[0]
    pairs = tuple((old, f'{prefix}.{device_address(old).raw & 255}') for old in current)
    taken = _project_addresses(project, device_id) | HOUSE_EXCLUSIONS
    if len({new for _, new in pairs}) != len(pairs) or any(new in taken for _, new in pairs):
        raise ValueError(t("A tunnel target address is taken or excluded in the project (taken)."))
    return pairs


def _router_acceptance(router_state):
    if router_state is None:
        return ('router_state_unreadable',), (unreadable_note(),)
    rows = [*router_state['resources'].values(), router_state['filter_table']]
    unreadable = any(row.get('status') == 'nicht lesbar' for row in rows)  # i18n-ok: stored status
    return (('router_state_unreadable',) if unreadable else ()), tuple(forwarding_effect(router_state))


def _state_digest(router_state):
    return hashlib.sha256(json.dumps(router_state, sort_keys=True, default=str).encode()).hexdigest()


def coupler_plan(project, device_id, target, *, gateway, tunnel_address, local_identity, description, router_state,
                 tunnel_strategy, path='serial', profile=None) -> CouplerAddressPlan:
    """Plan an address change of a coupler. Raises ValueError with a reason; nothing is sent."""
    row = _coupler_row(project, device_id)
    current, serial, mask = (
        row['individual_address'],
        _serial(row['knx_serial_number']),
        int(row['knx_identity']['mask'], 16),
    )
    coupler_address(target)
    if current == target:
        raise ValueError(address_unchanged_text())
    device_address(tunnel_address, t("tunnel address of KNXplain"))
    if path not in PATHS or tunnel_strategy not in STRATEGIES:
        raise ValueError(t("Unknown path or unknown tunnel strategy."))
    _check_target(project, device_id, row, serial, target)
    gateway_self = _check_gateway(description, local_identity, current, serial)
    if path == 'device_management' and not (gateway_self and description['services']['device_management'] is True):
        raise ValueError(
            t("The local device management is only possible for the own gateway that announces device management.")
        )
    slots, slot_acceptance = _slots(description, tunnel_address) if gateway_self else ((), ())
    targets = _tunnel_targets(
        project, device_id, target, local_identity or {}, description or {}, tunnel_strategy, path
    )
    router_acceptance, effect = _router_acceptance(router_state)
    return CouplerAddressPlan(
        current,
        target,
        serial,
        mask,
        gateway,
        tunnel_address,
        local_identity['router_address_device_object'] if gateway_self else None,
        targets,
        gateway_self,
        path,
        device_id,
        _restart_ms(profile, mask) if gateway_self else 0,
        _state_digest(router_state),
        slots,
        OBSERVATION_S,
        effect,
        router_acceptance + slot_acceptance,
    )


def simulated_inputs(row):
    """Stand-in readings of the simulation: only what the project stores, never a router state (so it needs
    acceptance)."""
    serial, stored = _serial(row['knx_serial_number']), row.get('knxnetip_description')
    tunnels = list(row.get('tunnel_addresses') or [])
    inputs = {'description': None, 'local_identity': None, 'router_state': None,
              'tunnel_address': tunnels[0] if tunnels else '0.0.240'}
    if isinstance(stored, dict) and stored.get('serial_number') == serial:
        address = row['individual_address']
        inputs['description'] = {**stored, 'individual_address': address}
        inputs['local_identity'] = {'serial_number': serial, 'router_address_device_object': address,
                                    'router_address_parameter_object': address,
                                    'additional_addresses': tunnels or None, 'problems': {}, 'read_only': True}
    return inputs


def choose_path(requested, serial, inputs):
    """`auto` takes the device-management path only when the gateway is ours, announces it and reads its properties
    (K15)."""
    if requested in PATHS:
        return requested
    description, local = inputs['description'], inputs['local_identity']
    usable = (description is not None and local is not None and description['serial_number'] == serial
              and local.get('serial_number') == serial and description['services']['device_management'] is True
              and not local.get('problems') and local.get('additional_addresses') is not None)
    return 'device_management' if usable else 'serial'


def missing_acceptance(plan, accepted):
    """Acceptances the plan requires and the caller did not give, in plan order."""
    given = set(accepted)
    return [name for name in plan.acceptance_required if name not in given]


def rollback_plan(project, device_id, job_report) -> CouplerAddressPlan:
    """Plan that moves a gateway back to the addresses before an own-gateway job with a forwarding regression.

    A new plan with its own digest and its own approval; nothing is sent and nothing is run from here (K5 exception).
    The project still holds the old addresses, because a regression is never published.
    """
    def refuse(reason):
        raise ValueError(t("No rollback possible: {reason}", reason=reason))
    if (job_report.get('plan_kind') != 'coupler' or job_report.get('status') != 'forwarding_regression'
            or job_report.get('rollback_offer') is not True):
        refuse(t("The job offers no rollback."))
    plan = CouplerAddressPlan.from_report(job_report['plan'])
    if plan.device_id != device_id or not plan.gateway_self:
        refuse(t("The job does not belong to this device, or it does not belong to the own gateway."))
    row = _coupler_row(project, device_id)
    if row['individual_address'] != plan.current_address or _serial(row['knx_serial_number']) != plan.serial_number:
        raise ValueError(t("The project no longer matches the job that the rollback reverses."))
    taken = _project_addresses(project, device_id)
    if taken & {plan.current_address, *(old for old, _ in plan.tunnel_targets)}:
        refuse(t("An old address is now taken in the project."))
    renamed = dict(plan.tunnel_targets)
    note = t(
        "Rollback of the job {current} → {target} after a drop in forwarding. Router state and tunnel slots are read "
        "again before writing.",
        current=plan.current_address,
        target=plan.target_address,
    )
    return CouplerAddressPlan(
        plan.target_address, plan.current_address, plan.serial_number, plan.mask, plan.gateway,
        renamed.get(plan.tunnel_address, plan.tunnel_address), plan.target_address,
        tuple((new, old) for old, new in plan.tunnel_targets), True, plan.path, plan.device_id, plan.restart_ms,
        plan.router_state_digest, (), plan.observation_s, (note,),
        tuple(dict.fromkeys((*plan.acceptance_required, 'tunnel_slots_unknown'))))


def check_coupler_identity(observation, plan, address):
    """Fresh read-only identity of a device without program identity: mask and serial number only."""
    probe = observation.get('serial_address_read', {})
    responses = probe.get('responses', [])
    if (observation.get('complete') is not True or observation.get('read_only') is not True
            or observation.get('written') is not False or observation.get('address') != address
            or observation.get('mask') != f'0x{plan.mask:04X}' or observation.get('program') is not None
            or observation.get('identity_kind') != 'serial_only'
            or observation.get('serial_number') != plan.serial_number
            or observation.get('serial_repeat_hex') != plan.serial_number
            or observation.get('serial_after_probe_hex') != plan.serial_number
            or probe.get('status') != 'confirmed_at_expected_address'
            or probe.get('request_serial') != plan.serial_number or probe.get('addresses') != [address]
            or not responses or any(r.get('source_address') != address
                or r.get('serial_number') != plan.serial_number for r in responses)):
        raise ValueError(t("The fresh identity of the coupler or the serial number assignment is not unique."))


class CouplerAddressJob(AddressJob):
    """Serial-number path for a foreign coupler; same journal and no-replay rules as `AddressJob`.

    The own gateway and the device-management path need a reconnect and are not run here.
    """

    def __init__(self, plan, adapter, journal):
        if plan.gateway_self:
            raise ValueError(
                t("The job for the own gateway needs a reconnect and a follow-up check; only foreign couplers here.")
            )
        if plan.path != 'serial':
            raise ValueError(t("This job uses only the serial number path, not the local device management."))
        super().__init__(plan, adapter, journal)
        self.report['plan_kind'] = plan.plan_kind

    def check_identity(self, observation, address):
        check_coupler_identity(observation, self.plan, address)


GATEWAY_TIMEOUT_S = 600


def epoch_reason() -> str:
    return t("The evidence does not come from a new epoch of the tunnel connection.")


def restart_reason() -> str:
    return t(
        "The local address is new, the KNXnet/IP description still reports the old one. The change takes effect only "
        "after a restart (briefly unplug the bus connector). knxplain sends no restart. Then resolve the job."
    )


def tunnel_kept_reason() -> str:
    return t(
        "The gateway reports the target address but did not drop the tunnel. Without a new epoch of the tunnel "
        "connection this does not count as proof. Reconnect knxplain, then resolve the job."
    )


def _jsonable(value):
    return json.loads(
        json.dumps(value, default=lambda item: item.isoformat() if hasattr(item, 'isoformat') else str(item))
    )


def _router_addresses(local):
    return {local.get('router_address_device_object'), local.get('router_address_parameter_object')} - {None}


def _tunnel_ok(plan, evidence, local):
    """Moved slots: the new connection sits on one of the planned tunnel addresses. Otherwise unchanged."""
    new = {new for _, new in plan.tunnel_targets}
    if not new:
        return evidence.get('tunnel_address') == plan.tunnel_address
    return evidence.get('tunnel_address') in new and new <= set(local.get('additional_addresses') or [])


def _checks(plan, evidence, identity_ok):
    description, local = evidence.get('description') or {}, evidence.get('local_identity') or {}
    return {'a': description.get('individual_address') == plan.target_address
                 and description.get('serial_number') == plan.serial_number,
            'b': _router_addresses(local) == {plan.target_address},
            'c': _tunnel_ok(plan, evidence, local), 'd': identity_ok, 'e': False}


def gateway_outcome(plan, evidence, epoch_before, identity_ok, forwarding):
    """K8/K9 as a pure decision. `verified` needs (a)-(e) in a new connection epoch; nothing else counts."""
    checks = _checks(plan, evidence, identity_ok)
    checks['e'] = bool(forwarding) and forwarding.get('verdict') == 'unverändert'  # i18n-ok: stored verdict

    def result(status, reason, cause=None):
        """`cause` names a missing new epoch as a code (tunnel_kept, no_new_epoch): code decides on it, never on
        `reason`."""
        return {'status': status, 'checks': dict(checks), 'reason': reason, 'cause': cause, 'forwarding': forwarding,
                'verified': status == 'verified', 'rollback_offer': status == 'forwarding_regression'}
    if evidence.get('epoch') in (None, epoch_before):
        kept = evidence.get('epoch') is not None and checks['a'] and checks['b']
        return (
            result('delivery_unknown', tunnel_kept_reason(), 'tunnel_kept')
            if kept
            else result('delivery_unknown', epoch_reason(), 'no_new_epoch')
        )
    if checks['b'] and not checks['a']:
        return result('written_pending_restart', restart_reason())
    if not (checks['a'] and checks['b']):
        return result(
            'delivery_unknown', t("The description and the local device management do not confirm the target address.")
        )
    if not checks['c']:
        return result(
            'delivery_unknown',
            t("The tunnel address of the new connection or the additional addresses differ from the job."),
        )
    if not checks['d']:
        return result('delivery_unknown', t("The bus identity at the target is not confirmed."))
    if forwarding is None:
        return result('delivery_unknown', t("Forwarding not verified."))
    if forwarding['forwarding_regression']:
        return result('forwarding_regression', forwarding['reason'])
    if not checks['e']:
        return result('delivery_unknown', t("Forwarding not verified: {reason}", reason=forwarding['reason']))
    return result('verified', t("All evidence (a)–(e) agrees in a new connection epoch."))


async def _target_identity(plan, adapter):
    try:
        identity = await adapter.identity(plan.target_address)
        check_coupler_identity(identity, plan, plan.target_address)
    except Exception:
        return None, False
    return identity, True


async def assess_gateway(plan, adapter, epoch_before, baseline):
    """Read-only evidence in the current epoch and its judgement. Used by the job and by `recover_gateway_self`."""
    evidence = await adapter.collect()
    identity, identity_ok = await _target_identity(plan, adapter)
    forwarding = None
    checks = _checks(plan, evidence, identity_ok)
    if all(checks[name] for name in 'abcd') and evidence.get('epoch') not in (None, epoch_before):
        after = _jsonable(await adapter.observe(plan.observation_s))
        forwarding = compare_observations(baseline, after)
    outcome = gateway_outcome(plan, evidence, epoch_before, identity_ok, forwarding)
    if outcome['status'] in ('verified', 'forwarding_regression') and adapter.epoch != evidence['epoch']:
        outcome = gateway_outcome(plan, {**evidence, 'epoch': None}, epoch_before, identity_ok, forwarding)
    return outcome, identity, evidence


class GatewaySelfJob(AddressJob):
    """Readdress the gateway that carries our own tunnel: write, reconnect in a new epoch, verify independently.

    Path `device_management`: one local session writes the tunnel addresses (K14), then the router address, each `.con`
    checked and journalled. A negative `.con` stops everything. Path `serial`: as for a foreign coupler, tunnel
    addresses stay. Nothing is repeated; the restart after a pending write is the user's, never sent here (K9).
    """

    def __init__(self, plan, adapter, journal):
        if not plan.gateway_self:
            raise ValueError(t("This job applies only to the own gateway."))
        super().__init__(plan, adapter, journal)
        self.report.update(plan_kind=plan.plan_kind, writes=[], rollback_offer=False)

    def check_identity(self, observation, address):
        check_coupler_identity(observation, self.plan, address)

    def status(self, value):
        self.report['status'] = value
        self.save()

    async def run(self, approval_digest):
        if self.started:
            raise ValueError(t("An address job must not be run again."))
        self.started = True
        if type(approval_digest) is not str or approval_digest != self.plan.digest:
            raise ValueError(t("The concrete approval does not match serial number, target and tunnel."))
        self.status('checking')
        try:
            async with asyncio.timeout(GATEWAY_TIMEOUT_S):
                baseline = await self._before()
                await self._write()
                await self._after(baseline)
            return self.report
        except BaseException as error:
            self.report['verified'] = False
            self.report['status'] = 'delivery_unknown' if self.report['write_attempted'] else 'rejected'
            self.report['error'] = f'{type(error).__name__}: {error}'
            self.save()
            raise

    async def _before(self):
        plan, adapter = self.plan, self.adapter
        before = await adapter.identity(plan.current_address)
        self.check_identity(before, plan.current_address)
        self.report['identity_before'] = before
        self.report['epoch_before'] = adapter.epoch
        self._check_origin(await adapter.collect())
        for address in [plan.target_address, *(new for _, new in plan.tunnel_targets)]:
            if await adapter.occupied(address):
                raise ValueError(t("The target address {address} is occupied.", address=address))
        self.status('observing_before')
        baseline = _jsonable(await adapter.observe(plan.observation_s))
        self.report['observation_before'] = baseline
        self.check_identity(await adapter.identity(plan.current_address), plan.current_address)
        return baseline

    def _check_origin(self, evidence):
        plan, description = self.plan, evidence.get('description') or {}
        local = evidence.get('local_identity') or {}
        if evidence.get('epoch') != self.report['epoch_before']:
            raise ValueError(t("The connection epoch changed during the check."))
        if (
            description.get('individual_address') != plan.current_address
            or description.get('serial_number') != plan.serial_number
        ):
            raise ValueError(t("The KNXnet/IP description no longer matches the planned gateway."))
        if _router_addresses(local) != {plan.current_address}:
            raise ValueError(
                t("The router address read locally no longer matches {current}.", current=plan.current_address)
            )

    async def _write(self):
        self.report.update(status='delivery_unknown', write_attempted=True)
        self.save()
        for step in self.adapter.write_steps():
            entry = {'step': step, 'confirmed': None}
            self.report['writes'].append(entry)
            self.save()
            try:
                result = await self.adapter.write_step(step)
            except WriteNotSent:
                # The guard held this step back before sending; only earlier steps can have reached the gateway.
                self.report['writes'].pop()
                self.report['write_attempted'] = bool(self.report['writes'])
                raise
            entry.update(_jsonable(result))
            self.save()
            if entry['confirmed'] is not True:
                raise ValueError(t("The confirmation for {step} was not positive ({detail}); nothing more was written.",
                                   step=step, detail=entry.get('detail')))

    async def _after(self, baseline):
        self.status('awaiting_reconnect')
        epoch_before = self.report['epoch_before']
        self.report['epoch_after'] = await self.adapter.reconnect(self.plan.restart_ms, epoch_before)
        outcome, identity, _ = await assess_gateway(self.plan, self.adapter, epoch_before, baseline)
        self.report.update(
            status=outcome['status'],
            verified=outcome['verified'],
            checks=outcome['checks'],
            reason=outcome['reason'],
            cause=outcome['cause'],
            forwarding=outcome['forwarding'],
            rollback_offer=outcome['rollback_offer'],
        )
        if identity is not None:
            self.report['identity_after'] = identity
        if outcome['verified']:
            self.report['project_reconciliation_required'] = True
        self.save()
        if outcome['status'] == 'delivery_unknown':
            raise ValueError(outcome['reason'])


async def _origin_identity(plan, adapter, evidence):
    description, local = evidence.get('description') or {}, evidence.get('local_identity') or {}
    if (description.get('individual_address') != plan.current_address
            or _router_addresses(local) != {plan.current_address}):
        return None
    try:
        identity = await adapter.identity(plan.current_address)
        check_coupler_identity(identity, plan, plan.current_address)
    except Exception:
        return None
    return identity


async def recover_gateway_self(report, adapter):
    """Read only: assign an unresolved gateway job to the target, the origin or still open. Never writes."""
    plan = CouplerAddressPlan.from_report(report['plan'])
    outcome, identity, evidence = await assess_gateway(
        plan, adapter, report['epoch_before'], report['observation_before']
    )
    result = {**report, 'status': outcome['status'], 'verified': outcome['verified'], 'checks': outcome['checks'],
              'reason': outcome['reason'], 'cause': outcome['cause'], 'forwarding': outcome['forwarding'],
              'rollback_offer': outcome['rollback_offer'], 'epoch_after': evidence.get('epoch'), 'position': 'target'}
    if identity is not None:
        result['identity_after'] = identity
    if outcome['status'] != 'delivery_unknown':
        return result
    result['position'] = 'open'
    if outcome['cause'] != 'no_new_epoch' and (origin := await _origin_identity(plan, adapter, evidence)) is not None:
        result.update(position='origin', status='confirmed_at_original_address', resolution_identity=origin)
    return result
