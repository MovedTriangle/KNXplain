"""A small, complete product database (.knxprod) in the KNX XML schema, built per test in tmp_path."""
import zipfile

import pytest

NS = 'http://knx.org/xml/project/20'
APP = 'M-0083_A-00B0-32-0B5E'
MD = f'{APP}_MD-1'
MODULE = f'{MD}_M-1'

APPLICATION_XML = f'''<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="{NS}">
 <ManufacturerData><Manufacturer RefId="M-0083"><ApplicationPrograms>
  <ApplicationProgram Id="{APP}" ApplicationNumber="176" ApplicationVersion="50" MaskVersion="MV-07B0"
                      Name="AKK Switch" ProgramType="ApplicationProgram" IsSecureEnabled="false">
   <Static>
    <ParameterTypes>
     <ParameterType Id="{APP}_PT-Mode"><TypeRestriction Base="Value" SizeInBit="8">
       <Enumeration Text="Off" Value="0" Id="{APP}_PT-Mode_EN-0"/>
       <Enumeration Text="On" Value="1" Id="{APP}_PT-Mode_EN-1"/></TypeRestriction></ParameterType>
     <ParameterType Id="{APP}_PT-Delay"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="1"
                                                  maxInclusive="100"/></ParameterType>
     <ParameterType Id="{APP}_PT-Name"><TypeText SizeInBit="80"/></ParameterType>
     <ParameterType Id="{APP}_PT-Temp"><TypeFloat Encoding="DPT 9" minInclusive="-20" maxInclusive="40"/>
     </ParameterType>
     <ParameterType Id="{APP}_PT-Time"><TypeTime Unit="Seconds" SizeInBit="16" maxInclusive="3600"/>
     </ParameterType>
    </ParameterTypes>
    <Parameters>
     <Parameter Id="{APP}_P-1" Name="Mode" ParameterType="{APP}_PT-Mode" Text="Operating mode" Value="0">
       <Memory CodeSegment="{APP}_RS-04-00000" Offset="0" BitOffset="0"/></Parameter>
     <Union SizeInBit="8"><Memory CodeSegment="{APP}_RS-04-00000" Offset="1" BitOffset="0"/>
       <Parameter Id="{APP}_P-2" Name="Delay" ParameterType="{APP}_PT-Delay" Text="Delay" Value="10"/></Union>
     <Parameter Id="{APP}_P-3" Name="Label" ParameterType="{APP}_PT-Name" Text="Channel name" Value=""/>
     <Parameter Id="{APP}_P-4" Name="Temp" ParameterType="{APP}_PT-Temp" Text="Set point" Value="21">
       <Memory CodeSegment="{APP}_RS-04-00000" Offset="2" BitOffset="0"/></Parameter>
     <Parameter Id="{APP}_P-5" Name="Time" ParameterType="{APP}_PT-Time" Text="Staircase time" Value="60"/>
    </Parameters>
    <ParameterRefs>
     <ParameterRef Id="{APP}_P-1_R-1" RefId="{APP}_P-1"/>
     <ParameterRef Id="{APP}_P-2_R-2" RefId="{APP}_P-2" Value="20"/>
     <ParameterRef Id="{APP}_P-3_R-3" RefId="{APP}_P-3"/>
     <ParameterRef Id="{APP}_P-4_R-4" RefId="{APP}_P-4" Access="Read"/>
     <ParameterRef Id="{APP}_P-5_R-5" RefId="{APP}_P-5"/>
    </ParameterRefs>
    <ComObjectTable>
     <ComObject Id="{APP}_O-1" Number="0" Text="Switch" FunctionText="On/Off" ObjectSize="1 Bit"
                DatapointType="DPST-1-1" WriteFlag="Enabled" CommunicationFlag="Enabled"/>
     <ComObject Id="{APP}_O-2" Number="1" Text="Status" FunctionText="Feedback" ObjectSize="1 Bit"
                DatapointType="DPT-1" TransmitFlag="Enabled" ReadFlag="Enabled" Priority="High"/>
    </ComObjectTable>
    <ComObjectRefs>
     <ComObjectRef Id="{APP}_O-1_R-1" RefId="{APP}_O-1" Text="Switch {{{{0}}}}" TextParameterRefId="{APP}_P-3_R-3"/>
     <ComObjectRef Id="{APP}_O-2_R-2" RefId="{APP}_O-2"/>
    </ComObjectRefs>
    <AddressTable MaxEntries="255"/>
    <AssociationTable MaxEntries="254"/>
    <ParameterCalculations><ParameterCalculation>
     <LParameters><ParameterRefRef RefId="{APP}_P-5_R-5"/></LParameters></ParameterCalculation>
    </ParameterCalculations>
   </Static>
   <ModuleDefs>
    <ModuleDef Id="{MD}" Name="Channel">
     <Arguments><Argument Id="{MD}_A-1" Name="ObjNumberBase"/><Argument Id="{MD}_A-2" Name="Channel"/></Arguments>
     <Static>
      <Parameters>
       <Parameter Id="{MD}_P-1" Name="Enable" ParameterType="{APP}_PT-Mode" Text="Channel {{{{Channel}}}} active"
                  Value="1"><Memory CodeSegment="{APP}_RS-04-00000" Offset="8" BitOffset="0"/></Parameter>
      </Parameters>
      <ParameterRefs><ParameterRef Id="{MD}_P-1_R-1" RefId="{MD}_P-1"/></ParameterRefs>
      <ComObjects><ComObject Id="{MD}_O-1" Number="0" Text="Channel {{{{Channel}}}}" ObjectSize="1 Bit"
                             WriteFlag="Enabled"/></ComObjects>
      <ComObjectRefs><ComObjectRef Id="{MD}_O-1_R-1" RefId="{MD}_O-1"/></ComObjectRefs>
     </Static>
     <Dynamic>
      <ParameterRefRef RefId="{MD}_P-1_R-1"/>
      <choose ParamRefId="{MD}_P-1_R-1"><when test="1"><ComObjectRefRef RefId="{MD}_O-1_R-1"/></when></choose>
     </Dynamic>
    </ModuleDef>
   </ModuleDefs>
   <Dynamic>
    <Channel Id="{APP}_CH-1" Text="Output A">
     <ParameterBlock Id="{APP}_PB-1" Text="General">
      <ParameterRefRef RefId="{APP}_P-1_R-1"/>
      <ParameterSeparator Id="{APP}_PS-1" Text="Mind the load." UIHint="Information"/>
      <choose ParamRefId="{APP}_P-1_R-1">
       <when test="1"><ParameterRefRef RefId="{APP}_P-2_R-2"/><ComObjectRefRef RefId="{APP}_O-2_R-2"/></when>
       <when default="true"><Assign TargetParamRefRef="{APP}_P-2_R-2" Value="5"/></when>
      </choose>
      <ParameterRefRef RefId="{APP}_P-3_R-3"/>
      <ParameterRefRef RefId="{APP}_P-4_R-4"/>
      <ParameterRefRef RefId="{APP}_P-5_R-5"/>
      <ComObjectRefRef RefId="{APP}_O-1_R-1"/>
     </ParameterBlock>
    </Channel>
    <Module Id="{MODULE}" RefId="{MD}" Name="Channel B">
     <NumericArg RefId="{MD}_A-1" Value="10"/><TextArg RefId="{MD}_A-2" Value="B"/>
    </Module>
   </Dynamic>
  </ApplicationProgram>
 </ApplicationPrograms>
 <Languages><Language Identifier="de-DE"><TranslationUnit RefId="{APP}">
  <TranslationElement RefId="{APP}_P-1_R-1">
   <Translation AttributeName="Text" Text=" Betriebsart "/></TranslationElement>
  <TranslationElement RefId="{APP}_P-2"><Translation AttributeName="Text" Text="Verzögerung"/></TranslationElement>
 </TranslationUnit></Language></Languages>
 </Manufacturer></ManufacturerData>
</KNX>'''

HARDWARE_XML = f'''<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0083"><Hardware>
 <Hardware Id="M-0083_H-1" Name="AKK-0410.03">
  <Products>
   <Product Id="M-0083_H-1_P-1" Text="Switch actuator 4-fold 10A" OrderNumber="AKK-0410.03"/>
   <Product Id="M-0083_H-1_P-2" Text="Switch actuator 4-fold 16A" OrderNumber="AKK-0416.03"/>
  </Products>
  <Hardware2Programs>
   <Hardware2Program Id="M-0083_H-1_HP-00B0-32-0B5E" LoadedImage="image">
    <ApplicationProgramRef RefId="{APP}"/></Hardware2Program>
  </Hardware2Programs>
 </Hardware>
</Hardware></Manufacturer></ManufacturerData></KNX>'''

MASTER_XML = f'''<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="{NS}"><MasterData Version="198">
 <MaskVersions><MaskVersion Id="MV-07B0" ManagementModel="Bcu1"/></MaskVersions>
 <Manufacturers>
  <Manufacturer Id="M-0083" Name="MDT technologies" KnxManufacturerId="131" CompatibilityGroup="1"/>
  <Manufacturer Id="M-0084" Name="Partner" KnxManufacturerId="132" CompatibilityGroup="1"/>
  <Manufacturer Id="M-0085" Name="Other group" KnxManufacturerId="133" CompatibilityGroup="2"/>
  <Manufacturer Id="M-0002" Name="Without group" KnxManufacturerId="2"/>
 </Manufacturers>
</MasterData></KNX>'''


def write_knxprod(path, entries=None, *, application=APPLICATION_XML, hardware=HARDWARE_XML, master=MASTER_XML):
    """A product database with the given entries; None leaves an entry out."""
    files = {f'M-0083/{APP}.xml': application, 'M-0083/Hardware.xml': hardware, 'knx_master.xml': master}
    files.update(entries or {})
    with zipfile.ZipFile(path, 'w') as archive:
        for name, text in files.items():
            if text is not None:
                archive.writestr(name, text)
    return path


def make_pdf(*pages):
    """A minimal valid PDF with one line of Helvetica text per page; pypdf reads the text back."""
    objects = ['<< /Type /Catalog /Pages 2 0 R >>', None, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    kids = []
    for text in pages:
        stream = f'BT /F1 12 Tf 72 720 Td ({text}) Tj ET'.encode('latin-1')
        objects.append(f'<< /Length {len(stream)} >>\nstream\n'.encode('latin-1') + stream + b'\nendstream')
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objects)} 0 R '
                       '/Resources << /Font << /F1 3 0 R >> >> >>')
        kids.append(f'{len(objects)} 0 R')
    objects[1] = f'<< /Type /Pages /Kids [{" ".join(kids)}] /Count {len(kids)} >>'
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        body = body if isinstance(body, bytes) else body.encode('latin-1')
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    out += b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets)
    out += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return bytes(out)


@pytest.fixture
def knxprod(tmp_path):
    return write_knxprod(tmp_path / 'MDT_AKK.knxprod')


@pytest.fixture
def app(knxprod):
    from knxplain.products.application import Application
    return Application.load(knxprod, APP)
