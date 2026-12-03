"""MV-0001: Dummy; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x0001
DEFINITION_ID = 'MV-0001'
FAMILY = 'dummy'
MANAGEMENT_MODEL = 'None'
MEDIUM = 'MT-0'
OTHER_MEDIUM = None
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-0001" MaskVersion="1" Name="Dummy" '
    r'ManagementModel="None" MediumTypeRefId="MT-0" />'
)
