"""Source-bound System-B archive execution beyond the Schneider fixture.

Only local model adapters are accepted. The raw v5 source plan stays intact;
explicit execution preparation resolves message-only errors and a proven
absent AP2. Product identities are prepared by the proven ETS resource rule;
captured versions never supply a replacement for a product identifier.
"""
from dataclasses import dataclass
import io
import json
import zipfile

from knxplain.products.application import Application
from knxplain.configuration.archive import verify_archive
from knxplain.configuration.image import build_image, digest
from knxplain.downloads.engine import require
from knxplain.downloads.execution_profile import execution_model
from knxplain.downloads.typed_contract import STANDARD_CONFIGURATION_PROPERTIES, typed_contract
from knxplain.downloads.selection import product_context
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.transport import _CemiPeerCore


@dataclass(frozen=True)
class SystemBExecution:
    archive:bytes
    parameters:tuple=()
    memory_mapped=False
    native_profile_kind='system_b'
    coupled_lsms=None
    device_control=True  # Device Control PID 14 of object 0 carries the Memory Verify Mode

    def source(self):
        verify_archive(self.archive)
        with zipfile.ZipFile(io.BytesIO(self.archive)) as outer:
            original=json.loads(outer.read('offline-image.json'))
            with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
                app=Application.from_archive(product,original['application'])
        require(execution_model(app)=='SystemB','System-B execution requires SystemB')
        return app,original

    def candidate(self):
        app,original=self.source()
        image = build_image(
            app,
            original['source_snapshot'],
            dict(self.parameters),
            address=original['address'],
            product_sha256=original['product_sha256'],
            load_context=original.get('load_context'),
            table_configuration=original.get('table_configuration'),
        )
        require(
            not image['bound_load_plan']['blockers'],
            'Native recipe remains blocked: ' + str(image['bound_load_plan']['blockers']),
        )
        image['sha256']=digest({k:v for k,v in image.items() if k!='sha256'})
        return image

    def contract(self):
        app,_=self.source()
        return typed_contract(app,self.candidate())

    def validate(self,image,adapter,contract):
        from knxplain.simulation.adapter.system_b import SystemBAdapter,SystemBCemiAdapter
        require(type(adapter) in {SystemBAdapter,SystemBCemiAdapter}
                and type(adapter.device) is SystemBDevice,'Only local native System-B adapters accepted')
        require(
            adapter.device.archive == self.archive and image == self.candidate() and contract == self.contract(),
            'Native candidate/context mismatch',
        )
        return self.expected_identity()

    def expected_identity(self):
        """Mask and program of the selected product. The actual response is compared with it before Unload;
        the device fixture is not the authority for its own expected identity."""
        app,_=self.source()
        program = (
            int(app.id.split('_', 1)[0][2:], 16).to_bytes(2, 'big')
            + int(app.program.get('ApplicationNumber')).to_bytes(2, 'big')
            + bytes([int(app.program.get('ApplicationVersion'))])
        )
        return app.mask_version.to_bytes(2,'big')+program

    async def event(self,engine,op):
        event=op['load_event'];ref=int(op['attributes']['LsmIdx'])
        return await engine.call(
            'LoadEvent',
            object_index=engine.objects[ref],
            property_id=5,
            start_index=1,
            count=1,
            data=bytes.fromhex(event['data_hex']),
        )

    async def state(self,engine,obj):return await engine.prop(obj,5)

    async def load_data(self,engine,index):return None

    def snapshot_regions(self,source,expected):
        """Captured memory bytes compared before and after a job: (address, size, data_hex), sorted."""
        from knxplain.configuration.captured_regions import memory_regions
        return memory_regions(source,('segments','table_segments'))

    def check_group_objects(self,snapshot,expected):
        """Only the offline job compares the System-B group object table (OfflineSystemBExecution)."""

    def difference_baseline(self,snapshot,*,device_id):
        return None


class SystemBDevice(SimulatedSystemBDevice):
    """The device model of one product, derived from its product data, load plan and capture.

    Full and partial downloads of every supported System B profile use it. Nothing in it names a device.
    Product data name profile references; `object_indices` places them at other runtime indexes (IO list).
    """

    def __init__(self,context,*,object_indices=None):
        self.archive=context.archive
        _,original=context.source()
        self.original=original
        super().__init__(bases={ref:ref*0x10000 for ref in range(1,6)},object_indices=object_indices)
        self._captured_objects(original['source_snapshot'].get('io_list'))
        p=original['source_snapshot']['program']
        program=p['manufacturer'].to_bytes(2,'big')+p['number'].to_bytes(2,'big')+bytes([p['version']])
        self.mask_version=int(original['source_snapshot']['mask'],16)
        self.identity=self.mask_version.to_bytes(2,'big')+program
        self.properties[self.runtime(4),13,1]=program
        app,_=context.source()
        expected=product_context(app).get('expected_ap2')
        self.properties[self.runtime(5), 13, 1] = (
            expected['manufacturer'].to_bytes(2, 'big')
            + expected['number'].to_bytes(2, 'big')
            + bytes([expected['version']])
            if expected
            else bytes(5)
        )
        self.properties[0,12,1]=p['manufacturer'].to_bytes(2,'big')
        self.descriptions[0,12]=(4,False,1,255)
        self.standard={(self.runtime(ref),pid) for ref,pid in STANDARD_CONFIGURATION_PROPERTIES}
        for (ref,pid),typ in context.contract()['properties'].items():
            if (ref,pid) in STANDARD_CONFIGURATION_PROPERTIES:
                self.descriptions[self.runtime(ref),pid]=(typ['pdt'],True,1,255)
                self.properties[self.runtime(ref),pid,1]=bytes(typ['width'])
        self._model_mcb(context.candidate()['bound_load_plan'],original)

    def _captured_objects(self,io_list):
        """Manufacturer objects behind the mask's standard objects (1.1.11: type 50002 at index 6) come from the
        captured IO list. They answer their object type only; nothing else of them was captured."""
        model=[self.object_types[i] for i in range(len(self.object_types))]
        if io_list and len(io_list)>len(model) and io_list[:len(model)]==model:
            self.object_types.update({index:kind for index,kind in enumerate(io_list) if index>=len(model)})
            pdt,writable,_,level=self.descriptions[0,71]
            self.descriptions[0,71]=(pdt,writable,len(self.object_types),level)

    def runtime(self,ref):
        """The runtime index of a profile reference; the device object 0 never moves."""
        return self.object_indices.get(ref,ref)

    def _model_mcb(self,plan,original):
        for op in plan['operations']:
            if op['operation']=='LdCtrlWriteProp' and op['attributes'].get('PropId')=='27':
                obj=self.runtime(int(op['attributes']['ObjIdx']))
                current=self.descriptions.get((obj,27),(24,True,1,255))  # AP2 has no PID 27 before its recipe
                self.descriptions[obj, 27] = (
                    current[0],
                    current[1],
                    max(current[2], int(op['attributes'].get('StartElement', 1))),
                    current[3],
                )
            if op['operation']=='LdCtrlLoadImageProp' and op['property_request']['property_id']==27:
                ref=op['property_request']['object_index']
                obj=self.runtime(ref)
                if obj in self.table_objects or any(
                    o['operation'] == 'LdCtrlWriteProp'
                    and o.get('property_request', {}).get('object_index') == ref
                    and o.get('property_request', {}).get('property_id') == 27
                    for o in plan['operations']
                ):continue
                stamps=[s['before'] for s in original.get('load_properties',[])
                        if s['before'].get('object_reference',s['before']['object_index'])==ref
                        and s['before']['property_id']==27 and s['before']==s['after']]
                require(len(stamps)==1,'Missing stable native MCB descriptor fixture')
                data=bytes.fromhex(stamps[0]['data_hex'])
                require(len(data)==8*stamps[0]['count'],'Invalid native MCB fixture width')
                self.descriptions[obj,27]=(24,False,stamps[0]['count'],255)
                for n in range(stamps[0]['count']):self.properties[obj,27,n+1]=data[n*8:n*8+6]+bytes(2)

    def _dispatch(self,request):
        if request['service']=='Identity':
            require(self.connected,'Native model not connected')
            return self.mask_version.to_bytes(2,'big')+self.properties[self.runtime(4),13,1]
        key=(request.get('object_index'),request.get('property_id'))
        if request['service'] in {'ReadProperty','WriteProperty'} and key in self.standard:
            require(self.connected,'Native model not connected')
            desc=self._authorize(*key,request['start_index'],request['count'],request['service']=='WriteProperty')
            if request['service']=='WriteProperty':
                require(
                    request['start_index'] == request['count'] == 1 and len(request['data']) == desc.width,
                    'Invalid standard property write',
                )
                require(
                    all(self.states[self.runtime(i)] == 2 for i in (4, 5)),
                    'Configuration property write outside application Loading',
                )
                self.properties[*key,1]=request['data']
            return b'\0\x01' if request['start_index']==0 else self.properties[*key,1]
        return super()._dispatch(request)

    def _complete_mcb(self,obj):
        if obj not in self.table_objects and not any(key[:2]==(obj,27) for key in self.properties):
            return  # No host-visible MCB recipe or stamp is declared for this resource.
        return super()._complete_mcb(obj)


class SystemBCemiLink(_CemiPeerCore):
    def __init__(self,device):
        require(type(device) is SystemBDevice,'Only local native System-B peer accepted')
        super().__init__(device)
