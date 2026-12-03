"""Partial System B candidate shared by the offline and the real job execution."""
import io
import json
import zipfile

from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.downloads.partial import (PARTIAL_MODES, PartialExecution, group_mode_no_parameters, parameter_segments,
                                        partial_profile)
from knxplain.i18n import t


class PartialSource:
    """Mixin before a System B execution with the fields `download_mode`, `parameters` and `archive`.

    A partial mode starts from the baseline built from the reading and carries only the selected changes,
    so the offline and the real job build the very same candidate and contract.
    """

    def partial(self):
        if self.download_mode not in PARTIAL_MODES:
            raise ValueError(t("The partial download mode is invalid."))
        app, original = self.source()
        profile = partial_profile(app, original)
        if profile is None or self.download_mode not in profile['modes']:
            raise ValueError(t("The local partial adapter is not proven for this profile and this mode."))
        baseline = build_image(app, original['source_snapshot'], {}, address=original['address'],
                               product_sha256=original['product_sha256'], load_context=original.get('load_context'))
        desired = super().candidate()
        patches = self._partial_patches(baseline, desired, profile['application_object'])
        if self.download_mode == 'grp' and self.parameters:
            raise ValueError(group_mode_no_parameters())
        with zipfile.ZipFile(io.BytesIO(self.archive)) as archive:
            product = archive.read('product.knxprod')
        raw = package_image(baseline, product, json.dumps(original['source_snapshot']).encode())
        tables = desired.get('table_configuration')
        return PartialExecution(raw, self.download_mode, patches,
            json.dumps(tables, sort_keys=True) if tables else '',
            bool(desired.get('load_context', {}).get('sparse_transfer')) and self.download_mode in {'par', 'par,grp'},
            json.dumps(dict(self.parameters), sort_keys=True) if tables or self.parameters else '')

    @staticmethod
    def _partial_patches(baseline, desired, application_object):
        old = parameter_segments(baseline, application_object)
        new = parameter_segments(desired, application_object)
        if len(old) != 1 or len(new) != 1 or old[0]['size'] != new[0]['size']:
            raise ValueError(t("The geometry of the partial parameters is not supported."))
        if any(change.get('target') != ['segment', new[0]['id']] and change.get('kind') != 'communication_table_rebuild'
               for change in desired['changes']):
            raise ValueError(t("The partial mode cannot transfer this parameter assignment yet."))
        return tuple((n, after) for n, (before, after) in enumerate(zip(
            bytes.fromhex(old[0]['data_hex']), bytes.fromhex(new[0]['data_hex']))) if before != after)

    def candidate(self):
        return super().candidate() if self.download_mode == 'full' else self.partial().candidate()

    def contract(self):
        return super().contract() if self.download_mode == 'full' else self.partial().contract()
