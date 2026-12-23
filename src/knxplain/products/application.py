"""Facts about a manufacturer application program, read from the XML files inside a .knxproj archive.

Besides the mask version this evaluates the dynamic part of the application: given the parameter values of a
device it returns which communication object references are active (visible). ETS only downloads links of
active objects, so this decides which links a device is supposed to hold.

Modules (one actuator channel each) are supported for the layout MDT uses: the object number of a module
instance is the relative number plus the module argument "ObjNumberBase".
"""
from __future__ import annotations

import copy
import zipfile
import logging
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from knxplain.configuration.group_objects import FLAGS
from knxplain.i18n import t
from knxplain.products.database import ProductDatabaseError, xml_database

log = logging.getLogger("knxplain")

_COMPARISONS = ("<=", ">=", "!=", "<", ">", "=")
NUMBER_BASE_ARGUMENT = "ObjNumberBase"
INSTANCE_SUFFIX = "MI-1"
_EMPTY = Element("empty")


def application_entry(application_id: str) -> str:
    """Archive path of an application program, e.g. M-0008_A-20CD-11-67E4 -> M-0008/M-0008_A-20CD-11-67E4.xml."""
    manufacturer = application_id.split("_", 1)[0]
    return f"{manufacturer}/{application_id}.xml"


@lru_cache(maxsize=4096)
def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


_MASTER_FACTS: dict[tuple[str, str | None], tuple[dict[int, int | None], Element | None, tuple[int, int] | None]] = {}
_MASTER_FACTS_LIMIT = 8


def master_data_version(root: Element) -> tuple[int, int] | None:
    """(schema, MasterData Version), e.g. (23, 198); ETS only compares versions within one schema."""
    try:
        schema = int(root.tag.split('}', 1)[0].rsplit('/', 1)[1]) if root.tag.startswith('{') else None
        data = next((e for e in root.iter() if _local_name(e.tag) == 'MasterData'), None)
        version = int(data.get('Version')) if data is not None and data.get('Version') else None
    except (ValueError, IndexError):
        return None
    return (schema, version) if schema is not None and version is not None else None


def bundled_mask_definition(mask_id: str | None) -> Element | None:
    """Mask files and the master data store are the authority for bus access, like ETS's central master data."""
    from knxplain.devices.masks.registry import definitions
    definition = definitions().get(mask_id.upper()) if mask_id else None
    return ElementTree.fromstring(definition.DEFINITION_XML) if definition is not None else None


def _master_facts(raw: bytes, digest: str, mask_id: str | None):
    """Read the 6 MB master data once per content. Callers get their own copies, so no tree is shared."""
    key = (digest, mask_id)
    if key not in _MASTER_FACTS:
        master = ElementTree.fromstring(raw)
        compatibility: dict[int, int | None] = {}
        for manufacturer in master.iter():
            if _local_name(manufacturer.tag) != 'Manufacturer' or manufacturer.get('KnxManufacturerId') is None:
                continue
            identifier = int(manufacturer.get('KnxManufacturerId'))
            group = manufacturer.get('CompatibilityGroup')
            group = int(group) if group is not None else None
            if (identifier in compatibility or not 0 <= identifier <= 65535
                    or group is not None and not 0 <= group <= 65535):
                raise ValueError(t("Invalid or ambiguous manufacturer compatibility data."))
            compatibility[identifier] = group
        definitions = [e for e in master.iter()
                       if _local_name(e.tag) == "MaskVersion" and e.get("Id") == mask_id]
        if len(definitions) > 1:
            raise ValueError(t("Ambiguous mask definition in the KNX master data."))
        if len(_MASTER_FACTS) >= _MASTER_FACTS_LIMIT:
            _MASTER_FACTS.clear()
        _MASTER_FACTS[key] = (compatibility, definitions[0] if definitions else None, master_data_version(master))
    compatibility, definition, version = _MASTER_FACTS[key]
    return dict(compatibility), copy.deepcopy(definition) if definition is not None else None, version


def _children(element: Element | None, name: str) -> list[Element]:
    return [child for child in (element if element is not None else _EMPTY) if _local_name(child.tag) == name]


def _child(element: Element | None, name: str) -> Element | None:
    return next(iter(_children(element, name)), None)


def _parse_mask(value: str | None) -> int | None:
    """MaskVersion looks like 'MV-07B0'."""
    if not value or not value.startswith("MV-"):
        return None
    try:
        number, separator, descriptor = value[3:].partition('-')
        if len(number) != 4:
            return None
        if separator and (len(descriptor) != 20 or len(bytes.fromhex(descriptor)) != 10):
            return None
        return int(number, 16)
    except ValueError:
        return None


def _rf_multi(mapping: Element) -> bool:
    """ETS: a declared RF receive or transmit capability other than plain Ready makes an RF multi device."""
    return any(mapping.get(name, 'Ready') != 'Ready' for name in ('RFRxCapabilities', 'RFTxCapabilities'))


def is_secure_enabled(app) -> bool:
    """ETS `ProductSupportsSecurity`: `ApplicationProgram/@IsSecureEnabled`, xs:boolean with default false."""
    return app.program.get('IsSecureEnabled') in {'true', '1'}


def management_model(app) -> str | None:
    """ETS management family of the selected mask; never infer it from a mask number."""
    definition = app.mask_definition
    return definition.get('ManagementModel') if definition is not None else None


def read_mask_version(knxproj: Path, application_id: str) -> int | None:
    """Return the mask version the application expects (for example 0x07B0), or None if unknown."""
    with zipfile.ZipFile(xml_database(knxproj)) as archive:
        try:
            stream = archive.open(application_entry(application_id))
        except KeyError:
            return None
        with stream:
            for _, element in ElementTree.iterparse(stream, events=("start",)):
                if _local_name(element.tag) == "ApplicationProgram":
                    return _parse_mask(element.get("MaskVersion"))
    return None


def list_applications(knxprod: Path) -> list[dict[str, str | None]]:
    """Header attributes (Id, ApplicationNumber, ApplicationVersion, MaskVersion, Name, Hash) of every application in a
    file."""
    keys = ("Id", "ApplicationNumber", "ApplicationVersion", "MaskVersion", "Name", "Hash")
    found = []
    with zipfile.ZipFile(xml_database(knxprod)) as archive:
        for name in archive.namelist():
            if "_A-" not in name or not name.endswith(".xml") or name.count("/") != 1:
                continue
            with archive.open(name) as stream:
                for _, element in ElementTree.iterparse(stream, events=("start",)):
                    if _local_name(element.tag) == "ApplicationProgram":
                        found.append({key: element.get(key) for key in keys})
                        break
    return found


@dataclass(frozen=True, slots=True)
class ProductInfo:
    """The product a manufacturer database assigns to an application."""

    hardware_name: str
    product_text: str
    order_number: str


def read_products(knxprod: Path, application_id: str) -> list[ProductInfo]:
    """All products that run the application, from the Hardware.xml of a product database.

    Several products often share one application (for example the 10 A and the 16 A variant of an actuator).
    """
    suffix = application_id.split("_A-", 1)[-1]
    found: list[ProductInfo] = []
    with zipfile.ZipFile(xml_database(knxprod)) as archive:
        for name in archive.namelist():
            if not name.endswith("Hardware.xml"):
                continue
            # the file nests <Hardware> items inside a <Hardware> container, only the items have an Id
            hardware_items = (
                e
                for e in ElementTree.fromstring(archive.read(name)).iter()
                if _local_name(e.tag) == "Hardware" and e.get("Id")
            )
            for hardware in hardware_items:
                programs = [e for e in hardware.iter() if _local_name(e.tag) == "Hardware2Program"]
                # ETS conversions may give Hardware2Program an unrelated ID.
                # Explicit references are authoritative; the suffix is a legacy
                # fallback only for databases without ApplicationProgramRef.

                def matches(program: Element) -> bool:
                    refs = [e.get("RefId") for e in program.iter() if _local_name(e.tag) == "ApplicationProgramRef"]
                    return application_id in refs if refs else program.get("Id", "").endswith(f"_HP-{suffix}")

                if any(matches(program) for program in programs):
                    found.extend(
                        ProductInfo(hardware.get("Name", ""), p.get("Text", ""), p.get("OrderNumber", ""))
                        for p in hardware.iter() if _local_name(p.tag) == "Product"
                    )
    return found


def read_product(knxprod: Path, application_id: str) -> ProductInfo | None:
    """The product of an application, only if the product database names exactly one."""
    products = read_products(knxprod, application_id)
    return products[0] if len(products) == 1 else None


MIN_ORDER_MATCH = 4  # characters a device's order info must share with an order number to count as a match


def _alphanumeric(text: str) -> str:
    return "".join(ch for ch in text.upper() if ch.isalnum())


def _longest_common_substring(first: str, second: str) -> int:
    best = 0
    previous = [0] * (len(second) + 1)
    for a in first:
        current = [0] * (len(second) + 1)
        for j, b in enumerate(second, start=1):
            if a == b:
                current[j] = previous[j - 1] + 1
                best = max(best, current[j])
        previous = current
    return best


def pick_product(candidates: list[ProductInfo], order_info: str) -> ProductInfo | None:
    """Choose among products that share an application, using the order info the device reports about itself.

    A candidate is chosen only if its order number matches the order info clearly better than every other
    candidate. Otherwise there is no answer, because guessing a product would be wrong half of the time.
    """
    if len(candidates) <= 1:
        return candidates[0] if candidates else None
    text = _alphanumeric(order_info)
    scores = sorted(
        ((_longest_common_substring(text, _alphanumeric(c.order_number)), i) for i, c in enumerate(candidates)),
        reverse=True,
    )
    best, runner_up = scores[0][0], scores[1][0]
    return candidates[scores[0][1]] if best >= MIN_ORDER_MATCH and best > runner_up else None


def read_manufacturer_name(knxprod: Path, manufacturer_id: str) -> str | None:
    """Name of a manufacturer (for example 'M-0083') from the master data inside a product database."""
    with zipfile.ZipFile(xml_database(knxprod)) as archive:
        with archive.open("knx_master.xml") as stream:
            for _, element in ElementTree.iterparse(stream, events=("start",)):
                if _local_name(element.tag) == "Manufacturer" and element.get("Id") == manufacturer_id:
                    return element.get("Name")
    return None


def index_applications(candidates: list[Path]) -> dict[tuple[int, int, int], dict[str, Any]]:
    """Index product databases by what a device reports: (manufacturer id, application number, version)."""
    index: dict[tuple[int, int, int], dict[str, Any]] = {}
    for path in candidates:
        try:
            headers = list_applications(path)
        except (zipfile.BadZipFile, ElementTree.ParseError, OSError, ProductDatabaseError) as error:
            log.warning("Produktdatei %s: %s", path.name, error)
            continue
        for header in headers:
            try:
                key = (
                    int(header["Id"].split("_")[0][2:], 16),
                    int(header["ApplicationNumber"]),
                    int(header["ApplicationVersion"]),
                )
            except (TypeError, ValueError):
                continue
            index.setdefault(key, {"file": path, "id": header["Id"], "name": header["Name"] or ""})
    return index


def closest_application(
    index: dict[tuple[int, int, int], dict[str, Any]], manufacturer: int, number: int, version: int
) -> tuple[dict[str, Any], int] | None:
    """The product database entry for an application, preferring the exact version, else the nearest version of it.

    Returns the entry and the version it describes. Only the same manufacturer and application number count, and
    on a tie the higher version wins. A different version is fine for names, not for decoding a device.
    """
    versions = sorted(
        (found for (m, n, found) in index if (m, n) == (manufacturer, number)),
        key=lambda found: (abs(found - version), -found),
    )
    return (index[(manufacturer, number, versions[0])], versions[0]) if versions else None


def find_application(candidates: list[Path], manufacturer: int, number: int, version: int) -> tuple[Path, str] | None:
    """Find the product database that holds an application, given what a device reports about itself."""
    prefix = f"M-{manufacturer:04X}_"
    problems = []
    for path in candidates:
        try:
            headers = list_applications(path)
        except (zipfile.BadZipFile, ElementTree.ParseError, OSError, ProductDatabaseError) as error:
            problems.append(f"{path.name}: {error}")
            continue
        for header in headers:
            if (
                header["Id"].startswith(prefix)
                and header["ApplicationNumber"] == str(number)
                and header["ApplicationVersion"] == str(version)
            ):
                return path, header["Id"]
    if problems:
        raise ProductDatabaseError(
            t("No matching application found. Unreadable product files: {problems}", problems="; ".join(problems))
        )
    return None


def _as_int(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None


def _compare(operator: str, value: str, operand: str) -> bool:
    left, right = _as_int(value), _as_int(operand)
    if left is None or right is None:
        return (value == operand) if operator == "=" else (value != operand) if operator == "!=" else False
    return {
        "<=": left <= right,
        ">=": left >= right,
        "!=": left != right,
        "<": left < right,
        ">": left > right,
        "=": left == right,
    }[operator]


def _token_matches(token: str, value: str) -> bool:
    for operator in _COMPARISONS:
        if token.startswith(operator):
            return _compare(operator, value, token[len(operator) :])
    return value == token or (_as_int(value) is not None and _as_int(value) == _as_int(token))


def when_matches(test: str, value: str | None) -> bool:
    """Evaluate a <when test="..."> expression: space separated values or comparisons, any one may match."""
    return value is not None and any(_token_matches(token, value) for token in test.split())


@dataclass(frozen=True, slots=True)
class ObjectRef:
    """A communication object as one application reference describes it."""

    ref_id: str
    number: int | None
    text: str
    function_text: str
    datapoint_types: tuple[str, ...]
    sends: bool
    receives: bool
    object_size: str | None
    priority: str
    default_flags: dict[str, bool]
    # TextParameterRefId: the parameter whose value fills {{0}} in text and function text, with its product default
    text_parameter: str | None = None
    text_parameter_default: str | None = None


@dataclass(frozen=True, slots=True)
class ModuleDef:
    """A reusable group of parameters and objects (for example one actuator channel)."""

    id: str
    defaults: dict[str, str]
    objects: dict[str, ObjectRef]
    dynamic: Element | None
    argument_ids: dict[str, str]


def _dpt_labels(value: str | None) -> tuple[str, ...]:
    labels = []
    for token in (value or "").split():
        parts = token.split("-")
        if len(parts) >= 2 and parts[0] in ("DPT", "DPST"):
            labels.append(parts[1] if len(parts) == 2 else f"{parts[1]}.{int(parts[2]):03d}")
    from knxplain.devices.datapoint_types import specific_dpts
    return specific_dpts(labels)


def _parameter_defaults(static: Element | None) -> dict[str, str]:
    container = _child(static, "Parameters")
    # Parameters may sit directly under <Parameters> or inside a <Union> that shares their memory
    parameters = {
        p.get("Id"): p for p in (container.iter() if container is not None else []) if _local_name(p.tag) == "Parameter"
    }
    defaults = {}
    for ref in _children(_child(static, "ParameterRefs"), "ParameterRef"):
        value = ref.get("Value")
        if value is None and ref.get("RefId") in parameters:
            value = parameters[ref.get("RefId")].get("Value")
        if value is not None:
            defaults[ref.get("Id")] = value
    return defaults


# The knx_project XSD declares Priority of ComObject as optional with default "Low"
DEFAULT_PRIORITY = "Low"
# read_on_init -> ReadOnInitFlag, the attribute names of ComObject and ComObjectRef
_FLAG_ATTRIBUTES = {name: "".join(part.capitalize() for part in name.split("_")) + "Flag" for name in FLAGS}


def _read_object_refs(static: Element | None) -> dict[str, ObjectRef]:
    table = _child(static, "ComObjectTable")
    if table is None:
        table = _child(static, "ComObjects")
    objects = {o.get("Id"): o for o in _children(table, "ComObject")}
    defaults = _parameter_defaults(static)
    refs = {}
    for ref in _children(_child(static, "ComObjectRefs"), "ComObjectRef"):
        base = objects.get(ref.get("RefId"))
        if base is None:
            continue

        def get(name: str) -> str:
            return ref.get(name) or base.get(name) or ""

        refs[ref.get("Id")] = ObjectRef(
            ref_id=ref.get("Id", ""),
            number=_as_int(base.get("Number", "")),
            text=get("Text"),
            function_text=get("FunctionText"),
            datapoint_types=_dpt_labels(get("DatapointType")),
            sends=get("TransmitFlag") == "Enabled",
            receives=get("WriteFlag") == "Enabled",
            object_size=get("ObjectSize") or None,
            priority=get("Priority") or DEFAULT_PRIORITY,
            default_flags={name: get(attribute) == "Enabled" for name, attribute in _FLAG_ATTRIBUTES.items()},
            text_parameter=get("TextParameterRefId") or None,
            text_parameter_default=defaults.get(get("TextParameterRefId")),
        )
    return refs


def _max_entries(static: Element | None, table_name: str) -> int | None:
    """Capacity of the address or association table as the application declares it."""
    table = _child(static, table_name)
    return None if table is None else _as_int(table.get("MaxEntries", ""))


def _fill(text: str, arguments: Mapping[str, str]) -> str:
    for name, value in arguments.items():
        text = text.replace("{{" + name + "}}", value)
    return text


class Application:
    """A parsed application program: object references, parameter defaults and the dynamic tree."""

    def __init__(self, root: Element) -> None:
        program = next(e for e in root.iter() if _local_name(e.tag) == "ApplicationProgram")
        self.program = program
        self.root = root  # the whole product file: its Languages hold the translated texts (help of a parameter)
        self.id: str = program.get("Id", "")
        self.name: str = program.get("Name", "")
        self.mask_version = _parse_mask(program.get("MaskVersion"))
        static = _child(program, "Static")
        self._dynamic = _child(program, "Dynamic")
        self.defaults = _parameter_defaults(static)
        self._objects = _read_object_refs(static)
        self.address_table_max = _max_entries(static, "AddressTable")
        self.association_table_max = _max_entries(static, "AssociationTable")
        self._module_defs = self._read_module_defs(program)
        self._modules: dict[str, ModuleDef] = {}
        self._index_modules()
        self.mask_definition: Element | None = bundled_mask_definition(program.get("MaskVersion"))
        self.product_mask_definition: Element | None = None
        self.product_master_version: tuple[int, int] | None = None
        self.master_data_sha256: str | None = None
        self.manufacturer_compatibility: dict[int, int | None] = {}
        self.download_program_context: dict = {}
        # Hardware2Program/@LoadedImage of the product: the ex-factory image ETS starts from
        self.has_ex_factory_image = False
        # ETS IsRfMultiDevice from the product's Hardware2Program RF capabilities; None without a product mapping
        self.rf_multi_device: bool | None = None

    @classmethod
    def load(cls, knxproj: Path, application_id: str) -> Application | None:
        with zipfile.ZipFile(xml_database(knxproj)) as archive:
            return cls.from_archive(archive, application_id)

    @classmethod
    def from_archive(cls, archive: zipfile.ZipFile, application_id: str) -> Application | None:
        """Keep profile rules from the same product container as the program."""
        if archive.namelist().count(application_entry(application_id)) > 1:
            raise ValueError(t("Duplicate application description in the product archive."))
        try:
            data = archive.read(application_entry(application_id))
        except KeyError:
            return None
        app = cls(ElementTree.fromstring(data))
        # A complete product association containing only this application
        # explicitly has no second program. Missing/ambiguous associations
        # remain unknown; a missing memory segment is never used as evidence.
        mappings = []
        for name in archive.namelist():
            if not name.endswith('/Hardware.xml'):
                continue
            for node in ElementTree.fromstring(archive.read(name)).iter():
                if _local_name(node.tag) != 'Hardware2Program':
                    continue
                refs = [e.get('RefId') for e in node if _local_name(e.tag) == 'ApplicationProgramRef']
                if application_id in refs:
                    mappings.append(refs)
                    app.has_ex_factory_image |= bool(node.get('LoadedImage'))
                    app.rf_multi_device = bool(app.rf_multi_device) or _rf_multi(node)
        if mappings and all(refs == [application_id] for refs in mappings):
            app.download_program_context = {'expected_ap2': None,
                'ap2_source': 'complete_product_hardware_associations_with_one_program'}
        elif mappings:
            candidates = []
            for refs in mappings:
                if len(refs) != 2 or len(set(refs)) != 2:
                    break
                programs = []
                for ref in refs:
                    entry = application_entry(ref)
                    if archive.namelist().count(entry) != 1:
                        break
                    nodes = [n for n in ElementTree.fromstring(archive.read(entry)).iter()
                             if _local_name(n.tag) == 'ApplicationProgram' and n.get('Id') == ref]
                    if len(nodes) != 1:
                        break
                    programs.append(nodes[0])
                main = [p for p in programs if p.get('ProgramType') == 'ApplicationProgram']
                pei = [p for p in programs if p.get('ProgramType') == 'PeiProgram']
                if len(main) != 1 or len(pei) != 1 or main[0].get('Id') != application_id:
                    break
                try:
                    identifier = {'manufacturer':int(pei[0].get('Id').split('_',1)[0][2:],16),
                        'number':int(pei[0].get('ApplicationNumber')), 'version':int(pei[0].get('ApplicationVersion'))}
                except (ValueError,TypeError):
                    break
                if not all(
                    0 <= identifier[k] <= limit
                    for k, limit in [('manufacturer', 65535), ('number', 65535), ('version', 255)]
                ):
                    break
                candidates.append(identifier)
            if len(candidates) == len(mappings) and all(p == candidates[0] for p in candidates):
                app.download_program_context = {'expected_ap2':candidates[0],
                    'ap2_source':'complete_product_associations_and_explicit_ProgramType'}
            else:
                app.download_program_context = {'ap2_context_error':'missing_or_ambiguous_product_program_association'}
        if "knx_master.xml" in archive.namelist():
            if archive.namelist().count("knx_master.xml") != 1:
                raise ValueError(t("Duplicate KNX master data in the product archive."))
            raw = archive.read("knx_master.xml")
            app.master_data_sha256 = hashlib.sha256(raw).hexdigest()
            app.manufacturer_compatibility, app.product_mask_definition, app.product_master_version = _master_facts(
                raw, app.master_data_sha256, app.program.get("MaskVersion"))
        return app

    @staticmethod
    def _read_module_defs(program: Element) -> dict[str, ModuleDef]:
        defs = {}
        for definition in _children(_child(program, "ModuleDefs"), "ModuleDef"):
            static = _child(definition, "Static")
            arguments = {
                a.get("Name", ""): a.get("Id", "") for a in _children(_child(definition, "Arguments"), "Argument")
            }
            defs[definition.get("Id", "")] = ModuleDef(
                id=definition.get("Id", ""),
                defaults=_parameter_defaults(static),
                objects=_read_object_refs(static),
                dynamic=_child(definition, "Dynamic"),
                argument_ids=arguments,
            )
        return defs

    @property
    def has_modules(self) -> bool:
        return bool(self._modules)

    @staticmethod
    def instance_id(definition_id: str, module_id: str, definition_level_id: str) -> str:
        """Id of a module-scoped item in a device instance: definition level id with module and instance inserted."""
        return f"{module_id}_{INSTANCE_SUFFIX}_{definition_level_id[len(definition_id) + 1 :]}"

    def _index_modules(self) -> None:
        """Create the object references of every module instance, numbered from the module's base."""
        for module in (
            m for m in (self._dynamic.iter() if self._dynamic is not None else []) if _local_name(m.tag) == "Module"
        ):
            definition = self._module_defs.get(module.get("RefId", ""))
            if definition is None:
                continue
            values = {
                a.get("RefId", ""): a.get("Value", "")
                for a in module
                if _local_name(a.tag) in ("NumericArg", "TextArg")
            }
            named = {name: values[arg_id] for name, arg_id in definition.argument_ids.items() if arg_id in values}
            base = _as_int(named.get(NUMBER_BASE_ARGUMENT, "0")) or 0
            module_id = module.get("Id", "")
            self._modules[module_id] = definition
            for ref_id, ref in definition.objects.items():
                instance = self.instance_id(definition.id, module_id, ref_id)
                self._objects[instance] = replace(
                    ref,
                    ref_id=instance,
                    number=None if ref.number is None else ref.number + base,
                    text=_fill(ref.text, named),
                    function_text=_fill(ref.function_text, named),
                    **self._instance_text_parameter(definition, module_id, ref),
                )

    def _instance_text_parameter(self, definition: ModuleDef, module_id: str, ref: ObjectRef) -> dict[str, str | None]:
        """The text parameter of a module object in its instance; a parameter outside the module stays global."""
        parameter = ref.text_parameter
        if parameter is None or not parameter.startswith(definition.id + "_"):
            default = self.defaults.get(parameter) if parameter else None
            return {"text_parameter": parameter, "text_parameter_default": default}
        instance = self.instance_id(definition.id, module_id, parameter)
        return {"text_parameter": instance, "text_parameter_default": ref.text_parameter_default}

    def object_ref(self, ref_id: str) -> ObjectRef | None:
        return self._objects.get(ref_id)

    def object_refs(self) -> dict[str, ObjectRef]:
        """All object references including those of module instances, keyed by full id."""
        return dict(self._objects)

    def visible_object_refs(self, overrides: Mapping[str, str] | None = None) -> set[str]:
        """Full ids of the object references that are active for the given parameter values."""
        overrides = overrides or {}
        visible: set[str] = set()
        if self._dynamic is not None:
            self._walk(self._dynamic, {**self.defaults, **overrides}, visible, overrides)
        return visible

    def _walk(self, node: Element, values: dict[str, str], visible: set[str], overrides: Mapping[str, str]) -> None:
        for child in node:
            name = _local_name(child.tag)
            if name == "choose":
                selected = self._select(child, values)
                if selected is not None:
                    self._walk(selected, values, visible, overrides)
            elif name == "ComObjectRefRef":
                visible.add(child.get("RefId", ""))
            elif name == "Assign":
                self._assign(child, values)
            elif name == "Module":
                self._walk_module(child, overrides, visible)
            else:
                self._walk(child, values, visible, overrides)

    def _walk_module(self, module: Element, overrides: Mapping[str, str], visible: set[str]) -> None:
        module_id = module.get("Id", "")
        definition = self._modules.get(module_id)
        if definition is None or definition.dynamic is None:
            return
        prefix = f"{module_id}_{INSTANCE_SUFFIX}_"
        values = dict(definition.defaults)
        values.update(
            {
                f"{definition.id}_{key[len(prefix) :]}": value
                for key, value in overrides.items()
                if key.startswith(prefix)
            }
        )
        found: set[str] = set()
        self._walk(definition.dynamic, values, found, {})
        visible.update(self.instance_id(definition.id, module_id, ref) for ref in found)

    @staticmethod
    def _select(choose: Element, values: dict[str, str]) -> Element | None:
        value = values.get(choose.get("ParamRefId", ""))
        fallback = None
        for when in _children(choose, "when"):
            if when.get("default") == "true":
                fallback = when
            elif when.get("test") is not None and when_matches(when.get("test", ""), value):
                return when
        return fallback

    @staticmethod
    def _assign(assign: Element, values: dict[str, str]) -> None:
        source = assign.get("SourceParamRefRef")
        value = values.get(source) if source else assign.get("Value")
        if value is not None and assign.get("TargetParamRefRef"):
            values[assign.get("TargetParamRefRef", "")] = value
