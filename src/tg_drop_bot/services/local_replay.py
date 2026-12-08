"""Test-only local gameplay with server-signed sessions and authoritative replay."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import math
import secrets
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from aiohttp import web
from redis.asyncio import Redis
from redis.exceptions import RedisError

from tg_drop_bot import __version__
from tg_drop_bot.config import Settings
from tg_drop_bot.services.frog import validate_init_data
from tg_drop_bot.services.game_page import require_current_game_client
from tg_drop_bot.services.game_runtime import quota, read_game_request

RATE, CHUNK, HORIZON, MAX_TICKS = 30, 60, 240, 3600
Start = Callable[[dict, dict], Awaitable[dict]]
Finish = Callable[[dict, dict], Awaitable[dict]]


def encoded(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def signing_key(settings: Settings) -> bytes:
    return hmac.digest(settings.app_secret_key.encode(), b"local-replay-ticket-v1", "sha256")


def sign_ticket(claims: dict, settings: Settings) -> str:
    head = encoded(b'{"alg":"HS256","typ":"JWT"}')
    body = encoded(json.dumps(claims, separators=(",", ":")).encode())
    signed = f"{head}.{body}"
    return signed + "." + encoded(hmac.digest(signing_key(settings), signed.encode(), "sha256"))


def read_ticket(raw: str, owner: str, settings: Settings, now: float) -> dict:
    if not isinstance(raw, str) or len(raw) > 1600:
        raise ValueError("invalid ticket")
    head, body, signature = raw.split(".")
    expected = encoded(hmac.digest(signing_key(settings), f"{head}.{body}".encode(), "sha256"))
    if not hmac.compare_digest(signature, expected):
        raise ValueError("invalid signature")
    header = json.loads(base64.urlsafe_b64decode(head + "=" * (-len(head) % 4)))
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    if header != {"alg": "HS256", "typ": "JWT"} or claims.get("sub") != owner:
        raise ValueError("invalid binding")
    if (
        claims.get("purpose") != "play"
        or claims.get("v") != __version__
        or not claims["iat"] <= now < claims["exp"]
    ):
        raise ValueError("expired ticket")
    return claims


def local_config(game: dict) -> dict:
    if game.get("game") == "invaders":
        return {
            "kind": "invaders",
            "difficulty": game["difficulty"],
            "aliens": game["aliens"],
            "direction": game["direction"],
        }
    return {
        "kind": "frog",
        "difficulty": game["difficulty"],
        "lanes": game["lanes"],
        "rows": game["rows"],
        "y": game["y"],
        "checkpointRow": game.get("checkpoint_row"),
    }


def validate_actions(kind: str, actions: list, after: int, until: int) -> None:
    if not isinstance(actions, list) or len(actions) > 128:
        raise ValueError("too many actions")
    previous = after
    for action in actions:
        if (
            not isinstance(action, list)
            or not action
            or type(action[0]) is not int
            or not previous < action[0] <= until
        ):
            raise ValueError("invalid action time")
        if kind == "frog":
            if len(action) != 2 or action[1] != "up":
                raise ValueError("invalid frog action")
        elif (
            len(action) != 3
            or type(action[1]) is not int
            or abs(action[1]) > 1
            or type(action[2]) is not bool
        ):
            raise ValueError("invalid control")
        previous = action[0]


class ReplayVerifier:
    def __init__(self) -> None:
        self.slots = asyncio.Semaphore(2)

    async def verify(self, record: dict, until: int) -> dict:
        try:
            await asyncio.wait_for(self.slots.acquire(), 1)
        except TimeoutError:
            raise web.HTTPServiceUnavailable(text="Проверка занята. Повторяем запрос.") from None
        process = None
        try:
            script = Path(__file__).resolve().parents[3] / "frontend" / "replay_verify.mjs"
            process = await asyncio.create_subprocess_exec(
                "node",
                "--max-old-space-size=64",
                str(script),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            payload = {k: record[k] for k in ("config", "grants", "actions")} | {"until": until}
            out, _ = await asyncio.wait_for(process.communicate(json.dumps(payload).encode()), 5)
            if process.returncode or len(out) > 4096:
                raise ValueError("invalid simulation")
            result = json.loads(out)
            if result.get("status") not in ("won", "lost", "expired", "playing"):
                raise ValueError("invalid engine response")
            return result
        except (FileNotFoundError, TimeoutError):
            raise web.HTTPServiceUnavailable(text="Проверка временно недоступна.") from None
        finally:
            if process is not None and process.returncode is None:
                process.kill()
                await process.wait()
            self.slots.release()


def register_local_replay(
    app: web.Application,
    settings: Settings,
    redis: Redis,
    prefix: str,
    start: Start,
    finish: Finish,
    *,
    free: bool,
) -> None:
    if settings.free_game_path != "/test/play" or settings.frog_game_path != "/test/game":
        raise RuntimeError("Local replay experiment is restricted to test paths")
    verifier = ReplayVerifier()

    async def api(request: web.Request) -> web.Response:
        try:
            data = await read_game_request(request)
            user = validate_init_data(data["initData"], settings.bot_token, time.time())
            require_current_game_client(data)
            owner = hmac.new(
                settings.app_secret_key.encode(),
                str(user["id"]).encode(),
                "sha256",
            ).hexdigest()
            await quota(redis, f"localrun:rate:{owner}:{int(time.time()) // 10}", 30, 20)
            async with redis.lock(f"localrun:lock:{owner}", timeout=15, blocking_timeout=2):
                result = await locked(request.match_info["action"], data, user, owner)
            return web.json_response(result, headers={"Cache-Control": "no-store"})
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            raise web.HTTPBadRequest(
                text="Запись игры не прошла проверку. Начните новую партию.",
            ) from None
        except (RedisError, TimeoutError):
            raise web.HTTPServiceUnavailable(text="Сервис занят. Повторяем запрос.") from None

    async def locked(action: str, data: dict, user: dict, owner: str) -> dict:
        now = time.time()
        if action == "start":
            kind, difficulty = data.get("game"), data.get("difficulty")
            gid = data.get("giveaway", 0)
            if (
                kind not in ("frog", "invaders")
                or difficulty not in ("easy", "hard")
                or type(gid) is not int
                or (gid != 0 if free else not 0 < gid < 2**31)
            ):
                raise ValueError("invalid start")
            await quota(redis, f"localrun:start:{owner}:{int(now) // 60}", 20, 120)
            game = await start(data, user)
            now = time.time()
            expiry = min(now + 120, game.get("flow_expires_at", now + 120))
            if expiry <= now:
                raise ValueError("expired flow")
            sid = secrets.token_urlsafe(24)
            claims = {
                "sub": owner,
                "sid": sid,
                "gid": gid,
                "game": kind,
                "difficulty": difficulty,
                "iat": math.floor(now),
                "exp": math.ceil(expiry),
                "v": __version__,
                "free": free,
                "purpose": "play",
            }
            ticket = sign_ticket(claims, settings)
            current = f"localrun:current:{owner}:{gid}"
            old = await redis.get(current)
            if old:
                await redis.delete("localrun:session:" + old)
            record = {
                "owner": owner,
                "claims": claims,
                "issued": now,
                "expires": expiry,
                "config": local_config(game),
                "source": game,
                "actions": [],
                "until": 0,
                "seq": 0,
                "grants": {},
                "current": current,
            }
            grant(record, 0)
            await redis.set("localrun:session:" + sid, json.dumps(record), ex=60)
            await redis.set(current, sid, ex=120)
            return {
                "ticket": ticket,
                "config": record["config"],
                "grants": record["grants"],
                "seq": 0,
                "until": 0,
                "seconds": max(0, expiry - now),
            }
        if action not in ("checkpoint", "finish"):
            raise web.HTTPNotFound()
        claims = read_ticket(data["ticket"], owner, settings, now)
        if claims["free"] != free:
            raise ValueError("wrong route")
        key = "localrun:session:" + claims["sid"]
        raw = await redis.get(key)
        if not raw:
            raise web.HTTPConflict(text="Партия истекла. Начните заново.")
        record = json.loads(raw)
        if (
            record["claims"] != claims
            or record["owner"] != owner
            or await redis.get(record["current"]) != claims["sid"]
            or now >= record["expires"]
        ):
            raise ValueError("replaced or expired session")
        digest = hashlib.sha256(
            json.dumps(
                {k: data.get(k) for k in ("seq", "until", "actions")} | {"action": action},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        seq, until, actions = data.get("seq"), data.get("until"), data.get("actions")
        if type(seq) is not int or type(until) is not int or not isinstance(actions, list):
            raise ValueError("invalid sequence")
        if seq == record["seq"] - 1 and record.get("last_hash") == digest:
            return record["response"]
        if seq != record["seq"] or record.get("done"):
            raise web.HTTPConflict(text="Запись партии уже принята или заменена.")
        elapsed = (now - record["issued"]) * RATE
        if not (record["until"] <= until <= min(MAX_TICKS, elapsed + 15)):
            raise ValueError("fast forward or rollback")
        if until < elapsed - 150:
            raise web.HTTPConflict(text="Партия слишком долго была без связи. Начните заново.")
        validate_actions(claims["game"], actions, record["until"], until)
        if len(record["actions"]) + len(actions) > 2048:
            raise ValueError("action limit")
        # A client cannot supply random events or jump into an unissued future segment.
        if until and str((until - 1) // CHUNK) not in record["grants"]:
            raise ValueError("unissued future")
        record["actions"].extend(actions)
        record.update(until=until, seq=seq + 1, last_hash=digest)
        response = {
            "seq": seq + 1,
            "until": until,
            "verified": False,
            "game": claims["game"],
            "difficulty": claims["difficulty"],
        }
        if action == "finish":
            result = await verifier.verify(record, until)
            record["done"] = True
            response.update(status=result["status"], verified=result["status"] == "won")
            if result["status"] == "won":
                response["receipt"] = sign_ticket(
                    claims
                    | {"purpose": "verified-result", "tick": result["tick"], "verified": True},
                    settings,
                )
            # Registration can only be reached through this freshly calculated server result.
            if result["status"] != "playing":
                response.update(await finish(record, result))
            else:
                response["status"] = "rejected"
        else:
            grant(record, until)
            response["grants"] = record["grants"]
        record["response"] = response
        ttl = max(1, min(15 if record.get("done") else 60, math.ceil(record["expires"] - now)))
        await redis.set(key, json.dumps(record), ex=ttl)
        return response

    def grant(record: dict, until: int) -> None:
        # Bounded lookahead; accepting checkpoint n seals its actions before issuing more seeds.
        maximum = min(MAX_TICKS, until + HORIZON)
        for segment in range(math.ceil(maximum / CHUNK)):
            if str(segment) not in record["grants"]:
                record["grants"][str(segment)] = secrets.randbits(32)

    app.router.add_post(f"{prefix}/replay/{{action}}", api)
