# Use KNXplain

[Documentation home](../README.md)

## First project workflow

Try the [offline tutorial](tutorials/first-virtual-review.md) to review a
prepared change in a demo project. You can do it without a KNX gateway.

To work on your own installation, [set up your first project](projects/set-up-project.md).
Once you can see your rooms and devices, prepare a change and check it in
**Jobs**. Real programming requires your explicit approval of the reviewed job.

## Start and configure KNXplain

Start the app with `./knxplain.sh` and open <http://127.0.0.1:5697>. Port, host and
the other server settings are optional. Copy `knxplain.example.toml` to `knxplain.toml`, or set
`KNXPLAIN_*` environment variables. See [Configuration](../../README.md#configuration) for the
settings and the [launcher configuration](../developer/web/contracts.md#project-launcher-configuration-and-import)
for all variables.

## What do you want to do?

| Task | Where to start |
| --- | --- |
| Open, create or copy a project | [Manage projects](projects/README.md) |
| Move a device or organize rooms and trades | [Organize a project](projects/organize-project.md) |
| Add a manufacturer file or manual | [Add product data](products/README.md) |
| Change a device setting | [Prepare a parameter change](configuration/guide.md) |
| Connect a switch to an actuator or reuse a room layout | [Plan functions and links](configuration/link-functions.md) |
| Try a change, program devices or check an interrupted job | [Review and run jobs](programming/review-and-run.md) |
| Give a device a new individual address | [Assign an individual address](commissioning/serial-address.md) |

## Understand what you see

- [Manufacturer defaults, device readings and drafts](configuration/device-profile.md)
- [KNX communication flags](configuration/communication-flags.md)
- [What happens during a job](programming/job-lifecycle.md)
