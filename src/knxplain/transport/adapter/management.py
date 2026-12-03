"""Gated real-adapter boundary with a lazy KNXnet/IP UDP channel.

The current profile has unresolved Hardware release gates. Every exchange checks these before
delegating, so even Connect/Disconnect cannot invoke the supplied channel factory.
The sender is loopback-tested; hardware use remains denied by the real gate.
"""
from knxplain.simulation.adapter.management import ConnectedManagementCore
from knxplain.transport.apdu import APDUCapacity
from knxplain.transport.cemi import address
from knxplain.programming.release_gate import inspect_release_evidence, require_release
from knxplain.transport.download_channel import KnxIpDownloadChannel
from knxplain.transport.restart import encode_basic_restart
import asyncio
from knxplain.i18n import t


class _RealConnectedCore(ConnectedManagementCore):
    async def exchange(self,request):
        if request['service']!='Restart':return await super().exchange(request)
        proof,_=self.channel.proof()
        if 'basic_restart' not in proof.get('approved_operations',[]):
            raise ValueError(t("Concrete Basic Restart permission required"))
        async with asyncio.timeout(self.timeout):
            async with self.lock:
                if not self.connected or self.failed:
                    raise ConnectionError('No healthy management connection')  # i18n-ok: technical
                try:
                    await self._apdu(encode_basic_restart(),response=False)
                    self.connected=False
                    self.descriptions.clear()
                    return {**request,'data':b''}
                except BaseException:
                    self.failed=True
                    raise


def _transport_parameters(proof):
    """Validate structure/units before opening anything; not route evidence.

    Only the independent real execution gate can provide an authorized proof.
    These checks neither certify the active route nor convert an observational
    minimum into a budget. No default source or implicit unit conversion.
    """
    binding = proof.get('transport_binding')
    if type(binding) is not dict:
        raise ValueError(t("No proven real source address, session or path-capacity binding"))
    if binding.get('capacity_units') != 'apci_data_bytes':
        raise ValueError(t("Explicit apci_data_bytes transport capacity units required"))
    try:
        source, target = address(binding['local_address']), address(proof['address'])
        capacity = APDUCapacity(binding['request_limit'], binding['response_limit'])
    except KeyError as error:
        raise ValueError(t("Incomplete real transport binding")) from error
    if source == target:
        raise ValueError(t("Source equals target"))
    return {'source': source, 'target': target, 'capacity': capacity}


class PreparedRealManagementAdapter:
    def __init__(self, raw: bytes, channel_factory=None):
        if type(raw) is not bytes or channel_factory is not None and not callable(channel_factory):
            raise TypeError('Verified archive bytes and an unopened channel factory required')  # i18n-ok: technical
        self._raw = raw
        self._channel_factory = channel_factory or (lambda:KnxIpDownloadChannel(raw))
        self._adapter = None
        self.report = inspect_release_evidence(raw)
        self.closed = False

    async def exchange(self, request):
        if self.closed:
            raise ValueError(t("Prepared real adapter closed"))
        # Derive again rather than trusting mutable report dictionaries or an
        # archive's download_ready/simulation flags. Current gate always denies.
        proof = require_release(self._raw)
        if self._adapter is None:
            parameters = _transport_parameters(proof)
            channel = self._channel_factory()
            core=_RealConnectedCore if type(channel) is KnxIpDownloadChannel else ConnectedManagementCore
            self._adapter = core(channel, **parameters)
        return await self._adapter.exchange(request)

    def close(self):
        self.closed = True
        if self._adapter is not None:
            self._adapter.close()
