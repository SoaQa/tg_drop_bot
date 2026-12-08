"""Versioned HashWX/SHA256 adapter for optional isolated work proofs.

This composition is not a built-in HashWX KDF or an attestation of a human.
Only issuance uses the native library. Verification uses the signed-key HMAC.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import struct
import sys
from functools import lru_cache
from pathlib import Path
from types import TracebackType

import altcha

ALG_HASHWX = "HASHWX-SHA256/1"
HASHWX_VERSION = 1
MAX_COUNTER = 65_535
BUCKET_SIZE = 65_536
KEY_BYTES = 32
COST = 1
SEED_DOMAIN = b"hashwx-altcha/v1/seed\0"
KEY_DOMAIN = b"hashwx-altcha/v1/key\0"
LIBRARY_PATH = Path(__file__).resolve().parents[1] / "native" / (
    "hashwx.dll" if os.name == "nt" else "libhashwx.so"
)


class HashwxUnavailable(RuntimeError):
    """The selected native backend cannot currently issue a proof."""


def native_library_path() -> Path:
    return LIBRARY_PATH


@lru_cache(maxsize=1)
def _load_library() -> ctypes.CDLL:
    """Load only when this algorithm is selected, never for default Argon2id."""
    path = native_library_path()
    try:
        if os.name != "nt" and not sys.platform.startswith("linux"):
            raise OSError("Unsupported native platform")
        if sys.platform == "win32":
            with os.add_dll_directory(str(path.parent)):
                library = ctypes.CDLL(str(path))
        else:
            library = ctypes.CDLL(str(path))
        library.hashwx_alloc.argtypes = [ctypes.c_int]
        library.hashwx_alloc.restype = ctypes.c_void_p
        library.hashwx_make.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8)]
        library.hashwx_make.restype = None
        library.hashwx_exec.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        library.hashwx_exec.restype = ctypes.c_uint64
        library.hashwx_free.argtypes = [ctypes.c_void_p]
        library.hashwx_free.restype = None
    except (OSError, AttributeError) as error:
        raise HashwxUnavailable("Не удалось загрузить нативную библиотеку HashWX") from error
    return library


def metadata() -> dict[str, int]:
    return {"adapterVersion": HASHWX_VERSION, "maxCounter": MAX_COUNTER, "bucketSize": BUCKET_SIZE}


class HashWXDeriver:
    """One interpreted native context per job, released by its context manager."""

    def __init__(self) -> None:
        self.library = _load_library()
        # Server issuance derives only one key; no executable JIT mapping is needed.
        try:
            self.context: int | None = self.library.hashwx_alloc(0)
        except (OSError, ctypes.ArgumentError) as error:
            raise HashwxUnavailable("Не удалось создать интерпретатор HashWX") from error
        if not self.context or self.context == ctypes.c_void_p(-1).value:
            self.context = None
            raise HashwxUnavailable("Не удалось создать интерпретатор HashWX")
        self.material: tuple[bytes, bytes, int] | None = None

    def __enter__(self) -> HashWXDeriver:
        return self

    def __exit__(
        self, _kind: type[BaseException] | None, _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        if self.context is not None:
            try:
                self.library.hashwx_free(self.context)
            except (OSError, ctypes.ArgumentError) as error:
                raise HashwxUnavailable("Не удалось освободить контекст HashWX") from error
            finally:
                self.context = None

    def derive(
        self, parameters: altcha.ChallengeParameters, salt: bytes, password: bytes,
    ) -> bytes:
        data = parameters.data
        if (
            self.context is None or parameters.algorithm != ALG_HASHWX
            or type(parameters.cost) is not int or parameters.cost != COST
            or type(parameters.key_length) is not int or parameters.key_length != KEY_BYTES
            or parameters.memory_cost is not None or parameters.parallelism is not None
            or not isinstance(data, dict)
            or any(type(data.get(k)) is not int or data[k] != v for k, v in metadata().items())
            or len(salt) != 16 or len(password) != 20
        ):
            raise ValueError("unsupported HashWX work-proof parameters")
        nonce, counter_bytes = password[:16], password[16:]
        if nonce.hex() != parameters.nonce or salt.hex() != parameters.salt:
            raise ValueError("HashWX work-proof nonce or salt mismatch")
        counter = struct.unpack(">I", counter_bytes)[0]
        if counter > MAX_COUNTER:
            raise ValueError("HashWX work-proof counter limit exceeded")
        bucket = counter // BUCKET_SIZE
        material = (salt, nonce, bucket)
        if material != self.material:
            seed = hashlib.sha256(
                SEED_DOMAIN + salt + nonce + struct.pack(">I", bucket),
            ).digest()
            try:
                self.library.hashwx_make(
                    self.context, (ctypes.c_uint8 * KEY_BYTES).from_buffer_copy(seed),
                )
            except (OSError, ctypes.ArgumentError) as error:
                raise HashwxUnavailable("Не удалось подготовить проверку HashWX") from error
            self.material = material
        try:
            value = self.library.hashwx_exec(self.context, counter)
        except (OSError, ctypes.ArgumentError) as error:
            raise HashwxUnavailable("Не удалось выполнить проверку HashWX") from error
        return hashlib.sha256(
            KEY_DOMAIN + salt + nonce + counter_bytes + struct.pack("<Q", value),
        ).digest()
