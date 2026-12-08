"""Functional start retries on synthetic sessions, without Telegram or raffle data."""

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

REQUEST_ID = "normal-start-intent-001"


class StartStore(TransientRedis):
    async def set(self, k, v, **kw):
        if kw.get("nx") and await self.get(k) is not None:
            return False
        await super().set(k, v, **kw)
        return True


def ticket_claims(initial):
    body = initial["ticket"].split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def frame(initial, jumps):
    return {
        "nonce": initial["wire"]["nonce"],
        "frame": base64.b64encode(json.dumps(
            [[tick, initial["wire"]["codes"][0]] for tick in jumps],
        ).encode()).decode(),
    }


@asynccontextmanager
async def start_client(monkeypatch, *, proof=False):
    clock = [time.time()]
    monkeypatch.setattr(local_replay.time, "time", lambda: clock[0])
    admission = AsyncMock()
    monkeypatch.setattr(local_replay.GameAdmission, "acquire", admission)
    monkeypatch.setattr(local_replay.GameAdmission, "observe", AsyncMock(return_value={}))
    store = StartStore()

    async def generated(data, _user):
        return {"rows": 2, "lanes": [], "y": 0, "difficulty": data["difficulty"],
                "started": clock[0], "checked": clock[0]}

    generate = AsyncMock(side_effect=generated)
    finish = AsyncMock(return_value={"registration": "registered"})
    settings = Settings(BOT_TOKEN=TOKEN, APP_SECRET_KEY="normal-start-retry-functional-secret",
                        FREE_GAME_PATH="/test/play", FROG_GAME_PATH="/test/game",
                        LOCAL_GAME_EXPERIMENT_ENABLED=True, LOCAL_GAME_PROOF_ENABLED=proof)
    app = web.Application()
    for path, free in (("/test/game", False), ("/test/play", True)):
        local_replay.register_local_replay(
            app, settings, cast(Redis, store), path, generate, finish, free=free,
        )
    async with TestClient(TestServer(app)) as client:
        async def post(action, *, free=False, uid=123, **data):
            path = "/test/play" if free else "/test/game"
            return await client.post(path + "/replay/" + action, json={
                "initData": signed(uid, int(clock[0])), "clientVersion": __version__, **data,
            })

        async def start(**data):
            packet = dict(game="frog", difficulty="easy", giveaway=42, requestId=REQUEST_ID)
            packet.update(data)
            return await post("start", **packet)

        yield post, start, clock, store, generate, admission, finish


async def test_lost_start_response_reuses_party_and_work_before_normal_win(monkeypatch):
    async with start_client(monkeypatch, proof=True) as values:
        post, start, clock, store, generate, admission, finish = values
        first = await start()
        assert first.status == 200
        initial = await first.json()
        claims = ticket_claims(initial)
        original_time = clock[0]
        original = json.loads(await store.get("localrun:session:" + claims["sid"]))

        # A normal client did not receive the response and retries the same intent.
        clock[0] += 10
        response = await start()
        assert response.status == 200
        resumed = await response.json()
        for key in ("ticket", "config", "grants", "wire", "proof", "seq", "until"):
            assert resumed[key] == initial[key]
        assert resumed["seconds"] == pytest.approx(initial["seconds"] - 10, abs=0.1)
        assert generate.await_count == admission.await_count == 1
        record = json.loads(await store.get("localrun:session:" + claims["sid"]))
        assert record["expires"] == original["expires"]
        assert record["issued"] == clock[0] > original_time
        assert record["source"]["started"] == record["source"]["checked"] == clock[0]

        solution = altcha.solve_challenge(altcha.Challenge.from_dict(resumed["proof"]), timeout=3)
        assert solution is not None
        clock[0] += 0.4
        result = await post("finish", ticket=resumed["ticket"], seq=0, until=10,
                            proof=solution.to_dict(), **frame(resumed, [1]))
        assert result.status == 200
        completed = await result.json()
        assert completed["verified"] and completed["registration"] == "registered"
        assert finish.await_count == 1


async def test_start_retries_keep_original_absolute_deadline(monkeypatch):
    async with start_client(monkeypatch) as values:
        post, start, clock, store, generate, admission, _ = values
        initial = await (await start()).json()
        claims = ticket_claims(initial)
        key = "localrun:session:" + claims["sid"]
        expires = json.loads(await store.get(key))["expires"]
        for _ in range(2):
            clock[0] += 50
            response = await start()
            assert response.status == 200
            resumed = await response.json()
            assert resumed["ticket"] == initial["ticket"]
            assert resumed["seconds"] == pytest.approx(expires - clock[0])
            assert json.loads(await store.get(key))["expires"] == expires
        assert resumed["seconds"] <= 20.1
        assert store.expires[key] <= expires + 1
        assert generate.await_count == admission.await_count == 1
        clock[0] = expires + 0.1
        expired = await post("finish", ticket=initial["ticket"], seq=0, until=10,
                             **frame(initial, [1]))
        assert expired.status in (400, 409)


async def test_new_start_intent_replaces_party_but_old_retry_does_not_replace_it(monkeypatch):
    async with start_client(monkeypatch) as values:
        _, start, _, store, generate, admission, _ = values
        initial = await (await start()).json()
        replacement = await (await start(requestId="normal-start-intent-002")).json()
        assert replacement["ticket"] != initial["ticket"]
        claims = ticket_claims(replacement)
        retry = await start()
        assert retry.status == 409
        assert generate.await_count == admission.await_count == 2
        record = json.loads(await store.get("localrun:session:" + claims["sid"]))
        assert await store.get(record["current"]) == claims["sid"]


@pytest.mark.parametrize("changed", [
    {"game": "invaders"}, {"difficulty": "hard"}, {"giveaway": 43},
    {"free": True, "giveaway": 0},
])
async def test_same_intent_cannot_silently_change_start_parameters(monkeypatch, changed):
    async with start_client(monkeypatch) as values:
        _, start, _, store, generate, admission, _ = values
        initial = await (await start()).json()
        response = await start(**changed)
        assert response.status == 409
        assert generate.await_count == admission.await_count == 1
        claims = ticket_claims(initial)
        record = json.loads(await store.get("localrun:session:" + claims["sid"]))
        assert await store.get(record["current"]) == claims["sid"]


async def test_retry_after_first_checkpoint_does_not_reset_game_clock(monkeypatch):
    async with start_client(monkeypatch) as values:
        post, start, clock, store, generate, admission, _ = values
        initial = await (await start()).json()
        clock[0] += 2
        checkpoint = await post("checkpoint", ticket=initial["ticket"], seq=0, until=60,
                                **frame(initial, []))
        assert checkpoint.status == 200
        claims = ticket_claims(initial)
        key = "localrun:session:" + claims["sid"]
        before = json.loads(await store.get(key))
        clock[0] += 2
        assert (await start()).status == 409
        after = json.loads(await store.get(key))
        assert after == before
        assert generate.await_count == admission.await_count == 1


async def test_idle_session_retry_needs_new_intent_without_spending_another_attempt(monkeypatch):
    async with start_client(monkeypatch) as values:
        _, start, clock, _, generate, admission, _ = values
        assert (await start()).status == 200
        clock[0] += 61
        assert (await start()).status == 409
        assert generate.await_count == admission.await_count == 1


async def test_temporary_work_generation_failure_resumes_existing_party(monkeypatch):
    original_issue = local_replay.GameProof.issue
    issues = []

    async def temporarily_busy(self, *args):
        issues.append(args)
        if len(issues) == 1:
            raise web.HTTPServiceUnavailable(text="Подготовка временно занята.")
        return await original_issue(self, *args)

    monkeypatch.setattr(local_replay.GameProof, "issue", temporarily_busy)
    async with start_client(monkeypatch, proof=True) as values:
        _, start, clock, _, generate, admission, _ = values
        assert (await start()).status == 503
        clock[0] += 6
        retry = await start()
        assert retry.status == 200
        resumed = await retry.json()
        assert generate.await_count == admission.await_count == 1
        assert len(issues) == 2 and issues[0] == issues[1]
        assert ticket_claims(resumed)["sid"] == issues[0][2]
        assert resumed["proof"]["parameters"]["data"]["sid"] == issues[0][2]
        assert (await start()).status == 200
        assert len(issues) == 2 and generate.await_count == admission.await_count == 1


async def test_start_intent_is_scoped_to_authenticated_owner(monkeypatch):
    async with start_client(monkeypatch) as values:
        _, start, _, _, generate, admission, _ = values
        first = await (await start()).json()
        second = await (await start(uid=456)).json()
        assert first["ticket"] != second["ticket"]
        assert ticket_claims(first)["sub"] != ticket_claims(second)["sub"]
        assert generate.await_count == admission.await_count == 2
