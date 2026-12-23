"""Read-only candidate diagnostics over the existing XKNX management connection.

No download authority: hardware identity and transport/path evidence remain open.
Reads the same eight-byte PID27 metadata as the execution contract.
"""
from __future__ import annotations

import asyncio
import copy
import math
import sys
import zipfile
from datetime import datetime, timezone
from contextlib import asynccontextmanager

from xknx.exceptions import (
    CommunicationError,
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.management.procedures.device import FREE_ACCESS_KEY
from xknx.telegram import IndividualAddress, apci

from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.downloads.adapter.read_only import ReadOnlyManagementAdapter
from knxplain.downloads.candidate import archive_input
from knxplain.downloads.engine import DownloadWorkflow, SimulationError
from knxplain.downloads.runtime import CapacityProbeStatus
from knxplain.transport.apdu import (APDUCapacity, APDUError, PropertyAccessError, PropertyDescriptionProblem,
                                      PropertyReadRefused, check)
from knxplain.downloads.path import (
    LocalCapacityReader,
    LocalPropertyProblem,
    inspect_local,
    inspect_router,
    coupler_candidates,
    summarize_path,
)
from knxplain.downloads.system_b import prepare_mcb_plan
from knxplain.i18n import t


class PreflightMismatch(APDUError):
    """An identity or state observation conflicts with the candidate."""


def error_status(error):
    if isinstance(error, (TimeoutError, ManagementConnectionTimeout)): return 'timeout'
    if isinstance(error, PropertyDescriptionProblem): return 'description_problem'
    if isinstance(error, LocalPropertyProblem): return 'property_problem'
    if isinstance(error, PropertyReadRefused): return 'read_refused'
    if isinstance(error, PropertyAccessError): return 'access_denied'
    if isinstance(error, (PreflightMismatch, SimulationError)): return 'mismatch'
    if isinstance(error, (ConnectionError, ManagementConnectionRefused)): return 'disconnected'
    if isinstance(error, ManagementConnectionError): return 'management_error'
    if isinstance(error, CommunicationError): return 'communication_error'
    if isinstance(error, (APDUError, ValueError, TypeError, AttributeError)): return 'protocol_error'
    return 'error'


class DownloadPreflight(DownloadWorkflow):
    """Shares validated calls, discovery and reads; never executes the load plan."""

    def __init__(self, image, adapter, contract, request_timeout):
        prepared = copy.deepcopy(image)
        prepared['bound_load_plan'], _ = prepare_mcb_plan(prepared['bound_load_plan'], contract)
        super().__init__(prepared, adapter, request_timeout, contract=contract,
                         capacity=APDUCapacity())
        # The session level is unknown to a read-only client. Reads are sent and the device answers.
        self.session_level = None
        self.observe_second_program = True
        self.report.update(format='knxplain-download-preflight', version=1,
            read_only=True, complete=False, identity_matches=False, status='pending',
            session_access_level={'source': 'not_determined', 'level': None,
                                  'note': 'The session level is unknown, the device decides on reads.'},
            rights=[], errors=[], source_metadata_only=True,
            path_capacity={'status': 'unresolved', 'local_interface': 'unqueried',
                           'couplers': 'not_enumerated', 'target': None},
            limitations=['XKNX decoded/reserialized APCI, not raw transport evidence',
                         'No hardware-match or full path capacity proof',
                         'Read diagnostics do not authorize download or establish atomicity'])

    async def authorize_free(self):
        """Ask which level the public free key FFFFFFFFh grants, which is the level an unauthorized session has.

        Sent once, with no other key. The level lasts for this connection only. If the device does not
        answer, the level stays unknown and the device decides on reads.
        """
        try:
            level = (await self.call('Authorize'))[0]
        except TimeoutError as error:
            self.report['session_access_level'].update(note='A_Authorize was not answered: ' + str(error))
            return
        check(0 <= level <= 15, 'Invalid access level in A_Authorize response')
        self.session_level = level
        self.report['session_access_level'] = {'source': 'a_authorize_free_key', 'level': level,
                                               'key': f'{FREE_ACCESS_KEY:08X}'}

    async def check_identity(self):
        expected = self.image['source_snapshot']
        mask = await self.call('Descriptor')
        if mask != bytes.fromhex(expected['mask'][2:]):
            raise PreflightMismatch(t("The device mask differs from the candidate."))
        program = expected['program']
        raw = (program['manufacturer'].to_bytes(2, 'big') +
               program['number'].to_bytes(2, 'big') + bytes([program['version']]))
        # Object reference 4 is proven by this candidate's profile contract.
        actual = await self.prop(self.objects[4], 13)
        if actual != raw: raise PreflightMismatch(t("The application identity differs from the candidate."))

    def check_rights(self):
        seen = set()
        for op in self.image['bound_load_plan']['operations']:
            if 'load_event' in op:
                ref, pid, start, count = int(op['attributes']['LsmIdx']), 5, 1, 1
            elif op['operation'] == 'LdCtrlWriteProp':
                r = op['property_request']
                ref, pid, start, count = (r[k] for k in ('object_index', 'property_id', 'start_index', 'count'))
            else: continue
            obj = self.objects[ref]
            key = obj, pid, start, count
            if key in seen: continue
            seen.add(key)
            desc = self.descriptions[obj, pid]
            known = self.session_level is not None
            level = self.session_level if known else 15
            record = dict(object_index=obj, property_id=pid, start_index=start, count=count, level=level,
                          authorization='free_key_level_from_a_authorize' if known else 'assumed_worst_case_level_15',
                          status='permitted')
            if op['operation'] == 'LdCtrlWriteProp':
                size = len(bytes.fromhex(op.get('prepared_data_hex', op.get('inline_data_hex'))))
                record.update(candidate_bytes=size, described_bytes=desc.width * count,
                              format_matches=size == desc.width * count)
            try:
                desc.authorize(start, count, write=True, level=level)
            except PropertyAccessError as error:
                record.update(status='access_denied', detail=str(error))
            except APDUError as error:
                record.update(status='not_writable', detail=str(error))
            self.report['rights'].append(record)

    async def inspect(self):
        mask = await self.call('Descriptor')
        if mask != bytes.fromhex(self.image['source_snapshot']['mask'][2:]):
            raise PreflightMismatch(t("The device mask differs from the candidate."))
        await self.authorize_free()
        # Shared discovery checks all types, datatypes, read ranges and Loaded
        # states. Prospective write rights are reported without a write request.
        await self.discover(authorize_writes=False)
        await self.check_identity()
        self.report['identity_observed_before'] = True
        desc = await self.describe(0, 14)
        if desc.pdt not in {17, 51} or desc.max_count != 1:
            raise APDUError('Invalid Device Control description')  # i18n-ok: technical
        control = await self.prop(0, 14)
        if control[0] & 4:
            raise PreflightMismatch(t("Verify mode is unexpectedly active on a fresh connection."))
        self.check_rights()
        try:
            probe = await self.probe_target_capacity()
        except ManagementConnectionError as error:
            self.report['path_capacity']['target'] = {'status': 'management_error', 'detail': str(error)}
            self.report['status'] = 'management_error'
            return
        self.report['path_capacity']['target'] = vars(probe)
        # No budget is derived from the target alone, including probe failures.
        if probe.status != CapacityProbeStatus.PRESENT:
            self.report['status'] = probe.status.value
            return
        initial = dict(self.descriptions)
        await self.discover(authorize_writes=False)
        await self.check_identity()
        await self.describe(0, 14)
        if any(self.descriptions.get(key) != value for key, value in initial.items()):
            raise PreflightMismatch(t("The property metadata changed during the preflight."))
        if await self.prop(0, 14) != control:
            raise PreflightMismatch(t("Device Control changed during the preflight."))
        self.report['identity_matches'] = True
        self.report['complete'] = True
        self.report['status'] = 'observed_with_blockers'

    async def run(self):
        raise PropertyAccessError('Read-only preflight cannot execute the download workflow')  # i18n-ok: technical


@asynccontextmanager
async def bounded_context(context, timeout):
    connection = await asyncio.wait_for(context.__aenter__(), timeout)
    try:
        yield connection
    finally:
        await asyncio.wait_for(context.__aexit__(*sys.exc_info()), timeout)


def require_restore_candidate(image, contract):
    """The read-only preflight inspects an unchanged System B restore candidate. Which device it is, the archive
    says."""
    from knxplain.configuration.image import IMAGE_VERSION
    if contract is None or image['version'] != IMAGE_VERSION:
        raise ValueError(t("Only a System B restore candidate with a contract is supported."))
    if image['parameters'] or image['changes']:
        raise ValueError(t("Only an unchanged restore candidate is supported."))


async def observe_gateway_addresses(local, tunnel_address, description_reader, timeout):
    """Tunnel address of the session and KNXnet/IP description of the gateway, both only read (decision K12).

    A failure is recorded as a missing value. It never fails the preflight, but it keeps `direct_line` closed.
    """
    try:
        local['tunnel_address'] = tunnel_address() if tunnel_address is not None else None
    except Exception as error:
        local['tunnel_address'] = None
        local['tunnel_address_problem'] = str(error)
    if description_reader is None:
        local['knxnetip_description'] = {'status': 'not_requested'}
        return
    try:
        local['knxnetip_description'] = await description_reader(timeout)
    except Exception as error:
        local['knxnetip_description'] = {'status': error_status(error), 'detail': str(error)}


async def inspect_archive(raw, management, *, bus_lock, address=None, timeout=120, request_timeout=3,
                          local_management_factory=None, gateway_endpoint=None, connection_epoch=None,
                          tunnel_address=None, description_reader=None):
    """Verify a candidate offline, then observe under the caller's shared bus lock.

    No real-device calls are made by importing this module. The caller supplies
    its existing management and lock; no new tunnel/server is started. Errors
    retain partial evidence. Cancellation propagates after context cleanup.
    `tunnel_address()` returns the sender address of the session's frames and `await description_reader(timeout)`
    the KNXnet/IP description of the gateway. Without both, `direct_line` stays closed (decision K12).
    """
    image, contract = _inspection_input(raw, bus_lock, address, timeout, request_timeout, local_management_factory,
                                        gateway_endpoint, connection_epoch, tunnel_address, description_reader)
    # Construct report before connection; construction itself sends nothing.
    engine = DownloadPreflight(image, None, contract, request_timeout)
    report = engine.report
    local_path = local_management_factory is not None
    try:
        async with asyncio.timeout(timeout):
            async with bus_lock:
                guard = _EpochGuard(report, connection_epoch if local_path else None)
                guard.check()
                local = None
                if local_path:
                    local = await _observe_local(report, guard, local_management_factory, gateway_endpoint,
                                                 tunnel_address, description_reader, request_timeout)
                async with bounded_context(
                    management.connection(IndividualAddress(image['address'])), request_timeout
                ) as connection:
                    engine.adapter = ReadOnlyManagementAdapter(connection, image['address'])
                    try:
                        await engine.inspect()
                    finally:
                        report['read_audit'] = engine.adapter.connection.audit
                guard.check()
                if local_path and report['complete'] and local['status'] == 'present':
                    await _observe_couplers(report, guard, management, image, contract, local, request_timeout)
                if local_path and local['status'] != 'present' and report['complete']:
                    report.update(complete=False, status='path_observation_incomplete')
                if local_path:
                    guard.check()
                    report['path_capacity']['session_consistent'] = True
    except asyncio.CancelledError:
        report.update(complete=False, status='cancelled')
        raise
    except Exception as error:
        report.update(complete=False, status=error_status(error))
        report['errors'].append({'status': error_status(error), 'type': type(error).__name__, 'message': str(error)})
    return _finish_inspection(report, image)


def _inspection_input(raw, bus_lock, address, timeout, request_timeout, local_management_factory, gateway_endpoint,
                      connection_epoch, tunnel_address, description_reader):
    """(image, contract) of a valid restore candidate for this target; every argument checked before any lock."""
    for reader in (tunnel_address, description_reader):
        if reader is not None and not callable(reader):
            raise ValueError(t("The readers of the tunnel address and of the description must be callable."))
    for value in (timeout, request_timeout):
        if type(value) not in {int, float} or not math.isfinite(value) or value <= 0:
            raise ValueError(t("The timeout of the preflight is invalid."))
    if not isinstance(bus_lock, asyncio.Lock): raise TypeError('Shared bus lock required')  # i18n-ok: technical
    try:
        image, contract = archive_input(raw)
    except zipfile.BadZipFile as error:
        raise ValueError(t("The candidate archive is invalid.")) from error
    require_restore_candidate(image, contract)
    if address is not None and address != image['address']:
        raise ValueError(t("The target of the preflight differs from the address of the candidate."))
    if local_management_factory is not None:
        if (not callable(local_management_factory) or not callable(connection_epoch) or
            not isinstance(gateway_endpoint, dict) or not gateway_endpoint.get('host') or
            type(gateway_endpoint.get('port')) is not int or not 0 < gateway_endpoint['port'] <= 65535):
            raise ValueError(t("The local capacity needs the active gateway endpoint and the connection epoch."))
    return image, contract


class _EpochGuard:
    """The gateway connection epoch at the start of the observation; any change invalidates the whole session."""

    def __init__(self, report, connection_epoch):
        self.report, self.connection_epoch = report, connection_epoch
        self.epoch = connection_epoch() if connection_epoch is not None else None

    def check(self):
        if self.connection_epoch is not None and (self.epoch is None or self.connection_epoch() != self.epoch):
            self.report['identity_matches'] = False
            self.report['path_capacity']['session_consistent'] = False
            observed_local = self.report['path_capacity']['local_interface']
            if isinstance(observed_local, dict): observed_local['session_valid'] = False
            raise PreflightMismatch(t("The connection epoch of the gateway changed or is unknown."))


async def _observe_local(report, guard, local_management_factory, gateway_endpoint, tunnel_address, description_reader,
                         request_timeout) -> dict:
    """Capacity and addresses of the local interface of the active gateway; a read error is recorded, not raised."""
    local = {'status': 'pending', 'endpoint': dict(gateway_endpoint), 'connection_epoch': str(guard.epoch)}
    report['path_capacity']['local_interface'] = local
    try:
        async with bounded_context(local_management_factory(), request_timeout) as connection:
            reader = LocalCapacityReader(connection, request_timeout)
            local['audit'] = reader.audit
            await inspect_local(reader, local)
    except Exception as error:
        local.update(status=error_status(error), detail=str(error))
    guard.check()
    await observe_gateway_addresses(local, tunnel_address, description_reader, request_timeout)
    guard.check()
    local['session_valid'] = True
    return local


async def _observe_couplers(report, guard, management, image, contract, local, request_timeout) -> None:
    """Read the coupler candidates between gateway and target; any incomplete candidate ends the path observation."""
    path = report['path_capacity']
    candidates = coupler_candidates(local['address'], image['address'])
    path.update(couplers='address_candidates_only', candidates=candidates, candidate_observations=[])
    for peer in candidates:
        guard.check()
        observation = {'address': peer, 'route_membership': 'unverified'}
        path['candidate_observations'].append(observation)
        try:
            async with bounded_context(management.connection(IndividualAddress(peer)), request_timeout) as connection:
                reader = DownloadWorkflow(image, ReadOnlyManagementAdapter(connection, peer), request_timeout,
                                          contract=contract)
                observation['trace'] = reader.report['trace']
                observation.update(await inspect_router(reader))
        except Exception as error:
            observation.update(status=error_status(error), detail=str(error))
        if observation['status'] not in {'present', 'standard_only'}:
            report.update(complete=False, status='path_observation_incomplete')
            break
    guard.check()


def _finish_inspection(report, image) -> dict:
    """Request counts and the path summary; only a complete, matching preflight names the gateway address."""
    report['request_count'] = len(report['trace'])
    path = report['path_capacity']
    local = path['local_interface']
    # An incomplete or mismatching preflight never proves a route, so it gets no gateway address.
    proven_local = (
        local.get('address') if isinstance(local, dict) and report['complete'] and report['identity_matches'] else None
    )
    summarize_path(path, local_address=proven_local, target=image['address'])
    path['finished'] = datetime.now(timezone.utc).isoformat()  # the release gate only trusts a fresh observation
    path['local_request_count'] = len(local.get('audit', [])) if isinstance(local, dict) else 0
    path['router_request_count'] = sum(len(peer.get('trace', [])) for peer in path.get('candidate_observations', []))
    report['total_read_requests'] = report['request_count'] + path['local_request_count'] + path['router_request_count']
    return report
