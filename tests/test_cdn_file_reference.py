import asyncio
from hashlib import sha256

import pytest

from pyrogram import Client, raw
from pyrogram.errors import CDNFileHashMismatch
from pyrogram.file_id import FileId, FileType


def file_hash(offset, data):
    return raw.types.FileHash(offset=offset, limit=len(data), hash=sha256(data).digest())


def test_cdn_hash_validation_uses_explicit_offsets():
    first = b"abc"
    second = b"defgh"
    base = 8192
    chunk = first + second
    hashes = {
        base: file_hash(base, first),
        base + len(first): file_hash(base + len(first), second),
    }

    Client._validate_cdn_chunk_hashes(chunk, base, hashes)

    tampered = bytearray(chunk)
    tampered[1] ^= 1
    with pytest.raises(CDNFileHashMismatch):
        Client._validate_cdn_chunk_hashes(bytes(tampered), base, hashes)

    missing = dict(hashes)
    del missing[base + len(first)]
    with pytest.raises(CDNFileHashMismatch):
        Client._validate_cdn_chunk_hashes(chunk, base, missing)

    shifted = {
        base + 1 if offset == base else offset: value
        for offset, value in hashes.items()
    }
    with pytest.raises(CDNFileHashMismatch):
        Client._validate_cdn_chunk_hashes(chunk, base, shifted)


@pytest.mark.asyncio
async def test_file_reference_refresh_races_share_one_refresh():
    client = Client("reference_race", api_id=1, api_hash="hash", in_memory=True)
    file_id = FileId(
        file_type=FileType.DOCUMENT,
        dc_id=2,
        media_id=987654321,
        access_hash=123456789,
        file_reference=b"stale",
    )
    calls = 0

    async def refresh():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
        file_id.file_reference = b"fresh"
        return True

    client._register_file_reference_refresher(file_id, refresh)
    stale = file_id.file_reference

    results = await asyncio.gather(
        *[
            client._refresh_file_reference(file_id, stale)
            for _ in range(6)
        ]
    )

    assert results == [True] * 6
    assert calls == 1
    assert file_id.file_reference == b"fresh"
    client.executor.shutdown(wait=False)
