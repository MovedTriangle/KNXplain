"""Device usability is derived from bound product/capture evidence, not defaults."""
from fixture_data import current_archive
import copy
import pytest
from knxplain.devices.profile import DeviceProfile


@pytest.mark.parametrize('address', ['1.1.1', '1.1.4', '1.1.7', '1.1.11', '1.1.14', '1.1.19'])
def test_product_and_capture_remain_distinct_sources(address):
    profile = DeviceProfile.from_archive(current_archive(address))
    report = profile.describe()
    assert report['address'] == address
    assert report['parameters']['known'] > 0
    assert report['product']['application'] == profile.snapshot['application']
    assert report['provenance']['unknown_values_filled'] is False
    assert report['provenance']['fresh_capture_proven'] is False
    assert not report['write_authorized'] and not report['hardware_download_verified']
    snapshot = copy.deepcopy(profile.snapshot)
    snapshot['program']['version'] ^= 1
    with pytest.raises(ValueError):
        DeviceProfile(profile.application, snapshot, address=address, product_sha256=profile.product_sha256)


def test_product_hash_mismatch_is_rejected():
    profile = DeviceProfile.from_archive(current_archive('1.1.7'))
    with pytest.raises(ValueError):
        DeviceProfile(profile.application, profile.snapshot, address=profile.address, product_sha256='0' * 64)
