"""Verified archive input shared by offline workflow and read-only inspection."""
import io
import json
import zipfile

from knxplain.products.application import Application, management_model
from knxplain.configuration.archive import verify_archive
from knxplain.downloads.typed_contract import typed_contract
from knxplain.downloads.runtime import profile_contract
from knxplain.transport.apdu import APDUError

# Management models whose load state machines are property-mapped LSMs with a profile contract (System 7 and System 2
# executions build their own contract from the mask's control space)
CONTRACT_MODELS = frozenset({'SystemB', 'PropertyBased'})


def archive_input(raw):
    verify_archive(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        image = json.loads(archive.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(archive.read('product.knxprod'))) as product:
            app = Application.from_archive(product, image['application'])
    return image, contract_or_none(app, image)


def contract_or_none(app, image):
    """Profile contract of a System B or System 300 archive, derived from the product's mask data and the load plan.

    None for other management models and for products whose resources do not allow a contract.
    """
    if management_model(app) not in CONTRACT_MODELS:
        return None
    try:
        return profile_contract(app, image)
    except APDUError:
        pass
    try:  # Plans that also write standard configuration properties need their typed entries.
        return typed_contract(app, image)
    except APDUError:
        return None
