import base64
import json
import time
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from test_free_game import TransientRedis
from test_frog import TOKEN, signed

from tg_drop_bot import __version__
from tg_drop_bot.config import Settings
from tg_drop_bot.services import free_game_web, local_replay


@pytest_asyncio.fixture
async def local_client(monkeypatch):
    clock = [time.time()]
    monkeypatch.setattr(local_replay.time, "time", lambda: clock[0])
    store = TransientRedis()
    monkeypatch.setattr(free_game_web.Redis, "from_url", lambda *a, **kw: store)
    settings = Settings(
        BOT_TOKEN=TOKEN,
        WEBHOOK_URL="https://example.test",
        APP_SECRET_KEY="synthetic-local-test-secret",
        FREE_GAME_PATH="/test/play",
        FROG_GAME_PATH="/test/game",
        FREE_GAME_SELECTION_ENABLED=True,
        LOCAL_GAME_EXPERIMENT_ENABLED=True,
    )
    monkeypatch.setattr(local_replay.GameAdmission, "acquire", AsyncMock())
    app = web.Application()
    free_game_web.register_free_game_routes(app, settings)
    generator = free_game_web.game_generator(app)
    monkeypatch.setattr(
        generator,
        "generate",
        AsyncMock(
            return_value={
                "rows": 2,
                "lanes": [],
                "y": 0,
                "difficulty": "easy",
                "started": clock[0],
            }
        ),
    )
    native = free_game_web.new_invaders

    def small_invaders(*args):
        result = native(*args)
        result.update(aliens=[[0, 160, 318]], initial=1)
        return result

    monkeypatch.setattr(free_game_web, "new_invaders", small_invaders)
    verifies = []
    original = local_replay.ReplayVerifier.verify

    async def verify(self, record, until):
        verifies.append(True)
        return await original(self, record, until)

    monkeypatch.setattr(local_replay.ReplayVerifier, "verify", verify)
    async with TestClient(TestServer(app)) as client:
        wires: dict[tuple[str, int], dict] = {}

        async def post(action, *, uid=123, **data):
            if "actions" in data:
                actions = data.pop("actions")
                wire = wires.get((data["ticket"], data["seq"])) or next(iter(wires.values()))
                codes = wire["codes"]
                values = []
                for a in actions:
                    if len(a) == 2:
                        values.append([a[0], codes[0] if a[1] == "up" else 999999])
                    else:
                        values.append([a[0], codes[a[1] + 2], codes[4] if a[2] else codes[0]])
                data.update(nonce=wire["nonce"],
                            frame=base64.b64encode(json.dumps(values).encode()).decode())
            response = await client.post(
                "/test/play/replay/" + action,
                json={
                    "initData": signed(uid, int(clock[0])),
                    "clientVersion": __version__,
                    **data,
                },
            )
            if response.status == 200:
                value = await response.json()
                if "wire" in value:
                    wires[(value.get("ticket", data.get("ticket")), value["seq"])] = value["wire"]
            return response

        async def start(kind="frog"):
            response = await post("start", game=kind, difficulty="easy", giveaway=0)
            assert response.status == 200
            return await response.json()

        yield post, start, clock, store, settings, verifies, client


@pytest.mark.parametrize("kind,actions", [("frog", [[1, "up"]]), ("invaders", [[1, 0, True]])])
async def test_real_replayed_win_is_accepted_once_and_retry_returns_same_receipt(
    local_client, kind, actions
):
    post, start, clock, _, settings, verifies, client = local_client
    page = await client.get("/test/play/")
    assert 'name="local-game-protocol" content="replay-v1"' in await page.text()
    initial = await start(kind)
    clock[0] += 0.4
    data = dict(ticket=initial["ticket"], seq=0, until=10, actions=actions)
    response = await post("finish", **data)
    assert response.status == 200
    won = await response.json()
    assert won["verified"] and won["status"] == "won" and won["difficulty"] == "easy"
    assert len(verifies) == 1 and "receipt" in won
    repeated = await post("finish", **data)
    assert await repeated.json() == won and len(verifies) == 1
    assert (await post("finish", **(data | {"seq": 1}))).status == 409
    body = initial["ticket"].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    local_replay.read_ticket(initial["ticket"], claims["sub"], settings, clock[0])
    with pytest.raises(ValueError):
        local_replay.read_ticket(won["receipt"], claims["sub"], settings, clock[0])
    await start(kind)
    assert (await post("finish", **data)).status in (400, 409)


@pytest.mark.parametrize(
    "attack",
    [
        "flag",
        "owner",
        "signature",
        "difficulty",
        "fast",
        "future",
        "backdate",
        "teleport",
        "expired",
        "idle",
    ],
)
async def test_forged_or_unbound_completion_is_never_verified(local_client, attack):
    post, start, clock, _, _, _, _ = local_client
    initial = await start()
    data = dict(
        ticket=initial["ticket"],
        seq=0,
        until=1,
        actions=[],
        won=True,
        status="won",
        y=999,
        ship=308,
        config={"rows": 1},
        difficulty="hard",
    )
    clock[0] += 0.1
    uid = 123
    if attack == "owner":
        uid = 456
    elif attack == "signature":
        data["ticket"] = data["ticket"][:-1] + ("A" if data["ticket"][-1] != "A" else "B")
    elif attack == "difficulty":
        head, body, signature = data["ticket"].split(".")
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        claims["difficulty"] = "hard"
        data["ticket"] = (
            head + "." + local_replay.encoded(json.dumps(claims).encode()) + "." + signature
        )
    elif attack == "fast":
        data.update(until=900, actions=[[1, "up"]])
    elif attack == "future":
        clock[0] += 20
        data.update(until=600, actions=[[1, "up"]])
    elif attack == "backdate":
        clock[0] += 2
        checkpoint = await post("checkpoint", ticket=initial["ticket"], seq=0, until=60, actions=[])
        assert checkpoint.status == 200
        clock[0] += 1
        data.update(seq=1, until=90, actions=[[1, "up"]])
    elif attack == "teleport":
        data["actions"] = [[1, "won"]]
    elif attack == "expired":
        clock[0] += 121
    elif attack == "idle":
        clock[0] += 61
    response = await post("finish", uid=uid, **data)
    if response.status == 200:
        result = await response.json()
        assert not result["verified"] and result["status"] == "rejected" and "receipt" not in result
    else:
        assert response.status in (400, 409)


async def test_sealed_checkpoints_cannot_be_changed_and_only_release_bounded_future(local_client):
    post, start, clock, store, _, verifies, _ = local_client
    initial = await start()
    assert len(initial["grants"]) == 4
    clock[0] += 2
    data = dict(ticket=initial["ticket"], seq=0, until=60, actions=[])
    response = await post("checkpoint", **data)
    checkpoint = await response.json()
    assert checkpoint["seq"] == 1 and len(checkpoint["grants"]) == 5
    assert await (await post("checkpoint", **data)).json() == checkpoint
    assert (await post("checkpoint", **(data | {"actions": [[1, "up"]]}))).status == 409
    assert len(verifies) == 0  # No physics subprocess for background checkpoints.
    records = [json.loads(v) for k, v in store.data.items() if k.startswith("localrun:session:")]
    assert len(records) == 1 and records[0]["until"] == 60 and records[0]["actions"] == []


def test_experiment_cannot_be_enabled_on_production_paths():
    with pytest.raises(RuntimeError, match="isolated test routes"):
        Settings(LOCAL_GAME_EXPERIMENT_ENABLED=True).validate_runtime()


async def test_old_plain_actions_and_nonce_swapping_cannot_bypass_protocol(local_client):
    _, start, clock, _, _, verifies, client = local_client
    initial = await start()
    clock[0] += 0.4
    common = dict(initData=signed(123, int(clock[0])), clientVersion=__version__,
                  ticket=initial["ticket"], seq=0, until=10)
    for fields in (
        {"actions": [[1, "up"]]},
        {"nonce": "old-nonce", "frame": "W10="},
        {"nonce": initial["wire"]["nonce"], "frame": "not base64"},
    ):
        response = await client.post("/test/play/replay/finish", json=common | fields)
        assert response.status == 400
    assert not verifies
    assert (await client.post("/test/play/api/start", json=common)).status == 410
    assert (await client.get("/test/play/socket")).status == 404


async def test_rotated_mapping_retry_and_next_frame_work(local_client):
    post, start, clock, _, _, _, _ = local_client
    initial = await start()
    clock[0] += 2
    data = dict(ticket=initial["ticket"], seq=0, until=60, actions=[])
    checkpoint = await (await post("checkpoint", **data)).json()
    assert checkpoint["wire"]["nonce"] != initial["wire"]["nonce"]
    assert checkpoint["wire"]["codes"] != initial["wire"]["codes"]
    assert await (await post("checkpoint", **data)).json() == checkpoint
    clock[0] += 0.4
    finished = await (await post("finish", ticket=initial["ticket"], seq=1,
                                until=70, actions=[[61, "up"]])).json()
    assert finished["verified"]


async def test_overload_keeps_current_party_playable(local_client, monkeypatch):
    post, start, clock, store, _, verifies, _ = local_client
    initial = await start()
    before = dict(store.data)
    monkeypatch.setattr(local_replay.GameAdmission, "acquire", AsyncMock(
        side_effect=web.HTTPTooManyRequests(headers={"Retry-After": "1"})))
    assert (await post("start", game="frog", difficulty="easy", giveaway=0)).status == 429
    keys = [k for k in before if k.startswith(("localrun:session:", "localrun:current:"))]
    assert all(before[k] == store.data[k] for k in keys)
    clock[0] += 0.4
    result = await (await post("finish", ticket=initial["ticket"], seq=0,
                              until=10, actions=[[1, "up"]])).json()
    assert result["verified"] and len(verifies) == 1


async def test_shared_verifier_and_raffle_callback_are_not_bypassed(local_client):
    _, _, clock, store, settings, _, _ = local_client
    app = web.Application()
    callback = AsyncMock(return_value={"registration": "registered"})
    free_game_web.register_free_game_routes(app, settings)
    original = app[local_replay.VERIFIER]
    local_replay.register_local_replay(
        app, settings, store, "/test/game",
        AsyncMock(return_value={"rows": 2, "lanes": [], "y": 0, "difficulty": "easy"}),
        callback, free=False,
    )
    assert app[local_replay.VERIFIER] is original
    async with TestClient(TestServer(app)) as client:
        common = dict(initData=signed(987, int(clock[0])), clientVersion=__version__)
        response = await client.post("/test/game/replay/start", json=common | dict(
            giveaway=42, game="frog", difficulty="easy"))
        initial = await response.json()
        clock[0] += 0.4
        frame = base64.b64encode(json.dumps([[1, initial["wire"]["codes"][0]]]).encode()).decode()
        data = common | dict(ticket=initial["ticket"], seq=0, until=10,
                            nonce=initial["wire"]["nonce"], frame=frame)
        # Observe is reporting only, never a client-supplied eligibility override.
        from unittest.mock import patch
        with patch.object(local_replay.GameAdmission, "observe", AsyncMock(
            return_value={"owners": 50, "regular": 20},
        )):
            response = await client.post("/test/game/replay/finish", json=data)
            assert (await response.json())["registration"] == "registered"
            retry = await client.post("/test/game/replay/finish", json=data)
            assert (await retry.json())["registration"] == "registered"
        assert callback.await_count == 1
