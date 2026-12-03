"""Forwarding and filter state of a router or coupler, read-only (K17). Raw bytes only: the Lc_12 bit meaning is not
verified."""

from xml.etree import ElementTree as E

from xknx.exceptions import ManagementConnectionError

from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout
from knxplain.devices.masks.filter_table import read_filter
from knxplain.devices.masks.resources import ResourceAccess
from knxplain.i18n import t, t_plural

FORWARDING_RESOURCES = ('MainLcConfig', 'SubLcConfig', 'MainLcGrpConfig', 'SubLcGrpConfig', 'CouplServControl')
READ_PROBLEMS = (UnsupportedLayout, DeviceNotLoaded, ManagementConnectionError, TimeoutError, ValueError)
# Status values are data: they go into the state, its digest and the comparison in commissioning/coupler.py
READ = 'gelesen'  # i18n-ok: status value of the state data
UNREADABLE = 'nicht lesbar'  # i18n-ok: status value of the state data
UNDECLARED = 'nicht deklariert'  # i18n-ok: status value of the state data
MODE_FILTER = 'filtern'  # i18n-ok: mode value of the decoded data
MODE_FORWARD = 'weiterleiten'  # i18n-ok: mode value of the decoded data
MODE_BLOCK = 'sperren'  # i18n-ok: mode value of the decoded data


def _unclear() -> str:
    return t("effect unclear")


def _status_label(status) -> str:
    labels = {READ: t("read"), UNREADABLE: t("not readable"), UNDECLARED: t("not declared")}
    return labels.get(status, str(status))


def _mode_label(mode) -> str:
    return {MODE_FILTER: t("filter"), MODE_FORWARD: t("forward all"), MODE_BLOCK: t("block")}[mode]


async def _read_resource(resources, name):
    try:
        data = await resources.read(name)
    except READ_PROBLEMS as error:
        return {'raw_hex': None, 'decoded': None, 'status': UNREADABLE, 'problem': str(error)}
    return {'raw_hex': data.hex(), 'decoded': None, 'status': READ}


async def _read_filter_state(access, profile):
    try:
        found = await read_filter(access, profile)
    except READ_PROBLEMS as error:
        return {'status': UNREADABLE, 'problem': str(error)}
    return {'status': READ, 'raw_hex': found['raw'], 'size': found['size'], 'use': found['use'],
            'count': len(found['group_addresses']), 'group_addresses': found['group_addresses']}


async def read_router_state(access, profile) -> dict:
    """Per declared resource raw bytes and status; the filter table via `read_filter`. Never writes."""
    declared = {E.fromstring(raw).get('Name') for raw in profile.resources}
    resources = ResourceAccess(access, profile)
    state = {}
    for name in FORWARDING_RESOURCES:
        state[name] = (await _read_resource(resources, name) if name in declared
                       else {'raw_hex': None, 'decoded': None, 'status': UNDECLARED})
    filter_state = (await _read_filter_state(access, profile) if 'GroupFilterTable' in declared
                    else {'status': UNDECLARED})
    return {'resources': state, 'filter_table': filter_state, 'read_only': True}


def _tunnel_effect() -> str:
    return t("Effect on tunnel (Home Assistant): to be checked, the follow-up check observes it.")


def _mode_line(mode, filter_state):
    if mode not in (MODE_FILTER, MODE_FORWARD, MODE_BLOCK):
        return t("Group telegrams main line: {unclear}.", unclear=_unclear())
    line = t("Group telegrams main line: {mode}", mode=_mode_label(mode))
    if mode == MODE_BLOCK:
        return t("{line}. Routing participants receive no TP group telegrams.", line=line)
    if mode == MODE_FORWARD:
        return t("{line}; the filter table has no effect.", line=line)
    if filter_state.get('status') != READ:
        return t(
            "{line}; filter table {status}. {unclear}.",
            line=line,
            status=_status_label(filter_state.get('status')),
            unclear=_unclear(),
        )
    if filter_state['count'] == 0:
        return t(
            "{line}; filter table empty. Routing participants probably do not receive TP group telegrams. {tunnel}",
            line=line,
            tunnel=_tunnel_effect(),
        )
    return t_plural(
        "{line}; filter table with {count} group address. {tunnel}",
        "{line}; filter table with {count} group addresses. {tunnel}",
        filter_state['count'],
        line=line,
        tunnel=_tunnel_effect(),
    )


def forwarding_effect(state) -> list[str]:
    """What the state means for forwarding. Unknown or undecoded values give "effect unclear", never a guess."""
    group = state['resources'].get('MainLcGrpConfig', {})
    decoded = group.get('decoded')
    if group.get('status') != READ or not isinstance(decoded, dict):
        reason = group.get('status', UNDECLARED)
        if reason == READ:
            return [t("Group telegrams main line: {unclear} (configuration {reason}; bit decoding not proven).",
                      unclear=_unclear(), reason=_status_label(reason))]
        return [
            t(
                "Group telegrams main line: {unclear} (configuration {reason}).",
                unclear=_unclear(),
                reason=_status_label(reason),
            )
        ]
    return [_mode_line(decoded.get('mode'), state['filter_table'])]
