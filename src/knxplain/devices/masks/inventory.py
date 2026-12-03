"""All known mask families; explicit inventories, no directory scanning.

This is the shipped base. Newer master data from the local store replaces it
at runtime; read active definitions through `registry`, not from here.
"""
from knxplain.devices.masks.dummy import definitions as dummy
from knxplain.devices.masks.system1 import definitions as system1
from knxplain.devices.masks.system2 import definitions as system2
from knxplain.devices.masks.system300 import definitions as system300
from knxplain.devices.masks.cemi_server import definitions as cemi_server
from knxplain.devices.masks.system7 import definitions as system7
from knxplain.devices.masks.system_b import definitions as system_b
from knxplain.devices.masks.iot_point_api import definitions as iot_point_api
from knxplain.devices.masks.iot_router import definitions as iot_router

FAMILIES = {
    'dummy': dummy.DEFINITIONS,
    'system1': system1.DEFINITIONS,
    'system2': system2.DEFINITIONS,
    'system300': system300.DEFINITIONS,
    'cemi_server': cemi_server.DEFINITIONS,
    'system7': system7.DEFINITIONS,
    'system_b': system_b.DEFINITIONS,
    'iot_point_api': iot_point_api.DEFINITIONS,
    'iot_router': iot_router.DEFINITIONS,
}
DEFINITIONS = {definition.DEFINITION_ID: definition
               for definitions in FAMILIES.values() for definition in definitions}
# MasterData of the pinned source: schema namespace project/23, MasterData Version 198.
MASTER_DATA_VERSION = (23, 198)
