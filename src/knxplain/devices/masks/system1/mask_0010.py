"""MV-0010: 1.0; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x0010
DEFINITION_ID = 'MV-0010'
FAMILY = 'system1'
MANAGEMENT_MODEL = 'Bcu1'
MEDIUM = 'MT-0'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-0010" MaskVersion="16" Name="1.0" '
    r'ManagementModel="Bcu1" MediumTypeRefId="MT-0">'
    "\n"
    r'''  <ns0:MaskEntries>
    <ns0:MaskEntry Id="MV-0010_ME-AllocBuf" Name="AllocBuf" Address="4458" />
    <ns0:MaskEntry Id="MV-0010_ME-PopBuf" Name="PopBuf" Address="4524" />
    <ns0:MaskEntry Id="MV-0010_ME-FreeBuf" Name="FreeBuf" Address="4492" />
    <ns0:MaskEntry Id="MV-0010_ME-shlA4" Name="shlA4" Address="2970" />
    <ns0:MaskEntry Id="MV-0010_ME-shlA5" Name="shlA5" Address="2969" />
    <ns0:MaskEntry Id="MV-0010_ME-shlA6" Name="shlA6" Address="2968" />
    <ns0:MaskEntry Id="MV-0010_ME-shlA7" Name="shlA7" Address="2967" />
    <ns0:MaskEntry Id="MV-0010_ME-shrA4" Name="shrA4" Address="3034" />
    <ns0:MaskEntry Id="MV-0010_ME-shrA5" Name="shrA5" Address="3033" />
    <ns0:MaskEntry Id="MV-0010_ME-shrA6" Name="shrA6" Address="3032" />
    <ns0:MaskEntry Id="MV-0010_ME-shrA7" Name="shrA7" Address="3031" />
    <ns0:MaskEntry Id="MV-0010_ME-divDE.5FBC" Name="divDE_BC" Address="2812" />
    <ns0:MaskEntry Id="MV-0010_ME-multDE.5FFG" Name="multDE_FG" Address="2876" />
    <ns0:MaskEntry Id="MV-0010_ME-TM.5FGetFlg" Name="TM_GetFlg" Address="3626" />
    <ns0:MaskEntry Id="MV-0010_ME-TM.5FLoad" Name="TM_Load" Address="3596" />
    <ns0:MaskEntry Id="MV-0010_ME-EEsetChecksum" Name="EEsetChecksum" Address="3165" />
    <ns0:MaskEntry Id="MV-0010_ME-EEwrite" Name="EEwrite" Address="3117" />
    <ns0:MaskEntry Id="MV-0010_ME-S.5FAstShift" Name="S_AstShift" Address="4355" />
    <ns0:MaskEntry Id="MV-0010_ME-S.5FLAstShift" Name="S_LAstShift" Address="4353" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5Fdebounce" Name="U_debounce" Address="3172" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FDelay" Name="U_Delay" Address="3547" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FdelMsgs" Name="U_delMsgs" Address="3202" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FflagsGet" Name="U_flagsGet" Address="3212" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FflagsSet" Name="U_flagsSet" Address="3220" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FGetTM" Name="U_GetTM" Address="3405" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FioAST" Name="U_ioAST" Address="3495" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5Fmap" Name="U_map" Address="3227" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FreadAD" Name="U_readAD" Address="3381" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FSetTM" Name="U_SetTM" Address="3466" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FGetBit" Name="U_GetBit" Address="3565" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FSetBit" Name="U_SetBit" Address="3577" />
    <ns0:MaskEntry Id="MV-0010_ME-U.5FtransRequest" Name="U_transRequest" Address="3473" />
  </ns0:MaskEntries>
  <ns0:HawkConfigurationData>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote local1">
        <ns0:Location AddressSpace="Constant" StartAddress="1" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceManufacturerId" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="260" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationId" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="260" />
        <ns0:ResourceType Length="4" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTable" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="278" />
        <ns0:ResourceType Length="1" Flavour="AddressTable_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTablePtr" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="273" />
        <ns0:ResourceType Length="1" Flavour="Ptr_StandardMemory100" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTable" Access="remote local1">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupAssociationTablePtr" />
        <ns0:ResourceType Length="1" Flavour="AssociationTable_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTablePtr" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="274" />
        <ns0:ResourceType Length="1" Flavour="Ptr_StandardMemory100" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTable" Access="remote local1">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupObjectTablePtr" />
        <ns0:ResourceType Length="1" Flavour="GroupObjectTable_Bcu10" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceBusVoltage" Access="remote">
        <ns0:Location AddressSpace="ADC" StartAddress="1" />
        <ns0:ResourceType Length="2" Flavour="Voltage_Adc" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DevicePeiType" Access="remote">
        <ns0:Location AddressSpace="ADC" StartAddress="4" />
        <ns0:ResourceType Length="2" Flavour="PeiType_Adc" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationPeiType" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="265" />
        <ns0:ResourceType Length="1" Flavour="PeiType_Prop" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="IndividualAddress" Access="local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="279" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="HardwareConfig1" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="268" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="RunError" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="269" />
        <ns0:ResourceType Length="1" Flavour="Runerror_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunStatus" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="96" />
        <ns0:ResourceType Length="1" Flavour="RunControl_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ProgrammingMode" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="96" />
        <ns0:ResourceType Length="1" Flavour="ProgrammingMode_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote local1">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="00" />
        <ns0:LdCtrlLoadImageMem Address="278" Size="1" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" InlineData="01" />
        <ns0:LdCtrlWriteMem Address="256" Size="1" Verify="true" />
        <ns0:LdCtrlWriteMem Address="260" Size="9" Verify="true" />
        <ns0:LdCtrlWriteMem Address="270" Size="8" Verify="true" />
        <ns0:LdCtrlWriteMem Address="281" Size="230" Verify="true" />
        <ns0:LdCtrlWriteMem Address="206" Size="9" Verify="true" InlineData="000000000000000000" />
        <ns0:LdCtrlWriteMem Address="215" Size="9" Verify="true" InlineData="000000000000000000" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="FF" />
        <ns0:LdCtrlRestart />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Unload" ProcedureSubType="all" Access="remote local1">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="00" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" InlineData="01" />
        <ns0:LdCtrlWriteMem Address="261" Size="3" Verify="true" InlineData="000000" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
    </ns0:Procedures>
    <ns0:MemorySegments>
      <ns0:MemorySegment MemoryType="EEPROM" Length="256">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="256" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
    </ns0:MemorySegments>
  </ns0:HawkConfigurationData>
</ns0:MaskVersion>'''
)
