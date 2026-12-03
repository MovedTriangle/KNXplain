# Connect to the KNX gateway on the first bus action

## Status

Accepted and implemented.

## Context

Opening a project started the gateway connection. If the gateway was unreachable then, `_start_bus` logged the failure but subsequent actions did not retry until restart or a settings change. An established connection already used `auto_reconnect=True`. The user wanted fewer startup failure modes and a way to open a project without bus activity.

## Decision

Open projects without connecting. The first action that needs the bus calls `WebContext.ensure_bus()`. An `asyncio.Lock` serializes concurrent attempts. Keep the connection until the project closes or the configured gateway changes or is removed. If connecting fails, give the initiating action an actionable message naming the gateway, and let the next bus action retry.

Monitor, discovery, scan, device read, bulk refresh, serial-number read, real job checks and execution, address assignment, bus tests and switches can initiate the connection. Status queries, virtual checks and capability queries do no bus work. Offer real mode when a gateway is configured and bus access is permitted. Preserve the existing `connection_epoch` check across preview and execution, and honor `create_app(bus=False)`.

## Rationale

Connect-and-hold addresses the observed startup failure with few new states. An idle timeout would have to account for open monitors, previews and ongoing or unresolved jobs and searches. Connecting per action would break continuity between approval and execution and prevent persistent monitoring.

## Consequences

Existing synchronous consumers of `connected_bus()` can continue to use an established connection. Route entry points that perform bus actions establish it first. Settings explain the lazy connection. The project keeps the tunnel while open after the first successful action, with no idle timeout. Existing bus access and concurrency rules still apply.

## Verification

Cover startup and status without connecting, connection on the first action, retry after failure, simultaneous requests, a gateway settings change, blocked requests on a bus-disabled server and invalidation on a changed connection epoch.
