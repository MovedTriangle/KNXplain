"""Application state read before and after a capture, selected by the mask file.

Masks with property-mapped load state machines (feature `PropertyMappedLsms` = 1) report the load state of the
application object in PID 5. Other masks prove their state through the family's state resource: BCU1 the run
control byte `ApplicationRunStatus`, M112 masks without property LSMs the memory `ApplicationLoadStatus`.
"""
from importlib import import_module

from xknx.management.procedures import dmp_interface_object_read_r

from knxplain.configuration.errors import ConfigurationReadError
from knxplain.devices.masks.resources import ResourceAccess
from knxplain.i18n import t

LOADED = '01'


def _changed() -> str:
    return t("The application state changed during the reading.")


def rules_for(profile):
    return import_module(f'knxplain.devices.masks.{profile.family}.configuration')


def _property_mapped(profile) -> bool:
    return profile.features.get('PropertyMappedLsms') == '1'


async def read_state(conn, profile, index, record, phase):
    """Record the state of `phase` ('before' or 'after'); raise if it does not allow or no longer matches a read."""
    if not _property_mapped(profile):
        await _read_family_state(conn, profile, record, phase)
        return
    if index is None:
        raise ConfigurationReadError(t("The application object is missing for the load state."))
    state = (await dmp_interface_object_read_r(conn, index, 5, 1, 1)).hex()
    record[f'application_load_state_{phase}'] = state
    if state == LOADED:
        return
    if phase == 'after':
        raise ConfigurationReadError(_changed())
    raise ConfigurationReadError(
        t("The application is not loaded (object {index}, load state {state}).", index=index, state=state),
        details={'code': 'application_not_loaded', 'object_index': index, 'state_hex': state},
    )


async def _read_family_state(conn, profile, record, phase):
    from knxplain.devices.reader import access_for
    rules = rules_for(profile)
    resources = ResourceAccess(access_for(conn), profile, style=rules.MANAGEMENT_STYLE)
    state = await resources.read(rules.STATE_RESOURCE)
    evidence = record.setdefault('application_state_evidence', {'resource': rules.STATE_RESOURCE})
    evidence[phase] = state.hex()
    if not rules.accepts_state(state):
        raise ConfigurationReadError(_changed() if phase == 'after' else t("The application is not ready to read."))
    if phase == 'after' and evidence['before'] != evidence['after']:
        raise ConfigurationReadError(_changed())


def validate_state_evidence(app, snapshot):
    """Offline check of the recorded state; the evidence form must be the one the mask file selects. Raises
    ValueError. Readings captured before `mask_family` was recorded carry no family and are checked by form only."""
    from knxplain.devices.masks.catalog import profile_for_application
    profile = profile_for_application(app)
    if snapshot.get('mask_family', profile.family) != profile.family:
        raise ValueError(t("The reading belongs to another mask family."))
    evidence = snapshot.get('application_state_evidence')
    load_state = {k for k in ('application_load_state_before', 'application_load_state_after') if k in snapshot}
    if _property_mapped(profile):
        if evidence is not None:
            raise ValueError(t("For this mask, the state evidence must be the load state of the application object."))
        if not snapshot.get('application_load_state_before') == snapshot.get('application_load_state_after') == LOADED:
            raise ValueError(t("The application was not reported as loaded all the time."))
        return
    if evidence is None or load_state:
        raise ValueError(t("For this mask, the state evidence must be the state resource of the family."))
    profile.require('configuration')
    rules = rules_for(profile)
    if evidence.get('resource') != rules.STATE_RESOURCE or evidence.get('before') != evidence.get('after'):
        raise ValueError(t("The family and state evidence of the capture do not match."))
    if not rules.accepts_state(bytes.fromhex(evidence.get('before', ''))):
        raise ValueError(t("The family state does not allow a parameter evaluation."))
