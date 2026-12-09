"""The free frog shares the server-owned WebSocket lifecycle with other games."""

import json
import time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from test_free_game import TransientRedis
from test_frog import TOKEN, signed

from tg_drop_bot import __version__
from tg_drop_bot.config import Settings
from tg_drop_bot.services import free_game_web
from tg_drop_bot.services.frog import HOP_COOLDOWN


async def connect(client, clock, uid=123):
    ws = await client.ws_connect("/play/live", headers={"Origin": "https://example.test"})
    await ws.send_json({
        "action": "hello", "clientVersion": __version__,
        "initData": signed(uid, int(clock[0])),
    })
    assert (await ws.receive_json(timeout=3))["type"] == "ready"
    return ws


async def request(ws, action, **data):
    await ws.send_json({"action": action, **data})
    return await ws.receive_json(timeout=3)


@pytest.fixture
async def free_socket(monkeypatch):
    store = TransientRedis()
    clock = [time.time()]
    monkeypatch.setattr(free_game_web.Redis, "from_url", lambda *a, **kw: store)
    monkeypatch.setattr(free_game_web.time, "time", lambda: clock[0])

    class FixtureGenerator:
        async def generate(self, user, gid, difficulty):
            # Deterministic field isolates the transport from random level generation.
            return {
                "user": user, "giveaway_id": gid, "moves": [], "x": 3, "y": 0,
                "seq": 0, "status": "playing", "lanes": [], "rows": 4,
                "started": clock[0], "checked": clock[0], "last_move": clock[0] - 1,
                "difficulty": difficulty,
            }

    monkeypatch.setattr(free_game_web, "game_generator", lambda app: FixtureGenerator())
    app = web.Application()
    free_game_web.register_free_game_routes(app, Settings(
        BOT_TOKEN=TOKEN, WEBHOOK_URL="https://example.test",
        FREE_GAME_SELECTION_ENABLED=True, APP_SECRET_KEY="local-synthetic-secret",
    ))
    async with TestClient(TestServer(app)) as client:
        yield client, store, clock


async def test_free_frog_socket_runs_once_per_sequence_and_recovers_finished_result(free_socket):
    client, store, clock = free_socket
    ws = await connect(client, clock)
    state = (await request(ws, "start", giveaway=0, game="frog"))["state"]
    assert state["game"] == "frog" and state["y"] == 0
    assert "nonce" not in state and "registration" not in state
    key = "freefrog:session:" + state["token"]
    raw = json.loads(store.data[key])
    assert not {"user", "giveaway_id", "moves", "audit_id"} & raw.keys()
    assert raw["nonce"] and len(raw["owner"]) == 64
    assert raw["flow_expires_at"] == raw["started"] + 120
    assert 0 < store.ttls[key] <= 60_000

    clock[0] += HOP_COOLDOWN + 0.01
    state = (await request(ws, "move", seq=0, x=99, y=99, status="won", now=1e20))["state"]
    assert state["y"] == 1 and state["seq"] == 1 and state["status"] == "playing"
    nonce = json.loads(store.data[key])["nonce"]
    assert nonce != raw["nonce"]
    clock[0] += 0.01
    repeated = (await request(ws, "move", seq=0))["state"]
    assert repeated["y"] == 1 and repeated["seq"] == 1
    assert json.loads(store.data[key])["nonce"] == nonce
    synced = (await request(ws, "sync"))["state"]
    assert synced["y"] == 1 and synced["seq"] == 1

    for row in (2, 3):
        clock[0] += HOP_COOLDOWN + 0.01
        state = (await request(ws, "move", seq=state["seq"]))["state"]
        assert state["y"] == row and state["seq"] == row
        if state["status"] == "playing":
            assert "moves" not in json.loads(store.data[key])
    assert state["status"] == "won" and "registration" not in state
    assert key not in store.data
    assert not any(k.startswith("freefrog:current:") for k in store.data)
    terminal = next(k for k in store.data if k.startswith("freefrog:terminal:"))
    assert store.ttls[terminal] == 15_000
    await ws.close()

    recovery = await connect(client, clock)
    assert (await request(recovery, "resume", giveaway=0))["state"] == state
    next_game = (await request(
        recovery, "start", giveaway=0, game="frog", difficulty="hard",
    ))["state"]
    assert next_game["difficulty"] == "hard" and next_game["status"] == "playing"
    assert next_game["token"] != state["token"] and terminal not in store.data
    await recovery.close()


async def test_free_frog_resume_owns_connection_and_http_fallback_replaces_socket(free_socket):
    client, store, clock = free_socket
    first = await connect(client, clock)
    state = (await request(first, "start", giveaway=0, game="frog"))["state"]
    key = "freefrog:session:" + state["token"]
    raw = json.loads(store.data[key])
    init = signed(123, int(clock[0]))
    response = await client.post("/play/api/move", json={
        "initData": init, "token": state["token"], "nonce": raw["nonce"],
        "seq": state["seq"], "direction": "up",
    })
    assert response.status == 400
    assert json.loads(store.data[key])["seq"] == 0

    foreign = await connect(client, clock, uid=456)
    assert (await request(foreign, "resume", giveaway=0))["status"] == 409
    await foreign.close()
    resumed = await connect(client, clock)
    state = (await request(resumed, "resume", giveaway=0))["state"]
    assert state["seq"] == 0 and state["y"] == 0
    assert (await request(first, "sync"))["status"] == 409
    await first.close()

    # A browser without WebSocket support can start a fresh HTTP party as before.
    response = await client.post("/play/api/start", json={
        "initData": init, "clientVersion": __version__, "game": "frog",
    })
    assert response.status == 200
    http_state = await response.json()
    assert key not in store.data and http_state["token"] != state["token"]
    clock[0] += HOP_COOLDOWN + 0.01
    response = await client.post("/play/api/move", json={
        "initData": init, "token": http_state["token"], "nonce": http_state["nonce"],
        "seq": 0, "direction": "up",
    })
    assert response.status == 200
    assert (await response.json())["y"] == 1
    await resumed.close()


async def test_free_frog_sync_checks_stationary_collision_on_server(free_socket):
    client, store, clock = free_socket
    ws = await connect(client, clock)
    state = (await request(ws, "start", giveaway=0, game="frog"))["state"]
    key = "freefrog:session:" + state["token"]
    raw = json.loads(store.data[key])
    raw["lanes"] = [{"row": 0, "phase": 4, "speed": 0, "count": 1, "kind": "car"}]
    store.data[key] = json.dumps(raw)
    clock[0] += 0.1
    lost = (await request(ws, "sync"))["state"]
    assert lost["status"] == "lost" and lost["seq"] == 0 and lost["y"] == 0
    assert key not in store.data
    await ws.close()


async def test_free_frog_socket_idle_and_absolute_lifetimes_are_bounded(free_socket):
    client, store, clock = free_socket
    ws = await connect(client, clock)
    state = (await request(ws, "start", giveaway=0, game="frog"))["state"]
    key = "freefrog:session:" + state["token"]
    clock[0] += 60
    assert await store.get(key) is None
    assert (await request(ws, "resume", giveaway=0))["status"] == 409

    state = (await request(ws, "start", giveaway=0, game="frog"))["state"]
    key = "freefrog:session:" + state["token"]
    started = clock[0]
    current = next(k for k in store.data if k.startswith("freefrog:current:"))
    for seconds in (40, 80, 110, 119):
        clock[0] = started + seconds
        state = (await request(ws, "sync"))["state"]
        assert state["status"] == "playing" and state["seq"] == 0
        assert store.expires[key] <= started + 120
        assert store.expires[current] <= started + 120
        assert 0 < store.ttls[key] <= 60_000
    # Keep Redis alive deliberately to exercise the separate server deadline.
    store.expires[key] = store.expires[current] = started + 180
    clock[0] = started + 120
    state = (await request(ws, "sync"))["state"]
    assert state["status"] == "expired" and key not in store.data and current not in store.data
    await ws.close()
