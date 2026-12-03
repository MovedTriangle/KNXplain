"""Build new product/project images without synthesizing a device reading."""
import hashlib
import json

from knxplain.configuration.parameter_context import contexts, activation
from knxplain.configuration.calculations import calculate_parameters
from knxplain.configuration.legacy_image import _encoded
from knxplain.configuration.fixups import apply_fixups
from knxplain.downloads.plan import manufacturer_background, compile_load_plan
from knxplain.products.application import _child
from knxplain.transport.apdu import check


def build_project_image(app, project_values, *, product_sha256, text_encoding=None, load_context=None):
    check(type(project_values) is dict and len(project_values)<=4096,'Invalid project parameter values')
    check(
        all(type(k) is str and type(v) is str and len(v) <= 64 for k, v in project_values.items()),
        'Project values must be bounded strings',
    )
    check(
        load_context is None or type(load_context) is dict and set(load_context) <= {'module_load_context'},
        'Unsupported project load context',
    )
    scopes=contexts(app); fields={f['id']:f for c in scopes for f in c['fields']}
    check(set(project_values)<=set(fields),'Unknown project parameter')
    derived, calculations=calculate_parameters(app, {}, project_values)
    values={**project_values,**derived}; states=activation(app,scopes,values)
    background=manufacturer_background(app); segments=[]; blockers=[]
    code=_child(_child(app.program,'Static'),'Code')
    declared={n.get('Id'):n for n in code} if code is not None else {}
    check(code is None or len(declared)==len(code),'Duplicate product code segments')
    backgrounds={s['id']:s for s in background['segments']}
    total=0
    for key,node in declared.items():
        size=int(node.get('Size','0'));total+=size
        check(0<size<=65536 and total<=65536,'Project image size budget exceeded')
        source=backgrounds.get(key)
        record={'id':key,'size':size,'data_hex':source['data_hex'] if source else bytes(size).hex(),
                'write_mask_hex':source.get('mask_hex') or 'ff'*size if source else '00'*size,
                'source':'manufacturer_background' if source else 'unresolved_product_region',
                'device_values':False}
        if node.get('Address') is not None:
            address=int(node.get('Address'))
            check(0<=address and address+size<=65536,'Project absolute segment exceeds Standard memory')
            record.update(kind='absolute',address=address)
        else:
            ref=node.get('LoadStateMachine')
            if ref is None:blockers.append({'code':'project_relative_object_mapping_required','segment':key})
            check(ref is None or 0<=int(ref)<=255,'Invalid relative object reference')
            check(
                0 <= int(node.get('Offset', '0')) and int(node.get('Offset', '0')) + size <= 1 << 20,
                'Invalid relative segment extent',
            )
            record.update(
                kind='relative', object_index=int(ref) if ref is not None else None, offset=int(node.get('Offset', '0'))
            )
        segments.append(record)
    segments,fixups=apply_fixups(app,segments)
    by_id={s['id']:s for s in segments}; claims={}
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
        segment=by_id[field['target'][1]]; offset,width=field['offset'],field['width']
        check(offset+width<=segment['size'],'Project parameter exceeds segment')
        encoded=_encoded(field,values[key],text_encoding=text_encoding)
        bits=((1<<field['bits'])-1)<<(width*8-field['bits']-field['bit_offset'])
        raw=bytearray.fromhex(segment['data_hex']); mask=bytearray.fromhex(segment['write_mask_hex'])
        for n in range(width):
            shift=8*(width-1-n); m=(bits>>shift)&255; b=(encoded>>shift)&255
            for bit in range(8):
                if m&(1<<bit):
                    claim=segment['id'],offset+n,bit
                    check(claim not in claims or claims[claim]==bool(b&(1<<bit)),'Conflicting project parameter bits')
                    claims[claim]=bool(b&(1<<bit))
            raw[offset+n]=(raw[offset+n]&~m)|(b&m);mask[offset+n]|=m
        segment.update(data_hex=raw.hex(),write_mask_hex=mask.hex(),source='product_and_explicit_project_values')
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
    candidate['sha256']=hashlib.sha256(json.dumps(candidate,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return candidate


def verify_project_image(app,image,*,product_sha256):
    check(
        type(image) is dict and image.get('format') == 'knxplain-project-image-candidate',
        'Unknown project image format',
    )
    expected=build_project_image(app,image['parameters'],product_sha256=product_sha256,
        text_encoding=image.get('text_encoding'),load_context=image.get('load_context'))
    check(expected==image,'Project image does not reproduce from product/project evidence')
    return {'product_source_verified':True,'project_values_explicit':True,'device_reading_synthesized':False}
