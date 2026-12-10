from __future__ import annotations

from redis.asyncio import Redis

from app.config import get_settings

_redis: Redis | None = None


def get_redis() -> Redis:
    global _redis
    if _redis is None:
        _redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
    _redis = None


async def hit(redis: Redis, bucket: str, limit: int, window_seconds: int) -> bool:
    """Count one attempt in a fixed window. Returns False once over the limit.

    INCR and EXPIRE run in one transaction so a crash between them cannot
    leave a counter that never expires and locks a visitor out for good.
    """
    key = f"rl:{bucket}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, window_seconds, nx=True)
        count, _ = await pipe.execute()
    return int(count) <= limit
