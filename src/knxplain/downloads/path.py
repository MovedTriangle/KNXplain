"""Read-only local/candidate-router capacity evidence, never route certification."""
from __future__ import annotations

import asyncio

from xknx.cemi import CEMIFrame, CEMIMessageCode, CEMIMPropInfo, CEMIMPropReadRequest, CEMIMPropReadResponse
from xknx.exceptions import CouldNotParseAddress
from xknx.profile.const import ResourceObjectType
from xknx.telegram import IndividualAddress

from knxplain.i18n import t
from knxplain.transport.apdu import APDUError, check


def normal_capacity(raw):
    check(isinstance(raw, bytes) and len(raw) == 2, 'Capacity needs two bytes')
    value = int.from_bytes(raw, 'big')
    if not 15 <= value <= 254:
        return {'status': 'unsupported_value', 'value': value}
    return {'status': 'present', 'value': value}


class LocalPropertyProblem(APDUError):
    """Explicit cEMI problem response, without an exclusive absence inference."""


class LocalCapacityReader:
    """Only the five bounded reads required by this local diagnostic.

    Requests are cEMI M_PropRead, independent of the tunnel's client IA.
    Returned frames are checked even when a connection's matcher was bypassed.
    """

    def __init__(self, connection, timeout):
        self.connection, self.timeout, self.audit = connection, timeout, []

    async def read(self, object_type, pid):
        widths = {(0, 57): 1, (0, 58): 1, (0, 56): 2, (8, 68): 2, (8, 69): 2}
        check((object_type, pid) in widths, 'Local read outside capacity allowlist')
        info = CEMIMPropInfo(object_type=ResourceObjectType(object_type), object_instance=1,
                            property_id=pid, number_of_elements=1, start_index=1)
        request = CEMIFrame(code=CEMIMessageCode.M_PROP_READ_REQ,
                            data=CEMIMPropReadRequest(property_info=info))
        record = {'object_type': object_type, 'object_instance': 1, 'property_id': pid,
                  'start_index': 1, 'count': 1, 'request_hex': request.to_knx().hex()}
        self.audit.append(record)
        try:
            def matches(frame):
                if frame.code != CEMIMessageCode.M_PROP_READ_CON or type(frame.data) is not CEMIMPropReadResponse:
                    return False
                other = frame.data.property_info
                return (other.object_type, other.object_instance, other.property_id) == (info.object_type, 1, pid)
            reply = await asyncio.wait_for(self.connection.request(request, matches=matches), self.timeout)
            check(matches(reply), 'Local response type/object/property mismatch')
            record['response_hex'] = reply.to_knx().hex()
            other = reply.data.property_info
            check(other.start_index == 1, 'Local response start mismatch')
            if other.number_of_elements == 0:
                check(len(reply.data.data) == 1, 'Malformed local problem response')
                record['problem_code'] = int(reply.data.error_code)
                raise LocalPropertyProblem(t("Local property problem code {code}", code=record['problem_code']))
            check(other.number_of_elements == 1, 'Local response count mismatch')
            check(isinstance(reply.data.data, bytes) and len(reply.data.data) == widths[object_type, pid],
                  'Local response data width mismatch')
            return reply.data.data
        except (Exception, asyncio.CancelledError) as error:
            record['error'] = type(error).__name__ + ': ' + str(error)
            raise


async def inspect_local(reader, result=None):
    """CFG §2.6.2.1: Device/1/PID56 via local cEMI, never remote PID69."""
    subnet, device = await reader.read(0, 57), await reader.read(0, 58)
    address = IndividualAddress(int.from_bytes(subnet + device, 'big'))
    check(address.raw != 0, 'Unspecified gateway individual address')
    result = {} if result is None else result
    result.update(status='pending', address=str(address), router_address=str(address),
                  identity_source='local_device_pid57_pid58', audit=reader.audit)
    result['device_capacity'] = normal_capacity(await reader.read(0, 56))
    result['status'] = result['device_capacity']['status']
    if result['status'] != 'present': return result
    # These two roles remain distinct. A negative never becomes Absent/default.
    for pid, key in ((68, 'bus_access'), (69, 'own_management')):
        try:
            result[key] = normal_capacity(await reader.read(8, pid))
        except LocalPropertyProblem as error:
            result[key] = {'status': 'property_problem', 'detail': str(error)}
        # Timeout/disconnect/malformed responses are terminal for this channel.
    return result


def coupler_candidates(local, target):
    """Address-derived candidates only; addresses do not prove the active route."""
    a, l, _ = map(int, str(IndividualAddress(local)).split('.'))
    b, m, _ = map(int, str(IndividualAddress(target)).split('.'))
    if (a, l) == (b, m): return []
    candidates = []
    if l: candidates.append(f'{a}.{l}.0')
    if a != b:
        candidates += [f'{a}.0.0', f'{b}.0.0']
    if m: candidates.append(f'{b}.{m}.0')
    # The candidates never repeat: (a, l) == (b, m) returned above, and l, m are not 0 where they are used.
    return [address for address in candidates if address not in {local, target, '0.0.0'}]


async def inspect_router(reader):
    """Resolve one unique Router Object and its PID58. No absence fallback."""
    raw = await reader.call('Descriptor')
    check(len(raw) == 2, 'Invalid router descriptor')
    mask = int.from_bytes(raw, 'big')
    result = {'status': 'pending', 'mask': f'0x{mask:04X}', 'trace': reader.report['trace']}
    if mask in {0x0910, 0x0911}:
        result.update(status='standard_only', value=15, source='CFG_2.6.2.3_DD0')
        return result
    desc = await reader.describe(0, 71)
    check(desc.pdt == 4 and 0 < desc.max_count <= 256, 'Unsupported router IO list')
    count = int.from_bytes(await reader.prop(0, 71, start=0), 'big')
    check(0 < count <= desc.max_count, 'Invalid router IO list count')
    data = await reader.prop(0, 71, count=count)
    objects = [i for i in range(count) if int.from_bytes(data[i*2:i*2+2], 'big') == 6]
    if len(objects) != 1:
        result.update(status='router_object_unresolved', object_indices=objects)
        return result
    obj = objects[0]
    desc = await reader.describe(obj, 1)
    check(desc.pdt == 4 and desc.max_count == 1, 'Invalid router object type description')
    await reader.prop(obj, 1, expected=b'\x00\x06')
    desc = await reader.describe(obj, 58)
    check(desc.pdt == 4 and desc.max_count == 1, 'Invalid forwarding capacity description')
    result.update(normal_capacity(await reader.prop(obj, 58)))
    result.update(object_index=obj, property_id=58, role='forwarding_on_controlled_network',
                  direction_verified=False)
    return result


def _text(value):
    return value if isinstance(value, str) else None


def address_conflict(local):
    """The KNXnet/IP description names another router address than local device management reported."""
    description = local.get('knxnetip_description') if isinstance(local, dict) else None
    described = _text(description.get('individual_address')) if isinstance(description, dict) else None
    router = _text(local.get('router_address')) if isinstance(local, dict) else None
    return described is not None and router is not None and described != router


def gateway_lines_clear(local, target):
    """Decision K12: tunnel address (sender of the frames) and router address both leave no coupler candidate.

    The description must also name the router address that local device management read. A missing
    value never opens the path, and the binding of a description alone proves nothing.
    """
    if not isinstance(local, dict):
        return False
    description = local.get('knxnetip_description')
    router, tunnel = _text(local.get('router_address')), _text(local.get('tunnel_address'))
    described = _text(description.get('individual_address')) if isinstance(description, dict) else None
    if router is None or tunnel is None or described != router:
        return False
    try:
        return coupler_candidates(router, target) == [] and coupler_candidates(tunnel, target) == []
    except (ValueError, CouldNotParseAddress):
        return False


def _same_line_observed(path, local_address, target):
    """Target on the gateway's own line, both capacities read within one unbroken session.

    Without coupler candidates no router can sit between gateway and target, so the minimum of the
    local and target capacities is the whole path. Over couplers the direction stays unproven.
    Both the router address and the tunnel address must lie on the target's line (decision K12).
    """
    local = path.get('local_interface')
    if path.get('session_consistent') is not True or not isinstance(local, dict) or local_address is None:
        return False
    required = [local.get('device_capacity'), local.get('bus_access'), path.get('target')]
    if local.get('status') != 'present' or any(not isinstance(item, dict) or item.get('status') != 'present'
                                               for item in required):
        return False
    if local.get('router_address') != local_address:
        return False
    return gateway_lines_clear(local, target)


def summarize_path(path, *, local_address, target):
    """The minimum of observations certifies the path only on the gateway's own line (decision E5)."""
    values = []
    observed_target = path.get('target')
    if isinstance(observed_target, dict) and observed_target.get('status') == 'present':
        values.append(observed_target['value'])
    local = path.get('local_interface')
    if isinstance(local, dict) and local.get('status') == 'present':
        for key in ('device_capacity', 'bus_access'):
            observation = local.get(key, {})
            if observation.get('status') == 'present': values.append(observation['value'])
        # own_management/PID69 is deliberately irrelevant to a remote download.
    for peer in path.get('candidate_observations', []):
        if peer.get('status') in {'present', 'standard_only'}: values.append(peer['value'])
    if path.get('session_consistent') is False: values.clear()
    minimum = min(values) if values else None
    verified = minimum is not None and _same_line_observed(path, local_address, target)
    path['address_conflict'] = address_conflict(local)
    path.update(status='direct_line' if verified else 'unresolved', route_verified=verified,
                usable_download_budget=minimum if verified else None, target_address=target,
                observed_minimum=minimum,
                units='KNX management APDU length; not raw two-octet APCI codec size')
