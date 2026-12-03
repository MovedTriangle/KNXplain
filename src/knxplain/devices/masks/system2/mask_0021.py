"""MV-0021: 2.1; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x0021
DEFINITION_ID = 'MV-0021'
FAMILY = 'system2'
MANAGEMENT_MODEL = 'Bcu2'
MEDIUM = 'MT-0'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-0021" MaskVersion="33" Name="2.1" '
    r'ManagementModel="Bcu2" MediumTypeRefId="MT-0">'
    "\n"
    r'''  <ns0:DownwardCompatibleMasks>
    <ns0:DownwardCompatibleMask RefId="MV-0010" />
    <ns0:DownwardCompatibleMask RefId="MV-0011" />
    <ns0:DownwardCompatibleMask RefId="MV-0012" />
    <ns0:DownwardCompatibleMask RefId="MV-0020" />
  </ns0:DownwardCompatibleMasks>
  <ns0:MaskEntries>
    <ns0:MaskEntry Id="MV-0021_ME-AllocBuf" Name="AllocBuf" Address="20480" />
    <ns0:MaskEntry Id="MV-0021_ME-PopBuf" Name="PopBuf" Address="20483" />
    <ns0:MaskEntry Id="MV-0021_ME-FreeBuf" Name="FreeBuf" Address="20486" />
    <ns0:MaskEntry Id="MV-0021_ME-rolA1" Name="rolA1" Address="20489" />
    <ns0:MaskEntry Id="MV-0021_ME-rolA2" Name="rolA2" Address="20492" />
    <ns0:MaskEntry Id="MV-0021_ME-rolA3" Name="rolA3" Address="20495" />
    <ns0:MaskEntry Id="MV-0021_ME-rolA4" Name="rolA4" Address="20498" />
    <ns0:MaskEntry Id="MV-0021_ME-rolA7" Name="rolA7" Address="20501" />
    <ns0:MaskEntry Id="MV-0021_ME-shlA4" Name="shlA4" Address="20504" />
    <ns0:MaskEntry Id="MV-0021_ME-shlA5" Name="shlA5" Address="20507" />
    <ns0:MaskEntry Id="MV-0021_ME-shlA6" Name="shlA6" Address="20510" />
    <ns0:MaskEntry Id="MV-0021_ME-shlA7" Name="shlA7" Address="20513" />
    <ns0:MaskEntry Id="MV-0021_ME-shrA4" Name="shrA4" Address="20516" />
    <ns0:MaskEntry Id="MV-0021_ME-shrA5" Name="shrA5" Address="20519" />
    <ns0:MaskEntry Id="MV-0021_ME-shrA6" Name="shrA6" Address="20522" />
    <ns0:MaskEntry Id="MV-0021_ME-shrA7" Name="shrA7" Address="20525" />
    <ns0:MaskEntry Id="MV-0021_ME-divDE.5FBC" Name="divDE_BC" Address="20528" />
    <ns0:MaskEntry Id="MV-0021_ME-multDE.5FFG" Name="multDE_FG" Address="20531" />
    <ns0:MaskEntry Id="MV-0021_ME-TM.5FGetFlg" Name="TM_GetFlg" Address="20534" />
    <ns0:MaskEntry Id="MV-0021_ME-TM.5FLoad" Name="TM_Load" Address="20537" />
    <ns0:MaskEntry Id="MV-0021_ME-EEsetChecksum" Name="EEsetChecksum" Address="20540" />
    <ns0:MaskEntry Id="MV-0021_ME-EEwrite" Name="EEwrite" Address="20543" />
    <ns0:MaskEntry Id="MV-0021_ME-S.5FAstShift" Name="S_AstShift" Address="20546" />
    <ns0:MaskEntry Id="MV-0021_ME-S.5FLAstShift" Name="S_LAstShift" Address="20549" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FSerialShift" Name="U_SerialShift" Address="20552" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5Fdeb10" Name="U_deb10" Address="20555" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5Fdeb30" Name="U_deb30" Address="20558" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5Fdebounce" Name="U_debounce" Address="20561" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FDelay" Name="U_Delay" Address="20564" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FdelMsgs" Name="U_delMsgs" Address="20567" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FflagsGet" Name="U_flagsGet" Address="20570" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FflagsSet" Name="U_flagsSet" Address="20573" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FGetTM" Name="U_GetTM" Address="20576" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FGetTMx" Name="U_GetTMx" Address="20579" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FioAST" Name="U_ioAST" Address="20582" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5Fmap" Name="U_map" Address="20585" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FreadAD" Name="U_readAD" Address="20588" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FSetTM" Name="U_SetTM" Address="20591" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FSetTMx" Name="U_SetTMx" Address="20594" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FGetBit" Name="U_GetBit" Address="20597" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FSetBit" Name="U_SetBit" Address="20600" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FtestObj" Name="U_testObj" Address="20603" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FtransRequest" Name="U_transRequest" Address="20606" />
    <ns0:MaskEntry Id="MV-0021_ME-AL.5FSAPcallback" Name="AL_SAPcallback" Address="20609" />
    <ns0:MaskEntry Id="MV-0021_ME-FP.5FInt2Flt" Name="FP_Int2Flt" Address="20612" />
    <ns0:MaskEntry Id="MV-0021_ME-FP.5FFlt2Int" Name="FP_Flt2Int" Address="20615" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FMS.5FSwitch" Name="U_MS_Switch" Address="20618" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FMS.5FPost" Name="U_MS_Post" Address="20621" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FTS.5FSet" Name="U_TS_Set" Address="20624" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FTS.5FDel" Name="U_TS_Del" Address="20627" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FGetAccess" Name="U_GetAccess" Address="20630" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FEE.5FWriteBlock" Name="U_EE_WriteBlock" Address="20633" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FFT12.5FReset" Name="U_FT12_Reset" Address="20636" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FFT12.5FGetStatus" Name="U_FT12_GetStatus" Address="20639" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FSCI.5FInit" Name="U_SCI_Init" Address="20642" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FSPI.5FInit" Name="U_SPI_Init" Address="20645" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FChar.5FOut" Name="U_Char_Out" Address="20648" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FTS.5FSeti" Name="U_TS_Seti" Address="20651" />
    <ns0:MaskEntry Id="MV-0021_ME-U.5FSetPollingRsp" Name="U_SetPollingRsp" Address="20654" />
  </ns0:MaskEntries>
  <ns0:HawkConfigurationData>
    <ns0:Features>
      <ns0:Feature Name="FirstAppObjectIdx" Value="4" />
      <ns0:Feature Name="PollingGroupSupport" Value="1" />
      <ns0:Feature Name="AuthorizeLevels" Value="4" />
      <ns0:Feature Name="PropertyMappedLsms" Value="1" />
      <ns0:Feature Name="VerifyMode" Value="1" />
      <ns0:Feature Name="AllocExtraByte" Value="1" />
    </ns0:Features>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="277" />
        <ns0:ResourceType Length="1" Flavour="ManagementStyle_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceManufacturerId" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="12" StartAddress="0" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceManufacturerId" Access="local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="257" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationId" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="13" StartAddress="0" />
        <ns0:ImgLocation AddressSpace="StandardMemory" StartAddress="259" />
        <ns0:ResourceType Length="5" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationId" Access="local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="259" />
        <ns0:ResourceType Length="5" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTableLoadControl" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTableLoadStatus" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTablePtr" Access="remote local1 local2" MgmtStyle="simple">
        <ns0:Location AddressSpace="Constant" StartAddress="278" />
        <ns0:ResourceType Length="2" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTablePtr" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="7" StartAddress="0" />
        <ns0:ResourceType Length="2" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTable" Access="remote local1 local2">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupAddressTablePtr" />
        <ns0:ImgLocation AddressSpace="StandardMemory" StartAddress="278" />
        <ns0:ResourceType Length="1" Flavour="AddressTable_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTableLoadControl" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="2" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTableLoadStatus" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="2" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTablePtr" Access="remote local1 local2" MgmtStyle="simple">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="273" />
        <ns0:ResourceType Length="1" Flavour="Ptr_StandardMemory100" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTablePtr" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="2" PropertyID="7" StartAddress="0" />
        <ns0:ResourceType Length="2" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTable" Access="remote local1 local2">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupAssociationTablePtr" />
        <ns0:ResourceType Length="1" Flavour="AssociationTable_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTablePtr" Access="remote local1 local2" MgmtStyle="simple">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="274" />
        <ns0:ResourceType Length="1" Flavour="Ptr_StandardMemory100" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTablePtr" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="7" StartAddress="0" />
        <ns0:ResourceType Length="2" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTable" Access="remote local1 local2">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupObjectTablePtr" />
        <ns0:ResourceType Length="1" Flavour="GroupObjectTable_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationLoadControl" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationLoadStatus" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunControl" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="6" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunStatus" Access="remote local2" MgmtStyle="lsm">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="6" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceBusVoltage" Access="remote local2">
        <ns0:Location AddressSpace="ADC" StartAddress="1" />
        <ns0:ResourceType Length="2" Flavour="Voltage_Adc" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DevicePeiType" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="16" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="PeiType_Prop" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationPeiType" Access="remote local1 local2" MgmtStyle="simple">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="265" />
        <ns0:ResourceType Length="1" Flavour="PeiType_Prop" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="IndividualAddress" Access="local1 local2">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="279" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="HardwareConfig1" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="17" StartAddress="0" />
        <ns0:ImgLocation AddressSpace="StandardMemory" StartAddress="268" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="HardwareConfig1" Access="local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="268" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="RunError" Access="remote local2">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="269" />
        <ns0:ResourceType Length="1" Flavour="Runerror_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="RunError" Access="local1">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="269" />
        <ns0:ResourceType Length="1" Flavour="Runerror_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceOrderId" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="15" StartAddress="0" />
        <ns0:ResourceType Length="10" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceSerialNumber" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="11" StartAddress="0" />
        <ns0:ResourceType Length="6" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="PollingGroupSettings" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="18" StartAddress="0" />
        <ns0:ResourceType Length="3" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ProgrammingMode" Access="remote local1 local2">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="96" />
        <ns0:ResourceType Length="1" Flavour="ProgrammingMode_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote local2">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlSetControlVariable Name="EnableSegmentWrite" Value="false" />
        <ns0:LdCtrlUnload LsmIdx="1" />
        <ns0:LdCtrlUnload LsmIdx="2" />
        <ns0:LdCtrlUnload LsmIdx="3" />
        <ns0:LdCtrlLoad LsmIdx="3" />
        <ns0:LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="200" Size="24" Access="51" MemType="1" SegFlags="0" />
        <ns0:LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="2418" Size="74" Access="51" MemType="2" SegFlags="0" />
        <ns0:LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="282" Size="2" Access="51" MemType="3" SegFlags="0" />
        <ns0:LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="256" Size="22" Access="51" MemType="3" SegFlags="0" />
        <ns0:LdCtrlAbsSegment LsmIdx="3" SegType="0" Address="284" Size="852" Access="51" MemType="3" SegFlags="128" />
        <ns0:LdCtrlTaskSegment LsmIdx="3" Address="286" />
        <ns0:LdCtrlTaskPtr LsmIdx="3" InitPtr="284" SavePtr="285" SerialPtr="0" />
        <ns0:LdCtrlTaskCtrl1 LsmIdx="3" Address="0" Count="0" />
        <ns0:LdCtrlTaskCtrl2 LsmIdx="3" Callback="20609" Address="282" Seg0="208" Seg1="208" />
        <ns0:LdCtrlLoadCompleted LsmIdx="3" />
        <ns0:LdCtrlSetControlVariable Name="EnableSegmentWrite" Value="true" />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="00" />
        <ns0:LdCtrlDelay MilliSeconds="1000" />
        <ns0:LdCtrlLoadImageMem Address="278" Size="1" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" InlineData="01" />
        <ns0:LdCtrlWriteMem Address="256" Size="1" Verify="true" />
        <ns0:LdCtrlWriteMem Address="259" Size="10" Verify="true" />
        <ns0:LdCtrlWriteMem Address="270" Size="8" Verify="true" />
        <ns0:LdCtrlWriteMem Address="281" Size="230" Verify="true" />
        <ns0:LdCtrlWriteMem Address="512" Size="624" Verify="true" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="false" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="false" InlineData="FF" />
        <ns0:LdCtrlCompareMem Address="269" Size="1" InlineData="FF" />
        <ns0:LdCtrlRestart />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="all" Access="local1">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="00" />
        <ns0:LdCtrlDelay MilliSeconds="1000" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" InlineData="01" />
        <ns0:LdCtrlWriteMem Address="256" Size="1" Verify="true" />
        <ns0:LdCtrlWriteMem Address="259" Size="10" Verify="true" />
        <ns0:LdCtrlWriteMem Address="270" Size="8" Verify="true" />
        <ns0:LdCtrlWriteMem Address="281" Size="230" Verify="true" />
        <ns0:LdCtrlWriteMem Address="512" Size="624" Verify="true" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="FF" />
        <ns0:LdCtrlRestart />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="par,grp" Access="remote local1">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="00" />
        <ns0:LdCtrlLoadImageMem Address="278" Size="1" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" InlineData="01" />
        <ns0:LdCtrlWriteMem Address="256" Size="1" Verify="true" />
        <ns0:LdCtrlWriteMem Address="260" Size="9" Verify="true" />
        <ns0:LdCtrlWriteMem Address="270" Size="8" Verify="true" />
        <ns0:LdCtrlWriteMem Address="281" Size="230" Verify="true" />
        <ns0:LdCtrlWriteMem Address="512" Size="624" Verify="true" />
        <ns0:LdCtrlWriteMem Address="206" Size="9" Verify="true" InlineData="000000000000000000" />
        <ns0:LdCtrlWriteMem Address="215" Size="9" Verify="true" InlineData="000000000000000000" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="false" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="false" InlineData="FF" />
        <ns0:LdCtrlCompareMem Address="269" Size="1" InlineData="FF" />
        <ns0:LdCtrlRestart />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Unload" ProcedureSubType="all" Access="remote local2">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlUnload LsmIdx="1" />
        <ns0:LdCtrlUnload LsmIdx="2" />
        <ns0:LdCtrlUnload LsmIdx="3" />
        <ns0:LdCtrlDelay MilliSeconds="1000" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
      <ns0:Procedure ProcedureType="Unload" ProcedureSubType="all" Access="local1">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlSetControlVariable Name="EnableVerifyOnWriteDirect" Value="true" />
        <ns0:LdCtrlWriteMem Address="269" Size="1" Verify="true" InlineData="00" />
        <ns0:LdCtrlWriteMem Address="278" Size="1" Verify="true" InlineData="01" />
        <ns0:LdCtrlWriteMem Address="259" Size="5" Verify="true" InlineData="0000000000" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
    </ns0:Procedures>
    <ns0:MemorySegments>
      <ns0:MemorySegment MemoryType="EEPROM" Length="880">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="256" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
    </ns0:MemorySegments>
    <ns0:InterfaceObjects>
      <ns0:InterfaceObject Index="0" ObjectType="0">
            </ns0:InterfaceObject>
      <ns0:InterfaceObject Index="1" ObjectType="1">
            </ns0:InterfaceObject>
      <ns0:InterfaceObject Index="2" ObjectType="2">
            </ns0:InterfaceObject>
      <ns0:InterfaceObject Index="3" ObjectType="3">
            </ns0:InterfaceObject>
    </ns0:InterfaceObjects>
  </ns0:HawkConfigurationData>
</ns0:MaskVersion>'''
)
