import json
import time
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from test_free_game import TransientRedis
from test_frog import TOKEN, signed

from tg_drop_bot import __version__
from tg_drop_bot.bot.free_game import open_free_game
from tg_drop_bot.config import Settings
from tg_drop_bot.services import free_game_web


async def test_game_command_opens_the_two_game_menu_without_a_giveaway():
    settings = Settings(WEBHOOK_URL="https://example.test", FREE_GAME_SELECTION_ENABLED=True)
    message = AsyncMock()
    message.chat.type = "private"
    await open_free_game(message, settings, AsyncMock())
    assert "Space Invaders" in message.answer.call_args.args[0]
    button = message.answer.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.web_app.url == "https://example.test/play/"


async def test_standalone_invaders_supports_controls_resume_finish_and_new_difficulty(monkeypatch):
    store = TransientRedis()
    monkeypatch.setattr(free_game_web.Redis, "from_url", lambda *a, **kw: store)
    clock = [time.time()]
    monkeypatch.setattr(free_game_web.time, "time", lambda: clock[0])
    settings = Settings(
        BOT_TOKEN=TOKEN,
        WEBHOOK_URL="https://example.test",
        FREE_GAME_SELECTION_ENABLED=True,
        APP_SECRET_KEY="local-synthetic-secret",
    )
    app = web.Application()
    free_game_web.register_free_game_routes(app, settings)
    async with TestClient(TestServer(app)) as client:
        page = await client.get("/play/")
        html = await page.text()
        assert 'name="free-game-selection" content="enabled"' in html
        assert '<title>Мини-игры</title>' in html
        assert "automation-policy" not in html and "captcha-purpose" not in html

        async def connect(uid=123):
            ws = await client.ws_connect("/play/live", headers={"Origin": settings.webhook_url})
            await ws.send_json(
                {
                    "action": "hello",
                    "clientVersion": __version__,
                    "initData": signed(uid, int(clock[0])),
                }
            )
            assert (await ws.receive_json())["type"] == "ready"
            return ws

        async def request(ws, action, **data):
            await ws.send_json({"action": action, **data})
            return await ws.receive_json(timeout=3)

        first = await connect()
        state = (await request(first, "start", giveaway=0, game="invaders"))["state"]
        assert state["game"] == "invaders" and state["lives"] == 3
        key = "freefrog:session:" + state["token"]
        raw = json.loads(store.data[key])
        assert not {"user", "giveaway_id", "moves", "audit_id"} & raw.keys()
        assert 0 < store.ttls[key] <= 60_000
        assert not any(k.startswith("frog:") for k in store.data)
        clock[0] += 0.1
        state = (await request(
            first, "move", seq=0, axis=1, fire=True,
            won=True, status="won", ship=308, lives=999, now=clock[0] + 10_000,
        ))["state"]
        assert state["status"] == "playing" and state["ship"] == 160 and state["lives"] == 3
        clock[0] += 0.3
        state = (await request(first, "move", seq=1, axis=1, fire=True))["state"]
        assert state["ship"] > 160 and state["seq"] == 2
        repeated = (await request(first, "move", seq=1, axis=1, fire=True))["state"]
        assert repeated == state

        foreign = await connect(456)
        assert (await request(foreign, "resume", giveaway=0))["status"] == 409
        await foreign.close()
        resumed = await connect()
        state = (await request(resumed, "resume", giveaway=0))["state"]
        assert state["seq"] == 2
        assert (await request(first, "sync"))["status"] == 409
        await first.close()

        raw = json.loads(store.data[key])
        raw["aliens"] = [[0, 160, 50]]
        raw["shots"] = [[160, 60, -1]]
        store.data[key] = json.dumps(raw)
        clock[0] += 0.1
        won = (await request(resumed, "sync"))["state"]
        assert won["status"] == "won" and "registration" not in won
        assert key not in store.data
        assert not any(k.startswith("freefrog:current:") for k in store.data)
        await resumed.close()
        recovery = await connect()
        assert (await request(recovery, "resume", giveaway=0))["state"] == won
        hard = (await request(recovery, "start", giveaway=0, game="invaders", difficulty="hard"))[
            "state"
        ]
        assert hard["difficulty"] == "hard" and hard["status"] == "playing"
        assert len(hard["aliens"]) == 18
        hard_key = "freefrog:session:" + hard["token"]
        clock[0] += 60
        assert await store.get(hard_key) is None
        assert (await request(recovery, "resume", giveaway=0))["status"] == 409
        await recovery.close()
