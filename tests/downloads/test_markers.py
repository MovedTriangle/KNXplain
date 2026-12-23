"""Download markers: bytes that ETS writes and the firmware changes after the restart."""
import pytest

from knxplain.downloads import markers
from knxplain.downloads.markers import DownloadMarker, accepted_after_restart, marker_at, marker_for

OTHER = DownloadMarker(application='M-0001_A-0001-01-0000', segment='M-0001_A-0001-01-0000_AS-0100', address=0x100,
                       size=4, written_hex='01020304', readback_hex='00000000', evidence='capture')
KNOWN = markers.MARKERS[0]


@pytest.fixture
def two_markers(monkeypatch):
    monkeypatch.setattr(markers, 'MARKERS', (OTHER, KNOWN))


class TestKnownMarker:
    def test_the_proven_marker_has_written_and_read_back_bytes_of_its_size(self):
        assert len(markers.MARKERS) >= 1
        for marker in markers.MARKERS:
            assert len(bytes.fromhex(marker.written_hex)) == marker.size
            assert len(bytes.fromhex(marker.readback_hex)) == marker.size
            assert marker.written_hex != marker.readback_hex
            assert marker.evidence

    def test_a_marker_cannot_be_changed(self):
        with pytest.raises(AttributeError):
            KNOWN.size = 3


class TestMarkerFor:
    def test_the_marker_is_found_by_application_and_segment(self):
        assert marker_for(KNOWN.application, KNOWN.segment) is KNOWN

    def test_a_later_marker_is_found_too(self, two_markers):
        assert marker_for(OTHER.application, OTHER.segment) is OTHER
        assert marker_for(KNOWN.application, KNOWN.segment) is KNOWN

    @pytest.mark.parametrize('application', ['M-0000_A-other', ''])
    def test_another_application_has_no_marker(self, application):
        assert marker_for(application, KNOWN.segment) is None

    def test_another_segment_of_the_application_has_no_marker(self):
        assert marker_for(KNOWN.application, KNOWN.segment + '_x') is None

    def test_the_application_and_the_segment_must_both_match(self, two_markers):
        assert marker_for(OTHER.application, KNOWN.segment) is None
        assert marker_for(KNOWN.application, OTHER.segment) is None


class TestMarkerAt:
    def test_the_marker_is_found_by_application_address_and_size(self):
        assert marker_at(KNOWN.application, KNOWN.address, KNOWN.size) is KNOWN

    def test_a_later_marker_is_found_too(self, two_markers):
        assert marker_at(OTHER.application, OTHER.address, OTHER.size) is OTHER

    @pytest.mark.parametrize(('application', 'address', 'size'), [
        ('M-0000_A-other', KNOWN.address, KNOWN.size),
        (KNOWN.application, KNOWN.address + 1, KNOWN.size),
        (KNOWN.application, KNOWN.address - 1, KNOWN.size),
        (KNOWN.application, KNOWN.address, KNOWN.size + 1),
        (KNOWN.application, KNOWN.address, KNOWN.size - 1),
    ])
    def test_each_of_the_three_parts_must_match(self, application, address, size):
        assert marker_at(application, address, size) is None

    def test_the_address_of_another_marker_does_not_match(self, two_markers):
        assert marker_at(KNOWN.application, OTHER.address, OTHER.size) is None


class TestAcceptedAfterRestart:
    def test_the_written_and_the_reset_value_are_accepted_for_the_marker(self):
        accepted = accepted_after_restart(KNOWN.application, KNOWN.address, KNOWN.size, KNOWN.written_hex)

        assert accepted == {KNOWN.written_hex, KNOWN.readback_hex}

    def test_other_bytes_at_the_marker_must_stay_as_written(self):
        assert accepted_after_restart(KNOWN.application, KNOWN.address, KNOWN.size, '0202') == {'0202'}

    def test_the_reset_value_is_no_written_value(self):
        assert accepted_after_restart(KNOWN.application, KNOWN.address, KNOWN.size,
                                      KNOWN.readback_hex) == {KNOWN.readback_hex}

    @pytest.mark.parametrize('application', ['M-0000_A-other', ''])
    def test_a_foreign_application_must_stay_as_written(self, application):
        accepted = accepted_after_restart(application, KNOWN.address, KNOWN.size, KNOWN.written_hex)

        assert accepted == {KNOWN.written_hex}

    def test_other_bytes_than_the_marker_must_stay_as_written(self):
        accepted = accepted_after_restart(KNOWN.application, KNOWN.address + 2, KNOWN.size, KNOWN.written_hex)

        assert accepted == {KNOWN.written_hex}

    def test_each_marker_has_its_own_values(self, two_markers):
        accepted = accepted_after_restart(OTHER.application, OTHER.address, OTHER.size, OTHER.written_hex)

        assert accepted == {OTHER.written_hex, OTHER.readback_hex}
