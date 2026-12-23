"""The partial System B candidate that the offline and the real job execution share (`PartialSource`)."""
import io
import json
import zipfile

import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from downloads.partial_images import DEFAULT_DATA, SEGMENT_ID, image_of, segment
from knxplain.downloads import partial_context
from knxplain.downloads.partial import PartialExecution
from knxplain.downloads.partial_context import PartialSource

PRODUCT = b'product-bytes'
PROFILE = {'application_object': 4, 'contract': {}, 'modes': ['par', 'grp', 'par,grp']}


def archive(product=PRODUCT):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as handle:
        handle.writestr('product.knxprod', product)
        handle.writestr('other.txt', b'ignored')
    return buffer.getvalue()


def desired_image(data=DEFAULT_DATA, **extra):
    return image_of(segments=[segment(data)]) | {'changes': [], **extra}


class Base:
    """The full execution that the mixin stands in front of."""

    def source(self):
        return 'app', self.original

    def candidate(self):
        return self.desired

    def contract(self):
        return {'from': 'full'}


class Job(PartialSource, Base):
    def __init__(self, mode, *, parameters=None, original=None, desired=None):
        self.download_mode = mode
        self.parameters = parameters if parameters is not None else {}
        self.archive = archive()
        self.original = original or image_of() | {'load_context': {'ctx': 1}}
        self.desired = desired or desired_image()


class Seen:
    """Replaces the profile, the image builder and the packaging of `partial_context`."""

    def __init__(self, monkeypatch, *, profile=PROFILE, baseline=None):
        self.profile, self.built, self.packed, self.asked = profile, [], [], []
        self.baseline = baseline or image_of(segments=[segment(bytes(4))])
        monkeypatch.setattr(partial_context, 'partial_profile', self.partial_profile)
        monkeypatch.setattr(partial_context, 'build_image', self.build_image)
        monkeypatch.setattr(partial_context, 'package_image', self.package_image)

    def partial_profile(self, app, image):
        self.asked.append((app, image))
        return self.profile

    def build_image(self, app, snapshot, values, **options):
        self.built.append((app, snapshot, values, options))
        return self.baseline

    def package_image(self, image, product, reading):
        self.packed.append((image, product, reading))
        return b'packaged'


class TestPartialModeChoice:
    @pytest.mark.parametrize('mode', ['', 'PAR', 'par,', 'grp,par', 'part', None])
    def test_an_unknown_mode_is_refused(self, monkeypatch, mode):
        Seen(monkeypatch)

        with refused():
            Job(mode).partial()

    def test_the_full_mode_is_no_partial_mode(self, monkeypatch):
        Seen(monkeypatch)

        with refused():
            Job('full').partial()

    def test_a_product_without_profile_is_refused(self, monkeypatch):
        Seen(monkeypatch, profile=None)

        with refused():
            Job('par').partial()

    @pytest.mark.parametrize('mode', ['par', 'grp', 'par,grp'])
    def test_a_mode_that_the_profile_does_not_offer_is_refused(self, monkeypatch, mode):
        modes = [m for m in ('par', 'grp', 'par,grp') if m != mode]
        Seen(monkeypatch, profile=PROFILE | {'modes': modes})

        with refused():
            Job(mode).partial()

    @pytest.mark.parametrize('mode', ['par', 'grp', 'par,grp'])
    def test_an_offered_mode_gives_an_execution_of_that_mode(self, monkeypatch, mode):
        Seen(monkeypatch)

        assert Job(mode).partial().mode == mode

    def test_the_profile_is_asked_for_the_product_and_the_image_of_the_archive(self, monkeypatch):
        seen = Seen(monkeypatch)
        job = Job('par')

        job.partial()

        assert seen.asked == [('app', job.original)]

    def test_the_profile_may_offer_one_mode_only(self, monkeypatch):
        Seen(monkeypatch, profile=PROFILE | {'modes': ['grp']})

        assert Job('grp').partial().mode == 'grp'


class TestBaselineAndArchive:
    def test_the_baseline_is_built_from_the_reading_without_any_change(self, monkeypatch):
        seen = Seen(monkeypatch)
        job = Job('par')

        job.partial()

        [(app, snapshot, values, options)] = seen.built
        assert app == 'app'
        assert snapshot == job.original['source_snapshot']
        assert values == {}
        assert options == {'address': '1.1.5', 'product_sha256': 'cd' * 32, 'load_context': {'ctx': 1}}

    def test_an_image_without_load_context_gives_none(self, monkeypatch):
        seen = Seen(monkeypatch)
        original = image_of()

        Job('par', original=original).partial()

        assert seen.built[0][3]['load_context'] is None

    def test_the_archive_packs_the_baseline_the_product_and_the_reading(self, monkeypatch):
        seen = Seen(monkeypatch)
        job = Job('par')

        execution = job.partial()

        [(image, product, reading)] = seen.packed
        assert image is seen.baseline
        assert product == PRODUCT
        assert json.loads(reading) == job.original['source_snapshot']
        assert execution.archive == b'packaged'

    def test_an_archive_without_product_file_is_an_error(self, monkeypatch):
        Seen(monkeypatch)
        job = Job('par')
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as handle:
            handle.writestr('other.txt', b'x')
        job.archive = buffer.getvalue()

        with pytest.raises(KeyError):
            job.partial()


class TestPatches:
    def baseline(self, data):
        return image_of(segments=[segment(data)])

    def test_the_patches_are_the_bytes_that_differ_in_order(self, monkeypatch):
        Seen(monkeypatch, baseline=self.baseline(bytes.fromhex('01020304')))

        execution = Job('par', desired=desired_image(bytes.fromhex('01ff03aa'))).partial()

        assert execution.patches == ((1, 0xff), (3, 0xaa))
        assert type(execution.patches) is tuple

    def test_without_a_difference_there_is_no_patch(self, monkeypatch):
        Seen(monkeypatch, baseline=self.baseline(DEFAULT_DATA))

        assert Job('par', desired=desired_image(DEFAULT_DATA)).partial().patches == ()

    def test_the_first_byte_counts_too(self, monkeypatch):
        Seen(monkeypatch, baseline=self.baseline(bytes.fromhex('00000000')))

        assert Job('par', desired=desired_image(bytes.fromhex('05000000'))).partial().patches == ((0, 5),)

    def test_a_segment_of_another_size_is_refused(self):
        with refused():
            PartialSource._partial_patches(image_of(segments=[segment(b'\x01\x02')]), desired_image(), 4)

    @pytest.mark.parametrize('count', [0, 2])
    def test_the_baseline_needs_exactly_one_parameter_segment(self, count):
        baseline = image_of(segments=[segment(id=f'seg-{n}') for n in range(count)])

        with refused():
            PartialSource._partial_patches(baseline, desired_image(), 4)

    @pytest.mark.parametrize('count', [0, 2])
    def test_the_candidate_needs_exactly_one_parameter_segment(self, count):
        desired = desired_image() | {'segments': [segment(id=f'seg-{n}') for n in range(count)]}

        with refused():
            PartialSource._partial_patches(image_of(), desired, 4)

    def test_a_segment_of_another_object_is_not_the_parameter_segment(self):
        desired = desired_image() | {'segments': [segment(object_index=9)]}

        with refused():
            PartialSource._partial_patches(image_of(), desired, 4)

    def change(self, **fields):
        return desired_image() | {'changes': [fields]}

    def test_a_change_of_the_parameter_segment_is_allowed(self):
        desired = self.change(target=['segment', SEGMENT_ID])

        assert PartialSource._partial_patches(image_of(), desired, 4) == ()

    def test_a_change_of_another_segment_is_refused(self):
        with refused():
            PartialSource._partial_patches(image_of(), self.change(target=['segment', 'other']), 4)

    def test_a_change_of_another_kind_of_target_is_refused(self):
        with refused():
            PartialSource._partial_patches(image_of(), self.change(target=['table', SEGMENT_ID]), 4)

    def test_a_change_without_target_is_refused(self):
        with refused():
            PartialSource._partial_patches(image_of(), self.change(kind='parameter'), 4)

    def test_a_table_rebuild_is_allowed_whatever_its_target(self):
        desired = self.change(kind='communication_table_rebuild', target=['table', 'x'])

        assert PartialSource._partial_patches(image_of(), desired, 4) == ()

    def test_a_table_rebuild_without_target_is_allowed(self):
        assert PartialSource._partial_patches(image_of(), self.change(kind='communication_table_rebuild'), 4) == ()

    def test_one_refused_change_among_allowed_ones_is_enough(self):
        desired = desired_image() | {'changes': [{'target': ['segment', SEGMENT_ID]}, {'target': ['segment', 'x']}]}

        with refused():
            PartialSource._partial_patches(image_of(), desired, 4)

    def test_the_patches_follow_the_application_object_of_the_profile(self, monkeypatch):
        Seen(monkeypatch, profile=PROFILE | {'application_object': 9},
             baseline=image_of(segments=[segment(bytes(4), object_index=9)]))
        desired = desired_image() | {'segments': [segment(DEFAULT_DATA, object_index=9)]}

        assert Job('par', desired=desired).partial().patches == ((0, 1), (1, 2), (2, 3), (3, 4))


class TestExecutionFields:
    def job(self, monkeypatch, mode='par', *, parameters=None, **desired):
        Seen(monkeypatch)
        return Job(mode, parameters=parameters, desired=desired_image(**desired))

    def test_a_plain_execution_carries_no_tables_values_or_sparse_flag(self, monkeypatch):
        execution = self.job(monkeypatch).partial()

        assert (execution.table_configuration_json, execution.parameter_values_json, execution.sparse) == (
            '', '', False)

    def test_the_tables_are_handed_over_as_json_with_sorted_keys(self, monkeypatch):
        execution = self.job(monkeypatch, 'grp', table_configuration={'b': 1, 'a': [2]}).partial()

        assert execution.table_configuration_json == '{"a": [2], "b": 1}'

    def test_empty_tables_are_handed_over_as_nothing(self, monkeypatch):
        execution = self.job(monkeypatch, 'grp', table_configuration={}).partial()

        assert execution.table_configuration_json == ''

    def test_tables_make_the_values_an_explicit_empty_set(self, monkeypatch):
        execution = self.job(monkeypatch, 'grp', table_configuration={'a': 1}).partial()

        assert execution.parameter_values_json == '{}'

    def test_the_values_are_handed_over_as_json_with_sorted_keys(self, monkeypatch):
        execution = self.job(monkeypatch, parameters={'b': 2, 'a': 1}).partial()

        assert execution.parameter_values_json == '{"a": 1, "b": 2}'

    def test_the_values_may_be_a_sequence_of_pairs(self, monkeypatch):
        execution = self.job(monkeypatch, parameters=(('b', 2), ('a', 1))).partial()

        assert execution.parameter_values_json == '{"a": 1, "b": 2}'

    def test_values_and_tables_travel_together(self, monkeypatch):
        job = self.job(monkeypatch, 'par,grp', parameters={'p': 1}, table_configuration={'t': 1})

        execution = job.partial()

        assert execution.parameter_values_json == '{"p": 1}'
        assert execution.table_configuration_json == '{"t": 1}'

    def test_the_values_in_a_group_download_are_refused(self, monkeypatch):
        job = self.job(monkeypatch, 'grp', parameters={'p': 1})

        with refused():
            job.partial()

    def test_a_group_download_without_values_is_fine(self, monkeypatch):
        assert self.job(monkeypatch, 'grp', parameters={}).partial().mode == 'grp'

    @pytest.mark.parametrize('mode', ['par', 'par,grp'])
    def test_a_sparse_transfer_is_marked_for_the_parameter_modes(self, monkeypatch, mode):
        job = self.job(monkeypatch, mode, load_context={'sparse_transfer': True})

        assert job.partial().sparse is True

    def test_a_group_download_is_never_sparse(self, monkeypatch):
        job = self.job(monkeypatch, 'grp', load_context={'sparse_transfer': True})

        assert job.partial().sparse is False

    @pytest.mark.parametrize('flag', [False, None, 0, ''], ids=safe_id)
    def test_without_the_flag_the_transfer_is_not_sparse(self, monkeypatch, flag):
        job = self.job(monkeypatch, 'par', load_context={'sparse_transfer': flag})

        assert job.partial().sparse is False

    def test_a_load_context_without_the_flag_is_not_sparse(self, monkeypatch):
        job = self.job(monkeypatch, 'par', load_context={'other': True})

        assert job.partial().sparse is False

    def test_the_sparse_flag_is_a_real_boolean(self, monkeypatch):
        job = self.job(monkeypatch, 'par', load_context={'sparse_transfer': 'yes'})

        assert job.partial().sparse is True

    def test_a_candidate_without_load_context_is_not_sparse(self, monkeypatch):
        assert self.job(monkeypatch, 'par').partial().sparse is False

    def test_the_execution_is_the_simulator_context_of_the_partial_module(self, monkeypatch):
        execution = self.job(monkeypatch).partial()

        assert isinstance(execution, PartialExecution)
        assert execution == PartialExecution(b'packaged', 'par', ((0, 1), (1, 2), (2, 3), (3, 4)))


class TestCandidateAndContract:
    class Stub:
        def candidate(self):
            return 'partial-candidate'

        def contract(self):
            return 'partial-contract'

    def job(self, mode):
        job = Job(mode)
        job.partial = lambda: self.Stub()
        return job

    def test_a_full_download_takes_the_image_of_the_full_execution(self):
        job = self.job('full')

        assert job.candidate() is job.desired

    def test_a_full_download_takes_the_contract_of_the_full_execution(self):
        assert self.job('full').contract() == {'from': 'full'}

    @pytest.mark.parametrize('mode', ['par', 'grp', 'par,grp'])
    def test_a_partial_download_takes_the_image_of_the_partial_execution(self, mode):
        assert self.job(mode).candidate() == 'partial-candidate'

    @pytest.mark.parametrize('mode', ['par', 'grp', 'par,grp'])
    def test_a_partial_download_takes_the_contract_of_the_partial_execution(self, mode):
        assert self.job(mode).contract() == 'partial-contract'

    def test_any_mode_but_full_goes_through_the_partial_check(self, monkeypatch):
        Seen(monkeypatch)
        job = Job('other')

        with refused():
            job.candidate()
