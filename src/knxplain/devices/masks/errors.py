"""Failures shared by family selection and family-specific readers."""


class UnsupportedMask(ValueError):
    """No verified procedure exists for this concrete mask and capability."""


class UnsupportedLayout(ValueError):
    """The observed data does not match the selected schema."""


class DeviceNotLoaded(ValueError):
    """The selected application or table is not loaded."""
