import asyncio

import pytest

from pyrogram.storage import HybridStorage, MemoryStorage, SQLiteStorage


@pytest.mark.asyncio
async def test_hybrid_storage_mirrors_critical_and_cache_writes(tmp_path):
    backend = MemoryStorage("backend-test")
    storage = HybridStorage("hybrid-test", backend, workdir=tmp_path)
    await storage.open()
    try:
        await storage.dc_id(4)
        await storage.auth_key(b"a" * 256)
        assert await backend.dc_id() == 4
        assert await backend.auth_key() == b"a" * 256

        state = (1, 10, 11, 12, 13)
        await storage.update_state(state)
        assert await backend.update_state() == [state]

        peers = [(123, 456, "user", ["hybriduser"], "")]
        await storage.update_peers(peers)
        for _ in range(50):
            try:
                await backend.get_peer_by_id(123)
                break
            except KeyError:
                await asyncio.sleep(0.01)
        else:
            raise AssertionError("backend peer mirror did not arrive")

        assert (await storage.get_peer_by_id(123)).user_id == 123
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_hybrid_storage_hydrates_local_cache_from_backend(tmp_path):
    backend = SQLiteStorage("backend-hydrate-test", workdir=tmp_path)
    await backend.open()
    await backend.dc_id(2)
    await backend.auth_key(b"b" * 256)
    await backend.close()

    storage = HybridStorage("hybrid-hydrate-test", backend, workdir=tmp_path)
    await storage.open()
    try:
        assert await storage.dc_id() == 2
        assert await storage.auth_key() == b"b" * 256
    finally:
        await storage.close()
