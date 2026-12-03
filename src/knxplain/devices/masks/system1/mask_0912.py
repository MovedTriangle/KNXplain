"""MV-0912: Coupler 0912; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x0912
DEFINITION_ID = 'MV-0912'
FAMILY = 'system1'
MANAGEMENT_MODEL = 'Bcu1'
MEDIUM = 'MT-0'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-0912" MaskVersion="2322" Name="Coupler '
    r'0912" ManagementModel="Bcu1" MediumTypeRefId="MT-0">'
    "\n"
    r'''  <ns0:DownwardCompatibleMasks>
    <ns0:DownwardCompatibleMask RefId="MV-0911" />
    <ns0:DownwardCompatibleMask RefId="MV-0910" />
  </ns0:DownwardCompatibleMasks>
  <ns0:HawkConfigurationData>
    <ns0:Features>
      <ns0:Feature Name="UnloadedIndividualAddress" Value="65280" />
      <ns0:Feature Name="PropertyMappedLsms" Value="1" />
      <ns0:Feature Name="AuthorizeLevels" Value="4" />
      <ns0:Feature Name="VerifyMode" Value="1" />
    </ns0:Features>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote">
        <ns0:Location AddressSpace="Constant" StartAddress="2" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTable" Access="remote">
        <ns0:Location AddressSpace="LcFilterMemory" StartAddress="512" />
        <ns0:ResourceType Length="8192" />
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
      <ns0:Resource Name="RunError" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="53" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Runerror_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTableLoadControl" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTableLoadStatus" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="MainLcConfig" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="52" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Lc_12" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="SubLcConfig" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="53" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Lc_12" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="MainLcGrpConfig" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="54" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Lc_12" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="SubLcGrpConfig" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="55" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Lc_12" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="CouplServControl" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="57" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Lc_12" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="MaxRoutingApduLength" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="58" StartAddress="0" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="LcMode" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="59" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="Lc_12" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlMerge MergeId="1" />
        <ns0:LdCtrlUnload ObjType="6" />
        <ns0:LdCtrlMerge MergeId="2" />
        <ns0:LdCtrlLoad ObjType="6" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="52" Verify="true" InlineData="77" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="53" Verify="true" InlineData="77" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="54" Verify="true" InlineData="17" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="55" Verify="true" InlineData="17" />
        <ns0:LdCtrlMerge MergeId="3" />
        <ns0:LdCtrlClearLCFilterTable UseFunctionProp="true" />
        <ns0:LdCtrlWriteMem AddressSpace="LcFilter" Address="512" Size="8192" Verify="true" />
        <ns0:LdCtrlLoadCompleted ObjType="6" />
        <ns0:LdCtrlMerge MergeId="4" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="par" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlMerge MergeId="1" />
        <ns0:LdCtrlLoad ObjType="6" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="52" Verify="true" InlineData="77" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="53" Verify="true" InlineData="77" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="54" Verify="true" InlineData="17" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="55" Verify="true" InlineData="17" />
        <ns0:LdCtrlMerge MergeId="3" />
        <ns0:LdCtrlLoadCompleted ObjType="6" />
        <ns0:LdCtrlMerge MergeId="4" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="grp" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlMerge MergeId="1" />
        <ns0:LdCtrlLoad ObjType="6" />
        <ns0:LdCtrlClearLCFilterTable UseFunctionProp="true" />
        <ns0:LdCtrlWriteMem AddressSpace="LcFilter" Address="512" Size="8192" Verify="true" />
        <ns0:LdCtrlLoadCompleted ObjType="6" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Unload" ProcedureSubType="all" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlMerge MergeId="5" />
        <ns0:LdCtrlUnload ObjType="6" />
        <ns0:LdCtrlMerge MergeId="6" />
        <ns0:LdCtrlLoad ObjType="6" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="52" Verify="true" InlineData="77" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="53" Verify="true" InlineData="77" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="54" Verify="true" InlineData="17" />
        <ns0:LdCtrlWriteProp ObjType="6" PropId="55" Verify="true" InlineData="17" />
        <ns0:LdCtrlMerge MergeId="7" />
        <ns0:LdCtrlClearLCFilterTable UseFunctionProp="true" />
        <ns0:LdCtrlLoadCompleted ObjType="6" />
        <ns0:LdCtrlUnload ObjType="6" />
        <ns0:LdCtrlMerge MergeId="8" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
    </ns0:Procedures>
    <ns0:MemorySegments>
      <ns0:MemorySegment MemoryType="EEPROM" Length="8192">
        <ns0:Location AddressSpace="LcFilterMemory" StartAddress="512" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
    </ns0:MemorySegments>
  </ns0:HawkConfigurationData>
  <ns0:HawkConfigurationData LegacyVersion="1">
    <ns0:Features>
      <ns0:Feature Name="UnloadedIndividualAddress" Value="65280" />
      <ns0:Feature Name="VerifyMode" Value="1" />
    </ns0:Features>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote">
        <ns0:Location AddressSpace="Constant" StartAddress="1" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTable" Access="remote">
        <ns0:Location AddressSpace="LcFilterMemory" StartAddress="512" />
        <ns0:ResourceType Length="3584" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ProgrammingMode" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="96" />
        <ns0:ResourceType Length="1" Flavour="ProgrammingMode_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="RunError" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="269" />
        <ns0:ResourceType Length="1" Flavour="Runerror_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="LcConfig" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="283" />
        <ns0:ResourceType Length="1" Flavour="Lc_11" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="LcGrpConfig" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="284" />
        <ns0:ResourceType Length="1" Flavour="Lc_11" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="LcError" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="282" />
        <ns0:ResourceType Length="1" Flavour="Lc_11" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="LcMode" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="281" />
        <ns0:ResourceType Length="1" Flavour="Lc_11" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="MaxRoutingApduLength" Access="remote">
        <ns0:Location AddressSpace="Property" InterfaceObjectRef="6" PropertyID="58" StartAddress="0" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="true" />
        <ns0:LdCtrlWriteMem Address="270" Size="8" Verify="true" />
        <ns0:LdCtrlWriteMem Address="282" Size="229" Verify="true" />
        <ns0:LdCtrlWriteMem AddressSpace="LcSlave" Address="270" Size="8" Verify="true" />
        <ns0:LdCtrlWriteMem AddressSpace="LcSlave" Address="282" Size="229" Verify="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="FF" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="FF" AddressSpace="LcSlave" />
        <ns0:LdCtrlClearLCFilterTable />
        <ns0:LdCtrlWriteMem AddressSpace="LcFilter" Address="512" Size="3584" Verify="true" />
        <ns0:LdCtrlDisconnect />
        <ns0:LdCtrlDelay MilliSeconds="400" />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="par" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="true" />
        <ns0:LdCtrlWriteMem Address="270" Size="8" Verify="true" />
        <ns0:LdCtrlWriteMem Address="282" Size="229" Verify="true" />
        <ns0:LdCtrlWriteMem AddressSpace="LcSlave" Address="270" Size="8" Verify="true" />
        <ns0:LdCtrlWriteMem AddressSpace="LcSlave" Address="282" Size="229" Verify="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="FF" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="FF" AddressSpace="LcSlave" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
    </ns0:Procedures>
    <ns0:MemorySegments>
      <ns0:MemorySegment MemoryType="EEPROM" Length="256">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="256" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
      <ns0:MemorySegment MemoryType="EEPROM" Length="256">
        <ns0:Location AddressSpace="LcSlaveMemory" StartAddress="256" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
      <ns0:MemorySegment MemoryType="EEPROM" Length="3584">
        <ns0:Location AddressSpace="LcFilterMemory" StartAddress="512" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
    </ns0:MemorySegments>
  </ns0:HawkConfigurationData>
</ns0:MaskVersion>'''
)
