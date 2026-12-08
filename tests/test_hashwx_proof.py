"""Ordinary optional-algorithm, byte-format and lifecycle functionality."""

import copy
import hashlib
import json
import struct
import time
from typing import cast

import altcha
import pytest
from aiohttp import web
from redis.asyncio import Redis
from test_game_proof import ProofRedis

from tg_drop_bot.config import Settings
from tg_drop_bot.services import hashwx_proof
from tg_drop_bot.services.game_proof import GameProof
from tg_drop_bot.services.hashwx_proof import ALG_HASHWX, HashWXDeriver, metadata


def isolated_settings(**changes) -> Settings:
    values = {
        "BOT_TOKEN": "123:synthetic", "ADMIN_IDS": "1", "APP_SECRET_KEY": "synthetic-hashwx-key",
        "TELEGRAM_MODE": "webhook", "WEBHOOK_URL": "https://example.test",
        "WEBHOOK_SECRET": "synthetic", "FROG_GAME_ENABLED": True,
        "FROG_LIVE_TRANSPORT_ENABLED": True, "FROG_MODE_SELECTION_ENABLED": True,
        "CAPTCHA_GAME_SELECTION_ENABLED": True, "FREE_GAME_ENABLED": True,
        "FREE_GAME_SELECTION_ENABLED": True, "FREE_GAME_PATH": "/test/play",
        "FROG_GAME_PATH": "/test/game", "PARTICIPATION_QUEUE_ENABLED": True,
        "LOCAL_GAME_EXPERIMENT_ENABLED": True, "LOCAL_GAME_PROOF_ENABLED": True,
        "LOCAL_GAME_PROOF_ALGORITHM": "hashwx",
    }
    return Settings.model_validate(values | changes)


class SyntheticLibrary:
    """An in-process C API fixture, so the default test suite needs no native build."""

    def __init__(self):
        self.contexts = {}
        self.freed = []
        self.types = []
        self.makes = []
        self.next_context = 1

    def hashwx_alloc(self, kind):
        self.types.append(kind)
        context = self.next_context
        self.next_context += 1
        self.contexts[context] = None
        return context

    def hashwx_make(self, context, seed):
        self.contexts[context] = bytes(seed)
        self.makes.append(bytes(seed))

    def hashwx_exec(self, context, counter):
        # A deterministic fixture, deliberately distinct from the real primitive.
        value = hashlib.blake2b(
            self.contexts[context] + struct.pack("<Q", counter), digest_size=8,
        ).digest()
        return int.from_bytes(value, "little")

    def hashwx_free(self, context):
        del self.contexts[context]
        self.freed.append(context)


def parameters():
    return altcha.ChallengeParameters(
        algorithm=ALG_HASHWX, cost=1, key_length=32, key_prefix="00",
        nonce="4f229a3dc0b2dd5d64b3ab53adcc4c61", salt="8116ae3fd63f50c137326169e0b683fe",
        data={"purpose": "game-proof"} | metadata(),
    )


def test_hashwx_is_opt_in_and_keeps_all_existing_isolation_requirements():
    assert Settings().local_game_proof_algorithm == "argon2id"
    isolated_settings().validate_runtime()
    with pytest.raises(RuntimeError, match="LOCAL_GAME_PROOF_ENABLED"):
        isolated_settings(LOCAL_GAME_PROOF_ENABLED=False).validate_runtime()
    with pytest.raises(RuntimeError, match="isolated local game"):
        isolated_settings(LOCAL_GAME_EXPERIMENT_ENABLED=False).validate_runtime()
    with pytest.raises(RuntimeError, match="isolated test routes"):
        isolated_settings(FROG_GAME_PATH="/game").validate_runtime()


async def test_default_argon_generation_never_loads_optional_native_library(monkeypatch):
    def unavailable():
        raise AssertionError("Default Argon2id must not load HashWX")

    monkeypatch.setattr(hashwx_proof, "_load_library", unavailable)
    proof = GameProof(cast(Redis, ProofRedis()), Settings(APP_SECRET_KEY="synthetic-default-key"))
    challenge = await proof.issue("owner", 42, "argon-session", time.time() + 120)
    assert challenge["parameters"]["algorithm"] == "ARGON2ID"
    assert "adapterVersion" not in challenge["parameters"]["data"]


async def test_hashwx_uses_official_signatures_and_retries_without_native_verification(monkeypatch):
    library = SyntheticLibrary()
    monkeypatch.setattr(hashwx_proof, "_load_library", lambda: library)
    monkeypatch.setattr("tg_drop_bot.services.game_proof.secrets.randbelow", lambda limit: 3)
    store = ProofRedis()
    proof = GameProof(cast(Redis, store), isolated_settings())
    expiry = time.time() + 120
    challenge = await proof.issue("owner", 42, "hashwx-session", expiry)
    p = challenge["parameters"]
    assert p["algorithm"] == ALG_HASHWX
    assert p["data"] == proof.binding("owner", 42, "hashwx-session")
    assert "memoryCost" not in p and "parallelism" not in p
    assert "counter" not in json.dumps(challenge)
    assert library.types == [0] and library.freed == [1] and not library.contexts
    with HashWXDeriver() as deriver:
        solved = altcha.solve_challenge(
            altcha.Challenge.from_dict(challenge), deriver.derive, timeout=1,
        )
    assert solved is not None and solved.counter == 3
    assert library.types == [0, 0] and library.freed == [1, 2] and not library.contexts

    def unexpected_native():
        raise AssertionError("Cached issuance and HMAC verification must not load native code")

    monkeypatch.setattr(hashwx_proof, "_load_library", unexpected_native)
    assert await proof.issue("owner", 42, "hashwx-session", expiry) == challenge
    await proof.verify(challenge, solved.to_dict(), "owner", 42, "hashwx-session", time.time())
    await proof.verify(challenge, solved.to_dict(), "owner", 42, "hashwx-session", time.time())
    assert len([key for key in store.values if key.startswith("gameproof:spent:")]) == 1
    with pytest.raises(ValueError):
        await proof.verify(challenge, solved.to_dict() | {"counter": 2},
                           "owner", 42, "hashwx-session", time.time())
    changed = copy.deepcopy(challenge)
    changed["parameters"]["data"]["adapterVersion"] = True
    with pytest.raises(ValueError):
        await proof.verify(changed, solved.to_dict(), "owner", 42, "hashwx-session", time.time())
    record = json.loads(store.values["gameproof:issued:hashwx-session"])
    record["challenge"] = changed
    store.values["gameproof:issued:hashwx-session"] = json.dumps(record)
    with pytest.raises(ValueError):
        await proof.issue("owner", 42, "hashwx-session", expiry)


async def test_unavailable_optional_library_is_a_safe_retryable_error(monkeypatch):
    def unavailable():
        raise hashwx_proof.HashwxUnavailable("synthetic loader failure with private file details")

    monkeypatch.setattr(hashwx_proof, "_load_library", unavailable)
    store = ProofRedis()
    proof = GameProof(cast(Redis, store), isolated_settings())
    expiry = time.time() + 120
    with pytest.raises(web.HTTPServiceUnavailable) as failure:
        await proof.issue("owner", 42, "temporarily-unavailable", expiry)
    assert failure.value.text == "Фоновая проверка временно недоступна. Повторяем запрос."
    assert "private" not in failure.value.text
    assert not proof.slots.locked()
    assert not store.values
    library = SyntheticLibrary()
    monkeypatch.setattr(hashwx_proof, "_load_library", lambda: library)
    resumed = await proof.issue("owner", 42, "temporarily-unavailable", expiry)
    assert resumed["parameters"]["algorithm"] == ALG_HASHWX
    assert not library.contexts


def test_interpreted_context_has_a_fixed_byte_protocol_and_is_freed_on_error(monkeypatch):
    library = SyntheticLibrary()
    monkeypatch.setattr(hashwx_proof, "_load_library", lambda: library)
    p = parameters()
    salt = bytes.fromhex(p.salt)
    password = bytes.fromhex(p.nonce) + struct.pack(">I", 1024)
    with HashWXDeriver() as deriver:
        value = deriver.derive(p, salt, password)
        assert len(value) == 32
        # Frozen native/JS fixture seed; independent of this adapter implementation.
        assert library.makes == [bytes.fromhex(
            "33cf813f5514fd0e7814a220cf2ae416975fc2a318a9805f1a7faf26c4b48095",
        )]
        deriver.derive(p, salt, bytes.fromhex(p.nonce) + struct.pack(">I", 1025))
        assert len(library.makes) == 1
    assert not library.contexts and library.freed == [1]
    with pytest.raises(ValueError, match="counter limit"), HashWXDeriver() as deriver:
        deriver.derive(p, salt, bytes.fromhex(p.nonce) + struct.pack(">I", 65536))
    assert not library.contexts and library.freed == [1, 2]


@pytest.mark.skipif(
    not hashwx_proof.native_library_path().is_file(),
    reason="Нативная библиотека HashWX не собрана для этой платформы",
)
def test_real_interpreted_adapter_matches_frozen_python_js_browser_vector():
    p = parameters()
    with HashWXDeriver() as deriver:
        value = deriver.derive(
            p, bytes.fromhex(p.salt), bytes.fromhex(p.nonce) + struct.pack(">I", 1024),
        )
    assert value.hex() == "8cedd0ae5c653dcc70e123ff8fec8c30398b370e99fca8643195cd2c2a3fb940"
    assert deriver.context is None
