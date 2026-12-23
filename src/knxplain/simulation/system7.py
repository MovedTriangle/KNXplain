"""Native 070nh memory-mapped load-control rehearsal, exclusively local.

Management Procedures v02.01.02 §3.31.2: eleven control bytes at0104h,
state at B6E9h+type; Verify Mode must not be used. The profile resource's
capacity12 does not change the specified eleven-byte write length.
"""
import copy
from dataclasses import dataclass
from functools import cached_property
import io
import json
import zipfile
from contextlib import asynccontextmanager
from types import SimpleNamespace
from xknx.telegram import apci
from xknx.profile.const import PropertyDataType

from knxplain.products.application import Application, _child, _children
from knxplain.diagnostics.archive_rehearsal import ArchiveMemory
from knxplain.downloads.markers import MARKERS
from knxplain.configuration.archive import verify_archive
from knxplain.configuration.image import build_image, digest
from knxplain.downloads.engine import require
from knxplain.downloads.resources import write_mask
from knxplain.downloads.execution_profile import execution_model
from knxplain.downloads.mask_features import M112_CONTROL, M112_STATUS_BASE, m112_status_type
from knxplain.i18n import t
from knxplain.transport import apdu as wire
from knxplain.configuration.crc import crc16_ccitt_false
from knxplain.simulation.transport import _CemiPeerCore


def unknown_description_text():
    """One text for the raise and the check of it, so they match in every language."""
    return t("Unknown model property description")


def memory_control(event,kind):
    if type(event) is not bytes or len(event)!=10 or type(kind) is not int or kind not in {1,2,3,4}:
        raise ValueError(t("Invalid System7 event"))
    if event[0] not in {1,2,3,4}:raise ValueError(t("Unsupported System7 event"))
    if event[0]==3:
        return bytes([kind<<4|3,event[1],0])+event[2:]
    if any(event[1:]):raise ValueError(t("Reserved System7 event data"))
    return bytes([kind<<4|event[0]])+bytes(10)


def _control_location(resource,kind,suffix):
    """'memory' for the M112 control byte block at 0104h/status B6E9h+type, 'property' for PID 5 of object type."""
    location,typ=_child(resource,'Location'),_child(resource,'ResourceType')
    flavour=typ.get('Flavour') if typ is not None else None
    if location is None:return None
    if suffix=='LoadStatus' and m112_status_type(resource)==kind:return 'memory'
    if (suffix=='LoadControl' and flavour=='LoadControl_M112' and location.get('AddressSpace')=='StandardMemory'
            and int(location.get('StartAddress'))==M112_CONTROL):
        return 'memory'
    if (flavour=='LoadControl_Bcu2' and location.get('AddressSpace')=='SystemProperty'
            and location.get('InterfaceObjectRef')==str(kind) and location.get('PropertyID')=='5'):
        return 'property'
    return None


def mask_configuration(app):
    """The one current HawkConfigurationData of the mask file."""
    configs=[c for c in _children(app.mask_definition,'HawkConfigurationData') if c.get('LegacyVersion') is None]
    if len(configs)!=1:raise ValueError(t("Ambiguous System7 configuration"))
    return configs[0]


def control_space(app):
    """How the mask file addresses the three System 7 load state machines; one space for all of them."""
    resources=_children(_child(mask_configuration(app),'Resources'),'Resource')
    spaces=set()
    for kind,name in [(1,'GroupAddressTable'),(2,'GroupAssociationTable'),(3,'Application')]:
        for suffix in ('LoadControl','LoadStatus'):
            nodes=[r for r in resources if r.get('Name')==name+suffix and 'remote' in r.get('Access','').split()]
            spaces.add(_control_location(nodes[0],kind,suffix) if len(nodes)==1 else None)
    if len(spaces)!=1 or None in spaces:raise ValueError(t("Unverified System7 control/status resource"))
    return spaces.pop()


@dataclass(frozen=True)
class System7Execution:
    archive:bytes
    parameters:tuple=()
    load_context_json:str=''
    MODEL='BimM112'  # ManagementModel of the mask file; System 2 reuses this execution with 'Bcu2'
    SNAPSHOT_KINDS=('segments','table_segments')
    coupled_lsms=None  # LSMs completed by another LSM's LoadCompleted; only the simulated BCU2 declares them
    device_control=True  # Device Control PID 14 of object 0 carries the Memory Verify Mode; BCU1 has no properties

    def source(self):
        verify_archive(self.archive)
        with zipfile.ZipFile(io.BytesIO(self.archive)) as outer:
            original=json.loads(outer.read('offline-image.json'))
            with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
                app=Application.from_archive(product,original['application'])
        if execution_model(app) != self.MODEL:raise ValueError(f'{type(self).__name__} requires {self.MODEL}')
        self.check_controls(app)
        return app,original

    def check_controls(self,app):
        """The mask file must address the load state machines in one verified space."""
        control_space(app)

    def local_types(self):
        """Device model class and accepted local adapter classes of this execution."""
        from knxplain.simulation.adapter.system7 import System7Adapter,System7CemiAdapter
        return System7Device,(System7Adapter,System7CemiAdapter)

    def snapshot_regions(self,source,expected):
        """Captured memory bytes compared before and after a job: (address, size, data_hex), sorted."""
        from knxplain.configuration.captured_regions import memory_regions
        return memory_regions(source,self.SNAPSHOT_KINDS)

    def check_group_objects(self,snapshot,expected):
        """Memory families compare their group object table as captured memory above."""

    def difference_baseline(self,snapshot,*,device_id):
        """Only System B keeps a difference baseline after an offline readback."""
        return None

    @cached_property
    def memory_mapped(self):
        """Memory-mapped M112 controls (0700, 0701, 0705, 5705) or property load controls (2705), per mask file."""
        return control_space(self.source()[0])=='memory'

    @property
    def native_profile_kind(self):
        return 'memory_mapped_m112' if self.memory_mapped else 'm112_property_lsms'

    def candidate(self):
        app,original=self.source()
        image = build_image(
            app,
            original['source_snapshot'],
            dict(self.parameters),
            address=original['address'],
            product_sha256=original['product_sha256'],
            load_context=json.loads(self.load_context_json) if self.load_context_json else original.get('load_context'),
            table_configuration=original.get('table_configuration'),
        )
        if image['bound_load_plan']['blockers']:
            raise ValueError(
                t("Native System7 recipe remains blocked: {blockers}", blockers=image['bound_load_plan']['blockers'])
            )
        image['sha256']=digest({k:v for k,v in image.items() if k!='sha256'})
        return image

    def contract(self):
        app,_=self.source()
        properties={(r,1):{'pdt':4,'width':2} for r in range(4)}
        for op in self.candidate()['bound_load_plan']['operations']:
            r=op.get('property_request',op.get('task_context_request',{}))
            if r:
                key=r['object_index'],r['property_id']
                expected={78:(22,6),27:(24,8),13:(21,5)}.get(r['property_id'])
                require(expected is not None,'Unsupported System7 property resource')
                properties[key]={'pdt':expected[0],'width':expected[1]}
        if not self.memory_mapped:
            properties.update({(ref,5):{'pdt':0,'width':1} for ref in (1,2,3)})
        return {'types':{0:0,1:1,2:2,3:3},'lsms':[1,2,3],
            'properties':properties,
            'master_data_sha256':app.master_data_sha256}

    def validate(self,image,adapter,contract):
        device,adapters=self.local_types()
        require(type(adapter) in adapters and type(adapter.device) is device,'Only local System7 adapter supported')
        require(
            adapter.device.archive == self.archive and image == self.candidate() and contract == self.contract(),
            'System7 candidate/context mismatch',
        )
        app,_=self.source()
        p=image['source_snapshot']['program']
        return (
            app.mask_version.to_bytes(2, 'big')
            + p['manufacturer'].to_bytes(2, 'big')
            + p['number'].to_bytes(2, 'big')
            + bytes([p['version']])
        )

    async def event(self,engine,op):
        attrs=op.get('prepared_attributes',op['attributes'])
        ref=int(attrs['LsmIdx'])
        event=engine.runtime_task_events.get(op['index'],op.get('prepared_load_event',op.get('load_event')))
        require(event is not None,'Missing System7 event encoding')
        if not self.memory_mapped:
            return await engine.call('LoadEvent',object_index=engine.objects[ref],property_id=5,start_index=1,count=1,
                                     data=bytes.fromhex(event['data_hex']))
        raw=memory_control(bytes.fromhex(event['data_hex']),engine.contract['types'][ref])
        await engine.call('MemoryWrite',b'',address=M112_CONTROL,count=11,data=raw)
        return await self.state(engine,engine.objects[ref])

    async def state(self,engine,obj):
        if not self.memory_mapped:return await engine.prop(obj,5)
        ref=next(r for r,o in engine.objects.items() if o==obj)
        return await engine.call('MemoryRead',address=M112_STATUS_BASE+engine.contract['types'][ref],count=1)

    async def load_data(self,engine,index):
        for transfer in engine.image['bound_load_plan']['absolute_transfers']:
            if transfer['before_operation']!=index:continue
            raw=bytes.fromhex(transfer['data_hex']);mask=write_mask(transfer, len(raw))
            offset=0
            while offset<len(raw):
                end=min(len(raw),offset+6,offset+engine.capacity.memory_chunk_size('MemoryWrite'))
                request={'service':'MemoryWrite','address':transfer['address']+offset,'count':end-offset,
                         'data_hex':raw[offset:end].hex(),'write_mask_hex':mask[offset:end].hex()}
                engine.absolute_requests.extend(
                    await engine.write_masked_memory(request, option=transfer.get('write_option', 1))
                )
                offset=end

    async def prepare_online(self,engine):
        from knxplain.products.compatibility import manufacturers_compatible
        app,_=self.source()
        for op in engine.image['bound_load_plan']['operations']:
            request=op.get('task_context_request')
            if not request:continue
            observed=await engine.prop(engine.objects[request['object_index']],13)
            require(len(observed)==5,'Online task identity must contain five bytes')
            require(
                manufacturers_compatible(
                    app, int.from_bytes(engine.identity[2:4], 'big'), int.from_bytes(observed[:2], 'big')
                ),
                'Online task manufacturer is incompatible with selected product',
            )
            expected=op.get('expected_online_task_identity_hex')
            require(expected is None or observed.hex()==expected,'Supplied online task context is stale')
            event = copy.deepcopy(op['prepared_load_event'])
            data = bytearray.fromhex(event['data_hex'])
            data[5:7] = observed[:2]
            event['data_hex'] = data.hex()
            engine.runtime_task_events[op['index']]=event
            engine.report.setdefault('online_task_context', []).append(
                {
                    'operation_index': op['index'],
                    'data_hex': observed.hex(),
                    'fresh_model_read': True,
                    'compatibility_authority': 'ETS CompatibilityGroup / exact manufacturer',
                    'master_data_sha256': app.master_data_sha256,
                    'product_equivalence_proven': False,
                }
            )


def _memory_resources(app,snapshot):
    """Captured values of mask resources the mask file places in standard memory (0700: ApplicationId at B6E5h,
    GroupAssociationTablePtr at B6F8h); masks with property resources have none."""
    from knxplain.downloads.load_rules import resources
    p=snapshot['program']
    values={'ApplicationId':p['manufacturer'].to_bytes(2,'big')+p['number'].to_bytes(2,'big')+bytes([p['version']])}
    result={}
    for resource in resources(app) or []:
        location,typ=_child(resource,'Location'),_child(resource,'ResourceType')
        name=resource.get('Name')
        if location is None or typ is None or location.get('AddressSpace')!='StandardMemory':continue
        # BCU2: the simple-style pointers are memory bytes the device holds itself, not LSM resources
        if 'remote' not in resource.get('Access','').split() or resource.get('MgmtStyle')=='simple':continue
        if name=='GroupAssociationTablePtr':
            values[name]=snapshot['tables']['association_location'].to_bytes(int(typ.get('Length')),'big')
        if name in values:result[int(location.get('StartAddress'))]=values[name]
    return result


def _pointer_widths(app):
    """Width of the table pointer PID 7 per object where the mask file declares it as resource (Length 2);
    objects without such a resource keep the four-byte PDT_UNSIGNED_LONG model value."""
    from knxplain.downloads.load_rules import resources
    widths={}
    for resource in resources(app) or []:
        location,typ=_child(resource,'Location'),_child(resource,'ResourceType')
        if (
            resource.get('Name') in {'GroupAddressTablePtr', 'GroupAssociationTablePtr'}
            and location is not None
            and typ is not None
            and location.get('AddressSpace') == 'SystemProperty'
            and location.get('PropertyID') == '7'
            and 'remote' in resource.get('Access', '').split()
            and typ.get('Length') in {'2', '4'}
        ):
            widths[int(location.get('InterfaceObjectRef'))]=int(typ.get('Length'))
    return widths


class System7Device:
    def __init__(self,context):
        self.archive=context.archive
        _,self.original=context.source()
        self.image=context.candidate()
        self.memory=ArchiveMemory(self.original['source_snapshot']['segments'])
        # Initial peer state is an explicit local fixture, separate from the
        # product-derived candidate and its source-of-value claims.
        snapshot=self.original['source_snapshot']
        for segment in (
            snapshot.get('table_segments', [])
            + snapshot.get('supplemental_segments', [])
            + snapshot.get('procedure_segments', [])
        ):
            for pos, value in enumerate(bytes.fromhex(segment['data_hex'])):
                self.memory.memory[segment['address'] + pos] = value
        self.states={1:1,2:1,3:1}
        self.mask_version=int(self.original['source_snapshot']['mask'],16)
        app=context.source()[0]
        self.resources=self._mask_resources(app)
        self.pointer_widths=_pointer_widths(app)
        self.property_controls=self._property_controls(app)
        self.connected=False
        self.hardware=None
        captured_hardware = [
            p
            for p in self.original['source_snapshot'].get('properties', [])
            if (p['object_index'], p['property_id']) == (0, 78)
        ]
        if len(captured_hardware)==1:
            self.hardware=bytes.fromhex(captured_hardware[0]['data_hex'])
            require(len(self.hardware)==6,'Invalid captured hardware type fixture')
        self.captured_properties = {}
        for prop in self.original['source_snapshot'].get('properties', []):
            key = prop['object_index'], prop['property_id']
            if key == (0, 78):
                continue
            require(key[1] not in {1, 5, 7, 13, 14, 27, 56, 71, 78}
                    and key not in self.captured_properties, 'Captured property conflicts with standard System7 model')
            width = PropertyDataType(prop['data_type']).size
            raw = bytes.fromhex(prop['data_hex'])
            require(width is not None and width > 0 and len(raw) == prop['count'] * width,
                    'Invalid captured property extent')
            self.captured_properties[key] = (prop['data_type'], width, prop['count'], raw)
        for op in self.image['bound_load_plan']['operations']:
            if op['operation'] == 'LdCtrlCompareProp' and self.hardware is None:
                self.hardware = bytes.fromhex(op['prepared_data_hex'])
        self.mcbs={}
        for op in self.image['bound_load_plan']['operations']:
            r=op.get('property_request',{})
            if r.get('property_id')!=27:continue
            obj=r['object_index']
            matches = [
                s['before']
                for s in self.original['load_properties']
                if s['before']['object_index'] == obj and s['before'] == s['after']
            ]
            require(len(matches)==1,'Missing stable System7 MCB descriptor fixture')
            self.mcbs[obj]=bytes.fromhex(matches[0]['data_hex'])

    def _mask_resources(self,app):
        """Captured values of the mask resources the model answers in standard memory, by address."""
        return _memory_resources(app,self.original['source_snapshot'])

    def _property_controls(self,app):
        """True if the mask file addresses the load state machines over PID 5."""
        return control_space(app)=='property'

    def _writable(self,obj,pid):
        """Write flag of a property description: only the PID 5 load controls."""
        return pid==5 and obj in self.states and self.property_controls

    def _reset_download_markers(self):
        """Firmware behavior proven on 1.1.4: the restart resets a written ETS download marker (markers.py)."""
        for marker in MARKERS:
            span=range(marker.address,marker.address+marker.size)
            if marker.application!=self.image.get('application'):continue
            if [self.memory.memory.get(p) for p in span]==list(bytes.fromhex(marker.written_hex)):
                self.memory.memory.update(zip(span,bytes.fromhex(marker.readback_hex)))

    def _lsm_object(self,lsm):
        """Device object of an image LSM; System 7 numbers them alike."""
        return lsm

    def execute(self,r):
        service=r['service']
        if service=='Connect':require(not self.connected,'Already connected');self.connected=True;return b''
        if service in {'Disconnect','Restart'}:
            if service=='Restart':
                require(all(s==1 for s in self.states.values()),'Restart before Loaded')
                self._reset_download_markers()
            self.connected=False;return b''
        require(self.connected,'System7 model not connected')
        if service=='Identity':return self.mask_version.to_bytes(2,'big')+self._program()
        if service=='Description':
            obj,pid=r['object_index'],r['property_id']
            pdt,count=self._describe(obj,pid)
            return bytes([obj,pid,1,pdt|(0x80 if self._writable(obj,pid) else 0)])+count.to_bytes(2,'big')+b'\xff'
        if service=='ReadProperty':return self._read_property(r)
        if service in {'LoadEvent','WriteProperty'}:
            require(self.property_controls,t("PID 5 load event refused for a memory load control (M112)"))
            require(r['property_id']==5 and len(r['data'])==10,'Unsupported System7 property write')
            event=r['data'];self._control(r['object_index'],event[0],event[1])
            return bytes([self.states[r['object_index']]])
        if service=='MemoryRead' and r['address'] in range(M112_STATUS_BASE+1,M112_STATUS_BASE+4):
            require(r['count']==1,'Invalid state read')
            return bytes([self.states[r['address']-M112_STATUS_BASE]])
        # Only memory-mapped load controls own 0104h; for PID 5 controls or no state machines it is plain memory
        if service=='MemoryWrite' and r['address']==M112_CONTROL and self.states and not self.property_controls:
            event=r['data'];require(len(event)==11 and event[2:3]==b'\0','Invalid System7 control size/segment ID')
            self._control(event[0]>>4,event[0]&15,event[1])
            return b''
        if service in {'MemoryRead','MemoryWrite'}:return self._memory(r)
        raise ValueError(t("Unsupported System7 service"))

    def _program(self):
        p=self.original['source_snapshot']['program']
        return p['manufacturer'].to_bytes(2,'big')+p['number'].to_bytes(2,'big')+bytes([p['version']])

    def _standard(self,obj,pid):
        """(PDT, width, raw) of the standard System 7 properties the model answers, or None."""
        if pid==1:return 4,2,obj.to_bytes(2,'big')
        if (obj,pid)==(0,71):return 4,2,bytes.fromhex('0000000100020003')
        if (obj,pid)==(0,78) and self.hardware is not None:return 22,6,self.hardware
        if pid==27 and obj in self.mcbs:return 24,8,self.mcbs[obj]
        if (obj,pid)==(0,14):return 51,1,b'\0'
        if (obj,pid)==(0,56):return 4,2,b'\0\x0f'
        if pid==5 and obj in self.states:return 0,1,bytes([self.states[obj]])
        if pid==7 and obj in {1,2}:
            key='address_location' if obj==1 else 'association_location'
            width=self.pointer_widths.get(obj,4)
            return {2:4,4:9}[width],width,self.original['source_snapshot']['tables'][key].to_bytes(width,'big')
        if (obj,pid)==(3,13):return 21,5,self._program()
        return None

    def _describe(self,obj,pid):
        standard=self._standard(obj,pid)
        if standard is not None:return standard[0],len(standard[2])//standard[1]
        if (obj,pid) in self.captured_properties:
            pdt,_,count,_=self.captured_properties[obj,pid]
            return pdt,count
        raise ValueError(unknown_description_text())

    def _read_property(self,r):
        obj,pid,start,count=(r[k] for k in ('object_index','property_id','start_index','count'))
        standard=self._standard(obj,pid)
        if standard is not None:_,width,raw=standard
        elif (obj,pid) in self.captured_properties:
            _,width,_,raw = self.captured_properties[obj,pid]
            require((start == 0 and count == 1) or (start >= 1 and count >= 1
                    and (start - 1 + count) * width <= len(raw)), 'Captured property read outside extent')
        else:raise ValueError(t("Unknown model property"))
        return (len(raw)//width).to_bytes(2,'big') if start==0 else raw[(start-1)*width:(start-1+count)*width]

    def _control(self,kind,command,segment):
        """Load state machine of one LSM (Management Procedures §3.31.2), for memory and property controls."""
        require(kind in self.states,'Unknown System7 state machine')
        if command==4:self.states[kind]=0
        elif command==1:require(self.states[kind]==0,'Load requires unload');self.states[kind]=2
        elif command==3:require(self.states[kind]==2 and segment in range(6),'Segment event outside Loading')
        elif command==2:
            require(self.states[kind]==2,'Completion outside Loading')
            if kind in self.mcbs:self.mcbs[kind]=self._completed_mcbs(kind)
            self.states[kind]=1
        else:raise ValueError(t("Unsupported System7 command"))

    def _completed_mcbs(self,kind):
        allocations=[o for o in self.image['bound_load_plan']['operations'] if o['operation']=='LdCtrlAbsSegment'
            and o['attributes'].get('LsmIdx')==str(kind) and o['attributes'].get('SegFlags')=='128']
        before=self.mcbs[kind];require(len(before)==len(allocations)*8,'System7 MCB allocation count mismatch')
        result=bytearray()
        for n,allocation in enumerate(allocations):
            a=allocation['attributes'];size=int(a['Size']);start=int(a['Address']);record=before[n*8:n*8+8]
            require(int.from_bytes(record[:4],'big')==size,'System7 MCB size mismatch')
            payload=bytes(self.memory.memory[p] for p in range(start,start+size))
            result.extend(record[:6]+crc16_ccitt_false(payload).to_bytes(2,'big'))
        return bytes(result)

    def _memory(self,r):
        if r['service']=='MemoryWrite':
            owners={self._lsm_object(t['lsm_index']) for t in self.image['bound_load_plan']['absolute_transfers']
                if t['address']<=r['address'] and r['address']+r['count']<=t['address']+t['size']}
            require(len(owners)==1 and self.states[next(iter(owners))]==2,'System7 payload outside loaded allocation')
            self.memory.memory.update({r['address']+i:b for i,b in enumerate(r['data'])})
            return b''
        if r['address'] in self.resources:
            raw=self.resources[r['address']];require(r['count']==len(raw),'Invalid mask resource read')
            return raw
        return bytes(self.memory.memory[p] for p in range(r['address'],r['address']+r['count']))

    @asynccontextmanager
    async def connection(self,address):
        require(str(address)==self.original['address'],'System7 reader address mismatch')
        self.execute({'service':'Connect'})
        try:yield _System7Reader(self)
        finally:self.execute({'service':'Disconnect'})


class _System7Reader:
    def __init__(self,device):self.device=device

    async def request(self,payload,**kwargs):
        if type(payload) is apci.DeviceDescriptorRead:reply=SimpleNamespace(descriptor=0,value=self.device.mask_version)
        elif type(payload) is apci.MemoryRead:
            raw=self.device.execute({'service':'MemoryRead','address':payload.address,'count':payload.count})
            reply=SimpleNamespace(address=payload.address,data=raw)
        elif type(payload) is apci.PropertyDescriptionRead:
            try:
                raw = self.device.execute(
                    {'service': 'Description', 'object_index': payload.object_index, 'property_id': payload.property_id}
                )
            except ValueError as error:
                if str(error) != unknown_description_text():
                    raise
                from xknx.exceptions import ManagementConnectionError

                raise ManagementConnectionError(
                    'Property absent from local System7 model'
                ) from error  # i18n-ok: technical
            reply = SimpleNamespace(
                object_index=raw[0], property_id=raw[1], type_=raw[3], max_count=int.from_bytes(raw[4:6], 'big')
            )
        elif type(payload) is apci.PropertyValueRead:
            raw = self.device.execute(
                {
                    'service': 'ReadProperty',
                    **{k: getattr(payload, k) for k in ('object_index', 'property_id', 'start_index', 'count')},
                }
            )
            reply=SimpleNamespace(data=raw,count=payload.count)
        else:raise ValueError(t("Only read payloads accepted by System7 capture bridge"))
        return SimpleNamespace(payload=reply)


class _System7Peer:
    def __init__(self,device):
        from knxplain.simulation.adapter.system7 import System7Adapter
        self.adapter=System7Adapter(device)
        self.mask_version=device.mask_version
        self.capacity=wire.APDUCapacity()

    async def exchange(self,request):
        if request['service']=='RestartModel':request={**request,'service':'Restart'}
        return await self.adapter.exchange(request)

    def close_connection(self):self.adapter.close()


class System7CemiLink(_CemiPeerCore):
    def __init__(self,device):
        require(type(device) is System7Device,'Only local System7 device accepted')
        self.model=device
        super().__init__(_System7Peer(device))
