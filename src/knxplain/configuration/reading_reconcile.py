"""The step every stored device reading triggers on the project: the reading is the device's new actual state.

Objects, links and communication flags of the device follow the reading (the device wins). Drafts that refer to the
old state are reconciled by their own stores afterwards (ConfigurationDraft.rebase, DraftStore.rebase). Nothing here
writes a device.
"""
from __future__ import annotations

from typing import Any

from knxplain.configuration.communication_tables import reset_unlinked_communication
from knxplain.configuration.table_formats import fixed_flags
from knxplain.configuration.tables import captured_object_flags
from knxplain.devices.adoption import sync_links_from_device
from knxplain.devices.objects import reconcile_objects
from knxplain.projects.object_flags import reconcile_flag_changes

Raw = dict[str, Any]


def reconcile_project_with_reading(
    raw: Raw, address: str, app, snapshot: Raw, values: dict[str, str]
) -> tuple[Raw, list[str]]:
    """The project after a new reading of the device `address`, plus the German notes of what changed."""
    links = (snapshot.get('tables') or {}).get('links')
    linked = None if links is None else {number for number, _ in links}
    new, notes = reconcile_objects(raw, address, app, values, linked)
    if links is not None:
        new, link_notes = sync_links_from_device(
            new, address, app, values, {(number, group) for number, group in links}
        )
        notes = notes + link_notes
    captured = captured_object_flags(app, snapshot)
    if captured is not None:
        new, flag_notes = reconcile_flag_changes(new, address, captured, fixed_flags(app), _resets_unlinked(app))
        notes = notes + flag_notes
    return new, notes


def _resets_unlinked(app) -> bool:
    try:
        return reset_unlinked_communication(app)
    except ValueError:
        return False
