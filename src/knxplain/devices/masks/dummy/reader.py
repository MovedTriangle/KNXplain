"""Dummy mask has no remotely readable management schema."""


async def read_info(access, profile):
    return {'status': 'not_applicable', 'reason': 'dummy mask; no device management resources'}
