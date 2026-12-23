"""Build new product/project images without synthesizing a device reading."""
import hashlib
import json

from knxplain.configuration.parameter_context import contexts, activation
from knxplain.configuration.calculations import calculate_parameters
from knxplain.configuration.legacy_image import _encoded
from knxplain.configuration.fixups import apply_fixups
from knxplain.configuration.table_formats import TableBytes
from knxplain.downloads.plan import manufacturer_background, compile_load_plan
from knxplain.i18n import t
from knxplain.products.application import _child


def check(condition, message):
    if not condition:
        raise ValueError(message)


def build_project_image(app, project_values, *, product_sha256, text_encoding=None, load_context=None,
                        tables: TableBytes | None = None, individual_address: str | None = None,
                        inactive_defaults: bool = False):
    """First programming only: `individual_address` is the address of the project device, `inactive_defaults` writes
    the product default of every inactive parameter with memory. Without them the candidate is the same as before."""
    if individual_address is not None:
        from knxplain.commissioning.serial import device_address
        device_address(individual_address)
    check(
        type(project_values) is dict and len(project_values) <= 4096,
        t("The project parameter values must be a mapping of at most 4096 entries."),
    )
    check(
        all(type(k) is str and type(v) is str and len(v) <= 64 for k, v in project_values.items()),
        t("Project values must be texts of at most 64 characters."),
    )
    check(
        load_context is None or type(load_context) is dict and set(load_context) <= {'module_load_context'},
        t("The load context of the project contains unsupported entries."),
    )
    scopes=contexts(app); fields={f['id']:f for c in scopes for f in c['fields']}
    check(set(project_values)<=set(fields), t("The project contains an unknown parameter."))
    derived, calculations=calculate_parameters(app, {}, project_values)
    values={**project_values,**derived}; states=activation(app,scopes,values)
    background=manufacturer_background(app); segments=[]; blockers=[]
    code=_child(_child(app.program,'Static'),'Code')
    declared={n.get('Id'):n for n in code} if code is not None else {}
    check(code is None or len(declared)==len(code), t("The product file contains duplicate code segments."))
    backgrounds={s['id']:s for s in background['segments']}
    total=0
    for key,node in declared.items():
        size=int(node.get('Size','0'));total+=size
        check(0<size<=65536 and total<=65536, t("The project image exceeds the allowed size."))
        source=backgrounds.get(key)
        record={'id':key,'size':size,'data_hex':source['data_hex'] if source else bytes(size).hex(),
                'write_mask_hex':source.get('mask_hex') or 'ff'*size if source else '00'*size,
                'source':'manufacturer_background' if source else 'unresolved_product_region',
                'device_values':False}
        if node.get('Address') is not None:
            address=int(node.get('Address'))
            check(
                0<=address and address+size<=65536,
                t("An absolute segment of the project lies outside the standard memory."),
            )
            record.update(kind='absolute',address=address)
        else:
            ref=node.get('LoadStateMachine')
            if ref is None:blockers.append({'code':'project_relative_object_mapping_required','segment':key})
            check(ref is None or 0<=int(ref)<=255, t("A relative segment refers to an invalid object."))
            check(
                0 <= int(node.get('Offset', '0')) and int(node.get('Offset', '0')) + size <= 1 << 20,
                t("A relative segment has an invalid memory range."),
            )
            record.update(
                kind='relative', object_index=int(ref) if ref is not None else None, offset=int(node.get('Offset', '0'))
            )
        segments.append(record)
    segments,fixups=apply_fixups(app,segments)
    by_id={s['id']:s for s in segments}; claims={}
    if inactive_defaults:
        _write_inactive_defaults(fields, states, by_id, text_encoding)
    for key,field in fields.items():
        state=states.get(key,{}).get('active')
        if state is None:
            blockers.append({'code':'project_parameter_activation_unknown','id':key});continue
        if not state or field['fixed_selector']:continue
        if key not in values:
            blockers.append({'code':'project_parameter_value_required','id':key});continue
        if not field['memory_backed']:continue
        if 'target' not in field or field['target'][0]!='segment' or field['target'][1] not in by_id:
            blockers.append({'code':'project_parameter_storage_unsupported','id':key});continue
        _put(by_id[field['target'][1]], field, _encoded(field,values[key],text_encoding=text_encoding), claims)
    for s in segments:
        s['sha256']=hashlib.sha256(bytes.fromhex(s['data_hex'])).hexdigest()
        if any(m!=255 for m in bytes.fromhex(s['write_mask_hex'])):
            blockers.append({'code':'project_region_values_unresolved','segment':s['id']})
    candidate = {
        'format': 'knxplain-project-image-candidate',
        'version': 1,
        'application': app.id,
        'product_sha256': product_sha256,
        'mask_version': app.mask_version,
        'generation_mode': 'product_project',
        'parameters': dict(project_values),
        'derived_parameters': derived,
        'calculations': calculations,
        'fixups': fixups,
        'segments': segments,
        'text_encoding': text_encoding,
        'load_context': dict(load_context or {}),
        'source_snapshot': None,
        'original_project_values_inferred': False,
        'blockers': blockers,
        'written': False,
        'download_ready': False,
        'hardware_verified': False,
    }
    try:
        candidate['load_plan']=compile_load_plan(app,candidate,values=values)
    except ValueError as error:
        blocker = {'code': 'project_recipe_context_required', 'detail': str(error)}
        candidate['blockers'].append(blocker)
        candidate['load_plan'] = {
            'operations': [],
            'blockers': [blocker],
            'instruction_graph_complete': False,
            'executable': False,
            'written': False,
        }
    if individual_address is not None:
        candidate['address'] = individual_address
    if tables is not None:
        candidate['tables'] = {'address_hex': tables.address.hex(), 'association_hex': tables.association.hex(),
                               'objects_hex': tables.objects.hex(), 'source': 'project'}
    candidate['sha256']=hashlib.sha256(json.dumps(candidate,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return candidate


def _put(segment, field, encoded, claims):
    """Write the bits of one parameter into its segment. `claims` (None: no check) refuses two values for one bit."""
    offset,width=field['offset'],field['width']
    check(offset+width<=segment['size'], t("A project parameter lies outside its segment."))
    bits=((1<<field['bits'])-1)<<(width*8-field['bits']-field['bit_offset'])
    raw=bytearray.fromhex(segment['data_hex']); mask=bytearray.fromhex(segment['write_mask_hex'])
    for n in range(width):
        shift=8*(width-1-n); m=(bits>>shift)&255; b=(encoded>>shift)&255
        for bit in range(8 if claims is not None else 0):
            if m&(1<<bit):
                claim=segment['id'],offset+n,bit
                check(
                    claim not in claims or claims[claim]==bool(b&(1<<bit)),
                    t("Project parameters contradict each other in the same bits."),
                )
                claims[claim]=bool(b&(1<<bit))
        raw[offset+n]=(raw[offset+n]&~m)|(b&m);mask[offset+n]|=m
    segment.update(data_hex=raw.hex(),write_mask_hex=mask.hex(),source='product_and_explicit_project_values')


def _write_inactive_defaults(fields, states, by_id, text_encoding):
    """First programming (ETS on the GVS 1.1.5): an inactive parameter with memory holds the default of the parameter
    itself (`Parameter@Value`), not of a reference: one value per parameter. An inactive member of a union is not
    written: its memory belongs to the active member, else it keeps the fill. The active values are written after."""
    for key,field in fields.items():
        if states.get(key,{}).get('active') is not False or field['fixed_selector'] or not field['memory_backed']:
            continue
        target=field.get('target')
        if field['union'] or field.get('default') is None:
            continue
        if not target or target[0]!='segment' or target[1] not in by_id:
            continue
        _put(by_id[target[1]], field, _encoded(field,field['default'],text_encoding=text_encoding), None)


def verify_project_image(app,image,*,product_sha256,tables: TableBytes | None = None):
    check(
        type(image) is dict and image.get('format') == 'knxplain-project-image-candidate',
        t("The project image has an unknown format."),
    )
    expected=build_project_image(app,image['parameters'],product_sha256=product_sha256,
        text_encoding=image.get('text_encoding'),load_context=image.get('load_context'),tables=tables,
        individual_address=image.get('address'))
    check(
        expected==image,
        t("The project image cannot be reproduced from the product and project data."),
    )
    return {'product_source_verified':True,'project_values_explicit':True,'device_reading_synthesized':False}
