"""MV-0025: 2.5; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x0025
DEFINITION_ID = 'MV-0025'
FAMILY = 'system2'
MANAGEMENT_MODEL = 'Bcu2'
MEDIUM = 'MT-0'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-0025" MaskVersion="37" Name="2.5" '
    r'ManagementModel="Bcu2" MediumTypeRefId="MT-0">'
    "\n"
    r'''  <ns0:HawkConfigurationData>
    <ns0:Features>
      <ns0:Feature Name="FirstAppObjectIdx" Value="4" />
      <ns0:Feature Name="PollingGroupSupport" Value="1" />
      <ns0:Feature Name="AuthorizeLevels" Value="4" />
      <ns0:Feature Name="PropertyMappedLsms" Value="1" />
      <ns0:Feature Name="VerifyMode" Value="1" />
      <ns0:Feature Name="AllocExtraByte" Value="1" />
    </ns0:Features>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote local2">
        <ns0:Location AddressSpace="Constant" StartAddress="2" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceManufacturerId" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="12" StartAddress="0" />
        <ns0:ResourceType Length="2" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationId" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="13" StartAddress="0" />
        <ns0:ImgLocation AddressSpace="StandardMemory" StartAddress="259" />
        <ns0:ResourceType Length="5" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTableLoadControl" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTableLoadStatus" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTablePtr" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="1" PropertyID="7" StartAddress="0" />
        <ns0:ResourceType Length="2" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTable" Access="remote local2">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupAddressTablePtr" />
        <ns0:ImgLocation AddressSpace="StandardMemory" StartAddress="278" />
        <ns0:ResourceType Length="1" Flavour="AddressTable_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTableLoadControl" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="2" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTableLoadStatus" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="2" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTablePtr" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="2" PropertyID="7" StartAddress="0" />
        <ns0:ImgLocation AddressSpace="StandardMemory" StartAddress="273" />
        <ns0:ResourceType Length="2" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTable" Access="remote local2">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupAssociationTablePtr" />
        <ns0:ResourceType Length="1" Flavour="AssociationTable_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTablePtr" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="7" StartAddress="0" />
        <ns0:ResourceType Length="2" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTable" Access="remote local2">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupObjectTablePtr" />
        <ns0:ResourceType Length="1" Flavour="GroupObjectTable_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationLoadControl" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationLoadStatus" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="5" StartAddress="0" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunControl" Access="remote local2">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="6" StartAddress="0" />
        <ns0:ResourceType Length="10" Flavour="LoadControl_Bcu2" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunStatus" Access="remote local2">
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
      <ns0:Resource Name="ApplicationPeiType" Access="remote local2">
        <ns0:ImgLocation AddressSpace="StandardMemory" StartAddress="265" />
        <ns0:ResourceType Length="1" Flavour="PeiType_Prop" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="IndividualAddress" Access="local2">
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
      <ns0:Resource Name="RunError" Access="remote local2">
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
      <ns0:Resource Name="ProgrammingMode" Access="remote local2">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="96" />
        <ns0:ResourceType Length="1" Flavour="ProgrammingMode_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="HardwareType" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="78" StartAddress="0" />
        <ns0:ResourceType Length="6" Flavour="HardwareConfig_Identical" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="HardwareConfig2" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="78" StartAddress="0" />
        <ns0:ResourceType Length="6" Flavour="HardwareConfig_Identical" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Unload" ProcedureSubType="all" Access="remote local2">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlUnload LsmIdx="1" />
        <ns0:LdCtrlUnload LsmIdx="2" />
        <ns0:LdCtrlUnload LsmIdx="3" />
        <ns0:LdCtrlDelay MilliSeconds="1000" />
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
