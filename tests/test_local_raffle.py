import base64
import json
import os
import time
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import altcha
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_free_game import TransientRedis
from test_frog import TOKEN, signed

from tg_drop_bot import __version__
from tg_drop_bot.config import Settings
from tg_drop_bot.db.models import (
    Base,
    Giveaway,
    KnownChannel,
    Participant,
    ParticipationFlow,
    ParticipationJob,
)
from tg_drop_bot.services import frog_web, giveaways, local_replay, participation_worker
from tg_drop_bot.services.conditions import ConditionCheck
from tg_drop_bot.services.dates import utc_now


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="PostgreSQL required")
@pytest.mark.parametrize("kind", ["frog", "invaders"])
@pytest.mark.parametrize("work", [False, True])
async def test_local_replay_registers_only_a_real_win_once(monkeypatch, kind, work):
    engine = create_async_engine(os.environ["TEST_DATABASE_URL"])
    schema = "local_test_" + uuid4().hex
    async with engine.begin() as c:
        await c.execute(text(f'CREATE SCHEMA "{schema}"'))
        await c.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        await c.run_sync(Base.metadata.create_all)
    scoped = create_async_engine(
        os.environ["TEST_DATABASE_URL"], connect_args={"server_settings": {"search_path": schema}}
    )
    sessions = async_sessionmaker(scoped, expire_on_commit=False)
    store = TransientRedis()
    monkeypatch.setattr(frog_web.Redis, "from_url", lambda *a, **kw: store)
    monkeypatch.setattr(local_replay.GameAdmission, "acquire", AsyncMock())
    monkeypatch.setattr(
        local_replay.GameAdmission,
        "observe",
        AsyncMock(return_value={"owners": 1, "regular": 0}),
    )
    clock = [time.time()]
    monkeypatch.setattr(frog_web.time, "time", lambda: clock[0])
    monkeypatch.setattr(
        participation_worker,
        "check_participant_conditions",
        AsyncMock(return_value=ConditionCheck(ok=True, membership_status="member")),
    )
    monkeypatch.setattr(
        giveaways, "check_participant_conditions",
        AsyncMock(return_value=ConditionCheck(ok=True, membership_status="member")),
    )
    settings = Settings(
        BOT_TOKEN=TOKEN,
        APP_SECRET_KEY="local-synthetic-key",
        WEBHOOK_URL="https://example.test",
        FROG_GAME_ENABLED=True,
        FROG_LIVE_TRANSPORT_ENABLED=True,
        FROG_MODE_SELECTION_ENABLED=True,
        CAPTCHA_GAME_SELECTION_ENABLED=True,
        FREE_GAME_SELECTION_ENABLED=True,
        PARTICIPATION_QUEUE_ENABLED=True,
        FROG_GAME_PATH="/test/game",
        FREE_GAME_PATH="/test/play",
        LOCAL_GAME_EXPERIMENT_ENABLED=True,
        LOCAL_GAME_PROOF_ENABLED=work,
    )
    bot, app = AsyncMock(), web.Application()
    frog_web.register_game_routes(app, settings, sessions, bot)

    async def easy_frog(user, gid, difficulty, **kwargs):
        return {
            "user": user,
            "giveaway_id": gid,
            "started": clock[0],
            "checked": clock[0],
            "last_move": clock[0] - 1,
            "x": 3,
            "y": 0,
            "seq": 0,
            "status": "playing",
            "moves": [],
            "lanes": [],
            "rows": 2,
            "difficulty": difficulty,
        }

    monkeypatch.setattr(frog_web.game_generator(app), "generate", easy_frog)
    native = frog_web.new_invaders

    def small_invaders(*args):
        state = native(*args)
        state.update(aliens=[[0, 160, 318]], initial=1)
        return state

    monkeypatch.setattr(frog_web, "new_invaders", small_invaders)
    try:
        async with sessions.begin() as s:
            channel = KnownChannel(telegram_chat_id=-1234, title="Тест")
            s.add(channel)
            await s.flush()
            giveaway = Giveaway(
                channel_id=channel.id,
                creator_user_id=123,
                status="published",
                published_at=utc_now(),
                deadline_at=utc_now() + timedelta(hours=1),
            )
            s.add(giveaway)
            await s.flush()
            gid = giveaway.id
            s.add(
                ParticipationFlow(
                    giveaway_id=gid,
                    user_id=123,
                    user_profile={"id": 123, "first_name": "Тест"},
                    status="game",
                    challenge_id=23,
                    captcha_sent_at=utc_now(),
                    expires_at=utc_now() + timedelta(minutes=5),
                )
            )
        async with TestClient(TestServer(app)) as client:
            wires: dict[tuple[str, int], dict] = {}
            proofs: dict[str, dict] = {}

            async def post(action, **data):
                if action == "finish" and work:
                    data["proof"] = proofs[data["ticket"]]
                if "actions" in data:
                    actions = data.pop("actions")
                    wire = wires[(data["ticket"], data["seq"])]
                    codes = wire["codes"]
                    values = [
                        [a[0], codes[0]] if kind == "frog"
                        else [a[0], codes[a[1] + 2], codes[4] if a[2] else codes[0]]
                        for a in actions
                    ]
                    data.update(
                        nonce=wire["nonce"],
                        frame=base64.b64encode(json.dumps(values).encode()).decode(),
                    )
                response = await client.post(
                    "/test/game/replay/" + action,
                    json={
                        "initData": signed(123, int(clock[0])),
                        "clientVersion": __version__,
                        **data,
                    },
                )
                if response.status == 200:
                    value = await response.json()
                    if "proof" in value:
                        solution = altcha.solve_challenge(
                            altcha.Challenge.from_dict(value["proof"]), timeout=3,
                        )
                        assert solution is not None
                        proofs[value["ticket"]] = solution.to_dict()
                    if "wire" in value:
                        ticket = value.get("ticket") or data["ticket"]
                        wires[(ticket, value["seq"])] = value["wire"]
                return response

            old = await client.post(
                "/test/game/api/start",
                json={
                    "initData": signed(123, int(clock[0])),
                    "clientVersion": __version__,
                    "giveaway": gid,
                },
            )
            assert old.status == 409
            initial = await (await post("start", game=kind, difficulty="easy", giveaway=gid)).json()
            clock[0] += 0.4
            fake = await post(
                "finish", ticket=initial["ticket"], seq=0, until=10, actions=[], won=True
            )
            assert not (await fake.json())["verified"]
            async with sessions() as s:
                assert await s.scalar(select(func.count()).select_from(Participant)) == 0
                assert await s.scalar(select(func.count()).select_from(ParticipationJob)) == 0
            initial = await (await post("start", game=kind, difficulty="easy", giveaway=gid)).json()
            clock[0] += 0.4
            data = dict(
                ticket=initial["ticket"],
                seq=0,
                until=10,
                actions=[[1, "up"]] if kind == "frog" else [[1, 0, True]],
            )
            response = await post("finish", **data)
            assert response.status == 200
            won = await response.json()
            assert won["verified"] and won["registration"] == "pending"
            assert await (await post("finish", **data)).json() == won
            async with sessions() as s:
                jobid = await s.scalar(select(ParticipationJob.id))
                assert jobid is not None
            await participation_worker.process_participation_job(sessions, bot, settings, jobid)
            await participation_worker.process_participation_job(sessions, bot, settings, jobid)
            async with sessions() as s:
                assert await s.scalar(select(func.count()).select_from(Participant)) == 1
                assert await s.scalar(select(func.count()).select_from(ParticipationJob)) == 1
    finally:
        await scoped.dispose()
        async with engine.begin() as c:
            await c.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await engine.dispose()
