import sqlite3
from pathlib import Path

import pytest

from pyrogram.errors import StorageLockConflictError
from pyrogram.storage.sqlite_storage import SQLiteStorage


@pytest.mark.asyncio
async def test_file_session_has_fail_fast_cross_process_lock(tmp_path):
    first = SQLiteStorage("locked", workdir=tmp_path)
    await first.open()

    second = SQLiteStorage("locked", workdir=tmp_path)
    with pytest.raises(StorageLockConflictError, match="already in use"):
        await second.open()

    await first.close()

    third = SQLiteStorage("locked", workdir=tmp_path)
    await third.open()
    await third.close()


@pytest.mark.asyncio
async def test_server_endpoint_is_persisted(tmp_path):
    storage = SQLiteStorage("endpoint", workdir=tmp_path)
    await storage.open()
    await storage.server_address("149.154.167.51")
    await storage.port(443)
    await storage.close()

    reopened = SQLiteStorage("endpoint", workdir=tmp_path)
    await reopened.open()
    assert await reopened.server_address() == "149.154.167.51"
    assert await reopened.port() == 443
    await reopened.close()


@pytest.mark.asyncio
async def test_open_does_not_unconditionally_vacuum(tmp_path, monkeypatch):
    def fail_vacuum(self):
        raise AssertionError("VACUUM must not run during normal open")

    monkeypatch.setattr(SQLiteStorage, "_vacuum", fail_vacuum)
    storage = SQLiteStorage("no_vacuum", workdir=tmp_path)
    await storage.open()
    await storage.close()


@pytest.mark.asyncio
async def test_storage_rejects_live_cross_loop_use(tmp_path):
    import asyncio
    import threading

    storage = SQLiteStorage("cross_loop", workdir=tmp_path)
    ready = threading.Event()
    release = threading.Event()
    errors = []

    async def open_in_first_loop():
        try:
            await storage.open()
            ready.set()
            await asyncio.to_thread(release.wait)
            await storage.close()
        except Exception as e:
            errors.append(e)

    thread = threading.Thread(
        target=lambda: asyncio.run(open_in_first_loop()), daemon=True
    )
    thread.start()
    assert ready.wait(timeout=5)

    with pytest.raises(RuntimeError, match="different running event loop"):
        _ = storage.loop

    release.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert not errors
