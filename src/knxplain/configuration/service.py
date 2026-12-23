"""Manufacturer configuration proposals and review plans. No bus access or project writes."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import threading
import logging
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from knxplain.products.application import Application, closest_application, index_applications, list_applications
from knxplain.devices.keys import UnsupportedArtifact, reject_unsupported_artifact
from knxplain.projects.model import ProjectModel
from knxplain.projects.object_flags import pending_flag_changes
from knxplain.products.parameters import describe_parameters, validate_parameters
from knxplain.configuration.calculation_rules import script_notes
from knxplain.configuration.decoding import DECODER_VERSION, value_sources
from knxplain.configuration.reader import compile_read_plan
from knxplain.configuration.image import IMAGE_VERSION, inventory, build_image, verify_image
from knxplain.configuration.table_formats import TableCapacityError, fixed_flags
from knxplain.configuration.tables import TableConfigurationError
from knxplain.configuration.archive import package_image
from knxplain.devices.facts import PROBLEM_KEY, dummy_device_text, identity_only_text, is_identity_only
from knxplain.devices.keys import require_device_id
from knxplain.devices.readings import reading_bytes
from knxplain.products.database import ProductDatabaseError, file_hash, product_files, xml_database
from knxplain.downloads.policy import describe_selector_policy, validate_selector_policy
from knxplain.i18n import message, t, t_plural

Row = dict[str, Any]


RESET_PASSES = 5


class ConfigurationError(ValueError):
    """A manufacturer configuration cannot be described or prepared."""


def _unusable_reading(error) -> str:
    return t("Stored reading not usable: {error}", error=error)


def _readdress_pending() -> str:
    return t("After the address change, read fresh first and check the retained draft.")


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _links(model: ProjectModel, address: str) -> list[list]:
    return sorted([obj.number, ga] for obj in model.objects.values() if obj.device == address
                  for ga in obj.group_addresses)


def device_activation(app, known, record):
    """Object activation from the device first. With a reading its captured links are evidence, without one only
    decoded values and manufacturer defaults decide (no real write uses that variant)."""
    from knxplain.configuration.activation_resolution import resolve_activation
    if record is None:
        return resolve_activation(app, known)
    tables = record["snapshot"].get("tables") or {}
    return resolve_activation(app, known, {row[0] for row in tables.get("links", [])})


def _object_rows(app, template, activation) -> list[Row]:
    """Preview rows per object reference with the product template state and the resolved device activation."""
    rows = [{"id": key, "number": ref.number, "text": ref.text, "function": ref.function_text,
             "dpts": list(ref.datapoint_types), "sends": ref.sends, "receives": ref.receives,
             "template_active": key in template,
             "activation": {"state": activation.numbers.get(ref.number), "source": activation.sources.get(ref.number)}}
            for key, ref in app.object_refs().items()]
    return sorted(rows, key=lambda obj: (obj["number"] if obj["number"] is not None else -1, obj["id"]))


def _conflict_rows(activation) -> list[Row]:
    return [{"object_number": n, "reason": activation.conflicts[n]} for n in sorted(activation.conflicts)]


def _activation_change(app, device, record, requested) -> tuple[set, set]:
    """Object numbers the requested values activate and deactivate against the device activation. A request that
    leaves a device- or link-decided object undecided needs project values; a manufacturer default is an
    assumption, not device proof, so opening it loses no known state."""
    from knxplain.configuration.activation_resolution import DEFAULT, requested_activation
    from knxplain.configuration.decoding import decode_snapshot
    snapshot = record["snapshot"]
    known = decode_snapshot(app, snapshot, address=device['individual_address'],
                            product_sha256=snapshot['source_sha256'])['values']
    before = device_activation(app, known, record)
    after = requested_activation(app, before, {**known, **requested}).numbers
    activated = {n for n, state in after.items() if state is True and before.numbers.get(n) is not True}
    deactivated = {n for n, state in after.items() if state is False and before.numbers.get(n) is not False}
    opened = sorted(n for n, state in after.items()
                    if state is None and before.numbers.get(n) is not None and before.sources.get(n) != DEFAULT)
    if opened:
        raise ConfigurationError(t("Changed object activation needs missing project values (objects {objects}).",
                                   objects=", ".join(map(str, opened))))
    return activated, deactivated


class ConfigurationDraft:
    def __init__(self, model: Callable[[], ProjectModel], products: list[Path], path: Path | None = None,
                 effective_model: Callable[[], ProjectModel] | None = None,
                 project_application_source: Callable[[str], bytes | None] | None = None,
                 profiles_directory: Path | None = None, rewrite_stale_links: Callable[[], bool] | None = None) -> None:
        self.model, self.products, self.path = model, products, path
        self.rewrite_stale_links = rewrite_stale_links or (lambda: False)
        self.effective_model = effective_model or model
        from knxplain.devices.profile_store import DeviceProfileStore
        self.profiles_directory = profiles_directory or (path.parent / 'device-profiles' if path is not None else None)
        self.profile_store = (
            DeviceProfileStore(self.profiles_directory) if self.profiles_directory is not None else None
        )
        self.project_application_source = project_application_source
        self._lock = threading.RLock()
        self._entries: dict[str, Row] = {}
        self._notes: list[dict[str, str]] = []
        self._apps: dict[tuple[str, str], Application] = {}
        self._index = None
        if path is not None and path.exists():
            try:
                data = json.loads(path.read_text())
                reject_unsupported_artifact(data, 'knxplain-configuration-draft', 'devices')
                if (
                    not isinstance(data, dict)
                    or data.get("format") != "knxplain-configuration-draft"
                    or data.get("version") != 2
                    or not isinstance(data.get("devices"), dict)
                ):
                    raise ConfigurationError(t("The configuration draft has an unknown format."))
                for address, entry in data["devices"].items():
                    require_device_id(address)
                    if (
                        not isinstance(entry, dict)
                        or not isinstance(entry.get("fingerprint"), str)
                        or not isinstance(entry.get("parameters"), dict)
                        or any(not isinstance(k, str) or not isinstance(v, str) for k, v in entry["parameters"].items())
                        or not isinstance(entry.get('download_options', {}), dict)
                        or any(
                            type(k) is not str or type(v) is not str
                            for k, v in entry.get('download_options', {}).items()
                        )
                    ):
                        raise ConfigurationError(t("The configuration draft contains invalid values."))
                self._entries = data["devices"]
            except UnsupportedArtifact:
                raise
            except (ValueError, OSError):
                backup = path.with_name(path.name + ".broken-" + uuid.uuid4().hex[:8])
                logging.getLogger("knxplain").exception("The configuration draft can't be read; received in %s", backup)
                path.rename(backup)

    def product_index(self) -> dict:
        """The applications of all product files, rebuilt only when a product file changed."""
        files = product_files(self.products)
        signature = tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size) for path in files)
        if self._index is None or self._index[0] != signature:
            self._index = (signature, index_applications(files))
        return self._index[1]

    def product_data(self, device: Row, index: dict | None = None) -> Row:
        """Whether the product data of the application of a device lies in the project. `can_adopt` offers the
        button."""
        source = device.get('product_source', 'product')
        index = self.product_index() if index is None else index
        if any(entry['id'] == device.get('application') for entry in index.values()):
            return {'state': 'exact', 'source': source, 'can_adopt': source == 'device'}
        match = re.match(r"^M-([0-9A-Fa-f]{4})_A-([0-9A-Fa-f]+)-([0-9A-Fa-f]+)-", device.get('application') or '')
        if not match or device.get(PROBLEM_KEY):
            return {'state': 'unknown', 'source': source, 'can_adopt': False}
        manufacturer, number, version = (int(part, 16) for part in match.groups())
        found = closest_application(index, manufacturer, number, version)
        state = 'missing' if found is None else 'exact' if found[1] == version else 'other_version'
        return {'state': state, 'source': source, 'can_adopt': state == 'exact' and source == 'device'}

    def profile_path(self, device_id: str) -> Path:
        require_device_id(device_id)
        if self.profile_store is None:
            raise ConfigurationError(t("No profile folder available."))
        return self.profile_store.path(self.model().device_configuration_identity(device_id))

    def stale_links(self, address: str) -> list[list]:
        """Links the stored reading shows in the device but the project (with its link draft) no longer has. Only after
        a new start with
        new links (guided setup, relink or fresh); otherwise the device keeps precedence and nothing is stale. A job of
        a device with
        stale links rewrites its tables with the links of the project; the next reading shows none, so this ends by
        itself."""
        if not self.rewrite_stale_links():
            return []
        record = self.reading(address)
        links = (((record or {}).get("snapshot") or {}).get("tables") or {}).get("links") or []
        project = {tuple(row) for row in _links(self.effective_model(), address)}
        return sorted(list(row) for row in links if tuple(row) not in project)

    def reading(self, device_id: str) -> Row | None:
        """The stored reading record of the device profile, or None."""
        require_device_id(device_id)
        if self.profile_store is None:
            return None
        try:
            return self.profile_store.reading(self.model().device_configuration_identity(device_id))
        except ValueError:
            return None

    def fixed_flags(self, address: str) -> frozenset[str]:
        """Flags the device's mask does not take from the project; empty without a readable application."""
        try:
            app = self._catalog(address)[0]
        except (KeyError, ValueError):
            return frozenset()
        return fixed_flags(app)

    def reading_bytes(self, device_id: str) -> bytes | None:
        record = self.reading(device_id)
        return None if record is None else reading_bytes(record)

    def _catalog(self, address: str) -> tuple[Application, Path, Row, str, bool]:
        require_device_id(address)
        model = self.model()
        if not model.has_device(address):
            raise KeyError(address)
        if model.is_dummy(address):
            raise ConfigurationError(dummy_device_text())
        device = model.device_configuration_identity(address)
        if device.get(PROBLEM_KEY):
            raise ConfigurationError(device[PROBLEM_KEY]["detail"])
        if is_identity_only(device):
            raise ConfigurationError(identity_only_text())
        application_id = device.get("application") or ""
        match = re.match(r"^M-([0-9A-Fa-f]{4})_A-([0-9A-Fa-f]+)-([0-9A-Fa-f]+)-", application_id)
        if not match:
            raise ConfigurationError(t("No application that can be evaluated is stored for this device."))
        files = product_files(self.products)
        selected, same_version = None, True
        for path in files:
            try:
                header = next((h for h in list_applications(path) if h["Id"] == application_id), None)
            except (OSError, ValueError, zipfile.BadZipFile, ElementTree.ParseError):
                continue
            if header:
                selected = {"file": path, "id": application_id}
                break
        if selected is None:
            manufacturer, number, version = (int(part, 16) for part in match.groups())
            nearest = closest_application(index_applications(files), manufacturer, number, version)
            selected, same_version = (nearest[0], nearest[1] == version) if nearest else (None, False)
        if selected is None:
            raise ConfigurationError(t("The product folder has no readable description of this application."))
        path = selected["file"]
        checksum = file_hash(xml_database(path))
        key = (checksum, selected["id"])
        if key not in self._apps:
            try:
                app = Application.load(path, selected["id"])
            except (zipfile.BadZipFile, ElementTree.ParseError, OSError) as error:
                raise ConfigurationError(t("The application data are damaged or not readable.")) from error
            if app is None:
                raise ConfigurationError(t("The chosen application cannot be read."))
            if len(self._apps) >= 32:
                self._apps.clear()
            self._apps[key] = app
        fingerprint = _digest({"device": device, "product_sha256": checksum, "application": selected["id"]})
        if self.project_application_source is not None:
            source = self.project_application_source(address)
            if source is not None:
                if type(source) is not bytes:
                    raise ConfigurationError(t("Project application XML bytes required"))
                fingerprint = _digest(
                    {'base': fingerprint, 'project_application_sha256': hashlib.sha256(source).hexdigest()}
                )
        return self._apps[key], path, device, fingerprint, same_version

    def describe(self, address: str, values: dict[str, str] | None = None, fingerprint: str | None = None,
                 download_options: dict[str, str] | None = None) -> Row:
        app, path, device, token, same_version = self._catalog(address)
        try:
            if not same_version:
                raise ConfigurationError(
                    t("A description of the application version that is really loaded is needed for the reading.")
                )
            read_plan = compile_read_plan(app)
            read_support = {
                "supported": True,
                "segments": len(read_plan["segments"]),
                "properties": len(read_plan["properties"]),
            }
        except (ValueError, TypeError) as error:
            read_support = {"supported": False, "reason": message(error)}
        baseline, sources = {}, {}
        device_profile = None
        reading = {"available": False, "captured_at": None, "complete": False}
        if self.profile_store is not None:
            try:
                stored_reading = self.profile_store.reading(device)
            except ValueError as error:
                stored_reading = None
                reading["error"] = _unusable_reading(error)
            if stored_reading is not None:
                token = _digest(
                    {
                        "catalog": token,
                        "reading_sha256": self.profile_store.reading_digest(device),
                        "decoder_version": DECODER_VERSION,
                        "image_version": IMAGE_VERSION,
                    }
                )
                try:
                    checksum = file_hash(xml_database(path))
                    report, device_profile = self.profile_store.load(app, address=device['individual_address'],
                        product_sha256=checksum, device=device)
                    baseline, sources = report['values'], value_sources(report)
                    reading.update(
                        available=True,
                        captured_at=report["captured_at"],
                        complete=report["visible_parameters_complete"],
                        visibility_reliable=report["visibility_reliable"],
                        decoded_count=report["decoded_count"],
                        coverage_complete=report["coverage_complete"],
                        unread_segments=report["unread_segments"],
                        reference_count=report["reference_count"],
                        unknown=[r for r in report["parameters"] if r["status"] != "decoded"],
                    )
                    try:
                        snapshot = stored_reading["snapshot"]
                        reading["restoration"] = inventory(
                            app,
                            snapshot,
                            address=device['individual_address'],
                            product_sha256=file_hash(xml_database(path)),
                            decoded=report,
                        )
                    except (ValueError, KeyError, TypeError) as error:
                        reading["restoration"] = {"restore_ready": False, "download_ready": False,
                                                  "error": message(error)}
                except (ValueError, KeyError, TypeError, OSError) as error:
                    reading["error"] = _unusable_reading(error)
        with self._lock:
            saved = copy.deepcopy(self._entries.get(address))
        pending = saved if saved and (saved.get('readdress_pending') or saved.get('review_required')) else None
        if pending:
            saved = None
        if download_options is None:
            download_options = saved.get('download_options', {}) if saved and values is None else {}
        if fingerprint is not None and fingerprint != token:
            raise ConfigurationError(
                t(
                    "The project, the product file or the stored reading changed. Please reload the device page and "
                    "check again."
                )
            )
        if values is None:
            if saved is not None and saved.get("fingerprint") != token:
                raise ConfigurationError(
                    t(
                        "The stored configuration draft no longer matches the project, the product file or the stored "
                        "reading. Discard the draft and check again."
                    )
                )
            values = saved["parameters"] if saved else {}
        if len(values) > 1024:
            raise ConfigurationError(t("Too many parameter changes in one request."))
        effective_values, _ = validate_selector_policy(app, download_options, {**baseline, **values})
        download_fields = describe_selector_policy(app, download_options, {**baseline, **values})
        download_ids = {f['id'] for f in download_fields}
        if set(values) & download_ids:
            raise ConfigurationError(t("Please give download decisions apart from parameter changes."))
        rows = validate_parameters(app, values, baseline={**baseline, **download_options})
        for row in rows:
            row["value_source"] = sources.get(row["id"], "manufacturer_default")
        before, after = app.visible_object_refs(baseline), app.visible_object_refs(effective_values)
        activation = device_activation(app, baseline, stored_reading if reading["available"] else None)
        objects = _object_rows(app, after, activation)
        linked = [
            obj for obj in self.effective_model().objects.values() if obj.device == address and obj.group_addresses
        ]
        impacts = []
        for obj in linked:
            ref_id = app.id + "_" + obj.id.split("/", 1)[1]
            if ref_id not in after:
                impacts.append(
                    {
                        "object_number": obj.number,
                        "label": obj.label,
                        "addresses": list(obj.group_addresses),
                        "reason": t(
                            "Linked in the project or in the link draft, but not clearly active in this preview."
                        ),
                    }
                )
        by_id = {row["id"]: row for row in rows}
        edits = [
            {
                "id": key,
                "label": f"{by_id[key]['group']} › {by_id[key]['text']}",
                "device_value": baseline.get(key),
                "default": by_id[key]["default"],
                "requested": value,
                "local": by_id[key].get("local") is True,
                "written": by_id[key].get("written") is not False,
            }
            for key, value in values.items()
        ]
        blockers = [
            t(
                "This preview gives no release for execution. The programming job checks the device profile, the full "
                "image and the load procedure."
            )
        ]
        flag_changes = pending_flag_changes(self.model()._raw, address)
        stale = self.stale_links(address)
        if pending:
            blockers.append(t("The retained parameter draft needs a new check after the project change."))
        if reading["complete"]:
            blockers.append(t("The state that was read must be compared with the device again before a transfer."))
            warnings = [t("The object preview is based on the stored reading plus the draft. It is not a live query.")]
        else:
            blockers.append(t("The parameter values were not decoded from the device completely and reliably."))
            warnings = [
                t(
                    "The object preview uses manufacturer defaults for unknown values. So the device state is not "
                    "fully proven."
                )
            ]
        if reading.get("error"):
            warnings.append(reading["error"])
        warnings.extend(row["reason"] for row in _conflict_rows(activation))
        warnings.extend(script_notes(app))
        if device.get("application") != app.id:
            blockers.append(
                t("The full application ID differs from the project. Check the compatibility before a download.")
            )
        if not same_version:
            blockers.append(t("The product file describes another version. A checked parameter migration is missing."))
        if impacts:
            blockers.append(t("Linked project objects are not clearly active in the preview. Check the links."))
        return {
            "device": address,
            "address": device["individual_address"],
            "name": self.model().device_name(address),
            "fingerprint": token,
            "project_application": device.get("application"),
            "application": app.id,
            "file": path.name,
            "exact_application": device.get("application") == app.id,
            "same_version": same_version,
            "mask": None if app.mask_version is None else f"0x{app.mask_version:04X}",
            "device_id": device.get("device_id"),
            "profile_name": device.get("profile_name"),
            "device_profile": device_profile,
            "device_values_known": reading["complete"],
            "reading": reading,
            "read_support": read_support,
            "basis": "device_snapshot" if reading["complete"] else "mixed" if baseline else "manufacturer_defaults",
            "proposals": values,
            "download_options": dict(download_options),
            "download_option_fields": download_fields,
            "pending_address_proposal": pending,
            "flag_changes": flag_changes,
            "link_draft": _links(self.effective_model(), address) != _links(self.model(), address) or bool(stale),
            "stale_links": stale,
            "parameters": [r for r in rows if r["visible"] and r['id'] not in download_ids],
            "functions": objects,
            "plan": {
                "download_ready": False,
                "written": False,
                "edits": edits,
                "blockers": blockers,
                "restoration": reading.get("restoration"),
                "warnings": warnings,
                "template_added": sorted(after - before),
                "template_removed": sorted(before - after),
                "comparison_basis": "device_snapshot" if reading["complete"] else "manufacturer_defaults",
                "link_impacts": impacts,
                "activation_conflicts": _conflict_rows(activation),
                "steps": [
                    t("Read the device state and the application and compare them"),
                    t("Calculate the parameter image and the active objects from a complete configuration"),
                    t("Check links, table capacities and load procedures"),
                    t("Transfer the checked image and read the result back"),
                ],
            },
        }

    def refuse_secure_links(self, app, links) -> None:
        """A secure-capable device must not get a table rebuild with a project group address marked data secure."""
        from knxplain.configuration.tables import refuse_secure_group_links, secure_group_addresses
        try:
            refuse_secure_group_links(
                app, links, secure_group_addresses(self.effective_model()._raw['group_addresses'])
            )
        except TableConfigurationError as error:
            raise ConfigurationError(*error.args) from error

    def offline_image(self, address: str, values: dict[str, str], fingerprint: str, download_options=None) -> Row:
        """Generate and independently regenerate an artifact without bus access."""
        flag_changes = pending_flag_changes(self.model()._raw, address)
        if self._entries.get(address, {}).get('readdress_pending'):
            raise ConfigurationError(_readdress_pending())
        self.describe(address, values, fingerprint, download_options)
        app, product, device, _, _ = self._catalog(address)
        record = self.reading(address)
        if record is None:
            raise ConfigurationError(t("No saved reading available."))
        snapshot = record["snapshot"]
        table_configuration = None
        effective_links = _links(self.effective_model(), address)
        activated,deactivated=_activation_change(app,device,record,{**values,**(download_options or {})})
        link_draft=effective_links != _links(self.model(), address) or bool(self.stale_links(address))
        if flag_changes or link_draft or activated or deactivated:
            flags={}
            first_linked = (
                (
                    {row[0] for row in effective_links}
                    - {row[0] for row in (snapshot.get('tables') or {}).get('links', [])}
                    - deactivated
                )
                if link_draft
                else set()
            )
            for object_id,obj in self.model()._raw['communication_objects'].items():
                if obj['device_id'] != address or not (
                    object_id in flag_changes or obj['number'] in activated or obj['number'] in first_linked
                ):
                    continue
                key=str(obj['number'])
                if key in flags and flags[key] != obj['flags']:
                    raise ConfigurationError(t("Contradicting flags for the same object number."))
                flags[key]=dict(obj['flags'])
            if 'links' not in (snapshot.get('tables') or {}):
                raise ConfigurationError(t("The reading holds no communication tables."))
            intended_links=effective_links if link_draft else snapshot['tables']['links']
            table_configuration = {
                'links': [list(row) for row in intended_links if row[0] not in deactivated],
                'flags': flags,
            }
            self.refuse_secure_links(app,table_configuration['links'] + effective_links)
        checksum = file_hash(xml_database(product))
        source = self.project_application_source(address) if self.project_application_source is not None else None
        if source is not None:
            from knxplain.configuration.project_policy import project_policy
            _, context = project_policy(app, source)
            if context['source_application'] != device.get('application'):
                raise ConfigurationError(t("Project application policy does not match the selected project device"))
        try:
            image = build_image(app, snapshot, values, address=device['individual_address'], product_sha256=checksum,
                                project_application_xml=source,
                                load_context={'load_selector_values': download_options} if download_options else None,
                                table_configuration=table_configuration)
        except (TableCapacityError, TableConfigurationError) as error:
            raise ConfigurationError(*error.args) from error
        verify_image(app, image, address=device['individual_address'], product_sha256=checksum)
        self.describe(address, values, fingerprint, download_options)
        return image

    def offline_archive(self, address: str, values: dict[str, str], fingerprint: str, download_options=None) -> bytes:
        image = self.offline_image(address, values, fingerprint, download_options)
        _, product, _, _, _ = self._catalog(address)
        raw = package_image(image, xml_database(product).read_bytes(), self.reading_bytes(address))
        self.describe(address, values, fingerprint, download_options)
        return raw

    def save(self, address: str, values: dict[str, str], fingerprint: str, download_options=None) -> Row:
        with self._lock:
            if self._entries.get(address, {}).get('readdress_pending'):
                raise ConfigurationError(_readdress_pending())
            if self._entries.get(address, {}).get('review_required'):
                raise ConfigurationError(
                    t("A retained configuration draft of this device waits for review. Check or discard it first.")
                )
            result = self.describe(address, values, fingerprint, download_options)
            entries = copy.deepcopy(self._entries)
            if values or download_options:
                entries[address] = {"fingerprint": fingerprint, "parameters": dict(values)}
                entries[address]["reading_sha256"] = self._reading_digest(address) or ""
                entries[address]["saved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                if download_options:
                    entries[address]['download_options'] = dict(download_options)
            else:
                entries.pop(address, None)
            self._set(entries)
            return result

    def reset_to_defaults(self, address: str) -> Row:
        """Save a draft that sets every visible, editable field written to the device back to the default of its
        manufacturer (guided
        setup "Neu beginnen", decision E10). A default can show other fields, so it is applied until nothing changes.
        Local texts and
        fields without device memory keep their draft values. Without product data the description refuses
        (ConfigurationError)."""
        description = self.describe(address)
        fingerprint, values = description["fingerprint"], dict(description.get("proposals") or {})
        app = self._catalog(address)[0]
        baseline = {r["id"]: r["device_value"] for r in description["parameters"] if r.get("device_value") is not None}

        def kept(r):
            return r["visible"] and r["editable"]
        for _ in range(RESET_PASSES):
            rows = {r["id"]: r for r in describe_parameters(app, values, baseline=baseline)}
            values = {key: value for key, value in values.items() if key in rows and kept(rows[key])}
            wrong = {key: r["default"] for key, r in rows.items() if kept(r) and r.get("local") is not True
                     and r.get("written") is not False and r["value"] != r["default"]}
            if not wrong:
                break
            values.update(wrong)
        return self.save(
            address, {key: value for key, value in values.items() if baseline.get(key) != value}, fingerprint
        )

    def read_target(self, address: str, fingerprint: str) -> tuple[Application, str]:
        description = self.describe(address, {}, fingerprint)
        if not description["read_support"]["supported"]:
            raise ConfigurationError(description["read_support"]["reason"])
        app, path, _, _, _ = self._catalog(address)
        return app, file_hash(xml_database(path))

    def remove(self, address: str) -> None:
        require_device_id(address)
        with self._lock:
            self._set({key: value for key, value in self._entries.items() if key != address})

    def clear(self) -> None:
        with self._lock:
            self._set({})

    def rebase(self) -> list[str]:
        with self._lock:
            kept, dropped = {}, []
            for address, record in self._entries.items():
                if record.get('readdress_pending') and self.model().has_device(address):
                    kept[address] = record
                    try:
                        current = self.describe(address, {})
                        if current['reading']['complete']:
                            checked = self.describe(
                                address, record['parameters'], download_options=record.get('download_options', {})
                            )
                            kept[address] = {k: copy.deepcopy(v) for k, v in record.items()
                                             if k not in {'readdress_pending', 'previous_address'}}
                            kept[address]['fingerprint'] = checked['fingerprint']
                    except (KeyError, ValueError, OSError):
                        pass
                    continue
                try:
                    self.describe(
                        address, record["parameters"], record["fingerprint"], record.get('download_options', {})
                    )
                    kept[address] = record
                except (KeyError, ValueError, OSError) as stale:
                    followed = self._follow_reading(address, record, stale, dropped)
                    if followed is not None:
                        kept[address] = followed
            if dropped or kept != self._entries:
                self._set(kept)
            return dropped

    def _reading_digest(self, address: str) -> str | None:
        try:
            return self.profile_store.reading_digest(self.model().device_configuration_identity(address))
        except (AttributeError, KeyError, ValueError):
            return None

    def _device_values(self, address: str) -> dict[str, str]:
        app, path, device, _, _ = self._catalog(address)
        report, _ = self.profile_store.load(app, address=device['individual_address'],
                                            product_sha256=file_hash(xml_database(path)), device=device)
        return report['values']

    def _follow_reading(self, address: str, record: Row, stale: Exception, dropped: list[str]) -> Row | None:
        """The parameter draft of a device against its new reading, the device's new actual state.

        Values the device shows now are fulfilled and leave the draft, the others stay as changes against the new
        reading and the draft is bound to it. A value that does not fit the new reading leaves the draft with a
        note naming it. Only a draft made against another reading may follow; one invalidated by project
        or product data is dropped."""
        label = self.model().device_name(address) if self.model().has_device(address) else address
        try:
            current = self._reading_digest(address) or ''
            if record.get('reading_sha256') is None or record['reading_sha256'] == current or not current:
                raise stale
            device = self._device_values(address)
            open_values = {key: value for key, value in record['parameters'].items() if device.get(key) != value}
            options = record.get('download_options', {})
            if not open_values and not options:
                self._note(
                    "fulfilled",
                    t(
                        "Configuration draft for {label}: The parameters arrived in the device, the draft ends.",
                        label=label,
                    ),
                )
                return None
            valid, rejected = self._valid_subset(address, open_values, options)
            for key, error in rejected.items():
                self._note("dropped", t("Configuration draft for {label}: {parameter} = {value} discarded ({error}).",
                                        label=label, parameter=self._parameter_text(address, key),
                                        value=open_values[key], error=error))
            if not valid and not options:
                dropped.append('config-' + address)
                return None
            checked = self.describe(address, valid, None, options)
        except (KeyError, ValueError, OSError) as error:
            dropped.append('config-' + address)
            self._note("dropped", t("Configuration draft discarded for {label}: {error}", label=label, error=error))
            return None
        self._note("open", t_plural(
            "Configuration draft for {label}: The new device state is the base, {count} change stays open.",
            "Configuration draft for {label}: The new device state is the base, {count} changes stay open.",
            len(valid), label=label))
        return {**record, 'fingerprint': checked['fingerprint'], 'parameters': valid, 'reading_sha256': current}

    def _valid_subset(self, address: str, values: dict[str, str], options: dict[str, str]) -> tuple[dict, dict]:
        """The values that validate against the new reading, together with the ones accepted before, and the
        errors of the others. Repeats while a value becomes valid through another (a parameter shown by it)."""
        valid, rejected = {}, dict.fromkeys(values)
        progress = True
        while rejected and progress:
            progress = False
            for key in list(rejected):
                try:
                    self.describe(address, {**valid, key: values[key]}, None, options)
                except (KeyError, ValueError, OSError) as error:
                    rejected[key] = error
                else:
                    valid[key] = values[key]
                    del rejected[key]
                    progress = True
        return valid, rejected

    def _parameter_text(self, address: str, key: str) -> str:
        try:
            rows = {row['id']: row['text'] for row in describe_parameters(self._catalog(address)[0])}
        except (KeyError, ValueError, OSError):
            rows = {}
        return rows.get(key) or key

    def _note(self, kind: str, text: str) -> None:
        """`kind`: fulfilled (the device holds the values), open (changes stay) or dropped. The view reads it, not the
        text."""
        self._notes.append({"kind": kind, "text": text})

    def take_outcomes(self) -> list[dict[str, str]]:
        """The notes of the last reconciliations as {kind, text}, once."""
        with self._lock:
            notes, self._notes = self._notes, []
        return notes

    def take_notes(self) -> list[str]:
        """The texts of the last reconciliations, once."""
        return [note["text"] for note in self.take_outcomes()]

    def entries(self):
        with self._lock:
            return copy.deepcopy(self._entries)

    def reload(self):
        """Load a published local transaction before project-change notifications."""
        fresh = ConfigurationDraft(self.model, self.products, self.path,
            effective_model=self.effective_model,
            project_application_source=self.project_application_source, profiles_directory=self.profiles_directory)
        with self._lock:
            self._entries = fresh.entries()

    def plans(self) -> list[Row]:
        with self._lock:
            addresses = list(self._entries)
            saved = {address: entry.get("saved_at") for address, entry in self._entries.items()}
        addresses += sorted(self._link_draft_devices() - set(addresses))
        result = []
        for address in addresses:
            try:
                result.append({**self.describe(address), "saved_at": saved.get(address)})
            except (ValueError, KeyError, OSError) as error:
                result.append(
                    {
                        "device": address,
                        "name": self.model().device_name(address),
                        "plan": {"download_ready": False, "written": False, "edits": [], "blockers": [message(error)]},
                    }
                )
        return result

    def summary(self) -> list[Row]:
        """Per device with a draft: {device, edits, saved_at}. `edits` counts the parameter changes that reach the
        device, like `plans()` shows them, but `describe` runs only for devices that hold parameter values."""
        with self._lock:
            entries = copy.deepcopy(self._entries)
        addresses = list(entries) + sorted(self._link_draft_devices() - set(entries))
        return [{"device": address, "edits": self._reaching_edits(address, entries.get(address)),
                 "saved_at": (entries.get(address) or {}).get("saved_at")} for address in addresses]

    def _reaching_edits(self, address: str, entry: Row | None) -> int:
        if not entry or not entry.get("parameters") or entry.get("readdress_pending") or entry.get("review_required"):
            return 0
        try:
            edits = self.describe(address)["plan"]["edits"]
        except (ValueError, KeyError, OSError):
            return 0
        return sum(1 for edit in edits if not (edit.get("local") is True or edit.get("written") is False))

    def _link_draft_devices(self) -> set[str]:
        """Devices whose links the connection draft changes: their tables need a job even without parameter values.
        A dummy device has no tables on the bus, so it never needs one."""
        before, after = self.model().objects, self.effective_model().objects
        changed = {
            obj.device
            for key, obj in after.items()
            if key not in before or before[key].group_addresses != obj.group_addresses
        }
        if (
            self.rewrite_stale_links()
        ):  # after a new start: also every device that still holds links the project dropped
            changed |= {row["id"] for row in self.model().device_summaries() if self.stale_links(row["id"])}
        return {device for device in changed if not self.model().is_dummy(device)}

    def _set(self, entries: dict[str, Row]) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(
                    {"format": "knxplain-configuration-draft", "version": 2, "devices": entries},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            os.replace(temporary, self.path)
        self._entries = entries
