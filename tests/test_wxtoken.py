import asyncio

import fakeredis.aioredis
import pytest

from app.mini.auth.wxtoken import get_access_token


async def test_ten_concurrent_callers_trigger_one_wechat_refresh():
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    calls = 0

    async def refresh():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.04)
        return "fictional-access-token", 7200

    try:
        results = await asyncio.gather(*(get_access_token(redis, refresh) for _ in range(10)))
        assert calls == 1
        assert results == ["fictional-access-token"] * 10
    finally:
        await redis.aclose()


async def test_token_with_five_minutes_or_less_remaining_is_refreshed():
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    now = 1_800_000_000.0
    await redis.set("mini:wechat:access-token", '{"access_token":"old","expires_at":1800000300}', ex=1000)
    try:
        token = await get_access_token(redis, lambda: _new_token(), now=lambda: now)
        assert token == "new-token"
    finally:
        await redis.aclose()


async def _new_token():
    return "new-token", 7200
