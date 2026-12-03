"""Canonical displayed KNX DPTs; a subtype already includes its main type."""


def specific_dpts(labels):
    ordered = tuple(dict.fromkeys(labels))
    specified = {label.split('.', 1)[0] for label in ordered if '.' in label}
    return tuple(label for label in ordered if '.' in label or label not in specified)
