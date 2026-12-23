"""Choice of the execution model of a download: the management model of the mask, proven by the mask files."""
import copy

import pytest

from configuration.conftest import make_app, refused
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.downloads import execution_profile
from knxplain.downloads.execution_profile import ROUTER, _offline_filter, execution_model


def with_model(mask, model):
    """An application whose mask definition names another management model (a private copy, never the shared one)."""
    app = make_app(mask)
    app.mask_definition = copy.deepcopy(app.mask_definition)
    app.mask_definition.set('ManagementModel', model)
    return app


class TestExecutionModel:
    @pytest.mark.parametrize(('mask', 'model'), [
        ('MV-0010', 'Bcu1'), ('MV-0012', 'Bcu1'), ('MV-1011', 'Bcu1'), ('MV-0020', 'Bcu2'),
        ('MV-0701', 'BimM112'), ('MV-0705', 'BimM112'), ('MV-07B0', 'SystemB'), ('MV-17B0', 'SystemB'),
        ('MV-27B0', 'SystemB'), ('MV-0300-01000000000000000000', 'PropertyBased'),
        ('MV-0300-01000001000000000000', 'PropertyBased')])
    def test_a_mask_with_a_proven_download_runs_in_its_management_model(self, mask, model):
        assert execution_model(make_app(mask)) == model

    @pytest.mark.parametrize('mask', ['MV-091A', 'MV-0900'])
    def test_a_coupler_with_an_offline_filter_table_runs_as_router(self, mask):
        assert execution_model(make_app(mask)) == ROUTER == 'Router'

    def test_a_mask_with_a_filter_table_outside_the_offline_image_is_refused(self):
        with refused() as caught:
            execution_model(make_app('MV-2920'))

        assert isinstance(caught.value.__cause__, UnsupportedMask)

    def test_a_mask_without_a_management_model_is_refused(self):
        with refused():
            execution_model(make_app('MV-0000'))

    def test_a_management_model_without_executor_is_refused(self):
        with refused():
            execution_model(with_model('MV-07B0', 'Other'))

    def test_a_management_model_that_contradicts_the_mask_file_is_refused(self):
        with refused() as caught:
            execution_model(with_model('MV-07B0', 'Bcu2'))

        assert isinstance(caught.value.__cause__, UnsupportedMask)

    def test_a_model_that_does_not_exist_gives_no_cause(self):
        with refused() as caught:
            execution_model(with_model('MV-07B0', 'Other'))

        assert caught.value.__cause__ is None

    def test_a_mask_file_that_waits_for_review_is_refused(self, monkeypatch):
        def pending(profile):
            raise UnsupportedMask('review pending')

        monkeypatch.setattr(execution_profile, 'require_current_mask_files', pending)

        with refused() as caught:
            execution_model(make_app('MV-07B0'))

        assert isinstance(caught.value.__cause__, UnsupportedMask)

    def test_the_mask_files_are_checked_for_every_model(self, monkeypatch):
        seen = []
        monkeypatch.setattr(execution_profile, 'require_current_mask_files', lambda profile: seen.append(profile))

        execution_model(make_app('MV-0020'))

        assert len(seen) == 1 and seen[0].management_model == 'Bcu2'

    def test_a_router_is_checked_against_the_mask_files_too(self, monkeypatch):
        def pending(profile):
            raise UnsupportedMask('review pending')

        monkeypatch.setattr(execution_profile, 'require_current_mask_files', pending)

        with refused():
            execution_model(make_app('MV-091A'))

    def test_the_model_is_the_management_model_of_the_mask_not_a_name_from_the_mask_number(self):
        app = make_app('MV-0020')

        assert execution_model(app) == app.mask_definition.get('ManagementModel')

    @pytest.mark.parametrize('mask', ['', 'XX', 'MV-ZZZZ'])
    def test_an_application_without_a_valid_mask_version_is_refused_with_a_translated_error(self, mask):
        with refused() as caught:
            execution_model(make_app(mask))

        assert caught.value.args[0].source == 'Invalid mask version of the application.'


class TestOfflineFilter:
    @pytest.mark.parametrize('mask', ['MV-091A', 'MV-0900'])
    def test_a_filter_table_in_an_address_space_of_the_offline_image_is_found(self, mask):
        assert _offline_filter(make_app(mask)) is True

    @pytest.mark.parametrize('mask', ['MV-2920', 'MV-07B0', 'MV-0020', 'MV-0000'])
    def test_a_mask_without_such_a_filter_table_gives_false(self, mask):
        assert _offline_filter(make_app(mask)) is False
