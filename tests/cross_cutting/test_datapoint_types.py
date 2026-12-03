from xml.etree import ElementTree

import pytest
from application_fixtures import A, app_xml

from knxplain.devices.datapoint_types import specific_dpts
from knxplain.products.application import Application


def datapoint_types(declared):
    xml = app_xml("").replace('DatapointType="DPST-1-1"', f'DatapointType="{declared}"')
    return Application(ElementTree.fromstring(xml)).object_ref(f"{A}_O-1_R-1").datapoint_types


@pytest.mark.parametrize('declared,expected', [
    ('DPT-1 DPST-1-1', ('1.001',)),
    ('DPST-1-1 DPT-1 DPST-1-1', ('1.001',)),
    ('DPT-18 DPST-18-1', ('18.001',)),
])
def test_subtype_includes_its_main_type_and_is_shown_once(declared, expected):
    assert datapoint_types(declared) == expected


@pytest.mark.parametrize('declared,expected', [
    ('DPT-1', ('1',)),
    ('DPT-1 DPST-1-1 DPST-1-11 DPT-9', ('1.001', '1.011', '9')),
])
def test_main_type_without_subtype_and_distinct_alternatives_are_preserved(declared, expected):
    assert datapoint_types(declared) == expected


def test_specific_dpts_drops_a_main_type_covered_by_its_subtype():
    assert specific_dpts(['1', '1.001', '1.001']) == ('1.001',)
    assert specific_dpts([]) == ()
