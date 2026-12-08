import pytest

from tg_drop_bot.services.invaders import (
    advance_invaders,
    new_invaders,
    public_invaders,
    read_intent,
)


def game(difficulty="easy"):
    result = new_invaders({"id": 9}, 4, 1000.0, difficulty)
    result["flow_expires_at"] = 1060.0
    return result


def test_modes_have_different_fleets_and_three_lives_and_hide_server_state():
    easy, hard = game(), game("hard")
    assert (len(easy["aliens"]), easy["lives"]) == (10, 3)
    assert (len(hard["aliens"]), hard["lives"]) == (18, 3)
    public = public_invaders(easy, 1000.0)
    assert public["game"] == "invaders" and public["secondsLeft"] == 60
    assert not {"user", "next_enemy", "input_until", "flow_expires_at"} & public.keys()


@pytest.mark.parametrize("axis,fire", [(True, True), (2, True), (0, 1), ("left", False)])
def test_only_control_intent_is_accepted(axis, fire):
    with pytest.raises(ValueError):
        read_intent({"axis": axis, "fire": fire})


def test_inputs_expire_and_cannot_rewrite_physics():
    state = game()
    intent = read_intent({"axis": 1, "fire": False, "won": True, "ship": 319})
    advance_invaders(state, 1000, intent=intent)
    advance_invaders(state, 1000.8)
    x = state["ship"]
    assert 160 < x < 240
    advance_invaders(state, 1001.2)
    assert state["ship"] == x and state["status"] == "playing"


def test_server_collision_records_win_once_and_preserves_to_deadline():
    state = game()
    state.update(aliens=[[0, 160, 96]], shots=[[160, 102, -1]], initial=1)
    advance_invaders(state, 1000.1)
    assert state["status"] == "won" and not state["aliens"]
    first = state["checked"]
    advance_invaders(state, 1200, intent=(-1, True))
    assert state["status"] == "won" and state["checked"] == first


def test_enemy_hit_spends_one_life_in_hard_and_time_is_server_owned():
    state = game("hard")
    state["shots"] = [[160, 335, 1]]
    advance_invaders(state, 1000.1)
    assert state["status"] == "playing" and state["lives"] == 2
    state.update(lives=1, protected_until=0, shots=[[160, 335, 1]])
    advance_invaders(state, 1000.2)
    assert state["status"] == "lost" and state["lives"] == 0
    state = game()
    state["flow_expires_at"] = 1001
    advance_invaders(state, 1002, intent=(1, True))
    assert state["status"] == "expired" and state["checked"] == 1001
