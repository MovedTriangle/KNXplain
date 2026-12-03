"""Compatibility is about manufacturer identifiers only; it grants neither product
equivalence nor physical access. ImportGroup and OriginalManufacturer are not
CompatibilityGroup. Missing groups do not match one another.
"""

from knxplain.i18n import t


def manufacturers_compatible(app, selected, observed):
    if any(type(value) is not int or not 0<=value<=65535 for value in (selected,observed)):
        raise ValueError(t("Invalid manufacturer identifier."))
    groups=app.manufacturer_compatibility
    if selected not in groups:return False
    if selected==observed:return True
    own=groups.get(selected)
    return own is not None and observed in groups and groups[observed] is not None and own==groups[observed]
