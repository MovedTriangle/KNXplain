"""MV-1310: cEMI Server; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x1310
DEFINITION_ID = 'MV-1310'
FAMILY = 'cemi_server'
MANAGEMENT_MODEL = 'None'
MEDIUM = 'MT-1'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-1310" MaskVersion="4880" Name="cEMI '
    r'Server" ManagementModel="None" MediumTypeRefId="MT-1" />'
)
