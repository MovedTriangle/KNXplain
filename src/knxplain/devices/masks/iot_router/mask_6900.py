"""MV-6900: IoT Router; source-bound definition.

The definition describes schema, features, resources and procedure rules.
It does not authorize or implement a bus procedure.
"""
MASK = 0x6900
DEFINITION_ID = 'MV-6900'
FAMILY = 'iot_router'
MANAGEMENT_MODEL = 'None'
MEDIUM = 'MT-5'
OTHER_MEDIUM = 'MT-6'
MANAGEMENT_DESCRIPTOR = None
SOURCE = 'ETS6 Knx.Falcon.dll/Knx.Falcon.knx_master.xml'
SOURCE_SHA256 = 'c67dda1a80b3da96525fd92aa0628b50e13cc73fcab6c5b81015c1b24084f2f8'
DEFINITION_XML = (
    r'<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-6900" MaskVersion="26880" Name="IoT '
    r'Router" ManagementModel="None" MediumTypeRefId="MT-5" OtherMediumTypeRefId="MT-6">'
    "\n"
    r'''      </ns0:MaskVersion>'''
)
