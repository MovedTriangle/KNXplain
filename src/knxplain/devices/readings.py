"""Persist captured source evidence; decoded catalogues live in the profile cache."""
import json

from knxplain.devices.keys import reading_name
from knxplain.i18n import t


def minimal_reading(record: dict) -> dict:
    if (not isinstance(record, dict) or record.get('format') != 'knxplain-device-reading'
            or type(record.get('version')) is not int or record['version'] != 2
            or not isinstance(record.get('snapshot'), dict)):
        raise ValueError(t("The reading must be in the current format 2."))
    reading_name(record)
    return {key: value for key, value in record.items() if key != 'decoded'}


def reading_bytes(record: dict) -> bytes:
    return (json.dumps(minimal_reading(record), ensure_ascii=False, indent=2) + '\n').encode()
