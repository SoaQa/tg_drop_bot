from copy import deepcopy

import pytest

from tg_drop_bot.services import server_games
from tg_drop_bot.services.invaders import new_invaders


def frog():
    return {
        "started": 1000,
        "checked": 1000,
        "last_move": 999,
        "seq": 0,
        "status": "playing",
        "x": 3,
        "y": 0,
        "rows": 6,
        "lanes": [],
        "moves": [],
        "nonce": "fixture",
        "flow_expires_at": 1120,
    }


@pytest.mark.parametrize("kind", ["frog", "invaders"])
async def test_registered_games_share_authoritative_input_and_snapshot_contract(monkeypatch, kind):
    monkeypatch.setattr(server_games.time, "time", lambda: 1000.3)
    game = frog() if kind == "frog" else new_invaders({}, 0, 1000, "easy")
    game["flow_expires_at"] = 1120
    updated = await server_games.apply_live_move(game, {"seq": 0, "axis": 1, "fire": False})
    assert updated is game and game["seq"] == 1 and game["status"] == "playing"
    snapshot = server_games.game_adapter(game).snapshot(game, 1000.3)
    assert snapshot["game"] == kind
    assert snapshot["inputMode"] == ("pulse" if kind == "frog" else "held")
    before = deepcopy(game)
    await server_games.apply_live_move(game, {"seq": 0, "axis": -1, "fire": True})
    assert game == before
    server_games.sync_live_game(game, 1000.35, neutralize_controls=True)
    assert game["seq"] == 1
    if kind == "invaders":
        assert game["axis"] == 0 and not game["fire"]


def test_unknown_game_requires_an_explicit_server_adapter():
    with pytest.raises(ValueError, match="unsupported game"):
        server_games.game_adapter({"game": "missing"})


@pytest.mark.parametrize("kind", ["frog", "invaders"])
def test_shared_sync_enforces_game_deadline_without_consuming_input_sequence(kind):
    game = frog() if kind == "frog" else new_invaders({}, 0, 1000, "easy")
    game["flow_expires_at"] = 1000.5
    server_games.sync_live_game(game, 1001, neutralize_controls=True)
    assert game["status"] == "expired" and game["seq"] == 0
