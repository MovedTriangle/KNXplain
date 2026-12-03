"""Test helper: whether the reading holds a property (plan C6 moved it here, it has no production caller)."""
from knxplain.downloads.partial import captured_data


def captured_property(image, object_index, property_id):
    return captured_data(image, object_index, property_id) is not None
