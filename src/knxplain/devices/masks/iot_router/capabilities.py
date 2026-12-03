"""IoT router network resources require their own CoAP transport."""


def for_definition(identifier):
    return frozenset({'iot_resources'}) if identifier == 'MV-6900' else frozenset()
