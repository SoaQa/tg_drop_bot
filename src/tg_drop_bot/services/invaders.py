"""Server simulation for the Space Invaders participation challenge."""

from __future__ import annotations

import secrets

from pymunk import BB

WIDTH, HEIGHT = 320, 368
SHIP_Y, SHIP_SPEED = 342, 182
ALIEN_W, ALIEN_H = 18, 14
TICK_RATE = 30
INPUT_TICKS = 12
GAME_SECONDS = 80


def new_invaders(user: dict, giveaway_id: int, now: float, difficulty: str) -> dict:
    hard = difficulty == "hard"
    if difficulty not in ("easy", "hard"):
        raise ValueError("invalid difficulty")
    columns, rows = (6, 3) if hard else (5, 2)
    left = (WIDTH - (columns - 1) * 32) / 2 + secrets.randbelow(25) - 12
    aliens = [
        [r * columns + c, left + c * 32, 49 + r * 25]
        for r in range(rows) for c in range(columns)
    ]
    return {
        "game": "invaders", "user": user, "giveaway_id": giveaway_id,
        "started": now, "checked": now, "difficulty": difficulty, "seq": 0,
        "status": "playing", "tick": 0, "ship": WIDTH / 2, "aliens": aliens,
        "shots": [], "moves": [], "lanes": [], "last_move": now,
        "lives": 3, "initial": len(aliens),
        "direction": -1 if secrets.randbelow(2) else 1,
        "axis": 0, "fire": False, "input_until": 0, "next_fire": 0,
        "next_enemy": 55 if hard else 105, "protected_until": 0,
    }


def hitbox(x: float, y: float, half_w: float, half_h: float) -> BB:
    return BB(x - half_w, y - half_h, x + half_w, y + half_h)


def step(game: dict, tick: int) -> None:
    hard = game["difficulty"] == "hard"
    ship = game["ship"]
    shots = game["shots"]
    aliens = game["aliens"]
    if tick <= game["input_until"]:
        ship = max(12, min(WIDTH - 12, ship + game["axis"] * SHIP_SPEED / TICK_RATE))
        if game["fire"] and tick >= game["next_fire"]:
            shots.append([ship, SHIP_Y - 10, -1])
            game["next_fire"] = tick + (9 if hard else 7)
    game["ship"] = ship

    missing = game["initial"] - len(aliens)
    speed = (48 if hard else 29) + missing * (2.6 if hard else 1.8)
    dx = game["direction"] * speed / TICK_RATE
    if min(a[1] for a in aliens) + dx < 17 or max(a[1] for a in aliens) + dx > WIDTH - 17:
        game["direction"] *= -1
        for alien in aliens:
            alien[2] += 22 if hard else 16
    else:
        for alien in aliens:
            alien[1] += dx

    if tick >= game["next_enemy"]:
        front: dict[int, list] = {}
        for alien in aliens:
            front[alien[0] % (6 if hard else 5)] = alien
        _, x, y = secrets.choice(list(front.values()))
        shots.append([x, y + ALIEN_H / 2, 1])
        game["next_enemy"] = tick + (17 if hard else 32) + secrets.randbelow(14)

    live_shots = []
    ship_box = hitbox(ship, SHIP_Y, 10, 5)
    for x, y, direction in shots:
        new_y = y + direction * (330 if direction < 0 else 202 if hard else 132) / TICK_RATE
        swept = BB(x - 2, min(y, new_y) - 2, x + 2, max(y, new_y) + 2)
        if direction < 0:
            victim = next((alien for alien in reversed(aliens) if swept.intersects(
                hitbox(alien[1], alien[2], ALIEN_W / 2, ALIEN_H / 2),
            )), None)
            if victim is not None:
                aliens.remove(victim)
                continue
        elif swept.intersects(ship_box):
            if tick >= game["protected_until"]:
                game["lives"] -= 1
                game["protected_until"] = tick + TICK_RATE
            continue
        if -8 < new_y < HEIGHT + 8:
            live_shots.append([x, new_y, direction])
    game["shots"] = live_shots
    if game["lives"] <= 0 or any(a[2] >= SHIP_Y - 22 for a in aliens):
        game["status"] = "lost"
    elif not aliens:
        game["status"] = "won"


def advance_invaders(game: dict, now: float, *, intent: tuple[int, bool] | None = None) -> None:
    if game["status"] != "playing":
        return
    deadline = min(game["started"] + GAME_SECONDS, game["flow_expires_at"])
    target = int((min(now, deadline) - game["started"]) * TICK_RATE)
    for tick in range(game["tick"] + 1, target + 1):
        game["tick"] = tick
        game["checked"] = game["started"] + tick / TICK_RATE
        step(game, tick)
        if game["status"] != "playing":
            return
    if now >= deadline:
        game.update(status="expired", checked=deadline)
    elif intent is not None:
        game.update(axis=intent[0], fire=intent[1], input_until=game["tick"] + INPUT_TICKS)


def read_intent(data: dict) -> tuple[int, bool]:
    axis, fire = data.get("axis"), data.get("fire")
    if type(axis) is not int or not -1 <= axis <= 1 or type(fire) is not bool:
        raise ValueError("invalid controls")
    return axis, fire


def public_invaders(game: dict, now: float) -> dict:
    return {key: game[key] for key in (
        "game", "started", "seq", "status", "difficulty", "ship", "aliens", "shots", "lives",
    )} | {
        "width": WIDTH, "height": HEIGHT, "shipY": SHIP_Y, "shipSpeed": SHIP_SPEED,
        "fleetVx": game["direction"] * (
            (48 if game["difficulty"] == "hard" else 29)
            + (game["initial"] - len(game["aliens"]))
            * (2.6 if game["difficulty"] == "hard" else 1.8)
        ),
        "protected": game["tick"] < game["protected_until"],
        "secondsLeft": max(0, min(game["started"] + GAME_SECONDS, game["flow_expires_at"]) - now),
    }
