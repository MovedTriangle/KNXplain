"""MV-0300: System 300; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x0300
DEFINITION_ID = 'MV-0300'
FAMILY = 'system300'
MANAGEMENT_MODEL = 'PropertyBased'
MEDIUM = 'MT-0'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-0300" MaskVersion="768" Name="System 300" '
    r'ManagementModel="PropertyBased" MediumTypeRefId="MT-0">'
    "\n"
    r'''  <ns0:HawkConfigurationData>
    <ns0:Resources>
      <ns0:Resource Name="ManagementDescriptor01" Access="remote">
        <ns0:Location AddressSpace="SystemProperty" InterfaceObjectRef="0" PropertyID="72" StartAddress="0" />
        <ns0:ResourceType Length="10" />
        <ns0:AccessRights Read="Runtime" Write="None" />
      </ns0:Resource>
    </ns0:Resources>
  </ns0:HawkConfigurationData>
</ns0:MaskVersion>'''
)
