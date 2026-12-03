"""Drop the existing links of a project for a new start (guided setup, start modes "Neu beginnen" and "Neu verknüpfen", decision E9).

Group addresses with their names, the links of every communication object and every function go. Devices, rooms, parameters, the
addressing scheme and the names of the main and middle groups stay: new addresses come from the scheme. No I/O, the input stays as
it is; the caller saves the result with a backup."""
from __future__ import annotations

import copy
from typing import Any

from knxplain.i18n import t

Raw = dict[str, Any]


def discard_links(raw: Raw) -> tuple[Raw, list[str]]:
    """A copy of the project without group addresses, links and functions, and one message with the numbers."""
    result = copy.deepcopy(raw)
    links = sum(len(obj.get("group_address_links") or []) for obj in result.get("communication_objects", {}).values())
    addresses, functions = len(result.get("group_addresses") or {}), len(result.get("function_units") or {})
    result["group_addresses"] = {}
    for obj in result.get("communication_objects", {}).values():
        obj["group_address_links"] = []
    result["function_units"] = {}
    return result, [t("{addresses} group addresses, {links} links and {functions} functions discarded",
                      addresses=addresses, links=links, functions=functions)]
