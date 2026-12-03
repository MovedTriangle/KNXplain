"""Synthetic master data for the mask store tests; built from the base mask modules, no ETS files."""
import zipfile
from xml.etree import ElementTree as E

from knxplain.devices.masks.inventory import DEFINITIONS
from knxplain.devices.masks.master_store import MasterStore

NS = 'http://knx.org/xml/project/{}'
NEW_MASK = ('<ns0:MaskVersion xmlns:ns0="http://knx.org/xml/project/23" Id="MV-ABCD" MaskVersion="43981" '
            'Name="Neu" ManagementModel="SystemB" MediumTypeRefId="MT-0"/>')


def changed_0705(verify_mode='0'):
    root = E.fromstring(DEFINITIONS['MV-0705'].DEFINITION_XML)
    for node in root.iter():
        if node.tag.endswith('}Feature') and node.get('Name') == 'VerifyMode':
            node.set('Value', verify_mode)
    return E.tostring(root, encoding='unicode')


def base_masks():
    return {identifier: definition.DEFINITION_XML for identifier, definition in DEFINITIONS.items()}


def updated_masks(*, change=True, new=True, remove=('MV-1900',)):
    masks = base_masks()
    if change:
        masks['MV-0705'] = changed_0705()
    if new:
        masks['MV-ABCD'] = NEW_MASK
    for identifier in remove:
        masks.pop(identifier)
    return masks


def install(store=None, version=(23, 319), masks=None, review=None):
    store = store or MasterStore()
    masks = updated_masks() if masks is None else masks
    review = {'MV-0705': 'changed', 'MV-ABCD': 'new'} if review is None else review
    store.install(version, masks, {'product': 'synthetisch.knxprod', 'sha256': 'b' * 64}, review)
    return store


def master_xml(masks, schema=23, version=319, master_data=True):
    """knx_master.xml with the given MaskVersion texts under <MasterData Version=...>."""
    namespace = NS.format(schema)
    root = E.Element(f'{{{namespace}}}KNX')
    data = E.SubElement(root, f'{{{namespace}}}MasterData', {'Version': str(version)} if master_data else {})
    container = E.SubElement(data, f'{{{namespace}}}MaskVersions')
    for text in masks.values():
        element = E.fromstring(text)
        for node in element.iter():
            node.tag = f'{{{namespace}}}' + node.tag.rsplit('}', 1)[-1]
        container.append(element)
    return E.tostring(root)


def product(path, masks, **kwargs):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('knx_master.xml', master_xml(masks, **kwargs))
    return path
