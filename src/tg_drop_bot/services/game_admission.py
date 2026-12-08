"""Bounded, atomic admission for the isolated local-game experiment.

No IP addresses, device fingerprints, bans or gameplay delays. The budget is
spent only when a new game is admitted, never by its input/checkpoint traffic.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import cast

from aiohttp import web
from redis.asyncio import Redis

ADMIT = """
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local limits = {{8, 4}, {2, 1/3}}
if #KEYS == 3 then limits[3] = {4, 2} end
local remaining = {}
local retry = 0
for i, key in ipairs(KEYS) do
  local saved = redis.call('HMGET', key, 'tokens', 'at')
  local cap, rate = limits[i][1], limits[i][2]
  local tokens = math.min(cap, (tonumber(saved[1]) or cap)
    + math.max(0, now - (tonumber(saved[2]) or now)) * rate)
  remaining[i] = tokens
  if tokens < 1 then retry = math.max(retry, (1 - tokens) / rate) end
end
if retry > 0 then return math.max(1, math.ceil(retry)) end
for i, key in ipairs(KEYS) do
  redis.call('HSET', key, 'tokens', remaining[i] - 1, 'at', now)
  redis.call('EXPIRE', key, 30)
end
return 0
"""

OBSERVE = """
redis.call('ZADD', KEYS[1], 'NX', ARGV[1], ARGV[2])
redis.call('ZREMRANGEBYRANK', KEYS[1], 0, -513)
redis.call('EXPIRE', KEYS[1], 600)
if ARGV[3] == '1' then
  redis.call('ZADD', KEYS[2], 'NX', ARGV[1], ARGV[2])
  redis.call('ZREMRANGEBYRANK', KEYS[2], 0, -513)
  redis.call('EXPIRE', KEYS[2], 600)
end
return {redis.call('ZCARD', KEYS[1]), redis.call('ZCARD', KEYS[2])}
"""


class GameAdmission:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def acquire(self, owner: str, scope: str) -> None:
        keys = ["localguard:starts", f"localguard:owner:{owner}"]
        # Reserve half the global ingress for giveaway games, so /game cannot
        # consume the entire start budget. Free play has no victory/count cap.
        if scope == "free":
            keys.append("localguard:free")
        retry = int(await cast(Awaitable[int], self.redis.eval(ADMIT, len(keys), *keys)))
        if retry:
            raise web.HTTPTooManyRequests(
                text="Много одновременных запусков. Повторяем запрос автоматически.",
                headers={"Retry-After": str(retry)},
            )

    async def observe(
        self, owner: str, gid: int, kind: str, actions: list, now: float,
    ) -> dict:
        # A weak, forgeable signal is for aggregate observation, not rejection.
        redundant = 0
        if kind == "invaders":
            redundant = sum(a[1:] == b[1:] for a, b in zip(actions, actions[1:], strict=False))
        machine_like = len(actions) >= 12 and redundant >= len(actions) * 0.6
        key = f"localguard:cohort:{gid}:{int(now) // 60}"
        owners, regular = await cast(Awaitable[list[int]], self.redis.eval(
            OBSERVE, 2, key, key + ":regular", str(now), owner, str(int(machine_like)),
        ))
        return {"owners": int(owners), "regular": int(regular)}
