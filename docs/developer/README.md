# Develop KNXplain

[Documentation home](../README.md) · [Project working rules](../../AGENTS.md)

KNXplain is a Python application with a FastAPI backend and a browser
interface in plain JavaScript. The same programming service handles browser
and CLI requests. The local device models exercise programming flows through
the same plan and transport interfaces used by the real adapters.

## Get started

1. [Set up a development checkout](development.md#set-up-a-checkout).
2. [Run the app with a demo project](development.md#run-the-app-locally).
3. [Find the owning package and test suite](source-structure.md).
4. [Run the checks for your change](development.md#verify-a-change).

## Implement a change

| If you are changing… | Start here |
| --- | --- |
| A browser view or an HTTP endpoint | [Web interface development](web/README.md) and [API contract](web/contracts.md) |
| Project data, device IDs or group-address allocation | [Project format](projects/project-format.md), [schema](projects/project-format.schema.json), [example project](projects/project-example/project.json) |
| Product parsing or a device reader | [Product data reference](products/README.md), [devices and identity](devices/README.md), [mask-driven reading](source-structure.md#mask-driven-device-reading) |
| A parameter, draft, or offline image | [Configuration reference](configuration/planning.md), [communication tables](configuration/communication-tables.md), [project options in images](configuration/project-image-policy.md) |
| Download commands or bus transport | [Download compiler and transport contracts](downloads/README.md), [transport package](transport/README.md) |
| Programming, recovery or a new execution adapter | [Programming service](programming/service.md), [hardware release gate](programming/hardware-release-gate.md), [supported masks](status.md) |
| Device address assignment | [Commissioning protocol and transactions](commissioning/serial-address.md) |

Use the [CLI and script reference](../../scripts/README.md) for executable tools.
The [specifications index](../specs/README.md) leads to decision records, source audits and
research reports. Use the [user guides](../user/README.md) to
check the expected behavior at the interface.
