"""Model selection is separate from evidence for a particular mask and medium."""
from knxplain.i18n import t
from knxplain.products.application import management_model
from knxplain.devices.masks.catalog import profile_for_application, require_current_mask_files, MODELS
from knxplain.devices.masks.errors import UnsupportedMask

# Execution model of couplers: profiles with the `filter_table` capability load only their group filter table
# (ETS router formatter), whatever their management model
ROUTER = 'Router'


def _offline_filter(app) -> bool:
    """The mask's filter table lies in an address space the offline image writes (downloads.resources)."""
    from knxplain.downloads.resources import filter_resource
    try:
        filter_resource(app)
    except ValueError:
        return False
    return True


def execution_model(app):
    model = management_model(app)
    mask = app.mask_version
    if type(mask) is not int:
        raise ValueError(t("Invalid mask version of the application."))
    if model not in MODELS:
        raise ValueError(
            t("No executor for management model {model}, mask 0x{mask}.", model=repr(model), mask=f"{mask:04X}")
        )
    try:
        profile = profile_for_application(app)
        if profile.management_model != model:
            raise UnsupportedMask(
                t(
                    "Management model {model} contradicts the mask file ({declared}).",
                    model=repr(model),
                    declared=repr(profile.management_model),
                )
            )
        require_current_mask_files(profile)
        if profile.supports('filter_table') and _offline_filter(app):
            return ROUTER
        profile.require('offline_download')
    except UnsupportedMask as error:
        raise ValueError(
            t(
                "No proven executor for management model {model}, mask 0x{mask}: {error}",
                model=model,
                mask=f"{mask:04X}",
                error=error,
            )
        ) from error
    return model
