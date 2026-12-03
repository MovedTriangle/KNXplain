"""MV-0700: 7.0; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x0700
DEFINITION_ID = 'MV-0700'
FAMILY = 'system7'
MANAGEMENT_MODEL = 'BimM112'
MEDIUM = 'MT-0'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-0700" MaskVersion="1792" Name="7.0" '
    r'ManagementModel="BimM112" MediumTypeRefId="MT-0">'
    "\n"
    r'''  <ns0:HawkConfigurationData>
    <ns0:Features>
      <ns0:Feature Name="AuthorizeLevels" Value="16" />
      <ns0:Feature Name="PropertyMappedLsms" Value="0" />
    </ns0:Features>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote">
        <ns0:Location AddressSpace="Constant" StartAddress="2" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationId" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46821" />
        <ns0:ResourceType Length="5" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="PeiprogId" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46816" />
        <ns0:ResourceType Length="5" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTableLoadControl" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="260" />
        <ns0:ResourceType Length="12" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTableLoadStatus" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46826" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAddressTable" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="16384" />
        <ns0:ResourceType Length="1" Flavour="AddressTable_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTableLoadControl" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="260" />
        <ns0:ResourceType Length="12" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTableLoadStatus" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46827" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTablePtr" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46840" />
        <ns0:ResourceType Length="2" Flavour="Ptr_StandardMemory" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="GroupAssociationTable" Access="remote">
        <ns0:Location AddressSpace="Pointer" PtrResource="GroupAssociationTablePtr" />
        <ns0:ResourceType Length="1" Flavour="AssociationTable_M112" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupObjectTable" Access="remote">
        <ns0:Location AddressSpace="None" />
        <ns0:ResourceType Length="1" Flavour="GroupObjectTable_M112" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationLoadControl" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="260" />
        <ns0:ResourceType Length="12" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationLoadStatus" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46828" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="PeiprogLoadControl" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="260" />
        <ns0:ResourceType Length="12" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="PeiprogLoadStatus" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46829" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunControl" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="257" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationRunStatus" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="257" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="PeiprogRunControl" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="258" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="None" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="PeiprogRunStatus" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="258" />
        <ns0:ResourceType Length="1" Flavour="LoadControl_M112" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceBusVoltage" Access="remote">
        <ns0:Location AddressSpace="ADC" StartAddress="1" />
        <ns0:ResourceType Length="2" Flavour="Voltage_Adc" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceOrderId" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46599" />
        <ns0:ResourceType Length="9" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceSerialNumber" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="46618" />
        <ns0:ResourceType Length="6" />
        <ns0:AccessRights Read="Runtime" Write="Manufacturer" />
      </ns0:Resource>
      <ns0:Resource Name="ProgrammingMode" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="96" />
        <ns0:ResourceType Length="1" Flavour="ProgrammingMode_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Unload" ProcedureSubType="all" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlUnload LsmIdx="1" />
        <ns0:LdCtrlUnload LsmIdx="2" />
        <ns0:LdCtrlUnload LsmIdx="3" />
        <ns0:LdCtrlUnload LsmIdx="4" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
    </ns0:Procedures>
    <ns0:MemorySegments>
      <ns0:MemorySegment MemoryType="EEPROM" Length="8192">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="16384" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
      <ns0:MemorySegment MemoryType="EEPROM" Length="22016" Optional="true">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="24576" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
      <ns0:MemorySegment MemoryType="EEPROM" Length="2048" Optional="true">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="47104" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
    </ns0:MemorySegments>
  </ns0:HawkConfigurationData>
</ns0:MaskVersion>'''
)
