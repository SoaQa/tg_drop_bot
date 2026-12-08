"""Test-only local gameplay with server-signed sessions and authoritative replay."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import math
import re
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
from tg_drop_bot.services.game_admission import GameAdmission
from tg_drop_bot.services.game_page import require_current_game_client
from tg_drop_bot.services.game_proof import GameProof
from tg_drop_bot.services.game_runtime import quota, read_game_request

RATE, CHUNK, HORIZON, MAX_TICKS = 30, 60, 240, 3600
Start = Callable[[dict, dict], Awaitable[dict]]
Finish = Callable[[dict, dict], Awaitable[dict]]


def new_wire() -> dict:
    return {
        "nonce": secrets.token_urlsafe(24),
        "codes": secrets.SystemRandom().sample(range(1, 65536), 5),
    }


def decode_frame(data: dict, record: dict) -> list:
    wire = record["wire"]
    nonce, frame = data.get("nonce"), data.get("frame")
    if (
        "actions" in data or not isinstance(nonce, str)
        or not hmac.compare_digest(nonce, wire["nonce"])
        or not isinstance(frame, str) or len(frame) > 12000
    ):
        raise ValueError("invalid frame binding")
    try:
        values = json.loads(base64.b64decode(frame, validate=True))
    except (ValueError, UnicodeError) as error:
        raise ValueError("invalid frame encoding") from error
    if not isinstance(values, list) or len(values) > 128:
        raise ValueError("invalid frame shape")
    codes = wire["codes"]
    actions = []
    for value in values:
        if not isinstance(value, list) or any(type(v) is not int for v in value):
            raise ValueError("invalid frame value")
        if record["claims"]["game"] == "frog":
            if len(value) != 2 or value[1] != codes[0]:
                raise ValueError("invalid jump code")
            actions.append([value[0], "up"])
        else:
            if (len(value) != 3 or value[1] not in codes[1:4]
                    or value[2] not in (codes[0], codes[4])):
                raise ValueError("invalid control code")
            actions.append([value[0], codes.index(value[1]) - 2, value[2] == codes[4]])
    return actions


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


VERIFIER = web.AppKey("local_replay_verifier", ReplayVerifier)
WORK_PROOF = web.AppKey("local_game_work_proof", GameProof)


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
    if VERIFIER not in app:
        app[VERIFIER] = ReplayVerifier()
    verifier = app[VERIFIER]
    admission = GameAdmission(redis)
    if settings.local_game_proof_enabled and WORK_PROOF not in app:
        app[WORK_PROOF] = GameProof(redis, settings)

    async def finalize(record: dict, result: dict, response: dict, now: float) -> None:
        # Seal an already checked outcome before a database/queue callback. A
        # temporary callback failure must not make a late retry replay inputs.
        record.update(done=True, finalizing_result=result, response=response)
        await redis.set("localrun:session:" + record["claims"]["sid"], json.dumps(record),
                        ex=max(1, math.ceil(record["expires"] - now)))
        await complete_finalization(record, now)

    async def complete_finalization(record: dict, now: float) -> None:
        result, response = record["finalizing_result"], record["response"]
        claims = record["claims"]
        response.update(status=result["status"], verified=result["status"] == "won")
        if result["status"] == "won":
            if not free:
                record["cohort"] = await admission.observe(
                    record["owner"], claims["gid"], claims["game"], record["actions"], now,
                )
            response["receipt"] = sign_ticket(
                claims | {"purpose": "verified-result", "tick": result["tick"], "verified": True},
                settings,
            )
        # Only an authoritative game result and, when enabled, its verified
        # account/session-bound work proof can reach registration.
        if result["status"] != "playing":
            response.update(await finish(record, result))
        else:
            response["status"] = "rejected"
        record.pop("finalizing_result")
        record.pop("pending_result", None)
        await redis.set("localrun:session:" + claims["sid"], json.dumps(record),
                        ex=max(1, min(15, math.ceil(record["expires"] - now))))

    async def check_work(record: dict, data: dict, now: float) -> None:
        claims = record["claims"]
        await app[WORK_PROOF].verify(
            record["proof_challenge"], data["proof"], record["owner"],
            claims["gid"], claims["sid"], now,
        )
        record["proof_accepted"] = True

    async def complete_game_check(record: dict, now: float) -> None:
        response = record["response"]
        result = await verifier.verify(record, record["until"])
        record.pop("checking_result")
        if result["status"] == "won" and record["claims"].get("work"):
            if record.get("proof_accepted"):
                await finalize(record, result, response, now)
                return
            record["pending_result"] = result
            record["wire"] = new_wire()
            response.update(status="proof-pending", wire=record["wire"])
            await redis.set("localrun:session:" + record["claims"]["sid"], json.dumps(record),
                            ex=max(1, math.ceil(record["expires"] - now)))
        else:
            await finalize(record, result, response, now)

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

    async def start_reply(record: dict, now: float) -> dict:
        claims = record["claims"]
        if (
            claims["v"] != __version__ or now >= record["expires"]
            or record["seq"] != 0 or record["until"] != 0 or record["actions"]
            or any(record.get(k) for k in (
                "done", "checking_result", "pending_result", "finalizing_result",
            ))
            or await redis.get(record["current"]) != claims["sid"]
        ):
            raise web.HTTPConflict(text="Партия уже начата или заменена. Начните заново.")
        source = record["source"]
        if (not free and source.get("local_token")
                and await redis.get(f"frog:current:{source['user']['id']}")
                != source["local_token"]):
            raise web.HTTPConflict(text="Партия заменена в другом окне.")
        if claims["work"] and "proof_challenge" not in record:
            record["proof_challenge"] = await app[WORK_PROOF].issue(
                record["owner"], claims["gid"], claims["sid"], record["expires"],
            )
        now = time.time()
        if now >= record["expires"]:
            raise web.HTTPConflict(text="Время партии истекло. Начните заново.")
        # A lost start response must not consume gameplay time or a second hard
        # attempt. Only an unplayed sequence can rebase; absolute expiry stays fixed.
        record["issued"] = now
        record["source"].update(started=now, checked=now)
        await redis.set("localrun:session:" + claims["sid"], json.dumps(record),
                        ex=max(1, min(60, math.ceil(record["expires"] - now))))
        response = {
            "ticket": sign_ticket(claims, settings), "config": record["config"],
            "grants": record["grants"], "seq": 0, "until": 0,
            "seconds": record["expires"] - now, "wire": record["wire"],
        }
        if "proof_challenge" in record:
            response["proof"] = record["proof_challenge"]
        return response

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
            request_id = data.get("requestId")
            if request_id is not None and (
                not isinstance(request_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", request_id)
            ):
                raise ValueError("invalid start request identifier")
            intent = f"localrun:request:{owner}:{request_id}" if request_id else None
            previous_sid = await redis.get(intent) if intent else None
            if previous_sid:
                raw = await redis.get("localrun:session:" + previous_sid)
                if not raw:
                    raise web.HTTPConflict(text="Партия истекла. Начните заново.")
                record = json.loads(raw)
                claims = record["claims"]
                if (
                    record["owner"] != owner or claims["sid"] != previous_sid
                    or claims["gid"] != gid or claims["free"] != free
                    or claims["game"] != kind or claims["difficulty"] != difficulty
                ):
                    raise web.HTTPConflict(text="Этот запуск уже использован для другой партии.")
                return await start_reply(record, now)
            await admission.acquire(owner, "free" if free else "raffle")
            game = await start(data, user)
            now = time.time()
            expiry = min(now + 120, game.get("flow_expires_at", now + 120),
                         game.get("local_expires_at", now + 120))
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
                "work": settings.local_game_proof_enabled and not free,
            }
            current = f"localrun:current:{owner}:{gid}"
            old = await redis.get(current)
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
                "wire": new_wire(),
            }
            grant(record, 0)
            # Save the intent before optional CPU work. A transient failure there
            # resumes the same source game, nonce and challenge on the next retry.
            ttl = max(1, math.ceil(expiry - now))
            async with redis.pipeline(transaction=True) as pipe:
                pipe.set("localrun:session:" + sid, json.dumps(record), ex=min(60, ttl))
                pipe.set(current, sid, ex=ttl)
                if intent:
                    pipe.set(intent, sid, ex=ttl)
                if old:
                    pipe.delete("localrun:session:" + old)
                await pipe.execute()
            return await start_reply(record, now)
        if action not in ("checkpoint", "finish", "prove"):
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
                {k: data.get(k) for k in (
                    "seq", "until", "nonce", "frame", "actions", "opened", "proof",
                )}
                | {"action": action},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        seq, until = data.get("seq"), data.get("until")
        if type(seq) is not int or type(until) is not int:
            raise ValueError("invalid sequence")
        if seq == record["seq"] - 1 and record.get("last_hash") == digest:
            if record.get("checking_result"):
                await complete_game_check(record, now)
            elif record.get("finalizing_result"):
                await complete_finalization(record, now)
            return record["response"]
        if seq != record["seq"] or record.get("done"):
            raise web.HTTPConflict(text="Запись партии уже принята или заменена.")
        if action == "prove":
            if (
                not record.get("pending_result") or not claims.get("work")
                or until != record["until"] or "frame" in data or "actions" in data
                or not isinstance(data.get("nonce"), str)
                or not hmac.compare_digest(data["nonce"], record["wire"]["nonce"])
            ):
                raise ValueError("no sealed game awaiting work proof")
            await check_work(record, data, now)
            response = {"seq": seq + 1, "until": until, "game": claims["game"],
                        "difficulty": claims["difficulty"]}
            record.update(seq=seq + 1, last_hash=digest)
            await finalize(record, record["pending_result"], response, now)
            return response
        if record.get("pending_result"):
            raise web.HTTPConflict(text="Игра завершена. Ожидается фоновая проверка.")
        if record.get("checking_result"):
            raise web.HTTPConflict(text="Результат партии ещё проверяется.")
        actions = decode_frame(data, record)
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
        # A client claim is a weak diagnostic signal, never proof of humanity.
        record["client_opened"] = record.get("client_opened", False) or data.get("opened") is True
        record.update(until=until, seq=seq + 1, last_hash=digest)
        response = {
            "seq": seq + 1,
            "until": until,
            "verified": False,
            "game": claims["game"],
            "difficulty": claims["difficulty"],
        }
        if (claims.get("work") and not record.get("proof_accepted")
                and data.get("proof") is not None):
            await check_work(record, data, now)
        if record.get("proof_accepted"):
            response["proofAccepted"] = True
        if action == "finish":
            record.update(checking_result=True, response=response)
            await redis.set(key, json.dumps(record),
                            ex=max(1, math.ceil(record["expires"] - now)))
            await complete_game_check(record, now)
        else:
            grant(record, until)
            response["grants"] = record["grants"]
            record["wire"] = new_wire()
            response["wire"] = record["wire"]
        record["response"] = response
        maximum = (120 if record.get("pending_result") or record.get("checking_result")
                   else 15 if record.get("done") else 60)
        ttl = max(1, min(maximum, math.ceil(record["expires"] - now)))
        await redis.set(key, json.dumps(record), ex=ttl)
        return response

    def grant(record: dict, until: int) -> None:
        # Bounded lookahead; accepting checkpoint n seals its actions before issuing more seeds.
        maximum = min(MAX_TICKS, until + HORIZON)
        for segment in range(math.ceil(maximum / CHUNK)):
            if str(segment) not in record["grants"]:
                record["grants"][str(segment)] = secrets.randbits(32)

    app.router.add_post(f"{prefix}/replay/{{action}}", api)
