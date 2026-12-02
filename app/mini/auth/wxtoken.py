import asyncio
import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable

import httpx
from redis.asyncio import Redis

TOKEN_KEY = "mini:wechat:access-token"
LOCK_KEY = "mini:wechat:access-token:refresh-lock"
_RELEASE_LOCK = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


async def refresh_wechat_token(app_id: str, app_secret: str) -> tuple[str, int]:
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(
            "https://api.weixin.qq.com/cgi-bin/token",
            params={"grant_type": "client_credential", "appid": app_id, "secret": app_secret},
        )
        response.raise_for_status()
        data = response.json()
    if "access_token" not in data or "expires_in" not in data:
        raise RuntimeError("WeChat token response was invalid")
    return str(data["access_token"]), int(data["expires_in"])


async def get_access_token(
    redis: Redis,
    refresh: Callable[[], Awaitable[tuple[str, int]]] | None = None,
    *,
    app_id: str | None = None,
    app_secret: str | None = None,
    now: Callable[[], float] = time.time,
    wait_timeout: float = 15,
) -> str:
    """Return a shared token, refreshing under a Redis lease at the five-minute margin."""
    async def load_valid() -> str | None:
        raw = await redis.get(TOKEN_KEY)
        if not raw:
            return None
        try:
            entry = json.loads(raw)
            if entry["expires_at"] - now() > 300 and isinstance(entry["access_token"], str):
                return entry["access_token"]
        except (ValueError, TypeError, KeyError):
            return None
        return None

    cached = await load_valid()
    if cached:
        return cached

    refresh_fn = refresh
    if refresh_fn is None:
        app_id = app_id or os.getenv("WECHAT_APP_ID")
        app_secret = app_secret or os.getenv("WECHAT_APP_SECRET")
        if not app_id or not app_secret:
            raise RuntimeError("WECHAT_APP_ID and WECHAT_APP_SECRET must be configured")
        refresh_fn = lambda: refresh_wechat_token(app_id, app_secret)

    deadline = now() + wait_timeout
    owner = uuid.uuid4().hex
    while True:
        if await redis.set(LOCK_KEY, owner, nx=True, px=20_000):
            try:
                cached = await load_valid()
                if cached:
                    return cached
                token, expires_in = await refresh_fn()
                if expires_in <= 0:
                    raise RuntimeError("WeChat returned a non-positive token lifetime")
                # Redis TTL ends five minutes before the upstream expiry.
                cache_ttl = max(1, expires_in - 300)
                await redis.set(
                    TOKEN_KEY,
                    json.dumps({"access_token": token, "expires_at": now() + expires_in}),
                    ex=cache_ttl,
                )
                return token
            finally:
                await redis.eval(_RELEASE_LOCK, 1, LOCK_KEY, owner)
        cached = await load_valid()
        if cached:
            return cached
        if now() >= deadline:
            raise TimeoutError("Timed out waiting for the WeChat token refresh lock")
        await asyncio.sleep(0.025)
