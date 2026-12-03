"""Coupler address preview, acceptance and rollback offer over the web API: fake bus only, no network, no device access."""
import pytest
from device_fixtures import key
from fastapi.testclient import TestClient
from cross_cutting.test_coupler_address_plan import ROUTER_STATE, SN, TUNNELS, description, local
from cross_cutting.test_coupler_gateway_self import FakeGateway
from commissioning.test_coupler_address_job import valid_project

from knxplain.commissioning.coupler import CouplerAddressPlan
from knxplain.projects.format import META_KEY
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

DEVICE = key('15.15.0')
PREVIEW = f'/api/devices/{DEVICE}/individual-address/preview'
EXECUTE = f'/api/devices/{DEVICE}/individual-address/execute'
HA_TUNNEL = 'Der HA-Tunnel wird getrennt und muss sich neu verbinden.'


class CouplerBus:
    """Injected bus contract: reads are canned, the gateway adapter records every write step."""
    individual_address = '15.15.241'
    gateway_endpoint = {'host': '10.10.1.61', 'port': 3671, 'transport': 'TUNNELING'}
    connection_epoch = 'epoch-1'

    def __init__(self, *, router_state=ROUTER_STATE, **gateway_options):
        self.router_state, self.adapter, self.reads, self.gateway_options = router_state, None, [], gateway_options

    async def coupler_inputs(self, address, mask, serial):
        self.reads.append((address, mask, serial))
        return {'description': description(), 'local_identity': local(), 'router_state': self.router_state,
                'tunnel_address': self.individual_address}

    def gateway_adapter(self, plan, project_groups):
        self.adapter = self.adapter or FakeGateway(plan, **self.gateway_options)
        return self.adapter


def setup(tmp_path, *, bound=True):
    raw = valid_project()
    raw.pop(META_KEY)
    if bound:
        raw['devices'][DEVICE].update(knxnetip_description=description(), tunnel_addresses=list(TUNNELS))
    store = ProjectStore.create(tmp_path / 'project.json', raw, 'Koppler')
    app = create_app(store=store, products=[tmp_path / 'product-data'], draft_path=tmp_path / 'draft.json',
                     configuration_path=tmp_path / 'configuration-draft.json')
    return store, app


def preview(client, target='1.1.0', **changes):
    return client.post(PREVIEW, json={'target_address': target, **changes})


def execute(client, review, **changes):
    return client.post(EXECUTE, json={'review_token': review['review_token'],
                                      'approval_digest': review['approval_digest'], 'confirmed': True, **changes})


def test_simulated_preview_shows_network_impact_acceptance_and_no_programming_button(tmp_path):
    store, app = setup(tmp_path)
    before = store.path.read_bytes()
    with TestClient(app) as client:
        response = preview(client, tunnel_strategy='move')
        assert response.status_code == 200, response.text
        review = response.json()
    assert HA_TUNNEL in review['network_impact']
    assert any('HA-Absenderadresse wechselt von 15.15.241' in line for line in review['network_impact'])
    assert any('Filtertabelle und Routereinstellungen werden nicht geschrieben' in line for line in review['network_impact'])
    assert 'router_state_unreadable' in review['acceptance_required']
    assert review['programming_button_required_by_workflow'] is False
    assert review['service'] == 'M_PropWrite' and review['mode'] == 'simulation'
    assert store.path.read_bytes() == before


def test_keeping_the_tunnel_addresses_says_that_the_active_path_stays_closed(tmp_path):
    _, app = setup(tmp_path)
    with TestClient(app) as client:
        review = preview(client).json()
    assert any('ACTIVE_PATH bleibt geschlossen' in line for line in review['network_impact'])


def test_unreadable_router_state_blocks_execution_without_acceptance(tmp_path):
    store, app = setup(tmp_path)
    with TestClient(app) as client:
        review = preview(client, tunnel_strategy='move').json()
        refused = execute(client, review)
        assert refused.status_code == 409 and 'router_state_unreadable' in refused.json()['detail']
        assert ProjectStore.open(store.path).data['devices'][DEVICE]['individual_address'] == '15.15.0'
        assert client.get('/api/address-commissioning').json()['pending_jobs'] == []
        again = preview(client, tunnel_strategy='move').json()
        accepted = execute(client, again, accept=again['acceptance_required'])
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()['status'] == 'verified' and accepted.json()['simulated'] is True


@pytest.mark.parametrize('preview_changes, accepted', [
    pytest.param({'tunnel_strategy': 'move'}, ['tunnel_slots_unknown'], id='acceptance-of-something-else'),
    pytest.param({}, ['alles'], id='unknown-acceptance-name-is-no-blank-cheque'),
])
def test_an_acceptance_that_does_not_cover_the_review_does_not_open_the_execution(tmp_path, preview_changes, accepted):
    _, app = setup(tmp_path)
    with TestClient(app) as client:
        review = preview(client, **preview_changes).json()
        assert accepted[0] not in review['acceptance_required']
        assert execute(client, review, accept=accepted).status_code == 409


def test_readable_router_state_needs_no_acceptance_for_a_real_move(tmp_path):
    store, app = setup(tmp_path)
    bus = CouplerBus()
    app.state.address_commissioning.connected_bus = lambda: bus
    with TestClient(app) as client:
        response = preview(client, mode='real', tunnel_strategy='move')
        assert response.status_code == 200, response.text
        review = response.json()
    assert review['acceptance_required'] == [] and bus.adapter is None
    assert bus.reads == [('15.15.0', 0x091A, SN)]
    assert review['plan']['path'] == 'device_management' and review['plan']['gateway_self'] is True
    assert CouplerAddressPlan.from_report(review['plan']).digest == review['approval_digest']


def test_real_preview_without_a_readable_router_requires_acceptance_and_sends_nothing(tmp_path):
    _, app = setup(tmp_path)
    bus = CouplerBus(router_state=None)
    app.state.address_commissioning.connected_bus = lambda: bus
    with TestClient(app) as client:
        review = preview(client, mode='real').json()
        refused = execute(client, review)
    assert 'router_state_unreadable' in review['acceptance_required']
    assert refused.status_code == 409 and bus.adapter is None


def test_real_preview_without_a_bus_is_refused(tmp_path):
    _, app = setup(tmp_path)
    with TestClient(app) as client:
        response = preview(client, mode='real')
    assert response.status_code == 422


@pytest.mark.parametrize('request_', [{'target': '1.1.5'}, {'target': '1.2.0'}, {'target': '15.15.0'},
                                      {'tunnel_strategy': 'sideways'}, {'path': 'magic'}])
def test_invalid_coupler_requests_never_create_a_review(tmp_path, request_):
    _, app = setup(tmp_path)
    with TestClient(app) as client:
        assert preview(client, **request_).status_code == 422
    assert app.state.address_commissioning.reviews == {}


def regression(tmp_path):
    """A real gateway job that ended in a forwarding regression, through the service with the fake gateway."""
    store, app = setup(tmp_path)
    service = app.state.address_commissioning
    bus = CouplerBus(seen_after=['1/1/1'])
    service.connected_bus = lambda: bus
    with TestClient(app) as client:
        review = preview(client, mode='real', tunnel_strategy='move').json()
        assert execute(client, review).status_code == 200
    return store, app, service, bus


def test_rollback_preview_route_offers_and_never_executes(tmp_path):
    store, app, service, bus = regression(tmp_path)
    job = service.jobs()[0]
    assert job['status'] == 'forwarding_regression'
    steps = list(bus.adapter.steps)
    bus.individual_address, bus.adapter = '1.1.241', None
    with TestClient(app) as client:
        response = client.post(f"/api/address-commissioning/{job['job_id']}/rollback-preview", json={'mode': 'real'})
        assert response.status_code == 200, response.text
        offer = response.json()
        assert offer['rollback_of'] == job['job_id'] and offer['plan']['target_address'] == '15.15.0'
        assert 'tunnel_slots_unknown' in offer['acceptance_required']
        assert execute(client, offer).status_code == 409  # its own approval and its own acceptance
        assert bus.adapter is None and steps == ['tunnel_addresses', 'router_address']
        assert [j['status'] for j in service.jobs()] == ['forwarding_regression']
    assert ProjectStore.open(store.path).data['devices'][DEVICE]['individual_address'] == '15.15.0'


def test_rollback_preview_for_an_unknown_job_is_refused(tmp_path):
    _, app = setup(tmp_path)
    with TestClient(app) as client:
        assert client.post('/api/address-commissioning/not-a-job/rollback-preview', json={'mode': 'simulation'}).status_code == 422
        assert client.post(f'/api/address-commissioning/{"0" * 32}/rollback-preview', json={'mode': 'simulation'}).status_code == 422


def test_only_identity_devices_take_the_coupler_branch(tmp_path):
    _, app = setup(tmp_path)
    service = app.state.address_commissioning
    assert service.is_coupler(DEVICE) is True
    assert service.is_coupler('2917dbd20f7b5633ba519ca8077600e1') is False
    assert service.is_coupler('unknown') is False


def test_the_device_list_marks_identity_devices(tmp_path):
    """The address view offers tunnel strategy and path only for a coupler, so it must know one before the preview."""
    _, app = setup(tmp_path)
    with TestClient(app) as client:
        flags = {row['address']: row['identity_only'] for row in client.get('/api/devices').json()}
        assert flags == {'1.1.1': False, '1.1.2': False, '15.15.0': True}
        assert client.get(f'/api/devices/{DEVICE}').json()['identity_only'] is True
