"""Validate and compare a local imported-recipe capture; never authorize writes."""
import hashlib
import json
import re
from pathlib import Path
from xml.etree import ElementTree as E

from knxplain.products.application import _local_name
from knxplain.downloads.candidate import archive_input
from knxplain.diagnostics.download_reference import require
from knxplain.i18n import t

SOURCE_API = 'Knx.Ets.Sdk.Product.ApplicationProgram.LoadProcedures'


def export_recipe_xml(xml, directory, *, application_id, product_sha256,
                      ets_version='not_accessed', sdk_version='not_accessed'):
    """Python replacement for local XML/manifest serialization, without ETS access.

    The supplied bytes stay unchanged. Their origin is explicitly unverified;
    packaging a vendor XML fragment must not label it as an SDK observation.
    """
    require(type(xml) is bytes and 0 < len(xml) <= 8*1024*1024, 'Invalid recipe XML size')
    require(b'<!DOCTYPE' not in xml.upper(), 'DTD is outside the recipe capture format')
    try: E.fromstring(xml)
    except E.ParseError as error: raise ValueError(t("Invalid recipe XML")) from error
    require(all(type(v) is str and v.strip() for v in (application_id, ets_version, sdk_version)),
            'Missing recipe metadata')
    require(type(product_sha256) is str and re.fullmatch(r'[0-9a-fA-F]{64}', product_sha256) is not None,
            'Exact source-product SHA-256 required')
    manifest = {'format':'knxplain-ets-imported-recipe','version':1,'stage':'supplied_recipe_xml',
        'source_api':'provided_xml','collection_method':'python_packaging_without_ETS_access',
        'ets_version':ets_version,'sdk_version':sdk_version,'application_id':application_id,
        'product_sha256':product_sha256.lower(),'identity_binding':'caller_declared',
        'prepared_image':False,'bus_access_performed':False,
        'files':{'load-procedures.xml':hashlib.sha256(xml).hexdigest()}}
    metadata = (json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    require(len(metadata)<=65536, 'Capture metadata size limit exceeded')
    directory = Path(directory)
    directory.mkdir(parents=True,exist_ok=False)
    with (directory/'load-procedures.xml').open('xb') as stream: stream.write(xml)
    with (directory/'manifest.json').open('xb') as stream: stream.write(metadata)
    return manifest


def _json_object(pairs):
    result = {}
    for key,value in pairs:
        require(key not in result, 'Duplicate manifest field')
        result[key] = value
    return result


def compare_imported_recipe(raw, directory):
    image,contract = archive_input(raw)
    require(contract is not None and not image['parameters'] and not image['changes'],
            'Only the unchanged bounded reference is supported')
    directory = Path(directory)
    manifest_path,xml_path = directory/'manifest.json',directory/'load-procedures.xml'
    require(not manifest_path.is_symlink() and not xml_path.is_symlink(), 'Capture members must be regular local files')
    require(manifest_path.is_file() and xml_path.is_file(), 'Incomplete recipe capture')
    require(
        manifest_path.stat().st_size <= 65536 and xml_path.stat().st_size <= 8 * 1024 * 1024,
        'Capture size limit exceeded',
    )
    manifest = json.loads(manifest_path.read_bytes(),object_pairs_hook=_json_object)
    require(type(manifest) is dict, 'Capture manifest must be an object')
    require(
        manifest.get('format') == 'knxplain-ets-imported-recipe'
        and type(manifest.get('version')) is int
        and manifest['version'] == 1
        and manifest.get('stage') in {'imported_product_recipe', 'supplied_recipe_xml'},
        'Unsupported capture format/stage',
    )
    supplied = manifest['stage']=='supplied_recipe_xml'
    expected_api = 'provided_xml' if supplied else SOURCE_API
    require(manifest.get('source_api')==expected_api and manifest.get('identity_binding')=='caller_declared',
            'Unsupported capture provenance')
    if supplied:
        require(
            manifest.get('collection_method') == 'python_packaging_without_ETS_access',
            'Unsupported supplied-XML provenance',
        )
    require(manifest.get('prepared_image') is False and manifest.get('bus_access_performed') is False,
            'Imported recipe capture cannot represent an executed/prepared download')
    require(all(type(manifest.get(key)) is str and manifest[key].strip() for key in ('ets_version','sdk_version')),
            'ETS/SDK version metadata required')
    require(manifest.get('application_id')==image['application'], 'Full application ID differs from candidate')
    require(manifest.get('product_sha256')==image['product_sha256'], 'Exact source product differs from candidate')
    files = manifest.get('files')
    require(type(files) is dict and set(files)=={'load-procedures.xml'}, 'Unexpected capture member reference')
    xml = xml_path.read_bytes()
    checksum = hashlib.sha256(xml).hexdigest()
    require(files['load-procedures.xml']==checksum, 'Captured XML checksum mismatch')
    require(b'<!DOCTYPE' not in xml.upper(), 'DTD is outside the recipe capture format')
    try: root = E.fromstring(xml)
    except E.ParseError as error: raise ValueError(t("Invalid captured XML")) from error
    observed = {}
    for node in root.iter():
        if _local_name(node.tag)!='LdCtrlWriteProp' or node.get('PropId')!='27': continue
        obj,start,count = int(node.get('ObjIdx','-1')),int(node.get('StartElement','1')),int(node.get('Count','1'))
        require(0<=obj<=255 and 1<=start<=4095 and 1<=count<=15, 'Invalid captured property range')
        require(node.get('InlineData') is not None, 'PID27 data is not inline; unresolved capture representation')
        data = bytes.fromhex(node.get('InlineData'))
        require(bool(data), 'Empty captured property data')
        key = obj,start,count
        require(key not in observed, 'Ambiguous duplicate PID27 target; procedure selection unresolved')
        observed[key] = (dict(node.attrib),data)
    expected = [op for op in image['bound_load_plan']['operations'] if op['operation']=='LdCtrlWriteProp'
                and op['property_request']['property_id']==27]
    keys = {
        (op['property_request']['object_index'], op['property_request']['start_index'], op['property_request']['count'])
        for op in expected
    }
    require(
        set(observed) == keys and len(keys) == len(expected) == 8,
        'Captured PID27 target set differs from bounded candidate',
    )
    rows = []
    for op in expected:
        r = op['property_request']
        attrs,data = observed[r['object_index'],r['start_index'],r['count']]
        source = bytes.fromhex(op['inline_data_hex'])
        rows.append({'object_index':r['object_index'],'start_index':r['start_index'],'count':r['count'],
            'source_hex':source.hex(),'captured_hex':data.hex(),'source_bytes':len(source),'captured_bytes':len(data),
            'same_bytes':source==data,'captured_attributes':attrs})
    return {
        'format': 'knxplain-ets-imported-recipe-comparison',
        'version': 1,
        'status': 'supplied_recipe_compared' if supplied else 'imported_recipe_observed',
        'application_id': image['application'],
        'capture_provenance': manifest,
        'capture_xml_sha256': checksum,
        'identity_binding': 'caller_declared_not_ETS_attested',
        'stage': manifest['stage'],
        'ETS_access_performed_by_exporter': False if supplied else None,
        'comparison': rows,
        'changed_targets': sum(not r['same_bytes'] for r in rows),
        'prepared_standard_image_proven': False,
        'pid27_wire_transformation_proven': False,
        'selected_execution_crc': None,
        'download_ready': False,
        'restore_ready': False,
        'written': False,
        'spec_conformant': False,
        'limitations': [
            'Local manifest/hash consistency is not SDK attestation.',
            'Product-level imported LoadProcedures are not a device-prepared image or wire capture.',
            'Matching identity metadata is declared by the collecting host.',
            'Omitted StartElement/Count are compared using the existing bounded default of one.',
        ],
    }
