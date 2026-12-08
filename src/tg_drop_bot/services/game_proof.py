"""Small, self-hosted ALTCHA v2 work proof for test giveaway sessions.

This raises per-entry computation; it does not establish a human identity.
Only a server-stored challenge may be passed to ``verify``. No client timing
claim is used for admission, game difficulty, ranking or participant chances.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import secrets
import time

import altcha
from aiohttp import web
from redis.asyncio import Redis

from tg_drop_bot import __build__
from tg_drop_bot.config import Settings
from tg_drop_bot.services.hashwx_proof import (
    ALG_HASHWX,
    MAX_COUNTER,
    HashWXDeriver,
    HashwxUnavailable,
    metadata,
)

MEMORY_KIB, COST, KEY_BYTES = 16_384, 1, 32


def _json(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _binding(owner: str, gid: int, sid: str) -> dict:
    if (
        not isinstance(owner, str) or not 1 <= len(owner) <= 128
        or not isinstance(sid, str) or not 1 <= len(sid) <= 128
        or type(gid) is not int or not 0 < gid < 2**31
    ):
        raise ValueError("invalid work-proof binding")
    return {"owner": owner, "gid": gid, "sid": sid, "v": __build__, "purpose": "game-proof"}


def _no_derivation(*_args) -> bytes:
    # Even malformed submissions must never trigger expensive verification work.
    raise ValueError("work proof requires the signed-key verification path")


class GameProof:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.algorithm = settings.local_game_proof_algorithm
        self.slots = asyncio.Semaphore(1)
        self.challenge_secret = hmac.digest(
            settings.app_secret_key.encode(), b"local-game-proof/challenge/v1", "sha256",
        ).hex()
        self.key_secret = hmac.digest(
            settings.app_secret_key.encode(), b"local-game-proof/derived-key/v1", "sha256",
        ).hex()

    def binding(self, owner: str, gid: int, sid: str) -> dict:
        value = _binding(owner, gid, sid)
        if self.algorithm == "hashwx":
            value.update(metadata())
        return value

    async def issue(self, owner: str, gid: int, sid: str, expires: float) -> dict:
        binding = self.binding(owner, gid, sid)
        if (
            type(expires) not in (int, float) or not 0 < expires < 2**53
            or not math.isfinite(expires)
        ):
            raise ValueError("invalid work-proof expiration")
        now = time.time()
        expiry = min(math.floor(expires), math.floor(now + 120))
        if expiry <= now:
            raise ValueError("work-proof session expired")
        key = f"gameproof:issued:{sid}"

        def cached(raw: str) -> dict:
            record = json.loads(raw)
            challenge = record["challenge"]
            data = challenge["parameters"]["data"]
            if (
                not isinstance(data, dict) or data != binding
                or any(type(data.get(k)) is not type(v) for k, v in binding.items())
            ):
                raise ValueError("work-proof session replaced")
            if challenge["parameters"]["expiresAt"] > expiry:
                raise ValueError("work-proof expiration changed")
            if challenge["parameters"]["expiresAt"] <= time.time():
                raise ValueError("work-proof session expired")
            return challenge

        saved = await self.redis.get(key)
        if saved:
            return cached(saved)
        await asyncio.wait_for(self.slots.acquire(), timeout=2)
        # A previous issuer may have completed while this request was queued.
        try:
            saved = await self.redis.get(key)
            existing = cached(saved) if saved else None
        except BaseException:
            self.slots.release()
            raise
        if existing is not None:
            self.slots.release()
            return existing

        def generate() -> dict:
            if self.algorithm == "hashwx":
                counter = secrets.randbelow(MAX_COUNTER + 1)
                try:
                    with HashWXDeriver() as deriver:
                        challenge = altcha.create_challenge(
                            ALG_HASHWX, COST, derive_key=deriver.derive,
                            counter=counter, key_length=KEY_BYTES, expires_at=expiry, data=binding,
                            hmac_secret=self.challenge_secret, hmac_key_secret=self.key_secret,
                        ).to_dict()
                except HashwxUnavailable as error:
                    raise web.HTTPServiceUnavailable(
                        text="Фоновая проверка временно недоступна. Повторяем запрос.",
                    ) from error
            else:
                counter = secrets.randbelow(33)
                challenge = altcha.create_challenge(
                    "ARGON2ID", COST, memory_cost=MEMORY_KIB, parallelism=1,
                    counter=counter, key_length=KEY_BYTES, expires_at=expiry, data=binding,
                    hmac_secret=self.challenge_secret, hmac_key_secret=self.key_secret,
                ).to_dict()
            return {"challenge": challenge, "counter": counter}

        # A cancelled HTTP request cannot stop its already running CPU thread.
        # Hold the only generation slot until that thread actually finishes.
        construction = asyncio.create_task(asyncio.to_thread(generate))

        def completed(task: asyncio.Task[dict]) -> None:
            self.slots.release()
            if not task.cancelled():
                task.exception()

        construction.add_done_callback(completed)
        record = await asyncio.shield(construction)
        ttl = math.ceil(expiry - time.time())
        if ttl <= 0:
            raise ValueError("work-proof session expired")
        # Racing issuers may compute different candidates, but only one is stored.
        if await self.redis.set(key, _json(record), nx=True, ex=ttl):
            return record["challenge"]
        saved = await self.redis.get(key)
        if not saved:
            raise ValueError("work-proof session expired")
        return cached(saved)

    async def verify(
        self, challenge: dict, solution: dict, owner: str, gid: int, sid: str, now: float,
    ) -> None:
        binding = self.binding(owner, gid, sid)
        if not isinstance(challenge, dict) or set(challenge) != {"parameters", "signature"}:
            raise ValueError("invalid work proof")
        parameters = challenge.get("parameters")
        if not isinstance(parameters, dict) or parameters.get("data") != binding:
            raise ValueError("wrong work-proof binding")
        # Equality alone would treat True and 1 as the same giveaway identifier.
        data = parameters["data"]
        if any(type(data.get(k)) is not type(v) for k, v in binding.items()):
            raise ValueError("invalid work-proof metadata")
        expiry = parameters.get("expiresAt")
        if type(expiry) is not int or expiry <= now:
            raise ValueError("work proof expired")
        raw = await self.redis.get(f"gameproof:issued:{sid}")
        if not raw:
            raise ValueError("work-proof session expired")
        issued = json.loads(raw)
        if _json(challenge) != _json(issued["challenge"]):
            raise ValueError("work-proof challenge changed")
        if (
            not isinstance(solution, dict)
            or set(solution) - {"counter", "derivedKey", "time"}
            or type(solution.get("counter")) is not int
            or solution["counter"] != issued["counter"]
            or not isinstance(solution.get("derivedKey"), str)
            or len(solution["derivedKey"]) != KEY_BYTES * 2
        ):
            raise ValueError("invalid work-proof solution")
        reported_time = solution.get("time")
        if reported_time is not None and (
            type(reported_time) not in (int, float)
            or not 0 <= reported_time < 2**53 or not math.isfinite(reported_time)
        ):
            raise ValueError("invalid work-proof timing field")
        # Official parser/cryptography; the provided callback fails closed if
        # this ever falls back from the cheap HMAC path to a memory-hard KDF.
        try:
            payload = altcha.Payload.from_dict({"challenge": challenge, "solution": solution})
            result = altcha.verify_solution(
                payload, self.challenge_secret, _no_derivation, hmac_key_secret=self.key_secret,
            )
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError("invalid work-proof solution") from error
        if not result.verified:
            raise ValueError("invalid work-proof solution")
        # Retry after a lost response/crash is safe for the identical proof.
        # Different session/account/raffle metadata was rejected before this SET.
        digest = hashlib.sha256((_json(challenge) + solution["derivedKey"]).encode()).hexdigest()
        spent = f"gameproof:spent:{sid}:{parameters['nonce']}"
        ttl = max(1, math.ceil(expiry - time.time()))
        if await self.redis.set(spent, digest, nx=True, ex=ttl):
            return
        if await self.redis.get(spent) != digest:
            raise ValueError("work proof already consumed")
