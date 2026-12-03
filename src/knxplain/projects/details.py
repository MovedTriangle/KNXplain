"""Project name, address, the way to reach the bus and the view. Pure functions on project data, like edit.py.

The name lives in the metadata block and in `info`. The address is a metadata field. The communication
setting is `settings.communication` and says how the app reaches the KNX bus; only `ip` (a KNX/IP gateway) exists so far.
"""
from __future__ import annotations

import copy
import ipaddress
import re
from typing import Any

from knxplain.i18n import t
from knxplain.projects.editing import EditError, _clean_name

Raw = dict[str, Any]
ADDRESS_FIELDS = ("street", "postal_code", "city", "country")
COMMUNICATION_TYPES = ("ip",)
MAX_TEXT_LENGTH = 120
_HOSTNAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


def clean_address(address: Raw) -> Raw:
    unknown = set(address) - set(ADDRESS_FIELDS)
    if unknown:
        raise EditError(t("Unknown address field: {fields}.", fields=", ".join(sorted(unknown))))
    cleaned = {field: " ".join(str(address.get(field, "")).split()) for field in ADDRESS_FIELDS}
    if any(len(value) > MAX_TEXT_LENGTH for value in cleaned.values()):
        raise EditError(t("An address field may be at most {max} characters long.", max=MAX_TEXT_LENGTH))
    return cleaned


def clean_communication(communication: Raw | None) -> Raw | None:
    """None means: no connection to a bus is configured."""
    if not communication:
        return None
    kind = communication.get("type")
    if kind not in COMMUNICATION_TYPES:
        raise EditError(t("Unknown connection type. Possible: {types}.", types=", ".join(COMMUNICATION_TYPES)))
    host = str(communication.get("host", "")).strip()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not _HOSTNAME.match(host):
            raise EditError(t("This is neither a valid IP address nor a valid host name of the gateway.")) from None
    return {"type": kind, "host": host}


def advanced_view(meta: Raw) -> bool:
    """The advanced view (`settings.view.advanced`, additive in project format 6) shows the views for experts, so far the matrix."""
    view = meta.get("settings", {}).get("view")
    return isinstance(view, dict) and view.get("advanced") is True


def project_details(meta: Raw) -> Raw:
    """What the configuration page shows."""
    address = {field: meta.get("address", {}).get(field, "") for field in ADDRESS_FIELDS}
    return {"name": meta["name"], "address": address, "communication": meta.get("settings", {}).get("communication"),
            "advanced_view": advanced_view(meta)}


def change_details(raw: Raw, meta: Raw, name: str, address: Raw, communication: Raw | None,
                   advanced: bool | None = None) -> tuple[Raw, Raw, list[str]]:
    """Return the changed project data, the changed metadata fields and messages for the user. `advanced` None keeps the view.
    A `settings.language` of an older version is dropped: the language belongs to the installation (knxplain.toml)."""
    cleaned_name, cleaned_address, cleaned_communication = _clean_name(name), clean_address(address), clean_communication(communication)
    before = project_details(meta)
    wanted_view = before["advanced_view"] if advanced is None else advanced
    new = copy.deepcopy(raw)
    new["info"]["name"] = cleaned_name
    settings = {key: value for key, value in meta.get("settings", {}).items() if key not in ("communication", "view", "language")}
    if cleaned_communication:
        settings["communication"] = cleaned_communication
    if wanted_view:
        settings["view"] = {"advanced": True}
    messages = [text for changed, text in (
        (cleaned_name != before["name"], t("Project name changed from “{old}” to “{new}”", old=before["name"], new=cleaned_name)),
        (cleaned_address != before["address"], t("Address changed")),
        (cleaned_communication != before["communication"], _communication_message(cleaned_communication)),
        (wanted_view != before["advanced_view"], t("Advanced view switched on") if wanted_view else t("Advanced view switched off")),
    ) if changed]
    meta_update = {"name": cleaned_name, "address": cleaned_address, "settings": settings}
    return new, meta_update, messages


def _communication_message(communication: Raw | None) -> str:
    if communication is None:
        return t("Bus connection removed")
    return t("Bus connection: KNX/IP gateway {host}", host=communication["host"])
