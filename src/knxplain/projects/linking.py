"""Plan how to connect a sender object (switch, sensor) to a receiver object (lamp, actuator channel)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from knxplain.i18n import t
from knxplain.projects.changes import Change, CreateGroupAddress, LinkObject, change_to_dict
from knxplain.projects.addressing import dpt_matches
from knxplain.projects.custom_addresses import checked_address, checked_dpt, digest, reservation_warning
from knxplain.projects.model import ObjectInfo, ProjectModel

@dataclass(frozen=True, slots=True)
class LinkPlan:
    sender: str
    receiver: str
    address: str | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    changes: tuple[Change, ...] = ()
    descriptions: tuple[str, ...] = ()
    preview_token: str = ""
    reservation_warnings: tuple[dict[str, Any], ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.changes)


def plan_to_dict(plan: LinkPlan) -> dict[str, Any]:
    return {
        "ok": plan.ok,
        "sender": plan.sender,
        "receiver": plan.receiver,
        "address": plan.address,
        "errors": list(plan.errors),
        "warnings": list(plan.warnings),
        "descriptions": list(plan.descriptions),
        "changes": [change_to_dict(c) for c in plan.changes],
        "preview_token": plan.preview_token,
        "reservation_warnings": list(plan.reservation_warnings),
    }


def _parse_dpt(label: str) -> tuple[int, int | None]:
    main, _, sub = label.partition(".")
    return int(main), int(sub) if sub else None


def _check_objects(sender: ObjectInfo | None, receiver: ObjectInfo | None) -> list[str]:
    if sender is None or receiver is None:
        return [t("Unknown object chosen.")]
    errors = []
    if sender.id == receiver.id:
        errors.append(t("Sender and receiver are the same object."))
    if not sender.sends:
        errors.append(t("{device}: {object} cannot send (flag “Send” missing).", device=sender.device_name, object=sender.label))
    if not receiver.receives:
        errors.append(t("{device}: {object} cannot receive (flag “Write” missing).", device=receiver.device_name, object=receiver.label))
    return errors


def _common_dpt(sender: ObjectInfo, receiver: ObjectInfo) -> tuple[str | None, list[str], list[str]]:
    """Return (datapoint type for a new address, warnings, errors)."""
    if not sender.dpts or not receiver.dpts:
        known = sender.dpts or receiver.dpts
        return (known[0] if known else None), [t("The data type is not clearly known.")], []
    exact = [d for d in sender.dpts if d in receiver.dpts]
    if exact:
        return exact[0], [], []
    same_main = [d for d in sender.dpts if _parse_dpt(d)[0] in {_parse_dpt(r)[0] for r in receiver.dpts}]
    if same_main:
        return same_main[0], [t("Data types differ: {sender} and {receiver}.", sender=sender.dpts[0], receiver=receiver.dpts[0])], []
    return None, [], [t("Data types do not fit together: {sender} and {receiver}.", sender=sender.dpts[0], receiver=receiver.dpts[0])]


def _describe_link(model: ProjectModel, obj: ObjectInfo, address: str) -> str:
    return t("Link {device} – {object} with {address} “{name}”", device=obj.device_name, object=obj.label, address=address,
             name=model.group_addresses[address].name)


def _reuse(model: ProjectModel, sender: ObjectInfo, receiver: ObjectInfo, address: str, added: ObjectInfo) -> LinkPlan:
    warnings = []
    ga_dpt = model.group_addresses[address].dpt
    if ga_dpt and added.dpts and ga_dpt not in added.dpts:
        if _parse_dpt(ga_dpt)[0] not in {_parse_dpt(d)[0] for d in added.dpts}:
            return LinkPlan(sender.id, receiver.id, address, errors=(
                t("{address} has data type {declared}, the object {own}.", address=address, declared=ga_dpt, own=added.dpts[0]),))
        warnings.append(t("Data type of {address} ({declared}) differs from {own}.", address=address, declared=ga_dpt, own=added.dpts[0]))
    others = sorted({p.device_name for p in model.group_addresses[address].participants if p.object_id != added.id})
    if others:
        warnings.append(t("{address} is already used by {devices}, they react too afterwards.", address=address, devices=", ".join(others)))
    extra = [a for a in added.group_addresses if a != address]
    if extra:
        warnings.append(t("{device} afterwards also listens or sends on {addresses}.", device=added.device_name, addresses=", ".join(extra)))
    plan = LinkPlan(
        sender.id, receiver.id, address, warnings=tuple(warnings),
        changes=(LinkObject(added.id, address),),
        descriptions=(_describe_link(model, added, address),),
    )
    try:
        model.with_changes(list(plan.changes))
    except ValueError as invalid:
        return LinkPlan(sender.id, receiver.id, address, errors=(str(invalid),))
    return plan


def _custom_link(model: ProjectModel, sender: ObjectInfo, receiver: ObjectInfo, name: str | None,
                 custom_address: str, dpt: str | None) -> LinkPlan:
    raw = model.project_data()
    address = checked_address(custom_address)
    if address in raw["group_addresses"]:
        raise ValueError(t("The group address {address} is already taken.", address=address))
    cleaned = " ".join((name or "").split())
    if not cleaned or len(cleaned) > 120:
        raise ValueError(t("Please give a name of at most 120 characters for the own group address."))
    common, warnings, errors = _common_dpt(sender, receiver)
    selected_dpt = checked_dpt(dpt or common or "")
    for obj in (sender, receiver):
        if not raw["communication_objects"][obj.id].get("flags", {}).get("communication"):
            raise ValueError(t("The communication object is blocked for communication."))
        if obj.dpts and not any(dpt_matches(declared, selected_dpt) for declared in obj.dpts):
            raise ValueError(t("{object}: data type does not fit the group address ({dpt}).", object=obj.label, dpt=selected_dpt))
    warning = reservation_warning(raw, address)
    main, sub = map(int, selected_dpt.split("."))
    changes = (CreateGroupAddress(address, cleaned, {"main": main, "sub": sub}, warning["owner_id"] if warning else None),
               LinkObject(sender.id, address), LinkObject(receiver.id, address))
    model.with_changes(list(changes))
    token = digest({"raw": raw, "address": address, "name": cleaned, "dpt": selected_dpt,
                    "sender": sender.id, "receiver": receiver.id})
    return LinkPlan(sender.id, receiver.id, address, warnings=tuple(warnings), changes=changes,
                    descriptions=(t("New group address {address} “{name}” ({dpt})", address=address, name=cleaned, dpt=selected_dpt),
                                  f"{sender.device_name} – {sender.label} → {receiver.device_name} – {receiver.label}"),
                    preview_token=token, reservation_warnings=(warning,) if warning else ())


def plan_link(model: ProjectModel, sender_id: str, receiver_id: str, name: str | None = None, group: str | None = None,
              *, custom_address: str | None = None, dpt: str | None = None) -> LinkPlan:
    sender, receiver = model.objects.get(sender_id), model.objects.get(receiver_id)
    errors = _check_objects(sender, receiver)
    if errors:
        return LinkPlan(sender_id, receiver_id, errors=tuple(errors))
    if custom_address is not None:
        try:
            return _custom_link(model, sender, receiver, name, custom_address, dpt)
        except (ValueError, TypeError, KeyError) as error:
            return LinkPlan(sender_id, receiver_id, errors=(str(error),))
    shared = [a for a in sender.group_addresses if a in receiver.group_addresses]
    if shared:
        return LinkPlan(sender_id, receiver_id, shared[0], errors=(
            t("Already connected via {address} “{name}”.", address=shared[0], name=model.group_addresses[shared[0]].name),))
    if sender.group_addresses:
        return _reuse(model, sender, receiver, sender.group_addresses[0], receiver)
    if receiver.group_addresses:
        return _reuse(model, sender, receiver, receiver.group_addresses[0], sender)
    _, _, incompatible = _common_dpt(sender, receiver)
    if incompatible:
        return LinkPlan(sender_id, receiver_id, errors=tuple(incompatible))
    return LinkPlan(sender_id, receiver_id, errors=(
        t("New group addresses are created through a function with a reserved address block. Please choose a function template and the consumer room."),))
