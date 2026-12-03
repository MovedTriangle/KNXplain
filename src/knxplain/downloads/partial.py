"""Reviewable partial download compilation; no transport or device mutations."""
import copy
from dataclasses import dataclass
import hashlib
import io
import json
import zipfile

from knxplain.downloads.candidate import contract_or_none
from knxplain.downloads.plan import compile_load_plan
from knxplain.downloads.resources import build_resources, bind_load_plan
from knxplain.downloads.tasks import bind_task_events
from knxplain.downloads.absolute import bind_absolute_transfers
from knxplain.downloads.typed_contract import typed_contract
from knxplain.downloads.system_b import prepare_mcb_plan
from knxplain.downloads.selection import object_type, product_context
from knxplain.i18n import t
from knxplain.products.application import _child, _local_name, is_secure_enabled

APPLICATION_OBJECT_TYPE = 3
SECOND_PROGRAM_OBJECT_TYPE = 4
PROGRAM_ID_PID = 13
MEMORY_CONTROL_PID = 27
MAX_ALLOCATION = 1 << 20  # the partial plan accepts a reference from 1 up to this limit
PARTIAL_MODES = ('par', 'grp', 'par,grp')


def group_mode_no_parameters() -> str:
    return t("Group partial programming must not contain parameter changes.")


def has_partial_variant(app):
    """The product defines load steps for a download of the parameters only (AppliesTo par)."""
    procedures = _child(_child(app.program, 'Static'), 'LoadProcedures')
    return any('par' in (node.get('AppliesTo') or '').split(',') for node in
               (procedures.iter() if procedures is not None else []) if _local_name(node.tag).startswith('LdCtrl'))


def partial_profile(app, image):
    """What the local partial adapter needs, taken from the product and the capture, or None.

    The adapter needs a System B profile with a profile contract, a product that defines partial load steps
    and exactly one parameter segment at offset 0 in the application program object.
    """
    if image['source_snapshot'].get('mask') != '0x07B0' or not has_partial_variant(app):
        return None
    contract = contract_or_none(app, image)
    if contract is None:
        return None
    references = [ref for ref, kind in contract['types'].items() if kind == APPLICATION_OBJECT_TYPE]
    if len(references) != 1 or len(parameter_segments(image, references[0])) != 1:
        return None
    return {'application_object': references[0], 'contract': contract, 'modes': supported_modes(app, image, contract)}


def supported_modes(app, image, contract):
    """Modes the product and the capture can carry.

    A product with a real second program needs its table reference (PID7) for the parameter modes, they
    compare it with the device. A capture without it would force an invented value. A mode also needs every
    property write of its plan to stay in the selected program objects, apart from the program ids. Standard
    device properties that a product writes outside them are covered only if the capture holds them
    (`write_is_covered`).
    """
    second = [ref for ref, kind in contract['types'].items() if kind == SECOND_PROGRAM_OBJECT_TYPE]
    reference_known = product_context(app).get('expected_ap2') is None or all(
        captured_reference(image, ref) for ref in second)
    return [mode for mode in PARTIAL_MODES
            if (reference_known or mode == 'grp') and writes_stay_in_selected_objects(app, image, mode)]


def writes_stay_in_selected_objects(app, image, mode):
    plan = compile_partial_download(app, image, mode=mode)
    selected = {int(op['attributes']['LsmIdx']) for op in plan['operations'] if 'load_event' in op}
    return all(write_is_covered(image, op, selected)
               for op in plan['operations'] if op['operation'] == 'LdCtrlWriteProp')


def write_is_covered(image, op, selected):
    """A property write (plan operation) the partial model accounts for.

    Inside the selected objects and the program ids it always is. A write outside must leave the property
    unchanged: it is in the reading and the plan writes exactly the captured bytes, so the final readback
    compares a known value. The memory control block (PID 27) never qualifies: the device completes it with
    its own CRC and the final check skips it. The reading holds the property from element 1, so a write
    that starts at another element (`start_index` of the request, 1 by default like StartElement) is no
    repetition of it.
    """
    request = op['property_request']
    if request['object_index'] in selected or request['property_id'] == PROGRAM_ID_PID:
        return True
    captured = captured_data(image, request['object_index'], request['property_id'])
    written = op.get('prepared_data_hex', op.get('inline_data_hex'))
    return (request['property_id'] != MEMORY_CONTROL_PID and request.get('start_index', 1) == 1
            and captured is not None and written is not None
            and captured.lower() == written.lower())


def captured_reference(image, object_index):
    """The captured table reference (PID7) of an object if it is a usable allocation, else None."""
    for record in image['source_snapshot'].get('reference_properties', []):
        before = record['before']
        value = int.from_bytes(bytes.fromhex(before['data_hex']), 'big')
        if (before['object_reference'], before['property_id']) == (object_index, 7) and 0 < value < MAX_ALLOCATION:
            return value
    return None


def captured_data(image, object_index, property_id):
    """The captured bytes (hex) of a property of the reading, else None. `object_index` is the product reference
    of the plan; the reading names it `object_reference`. A property the device reports with zero elements (state
    `empty`) holds no value that a write could repeat."""
    snapshot = image['source_snapshot']
    records = [record.get('before', record) for key in ('properties', 'load_properties', 'resource_properties',
                                                          'reference_properties', 'write_properties')
               for record in snapshot.get(key, []) if record.get('state') != 'empty']
    return next((r.get('data_hex', '') for r in records
                 if r['object_reference'] == object_index and r['property_id'] == property_id), None)


def parameter_segments(image, application_object):
    return [s for s in image['segments'] if s.get('object_index') == application_object and s.get('offset', 0) == 0]


def partial_modes(app, image):
    """Partial modes of the local adapter. They follow the product data and the capture, no device is named here."""
    profile = partial_profile(app, image)
    return profile['modes'] if profile else []


def compile_partial_download(app, image, *, mode, context=None, observations=None, baseline=None, values=None):
    """Bind a selected graph to image bytes and explicit current PID7 evidence.

    Baseline references are comparison operands, never future write addresses.
    The caller must acquire a fresh/stable baseline before any actual download.
    This offline function cannot establish freshness or authorize execution.
    """
    if mode not in {'par', 'grp', 'par,grp'}:
        raise ValueError(t("An explicit partial download mode is required."))
    candidate = copy.deepcopy(image)
    candidate['load_plan'] = compile_load_plan(app, image, mode=mode, values=values,
        partial_context=context, observations=observations)
    resources = build_resources(app, candidate, captured_identities=True)
    plan = bind_load_plan(app, candidate, resources)
    plan = bind_task_events(app, candidate, bind_absolute_transfers(app, candidate, plan))
    references = baseline or {}
    ap2_absent = plan.get('partial_context', {}).get('expected_ap2', 'unknown') is None
    for op in plan['operations']:
        request = op.get('property_request', {})
        if (op['operation'] != 'LdCtrlCompareProp' or op['source'] != 'profile'
                or request.get('property_id') != 7 or op.get('inline_data_hex') != '00000000'):
            continue
        index = request['object_index']
        raw = references.get(index)
        zero_reference_allowed = ap2_absent and object_type(app, op['attributes']) == 4 and not any(
            o['operation'] == 'LdCtrlRelSegment' and int(o['attributes'].get('LsmIdx', -1)) == index
            for o in plan['operations'])
        if (
            not isinstance(raw, bytes)
            or len(raw) != 4
            or request['count'] != 1
            or request['start_index'] != 1
            or not (0 if zero_reference_allowed else 1) <= int.from_bytes(raw, 'big') < 1 << 20
        ):
            plan['blockers'].append({'code': 'partial_reference_baseline_required', 'index': op['index'],
                                     'object_index': index})
            continue
        op['prepared_data_hex'] = raw.hex()
        op['comparison_role'] = 'require_unchanged_base_after_preserving_allocation'
        plan['blockers'] = [b for b in plan['blockers'] if not (
            b['code'] == 'profile_image_property_unbound' and b.get('index') == op['index'])]
        plan['bindings'].append({'index': op['index'], 'rule': 'explicit_partial_reference_baseline',
                                 'object_index': index})
    plan['resource_binding_complete'] = not plan['blockers']
    if any(o['operation'] == 'LdCtrlWriteProp' and o['attributes'].get('PropId') == '27' for o in plan['operations']):
        try:
            contract = contract_or_none(app, image)
            if contract is None:
                raise ValueError(t("No profile contract for the MCB preparation."))
            plan, records = prepare_mcb_plan(plan, contract)
            plan['mcb_preparation'] = records
        except ValueError as error:
            plan['blockers'].append({'code': 'partial_mcb_preparation_failed', 'detail': str(error)})
            plan['resource_binding_complete'] = False
    plan['baseline_freshness_proven'] = False
    plan['executable'] = plan['written'] = False
    return plan


@dataclass(frozen=True)
class PartialExecution:
    """Reproducible, simulator-only capability, never a stored success flag.

    Byte patches are explicit offline edits of the known AP1 segment. They
    grant no parameter semantics or hardware write authority.
    """
    archive: bytes
    mode: str
    patches: tuple = ()
    table_configuration_json: str = ''
    sparse: bool = False
    parameter_values_json: str = ''

    def source(self):
        from knxplain.products.application import Application
        from knxplain.downloads.candidate import archive_input
        image, contract = archive_input(self.archive)
        if contract is None or self.mode not in {'par', 'grp', 'par,grp'}:
            raise ValueError(t("Partial simulation context not supported."))
        with zipfile.ZipFile(io.BytesIO(self.archive)) as outer:
            with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
                app = Application.from_archive(product, image['application'])
        if is_secure_enabled(app) and image.get('security_mode_required') != 'off':
            # Images before version 7 carry no live security mode check (downloads.engine.verify_security_mode).
            raise ValueError(
                t(
                    "The stored image does not check the security state of the Secure-capable device. Create the "
                    "image again."
                )
            )
        return app, image, contract

    def candidate(self):
        from knxplain.configuration.image import digest
        app, image, _ = self.source()
        baseline, rebuilt = image, bool(self.table_configuration_json or self.parameter_values_json)
        if rebuilt:
            from knxplain.configuration.image import build_image

            if self.table_configuration_json and self.mode not in {'grp', 'par,grp'}:
                raise ValueError(t("The table configuration lies outside the selected groups."))
            values = json.loads(self.parameter_values_json) if self.parameter_values_json else {}
            if values and self.mode == 'grp':raise ValueError(group_mode_no_parameters())
            # The requested parameters and the tables enter through build_image, so the image records exactly what its
            # bytes realize.
            image = build_image(
                app,
                image['source_snapshot'],
                values,
                address=image['address'],
                product_sha256=image['product_sha256'],
                load_context=image.get('load_context'),
                table_configuration=json.loads(self.table_configuration_json)
                if self.table_configuration_json
                else None,
            )
        profile = partial_profile(app, image)
        if profile is None:
            raise ValueError(t("The local partial adapter is not proven for this profile."))
        segments = parameter_segments(image, profile['application_object'])
        if len(segments) != 1 or type(self.patches) is not tuple:
            raise ValueError(t("The partial parameter area is not unique."))
        segment = segments[0]
        data = bytearray.fromhex(segment['data_hex'])
        seen = set()
        for patch in self.patches:
            if (type(patch) is not tuple or len(patch) != 2 or any(type(x) is not int for x in patch)
                    or not 0 <= patch[0] < len(data) or not 0 <= patch[1] <= 255 or patch[0] in seen
                    or self.mode == 'grp'):
                raise ValueError(t("Invalid or unselected offline byte change."))
            seen.add(patch[0])
            data[patch[0]] = patch[1]
        if self.parameter_values_json and bytes(data) != bytes.fromhex(segment['data_hex']):
            raise ValueError(t("The partial byte changes conflict with the explicitly chosen parameter values."))
        if rebuilt:
            self._require_baseline_plus_patches(baseline, segment)
        segment.update(data_hex=data.hex(), sha256=hashlib.sha256(data).hexdigest())
        if self.sparse:
            if self.mode not in {'par', 'par,grp'}:
                raise ValueError(t("The sparse parameter transfer lies outside the selected scope."))
            baseline=next(s for s in self.source()[1]['source_snapshot']['segments'] if s['id']==segment['id'])
            before=bytes.fromhex(baseline['data_hex'])
            if len(before)!=len(data):raise ValueError(t("The allocation of the sparse parameters changed its size."))
            segment['write_mask_hex']=bytes(255 if a!=b else 0 for a,b in zip(before,data)).hex()
        image['download_resources']=build_resources(app,image,captured_identities=True)
        image['bound_load_plan'] = compile_partial_download(app, image, mode=self.mode)
        image['sha256'] = digest({k:v for k,v in image.items() if k != 'sha256'})
        return image

    def _require_baseline_plus_patches(self, baseline, segment):
        """The rebuilt parameter segment must be exactly the baseline bytes plus the patches, nothing else."""
        start = bytearray.fromhex(next(s for s in baseline['segments'] if s['id'] == segment['id'])['data_hex'])
        for offset, value in self.patches:
            start[offset] = value
        if bytes(start) != bytes.fromhex(segment['data_hex']):
            raise ValueError(t("The base image plus the byte changes do not give the requested parameter area."))

    def contract(self):
        app, original, contract = self.source()
        extra = typed_contract(app, self.candidate())
        contract['properties'].update(extra['properties'])
        # Baseline collection also reads the AP2 reference in group-only mode;
        # derive that read type from the same native parameter procedure.
        parameter = copy.deepcopy(original)
        parameter['bound_load_plan'] = compile_partial_download(app, original, mode='par')
        contract['properties'].update(typed_contract(app, parameter)['properties'])
        return contract

    def validate(self, image, adapter, contract):
        from knxplain.simulation.adapter.simulator import SimulatorAdapter
        from knxplain.simulation.adapter.management import ConnectedManagementAdapter
        if (type(adapter) not in {SimulatorAdapter, ConnectedManagementAdapter}
                or image != self.candidate() or contract != self.contract()):
            raise ValueError(t("Partial execution requires an unchanged local simulation context."))
