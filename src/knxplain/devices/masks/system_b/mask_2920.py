"""MV-2920: Coupler 2920; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x2920
DEFINITION_ID = 'MV-2920'
FAMILY = 'system_b'
MANAGEMENT_MODEL = 'SystemB'
MEDIUM = 'MT-0'
OTHER_MEDIUM = 'MT-2'
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-2920" MaskVersion="10528" Name="Coupler '
    r'2920" ManagementModel="SystemB" MediumTypeRefId="MT-0" OtherMediumTypeRefId="MT-2">'
    "\n"
    r'''  <ns0:HawkConfigurationData>
    <ns0:Features>
      <ns0:Feature Name="UnloadedIndividualAddress" Value="65280" />
      <ns0:Feature Name="AuthorizeLevels" Value="4" />
      <ns0:Feature Name="PropertyMappedLsms" Value="1" />
      <ns0:Feature Name="VerifyMode" Value="1" />
      <ns0:Feature Name="InterfaceObjectDiscoveryByIoList" Value="1" />
      <ns0:Feature Name="DownloadStamp" Value="1" />
    </ns0:Features>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote">
        <ns0:Location AddressSpace="Constant" StartAddress="2" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTable" Access="remote">
'''
    r'        <ns0:Location AddressSpace="RelativeMemoryByObjectType" InterfaceObjectRef="6" Occurrence="1" '
    r'PropertyID="7" StartAddress="0" />'
    "\n"
    r'''        <ns0:ResourceType Length="8192" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ProgrammingMode" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="54" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="ProgrammingMode_Prop" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceSerialNumber" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="11" StartAddress="0" />
        <ns0:ResourceType Length="6" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="MaxApduLength" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="56" StartAddress="0" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTableLoadControl" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" Occurrence="1" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTableLoadStatus" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" Occurrence="1" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTablePtr" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" Occurrence="1" PropertyID="7" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTableUse" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" Occurrence="1" PropertyID="67" StartAddress="0" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="CouplServControl" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" Occurrence="1" PropertyID="57" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Lc_12" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="MaxRoutingApduLength" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" Occurrence="1" PropertyID="58" StartAddress="0" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceManufacturerId" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="12" StartAddress="0" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceOrderId" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="15" StartAddress="0" />
        <ns0:ResourceType Length="10" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="HardwareType" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="78" StartAddress="0" />
        <ns0:ResourceType Length="6" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="HardwareConfig1" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="78" StartAddress="0" />
        <ns0:ResourceType Length="6" Flavour="HardwareConfig_Identical" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="DomainAddress" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="19" PropertyID="56" StartAddress="0" />
        <ns0:ResourceType Length="6" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlMerge MergeId="1" />
        <ns0:LdCtrlUnload LsmIdx="0" />
        <ns0:LdCtrlMerge MergeId="2" />
        <ns0:LdCtrlLoad LsmIdx="0" />
        <ns0:LdCtrlUnload ObjType="6" Occurrence="1" />
        <ns0:LdCtrlLoad ObjType="6" Occurrence="1" />
        <ns0:LdCtrlClearLCFilterTable UseFunctionProp="true" />
        <ns0:LdCtrlRelSegment ObjType="6" Occurrence="1" Size="8192" Mode="0" Fill="0" />
        <ns0:LdCtrlWriteRelMem ObjType="6" Occurrence="1" Offset="0" Size="8192" Verify="true" />
        <ns0:LdCtrlWriteProp ObjType="6" Occurrence="1" PropId="67" InlineData="01" Verify="true" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="61" InlineData="0005" Verify="true" />
        <ns0:LdCtrlMerge MergeId="3" />
        <ns0:LdCtrlLoadCompleted ObjType="6" Occurrence="1" />
        <ns0:LdCtrlLoadCompleted LsmIdx="0" />
        <ns0:LdCtrlLoadImageProp ObjType="6" Occurrence="1" PropId="27" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="par" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlUnload LsmIdx="0" />
        <ns0:LdCtrlMerge MergeId="2" />
        <ns0:LdCtrlLoad LsmIdx="0" />
        <ns0:LdCtrlWriteProp ObjType="6" Occurrence="1" PropId="67" InlineData="01" Verify="true" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="61" InlineData="0005" Verify="true" />
        <ns0:LdCtrlMerge MergeId="3" />
        <ns0:LdCtrlLoadCompleted LsmIdx="0" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="grp" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlUnload ObjType="6" Occurrence="1" />
        <ns0:LdCtrlLoad ObjType="6" Occurrence="1" />
        <ns0:LdCtrlClearLCFilterTable UseFunctionProp="true" />
        <ns0:LdCtrlRelSegment ObjType="6" Occurrence="1" Size="8192" Mode="0" Fill="0" />
        <ns0:LdCtrlWriteRelMem ObjType="6" Occurrence="1" Offset="0" Size="8192" Verify="true" />
        <ns0:LdCtrlLoadCompleted ObjType="6" Occurrence="1" />
        <ns0:LdCtrlLoadImageProp ObjType="6" Occurrence="1" PropId="27" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="cfg" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="61" InlineData="0005" Verify="true" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Unload" ProcedureSubType="all" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlMasterReset EraseCode="7" ChannelNumber="0" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
    </ns0:Procedures>
    <ns0:InterfaceObjects>
      <ns0:InterfaceObject Index="0" ObjectType="0">
        <ns0:Property PropertyID="25" PropertyDataType="PDT_VERSION" />
        <ns0:Property PropertyID="30" PropertyDataType="PDT_UNSIGNED_INT" />
        <ns0:Property PropertyID="51" PropertyDataType="PDT_UNSIGNED_CHAR" />
        <ns0:Property PropertyID="53" PropertyDataType="PDT_UNSIGNED_CHAR" />
        <ns0:Property PropertyID="54" PropertyDataType="PDT_BITSET8" />
        <ns0:Property PropertyID="56" PropertyDataType="PDT_UNSIGNED_INT" />
        <ns0:Property PropertyID="57" PropertyDataType="PDT_UNSIGNED_CHAR" />
        <ns0:Property PropertyID="58" PropertyDataType="PDT_UNSIGNED_CHAR" />
      </ns0:InterfaceObject>
      <ns0:InterfaceObject ObjectType="6">
        <ns0:Property PropertyID="7" PropertyDataType="PDT_UNSIGNED_LONG" />
        <ns0:Property PropertyID="27" PropertyDataType="PDT_GENERIC_08" />
        <ns0:Property PropertyID="51" PropertyDataType="PDT_GENERIC_01" />
        <ns0:Property PropertyID="56" PropertyDataType="PDT_FUNCTION" />
        <ns0:Property PropertyID="57" PropertyDataType="PDT_BITSET8" />
        <ns0:Property PropertyID="58" PropertyDataType="PDT_UNSIGNED_INT" />
        <ns0:Property PropertyID="63" PropertyDataType="PDT_ENUM8" />
        <ns0:Property PropertyID="67" PropertyDataType="PDT_BINARY_INFORMATION" />
        <ns0:Property PropertyID="112" PropertyDataType="PDT_FUNCTION" />
      </ns0:InterfaceObject>
      <ns0:InterfaceObject ObjectType="19">
        <ns0:Property PropertyID="51" PropertyDataType="PDT_GENERIC_01" />
      </ns0:InterfaceObject>
    </ns0:InterfaceObjects>
  </ns0:HawkConfigurationData>
</ns0:MaskVersion>'''
)
