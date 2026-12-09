import json

import pytest

from tg_drop_bot.services.game_wire import StateFrames, compact_json


@pytest.mark.parametrize("kind", ["frog", "invaders"])
def test_shared_snapshot_protocol_reconstructs_both_games_and_reduces_move_bytes(kind):
    state = {
        "game": kind,
        "status": "playing",
        "seq": 0,
        "started": 1000,
        "difficulty": "easy",
        "width": 420,
        "height": 540,
        "lanes": [{"row": i, "speed": 0.675, "phase": i + 0.42, "count": 2} for i in range(1, 7)],
        "aliens": [[i, i * 19.5, 50] for i in range(10)] if kind == "invaders" else [],
    }
    encoder = StateFrames(delta=True)
    start = json.loads(encoder.encode("start", state))
    assert start["state"] == state and start["revision"] == 1
    previous = state.copy()
    state.update(seq=1, now=1000.2)
    encoded = encoder.encode("move", state)
    move = json.loads(encoded)
    assert "state" not in move and move["base"] == 1 and move["revision"] == 2
    assert previous | move["patch"] == state
    full = compact_json({"type": "state", "action": "move", "state": state})
    assert len(encoded.encode()) < len(full.encode()) / 2


def test_snapshot_baseline_is_not_mutated_by_physics_and_removed_fields_are_explicit():
    state: dict = {
        "status": "playing",
        "seq": 0,
        "lanes": [[1, 2]],
        "optional": True,
        "padding": "unchanged" * 100,
    }
    encoder = StateFrames(delta=True)
    encoder.encode("start", state)
    state["lanes"][0][1] = 3
    del state["optional"]
    delta = json.loads(encoder.encode("move", state))
    assert delta["patch"]["lanes"] == [[1, 3]] and delta["removed"] == ["optional"]
    for action, status in [("resume", "playing"), ("move", "won"), ("start", "playing")]:
        state["status"] = status
        assert json.loads(encoder.encode(action, state))["state"] == state


def test_legacy_clients_always_receive_full_snapshots_and_new_connections_have_no_baseline():
    state = {"status": "playing", "seq": 0}
    legacy = StateFrames(delta=False)
    assert json.loads(legacy.encode("start", state)) == {
        "type": "state",
        "action": "start",
        "state": state,
    }
    state["seq"] = 1
    assert json.loads(legacy.encode("move", state))["state"] == state
    assert "state" in json.loads(StateFrames(delta=True).encode("move", state))
