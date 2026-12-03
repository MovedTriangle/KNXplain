"""Offline provenance and competing CRC evidence; never prepares write bytes.

This diagnostic cannot select an execution CRC profile or remove a blocker.
Source archive verification remains mandatory before inspecting its contents.
"""
from __future__ import annotations

import binascii
import hashlib
import io
import zipfile
from pathlib import Path
from xml.etree import ElementTree as E

from knxplain.downloads.candidate import archive_input
from knxplain.products.application import _local_name
from knxplain.configuration.mcb import parse_mcb_records


def require(condition, message):
    if not condition: raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def recipe_source(raw, image, label):
    family = image['application'].rsplit('-',1)[0] + '-'
    result = {'label': label, 'archive_sha256': digest(raw), 'status': 'not_found', 'applications': []}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for entry in archive.infolist():
            if not entry.filename.endswith('.xml') or not entry.filename.rsplit('/',1)[-1].startswith(family): continue
            if entry.flag_bits & 1:
                result['status'] = 'encrypted_member_unread'
                continue
            require(entry.file_size <= 32*1024*1024, 'Reference XML too large')
            data = archive.read(entry)
            root = E.fromstring(data)
            programs = [n for n in root.iter() if _local_name(n.tag)=='ApplicationProgram']
            for program in programs:
                if not program.get('Id','').startswith(family): continue
                controls = [
                    dict(n.attrib)
                    for n in program.iter()
                    if _local_name(n.tag) == 'LdCtrlWriteProp' and n.get('PropId') == '27'
                ]
                result['applications'].append({'member':entry.filename,'member_sha256':digest(data),
                    'application':dict(program.attrib),'pid27_recipe':controls})
    if result['applications']: result['status'] = 'found' if len(result['applications'])==1 else 'ambiguous'
    return result


def crc_observations(image):
    """Evaluate MCB_CONTIGUOUS_LAYOUT offline; offsets are assumed, not proven.

    Matching CRCs do not establish PID7 addressing, table order, contiguity or
    physical table-memory equivalence. This function never returns execution
    bindings; retain the assumption on every observation exported to reports.
    """
    snapshot = image['source_snapshot']
    require(snapshot.get('complete') is True and snapshot.get('application_load_state_before')=='01'
            and snapshot.get('application_load_state_after')=='01', 'Stable Loaded capture required')
    resources = image['download_resources']['relative_segments']
    audit = snapshot.get('audit', [])
    memory = [i for i,r in enumerate(audit) if r.get('type') in {'MemoryRead','MemoryExtendedRead'}]
    require(bool(memory), 'Missing memory acquisition audit')
    properties, seen = [], set()
    for capture in snapshot.get('load_properties', []):  # older captures have no MCB metadata: no observations
        before, after = capture['before'], capture['after']
        require(before==after, 'Unstable before/after MCB capture')
        # The resources name the reference, the audit shows the runtime index the MCB was read at
        obj, read = before['object_reference'], before['object_index']
        require(before['property_id']==27 and obj not in seen and before['data_type']==24,
                'Duplicate or unsupported MCB capture')
        seen.add(obj)
        count = before['count']
        mcb = bytes.fromhex(before['data_hex'])
        require(
            type(count) is int and count > 0 and len(mcb) == count * 8 and digest(mcb) == before['sha256'],
            'Invalid MCB size/hash',
        )
        records = parse_mcb_records(mcb, count=count)
        descriptions = [i for i,r in enumerate(audit) if r.get('type')=='PropertyDescriptionRead'
                        and (r.get('object_index'),r.get('property_id'))==(read,27)]
        require(len(descriptions)==2 and descriptions[0]<min(memory)<=max(memory)<descriptions[1],
                'Missing bracketing MCB descriptions')
        for low,high in ((descriptions[0],min(memory)),(descriptions[1],len(audit))):
            covered = set()
            for r in audit[low:high]:
                if (r.get('type'),r.get('object_index'),r.get('property_id'))==('PropertyValueRead',read,27):
                    start,n = r.get('start_index'),r.get('count')
                    require(type(start) is int and type(n) is int and n>0, 'Invalid MCB audit range')
                    if start>0: covered.update(range(start,start+n))
            require(covered==set(range(1,count+1)), 'Incomplete MCB read audit')
        matches = [s for s in resources if s['object_index']==obj]
        require(len(matches)==1 and matches[0]['offset']==0, 'Ambiguous MCB resource binding')
        segment = matches[0]
        data = bytes.fromhex(segment['data_hex'])
        require(len(data)==segment['size'] and digest(data)==segment['sha256'], 'Invalid resource size/hash')
        cursor = 0
        for index, record in enumerate(records):
            size = record.size
            require(size>0 and cursor+size<=len(data) and record.reserved_control_bits==0, 'Invalid MCB range/control')
            part = data[cursor:cursor+size]
            expected = record.crc16
            values = {'init_ffff':binascii.crc_hqx(part,0xffff),'init_1d0f':binascii.crc_hqx(part,0x1d0f)}
            properties.append(
                {
                    'object_index': obj,
                    'element': index + 1,
                    'offset': cursor,
                    'size': size,
                    'layout_hypothesis': 'MCB_CONTIGUOUS_LAYOUT',
                    'offset_basis': 'sum_of_preceding_mcb_sizes',
                    'segment_address_binding_proven': False,
                    'normative_layout_rule_proven': False,
                    'capture_hex': record.raw.hex(),
                    'crc_control': record.crc_control,
                    'read_level': record.read_level,
                    'write_level': record.write_level,
                    'captured_crc': f'{expected:04x}',
                    'data_sha256': digest(part),
                    'data_source': 'captured_relative_memory' if obj == 4 else 'serialized_captured_table_property',
                    'crc_hypotheses': {key: f'{value:04x}' for key, value in values.items()},
                    'matching_hypotheses': [key for key, value in values.items() if value == expected],
                    'mutable_after_load': record.mutable_after_load,
                }
            )
            cursor += size
        require(cursor==len(data), 'MCB sizes do not cover resource exactly')
    require(seen == {s['object_index'] for s in resources}, 'Incomplete bounded reference resource set')
    return properties


SDK_MEMBERS = {  # todo do we really need this
    'write_count': (
        'M:Knx.Ets.Sdk.LoadControls.WriteProp.#ctor(System.Byte,System.Byte,System.UInt16,System.UInt16,'
        'System.Boolean,System.Byte[])'
    ),
    'write_defaults': (
        'M:Knx.Ets.Sdk.LoadControls.WriteProp.#ctor(System.Byte,System.Byte,System.Boolean,System.Byte[])'
    ),
    'standard_image': (
        'M:Knx.Ets.Sdk.PlugIn.DownloadPluginBase.CreateStandardImage(Knx.Ets.Sdk.Network.DeviceAccessType,'
        'Knx.Ets.Sdk.PlugIn.LoadDeviceOptions)'
    ),
}


def sdk_evidence(raw):
    root = E.fromstring(raw)
    result = {'sha256':digest(raw),'execution_performed':False,'members':{}}
    for key, name in SDK_MEMBERS.items():
        nodes = [n for n in root.iter('member') if n.get('name')==name]
        require(len(nodes)==1, 'Missing/ambiguous SDK documentation member: '+key)
        node = nodes[0]
        result['members'][key] = {'name':name,'documentation':' '.join(' '.join(node.itertext()).split())}
    return result


def reference_requirements(image):
    return {
        'scope': {
            'address': image['address'],
            'mask': image['source_snapshot']['mask'],
            'program': image['source_snapshot']['program'],
            'application': image['application'],
        },
        'required_artifacts': [
            {
                'id': 'ets_imported_controls',
                'required_fields': [
                    'ETS version/build',
                    'exact product hash',
                    'full application ID',
                    'device instance context',
                    'full download mode',
                    'PID27 object/start/count/datatype/inline data before and after image preparation',
                ],
                'reason': 'Locate and explain the ten-byte to eight-byte discrepancy without guessing.',
            },
            {
                'id': 'same_input_standard_image',
                'required_fields': [
                    'same parameter and group-table input fingerprints',
                    'Device-initialised plugin context',
                    'returned load controls',
                    'returned image segments with byte hashes',
                    'upstream calculation/module/object preparation provenance',
                ],
                'reason': 'SDK documentation alone is not an executed/reference-generated image.',
            },
            {
                'id': 'existing_pid27_trace',
                'required_fields': [
                    'capture provenance',
                    'device and application identity',
                    'raw request/response bytes',
                    'PID27 Description',
                    'object/start/count',
                    'Loading/Loaded observations',
                    'before/after MCB readback',
                ],
                'reason': 'An already existing authorized ETS trace could establish actual wire payload handling.',
            },
            {
                'id': 'crc_authority',
                'required_fields': [
                    'vendor/profile or corrected normative CRC parameters',
                    'known input bytes and expected CRC',
                    'scope/version',
                    'mutable-segment policy',
                ],
                'reason': 'Empirical CRC matches do not resolve the conflicting normative example/parameters.',
            },
        ],
        'new_device_download_authorized': False,
        'manufacturer_or_sdk_execution_authorized': False,
        'existing_capture_requested_only': True,
    }


def analyze_reference_archive(raw, *, source_archives=(), sdk_xml=None):
    image,contract = archive_input(raw)
    require(contract is not None and not image['parameters'] and not image['changes'],
            'Only an unchanged System B reference archive is supported')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        product = archive.read('product.knxprod')
    embedded = recipe_source(product,image,'embedded_product')
    require(embedded['status']=='found', 'Ambiguous embedded reference application')
    recipe = embedded['applications'][0]['pid27_recipe']
    compiled = [op for op in image['bound_load_plan']['operations']
                if op['operation']=='LdCtrlWriteProp' and op['property_request']['property_id']==27]
    require(len(recipe)==len(compiled)==8, 'Unexpected bounded PID27 recipe shape')
    observations = crc_observations(image)
    writes = []
    for source,op in zip(recipe,compiled,strict=True):
        request = op['property_request']
        raw_data = bytes.fromhex(source['InlineData'])
        require(raw_data==bytes.fromhex(op['inline_data_hex']), 'Compiler changed source recipe bytes')
        matches = [
            r
            for r in observations
            if (r['object_index'], r['element']) == (request['object_index'], request['start_index'])
        ]
        require(len(matches)==1, 'Recipe/MCB element mapping unresolved')
        captured = bytes.fromhex(matches[0]['capture_hex'])
        prefix = 0
        for a,b in zip(raw_data,captured):
            if a!=b: break
            prefix += 1
        writes.append({'operation_index':op['index'],'source_attributes':source,
            'compiled_request':request,'inline_data_hex':raw_data.hex(),'inline_bytes':len(raw_data),
            'captured_element_bytes':len(captured),'matching_initial_bytes':prefix,
            'length_and_access_prefix_matches':raw_data[:6]==captured[:6],
            'unexplained_recipe_bytes_after_prefix':raw_data[6:].hex(),
            'byte_conversion_proven':False})
    sources = [embedded]
    for path in source_archives:
        path = Path(path)
        source = recipe_source(path.read_bytes(),image,str(path))
        source['same_pid27_recipe_attributes'] = (
            source['status'] == 'found' and source['applications'][0]['pid27_recipe'] == recipe
        )
        source['whole_application_equivalence_proven'] = False
        sources.append(source)
    counts = {
        name: sum(name in row['matching_hypotheses'] for row in observations) for name in ('init_ffff', 'init_1d0f')
    }
    return {
        'format': 'knxplain-reference-evidence',
        'version': 1,
        'address': image['address'],
        'archive_sha256': digest(raw),
        'image_sha256': image['sha256'],
        'snapshot_sha256': image['snapshot_sha256'],
        'status': 'reference_incomplete',
        'sources': sources,
        'pid27_recipe_comparison': writes,
        'mcb_crc_observations': observations,
        'crc_match_counts': counts,
        'crc_source_conflict_resolved': False,
        'crc_test_input': {
            'ascii': '123456789',
            'init_ffff': f'{binascii.crc_hqx(b"123456789", 0xFFFF):04x}',
            'init_1d0f': f'{binascii.crc_hqx(b"123456789", 0x1D0F):04x}',
        },
        'sdk': sdk_evidence(sdk_xml)
        if sdk_xml is not None
        else {'status': 'not_supplied', 'execution_performed': False},
        'reference_requirements': reference_requirements(image),
        'selected_execution_crc': None,
        'prepared_pid27_write_bytes': None,
        'download_ready': False,
        'restore_ready': False,
        'written': False,
        'spec_conformant': False,
        'limitations': [
            'Archived local capture is not remote attestation or current device state.',
            'Table bytes are reconstructed from captured properties; this is not an independent table-memory read.',
            'MCB_CONTIGUOUS_LAYOUT assumes table order and contiguous ranges; CRC matches do not prove PID7 '
            'addressing.',
            'CRC matches are competing empirical hypotheses, not an authorized algorithm switch.',
            'Matching recipe attributes do not prove whole-application or ETS execution equivalence.',
        ],
    }
