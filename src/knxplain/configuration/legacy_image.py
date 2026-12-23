"""Typed, scoped ETS parameter contributions to a capture-preserving candidate.

Unknown original project values are not reconstructed from defaults. Per-field
uncertainty preserves captured bytes and is reported separately from missing
storage/invalid declarations. Explicit parameter edits still require activation.
"""
import hashlib
import re
import struct
import unicodedata
from decimal import Decimal, InvalidOperation

from xknx.dpt import DPT2ByteFloat

from knxplain.i18n import t
from knxplain.products.application import _child, _local_name
from knxplain.configuration.parameter_context import contexts, activation


def effective_parameter_policies(app,options):
    """ParameterFormatter.Apply0600106d: older programs force Background.

    ETS6: one policy for inactive
    parameters, read from DownloadInvisibleParameters; Access="None" hides a parameter in the dialog only, so an
    active hidden parameter keeps its value.
    """
    text=app.program.get('MinEtsVersion','0')
    if not re.fullmatch(r'\d+(?:\.\d+){0,3}[a-zA-Z]?',text):
        raise ValueError(t("Invalid minimum software version in the product data"))
    parts=re.sub(r'[a-zA-Z]$','',text).split('.')
    if any(not 0 <= int(p) <= 255 for p in parts):
        raise ValueError(t("Invalid minimum software version in the product data"))
    version=int(parts[0])<<24
    invisible=options.get('DownloadInvisibleParameters','DefaultValue')
    if invisible not in {'None','Background','DefaultValue'}:
        raise ValueError(t("Unknown parameter download policy"))
    if version < 0x05000000:
        return {'invisible': 'Background', 'inactive': 'Background', 'authority': 'ETS pre5 formatter branch'}
    return {'invisible':invisible,'inactive':invisible,'authority':'ETS6 formatter: DownloadInvisibleParameters'}


class ParameterContextMissing(ValueError):
    pass


COLOR = re.compile(r'#[0-9A-Fa-f]{6}')  # TypeColor (RGB, 24 bit): red, green, blue


def _encoded(field,value,*,text_encoding=None,zero_terminate=False):
    info=field['info'];bits=field['bits'];width=field['width'];kind=info['kind']
    if kind in {'integer','enum','duration'}:
        number=int(value)
        if kind=='enum':
            if str(number) not in {str(o['value']) for o in info['options']}:
                raise ValueError(t("Value outside enumeration"))
        elif not int(info['min'])<=number<=int(info['max']):raise ValueError(t("Value outside declared range"))
        return (number&((1<<bits)-1))<<(width*8-bits-field['bit_offset'])
    if kind=='float':
        try:
            number=Decimal(value)
        except InvalidOperation as error:
            raise ValueError(t("The value of a float parameter is no number.")) from error
        if not number.is_finite() or not Decimal(info['min']) <= number <= Decimal(info['max']):
            raise ValueError(t("Float outside declared range"))
        raw = (
            bytes(DPT2ByteFloat.to_knx(float(number)).value)
            if info['encoding'] == 'DPT 9'
            else struct.pack('>f', float(number))
        )
        return int.from_bytes(raw,'big')
    if field['type'] is not None and _local_name(field['type'].tag)=='TypeColor':
        if not COLOR.fullmatch(value):raise ValueError(t("A color has the form #RRGGBB"))
        return int(value[1:],16)<<(width*8-bits-field['bit_offset'])
    if field['type'] is not None and _local_name(field['type'].tag)=='TypeText':
        if text_encoding is None:raise ParameterContextMissing(t("Original project text encoding unavailable"))
        try:
            raw=value.encode(text_encoding,errors='strict')
        except UnicodeEncodeError:
            # ETS on the GVS 1.1.5: '℃' (U+2103) is written as '°C', its compatibility form (NFKC).
            try:
                raw=unicodedata.normalize('NFKC',value).encode(text_encoding,errors='strict')
            except UnicodeEncodeError as error:
                raise ValueError(t("The text cannot be stored in the text encoding of the device.")) from error
        if len(raw)+(1 if zero_terminate else 0)>width:raise ValueError(t("Encoded text exceeds declared field"))
        return int.from_bytes(raw.ljust(width,b'\0'),'big')
    raise ValueError(t("No scalar encoding for this parameter type"))


SCRIPTED={'Script','Button'}


def _hidden_constants(app,scopes):
    """Hidden (Access="None") references that no Assign, no parameter calculation (any language) and no script can
    change. The ETS project cannot edit them, so their project value, which ETS writes while they are active, is
    the reference default. A product with scripts or buttons has none."""
    if any(_local_name(node.tag) in SCRIPTED for node in app.program.iter()):return frozenset()
    changed=set()
    for scope in scopes:
        transform=scope['transform']
        for node in scope['static'].iter() if scope['static'] is not None else []:
            if _local_name(node.tag)=='ParameterCalculation':
                changed |= {
                    transform(ref.get('RefId', '')) for ref in node.iter() if _local_name(ref.tag) == 'ParameterRefRef'
                }
        for node in (scope['dynamic'].iter() if scope['dynamic'] is not None else []):
            if _local_name(node.tag)=='Assign':changed.add(transform(node.get('TargetParamRefRef','')))
    return frozenset(f['id'] for c in scopes for f in c['fields'] if f['invisible'] and f['id'] not in changed
                     and f['reference_default'] is not None)


def build_legacy_parameter_image(app,image,report):
    static = _child(app.program, 'Static')
    node = _child(static, 'Options')
    options = dict(node.attrib) if node is not None else {}
    legacy=app.program.get('PreEts4Style')=='true' or app.program.get('ConvertedFromPreEts4Data')=='true'
    applicable=legacy or any(k in options for k in ('DownloadInvisibleParameters','DownloadInactiveParameters'))
    result={'version':2,'applicable':applicable,'segments':[],'properties':[],'rules':[],'blockers':[],
            'preserved_unknowns':[],'applied_to_download':False,'device_values':False,'written':False,'complete':True,
            'parameter_semantics_complete':True}
    if not applicable:return result
    try:policies=effective_parameter_policies(app,options)
    except ValueError as error:
        result['blockers'] = [
            {'code': 'legacy_download_policy_unresolved', 'id': r['id'], 'detail': str(error)}
            for r in report['parameters']
            if r.get('memory_backed')
        ]
        result['complete']=False
        return result
    result['effective_policies']=policies
    build=_PolicyImage(app,image,report,result,options,policies)
    for field in build.fields:
        build.add(field)
    build.apply()
    return build.finish()


class _PolicyImage:
    """The ETS parameter policy contribution of one image: per field the rule, its bits and their claims."""

    def __init__(self,app,image,report,result,options,policies):
        static=_child(app.program,'Static')
        self.image,self.result,self.options,self.policies=image,result,options,policies
        scopes=contexts(app);self.known={**report['values'],**image.get('parameters',{}),
            **image.get('load_context',{}).get('load_selector_values',{})};self.states=activation(app,scopes,self.known)
        wanted={r['id'] for r in report['parameters']}
        self.constants=_hidden_constants(app,scopes)
        self.fields=[f for c in scopes for f in c['fields'] if f['id'] in wanted and f['memory_backed']]
        self.writable_properties={(int(n.get('ObjIdx')),int(n.get('PropId'))) for n in app.program.iter()
            if _local_name(n.tag)=='LdCtrlWriteProp' and n.get('ObjIdx') is not None and n.get('PropId') is not None}
        self.sources={('segment',s['id']):s for s in image.get('segments',[])}
        self.sources.update(
            {
                ('property', s['object_index'], s['property_id']): {**s, 'size': len(bytes.fromhex(s['data_hex']))}
                for s in image.get('properties', [])
            }
        )
        self.backgrounds={('segment',s['id']):s for s in image.get('manufacturer_background',{}).get('segments',[])}
        self.declarations = (
            {
                s.get('Id'): s
                for s in _child(static, 'Code')
                if _local_name(s.tag) in {'AbsoluteSegment', 'RelativeSegment'}
            }
            if _child(static, 'Code') is not None
            else {}
        )
        self.buffers={};self.claims={};self.masks={};self.uncertain={};self.actions=[]

    def block(self,code,key,**details):self.result['blockers'].append({'code':code,'id':key,**details})

    def rule(self, key, policy, rule, effect):
        self.result['rules'].append({'id': key, 'policy': policy, 'rule': rule, 'effect': effect})

    def preserve(self,field,reason):
        key=field['id'];target=field.get('target')
        if (
            target in self.sources
            and 'offset' in field
            and field['offset'] + field['width'] <= self.sources[target]['size']
        ):
            self.result['preserved_unknowns'].append(
                {
                    'id': key,
                    'reason': reason,
                    'dependencies': self.states[key]['dependencies'],
                    'source': 'unchanged_captured_bits',
                    'device_value_reconstructed': False,
                }
            )
            self.result['parameter_semantics_complete']=False
            for bit in range(field['width']*8):
                if field['mask']&(1<<bit):
                    pos=field['offset']+field['width']-1-bit//8
                    self.uncertain.setdefault((target,pos,bit%8),set()).add(key)
        else:self.block('parameter_context_missing_without_capture',key,reason=reason)

    def add(self,field):
        """Decide the field's rule, encode its bits and stage them; every other outcome is recorded."""
        if 'target' in field:
            field['mask']=((1<<field['bits'])-1)<<(field['width']*8-field['bits']-field['bit_offset'])
        decided=self.rule_for(field)
        if decided is None:return
        policy,rule=decided
        target=field['target'];offset=field['offset'];width=field['width'];bits=field['bits']
        field['mask']=((1<<bits)-1)<<(width*8-bits-field['bit_offset'])
        if target[0] == 'segment' and (
            target[1] not in self.declarations or offset + width > int(self.declarations[target[1]].get('Size', '0'))
        ):
            self.block('parameter_field_outside_segment',field['id']);return
        encoded=self.encoded(field,policy,rule)
        if encoded is not None:
            self.stage(field,*encoded,policy)

    def rule_for(self,field):
        """(policy, rule) of the field, or None after recording why it contributes nothing or stays undecided."""
        key=field['id'];parameter=field['parameter'];state=self.states[key];marker=field['module_marker']
        if marker and self.states[marker]['active'] is False and parameter.get('LegacyPatchAlways')!='true':
            self.rule(key,'None','inactive_module','no_parameter_contribution');return None
        if marker and self.states[marker]['active'] is None:
            self.preserve(field,'Module activation depends on unknown original selector');return None
        if field.get('target',())[0:1]==('property',) and field['target'][1:] not in self.writable_properties:
            self.rule(
                key,
                'None',
                'property_not_in_write_targets',
                'captured_property_preserved; no write authorization inferred',
            )
            return None
        always=parameter.get('LegacyPatchAlways','false')
        if always not in {'true','false'}:self.block('legacy_patch_always_invalid',key);return None
        if always=='true':policy='Value';rule='LegacyPatchAlways'
        elif state['active'] is None:
            self.preserve(field,'Activation depends on unknown original selector');return None
        elif state['active']:policy='Value';rule='active_parameter'
        else:
            policy = self.policies['inactive']
            rule = (
                'DownloadInvisibleParameters'
                if 'DownloadInvisibleParameters' in self.options
                else 'ETS_formatter_inactive_policy'
            )
        if policy not in {'Value','None','Background','DefaultValue'}:
            self.block('legacy_download_policy_unresolved',key);return None
        if policy=='None':
            self.rule(key,policy,rule,'no_parameter_contribution');return None
        if policy=='Background' and field.get('target') not in self.backgrounds:
            self.rule(key,policy,rule,'no_background_contribution; captured_bits_preserved');return None
        if field['union'] and policy=='DefaultValue' and not field['default_union']:
            self.rule(key,policy,rule,'not_default_union_member');return None
        if 'layout_error' in field or 'target' not in field:
            self.block('parameter_storage_context_missing',key,detail=field.get('layout_error'));return None
        return policy,rule

    def encoded(self,field,policy,rule):
        """(field bits, rule) the policy writes, or None after preserving or blocking the field."""
        key=field['id'];target=field['target'];offset=field['offset'];width=field['width']
        if policy=='Background':
            bg=self.backgrounds[target]  # rule_for returns before Background without a background
            raw=bytes.fromhex(bg['data_hex']);mask=bytes.fromhex(bg.get('mask_hex') or '00'*bg['size'])
            if offset+width>len(raw) or int.from_bytes(mask[offset:offset+width],'big')&field['mask']!=field['mask']:
                self.preserve(field,'Background does not define every field bit');return None
            return int.from_bytes(raw[offset:offset+width],'big')&field['mask'],rule
        value=field['default'] if policy=='DefaultValue' else self.known.get(key)
        if (
            value is None and policy == 'Value' and key in self.constants and target not in self.sources
        ):  # never over read bits
            value=field['reference_default'];rule='hidden_constant'
        if value is None:
            self.preserve(field,'Original active value unavailable');return None
        try:return _encoded(field,value,text_encoding=self.image.get('load_context',{}).get('text_encoding'),
            zero_terminate=self.options.get('TextParameterZeroTerminate')=='true'),rule
        except ParameterContextMissing as error:
            if key in self.image.get('parameters',{}):self.block('parameter_context_missing',key,detail=str(error))
            else:self.preserve(field,str(error))
            return None
        except (ValueError,TypeError,OverflowError) as error:
            if key not in self.image.get('parameters', {}) and policy == 'Value':
                self.preserve(field, str(error))
                return None
            self.block('legacy_parameter_value_unresolved',key,detail=str(error));return None

    def stage(self,field,encoded,rule,policy):
        """Check the source of the target and keep the field's bits with their priority for apply()."""
        key=field['id'];target=field['target']
        source=self.sources.get(target) or self.backgrounds.get(target)
        if source is None:
            self.block('legacy_segment_source_unavailable',key);return
        if field['offset']+field['width']>source['size']:self.block('legacy_field_outside_source',key);return
        if target not in self.buffers:
            self.buffers[target]=bytearray.fromhex(source['data_hex'])
            self.masks[target] = (
                bytearray(b'\xff' * source['size'])
                if target in self.sources
                else bytearray.fromhex(source.get('mask_hex') or '00' * source['size'])
            )
        priority = (
            3
            if policy == 'Value'
            else 2
            if policy == 'DefaultValue' and field['default_union']
            else 1
            if policy == 'DefaultValue'
            else 0
        )
        self.actions.append((priority,field,encoded,policy,rule))

    def apply(self):
        """Compare actual desired bits, not merely different policy names. A known active member takes precedence over
        inactive/default/background aliases."""
        for priority,field,encoded,policy,rule in sorted(self.actions,key=lambda a:-a[0]):
            target=field['target'];key=field['id'];offset=field['offset'];width=field['width']
            for bit in range(width*8):
                if field['mask']&(1<<bit):
                    self.claim(target,offset+width-1-bit//8,bit,bool(encoded&(1<<bit)),priority,key)
            self.result['rules'].append({'id':key,'policy':policy,'rule':rule,'offset':offset,'target':list(target)})

    def claim(self,target,pos,bit,value,priority,key):
        bitmask=1<<(bit%8);claim=(target,pos,bit%8)
        if claim in self.claims:
            previous=self.claims[claim]
            if previous['priority']>priority:return
            if previous['value']!=value:self.block('legacy_overlapping_parameter_conflict',key,other=previous['id'])
            return
        if claim in self.uncertain:
            old=bool(bytes.fromhex(self.sources[target]['data_hex'])[pos]&bitmask)
            if old!=value:return
        self.claims[claim]={'priority':priority,'value':value,'id':key}
        self.masks[target][pos]|=bitmask
        self.buffers[target][pos]=(self.buffers[target][pos]|bitmask) if value else (self.buffers[target][pos]&~bitmask)

    def finish(self):
        for target,buf in self.buffers.items():
            data = {
                'data_hex': buf.hex(),
                'write_mask_hex': self.masks[target].hex(),
                'size': len(buf),
                'sha256': hashlib.sha256(buf).hexdigest(),
            }
            if target[0]=='segment':self.result['segments'].append({'id':target[1],**data})
            else:self.result['properties'].append({'object_index':target[1],'property_id':target[2],**data})
        self.result['complete']=not self.result['blockers']
        return self.result


def prepare_missing_parameter_segments(app,image,report):
    static=_child(app.program,'Static');existing={s['id'] for s in image['segments']}
    prepared=build_legacy_parameter_image(app,image,report)
    declarations = (
        {s.get('Id'): s for s in _child(static, 'Code') if _local_name(s.tag) == 'AbsoluteSegment'}
        if _child(static, 'Code') is not None
        else {}
    )
    records=[];unresolved=[]
    for segment in prepared['segments']:
        sid=segment['id']
        if sid in existing or sid not in declarations:continue
        declaration=declarations[sid];mask=bytes.fromhex(segment['write_mask_hex'])
        relevant = [
            b
            for b in prepared['blockers']
            if any(
                f['id'] == b['id'] and f.get('target') == ('segment', sid) for c in contexts(app) for f in c['fields']
            )
        ]
        if relevant or len(mask)!=int(declaration.get('Size')) or any(m!=255 for m in mask):
            unresolved.append(
                {
                    'id': sid,
                    'address': int(declaration.get('Address')),
                    'size': int(declaration.get('Size')),
                    'blockers': relevant,
                }
            )
            continue
        image['segments'].append(
            {
                **segment,
                'kind': 'absolute',
                'address': int(declaration.get('Address')),
                'source': 'ets_parameter_policy',
                'device_values': False,
            }
        )
        records.append(
            {
                **segment,
                'address': int(declaration.get('Address')),
                'rules': [r for r in prepared['rules'] if r.get('target') == ['segment', sid]],
                'effective_invisible_policy': prepared['effective_policies']['invisible'],
                'device_values': False,
            }
        )
    image['parameter_segment_preparation']={'segments':records,'unresolved':unresolved}
    if records:
        image['checks']['captured_bits_preserved']=image['checks']['unrequested_bits_preserved']
        image['checks']['unrequested_bits_preserved']=False
        image['checks']['parameter_policy_derived_segments']=True


def apply_parameter_contributions(app,image,prepared):
    """Apply the complete policy before compilation; original evidence is inert."""
    if not prepared['complete']:return
    changes=[]
    for key,source in [('segments',prepared['segments']),('properties',prepared['properties'])]:
        for contribution in source:
            matches=[s for s in image[key] if (s.get('id')==contribution.get('id') if key=='segments'
                else (s['object_index'],s['property_id'])==(contribution['object_index'],contribution['property_id']))]
            if len(matches)!=1:continue
            segment = matches[0]
            before = bytes.fromhex(segment['data_hex'])
            desired = bytes.fromhex(contribution['data_hex'])
            mask = bytes.fromhex(contribution['write_mask_hex'])
            if len(before) != len(desired) or len(mask) != len(before):
                raise ValueError(t("Parameter contribution changes source extent"))
            after=bytes((a&~m)|(b&m) for a,b,m in zip(before,desired,mask))
            if before!=after:
                changes.append(
                    {
                        'kind': 'ets_parameter_policy',
                        'target': ['segment', segment['id']]
                        if key == 'segments'
                        else ['property', segment['object_index'], segment['property_id']],
                        'before_sha256': hashlib.sha256(before).hexdigest(),
                        'after_sha256': hashlib.sha256(after).hexdigest(),
                    }
                )
                segment.update(data_hex=after.hex(),sha256=hashlib.sha256(after).hexdigest())
                if key=='segments':
                    from knxplain.configuration.crc import crc16_ccitt_false
                    segment['candidate_crc16_ccitt_false']=f'{crc16_ccitt_false(after):04x}'
    if changes:
        image['changes'].extend(changes)
        image['checks']['unrequested_bits_preserved']=False
        image['checks']['captured_bits_preserved']=False
        image['checks']['parameter_policy_applied']=True
        image['blockers'].append({'code':'parameter_policy_rewrites_unrequested_bytes','items':len(changes)})
        from knxplain.configuration.image import _candidate_mcb
        captured_ids={s['id'] for s in image['source_snapshot']['segments']}
        image['candidate_mcb'] = _candidate_mcb(
            app, image['source_snapshot'], [s for s in image['segments'] if s['id'] in captured_ids]
        )
    prepared['applied_to_download']=True
