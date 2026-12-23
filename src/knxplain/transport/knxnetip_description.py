"""Read-only KNXnet/IP description of a gateway (DESCRIPTION_REQUEST, Core v2 extended search), with secure
detection."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from xknx.telegram import IndividualAddress

from knxplain.devices.identity import serial_hex
from knxplain.i18n import t

DEFAULT_PORT = 3671


def secure_text() -> str:
    return t("The gateway requires KNX IP Secure. This procedure does not support Secure.")


def secure_notice_text() -> str:
    return t(
        "The gateway supports KNX IP Secure, but according to its description it does not require it. The procedure "
        "connects without security and aborts if the connection requires Secure."
    )


class DescriptionError(RuntimeError):
    pass


async def request_description(host, port=DEFAULT_PORT):
    """Like xknx.io.request_description, but the supported service families stay available as `service_families`."""
    from xknx.exceptions import CommunicationError, RequestResponseError, XKNXException
    from xknx.io import util
    from xknx.io.gateway_scanner import GatewayDescriptor
    from xknx.io.self_description import DescriptionQuery, SearchExtendedQuery
    from xknx.io.transport import UDPTransport
    from xknx.knxip import HPAI
    from xknx.knxip.dib import DIBSuppSVCFamilies

    local_ip, route_back = util.find_local_ip(host), False
    if local_ip is None:
        local_ip, route_back = await util.get_default_local_ip(host), True
    if local_ip is None:
        raise CommunicationError(t("No network interface found for {host}:{port}.", host=host, port=port))
    transport = UDPTransport(local_addr=(local_ip, 0), remote_addr=(host, port), multicast=False)
    await transport.connect()
    try:
        hpai = HPAI() if route_back else HPAI(*transport.getsockname())
        descriptor = GatewayDescriptor(ip_addr=host, port=port, local_ip=transport.getsockname()[0])
        families = {}
        for query in (DescriptionQuery, SearchExtendedQuery):
            if query is SearchExtendedQuery and descriptor.core_version < 2:
                break
            try:
                dibs = (await query(transport=transport, local_hpai=hpai).request()).dibs
            except RequestResponseError as err:
                raise XKNXException(str(err)) from err
            descriptor.parse_dibs(dibs)
            for dib in dibs:
                if isinstance(dib, DIBSuppSVCFamilies):
                    families = {f.name.name.lower(): f.version for f in dib.families}
        descriptor.service_families = families
        return descriptor
    finally:
        transport.stop()


async def read_gateway_description(host, port=DEFAULT_PORT, *, timeout, request=request_description):
    try:
        raw = await asyncio.wait_for(request(host, port), timeout)
    except TimeoutError:
        raise DescriptionError(
            t("Timeout: {host}:{port} did not deliver the KNXnet/IP description.", host=host, port=port)
        ) from None
    except DescriptionError:
        raise
    except Exception as error:
        raise DescriptionError(
            t(
                "No KNXnet/IP description is available from the gateway {host}:{port}: {error}",
                host=host,
                port=port,
                error=error,
            )
        ) from error
    return _normalise(raw, f'{host}:{port}')


def _normalise(raw, endpoint):
    try:
        serial = serial_hex(bytes.fromhex(str(raw.serial_number).replace(':', '')))
    except ValueError:
        raise DescriptionError(t("The gateway reports no valid serial number in the KNXnet/IP description.")) from None
    families = getattr(raw, 'service_families', None)
    return {
        'endpoint': endpoint, 'individual_address': str(raw.individual_address), 'serial_number': serial,
        'mac_address': raw.mac_address, 'name': raw.name, 'core_version': raw.core_version,
        'services': {'device_management': None if families is None else 'device_management' in families,
                     'tunnelling': bool(raw.supports_tunnelling), 'tunnelling_tcp': bool(raw.supports_tunnelling_tcp),
                     'routing': bool(raw.supports_routing)},
        'secure': {'supports': bool(raw.supports_secure), 'tunnelling_required': raw.tunnelling_requires_secure,
                   'routing_required': raw.routing_requires_secure},
        'tunnelling_slots': _slots(raw.tunnelling_slots),
        'observed_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'read_only': True}


def _slots(slots):
    if not slots:
        return None
    return [{'address': str(address), 'usable': bool(status.usable), 'free': bool(status.free)}
            for address, status in sorted(slots.items(), key=lambda item: IndividualAddress(item[0]).raw)]


def description_problem(description, *, address=None, serial=None):
    if address is not None and description['individual_address'] != address:
        return t(
            "The description reports the address {reported}, but {expected} is expected.",
            reported=description['individual_address'],
            expected=address,
        )
    if serial is not None and description['serial_number'] != serial:
        return t(
            "The description reports the serial number {reported}, but {expected} is expected.",
            reported=description['serial_number'],
            expected=serial,
        )
    return None


def secure_problem(description):
    """K13 (decision of 24 November 2026): like secure-capable devices, only a set requirement flag refuses. Support
    alone, or an unknown flag, is decided by the plain connection, which fails if the gateway requires secure."""
    secure = description['secure']
    return secure_text() if secure['tunnelling_required'] is True or secure['routing_required'] is True else None


def secure_notice(description):
    """The note for a gateway that supports secure without requiring it, else None."""
    return secure_notice_text() if description['secure']['supports'] and secure_problem(description) is None else None
