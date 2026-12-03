"""System 7 table allocations and their bracketing read evidence."""
import hashlib
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.layout import validate_segment_crc
from knxplain.i18n import t
from knxplain.devices.masks.system7.table_capture import product_table_extents

STATE_RESOURCE = 'ApplicationLoadStatus'
MANAGEMENT_STYLE = None
PARAMETER_KINDS = frozenset({'absolute', 'relative', 'property'})
# How profile references find their runtime object index (configuration/object_resolution.py)
OBJECT_RESOLUTION = 'object_type'


def accepts_state(raw):
    return raw == b'\1'


async def capture_table_segments(conn, app, record, tables, plan, *, memory_read, property_read, max_capture_bytes):
    for table_index, location, active in ((1, tables.address_location, tables.address),
                                          (2, tables.association_location, tables.association)):
        metadata = next(
            (
                p["before"]
                for p in record["load_properties"]
                if p["before"]["object_index"] == table_index and p["before"]["property_id"] == 27
            ),
            None,
        )
        if metadata is None or metadata["count"] != 1 or metadata["data_type"] != 24 or location is None:
            continue
        mcb = bytes.fromhex(metadata["data_hex"])
        if len(mcb) != 8 or mcb[4] != 0:
            continue
        size = int.from_bytes(mcb[:4], "big")
        if not len(active) <= size <= min(max_capture_bytes, 65536 - location):
            raise ConfigurationReadError(t("The table allocation of the device has invalid bounds."))
        raw = await memory_read(conn, location, size)
        validate_segment_crc(raw, {"size": size, "crc16": int.from_bytes(mcb[6:], "big")})
        if not raw.startswith(active):
            raise ConfigurationReadError(t("The active table changed during the reading."))
        record["table_segments"].append({"object_index": table_index, "address": location,
            "size": size, "data_hex": raw.hex(), "sha256": hashlib.sha256(raw).hexdigest()})
    for extent in product_table_extents(app, record['tables'], plan['segments']):
        table_index, location = extent['object_index'], extent['address']
        if any(s['object_index'] == table_index for s in record['table_segments']):
            continue
        active = tables.address if table_index == 1 else tables.association
        if len(active) > extent['size']:
            raise ConfigurationReadError(t('The active table exceeds the occupied product region.'))
        before = await property_read(conn, table_index, 7, 1, 1)
        if len(before) not in {2, 4} or int.from_bytes(before, 'big') != location:
            raise ConfigurationReadError(t('The table reference changed during the reading.'))
        raw = await memory_read(conn, location, extent['size'])
        after = await property_read(conn, table_index, 7, 1, 1)
        repeated = await memory_read(conn, location, len(active))
        if before != after or not raw.startswith(active) or repeated != active:
            raise ConfigurationReadError(t('The table changed during the region capture.'))
        record['table_segments'].append({**extent, 'extent_source': 'product_eeprom',
            'reference_before_hex': before.hex(), 'reference_after_hex': after.hex(),
            'active_after_hex': repeated.hex(), 'data_hex': raw.hex(),
            'sha256': hashlib.sha256(raw).hexdigest()})
