"""Profile contract of a System B product whose plan also writes standard configuration properties.

Standardized Identifier Tables v01.04.01, Tables 3 and 4, and Resources 4.2.16, 4.3.2, 4.3.3, 4.3.34 and
4.3.35 give these properties a normative type. They are typed here and never inferred from the length of a
manufacturer's literal. Rights remain subject to the property description of the device.
"""
import copy

from knxplain.downloads.runtime import profile_contract
from knxplain.downloads.selection import object_type
from knxplain.devices.masks.catalog import profile_for_application
from knxplain.transport.apdu import check

STANDARD_CONFIGURATION_PROPERTIES = {
    (0, 51): (2, 1),
    (0, 52): (17, 1),
    (0, 85): (4, 2),
    (0, 86): (4, 2),
    (4, 16): (2, 1),
}


def typed_contract(app, image):
    required = {}
    for op in image['bound_load_plan']['operations']:
        request = op.get('property_request', {})
        key = (request.get('object_index'), request.get('property_id'))
        if key in STANDARD_CONFIGURATION_PROPERTIES:
            check(
                object_type(app, op['attributes']) == (0 if key[0] == 0 else 3),
                'Standard property object type mismatch',
            )
            pdt, width = STANDARD_CONFIGURATION_PROPERTIES[key]
            required[key] = {'pdt': pdt, 'width': width}
    # The resource-based contract handles the remaining operations. All original operations stay in the executed plan.
    resource_image = copy.deepcopy(image)
    resource_image['bound_load_plan']['operations'] = [
        op
        for op in image['bound_load_plan']['operations']
        if (op.get('property_request', {}).get('object_index'), op.get('property_request', {}).get('property_id'))
        not in required
    ]
    contract = profile_contract(app, resource_image)
    contract['supports_memory_verify_mode'] = profile_for_application(app).features.get('VerifyMode') == '1'
    contract['properties'].update(required)
    for ref, pid in required:
        contract['types'].setdefault(ref, 0 if ref == 0 else 3)
        contract['properties'].setdefault((ref, 1), {'pdt': 4, 'width': 2})
    return contract
