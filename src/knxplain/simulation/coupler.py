"""Coupler (ETS router formatter, `filter_table` profiles) local rehearsal of the mask Load procedure.

The model holds only the group filter table of the mask resource `GroupFilterTable`. No hardware evidence; real
coupler jobs stay refused (decision E6). Model assumptions, also in docs/developer/status.md:
`ClearLCFilterTable` sets the whole filter table to zero, `WriteMem` in `LcFilter` writes the bound image bytes and
reads them back, every other step is refused.
"""
from dataclasses import dataclass

from knxplain.configuration.image import build_image, coupler_snapshot
from knxplain.devices.masks.catalog import profile_for_application
from knxplain.devices.masks.filter_table import read_filter
from knxplain.devices.profile import archive_application
from knxplain.downloads.engine import SimulationError, require
from knxplain.downloads.execution_profile import ROUTER, execution_model
from knxplain.downloads.resources import filter_resource, write_mask
from knxplain.i18n import t

_STEPS = frozenset({'LdCtrlConnect', 'LdCtrlDisconnect', 'LdCtrlDelay', 'LdCtrlClearLCFilterTable', 'LdCtrlWriteMem'})
ASSUMPTIONS = ['ClearLCFilterTable sets the whole group filter table to zero',
               'The filter table initializes from the verified coupler reading',
               'The router object always reports Loaded, the state a coupler reading requires',
               'Only the filter table steps of the mask Load procedure are modelled; no hardware timing verified']
ROUTER_OBJECT = 6  # interface object type of the group filter table
OBJECT_TYPES = (0, ROUTER_OBJECT)  # device object and router object, in index order


def outside() -> str:
    return t("Coupler model: step outside the filter table procedure")


@dataclass(frozen=True)
class CouplerExecution:
    archive: bytes
    parameters: tuple = ()
    native_profile_kind = 'router_filter'

    def source(self):
        app, original, _ = archive_application(self.archive)
        if execution_model(app) != ROUTER:
            raise ValueError(t("{name} requires a coupler with a filter table.", name=type(self).__name__))
        return app, original

    def candidate(self):
        """The image rebuilt from the archived reading and filter configuration."""
        app, original = self.source()
        require(not self.parameters, t("A coupler job changes no parameters"))
        image = build_image(app, original['source_snapshot'], {}, address=original['address'],
                            product_sha256=original['product_sha256'],
                            table_configuration=original.get('table_configuration'))
        require(
            not image['bound_load_plan']['blockers'],
            t("The coupler load procedure stays blocked: {blockers}", blockers=image["bound_load_plan"]["blockers"]),
        )
        return image

    def check_reading(self, snapshot, *, desired):
        """A fresh coupler reading holds the filter table of the source (before) or of the image (after)."""
        image = self.candidate()
        source = image['source_snapshot']
        if (snapshot.get('complete') is not True or snapshot.get('mask') != source['mask']
                or not isinstance(snapshot.get('filter_table'), dict)):
            raise ValueError(t("The fresh capture is not a complete coupler reading of this mask."))
        if snapshot.get('address') != image['address'] or snapshot.get('application') != image['application']:
            raise ValueError(t("The fresh snapshot does not belong to the released device/program."))
        expected = image['segments'][0]['data_hex'] if desired else source['filter_table']['raw']
        if snapshot['filter_table'].get('raw') != expected:
            raise ValueError(t("The fresh filter table does not match the approved state."))
        return {'values': {}}

    def difference_baseline(self, snapshot, *, device_id):
        """Difference plans exist only for parameter downloads; a coupler job has none."""
        return None


class CouplerDevice:
    """Filter table memory of the coupler, initialized from the reading of the archive."""

    def __init__(self, context):
        self.app, self.original = context.source()
        _, self.start, length = filter_resource(self.app)
        self.filter = bytearray.fromhex(self.original['source_snapshot']['filter_table']['raw'])
        require(len(self.filter) == length, t("Coupler model: the reading does not fit the filter table of the mask"))
        self.states = {}  # no load state machines
        self.connected = False

    async def router_memory(self, address, count):
        offset = address - self.start
        require(0 <= offset and offset + count <= len(self.filter),
                t("Coupler model: read access outside the filter table"))
        return bytes(self.filter[offset:offset + count])

    async def property(self, index, pid, count=1, start=1):
        """The object list and the load state of the router object, which masks 0912 and 091A require to be Loaded."""
        if (index, pid, start) == (0, 71, 0):
            return len(OBJECT_TYPES).to_bytes(2, 'big')
        if (index, pid, start, count) == (0, 71, 1, len(OBJECT_TYPES)):
            return b''.join(kind.to_bytes(2, 'big') for kind in OBJECT_TYPES)
        require((index, pid, start, count) == (OBJECT_TYPES.index(ROUTER_OBJECT), 5, 1, 1),
                t("Coupler model: read access outside the filter table"))
        return b'\x01'

    async def reading(self):
        record = await read_filter(self, profile_for_application(self.app))
        return coupler_snapshot(self.app, record, address=self.original['address'],
                                product_sha256=self.original['product_sha256'])

    def run(self, plan, journal):
        """Execute the bound mask procedure; `journal` gets the write intent before the first step."""
        journal({'mutations': [op['index'] for op in plan['operations']
                               if op['operation'] in {'LdCtrlClearLCFilterTable', 'LdCtrlWriteMem'}],
                 'restart_attempted': False})
        trace, verified = [], 0
        try:
            for op in plan['operations']:
                verified += self._step(op)
                trace.append({'operation': op['operation'], 'index': op['index']})
            require(not self.connected, t("Coupler model: the connection stays open"))
        except SimulationError as error:
            return self._report(trace, verified, str(error))
        return self._report(trace, verified)

    def _step(self, op) -> int:
        name = op['operation']
        require(name in _STEPS, t("{problem}: {step}", problem=outside(), step=name))
        if name == 'LdCtrlConnect':
            self.connected = True
            return 0
        if name == 'LdCtrlDelay':  # the ETS 0910 procedure waits after its Disconnect
            return 0
        require(self.connected, t("Coupler model: {step} without a connection", step=name))
        if name == 'LdCtrlDisconnect':
            self.connected = False
        elif name == 'LdCtrlClearLCFilterTable':
            self.filter[:] = bytes(len(self.filter))
        elif name == 'LdCtrlWriteMem':
            return self._write(op)
        return 0

    def _write(self, op) -> int:
        """Writes the unmasked image bytes into the filter table and compares them like `Verify`."""
        require(
            op.get('target', {}).get('address_space') == 'LcFilter',
            t("{problem}: memory outside LcFilter", problem=outside()),
        )
        written = 0
        for binding in op['image_bindings']:
            data = bytes.fromhex(binding['data_hex'])
            mask, offset = write_mask(binding, len(data)), binding['offset'] - self.start
            require(0 <= offset and offset + len(data) <= len(self.filter) and set(mask) <= {0, 0xFF},
                    t("{problem}: write range or partial mask does not fit the filter table", problem=outside()))
            for i, (byte, keep) in enumerate(zip(data, mask)):
                if keep:
                    self.filter[offset + i] = byte
                    written += 1
            require(all(self.filter[offset + i] == byte for i, byte in enumerate(data)),
                    t("Coupler model: the read-back of the filter table differs"))
        return written

    def _report(self, trace, verified, error=None):
        report = {'success': error is None, 'simulation_only': True, 'hardware_verified': False, 'written': False,
                  'channel_closed': not self.connected, 'bytes_verified': verified, 'trace': trace,
                  'native_profile_kind': CouplerExecution.native_profile_kind, 'model_assumptions': ASSUMPTIONS}
        if error is not None:
            report['error'] = error
        return report
