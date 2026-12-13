import os
import time
from hashlib import sha1

import pytest

from pyrogram import raw
from pyrogram.crypto import aes
from pyrogram.errors import SecurityCheckMismatch
from pyrogram.session import Auth
from pyrogram.session.internals import MsgId


_INITIAL_BACKEND = aes.BACKEND


def dh_answer_for(key: bytes, nonce: bytes) -> raw.types.DhGenOk:
    digest = sha1(nonce + b"\x01" + sha1(key).digest()[:8]).digest()[4:20]
    return raw.types.DhGenOk(
        nonce=1,
        server_nonce=2,
        new_nonce_hash1=int.from_bytes(digest, "little", signed=True),
    )


def test_dh_gen_ok_hash_is_validated():
    key = b"k" * 256
    nonce = b"n" * 32
    answer = dh_answer_for(key, nonce)

    Auth._check_dh_answer(answer, nonce, key, nonce=1, server_nonce=2)

    with pytest.raises(SecurityCheckMismatch):
        Auth._check_dh_answer(answer, nonce, b"x" * 256, nonce=1, server_nonce=2)
    with pytest.raises(SecurityCheckMismatch):
        Auth._check_dh_answer(answer, nonce, key, nonce=3, server_nonce=2)


def test_dh_gen_retry_and_fail_are_rejected_deterministically():
    key = b"k" * 256
    nonce = b"n" * 32

    for answer in (
        raw.types.DhGenRetry(nonce=1, server_nonce=2, new_nonce_hash2=0),
        raw.types.DhGenFail(nonce=1, server_nonce=2, new_nonce_hash3=0),
    ):
        with pytest.raises(SecurityCheckMismatch):
            Auth._check_dh_answer(answer, nonce, key)


def test_msg_id_syncs_to_auth_server_time():
    server_time = time.time() + 42.5
    try:
        MsgId.sync_time(server_time)
        assert abs(MsgId.now() - server_time) < 1.0
    finally:
        MsgId.sync_time(time.time())



def native_tgcrypto_bindings():
    pytest.importorskip("tgcrypto")
    return aes._bind_tgcrypto()

def test_native_and_python_aes_ige_are_equivalent():
    native_encrypt, native_decrypt, *_ = native_tgcrypto_bindings()
    py_encrypt, py_decrypt, *_ = aes._bind_pyaes()
    key = os.urandom(32)
    iv = os.urandom(32)
    data = os.urandom(16 * 17)

    native_cipher = native_encrypt(data, key, iv)
    py_cipher = py_encrypt(data, key, iv)

    assert native_cipher == py_cipher
    assert native_decrypt(native_cipher, key, iv) == data
    assert py_decrypt(py_cipher, key, iv) == data


def test_native_and_python_aes_ctr_are_equivalent():
    _, _, native_ctr_encrypt, native_ctr_decrypt, _ = native_tgcrypto_bindings()
    _, _, py_ctr_encrypt, py_ctr_decrypt, _ = aes._bind_pyaes()
    key = os.urandom(32)
    data = os.urandom(1027)

    initial_iv = os.urandom(16)
    native_iv = bytearray(initial_iv)
    py_iv = bytearray(initial_iv)
    native_state = bytearray(1)
    py_state = bytearray(1)

    native_cipher = bytes(native_ctr_encrypt(data, key, native_iv, native_state))
    py_cipher = bytes(py_ctr_encrypt(data, key, py_iv, py_state))

    assert native_cipher == py_cipher
    assert native_iv == py_iv
    assert native_state == py_state

    out = bytes(
        native_ctr_decrypt(native_cipher, key, bytearray(initial_iv), bytearray(1))
    )
    assert out == data


def teardown_module():
    if _INITIAL_BACKEND == "warpcrypto":
        aes._bind_warpcrypto()
    elif _INITIAL_BACKEND == "tgcrypto":
        aes._bind_tgcrypto()
    else:
        aes._bind_pyaes()
