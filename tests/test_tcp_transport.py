import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from struct import pack

import pytest

from pyrogram.connection.transport.tcp.tcp import TCP
from pyrogram.connection.transport.tcp.tcp_abridged_o import TCPAbridgedO
from pyrogram.connection.transport.tcp.tcp_intermediate import TCPIntermediate
from pyrogram.crypto import aes


@pytest.mark.asyncio
async def test_obfuscated_concurrent_sends_form_one_continuous_ctr_stream():
    executor = ThreadPoolExecutor(max_workers=4)
    transport = TCPAbridgedO(False, {}, crypto_executor=executor)
    key = os.urandom(32)
    iv = bytearray(os.urandom(16))
    state = bytearray(1)
    decrypt_iv = bytearray(iv)
    decrypt_state = bytearray(state)
    transport.encrypt = (key, iv, state)

    written = []

    async def capture(data):
        written.append(bytes(data))

    transport._send_unlocked = capture

    payloads = [
        bytes([index % 251]) * (length * 4)
        for index, length in enumerate((3, 31, 8, 64, 17, 44, 5, 96), 1)
    ]

    await asyncio.gather(*(transport.send(payload) for payload in payloads))

    ciphertext = b"".join(written)
    plaintext = bytes(
        aes.ctr256_decrypt(ciphertext, key, decrypt_iv, decrypt_state)
    )

    decoded = []
    pos = 0
    while pos < len(plaintext):
        if plaintext[pos] == 0x7F:
            size = int.from_bytes(plaintext[pos + 1 : pos + 4], "little") * 4
            pos += 4
        else:
            size = plaintext[pos] * 4
            pos += 1
        decoded.append(plaintext[pos : pos + size])
        pos += size

    assert pos == len(plaintext)
    assert sorted(decoded) == sorted(payloads)

    executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_intermediate_recv_rejects_oversized_frame(monkeypatch):
    transport = TCPIntermediate(False, {})
    responses = [pack("<i", TCP.MAX_FRAME_SIZE + 4)]

    async def fake_recv(self, length=0):
        return responses.pop(0)

    monkeypatch.setattr(TCP, "recv", fake_recv)

    with pytest.raises(OSError, match="invalid MTProto frame size"):
        await transport.recv()

    transport.crypto_executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_transport_send_rejects_oversized_frame():
    transport = TCPIntermediate(False, {})

    with pytest.raises(ValueError, match="frame too large"):
        await transport.send(b"x" * (TCP.MAX_FRAME_SIZE + 4))

    transport.crypto_executor.shutdown(wait=False)
