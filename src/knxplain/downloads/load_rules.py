"""ETS6.4.8718.0 control preparation, shared by the current compiler.

No executor or legacy fallback. These rules run before resource binding.
"""
import copy

from knxplain.configuration.table_formats import formatter_name
from knxplain.products.application import _child, _children, _local_name
from knxplain.downloads.selection import product_context
from knxplain.i18n import t

CONTROL_DEFAULTS={'EnableSegmentWrite':True,'EnableVerifyOnWriteDirect':False,
                  'EnableOptimisticWrite':True,'EnableMemoryAutoVerify':None}


def resources(app):
    configs=[c for c in _children(app.mask_definition,'HawkConfigurationData') if c.get('LegacyVersion') is None]
    if len(configs)>1:raise ValueError(t("The Hawk resource configuration is not unique."))
    return _children(_child(configs[0],'Resources'),'Resource') if configs else None


def identity_bytes(identity):
    return identity['manufacturer'].to_bytes(2,'big')+identity['number'].to_bytes(2,'big')+bytes([identity['version']])


def program_identity(app):
    return {'manufacturer':int(app.id.split('_',1)[0][2:],16),
            'number':int(app.program.get('ApplicationNumber')),'version':int(app.program.get('ApplicationVersion'))}


def normalize_controls(app,image,operations,*,partial_parameters=False):
    result=[];records=[];state=dict(CONTROL_DEFAULTS)
    declared=resources(app)
    empty=_system300_counts(app,image)
    acknowledge=_acknowledge_table(app,image)
    for source_index,original in enumerate(operations):
        op=copy.deepcopy(original);attrs=op['attributes'];name=op['operation']
        removed=_system300_removal(op,empty,partial_parameters) if empty is not None else None
        if removed is None and acknowledge is not None:
            removed=_acknowledge_write(op,*acknowledge)
        if removed is not None:
            records.append({'source_operation_index':source_index,**removed})
            continue
        if name=='LdCtrlSetControlVariable':
            key,value=attrs.get('Name'),attrs.get('Value')
            if key not in state or value not in {'true', 'false', '0', '1'}:
                raise ValueError(t("A load control variable is invalid."))
            state[key]=value in {'true','1'}
            records.append(
                {
                    'source_operation_index': source_index,
                    'rule': 'ets_control_variable',
                    'name': key,
                    'value': state[key],
                }
            )
            continue
        if declared is not None and name in {'LdCtrlLoad','LdCtrlTaskSegment'} and attrs.get('LsmIdx')=='5':
            matches = [
                r
                for r in declared
                if r.get('Name') == 'GroupObjectTableLoadControl' and 'remote' in r.get('Access', '').split()
            ]
            if len(matches)>1:raise ValueError(t("The load control resource of the group object table is not unique."))
            if not matches:
                records.append(
                    {
                        'source_operation_index': source_index,
                        'rule': 'ets_optional_group_object_control_absent',
                        'operation': name,
                    }
                )
                continue
        op['control_state']=dict(state)
        op['source_operation_index']=source_index
        if op.get('handlers'):
            scoped = op['handlers']
            if all(h['operation']=='OnError' and 'Ignore' in h['attributes']
                   and set(h['attributes']) <= {'Cause','MessageRef','Ignore'}
                   and h['attributes'].get('Cause') in {'CompareMismatch','ResourceNotFound'}
                   and h['attributes']['Ignore'] in {'true','false'} for h in scoped):
                nodes = [
                    n
                    for n in app.program.iter()
                    if _local_name(n.tag) == name and dict(n.attrib) == op.get('source_target', attrs)
                ]
                if len(nodes)==1 and all(not len(n) for n in nodes[0]):
                    if len({h['attributes']['Cause'] for h in scoped}) != len(scoped):
                        raise ValueError(t("An OnError cause occurs twice."))
                    op['error_policy']=[dict(h['attributes']) for h in scoped]
                    op['source_handlers']=op.pop('handlers')
        if op.get('handlers'):
            nodes = [
                n
                for n in app.program.iter()
                if _local_name(n.tag) == name and dict(n.attrib) == op.get('source_target', attrs)
            ]
            messages={}
            if len(nodes)==1 and all(not len(n) for n in nodes[0]):
                for handler in op['handlers']:
                    a=handler['attributes']
                    matches = [
                        n
                        for n in app.program.iter()
                        if _local_name(n.tag) == 'Message' and n.get('Id') == a.get('MessageRef')
                    ]
                    if (handler['operation']!='OnError' or set(a)!={'Cause','MessageRef'}
                            or a['Cause'] not in {'ResourceNotFound','CompareMismatch'} or len(matches)!=1):break
                    messages[a['Cause']]={'reference':a['MessageRef'],'text':matches[0].get('Text','')}
                else:
                    op['source_handlers']=op.pop('handlers');op['error_messages']=messages
                    records.append({'source_operation_index':source_index,'rule':'message_only_error_annotations'})
        if name in {'LdCtrlWriteProp','LdCtrlCompareProp'} and 'inline_data_hex' in op:
            count,start=int(attrs.get('Count',1)),int(attrs.get('StartElement',1))
            pid=int(attrs['PropId']);raw=bytes.fromhex(op['inline_data_hex'])
            if name=='LdCtrlCompareProp' and pid in {12,13,78}:
                size={12:2,13:5,78:6}[pid]*count
                if len(raw)<size:raise ValueError(t("The recipe of the property comparison is too short."))
                op['prepared_data_hex']=raw[:size].hex()
                if attrs.get('Mask'):
                    mask=bytes.fromhex(attrs['Mask'])
                    if len(mask)<size:raise ValueError(t("The mask of the property comparison is too short."))
                    op['prepared_mask_hex']=mask[:size].hex()
            if name=='LdCtrlWriteProp' and declared is not None and count==start==1:
                identities={}
                if any(r.get('Name') == 'ApplicationId' for r in declared):
                    identities['ApplicationId'] = program_identity(app)
                ap2=product_context(app).get('expected_ap2','unknown')
                if isinstance(ap2,dict):identities['PeiprogId']=ap2
                elif ap2 is None:identities['PeiprogId']={'manufacturer':0,'number':0,'version':0}
                matches=[]
                for r in declared:
                    if r.get('Name') not in identities or 'remote' not in r.get('Access','').split():continue
                    loc,typ=_child(r,'Location'),_child(r,'ResourceType')
                    if loc is None or typ is None or typ.get('Length')!='5' or loc.get('StartAddress','0')!='0':continue
                    reference = (
                        attrs.get('ObjIdx')
                        if loc.get('AddressSpace') == 'SystemProperty'
                        else op.get('source_target', attrs).get('ObjType')
                        if loc.get('AddressSpace') == 'SystemPropertyByObjectType'
                        else None
                    )
                    if (
                        reference is not None
                        and reference == loc.get('InterfaceObjectRef')
                        and str(pid) == loc.get('PropertyID')
                    ):
                        matches.append(identity_bytes(identities[r.get('Name')]))
                if len(matches)>1:raise ValueError(t("The program identity resource is not unique."))
                if matches:
                    if len(raw)<5:raise ValueError(t("The recipe of the program identity is too short."))
                    op['prepared_data_hex']=(matches[0]+raw[5:]).hex()
                    records.append({'source_operation_index':source_index,'rule':'ets_program_identity_resource',
                                    'recipe_hex':raw.hex(),'prepared_hex':op['prepared_data_hex']})
        result.append(op)
    if app.program.get('DynamicTableManagement')=='true' and formatter_name(app) in DYNAMIC_TABLE_BASES:
        _dynamic_tables(app,image,result,records)
    return result,records


# System 300 table WriteProp controls by (ObjType, PropId); docs/developer/configuration/communication-tables.md
# §System300
_SYSTEM300_TABLES={(1,23):'address',(2,23):'association',(9,51):'objects'}
_SYSTEM300_PARTIAL=(9,52)


def _system300_counts(app,image):
    """Element count per table key of the System 300 image; None for other formatters, {} without tables."""
    if formatter_name(app)!='System300':return None
    from knxplain.configuration.table_formats import TableBytes,formatter_for
    tables,group=image.get('tables') or {},image.get('group_object_table') or {}
    if tables.get('layout') not in {'property','property_compact'} or 'data_hex' not in group:return {}
    raw=TableBytes(bytes.fromhex(tables['address_hex']),bytes.fromhex(tables['association_hex']),
                   bytes.fromhex(group['data_hex']))
    return formatter_for(app,four_byte_associations=tables['layout']=='property').element_counts(raw)


def _system300_removal(op,counts,partial_parameters):
    """ETS System 300 ApplyCore removes the WriteProp of an empty table (S300:1556, :1609, :1477). The WriteProp of
    OT 9 PID 52 gets Count = objects (S300:1976, :1713) with PartialLoadParameters and objects (S300:1730, :1481),
    otherwise it is removed (S300:1451). Returns a removal record, else adjusts `op`."""
    if op['operation']!='LdCtrlWriteProp':return None
    target=op.get('source_target',op['attributes'])
    if 'ObjType' not in target or 'PropId' not in op['attributes']:return None
    key=(int(target['ObjType']),int(op['attributes']['PropId']))
    if counts.get(_SYSTEM300_TABLES.get(key))==0:
        return {'rule':'ets_system300_empty_table','object_type':key[0],'property_id':key[1]}
    if key!=_SYSTEM300_PARTIAL:return None
    if not partial_parameters or not counts.get('objects'):
        return {'rule':'ets_system300_partial_object_table','object_type':key[0],'property_id':key[1]}
    op['source_attributes']=dict(op['attributes']);op['attributes']['Count']=str(counts['objects'])
    return None


def _acknowledge_table(app,image):
    """System B: (object index, PID) of the mask resource GroupAcknowledgeTable and the image bitfield; None without
    resource or without captured bitfield."""
    if formatter_name(app)!='SystemB':return None
    tables=image.get('tables') or {}
    if 'acknowledge_hex' not in tables:return None
    from knxplain.devices.masks.catalog import profile_for_application
    from knxplain.devices.masks.system_b.configuration import acknowledge_property
    target=acknowledge_property(profile_for_application(app))
    return None if target is None else (target,bytes.fromhex(tables['acknowledge_hex']))


def _acknowledge_write(op,target,data):
    """ETS SystemB ApplyCore sets `Count` of the GroupAcknowledgeTable WriteProp to the bitfield bytes (SB:1369) and
    removes the control when the bitfield is empty (SB:1634). Returns a removal record, else adjusts `op`."""
    attrs=op['attributes']
    if op['operation'] != 'LdCtrlWriteProp' or (attrs.get('ObjIdx'), attrs.get('PropId')) != tuple(map(str, target)):
        return None
    if not data:
        return {'rule':'ets_system_b_acknowledge_removed','object_index':target[0],'property_id':target[1]}
    op['source_attributes']=dict(attrs);attrs['Count']=str(len(data));op['prepared_data_hex']=data.hex()
    return None


# Formatters that adjust the LSM 1/2 allocations of dynamic tables, with their address table base
# (docs/developer/configuration/communication-tables.md §System2, §System7).
# System 1 adjusts no load control. The System 2 formatter rejects inline CRC segments.
DYNAMIC_TABLE_BASES={'System7':0x4000,'System2':0x116}


def _dynamic_tables(app,image,result,records):
    """ETS moves the association table behind the rebuilt address table: AbsSegment LSM 1/2 and TaskSegment LSM 2
    follow the image tables. Only existing allocations are adjusted."""
    name=formatter_name(app);base=DYNAMIC_TABLE_BASES[name]
    allocations={ref:[o for o in result if o['operation']=='LdCtrlAbsSegment' and o['attributes'].get('LsmIdx')==ref]
                 for ref in ('1','2')}
    if not any(allocations.values()):return
    if any(len(found) != 1 for found in allocations.values()):
        raise ValueError(t("The allocation of the dynamic tables is not unique."))
    first,second=(allocations[r][0]['attributes'] for r in ('1','2'))
    if (
        int(first['Address']) != base
        or int(first['Address']) + int(first['Size']) != int(second['Address'])
        or any(a.get('MemType') != '3' or a.get('SegType') != '0' for a in (first, second))
    ):
        raise ValueError(t("The reservation of the dynamic tables is not verified."))
    tables=image.get('tables',(image.get('source_snapshot') or {}).get('tables')) or {}
    raw=bytes.fromhex(tables.get('address_hex',''))
    if not raw or not 1 <= raw[0] <= 255 or len(raw) != 1 + 2 * raw[0]:
        raise ValueError(t("The captured address table is invalid."))
    size=3+2*(raw[0]-1);address=base+size;end=int(second['Address'])+int(second['Size'])
    if not address<end<=65536:raise ValueError(t("The reservation of the dynamic tables is used up."))
    for ref,start,length in [('1',base,size),('2',address,end-address)]:
        captured = [
            s
            for s in image.get('table_segments', (image.get('source_snapshot') or {}).get('table_segments', []))
            if s['object_index'] == int(ref)
        ]
        if (
            len(captured) != 1
            or captured[0]['address'] != start
            or captured[0]['size'] != length
            or len(bytes.fromhex(captured[0]['data_hex'])) != length
        ):
            raise ValueError(t("The addresses or sizes of the captured tables do not match the expected layout."))
        op = allocations[ref][0]
        op['source_attributes'] = dict(op['attributes'])
        op['attributes'].update(Address=str(start), Size=str(length))
        records.append(
            {
                'source_operation_index': op.get('source_operation_index'),
                'rule': f'ets_{name.lower()}_dynamic_table',
                'address': start,
                'size': length,
            }
        )
    for op in result:
        if op['operation']=='LdCtrlTaskSegment' and op['attributes'].get('LsmIdx')=='2':
            op['source_attributes']=dict(op['attributes']);op['attributes']['Address']=str(address)


def memory_write_option(controls,*,verify,address_space=0,relative=False,supports_verify_mode=False):
    """WriteMem06001384 / WriteRelMem060013b4; numeric WriteOptions enum."""
    if not verify:return 0
    auto=controls['EnableMemoryAutoVerify']
    if supports_verify_mode if auto is None else auto:return 3
    if relative or address_space in {3,'SystemProperty'}:return 1
    return 2 if controls['EnableOptimisticWrite'] else 1
