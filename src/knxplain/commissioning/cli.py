"""Preview/simulate/explicitly execute serial-bound address commissioning.

Verified real changes update the native project through the shared coordinator.
No parameter download, restart or programming-mode write.
Real execution is never the default; the digest binds a concrete user's approval
to a reviewed plan, and is not an authentication credential.

Couplers and IP routers without application (identity devices) are planned from the project data only: this CLI reads
no router state and no gateway description, so its preview and `--simulate` are a model. The real address change of a
coupler runs only through the web service, which reads those facts under the bus lock. `--rollback-of` previews the
rollback of a job with a forwarding regression.
"""
import argparse
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from xknx.exceptions import XKNXException

from knxplain.projects.format import read_project
from knxplain.commissioning.serial import AddressJob
from knxplain.commissioning.adapter.virtual import VirtualAddressAdapter, VirtualGatewayAdapter
from knxplain.commissioning.coupler import (
    ACCEPTANCE,
    STRATEGIES,
    CouplerAddressJob,
    GatewaySelfJob,
    PATHS,
    choose_path,
    coupler_plan,
    missing_acceptance,
    rollback_plan,
    simulated_inputs,
)
from knxplain.devices.facts import is_identity_only
from knxplain.commissioning.adapter.xknx import XknxAddressAdapter
from knxplain.commissioning.project_update import HOUSE_EXCLUSIONS, project_plan
from knxplain.storage.atomic import Journal
from knxplain.commissioning.service import AddressCommissioning, exclusive_bus, recover_local_files
from knxplain.configuration.service import ConfigurationDraft
from knxplain.projects.context import ProjectContext
from knxplain.projects.draft import DraftStore
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore


async def execute(args, plan, journal):
    if args.simulate:
        adapter = VirtualAddressAdapter(plan)
        return await AddressJob(plan, adapter, journal).run(plan.digest)
    if args.approve_plan != plan.digest:
        raise ValueError('A real run needs the concrete approval of this plan.')
    from xknx import XKNX
    from xknx.io import ConnectionConfig, ConnectionType
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=plan.gateway,
                              route_back=True, auto_reconnect=False)
    with exclusive_bus():
        async with XKNX(connection_config=config) as xknx:
            store = ProjectStore.open(args.project)
            config_path, draft_path = store.folder / 'configuration-draft.json', store.folder / 'draft.json'
            recover_local_files(store, config_path, draft_path)
            context = ProjectContext(ProjectModel(store.data), store)
            links = DraftStore(context.model, draft_path)
            configuration = ConfigurationDraft(lambda: context.model, store.product_directories(), config_path,
                effective_model=lambda: links.model, profiles_directory=store.device_profiles_folder)
            context.on_change(lambda model: (links.rebase(model), configuration.rebase()))
            bus = SimpleNamespace(individual_address=str(xknx.current_address),
                gateway_endpoint={'host': plan.gateway, 'port': 3671, 'transport': 'TUNNELING'},
                address_adapter=lambda wanted: XknxAddressAdapter(xknx, wanted))
            coordinator = AddressCommissioning(context, configuration, links, draft_path, lambda: bus)
            preview = coordinator.prepare(plan.device_id, plan.target_address, 'real')
            review = coordinator.consume(plan.device_id, preview['review_token'], args.approve_plan, True)
            report = await coordinator.run(review)
            journal(report)
            return report


def coupler_plan_from_args(args, project):
    """Plan of an identity device from project data; a rollback plan from the job report of the project folder."""
    if args.rollback_of:
        folder = args.project.parent / 'address-jobs' / args.rollback_of
        if len(args.rollback_of) != 32 or not (folder / 'report.json').is_file():
            raise ValueError('The job to roll back is not in the project folder.')
        return rollback_plan(project, args.device_id, json.loads((folder / 'report.json').read_text()))
    if not args.target:
        raise ValueError('The target (--target) is missing.')
    row, inputs = project['devices'][args.device_id], simulated_inputs(project['devices'][args.device_id])
    return coupler_plan(
        project,
        args.device_id,
        args.target,
        gateway=args.gateway or '127.0.0.1',
        tunnel_address=args.local_address or inputs['tunnel_address'],
        local_identity=inputs['local_identity'],
        description=inputs['description'],
        router_state=inputs['router_state'],
        tunnel_strategy=args.tunnel_strategy,
        path=choose_path(args.path, str(row['knx_serial_number']).lower(), inputs),
    )


async def simulate_coupler(plan, journal, project):
    if plan.gateway_self:
        groups = sorted(project.get('group_addresses', {})) or ('0/0/1',)
        return await GatewaySelfJob(plan, VirtualGatewayAdapter(plan, project_groups=groups), journal).run(plan.digest)
    return await CouplerAddressJob(plan, VirtualAddressAdapter(plan), journal).run(plan.digest)


def run_coupler(args, project):
    plan = coupler_plan_from_args(args, project)
    if args.execute or (args.rollback_of and args.simulate):
        raise ValueError(
            'A real coupler job and its rollback run only through the web service. It reads the router state '
            'and the gateway description under the bus lock; this CLI shows only a preview and a simulation.'
        )
    if not args.simulate:
        print(json.dumps({**plan.preview(), 'readings': 'project data, no bus reading'}, indent=2))
        return 0
    if (missing := missing_acceptance(plan, args.accept)):
        raise ValueError('The explicit acceptance (--accept) is missing: ' + ', '.join(missing) + '.')
    if args.output is None:
        raise ValueError('A new output folder for the durable job journal is required.')
    print(json.dumps(asyncio.run(simulate_coupler(plan, Journal(args.output), project)), indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--device-id', required=True)
    parser.add_argument('--target', help='Target individual address (not needed with --rollback-of)')
    parser.add_argument('--gateway', help='Gateway IP; required for a device with application')
    parser.add_argument(
        '--local-address', help='Expected assigned KNX tunnel address; required for a device with application'
    )
    parser.add_argument('--tunnel-strategy', choices=STRATEGIES, default='keep',
                        help='Coupler: keep the tunnel addresses or move them onto the target line')
    parser.add_argument(
        '--path', choices=('auto', *PATHS), default='auto', help='Coupler: serial number or device management'
    )
    parser.add_argument('--accept', action='append', default=[], choices=ACCEPTANCE, metavar='NAME',
                        help='Coupler: explicit acceptance of ' + ', '.join(ACCEPTANCE) + ' (repeatable)')
    parser.add_argument(
        '--rollback-of', metavar='JOB_ID', help='Coupler: preview the rollback of this job of the project'
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--simulate', action='store_true')
    mode.add_argument('--execute', action='store_true')
    parser.add_argument('--approve-plan', help='Digest of the concretely authorized preview')
    parser.add_argument('--output', type=Path, help='New job directory; never reuse an old one')
    args = parser.parse_args()
    try:
        project = read_project(args.project)
        if is_identity_only(project['devices'][args.device_id]):
            return run_coupler(args, project)
        if not (args.target and args.gateway and args.local_address):
            parser.error('--target, --gateway and --local-address are required for a device with application')
        plan = project_plan(project, args.device_id, args.target, args.gateway, args.local_address)
        if not args.simulate and not args.execute:
            print(json.dumps(plan.preview(), indent=2))
            return 0
        if args.execute and args.approve_plan != plan.digest:
            raise ValueError('The approval must match the plan that was checked before exactly.')
        if args.output is None:
            raise ValueError('A new output folder for the durable job journal is required.')
        report = asyncio.run(execute(args, plan, Journal(args.output)))
        print(json.dumps(report, indent=2))
        return 0
    except (ValueError, KeyError, OSError, TimeoutError, XKNXException) as error:
        print(f'Address job aborted: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
