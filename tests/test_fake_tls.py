import asyncio
import hashlib
import hmac

import pytest

from pyrogram.crypto import faketls
from pyrogram.connection.transport.tcp.faketls_records import (
    CHANGE_CIPHER_SPEC,
    FakeTlsRecords,
)


def test_fake_tls_hello_shape_and_authentic_server_hello():
    secret = b"k" * 16
    hello = faketls.build_client_hello(
        domain="example.com",
        secret=secret,
        unix_time=1_700_000_000,
    )

    assert hello.record[:3] == b"\x16\x03\x01"
    assert len(hello.random) == 32

    server_random = bytes(32)
    prefix = b"\x16\x03\x03"
    body = b"\x02" + bytes(31) + server_random + bytes(64)
    record = prefix + len(body).to_bytes(2, "big") + body
    # server_hello_is_authentic reads the random field at bytes 11:43, so build
    # the response with enough handshake prefix bytes before that field.
    response = record[:11] + server_random + record[11:]
    zeroed = response[:11] + bytes(32) + response[43:]
    digest = hmac.new(secret, hello.random + zeroed, hashlib.sha256).digest()
    response = response[:11] + digest + response[43:]

    assert faketls.server_hello_is_authentic(
        response,
        secret=secret,
        client_random=hello.random,
    )
    assert not faketls.server_hello_is_authentic(
        response,
        secret=b"wrong" * 4,
        client_random=hello.random,
    )


@pytest.mark.asyncio
async def test_fake_tls_records_wrap_prologue_and_reassemble():
    chunks = []

    async def read_exactly(length):
        await asyncio.sleep(0)
        if not chunks:
            return None
        current = chunks.pop(0)
        assert len(current) == length
        return current

    records = FakeTlsRecords(read_exactly, prologue=b"H" * 64)
    wire = records.wrap(b"payload")

    assert wire.startswith(CHANGE_CIPHER_SPEC)
    # The first record payload carries the obfuscated2 prologue plus data.
    first_len = int.from_bytes(wire[9:11], "big")
    assert first_len == 64 + len("payload")

    record = b"\x17\x03\x03" + len(b"abcdef").to_bytes(2, "big") + b"abcdef"
    chunks[:] = [record[:5], record[5:]]
    assert await records.recv(3) == b"abc"
    assert await records.recv(3) == b"def"
