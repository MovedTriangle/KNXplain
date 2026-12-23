"""Shared test data of the adoption tests: a small project, a synthetic product file and fakes of the bus.

Nothing here opens a socket or reads the master data store or a real project. The product file is a ZIP that the
test writes into `tmp_path`.
"""
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

APP = 'M-0001_A-0137-20-ABCD'  # manufacturer 1, application 311, version 32
OTHER_APP = 'M-0001_A-0138-20-ABCD'  # the same manufacturer, application 312
NUMBER, VERSION = 311, 32
ADDRESS = '1.1.7'
NEW_ID = '9' * 32  # the identifier that a new device gets in the tests
OLD_ID = 'a' * 32  # a device of the project
KNOWN_ID = 'b' * 32  # a second device of the project
MASK = 0x07B0
PRODUCT = ('Hw One', 'Product One', 'ORD1')  # hardware name, product text, order number

NS = 'http://knx.org/xml/project/23'
_NO_PRODUCT = object()


@pytest.fixture
def no_mask_store(monkeypatch):
    """An `Application` reads the mask definition of its program from the master data store. The tests do not."""
    monkeypatch.setattr('knxplain.devices.masks.registry.definitions', lambda store=None: {})


@pytest.fixture
def new_device_id(monkeypatch):
    """`adopt_device` builds the id of a new device from `uuid.uuid4().hex`. The tests pin it."""
    monkeypatch.setattr('knxplain.devices.adoption.uuid', SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=NEW_ID)))
    return NEW_ID


def flags(**on):
    base = {'read': False, 'write': False, 'communication': True, 'update': False, 'read_on_init': False,
            'transmit': False}
    return base | on


def entry(owner, number, links=(), text='Object', **flag_values):
    return {'number': number, 'text': text, 'function_text': '', 'dpts': [{'main': 1, 'sub': 1}],
            'flags': flags(**flag_values), 'device_id': owner, 'group_address_links': list(links)}


def project():
    """Two devices. OLD_ID (1.1.1) has objects 1 and 2, KNOWN_ID (1.1.2) has object 1, all linked to 1/1/1."""
    return {
        'info': {'name': 'Test house'},
        'devices': {
            OLD_ID: {'name': 'Actuator', 'hardware_name': 'ACT', 'manufacturer_name': 'Acme', 'order_number': 'A4',
                     'individual_address': '1.1.1', 'device_id': OLD_ID, 'profile_name': 'acme_a4_' + OLD_ID,
                     'application': APP, 'communication_object_ids': [OLD_ID + '/O-1', OLD_ID + '/O-2']},
            KNOWN_ID: {'name': 'Button', 'hardware_name': 'BTN', 'manufacturer_name': 'Acme', 'order_number': 'B1',
                       'individual_address': '1.1.2', 'device_id': KNOWN_ID, 'profile_name': 'acme_b1_' + KNOWN_ID,
                       'communication_object_ids': [KNOWN_ID + '/O-1']},
        },
        'communication_objects': {
            OLD_ID + '/O-1': entry(OLD_ID, 1, ['1/1/1'], write=True),
            OLD_ID + '/O-2': entry(OLD_ID, 2, ['1/1/1'], write=True),
            KNOWN_ID + '/O-1': entry(KNOWN_ID, 1, ['1/1/1'], transmit=True),
        },
        'group_addresses': {
            '1/1/1': {'name': 'Kitchen light', 'dpt': {'main': 1, 'sub': 1}, 'data_secure': False,
                      'communication_object_ids': [OLD_ID + '/O-1', OLD_ID + '/O-2', KNOWN_ID + '/O-1']},
            '2/2/2': {'name': 'Unused', 'dpt': None, 'data_secure': False, 'communication_object_ids': []},
        },
    }


def application_xml(application=APP, number=NUMBER, version=VERSION, mask='MV-07B0'):
    """An application of three group objects. Object 3 is active only if parameter P-1 is 1 (default 0)."""
    return f'''<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0001"><ApplicationPrograms>
<ApplicationProgram Id="{application}" Name="Test app" MaskVersion="{mask}" ApplicationNumber="{number}" \
ApplicationVersion="{version}">
<Static>
  <Parameters><Parameter Id="{application}_P-1" Name="mode" Value="0"/></Parameters>
  <ParameterRefs><ParameterRef Id="{application}_P-1_R-1" RefId="{application}_P-1"/></ParameterRefs>
  <AddressTable MaxEntries="16"/><AssociationTable MaxEntries="32"/>
  <ComObjectTable>
    <ComObject Id="{application}_O-1" Number="1" Text="Switch" FunctionText="On/Off" WriteFlag="Enabled" \
TransmitFlag="Disabled" DatapointType="DPST-1-1"/>
    <ComObject Id="{application}_O-2" Number="2" Text="Status" FunctionText="State" WriteFlag="Disabled" \
TransmitFlag="Enabled" DatapointType="DPST-9-1"/>
    <ComObject Id="{application}_O-3" Number="3" Text="Extra" FunctionText="More" WriteFlag="Enabled" \
TransmitFlag="Enabled" DatapointType="DPST-5-1"/>
  </ComObjectTable>
  <ComObjectRefs>
    <ComObjectRef Id="{application}_O-1_R-1" RefId="{application}_O-1"/>
    <ComObjectRef Id="{application}_O-2_R-2" RefId="{application}_O-2"/>
    <ComObjectRef Id="{application}_O-3_R-3" RefId="{application}_O-3"/>
  </ComObjectRefs>
</Static>
<Dynamic>
  <ComObjectRefRef RefId="{application}_O-1_R-1"/>
  <ComObjectRefRef RefId="{application}_O-2_R-2"/>
  <choose ParamRefId="{application}_P-1_R-1"><when test="1"><ComObjectRefRef RefId="{application}_O-3_R-3"/></when>\
</choose>
</Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''


def two_reference_xml(application=APP):
    """The application above plus object number 4 with two references. The default (P-1 = 0) activates R-4 ("Four"),
    P-1 = 1 activates R-5 ("Four alt", another datapoint type) instead."""
    xml = application_xml(application)
    objects = (f'<ComObject Id="{application}_O-4" Number="4" Text="Four" WriteFlag="Enabled" '
               f'DatapointType="DPST-1-2"/><ComObject Id="{application}_O-5" Number="4" Text="Four alt" '
               f'WriteFlag="Enabled" DatapointType="DPST-5-1"/></ComObjectTable>')
    refs = (f'<ComObjectRef Id="{application}_O-4_R-4" RefId="{application}_O-4"/>'
            f'<ComObjectRef Id="{application}_O-5_R-5" RefId="{application}_O-5"/></ComObjectRefs>')
    choice = (f'<choose ParamRefId="{application}_P-1_R-1"><when test="1">'
              f'<ComObjectRefRef RefId="{application}_O-5_R-5"/></when><when default="true">'
              f'<ComObjectRefRef RefId="{application}_O-4_R-4"/></when></choose></Dynamic>')
    return (xml.replace('</ComObjectTable>', objects).replace('</ComObjectRefs>', refs)
            .replace('</Dynamic>', choice))


def selector_xml(application=APP):
    """`two_reference_xml` with the parameter P-1 as an enumeration in memory without a default. The product defaults
    then show R-4 (the default branch). A device activation that knows no value cannot decide and shows none."""
    xml = two_reference_xml(application)
    types = (f'<ParameterTypes><ParameterType Id="{application}_PT-1" Name="sel"><TypeRestriction Base="Value" '
             f'SizeInBit="1"><Enumeration Id="{application}_PT-1_EN-0" Value="0" Text="off"/>'
             f'<Enumeration Id="{application}_PT-1_EN-1" Value="1" Text="on"/></TypeRestriction></ParameterType>'
             f'</ParameterTypes><Parameters><Parameter Id="{application}_P-1" Name="mode" '
             f'ParameterType="{application}_PT-1"><Memory CodeSegment="{application}_AS-1" Offset="0" BitOffset="0"/>'
             f'</Parameter></Parameters>')
    segment = (f'<Code><RelativeSegment Id="{application}_AS-1" Name="p" Offset="0" Size="4" '
               f'LoadStateMachine="4"/></Code>')
    xml = xml.replace(f'<Parameters><Parameter Id="{application}_P-1" Name="mode" Value="0"/></Parameters>', types)
    return xml.replace('<Static>', '<Static>' + segment)


def hardware_xml(application, products):
    """Hardware.xml: one item per product `(hardware name, product text, order number)`, all running `application`."""
    items = ''.join(
        f'<Hardware Id="M-0001_H-{i}-1" Name="{hardware}"><Products>'
        f'<Product Id="M-0001_H-{i}-1_P-{i}" Text="{text}" OrderNumber="{order}"/></Products>'
        f'<Hardware2Programs><Hardware2Program Id="M-0001_H-{i}-1_HP-{i}">'
        f'<ApplicationProgramRef RefId="{application}"/></Hardware2Program></Hardware2Programs></Hardware>'
        for i, (hardware, text, order) in enumerate(products, start=1))
    return f'<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0001"><Hardware>{items}</Hardware>' \
           f'</Manufacturer></ManufacturerData></KNX>'


def master_xml(*manufacturers):
    """knx_master.xml with the manufacturers `(id, name)`."""
    items = ''.join(f'<Manufacturer Id="{identifier}" Name="{name}"/>' for identifier, name in manufacturers)
    return f'<KNX xmlns="{NS}"><MasterData><Manufacturers>{items}</Manufacturers></MasterData></KNX>'


MASTER = master_xml(('M-0001', 'Acme'), ('M-0002', 'Other'))


def write_product(folder: Path, name='db.knxprod', *, application=APP, number=NUMBER, version=VERSION, mask='MV-07B0',
                  products=(PRODUCT,), master=MASTER, xml=None) -> Path:
    """A product database (.knxprod) with one application and the given products. Returns its path.

    The application and its manufacturer folder come from the application id. `xml` replaces the application text."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    manufacturer = application.split('_')[0]
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr(f'{manufacturer}/{application}.xml',
                         xml or application_xml(application, number, version, mask))
        archive.writestr(f'{manufacturer}/Hardware.xml', hardware_xml(application, products))
        archive.writestr('knx_master.xml', master)
    return path


def broken_product(folder: Path, name='broken.knxprod') -> Path:
    """A file with a product suffix that is no ZIP: `find_application` reports it as unreadable."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b'this is not a zip archive')
    return path


class FakeManagement:
    """Records the addresses that are connected. The connection object is a marker, nothing reaches a bus."""

    def __init__(self):
        self.opened = []
        self.closed = []

    @asynccontextmanager
    async def connection(self, address):
        self.opened.append(str(address))
        try:
            yield SimpleNamespace(marker='connection')
        finally:
            self.closed.append(str(address))


def description(address='1.1.9', serial='00c5112233aa', name='IP Router', *, tunnelling_required=False,
                routing_required=False, supports=False, slots=()):
    """A KNXnet/IP description as `knxnetip_description` returns it."""
    return {'individual_address': address, 'serial_number': serial, 'name': name,
            'secure': {'tunnelling_required': tunnelling_required, 'routing_required': routing_required,
                       'supports': supports},
            'tunnelling_slots': [{'address': slot} for slot in slots]}
