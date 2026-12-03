"""Synthetic line coupler: mask 0910 from tests/fixtures/evidence/families/coupler-0910-mask.xml, a coupler application,
a filter table peer and a project with object links below the coupler. No hardware evidence and no bus access.

The synthetic mask lives only in this fixture and in the per-test master data store (tests/conftest.py); it never
enters src or the real store. Its Load procedure keeps only the filter table steps of the ETS 0910 procedure.
"""
import asyncio
import copy
import hashlib
import json
from xml.etree import ElementTree as E

from conftest import LEGACY_RAW
from device_fixtures import identified
from family_archives import product_bytes
from fixture_data import ROOT
from master_data_fixtures import base_masks, install

MASK_FILE = ROOT / 'families' / 'coupler-0910-mask.xml'
COUPLER = '1.1.0'
FILTER_START, FILTER_LENGTH = 512, 3584
BEFORE = ('1/0/1',)
# 1.1.2 gets a new link to 1/0/2; 1.2.1 lies on another line, the coupler's own object never counts
LINKS = {'1.1.1': ['1/0/1'], '1.1.2': ['1/0/2', '1/0/1'], '1.2.1': ['1/0/3'], '1.1.0': ['1/0/6']}


def install_coupler_mask():
    install(masks=base_masks() | {'MV-0910': MASK_FILE.read_text()}, review={})


def coupler_app():
    from knxplain.products.application import Application
    install_coupler_mask()
    return Application(E.fromstring(
        '<ApplicationProgram Id="M-0001_A-0910-01-0000" Name="Synthetischer Linienkoppler" ApplicationNumber="2320" '
        'ApplicationVersion="1" MaskVersion="MV-0910" PeiType="0"><Static><Code/></Static></ApplicationProgram>'))


class FilterPeer:
    """Answers router memory reads of the filter table (Resources §5) and nothing else."""

    def __init__(self, raw: bytes, start: int = FILTER_START):
        self.raw, self.start = raw, start

    async def router_memory(self, address, count):
        assert self.start <= address and address + count <= self.start + len(self.raw), (address, count)
        return self.raw[address - self.start:address - self.start + count]


def linked_project(links: dict[str, list[str]]):
    """Project with one device per individual address, each with one object linked to the given group addresses."""
    from knxplain.projects.model import ProjectModel
    raw = copy.deepcopy(LEGACY_RAW)
    template_device = raw['devices']['1.1.1']
    template_object = raw['communication_objects']['1.1.1/O-1']
    raw['devices'], raw['communication_objects'], raw['group_addresses'] = {}, {}, {}
    for address, group_addresses in links.items():
        object_id = f'{address}/O-1'
        raw['devices'][address] = {**template_device, 'communication_object_ids': [object_id]}
        raw['communication_objects'][object_id] = {
            **template_object, 'device_address': address, 'group_address_links': group_addresses}
        for ga in group_addresses:
            raw['group_addresses'].setdefault(ga, {'name': ga, 'dpt': None, 'communication_object_ids': []})
            raw['group_addresses'][ga]['communication_object_ids'].append(object_id)
    for space in raw['locations']['Haus']['spaces']['EG']['spaces'].values():
        space['devices'] = []
    return ProjectModel(identified(raw))


def numbers(*texts):
    from knxplain.devices.table_image import parse_group_address
    return frozenset(parse_group_address(text) for text in texts)


def coupler_snapshot(app, before=BEFORE, product_sha256='a' * 64):
    from knxplain.configuration.image import coupler_snapshot as snapshot
    from knxplain.configuration.table_formats.router import format_filter
    from knxplain.devices.masks.catalog import profile_for_application
    from knxplain.devices.masks.filter_table import read_filter
    peer = FilterPeer(format_filter(numbers(*before), FILTER_LENGTH))
    record = asyncio.run(read_filter(peer, profile_for_application(app)))
    return snapshot(app, record, address=COUPLER, product_sha256=product_sha256)


def coupler_configuration(links=None):
    from knxplain.configuration.table_formats.router import filter_configuration
    return filter_configuration(linked_project(LINKS if links is None else links), COUPLER)


def coupler_archive(configuration=None, before=BEFORE):
    """Offline programming archive of the synthetic coupler: reading, image (unchanged or with the filter
    configuration) and product."""
    from knxplain.configuration.archive import package_image
    from knxplain.configuration.image import build_image
    app = coupler_app()
    product = product_bytes(app)
    sha256 = hashlib.sha256(product).hexdigest()
    snapshot = coupler_snapshot(app, before, sha256)
    image = build_image(app, snapshot, {}, address=COUPLER, product_sha256=sha256, table_configuration=configuration)
    return package_image(image, product, json.dumps(snapshot).encode())
