"""Mask-neutral communication tables (group objects, group addresses, associations).

Rules: docs/developer/configuration/communication-tables.md, section 1. The formatters of the masks write this model
into bytes.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.object_size import priority_code, size_code
from knxplain.devices.table_image import FREE_SLOT, parse_group_address
from knxplain.i18n import t
from knxplain.products.application import ObjectRef, _child

log = logging.getLogger("knxplain")

_EIB_EASY_OPTION = "EasyCtrlModeModeStyleEmptyGroupComTables"
_GAP_PRIORITY = priority_code("Low")


@dataclass(frozen=True)
class GroupObject:
    number: int
    active: bool
    flags: dict[str, bool]
    priority: int
    size_code: int


@dataclass(frozen=True)
class CommunicationTables:
    objects: tuple[GroupObject, ...]
    addresses: tuple[int, ...]
    associations: tuple[tuple[int, int, bool], ...]
    responders: frozenset[int]
    warnings: tuple[str, ...] = ()


def build_tables(app, *, flags: dict[int, dict], links: list[tuple[int, str, bool | None]], active: set[int],
                 reset_unlinked: bool, active_refs: dict[int, str] | None = None) -> CommunicationTables:
    """Object list, sorted address table and the associations of one device in project order.

    The list index is the object number up to the highest number of the application. Project flags apply
    to active objects only, all others keep the product defaults. Links are (object number, 'a/b/c', sending)
    and only links of active objects become associations, by object number and then in link order
    (LoadProjectData). Sending None marks a new connector, see `_sending`. The links carry no acknowledge
    information, so no address is a PL group responder and `responders` stays empty. Priority and size always
    come from the product: project format 6 stores only the six flags per object. `active_refs` maps an object
    number to its active ComObjectRef id, whose defaults, priority and size apply. A number without an entry
    uses its last ref in application order.
    """
    objects = _object_list(app, flags, active, active_refs or {})
    addresses, associations = _associations(_sending(links), active)
    linked = {number for _, number, _ in associations}
    easy = eib_easy_style(app, objects)
    objects = tuple(_communication(o, o.number in linked, reset_unlinked, easy) for o in objects)
    return CommunicationTables(objects, addresses, associations, frozenset())


def reset_unlinked_communication(app) -> bool:
    """False only if the ex-factory image holds the object table.

    It takes the ex-factory image from `Hardware2Program.LoadedImage` of the product. Its serialization is not
    documented (docs/developer/configuration/communication-tables.md, open point 5), so a product with such an image is
    rejected
    instead of guessed. Without one the rule applies.
    """
    if app.has_ex_factory_image:
        raise ValueError(t("The ex-factory image of the application is not supported."))
    return True


def reserved_slot_associations(tables: CommunicationTables) -> list[tuple[int, int]]:
    """Association entries (address index or FREE_SLOT, object number) of BCU1/BCU2.

    Entry i is reserved for the sending association of object i. A second sending association of an object
    is logged and appended as non-sending. Free slots take appended associations whose address is in no
    reserved slot, the rest stay FREE_SLOT.
    """
    slots: list[tuple[int, int] | None] = [None] * len(tables.objects)
    appended: list[tuple[int, int]] = []
    for address, number, sending in tables.associations:
        if sending and slots[number] is None:
            slots[number] = (address, number)
            continue
        if sending:
            log.error("Object %d has more than one sending assignment, address index %d is not sending.",
                      number, address)
        appended.append((address, number))
    _fill_free_slots(slots, appended)
    return [slot or (FREE_SLOT, index) for index, slot in enumerate(slots)] + appended


def _fill_free_slots(slots: list[tuple[int, int] | None], appended: list[tuple[int, int]]) -> None:
    for index, slot in enumerate(slots):
        if slot is not None:
            continue
        reserved = {s[0] for i, s in enumerate(slots) if s is not None and s[1] == i}
        match = next((entry for entry in appended if entry[0] not in reserved), None)
        if match is None:
            continue
        slots[index] = match
        appended.remove(match)


def _refs_by_number(app) -> dict[int, ObjectRef]:
    """One reference per object number; a later reference replaces an earlier one."""
    return {ref.number: ref for ref in app.object_refs().values() if ref.number is not None}


def _object_list(app, flags: dict[int, dict], active: set[int], active_refs: dict[int, str]) -> list[GroupObject]:
    refs = _refs_by_number(app)
    for number, ref_id in active_refs.items():
        ref = app.object_ref(ref_id)
        if ref is None or ref.number != number:
            raise ValueError(
                t(
                    "The active reference {reference} does not belong to group object {number}.",
                    reference=ref_id,
                    number=number,
                )
            )
        refs[number] = ref
    unknown = sorted(set(active) - refs.keys())
    if unknown:
        raise ValueError(t("Active group objects are missing in the application: {numbers}", numbers=unknown))
    length = max(refs, default=-1) + 1
    return [_object(number, refs.get(number), flags.get(number), number in active) for number in range(length)]


def _object(number: int, ref: ObjectRef | None, project: dict | None, active: bool) -> GroupObject:
    if ref is None:
        return GroupObject(number, False, dict.fromkeys(FLAGS, False), _GAP_PRIORITY, 0)
    values = {**ref.default_flags, **(project or {})} if active else ref.default_flags
    flags = {name: bool(values.get(name)) for name in FLAGS}
    return GroupObject(number, active, flags, priority_code(ref.priority), size_code(ref.object_size))


def sort_associations(associations) -> tuple[tuple[int, int, bool], ...]:
    """sending first, then object, then address index."""
    return tuple(sorted(associations, key=lambda e: (not e[2], e[1], e[0])))


def sending_block(associations) -> tuple[tuple[int, int, bool], ...]:
    """Read side of SortAssociationTable: the sending entries in front, one per linked object.

    The block ends at the first entry whose object repeats
    or whose (object, address index) descends. A linked object without entry in the block breaks this rule and is
    refused.
    """
    associations = list(associations)
    seen, previous, end = set(), None, len(associations)
    for position, (index, number, _) in enumerate(associations):
        if number in seen or (previous is not None and (number, index) < previous):
            end = position
            break
        seen.add(number)
        previous = (number, index)
    require_sending_links({number for _, number, _ in associations}, seen)
    return tuple((index, number, p < end) for p, (index, number, _) in enumerate(associations))


def require_sending_links(linked: set[int], sending: set[int]) -> None:
    """a capture without one is refused, not guessed."""
    missing = sorted(linked - sending)
    if missing:
        raise ValueError(
            t(
                'The read association table has no sending association for the group objects {numbers}.',
                numbers=', '.join(map(str, missing)),
            )
        )


def _sending(links: list[tuple[int, str, bool | None]]) -> list[tuple[int, str, bool]]:
    """Known sending states stay (the caller marks a promoted kept link True). An object without a sending link
    sends on its first new link (None)."""
    chosen = {number: _first_new_link(number, links) for number in dict.fromkeys(n for n, _, _ in links)}
    return [(number, text, bool(sending) or chosen[number] == text) for number, text, sending in links]


def _first_new_link(number: int, links) -> str | None:
    rows = [(text, sending) for n, text, sending in links if n == number]
    if any(sending for _, sending in rows):
        return None
    return next((text for text, sending in rows if sending is None), None)


def _associations(links: list[tuple[int, str, bool]], active: set[int]):
    """Addresses ascending (SortGroupAddressTable); associations by object number, then in link order."""
    rows = list(dict.fromkeys((parse_group_address(text), number, sending)
                              for number, text, sending in links if number in active))
    addresses = tuple(sorted({address for address, _, _ in rows}))
    index = {address: position for position, address in enumerate(addresses)}
    rows.sort(key=lambda row: row[1])
    return addresses, tuple((index[address], number, sending) for address, number, sending in rows)


def _communication(entry: GroupObject, linked: bool, reset_unlinked: bool, easy: bool) -> GroupObject:
    """Reset first, then EIB-Easy, in the order of CommunicationTables.LoadProjectData."""
    enabled = entry.flags["communication"]
    if reset_unlinked and not linked:
        enabled = False
    if easy:
        enabled = True
    if enabled == entry.flags["communication"]:
        return entry
    return GroupObject(entry.number, entry.active, {**entry.flags, "communication": enabled},
                       entry.priority, entry.size_code)


def eib_easy_style(app, objects) -> bool:
    """The application option is set and no object is active."""
    return _eib_easy_option(app) and not any(o.active for o in objects)


def _eib_easy_option(app) -> bool:
    """`Static/Options/@EasyCtrlModeModeStyleEmptyGroupComTables` of the application (xs:boolean)."""
    options = _child(_child(app.program, "Static"), "Options")
    return options is not None and options.get(_EIB_EASY_OPTION) in ("true", "1")
