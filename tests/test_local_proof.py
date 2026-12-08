"""Functional proof lifecycle, without Telegram or real raffle registrations."""

import base64
import json
import time
from contextlib import asynccontextmanager
from typing import cast
from unittest.mock import AsyncMock

import altcha
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from redis.asyncio import Redis
from test_free_game import TransientRedis
from test_frog import TOKEN, signed

from tg_drop_bot import __version__
from tg_drop_bot.config import Settings
from tg_drop_bot.services import local_replay


class ProofStore(TransientRedis):
    async def set(self, k, v, **kw):
        if kw.get("nx") and await self.get(k) is not None:
            return False
        await super().set(k, v, **kw)
        return True


@asynccontextmanager
async def session(monkeypatch, *, free=False, algorithm="argon2id"):
    clock = [time.time()]
    monkeypatch.setattr(local_replay.time, "time", lambda: clock[0])
    monkeypatch.setattr(local_replay.GameAdmission, "acquire", AsyncMock())
    monkeypatch.setattr(local_replay.GameAdmission, "observe", AsyncMock(return_value={}))
    store = ProofStore()
    callback = AsyncMock(return_value={"registration": "registered"})
    settings = Settings(BOT_TOKEN=TOKEN, APP_SECRET_KEY="local-proof-functional-secret",
                        FREE_GAME_PATH="/test/play", FROG_GAME_PATH="/test/game",
                        LOCAL_GAME_EXPERIMENT_ENABLED=True, LOCAL_GAME_PROOF_ENABLED=True,
                        LOCAL_GAME_PROOF_ALGORITHM=algorithm)
    app = web.Application()
    local_replay.register_local_replay(
        app, settings, cast(Redis, store), "/test/game",
        AsyncMock(return_value={"rows": 2, "lanes": [], "y": 0, "difficulty": "easy"}),
        callback, free=free,
    )
    async with TestClient(TestServer(app)) as client:
        async def post(action, **data):
            return await client.post("/test/game/replay/" + action, json={
                "initData": signed(123, int(clock[0])), "clientVersion": __version__, **data,
            })

        initial = await (await post("start", game="frog", difficulty="easy",
                                   giveaway=0 if free else 42)).json()
        yield post, initial, clock, store, callback


def actions(initial, values):
    codes = initial["wire"]["codes"]
    return {"nonce": initial["wire"]["nonce"], "frame": base64.b64encode(json.dumps(
        [[t, codes[0]] for t in values],
    ).encode()).decode()}


def solve(initial):
    answer = altcha.solve_challenge(altcha.Challenge.from_dict(initial["proof"]), timeout=3)
    assert answer is not None
    return answer.to_dict()


@pytest.mark.parametrize("deferred", [False, True])
async def test_game_confirmation_accepts_immediate_or_late_work(monkeypatch, deferred):
    async with session(monkeypatch) as (post, initial, clock, _, callback):
        answer = solve(initial)
        clock[0] += 0.4
        finish = dict(ticket=initial["ticket"], seq=0, until=10, **actions(initial, [1]))
        if not deferred:
            finish["proof"] = answer
        result = await (await post("finish", **finish)).json()
        if deferred:
            assert result["status"] == "proof-pending" and not result["verified"]
            assert "receipt" not in result and callback.await_count == 0
            assert await (await post("finish", **finish)).json() == result
            # The sealed win survives a slower background worker. The existing
            # five-second input/backdating window must not be re-applied here.
            # The worker allows up to 85 seconds. Its pending confirmation
            # must not disappear at the active-game idle TTL of 60 seconds.
            clock[0] += 65
            prove = dict(ticket=initial["ticket"], seq=result["seq"], until=10,
                         nonce=result["wire"]["nonce"], proof=answer)
            result = await (await post("prove", **prove)).json()
            assert await (await post("prove", **prove)).json() == result
        else:
            assert await (await post("finish", **finish)).json() == result
        assert result["verified"] and result["registration"] == "registered"
        assert "receipt" in result and callback.await_count == 1


async def test_verified_finish_retries_after_temporary_registration_failure(monkeypatch):
    async with session(monkeypatch) as (post, initial, clock, _, callback):
        callback.side_effect = [
            web.HTTPServiceUnavailable(text="Временно недоступна регистрация."),
            {"registration": "registered"},
        ]
        verified = []
        original = local_replay.ReplayVerifier.verify

        async def counted(self, record, until):
            verified.append(until)
            return await original(self, record, until)

        monkeypatch.setattr(local_replay.ReplayVerifier, "verify", counted)
        answer = solve(initial)
        clock[0] += 0.4
        packet = dict(ticket=initial["ticket"], seq=0, until=10,
                      proof=answer, **actions(initial, [1]))
        first = await post("finish", **packet)
        assert first.status == 503
        clock[0] += 6
        # A temporary database/callback failure must not make an already
        # calculated terminal result hit the five-second input time window.
        response = await post("finish", **packet)
        assert response.status == 200
        result = await response.json()
        assert result["verified"] and result["registration"] == "registered"
        assert "receipt" in result
        assert callback.await_count == 2 and verified == [10]
        retry = await post("finish", **packet)
        assert await retry.json() == result
        assert callback.await_count == 2 and verified == [10]


async def test_work_is_acknowledged_on_normal_checkpoint(monkeypatch):
    async with session(monkeypatch) as (post, initial, clock, _, callback):
        answer = solve(initial)
        clock[0] += 2
        checkpoint = await (await post("checkpoint", ticket=initial["ticket"], seq=0,
                                     until=60, proof=answer, **actions(initial, []))).json()
        assert checkpoint["proofAccepted"] and callback.await_count == 0
        clock[0] += 0.4
        result = await (await post("finish", ticket=initial["ticket"], seq=1,
                                 until=70, **actions(checkpoint, [61]))).json()
        assert result["verified"] and callback.await_count == 1


async def test_sealed_finish_retries_after_temporary_replay_worker_failure(monkeypatch):
    async with session(monkeypatch) as (post, initial, clock, _, callback):
        attempts = []
        original = local_replay.ReplayVerifier.verify

        async def temporarily_busy(self, record, until):
            attempts.append(until)
            if len(attempts) == 1:
                raise web.HTTPServiceUnavailable(text="Проверка временно занята.")
            return await original(self, record, until)

        monkeypatch.setattr(local_replay.ReplayVerifier, "verify", temporarily_busy)
        answer = solve(initial)
        clock[0] += 0.4
        packet = dict(ticket=initial["ticket"], seq=0, until=10,
                      proof=answer, **actions(initial, [1]))
        first = await post("finish", **packet)
        assert first.status == 503 and callback.await_count == 0
        clock[0] += 6
        response = await post("finish", **packet)
        assert response.status == 200
        result = await response.json()
        assert result["verified"] and result["registration"] == "registered"
        assert attempts == [10, 10] and callback.await_count == 1
        retry = await post("finish", **packet)
        assert await retry.json() == result
        assert attempts == [10, 10] and callback.await_count == 1


@pytest.mark.parametrize("algorithm", ["argon2id", "hashwx"])
async def test_free_game_needs_no_work_challenge(monkeypatch, algorithm):
    def unused_native_backend():
        pytest.fail("Free games must not load a work-proof native backend")

    monkeypatch.setattr(
        "tg_drop_bot.services.hashwx_proof._load_library", unused_native_backend,
    )
    async with session(monkeypatch, free=True, algorithm=algorithm) as values:
        post, initial, clock, store, callback = values
        assert "proof" not in initial
        clock[0] += 0.4
        result = await (await post("finish", ticket=initial["ticket"], seq=0,
                                 until=10, **actions(initial, [1]))).json()
        assert result["verified"] and callback.await_count == 1
        assert not any(key.startswith("gameproof:") for key in store.data)
