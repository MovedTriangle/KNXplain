"""Runtime object index of every reader property target, resolved by the procedure the mask family names.

Only the device object (index 0) is fixed by the KNX standard. A mask resource in the `SystemProperty` space
names a fixed index. A reference of the mask profile (`InterfaceObject Index`, load plan `ObjIdx`) is resolved by
the family's `OBJECT_RESOLUTION`: `io_list` finds its type in PID_IO_LIST (71), the way the System B adapter
writes; `object_type` checks PID 1 at the reference itself, the way the System 7 adapter writes.
"""
from dataclasses import dataclass
from typing import Literal

from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.state_evidence import rules_for
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.resources import ResourceAccess
from knxplain.downloads.targets import occurrences, profile_objects, runtime_mapping
from knxplain.i18n import t
from knxplain.transport.apdu import APDUError

IO_LIST = (0, 71)


@dataclass(frozen=True)
class ObjectTarget:
    reference: int
    form: Literal['fixed', 'profile']


class CachedIoListAccess:
    """A device access that serves PID_IO_LIST from the list the resolver has read and checked once.

    Until then every read reaches the device, so the stability check of the first read stays real."""

    def __init__(self, access):
        self.inner = access
        self._answers = None

    def prime(self, types):
        self._answers = {(1, 0): len(types).to_bytes(2, 'big'),
                         (len(types), 1): b''.join(kind.to_bytes(2, 'big') for kind in types)}

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        if (index, pid) == IO_LIST and self._answers is not None and (count, start) in self._answers:
            return self._answers[count, start]
        return await self.inner.property(index, pid, count, start, max_apdu)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def io_list_index(objects: dict, io_list: list, reference: int) -> int:
    """The runtime index of a profile reference in an IO list (runtime_mapping with the occurrence of duplicate
    types). Raises APDUError when the type is missing or ambiguous. Shared by the reader and the validation."""
    kind = objects[reference]
    contract = {'types': {reference: kind}}
    if list(objects.values()).count(kind) > 1:
        contract['occurrences'] = {reference: occurrences(objects)[reference]}
    return runtime_mapping(io_list, contract)[reference]


def procedure(app):
    """(procedure, profile objects) of a product, as the reader resolves it."""
    from knxplain.devices.masks.catalog import profile_for_application
    resolver = ObjectResolver.for_capture(None, app, profile_for_application(app))
    return resolver.strategy, resolver.objects


def _error(message, reference, **details):
    return ConfigurationReadError(message, details={'code': 'object_resolution_failed',
                                                    'object_reference': reference, **details})


class ObjectResolver:
    def __init__(self, access, objects: dict, strategy: str | None):
        self.access = access if isinstance(access, CachedIoListAccess) else CachedIoListAccess(access)
        self.objects, self.strategy = objects, strategy
        self._io_list, self._checked, self._resolved, self._io_list_source = None, {}, False, None

    @classmethod
    def for_capture(cls, access, app, profile):
        """The family names its procedure as `OBJECT_RESOLUTION`, or derives it from the mask data with
        `object_resolution(app)` when its masks differ (System 300)."""
        rules = rules_for(profile)
        derive = getattr(rules, 'object_resolution', None)
        strategy = derive(app) if derive is not None else getattr(rules, 'OBJECT_RESOLUTION', None)
        return cls(access, profile_objects(app), strategy)

    async def runtime_index(self, target: ObjectTarget) -> int:
        reference = target.reference
        if not 0 <= reference <= 255:
            raise _error(t("Object reference outside the address space."), reference)
        if target.form == 'fixed':
            return reference
        self._resolved = True
        if self.strategy == 'fixed':
            return reference
        if self.strategy == 'object_type':
            return await self._checked_type(reference)
        if self.strategy is None:
            raise _error(t("The mask sets no object resolution."), reference)
        if reference not in self.objects:
            raise _error(
                t("The object reference {reference} is not in the profile of the mask.", reference=reference), reference
            )
        return await self._from_io_list(reference)

    async def _from_io_list(self, reference):
        if self._io_list is None:
            device = ResourceAccess(self.access.inner, None)
            try:
                self._io_list = await device.object_types()
            except UnsupportedLayout as error:
                raise _error(
                    t("The object list of the device cannot be read: {error}", error=error), reference
                ) from error
            self._io_list_source = device.object_list_source
            self.access.prime(self._io_list)
        kind = self.objects[reference]
        try:
            return io_list_index(self.objects, self._io_list, reference)
        except APDUError as error:
            raise _error(
                t(
                    "Object type {kind} of reference {reference} is not unique in the object list of the device.",
                    kind=kind,
                    reference=reference,
                ),
                reference,
                object_type=kind,
            ) from error

    async def _checked_type(self, reference):
        """The reference is the index, as the adapter of the family writes. A profile object must have its declared
        type. An object beyond the profile (manufacturer specific) keeps the type it reports, as evidence."""
        kind = self.objects.get(reference)
        actual = await self.access.property(reference, 1)
        if len(actual) != 2 or (kind is not None and actual != kind.to_bytes(2, 'big')):
            raise _error(t("Object type at object {reference} is {actual}, the profile needs {kind}.",
                           reference=reference, actual=actual.hex(), kind=kind),
                         reference, object_type=kind)
        self._checked[reference] = int.from_bytes(actual, 'big')
        return reference

    async def verify_unchanged(self) -> None:
        """Read the resolution evidence again, past the cache. Any difference rejects the reading."""
        changed = t("The object list of the device changed during the reading.")
        if self._io_list is not None:
            device = ResourceAccess(self.access.inner, None)
            try:
                again = await device.object_types()
            except UnsupportedLayout as error:
                raise ConfigurationReadError(changed) from error
            if (again, device.object_list_source) != (self._io_list, self._io_list_source):
                raise ConfigurationReadError(changed)
        for reference, kind in self._checked.items():
            if await self.access.inner.property(reference, 1) != kind.to_bytes(2, 'big'):
                raise ConfigurationReadError(changed)

    def evidence(self) -> dict:
        """The procedure that resolved the profile targets of this reading and what proves it. Empty when no
        profile target was resolved."""
        if not self._resolved or self.strategy is None:
            return {}
        result = {'object_resolution': self.strategy}
        if self._io_list is not None:
            result['io_list'] = list(self._io_list)
            if self._io_list_source == 'object_type_scan':
                result['io_list_source'] = self._io_list_source
        if self._checked:
            result['object_types'] = [[ref, kind] for ref, kind in sorted(self._checked.items())]
        return result
