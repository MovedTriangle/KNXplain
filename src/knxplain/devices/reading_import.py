"""Offline preparation of an existing capture for the selected product container.

Only a byte-preserving extraction of one manufacturer's resources is accepted.
Original captures remain immutable; the derived product binding is explicit.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import zipfile
from knxplain.i18n import t

from knxplain.products.application import Application, application_entry
from knxplain.configuration.reader import compile_read_plan
from knxplain.configuration.decoding import decode_snapshot
from knxplain.products.database import file_hash, xml_database


def prepare_reading(snapshot: dict, source_product: Path, target_product: Path) -> dict:
    """Validate a capture and retain its data when narrowing its product container."""
    source_product, target_product = xml_database(source_product), xml_database(target_product)
    source_hash, target_hash = file_hash(source_product), file_hash(target_product)
    if snapshot.get('source_sha256') != source_hash:
        raise ValueError(t("The checksum of the source product file does not match the capture."))
    app_id, address = snapshot['application'], snapshot['address']
    source = Application.load(source_product, app_id)
    target = Application.load(target_product, app_id)
    if source is None or target is None:
        raise ValueError(t("Both product files must contain the captured application."))
    original_decoded = decode_snapshot(source, snapshot, address=address, product_sha256=source_hash)
    result = copy.deepcopy(snapshot)
    if source_hash != target_hash:
        manufacturer = app_id.split('_', 1)[0]
        selected_entry = application_entry(app_id)
        with zipfile.ZipFile(source_product) as before, zipfile.ZipFile(target_product) as after:
            # Require the entire manufacturer's resource set and master data;
            # omit only other application definitions and other manufacturers.
            required = {name for name in before.namelist() if not name.endswith('/') and (
                name in {'knx_master.xml', manufacturer + '.signature'}
                or name.startswith(manufacturer + '/') and (
                    '_A-' not in Path(name).name or name == selected_entry))}
            names = after.namelist()
            if len(names) != len(set(names)) or set(names) != required:
                raise ValueError(t("The target file must keep all selected manufacturer resources."))
            entries = {}
            for name in sorted(required):
                if before.namelist().count(name) != 1 or before.read(name) != after.read(name):
                    raise ValueError(t("The bytes of the product resource {name} changed.", name=name))
                entries[name] = hashlib.sha256(after.read(name)).hexdigest()
        if (compile_read_plan(source) != compile_read_plan(target)
                or source.download_program_context != target.download_program_context
                or source.master_data_sha256 != target.master_data_sha256
                or source.manufacturer_compatibility != target.manufacturer_compatibility):
            raise ValueError(t("The product extraction changed the application context."))
        if 'product_rebinding' in result:
            raise ValueError(t("A second product rebinding needs an independent review."))
        result['source_sha256'] = target_hash
        result['product_rebinding'] = {
            'rule': 'byte_identical_manufacturer_extraction',
            'original_product_sha256': source_hash, 'selected_product_sha256': target_hash,
            'original_snapshot_sha256': hashlib.sha256(json.dumps(
                snapshot, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest(),
            'entries_sha256': entries, 'new_device_read': False, 'signature_verified': False,
        }
    if decode_snapshot(target, result, address=address, product_sha256=target_hash) != original_decoded:
        raise ValueError(t("The product extraction changed the decoded capture."))
    return result
