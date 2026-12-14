from __future__ import annotations

import time

from fastapi import HTTPException

_redis = None


async def get_redis():
    global _redis
    from backend.core.config import get_settings

    url = (get_settings().redis_url or "").strip()
    if not url:
        return None
    if _redis is None:
        import redis.asyncio as redis

        _redis = redis.from_url(url, decode_responses=True)
    return _redis


async def redis_rate_limit(key: str, limit: int) -> None:
    client = await get_redis()
    if client is None:
        raise RuntimeError("redis unavailable")
    limit = max(10, int(limit))
    bucket = f"rl:{key}:{int(time.time() // 60)}"
    count = await client.incr(bucket)
    if count == 1:
        await client.expire(bucket, 70)
    if count > limit:
        raise HTTPException(status_code=429, detail="请求过于频繁")
