"""Verified changes to a project device’s KNX routing address.

Historical device readings are never rewritten or rebound to another address.
"""
import copy

from knxplain.projects.format import encode_project
from knxplain.commissioning.serial import AddressPlan, _check_identity
from knxplain.i18n import t

# todo: we need the possibility to do this in the web interface and make this list project based
HOUSE_EXCLUSIONS = {'1.1.14', '1.1.15', '1.1.16', '1.1.17', '1.1.18', '1.1.20', '1.1.25', '1.1.27'}
WORK_EXCLUSIONS = {'1.1.20'}


def _incomplete_proof() -> str:
    return t('The address proof contains no complete job.')


def _unconfirmed_change() -> str:
    return t('Only a confirmed address change may be taken into the project.')


def _identity_changed() -> str:
    return t('The project identity has changed.')


def project_plan(project, address, target, gateway, local_address):
    from knxplain.devices.keys import require_device_id
    require_device_id(address)
    device = project['devices'][address]
    if device.get('profile_problem'):
        raise ValueError(device['profile_problem']['detail'])
    current = device['individual_address']
    if device.get('work_excluded') or current in HOUSE_EXCLUSIONS or target in HOUSE_EXCLUSIONS:
        raise ValueError(t('This device or address is excluded from further work.'))
    if any(key != address and row['individual_address'] == target for key, row in project['devices'].items()):
        raise ValueError(t('The target address is already occupied in the project.'))
    serial = device.get('knx_serial_number')
    if not isinstance(serial, str) or not device.get('knx_identity'):
        raise ValueError(t('The serial number of this device is not known yet. Read it from the device first.'))
    if any(a != address and isinstance(d.get('knx_serial_number'), str)
           and d['knx_serial_number'].lower() == serial.lower() for a, d in project['devices'].items()):
        raise ValueError(t('The serial number is assigned more than once in the project.'))
    identity = device['knx_identity']
    manufacturer, program = device['application'].split('_A-', 1)
    number, version, *_ = program.split('-')
    p = {'manufacturer': int(manufacturer[2:], 16), 'number': int(number, 16), 'version': int(version, 16)}
    if identity.get('program') != p or identity.get('serial_number') != serial:
        raise ValueError(t('The stored identity and the project device contradict each other.'))
    return AddressPlan(current, target, serial, int(identity['mask'], 16),
                       p['manufacturer'], p['number'], p['version'], gateway, local_address, device_id=address)


def readdress_project(project, report, *, simulated=False):
    """Pure transformation, accepting only a verified result of the intended mode."""
    try:
        plan = AddressPlan(**report['plan'])
    except (KeyError, TypeError) as error:
        raise ValueError(_incomplete_proof()) from error
    if (report.get('status') != 'verified' or report.get('verified') is not True
            or report.get('simulated') is not simulated or report.get('approval_digest') != plan.digest
            or report.get('write_attempted') is not True):
        raise ValueError(_unconfirmed_change())
    _check_identity(report['identity_after'], plan, plan.target_address)
    old, new = plan.current_address, plan.target_address
    from knxplain.devices.keys import require_device_id
    key = require_device_id(plan.device_id)
    if old == new:
        raise ValueError(t('The address was not changed.'))
    device = project['devices'][key]
    if device.get('knx_serial_number') != plan.serial_number or device['individual_address'] != old:
        raise ValueError(_identity_changed())
    if project_plan(project, key, new, plan.gateway, plan.local_address) != plan:
        raise ValueError(t('The job no longer matches the project.'))
    result = copy.deepcopy(project)
    moved = result['devices'][key]
    moved['individual_address'] = new
    mapping = {}
    moved.setdefault('previous_knx_identities', []).append(copy.deepcopy(moved['knx_identity']))
    moved['knx_identity'] = copy.deepcopy(report['identity_after'])
    moved.setdefault('address_changes', []).append({'previous_address': old, 'address': new,
        'serial_number': plan.serial_number, 'approval_digest': plan.digest,
        'simulated': simulated, 'serial_write_verified': not simulated,
        'verified_at': report['identity_after'].get('finished'), 'historical_reading_address': old})
    encode_project(result)
    return result, mapping


def readdress_identity_device(project, report, *, simulated=False):
    """Pure transformation for an identity device (coupler), accepting only a verified result of the intended mode."""
    from knxplain.commissioning.coupler import CouplerAddressPlan, check_coupler_identity, _check_target, _coupler_row
    try:
        plan = CouplerAddressPlan.from_report(report['plan'])
    except (KeyError, TypeError) as error:
        raise ValueError(_incomplete_proof()) from error
    if (report.get('status') != 'verified' or report.get('verified') is not True or report.get('plan_kind') != 'coupler'
            or report.get('simulated') is not simulated or report.get('approval_digest') != plan.digest
            or report.get('write_attempted') is not True):
        raise ValueError(_unconfirmed_change())
    check_coupler_identity(report['identity_after'], plan, plan.target_address)
    row = _coupler_row(project, plan.device_id)
    if row.get('knx_serial_number') != plan.serial_number or row['individual_address'] != plan.current_address:
        raise ValueError(_identity_changed())
    _check_target(project, plan.device_id, row, plan.serial_number, plan.target_address)
    result = copy.deepcopy(project)
    moved = result['devices'][plan.device_id]
    moved['individual_address'] = plan.target_address
    moved.setdefault('previous_knx_identities', []).append(copy.deepcopy(moved['knx_identity']))
    moved['knx_identity'] = copy.deepcopy(report['identity_after'])
    if plan.tunnel_targets and moved.get('tunnel_addresses'):
        renamed = dict(plan.tunnel_targets)
        moved['tunnel_addresses'] = [renamed.get(a, a) for a in moved['tunnel_addresses']]
    moved.setdefault('address_changes', []).append({'previous_address': plan.current_address,
        'address': plan.target_address, 'serial_number': plan.serial_number, 'approval_digest': plan.digest,
        'plan_kind': plan.plan_kind, 'simulated': simulated, 'serial_write_verified': not simulated,
        'verified_at': report['identity_after'].get('finished'), 'historical_reading_address': plan.current_address})
    encode_project(result)
    return result, {}


def plan_from_report(report):
    """The plan of a journal report, of either kind."""
    from knxplain.commissioning.coupler import CouplerAddressPlan
    from knxplain.commissioning.new_devices import NewDevicePlan
    if report.get('plan_kind') == 'coupler':
        return CouplerAddressPlan.from_report(report['plan'])
    if report.get('plan_kind') == 'new_device':
        return NewDevicePlan(**report['plan'])
    return AddressPlan(**report['plan'])


def readdress_any(project, report, *, simulated=False):
    reader = readdress_identity_device if report.get('plan_kind') == 'coupler' else readdress_project
    return reader(project, report, simulated=simulated)


def remap_link_plans(plans, mapping):
    result = copy.deepcopy(plans)
    for entry in result:
        for key in ['sender', 'receiver']:
            entry[key] = mapping.get(entry[key], entry[key])
        for change in entry['changes']:
            if 'object_id' in change:
                change['object_id'] = mapping.get(change['object_id'], change['object_id'])
    return result


def pending_configuration(entries, device_id, previous_address):
    from knxplain.devices.keys import require_device_id
    require_device_id(device_id)
    result = copy.deepcopy(entries)
    if device_id in result:
        result[device_id].update(readdress_pending=True, previous_address=previous_address)
    return result
