"""Review lifecycle of address jobs: mode checks, single-use previews and their consumption."""
import hashlib
import json
import time
import uuid

from knxplain.commissioning.coupler import missing_acceptance
from knxplain.i18n import t


def _unknown_mode() -> str:
    return t('Unknown execution type.')


def _job_open() -> str:
    return t('An address job is active or first needs a clarification of its state.')


def _too_many_previews() -> str:
    return t('Too many open previews. Let older previews expire.')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _local_address(plan):
    return plan.tunnel_address if plan.plan_kind == 'coupler' else plan.local_address


class ReviewMixin:
    def _check_mode(self, mode):
        if mode not in {'simulation', 'real'}:
            raise ValueError(_unknown_mode())
        if self.busy or self.jobs():
            raise ValueError(_job_open())

    def _real_bus(self):
        bus = self.connected_bus()
        if bus is None:
            raise ValueError(t('For a real job, the bus is not connected.'))
        endpoint = bus.gateway_endpoint
        if endpoint.get('transport') != 'TUNNELING' or endpoint.get('port') != 3671:
            raise ValueError(t('This address profile needs the checked UDP tunnel on port 3671.'))
        return bus

    def _open_review(self, plan, mode, bus, **extra):
        now = time.monotonic()
        self.reviews = {k: v for k, v in self.reviews.items() if v['expires'] > now}
        if len(self.reviews) >= 64:
            raise ValueError(_too_many_previews())
        token = uuid.uuid4().hex
        self.reviews[token] = {'plan': plan, 'basis': self.basis(plan), 'mode': mode, 'expires': now + 300, **extra,
                               'connection_epoch': getattr(bus, 'connection_epoch', None) if mode == 'real' else None}
        return token

    def consume(self, address, token, approval, confirmed, accept=()):
        review = self.reviews.pop(token, None)
        if review is None or review['expires'] < time.monotonic():
            raise ValueError(t('The preview has expired or was already used.'))
        plan = review['plan']
        if plan.device_id != address or approval != plan.digest or confirmed is not True:
            raise ValueError(t('The concrete confirmation does not match the preview.'))
        if self.basis(plan) != review['basis']:
            raise ValueError(t('Project, drafts or recordings have changed. Check again.'))
        if (missing := missing_acceptance(plan, accept) if plan.plan_kind == 'coupler' else []):
            raise ValueError(t('The explicit acceptance is missing: {missing}.', missing=', '.join(missing)))
        if review['mode'] == 'real':
            bus = self.connected_bus()
            if (bus is None or bus.individual_address != _local_address(plan)
                    or bus.gateway_endpoint != {'host': plan.gateway, 'port': 3671, 'transport': 'TUNNELING'}
                    or getattr(bus, 'connection_epoch', None) != review['connection_epoch']):
                raise ValueError(t('The tunnel connection has changed since the preview.'))
        return review
