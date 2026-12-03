"""Synthetic application and product database of the application tests, shared by other test packages
(plan C6: public names instead of imports of private test helpers)."""
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from knxplain.products.application import Application

A = "M-0001_A-1"


def app_xml(dynamic: str, extra_static: str = "", module_defs: str = "") -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData><Manufacturer RefId="M-0001"><ApplicationPrograms>
<ApplicationProgram Id="{A}" Name="Test" MaskVersion="MV-07B0">
<Static>
  <Parameters>
    <Parameter Id="{A}_P-1" Name="mode" Value="0"/>
    <Union SizeInBit="8"><Memory CodeSegment="x" Offset="0" BitOffset="0"/><Parameter Id="{A}_UP-2" Name="flag" Value="1"/></Union>
  </Parameters>
  <ParameterRefs>
    <ParameterRef Id="{A}_P-1_R-1" RefId="{A}_P-1"/>
    <ParameterRef Id="{A}_UP-2_R-2" RefId="{A}_UP-2"/>
    <ParameterRef Id="{A}_P-1_R-3" RefId="{A}_P-1" Value="5"/>
  </ParameterRefs>
  <ComObjectTable>
    <ComObject Id="{A}_O-1" Number="1" Text="Switch" FunctionText="On/Off" WriteFlag="Enabled" TransmitFlag="Disabled" DatapointType="DPST-1-1"/>
    <ComObject Id="{A}_O-2" Number="2" Text="Status" FunctionText="State" WriteFlag="Disabled" TransmitFlag="Enabled" DatapointType="DPST-1-11 DPT-9"/>
  </ComObjectTable>
  <ComObjectRefs>
    <ComObjectRef Id="{A}_O-1_R-1" RefId="{A}_O-1"/>
    <ComObjectRef Id="{A}_O-2_R-2" RefId="{A}_O-2" Text="Override"/>
    <ComObjectRef Id="{A}_O-1_R-3" RefId="{A}_O-1" FunctionText="Inverted"/>
  </ComObjectRefs>
  {extra_static}
</Static>
<Dynamic>{dynamic}</Dynamic>
{module_defs}
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""


def object_ref(name: str) -> str:
    return f'<ComObjectRefRef RefId="{A}_{name}"/>'


def app_from(dynamic: str, **kwargs: str) -> Application:
    return Application(ElementTree.fromstring(app_xml(dynamic, **kwargs)))


def choose_xml(param: str, *whens: str) -> str:
    return f'<choose ParamRefId="{A}_{param}">{"".join(whens)}</choose>'

HARDWARE = """<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData><Manufacturer RefId="M-0001"><Hardware>
  <Hardware Id="M-0001_H-1-1" Name="Hw One"><Products><Product Id="M-0001_H-1-1_P-1" Text="Product One" OrderNumber="ORD1"/></Products>
    <Hardware2Programs><Hardware2Program Id="M-0001_H-1-1_HP-1"/></Hardware2Programs></Hardware>
  <Hardware Id="M-0001_H-2-1" Name=""><Products><Product Id="M-0001_H-2-1_P-2" Text="Product Two" OrderNumber="ORD2"/></Products>
    <Hardware2Programs><Hardware2Program Id="M-0001_H-2-1_HP-9-9"/></Hardware2Programs></Hardware>
</Hardware></Manufacturer></ManufacturerData></KNX>"""
MASTER = '<KNX xmlns="http://knx.org/xml/project/23"><MasterData><Manufacturers><Manufacturer Id="M-0001" Name="Acme"/><Manufacturer Id="M-0002" Name="Other"/></Manufacturers></MasterData></KNX>'


def product_database(tmp_path: Path, name: str = "db.knxprod", number: str = "311", version: str = "32") -> Path:
    path = tmp_path / name
    xml = app_xml("").replace('Name="Test"', f'Name="Test" ApplicationNumber="{number}" ApplicationVersion="{version}"')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"M-0001/{A}.xml", xml)
        archive.writestr("M-0001/Hardware.xml", HARDWARE)
        archive.writestr("knx_master.xml", MASTER)
    return path
