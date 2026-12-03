"""Product description joined with a verified capture, preserving provenance.

This is an evidence-derived device view, not a hand-maintained product database.
A profile describes usability; it does not authorize a connection or writes.
"""
import hashlib
import copy
import io
import json
import zipfile

from knxplain.products.application import Application
from knxplain.configuration.archive import verify_archive
from knxplain.configuration.decoding import decode_snapshot


def archive_application(raw):
    """Application, image and product SHA-256 of a verified offline archive, without decoding its reading."""
    verify_archive(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        image = json.loads(archive.read('offline-image.json'))
        product_bytes = archive.read('product.knxprod')
    with zipfile.ZipFile(io.BytesIO(product_bytes)) as product:
        app = Application.from_archive(product, image['application'])
    return app, image, hashlib.sha256(product_bytes).hexdigest()


class DeviceProfile:
    def __init__(self, app, snapshot, *, address, product_sha256, project_application=None):
        self.application, self.snapshot = app, copy.deepcopy(snapshot)
        self.address, self.product_sha256 = address, product_sha256
        self.project_application = project_application
        self.decoded = decode_snapshot(app, self.snapshot, address=address, product_sha256=product_sha256)

    @classmethod
    def from_archive(cls, raw):
        app, image, product_sha256 = archive_application(raw)
        return cls(app, image['source_snapshot'], address=image['address'], product_sha256=product_sha256)

    def partial_modes(self):
        """Partial modes follow the product data and the capture. Any image that cannot be built offers none."""
        from knxplain.configuration.image import build_image
        from knxplain.downloads.partial import partial_modes
        try:
            baseline = build_image(self.application, self.snapshot, {}, address=self.address,
                                   product_sha256=self.product_sha256)
            return partial_modes(self.application, baseline)
        except ValueError:
            return []

    def describe(self):
        app, snapshot = self.application, self.snapshot
        from knxplain.downloads.execution_profile import execution_model
        try:
            execution_model(app)
            modes = ['full']
        except ValueError:
            modes = []
        if modes:
            modes.extend(self.partial_modes())
        return {
            'format': 'knxplain-device-profile',
            'version': 1,
            'address': self.address,
            'product': {
                'application': app.id,
                'mask': f'0x{app.mask_version:04X}',
                'sha256': self.product_sha256,
                'master_data_sha256': app.master_data_sha256,
            },
            'capture': {
                'application': snapshot['application'],
                'program': dict(snapshot['program']),
                'mask': snapshot['mask'],
                'captured_at': snapshot.get('finished'),
                'sha256': hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
                'segments': len(snapshot.get('segments', [])),
                'properties': len(snapshot.get('properties', [])),
            },
            'usage': {'simulation_download_modes': modes, 'requires_plan_validation': True},
            'parameters': {
                'known': len(self.decoded['values']),
                'visible_complete': self.decoded['visible_parameters_complete'],
            },
            'project_application': self.project_application,
            'project_application_matches': None
            if self.project_application is None
            else self.project_application == app.id,
            'provenance': {
                'layout_and_types': 'product_and_mask_data',
                'actual_values': 'verified_capture',
                'unknown_values_filled': False,
                'fresh_capture_proven': False,
            },
            'write_authorized': False,
            'hardware_download_verified': False,
        }
