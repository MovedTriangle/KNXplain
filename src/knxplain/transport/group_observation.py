"""Passive group telegram observation for forwarding checks (K18). Receives only; no send path."""
import asyncio
from collections import Counter
from datetime import datetime

from knxplain.i18n import t

# The verdict values are data: the coupler job compares them and the journal stores them. They are not shown as text.
INCONCLUSIVE = 'nicht aussagekräftig'  # i18n-ok: verdict value that code compares and stores


async def _collect(events, duration_s: float, on_event) -> None:
    """Feed events to `on_event` until the time is up or the stream ends. A pending read is cancelled at the end."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + duration_s
    iterator = events.__aiter__()
    pending = None
    try:
        while (remaining := deadline - loop.time()) > 0:
            pending = pending or asyncio.ensure_future(iterator.__anext__())
            done, _ = await asyncio.wait({pending}, timeout=remaining)
            if not done:
                break
            finished, pending = pending, None
            try:
                on_event(finished.result())
            except StopAsyncIteration:
                break
    finally:
        if pending is not None:
            pending.cancel()


async def observe_groups(events, *, duration_s: float, project_groups) -> dict:
    """Count group addresses and senders seen on the tunnel for `duration_s` seconds. Never sends."""
    if duration_s <= 0:
        raise ValueError(t("The observation time must be greater than 0."))
    groups, sources = Counter(), set()

    def record(event):
        groups[event.destination] += 1
        sources.add(event.source)

    started = datetime.now().astimezone()
    await _collect(events, duration_s, record)
    project = set(project_groups)
    return {'transport': 'tunnel', 'group_addresses': dict(sorted(groups.items())),
            'project_groups': sorted(project), 'project_groups_seen': sorted(project & groups.keys()),
            'sources_on_line': sorted(sources), 'duration_s': duration_s,
            'started': started, 'finished': datetime.now().astimezone()}


def _inconclusive(reason: str, missing=()) -> dict:
    return {'forwarding_regression': False, 'missing_project_groups': list(missing),
            'verdict': INCONCLUSIVE, 'reason': reason}


def compare_observations(before: dict, after: dict) -> dict:
    """Missing project groups after the change mean a regression. Not comparable or empty baseline: no verdict."""
    if before['duration_s'] != after['duration_s']:
        return _inconclusive(t("The observation time before and after is different (time not comparable)."))
    if before['project_groups'] != after['project_groups']:
        return _inconclusive(t("The project group addresses before and after are different."))
    if not before['project_groups_seen']:
        return _inconclusive(t("The baseline holds no project group telegrams; a comparison proves nothing."))
    missing = sorted(set(before['project_groups_seen']) - set(after['project_groups_seen']))
    counts = before['group_addresses']
    if missing and all(counts.get(group, 0) < 2 for group in missing):
        # One sighting may be a single event (A2: a status telegram); its absence later proves no regression.
        if len(after['project_groups_seen']) < len(before['project_groups_seen']):
            return _inconclusive(
                t("After the change, only group addresses are missing that the baseline saw once."), missing
            )
        # Unloaded filter table: no per-group blocking expected; at least as broad traffic shows forwarding (A2).
        return {
            'forwarding_regression': False,
            'missing_project_groups': missing,
            'verdict': 'unverändert',  # i18n-ok: verdict value that code compares and stores
            'reason': t(
                "Only group addresses seen once are missing; after the change at least as many project group "
                "addresses arrived as in the baseline."
            ),
        }
    missing = [group for group in missing if counts.get(group, 0) >= 2]
    return {
        'forwarding_regression': bool(missing),
        'missing_project_groups': missing,
        'verdict': 'Weiterleitung verschlechtert' if missing else 'unverändert',  # i18n-ok: stored verdicts
        'reason': (
            t("{count} project group addresses no longer observed after the change.", count=len(missing))
            if missing
            else t("All project group addresses observed in the baseline were seen again.")
        ),
    }
