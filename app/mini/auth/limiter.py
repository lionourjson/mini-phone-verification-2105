from datetime import datetime, timezone

from redis.asyncio import Redis


class DailyLimitExceeded(Exception):
    pass


async def consume_daily_attempt(redis: Redis, openid: str, now: datetime | None = None) -> int:
    current = now or datetime.now(timezone.utc)
    key = f"mini:phone-verify:daily:{current:%Y-%m-%d}:{openid}"
    count = await redis.incr(key)
    if count == 1:
        seconds_left = int((current.replace(hour=23, minute=59, second=59, microsecond=999999) - current).total_seconds()) + 1
        await redis.expire(key, max(1, seconds_left))
    if count > 5:
        raise DailyLimitExceeded
    return count
