<p align="center">
  <img src="docs/assets/images/banner.svg" alt="KNXplain: understand your KNX installation." width="100%">
</p>

<h3 align="center">The local web app for understanding, planning and programming a private KNX installation.</h3>

<p align="center">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-blue">
  <img alt="Runs local" src="https://img.shields.io/badge/runs-100%25%20local-green">
  <img alt="Default: virtual check" src="https://img.shields.io/badge/default-virtual%20check-orange">
  <img alt="KNXnet/IP" src="https://img.shields.io/badge/bus-KNXnet%2FIP-lightgrey">
</p>

KNXplain shows your KNX project as rooms, functions and devices instead of group-address tables and parameter trees.
Every change is a plain "before → after". The bus is touched only when you say so.

> [!TIP]
> Try a virtual review without a gateway in the [offline tutorial](docs/user/tutorials/first-virtual-review.md).

> [!WARNING]
> Changing or restarting a real device always requires your explicit approval.

## Quickstart

```bash
git clone https://github.com/MovedTriangle/KNXplain.git
cd KNXplain
python3 -m venv .venv
.venv/bin/pip install -e .
./knxplain.sh
```

Open <http://127.0.0.1:5697>
<br>Stop with `Ctrl+C`.

With the default settings, the app opens the project picker without a bus connection. When you open a
project, the default view is **Rooms**. The script refuses to start a second
server on a taken port.

## First project workflow

1. **Create and open a project** from the project picker. It opens in **Rooms**.
2. **Follow the guided initial setup** to establish the project, find and adopt devices,
   and build a first set of rooms and functions. [First project tutorial](docs/user/projects/set-up-project.md)
3. **Refine the project** in Building, Rooms, and the function views. Prepare the required changes as drafts.
   [Organize a project](docs/user/projects/organize-project.md) · [Prepare links and functions](docs/user/configuration/link-functions.md)
4. **Open Jobs** to check the selected devices and their before and after values. [Review jobs](docs/user/programming/review-and-run.md)
5. **Program** the devices after checking the real review and explicitly approving the run. [Program the selected devices](docs/user/programming/review-and-run.md#program-the-selected-devices)

For practice without a gateway, use the [offline tutorial](docs/user/tutorials/first-virtual-review.md).

## KNXplain at a glance

- **Room view**: building left, room right, with its functions, devices and open changes.
- **Function proposals**: derived from the links already in your devices. Adopting one changes nothing on the bus.
- **Jobs**: review and confirm prepared changes before programming. Each open change has a row with "before → after" details.
- **Group address planning**: automatic blocks per consumer, room templates, defaults per parameter.
- **Virtual check**: the default for every job. Six device profiles run through the full flow offline.
- **Safe programming**: one approval, devices one after another, stop at the first error, read-back and rollback.
- **Local and traceable**: backups, history and a journal per job. No cloud, no account.

<p align="center">
  <img src="docs/assets/images/jobs.png" alt="KNXplain job list: one parameter change shown as before and after, with the virtual review preselected" width="720">
</p>

## Why KNXplain?

| Question | Answer |
| --- | --- |
| **What** is it? | A web interface to understand, plan and program a KNX project |
| **Why** use it? | Address lists and parameter trees are hard to read. KNXplain shows rooms, functions and open changes |
| **Who** is it for? | Owners and installers who manage a private KNX installation |
| **How** does it change devices? | Virtual check first, then one explicit approval, then device by device |
| **Where** does it run? | On your machine. Your data stays in your project folder |
| **What do I need?** | Python 3.12+. A KNXnet/IP gateway only for real bus access |

| Classic tooling | KNXplain |
| --- | --- |
| Address lists and nested parameter trees | Room view with functions, devices and open changes |
| Changes are scattered across devices | One change = one row, even across many devices |
| Download and hope | Virtual check first, real write only after approval |
| Cloud or account required | Local only |

## How a job runs

Start in **Rooms** to find the device or function. Prepare the change as a draft,
then open **Jobs** for the final preview and confirmation. A successful real job
ends with read-back. [How programming jobs protect device state](docs/user/programming/job-lifecycle.md)

## Safety model

```mermaid
flowchart LR
    subgraph local["Local, always safe"]
        A["Edit project"] --> B["Backup and history"]
        B --> C["Virtual check"]
    end
    subgraph bus["Bus, only on demand"]
        D["Read devices"]
        E["Program devices"]
    end
    C -.->|"explicit approval"| E
    A -.->|"first bus action connects"| D
```

- Real device writes always need your explicit approval.
- Product descriptions and historical bus recordings are **not** a write release.
- Unknown masks and contradictory master data stay visible and trigger no further reads.
- Real jobs are proven on masks `0705` and `07B0`. [Open evidence](docs/developer/status.md) is listed openly.

## Configuration

Optional. Copy `knxplain.example.toml` to `knxplain.toml`. It is read at startup and stays out of Git.

| Setting | Default | Environment (wins over file) |
| --- | --- | --- |
| Port | `5697` | `KNXPLAIN_PORT` |
| Host | `127.0.0.1` | `KNXPLAIN_HOST` |
| Extra host names for network access | none | `KNXPLAIN_ALLOWED_HOSTS` (comma-separated) |
| Interface language | `en` (or `de`) | none |


<b>Project data on disk</b>

```text
projects/<project>/
├── product-data/      manufacturer files
├── device-profiles/   product + verified reading
└── device-readings/   raw recordings with origin
    └── history/
```

Devices carry permanent UUIDs. Individual addresses are changeable properties, never identifiers.


## Documentation

- [User documentation](docs/user/README.md) — Set up a project, prepare changes, and run jobs.
- [Developer documentation](docs/developer/README.md) — Find the source structure, API, formats, and tools.
- [Specifications](docs/specs/README.md) — Find decision records, KNX sources, audits, and research reports.

## Development

[Set up a development checkout, run the demo and verify a change](docs/developer/development.md).

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

KNXplain uses the [MIT License](LICENSE). The KNX specification documents under
`docs/specs/knx-specifications/sources/` and `src/knxplain/devices/data/datapoint_types.pdf`
are not part of this license. Their copyright stays with their owners.
