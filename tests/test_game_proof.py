import asyncio
import copy
import json
import threading
import time
from typing import cast
from unittest.mock import patch

import altcha
import pytest
from redis.asyncio import Redis

from tg_drop_bot.config import Settings
from tg_drop_bot.services.game_proof import GameProof


class ProofRedis:
    def __init__(self):
        self.values = {}
        self.ttls = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, *, nx=False, ex=None):
        if nx and key in self.values:
            return False
        self.values[key] = value
        self.ttls[key] = ex
        return True


async def issued():
    store = ProofRedis()
    proof = GameProof(cast(Redis, store), Settings(APP_SECRET_KEY="synthetic-proof-secret"))
    expiry = time.time() + 120
    challenge = await proof.issue("owner", 42, "session", expiry)
    solved = altcha.solve_challenge(altcha.Challenge.from_dict(challenge), timeout=3)
    assert solved is not None
    solution = solved.to_dict()
    return proof, store, challenge, solution


async def test_real_library_solution_and_identical_retry_are_accepted_once():
    proof, store, challenge, solution = await issued()
    await proof.verify(challenge, solution, "owner", 42, "session", time.time())
    await proof.verify(challenge, solution, "owner", 42, "session", time.time())
    spent = [key for key in store.values if key.startswith("gameproof:spent:")]
    assert len(spent) == 1
    assert 0 < store.ttls[spent[0]] <= 120
    # A caller's reported duration is not proof of work or game duration.
    altered_time = solution | {"time": 0}
    await proof.verify(challenge, altered_time, "owner", 42, "session", time.time())


@pytest.mark.parametrize(
    "attack", [
        "prefix", "owner", "gid", "sid", "scope", "expired", "expiry-change", "params", "counter",
    ],
)
async def test_forgery_binding_and_expiration_are_rejected_without_spending(attack):
    proof, store, challenge, solution = await issued()
    value, answer = copy.deepcopy(challenge), dict(solution)
    owner, gid, sid, now = "owner", 42, "session", time.time()
    if attack == "prefix":
        answer["derivedKey"] = value["parameters"]["keyPrefix"] + "00" * 16
    elif attack == "owner":
        owner = "other"
    elif attack == "gid":
        gid = 43
    elif attack == "sid":
        sid = "another-session"
    elif attack == "scope":
        value["parameters"]["data"]["purpose"] = "free"
    elif attack == "expired":
        now += 121
    elif attack == "expiry-change":
        value["parameters"]["expiresAt"] += 60
    elif attack == "params":
        value["parameters"]["memoryCost"] = 1
    elif attack == "counter":
        answer["counter"] = (answer["counter"] + 1) % 2**32
    with pytest.raises(ValueError):
        await proof.verify(value, answer, owner, gid, sid, now)
    assert not any(key.startswith("gameproof:spent:") for key in store.values)
    await proof.verify(challenge, solution, "owner", 42, "session", time.time())


async def test_parallel_retries_use_one_spent_record_and_do_not_extend_expiration():
    proof, store, challenge, solution = await issued()
    await asyncio.gather(*(
        proof.verify(challenge, solution, "owner", 42, "session", time.time())
        for _ in range(20)
    ))
    spent = [key for key in store.values if key.startswith("gameproof:spent:")]
    assert len(spent) == 1
    ttl = store.ttls[spent[0]]
    await proof.verify(challenge, solution, "owner", 42, "session", time.time() + 10)
    assert store.ttls[spent[0]] == ttl


@pytest.mark.parametrize("counter", [0, 32])
async def test_issue_is_session_bound_and_keeps_hidden_counter_on_server(monkeypatch, counter):
    def boundary(limit):
        assert limit == 33
        return counter

    monkeypatch.setattr("tg_drop_bot.services.game_proof.secrets.randbelow", boundary)
    proof, store, challenge, solution = await issued()
    again = await proof.issue("owner", 42, "session", time.time() + 120)
    assert again == challenge
    assert "counter" not in json.dumps(challenge)
    record = json.loads(store.values["gameproof:issued:session"])
    assert record["counter"] == solution["counter"] == counter
    await proof.verify(challenge, solution, "owner", 42, "session", time.time())
    assert challenge["parameters"]["algorithm"] == "ARGON2ID"
    assert challenge["parameters"]["memoryCost"] == 16384
    with pytest.raises(ValueError):
        await proof.issue("other", 42, "session", time.time() + 120)
    with pytest.raises(ValueError):
        await proof.issue("owner", 0, "free-play", time.time() + 120)
    with pytest.raises(ValueError):
        await proof.issue("owner", 42, "expired", time.time() - 1)


async def test_cancelled_generation_keeps_slot_until_cpu_thread_finishes():
    store = ProofRedis()
    proof = GameProof(cast(Redis, store), Settings(APP_SECRET_KEY="synthetic-proof-secret"))
    started, release = threading.Event(), threading.Event()
    native = altcha.create_challenge

    def delayed(*args, **kwargs):
        started.set()
        if not release.wait(2):
            raise TimeoutError("synthetic generator timeout")
        return native(*args, **kwargs)

    with patch("tg_drop_bot.services.game_proof.altcha.create_challenge", delayed):
        task = asyncio.create_task(proof.issue("owner", 42, "session", time.time() + 120))
        await asyncio.to_thread(started.wait, 1)
        assert started.is_set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert proof.slots.locked()
        release.set()
        for _ in range(100):
            if not proof.slots.locked():
                break
            await asyncio.sleep(0.005)
        assert not proof.slots.locked()
