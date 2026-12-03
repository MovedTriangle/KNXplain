"""Explicit project policy input for offline image preparation; no ID rewriting."""
import base64
import copy
import hashlib
from xml.etree import ElementTree as E

from knxplain.i18n import t
from knxplain.products.application import _child, _children, _local_name

MAX_SOURCE = 32 * 1024 * 1024


def decode_source(encoded):
    if type(encoded) is not str or len(encoded) > 4 * ((MAX_SOURCE + 2) // 3):
        raise ValueError(t("Invalid project application context"))
    try:
        return base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise ValueError(t("Invalid project application context")) from error


def project_policy(app, raw):
    if type(raw) is not bytes or len(raw) > MAX_SOURCE:
        raise ValueError(t("Bounded project application XML required"))
    try:
        root = E.fromstring(raw)
    except E.ParseError as error:
        raise ValueError(t("Invalid project application XML")) from error
    programs = [n for n in root.iter() if _local_name(n.tag) == 'ApplicationProgram']
    if len(programs) != 1:
        raise ValueError(t("One project application required"))
    program, = programs
    source_id = program.get('Id', '')
    if not source_id or source_id.rsplit('-', 1)[0] != app.id.rsplit('-', 1)[0]:
        raise ValueError(t("Project policy application family differs"))
    for key in ('ApplicationNumber', 'ApplicationVersion', 'MaskVersion'):
        if program.get(key) != app.program.get(key):
            raise ValueError(t("Project policy identity differs: {key}", key=key))
    statics = _children(program, 'Static')
    if len(statics) != 1 or len(_children(statics[0], 'Options')) != 1:
        raise ValueError(t("One explicit project Options element required"))
    source = _child(statics[0], 'Options')
    options = {key: source.get(key) for key in ('DownloadInvisibleParameters', 'DownloadInactiveParameters')
               if source.get(key) is not None}
    if not options or any(value not in {'Background', 'Value', 'None', 'DefaultValue'} for value in options.values()):
        raise ValueError(t("Explicit supported project parameter policies required"))
    effective = copy.copy(app)
    effective.program = copy.deepcopy(app.program)
    static = _child(effective.program, 'Static')
    if static is None or len(_children(static, 'Options')) > 1:
        raise ValueError(t("Ambiguous product Options"))
    target = _child(static, 'Options')
    product_options = {key: target.get(key) for key in options} if target is not None else {}
    if target is None:
        target = E.SubElement(static, 'Options')
    target.attrib.update(options)
    context = {'source_application': source_id, 'target_application': app.id,
               'source_xml_sha256': hashlib.sha256(raw).hexdigest(),
               'options': options, 'product_options': product_options,
               'application_equivalence_proven': False}
    return effective, context
