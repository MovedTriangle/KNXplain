"""Diagnostic XML projection, never an application compatibility decision.

Own application-ID prefixes and element namespaces are ignored only in the
reported projection. Original bytes, IDs, namespaces and hashes remain distinct.
Child order, attributes and non-formatting text remain part of the comparison.
"""
from collections import Counter
import hashlib
import io
import zipfile
import json
from xml.etree import ElementTree as E
from knxplain.i18n import t


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _application(raw):
    if type(raw) is not bytes or len(raw) > 32 * 1024 * 1024:
        raise ValueError(t("The application XML must be bytes within the size limit."))
    try:
        root = E.fromstring(raw)
    except E.ParseError as error:
        raise ValueError(t("The application XML is malformed.")) from error
    apps = [n for n in root.iter() if _local(n.tag) == 'ApplicationProgram']
    if len(apps) != 1 or not apps[0].get('Id'):
        raise ValueError(t("Exactly one identified ApplicationProgram is required."))
    return root, apps[0]


def _projection(node, prefix):
    # Splitting keeps literal text distinguishable from a replaced ID token.
    return [_local(node.tag), sorted((k, v.split(prefix)) for k, v in node.attrib.items()),
            (node.text or '').strip().split(prefix),
            [_projection(c, prefix) for c in node], (node.tail or '').strip().split(prefix)]


def _sections(app):
    result = {}
    for node in app:
        name = _local(node.tag)
        if name in result:
            raise ValueError(t("Ambiguous application section: {name}", name=name))
        result[name] = node
        if name == 'Static':
            for child in node:
                key = name + '/' + _local(child.tag)
                if key in result:
                    raise ValueError(t("Ambiguous application section: {name}", name=key))
                result[key] = child
    return result


def compare_application_xml(left: bytes, right: bytes) -> dict:
    roots, apps = zip(_application(left), _application(right))
    sections = [_sections(app) for app in apps]
    rows = []
    for name in sorted(set(sections[0]) | set(sections[1])):
        nodes = [part.get(name) for part in sections]
        projected = [None if node is None else _projection(node, app.get('Id'))
                     for node, app in zip(nodes, apps)]
        rows.append(
            {
                'section': name,
                'projected_equal': projected[0] == projected[1],
                'projected_sha256': [
                    None if p is None else _hash(json.dumps(p, ensure_ascii=False).encode()) for p in projected
                ],
                'element_counts': [
                    None if n is None else dict(Counter(_local(c.tag) for c in n.iter())) for n in nodes
                ],
                'section_attributes': [None if n is None else dict(n.attrib) for n in nodes],
            }
        )
    return {'format': 'knxplain-application-comparison', 'version': 1,
        'method': 'diagnostic_own_id_prefix_and_element_namespace_projection',
        'limitations': ['Element namespaces and own application-ID prefixes are ignored only for this diagnostic.',
                        'Boundary whitespace and XML comments are not compared; this is not a signature check.',
                        'External baggage, hardware, firmware and device-instance preparation are not compared.'],
        'sources': [{'xml_sha256': _hash(raw), 'application_id': app.get('Id'),
                     'root_tag': root.tag, 'root_attributes': dict(root.attrib),
                     'application_attributes': dict(app.attrib)}
                    for raw, root, app in zip((left, right), roots, apps)],
        'application_attribute_differences': {
            key: [app.get(key) for app in apps]
            for key in sorted(set(apps[0].attrib) | set(apps[1].attrib))
            if apps[0].get(key) != apps[1].get(key)},
        'sections': rows, 'whole_application_equivalence_proven': False,
        'download_compatibility_proven': False, 'execution_authorized': False,
        'device_access_performed': False}


def readable_member(raw, family):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = [info for info in archive.infolist()
                   if info.filename.rsplit('/', 1)[-1].startswith(family)
                   and info.filename.endswith('.xml')]
        if len(members) != 1 or members[0].flag_bits & 1:
            raise ValueError(t("Exactly one unencrypted reference application member is required."))
        info, = members
        if info.file_size > 32 * 1024 * 1024:
            raise ValueError(t("The reference XML is too large."))
        return archive.read(info), info.filename
