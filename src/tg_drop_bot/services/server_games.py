"""Game adapters share authenticated transport, sequencing and server-only simulation."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from tg_drop_bot.services.frog import advance, public_game
from tg_drop_bot.services.game_runtime import execute_command
from tg_drop_bot.services.invaders import advance_invaders, public_invaders, read_intent


async def _frog_move(game: dict, data: dict, record_moves: bool) -> dict:
    return await execute_command(
        game,
        {"seq": data["seq"], "direction": "up", "nonce": game["nonce"]},
        deadline=game["flow_expires_at"],
        record_moves=record_moves,
    )


async def _invaders_move(game: dict, data: dict, record_moves: bool) -> dict:
    advance_invaders(game, time.time(), intent=read_intent(data))
    game["seq"] += 1
    return game


def _frog_sync(game: dict, now: float) -> None:
    if now >= game["flow_expires_at"]:
        game.update(status="expired", checked=game["flow_expires_at"])
        return
    seq = game["seq"]
    advance(game, "wait", seq, now)
    game["seq"] = seq


@dataclass(frozen=True)
class ServerGame:
    name: str
    input_mode: Literal["pulse", "held"]
    move: Callable[[dict, dict, bool], Awaitable[dict]]
    sync: Callable[[dict, float], None]
    public: Callable[[dict, float], dict]

    def snapshot(self, game: dict, now: float) -> dict:
        return self.public(game, now) | {"game": self.name, "inputMode": self.input_mode}


# New games supply simulation and rendering, never their own authentication or transport.
SERVER_GAMES = MappingProxyType(
    {
        "frog": ServerGame("frog", "pulse", _frog_move, _frog_sync, public_game),
        "invaders": ServerGame(
            "invaders",
            "held",
            _invaders_move,
            advance_invaders,
            public_invaders,
        ),
    }
)


def game_adapter(game: dict) -> ServerGame:
    try:
        return SERVER_GAMES[game.get("game", "frog")]
    except (KeyError, TypeError):
        raise ValueError("unsupported game") from None


async def apply_live_move(game: dict, data: dict, *, record_moves: bool = True) -> dict:
    """Only intent and sequence enter physics. All timing/state comes from the server."""
    adapter = game_adapter(game)
    seq = data.get("seq")
    if type(seq) is not int or seq < 0 or seq > game["seq"]:
        raise ValueError("invalid sequence")
    if seq != game["seq"] or game["status"] != "playing":
        return game
    return await adapter.move(game, data, record_moves)


def sync_live_game(game: dict, now: float, *, neutralize_controls: bool = False) -> None:
    adapter = game_adapter(game)
    if game["status"] != "playing":
        return
    adapter.sync(game, now)
    if neutralize_controls and adapter.input_mode == "held":
        game.update(axis=0, fire=False, input_until=game["tick"])
