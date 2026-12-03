"""MV-0300-01000000000000000000: System 300; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x0300
DEFINITION_ID = 'MV-0300-01000000000000000000'
FAMILY = 'system300'
MANAGEMENT_MODEL = 'PropertyBased'
MEDIUM = 'MT-0'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = '01000000000000000000'
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-0300-01000000000000000000" '
    r'MaskVersion="768" MgmtDescriptor01="01000000000000000000" Name="System 300" ManagementModel="PropertyBased" '
    r'MediumTypeRefId="MT-0">'
    "\n"
    r'''  <ns0:HawkConfigurationData Ets3SystemPlugin="{2C37063B-67BC-4CAD-9BCA-3BF516DA7995}">
    <ns0:Features>
      <ns0:Feature Name="FirstAppObjectIdx" Value="4" />
      <ns0:Feature Name="UnloadedIndividualAddress" Value="767" />
      <ns0:Feature Name="PropertyMappedLsms" Value="1" />
      <ns0:Feature Name="VerifyMode" Value="1" />
    </ns0:Features>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote">
        <ns0:Location AddressSpace="Constant" StartAddress="2" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceManufacturerId" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="12" StartAddress="0" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationId" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="7" PropertyID="13" StartAddress="0" />
        <ns0:ResourceType Length="5" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTableLoadControl" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTableLoadStatus" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTable" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="23" StartAddress="0" />
        <ns0:ImgLocation AddressSpace="StandardMemory" StartAddress="278" />
        <ns0:ResourceType Length="1" Flavour="AddressTable_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTableLoadControl" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="6" PropertyID="5" StartAddress="0" />
        <ns0:ImgLocation AddressSpace="SystemProperty" InterfaceObjectRef="2" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTableLoadStatus" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="6" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTable" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="6" PropertyID="23" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="AssociationTable_M112" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTable" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="7" PropertyID="51" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="GroupObjectTable_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationLoadControl" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="7" PropertyID="5" StartAddress="0" />
        <ns0:ImgLocation AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationLoadStatus" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="7" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunControl" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="7" PropertyID="6" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunStatus" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="7" PropertyID="6" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="PeiprogLoadControl" Access="remote">
        <ns0:ImgLocation AddressSpace="SystemProperty" InterfaceObjectRef="4" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceOrderId" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="15" StartAddress="0" />
        <ns0:ResourceType Length="10" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceSerialNumber" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="11" StartAddress="0" />
        <ns0:ResourceType Length="6" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="PollingGroupSettings" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="18" StartAddress="0" />
        <ns0:ResourceType Length="3" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ProgrammingMode" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="54" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="ProgrammingMode_Prop" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Unload" ProcedureSubType="all" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlUnload LsmIdx="1" />
        <ns0:LdCtrlUnload LsmIdx="6" />
        <ns0:LdCtrlUnload LsmIdx="7" />
        <ns0:LdCtrlDelay MilliSeconds="1000" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
    </ns0:Procedures>
    <ns0:MemorySegments>
      <ns0:MemorySegment MemoryType="EEPROM" Length="57344">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="256" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
    </ns0:MemorySegments>
  </ns0:HawkConfigurationData>
</ns0:MaskVersion>'''
)
