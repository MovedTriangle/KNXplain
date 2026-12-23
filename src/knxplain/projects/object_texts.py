"""The values of the ETS text parameters that fill `{{0}}` in object texts (`TextParameterRefId` of the product).

ETS writes the current value of the text parameter of an object (a channel name the user typed) into its text. The
value comes from the saved configuration draft, else from the stored reading, else from the product default. Read
only: nothing is saved and nothing reaches the bus. Without product data a device has no values; the model then
falls back to the inline default of the placeholder (`fill_text_parameter`).
"""
from __future__ import annotations

from typing import Any

from knxplain.projects.model import ProjectModel
from knxplain.projects.parameter_search import _draft, _reading_values

Values = dict[str, "str | None"]
_PLACEHOLDER = "{{0"


def _waiting_devices(model: ProjectModel, only: str | None) -> dict[str, list[str]]:
    """Device id -> ids of its objects whose text or function holds the text parameter placeholder."""
    found: dict[str, list[str]] = {}
    for obj in model.objects.values():
        if (only is None or obj.device == only) and (_PLACEHOLDER in obj.text or _PLACEHOLDER in obj.function):
            found.setdefault(obj.device, []).append(obj.id)
    return found


def _device_values(configuration: Any, device_id: str, object_ids: list[str]) -> Values:
    try:
        app, path, device, _, _ = configuration._catalog(device_id)
        overrides, _, _ = _draft(configuration, device_id)
        baseline, _ = _reading_values(configuration, app, path, device)
    except (KeyError, ValueError, OSError):
        return {}
    values = {**baseline, **overrides}
    found: Values = {}
    for object_id in object_ids:
        ref = app.object_ref(f"{app.id}_{object_id.split('/', 1)[1]}")
        if ref is not None and ref.text_parameter:
            value = values.get(ref.text_parameter, ref.text_parameter_default)
            found[object_id] = None if value is None else str(value)
    return found


def object_text_values(configuration: Any, model: ProjectModel, device_id: str | None = None) -> Values:
    """Object id -> current value of its text parameter, for the objects of `model` (of one device with
    `device_id`) whose text holds `{{0}}`. `configuration` is the app's `ConfigurationDraft`."""
    values: Values = {}
    for device, object_ids in _waiting_devices(model, device_id).items():
        if not model.is_dummy(device):
            values.update(_device_values(configuration, device, object_ids))
    return values
