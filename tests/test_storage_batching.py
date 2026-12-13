import asyncio

import pytest

from pyrogram.storage.sqlite_storage import SQLiteStorage


def peer(i, username):
    return (i, i + 1000, "user", [username], None)


@pytest.mark.asyncio
async def test_cache_writes_coalesce_into_one_transaction(monkeypatch):
    storage = SQLiteStorage("batching", in_memory=True)
    await storage.open()
    calls = 0
    original = storage._flush_cache_writes_impl

    def counting(ops):
        nonlocal calls
        calls += 1
        return original(ops)

    monkeypatch.setattr(storage, "_flush_cache_writes_impl", counting)

    await asyncio.gather(
        *[storage.update_peers([peer(i, f"user{i}")]) for i in range(1, 8)]
    )

    assert calls == 1
    for i in range(1, 8):
        assert await storage.get_peer_by_id(i) is not None
    await storage.close()


@pytest.mark.asyncio
async def test_cache_write_order_is_preserved_in_batch():
    storage = SQLiteStorage("batch_order", in_memory=True)
    await storage.open()

    await asyncio.gather(
        storage.update_peers([(42, 10042, "user", ["first"], None)]),
        storage.update_usernames([(42, ["second"])]),
    )

    peer_row = await storage.get_peer_by_username("second")
    assert peer_row.user_id == 42
    await storage.close()


@pytest.mark.asyncio
async def test_state_writes_do_not_wait_for_cache_batching():
    storage = SQLiteStorage("state_immediate", in_memory=True)
    await storage.open()

    cache_task = asyncio.create_task(
        storage.update_peers([(43, 10043, "user", ["cached"], None)])
    )
    await asyncio.sleep(0)
    await storage.update_state((0, 10, 20, 30, 40))

    assert await storage.update_state() == [(0, 10, 20, 30, 40)]
    await cache_task
    await storage.close()


@pytest.mark.asyncio
async def test_close_flushes_pending_cache_writes():
    storage = SQLiteStorage("close_flush", in_memory=True)
    await storage.open()
    task = asyncio.create_task(
        storage.update_peers([(44, 10044, "user", ["closeflush"], None)])
    )
    await asyncio.sleep(0)
    close_task = asyncio.create_task(storage.close())

    await asyncio.gather(task, close_task)
