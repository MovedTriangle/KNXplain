"""The System-B device model takes manufacturer objects behind the standard objects from the captured IO list (A5, 1.1.11)."""
import asyncio
import copy
import io
import json
import zipfile

import pytest
from fixture_data import current_archive

from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.products.application import Application
from knxplain.simulation.system_b import SystemBDevice, SystemBExecution


def model():
    device = SystemBDevice.__new__(SystemBDevice)
    device.object_types = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}
    device.descriptions = {(0, 71): (4, False, 6, 255)}
    return device


def archive_with_io_list(io_list):
    """The 1.1.11 archive rebuilt from a capture whose IO list (PID 71 of object 0) is `io_list`."""
    with zipfile.ZipFile(io.BytesIO(current_archive('1.1.11'))) as outer:
        image = json.loads(outer.read('offline-image.json'))
        product = outer.read('product.knxprod')
    with zipfile.ZipFile(io.BytesIO(product)) as inner:
        app = Application.from_archive(inner, image['application'])
    snapshot = copy.deepcopy(image['source_snapshot'])
    snapshot['io_list'] = io_list
    rebuilt = build_image(app, snapshot, {}, address=image['address'], product_sha256=image['product_sha256'])
    return package_image(rebuilt, product, json.dumps(snapshot).encode())


async def list_end(raw):
    """Length of the IO list (PID 71 of object 0) and its last element, as the device answers them."""
    device = SystemBDevice(SystemBExecution(raw))
    await device.exchange({'service': 'Connect'})
    count = (await device.exchange({'service': 'ReadProperty', 'object_index': 0, 'property_id': 71,
                                    'start_index': 0, 'count': 1}))['data']
    last = (await device.exchange({'service': 'ReadProperty', 'object_index': 0, 'property_id': 71,
                                   'start_index': int.from_bytes(count, 'big'), 'count': 1}))['data']
    return int.from_bytes(count, 'big'), int.from_bytes(last, 'big')


@pytest.mark.parametrize('io_list,expected', [([0, 1, 2, 9, 3, 4, 50002], (7, 50002)), ([0, 1, 2, 9, 3, 4], (6, 4))])
def test_objects_behind_the_standard_list_come_from_the_capture(io_list, expected):
    assert asyncio.run(list_end(archive_with_io_list(io_list))) == expected


@pytest.mark.parametrize('io_list', [pytest.param(None, id='no_list'),
                                     pytest.param([0, 1, 2, 9, 3, 4], id='too_short'),
                                     pytest.param([0, 9, 2, 1, 3, 4, 50002], id='another_order')])
def test_a_capture_with_another_order_or_no_list_changes_nothing(io_list):
    device = model()
    device._captured_objects(io_list)
    assert len(device.object_types) == 6 and device.descriptions[0, 71][2] == 6
