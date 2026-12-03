"""Offline ETS6.4.8718.0 selection rules, not device write authority.

Source: saved HawkNET CIL, EvaluateAppliesTo 06001c59 and TransformAuto
06001396/130c/127b/1287/1362/1354.
"""
from knxplain.i18n import t
from knxplain.products.application import _child, _children

MODES = {'full': 128, 'par': 1, 'grp': 2, 'par,grp': 3}
BASE_CONTROLS = {
    'Connect', 'Disconnect', 'Restart', 'Delay', 'MapError', 'ProgressText',
    'ClearCachedObjectTypes', 'DeclarePropDesc', 'ClearLCFilterTable',
    'LoadImageProp', 'LoadImageMem', 'LoadImageRelMem', 'ReadFunctionProp',
    'WriteMem', 'WriteRelMem', 'InvokeFunctionProp', 'CompareProp',
    'CompareMem', 'CompareRelMem', 'MaxLength',
}


def invalid_expected_ap2() -> str:
    return t("Invalid expected AP2 identifier.")


def applies_to(value, mode):
    flags = MODES[mode]
    full = bool(flags & 128)
    predicates = {'full': full, 'par': not full and bool(flags & 1),
                  'grp': not full and bool(flags & 2),
                  'full,par': full or bool(flags & 1),
                  'full,grp': full or bool(flags & 2),
                  'par,grp': not full and flags & 3 == 3,
                  'full,par,grp': True, 'all': True, 'auto': True}
    if value not in predicates:
        raise ValueError(t("Unknown AppliesTo condition."))
    return predicates[value]


def object_type(app, attrs):
    key = 'LsmIdx' if 'LsmIdx' in attrs else 'ObjIdx'
    if key not in attrs:
        return int(attrs['ObjType']) if 'ObjType' in attrs else None
    configs = [c for c in _children(app.mask_definition, 'HawkConfigurationData')
               if c.get('LegacyVersion') is None]
    types = [int(n.get('ObjectType')) for c in configs
             for n in _children(_child(c, 'InterfaceObjects'), 'InterfaceObject')
             if n.get('Index') == attrs[key] and n.get('ObjectType') is not None]
    return types[0] if len(configs) == 1 and len(types) == 1 else None


def transform_auto(app, name, attrs, mode, context):
    """True=keep, False=remove, string=precise unresolved reason.

    Unknown mappings never use a guessed numeric index-to-type convention.
    Full plans do not pass through ETS's partial-only transformation stage.
    """
    name = name.removeprefix('LdCtrl')
    if mode == 'full' or name in BASE_CONTROLS:
        return True
    if name in {'TaskPtr', 'TaskCtrl1', 'TaskCtrl2'}:
        return False
    if name == 'SetControlVariable':
        variable, value = attrs.get('Name'), attrs.get('Value')
        if variable not in {
            'EnableSegmentWrite',
            'EnableVerifyOnWriteDirect',
            'EnableOptimisticWrite',
            'EnableMemoryAutoVerify',
        } or value not in {'true', 'false', '1', '0'}:
            raise ValueError(t("Invalid load control variable."))
        context.setdefault('load_control_variables', {})[variable] = value in {'true','1'}
        return True
    if name not in {'WriteProp', 'RelSegment', 'Load', 'LoadCompleted', 'Unload', 'TaskSegment', 'AbsSegment'}:
        return 'partial_auto_transform_unsupported'
    typ = object_type(app, attrs)
    if typ is None:
        return 'partial_object_type_unresolved'
    groups, parameters = bool(MODES[mode] & 2), bool(MODES[mode] & 1)
    if name == 'AbsSegment':
        if typ in {1,2,9}:
            return groups
        if typ not in {3,4}:
            return True
        if typ == 4:
            if not parameters:
                return False
            if 'expected_ap2' not in context:
                return 'partial_ap2_context_unknown'
            if context['expected_ap2'] is None:
                return False
        if int(attrs['MemType']) != 3 or not context.get('load_control_variables', {}).get('EnableSegmentWrite', True):
            return False
        return {'operation':'LdCtrlWriteMem','attributes':{'AddressSpace':'Standard',
                'Address':attrs['Address'],'Size':attrs['Size'],'Verify':'true'}}
    if name == 'WriteProp':
        pid = int(attrs['PropId'])
        return groups if (typ in {1, 2} and pid == 23 or typ == 9 and pid in {51, 52}) else True
    if name in {'Unload', 'TaskSegment'}:
        if typ in {3, 4} or name == 'Unload' and typ == 9:
            return False
        return groups if typ in {1, 2, 9} else True
    if typ in {1, 2, 9}:
        return groups
    if typ == 4:
        if name in {'Load', 'LoadCompleted'} and not parameters:
            return False
        if 'expected_ap2' not in context:
            return 'partial_ap2_context_unknown'
        if context['expected_ap2'] is not None and not _identity(context['expected_ap2']):
            raise ValueError(invalid_expected_ap2())
        return context['expected_ap2'] is not None
    return True


def product_context(app):
    """Only explicit product-native bindings; no memory/project inference."""
    context = dict(getattr(app, 'download_program_context', {}))
    options = _child(_child(app.program, 'Static'), 'Options')
    context['options'] = dict(options.attrib) if options is not None else {}
    return context


def _identity(value):
    return isinstance(value, dict) and set(value) == {'manufacturer', 'number', 'version'} and all(
        type(value[k]) is int and 0 <= value[k] <= limit
        for k, limit in (('manufacturer', 65535), ('number', 65535), ('version', 255)))


def evaluate_preliminaries(*, mode, expected_ap1, context, observed, prefer_partial=False):
    """Return a reviewable decision from observations. Never broadens a write.

    AP2 status branches follow 060007eb, IL0df7/126a/0f80/11ca/12c1.
    The specific
    inner DeviceManagementException tolerance is represented explicitly;
    timeouts, access errors and generic failures never enter that branch.
    Mask compatibility must be supplied by a profile resolver, not guessed.
    """
    if mode not in MODES or not _identity(expected_ap1):
        raise ValueError(t("Invalid download mode or expected AP1 identifier."))
    attempting = mode == 'full' and prefer_partial
    result = {'requested_mode': mode, 'decision': 'full' if mode == 'full' and not attempting else 'partial',
              'blockers': [], 'observations_required': [], 'warnings': [], 'written': False, 'executable': False}
    if result['decision'] == 'full':
        return result
    missing, errors = result['observations_required'], result['blockers']
    options = context.get('options', {})
    if observed.get('mask_compatible') is not True:
        (errors if observed.get('mask_compatible') is False else missing).append(
            'mask_incompatible' if observed.get('mask_compatible') is False else 'mask_compatibility'
        )
    if type(observed.get('ap1_state')) is not int or observed['ap1_state'] != 1:
        (missing if 'ap1_state' not in observed else errors).append('ap1_loaded_state')
    actual = observed.get('ap1')
    if not _identity(actual):
        missing.append('ap1_identity')
    elif actual != expected_ap1:
        patch = options.get('LegacyPatchManufacturerIdInTaskSegment') == 'true'
        if not (
            patch and actual['manufacturer'] == 2 and all(actual[k] == expected_ap1[k] for k in ('number', 'version'))
        ):
            errors.append('ap1_identity_mismatch')
    if options.get('LegacyAllowPartialDownloadIfAp2Mismatch') != 'true':
        if 'expected_ap2' not in context:
            missing.append('expected_ap2')
        else:
            expected = context['expected_ap2']
            if expected is not None and not _identity(expected):
                raise ValueError(invalid_expected_ap2())
            error = observed.get('ap2_error')
            if error:
                if expected is not None or error != 'DeviceManagementException':
                    errors.append('ap2_read_error')
            elif expected is None:
                state = observed.get('ap2_state')
                if type(state) is not int or not 0 <= state <= 255:
                    missing.append('ap2_loaded_state')
                elif state == 1:
                    result['warnings'].append('unexpected_ap2_loaded')
                elif state != 0:
                    # ETS tries the optional ID resource for these states;
                    # an entirely zero ID clears the AP2 status diagnostic.
                    if not _identity(observed.get('ap2')):
                        missing.append('ap2_identity')
                    elif not any(observed['ap2'].values()):
                        result['warnings'].append('ap2_state_with_empty_identity')
                    else:
                        errors.append('ap2_loaded_state')
            elif type(observed.get('ap2_state')) is not int or not 0 <= observed['ap2_state'] <= 255:
                missing.append('ap2_loaded_state')
            elif observed['ap2_state'] != 1:
                errors.append('ap2_loaded_state')
            elif not _identity(observed.get('ap2')):
                missing.append('ap2_identity')
            elif observed['ap2'] != expected:
                errors.append('ap2_identity_mismatch')
    if errors or missing:
        result['decision'] = ('full_recompile_required' if attempting and errors and not missing
                              and 'mask_incompatible' not in errors and 'ap2_read_error' not in errors else 'blocked')
    return result
