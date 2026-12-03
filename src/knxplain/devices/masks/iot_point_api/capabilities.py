"""Point API uses an explicitly supplied CoAP resource transport."""


def for_definition(identifier):
    return frozenset({'iot_resources'}) if identifier == 'MV-6800' else frozenset()
