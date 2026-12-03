"""MV-1013: 1.3; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x1013
DEFINITION_ID = 'MV-1013'
FAMILY = 'system1'
MANAGEMENT_MODEL = 'Bcu1'
MEDIUM = 'MT-1'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-1013" MaskVersion="4115" Name="1.3" '
    r'ManagementModel="Bcu1" MediumTypeRefId="MT-1">'
    "\n"
    r'''  <ns0:DownwardCompatibleMasks>
    <ns0:DownwardCompatibleMask RefId="MV-0010" />
    <ns0:DownwardCompatibleMask RefId="MV-0011" />
    <ns0:DownwardCompatibleMask RefId="MV-0012" />
    <ns0:DownwardCompatibleMask RefId="MV-1011" />
    <ns0:DownwardCompatibleMask RefId="MV-1012" />
  </ns0:DownwardCompatibleMasks>
  <ns0:MaskEntries>
    <ns0:MaskEntry Id="MV-1013_ME-U.5FSetTMx" Name="U_SetTMx" Address="15663" />
    <ns0:MaskEntry Id="MV-1013_ME-AllocBuf" Name="AllocBuf" Address="15759" />
    <ns0:MaskEntry Id="MV-1013_ME-PopBuf" Name="PopBuf" Address="15762" />
    <ns0:MaskEntry Id="MV-1013_ME-FreeBuf" Name="FreeBuf" Address="15756" />
    <ns0:MaskEntry Id="MV-1013_ME-shlA4" Name="shlA4" Address="15714" />
    <ns0:MaskEntry Id="MV-1013_ME-shlA5" Name="shlA5" Address="15711" />
    <ns0:MaskEntry Id="MV-1013_ME-shlA6" Name="shlA6" Address="15708" />
    <ns0:MaskEntry Id="MV-1013_ME-shlA7" Name="shlA7" Address="15705" />
    <ns0:MaskEntry Id="MV-1013_ME-shrA4" Name="shrA4" Address="15702" />
    <ns0:MaskEntry Id="MV-1013_ME-shrA5" Name="shrA5" Address="15699" />
    <ns0:MaskEntry Id="MV-1013_ME-shrA6" Name="shrA6" Address="15696" />
    <ns0:MaskEntry Id="MV-1013_ME-shrA7" Name="shrA7" Address="15693" />
    <ns0:MaskEntry Id="MV-1013_ME-divDE.5FBC" Name="divDE_BC" Address="15747" />
    <ns0:MaskEntry Id="MV-1013_ME-multDE.5FFG" Name="multDE_FG" Address="15744" />
    <ns0:MaskEntry Id="MV-1013_ME-TM.5FGetFlg" Name="TM_GetFlg" Address="15645" />
    <ns0:MaskEntry Id="MV-1013_ME-TM.5FLoad" Name="TM_Load" Address="15642" />
    <ns0:MaskEntry Id="MV-1013_ME-EEsetChecksum" Name="EEsetChecksum" Address="15621" />
    <ns0:MaskEntry Id="MV-1013_ME-EEwrite" Name="EEwrite" Address="15624" />
    <ns0:MaskEntry Id="MV-1013_ME-S.5FAstShift" Name="S_AstShift" Address="15678" />
    <ns0:MaskEntry Id="MV-1013_ME-S.5FLAstShift" Name="S_LAstShift" Address="15675" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5Fdeb10" Name="U_deb10" Address="15651" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5Fdeb30" Name="U_deb30" Address="15648" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5Fdebounce" Name="U_debounce" Address="15654" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FDelay" Name="U_Delay" Address="15618" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FdelMsgs" Name="U_delMsgs" Address="15753" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FflagsGet" Name="U_flagsGet" Address="15636" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FflagsSet" Name="U_flagsSet" Address="15633" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FGetTM" Name="U_GetTM" Address="15660" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FGetTMx" Name="U_GetTMx" Address="15657" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FioAST" Name="U_ioAST" Address="15669" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5Fmap" Name="U_map" Address="15750" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FreadAD" Name="U_readAD" Address="15672" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FSetTM" Name="U_SetTM" Address="15666" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FGetBit" Name="U_GetBit" Address="15684" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FSetBit" Name="U_SetBit" Address="15687" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FtestObj" Name="U_testObj" Address="15639" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FtransRequest" Name="U_transRequest" Address="15630" />
    <ns0:MaskEntry Id="MV-1013_ME-rolA1" Name="rolA1" Address="15735" />
    <ns0:MaskEntry Id="MV-1013_ME-rolA2" Name="rolA2" Address="15732" />
    <ns0:MaskEntry Id="MV-1013_ME-rolA3" Name="rolA3" Address="15729" />
    <ns0:MaskEntry Id="MV-1013_ME-rolA4" Name="rolA4" Address="15726" />
    <ns0:MaskEntry Id="MV-1013_ME-rolA7" Name="rolA7" Address="15723" />
    <ns0:MaskEntry Id="MV-1013_ME-U.5FSerialShift" Name="U_SerialShift" Address="15681" />
    <ns0:MaskEntry Id="MV-1013_ME-OR.5FTAB" Name="OR_TAB" Address="32" />
    <ns0:MaskEntry Id="MV-1013_ME-AND.5FTAB" Name="AND_TAB" Address="40" />
    <ns0:MaskEntry Id="MV-1013_ME-shlBC" Name="shlBC" Address="15738" />
    <ns0:MaskEntry Id="MV-1013_ME-shrBC" Name="shrBC" Address="15741" />
  </ns0:MaskEntries>
  <ns0:HawkConfigurationData>
    <ns0:Features>
      <ns0:Feature Name="MaxIndividualAddress" Value="32767" />
      <ns0:Feature Name="MaxGroupAddress" Value="32767" />
    </ns0:Features>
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
        <ns0:ResourceType Length="1" Flavour="AddressTable_Bcu1PL" />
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
        <ns0:ResourceType Length="1" Flavour="GroupObjectTable_Bcu1PL" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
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
      <ns0:Resource Name="ReConfig" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="257" />
        <ns0:ResourceType Length="1" Flavour="ReConfig_Bcu1PL" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="Sensitivity" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="257" />
        <ns0:ResourceType Length="1" Flavour="Sensitivity_Bcu1PL" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="FrequencyChannel" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="257" />
        <ns0:ResourceType Length="1" Flavour="FrequencyChannel_Bcu1PL" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="IndividualAddress" Access="local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="279" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="DomainAddress" Access="local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="258" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="DomainAddress" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="258" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Configuration" Write="None" />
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
        <ns0:LdCtrlWriteMem Address="256" Size="2" Verify="true" />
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
