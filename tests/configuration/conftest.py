"""Small application programs in the KNX schema for the table and memory tests, built from XML in memory.

The mask version selects the bundled mask definition and so the table formatter: MV-0010 System 1, MV-1011
System 1 PL, MV-0020 System 2, MV-0300-01000000000000000000 System 300 Legacy, MV-0701 System 7, MV-07B0 System B,
MV-17B0 System B PL, MV-0300-01000001000000000000 System 300, MV-091A router.
"""
from contextlib import contextmanager
from xml.etree import ElementTree

import pytest

from knxplain import i18n
from knxplain.i18n import Translated, using_language
from knxplain.products.application import Application

NS = 'http://knx.org/xml/project/20'
APP = 'M-0083_A-00B0-32-0B5E'
SEGMENT = f'{APP}_AS-0100'
# One absolute segment 0x100..0x1FF holds all memory tables: address table 0x116, association table 0x150,
# object table 0x180.
CODE = f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
TABLES = (f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" MaxEntries="8"/>'
          f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80" MaxEntries="8"/>')
OBJECT_TABLE = f'CodeSegment="{SEGMENT}" Offset="128"'
ALL_ON = ('communication', 'read', 'write', 'transmit', 'update', 'read_on_init')
_ATTRIBUTES = {'communication': 'CommunicationFlag', 'read': 'ReadFlag', 'write': 'WriteFlag',
               'transmit': 'TransmitFlag', 'update': 'UpdateFlag', 'read_on_init': 'ReadOnInitFlag'}


def com_object(number, size='1 Bit', priority='Low', flags=('communication', 'write'), ref=None):
    """ComObject and ComObjectRef XML of one group object; `ref` names the ComObjectRef id."""
    attributes = ' '.join(f'{_ATTRIBUTES[name]}="Enabled"' for name in flags)
    object_id = f'{APP}_O-{number}'
    return (f'<ComObject Id="{object_id}" Number="{number}" Text="Object {number}" ObjectSize="{size}" '
            f'Priority="{priority}" {attributes}/>',
            f'<ComObjectRef Id="{ref or object_id + "_R-1"}" RefId="{object_id}"/>')


def application_xml(mask='MV-0020', objects=(), *, code=CODE, tables=TABLES, object_table=OBJECT_TABLE,
                    program='', static='', dynamic='', refs=''):
    rows = [com_object(*o) if isinstance(o, tuple) else com_object(o) for o in objects]
    return (f'<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0083"><ApplicationPrograms>'
            f'<ApplicationProgram Id="{APP}" MaskVersion="{mask}" Name="Test" {program}><Static>'
            f'<Code>{code}</Code>{tables}'
            f'<ComObjectTable {object_table}>{"".join(o for o, _ in rows)}</ComObjectTable>'
            f'<ComObjectRefs>{"".join(r for _, r in rows)}{refs}</ComObjectRefs>{static}</Static>'
            f'<Dynamic>{dynamic}</Dynamic></ApplicationProgram></ApplicationPrograms></Manufacturer>'
            f'</ManufacturerData></KNX>')


def make_app(mask='MV-0020', objects=(), **parts):
    """An application of the given mask with group objects (number or (number, size, priority, flags))."""
    return Application(ElementTree.fromstring(application_xml(mask, objects, **parts)))


def mask_with(*resources, model='Bcu2'):
    """A mask definition with only the named resources: (name, flavour or None)."""
    body = ''.join(f'<Resource Name="{name}"><ResourceType Flavour="{flavour}"/></Resource>' if flavour
                   else f'<Resource Name="{name}"/>' for name, flavour in resources)
    return ElementTree.fromstring(f'<MaskVersion xmlns="{NS}" ManagementModel="{model}">'
                                  f'<Resources>{body}</Resources></MaskVersion>')


def flags(*on):
    return {name: name in on for name in ALL_ON}


@pytest.fixture
def app():
    return make_app()


def translated(text):
    """A text for the user is a Translated value with a German catalogue entry."""
    return isinstance(text, Translated) and text.source in i18n.catalog('de')


@contextmanager
def refused(error=ValueError):
    """The block must raise `error` with a text that reaches the user translated (German catalogue entry)."""
    with using_language('de'), pytest.raises(error) as caught:
        yield caught
    message = caught.value.args[0] if caught.value.args else None
    assert isinstance(message, Translated), f'untranslated refusal: {message!r}'
    assert message.source in i18n.catalog('de'), f'no German text for: {message.source!r}'
