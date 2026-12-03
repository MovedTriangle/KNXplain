"""MV-1900: 7.1 PL; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x1900
DEFINITION_ID = 'MV-1900'
FAMILY = 'system7'
MANAGEMENT_MODEL = 'BimM112'
MEDIUM = 'MT-0'
OTHER_MEDIUM = 'MT-1'
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-1900" MaskVersion="6400" Name="7.1 PL" '
    r'ManagementModel="BimM112" MediumTypeRefId="MT-0" OtherMediumTypeRefId="MT-1">'
    "\n"
    r'''  <ns0:HawkConfigurationData>
    <ns0:Features>
      <ns0:Feature Name="MaxIndividualAddress" Value="32767" />
      <ns0:Feature Name="UnloadedIndividualAddress" Value="32512" />
    </ns0:Features>
    <ns0:Resources>
      <ns0:Resource Name="ManagementStyle" Access="remote">
        <ns0:Location AddressSpace="Constant" StartAddress="1" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceManufacturerId" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="20497" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ApplicationId" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="20497" />
        <ns0:ResourceType Length="4" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="GroupFilterTable" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="16387" />
        <ns0:ResourceType Length="4096" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="DeviceBusVoltage" Access="remote">
        <ns0:Location AddressSpace="ADC" StartAddress="1" />
        <ns0:ResourceType Length="2" Flavour="Voltage_Adc" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="ProgrammingMode" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="96" />
        <ns0:ResourceType Length="1" Flavour="ProgrammingMode_Bcu1" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="ReConfig" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="20494" />
        <ns0:ResourceType Length="1" Flavour="ReConfig_Bcu1PL" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="FrequencyChannel" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="20494" />
        <ns0:ResourceType Length="1" Flavour="FrequencyChannel_Bcu1PL" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="DomainAddress" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="20496" />
        <ns0:ResourceType Length="1" />
        <ns0:AccessRights Read="Configuration" Write="None" />
      </ns0:Resource>
      <ns0:Resource Name="MainLcGrpConfig" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="20749" />
        <ns0:ResourceType Length="1" Flavour="PlMc" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
      <ns0:Resource Name="SubLcGrpConfig" Access="remote">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="20750" />
        <ns0:ResourceType Length="1" Flavour="PlMc" />
        <ns0:AccessRights Read="Runtime" Write="Configuration" />
      </ns0:Resource>
    </ns0:Resources>
    <ns0:Procedures>
      <ns0:Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote">
        <ns0:LdCtrlConnect />
        <ns0:LdCtrlWriteMem Address="16387" Size="4365" Verify="true" />
        <ns0:LdCtrlDisconnect />
      </ns0:Procedure>
    </ns0:Procedures>
    <ns0:MemorySegments>
      <ns0:MemorySegment MemoryType="EEPROM" Length="30208">
        <ns0:Location AddressSpace="StandardMemory" StartAddress="16384" />
        <ns0:AccessRights Read="Configuration" Write="Configuration" />
      </ns0:MemorySegment>
    </ns0:MemorySegments>
  </ns0:HawkConfigurationData>
</ns0:MaskVersion>'''
)
