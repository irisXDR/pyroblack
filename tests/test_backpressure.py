import asyncio
import gc

import pytest

from pyrogram import Client
from pyrogram.session import Session
from pyrogram.utils import run_in_background


@pytest.mark.asyncio
async def test_dispatcher_queue_is_bounded_and_drops_without_workers():
    client = Client("backpressure_test", api_id=1, api_hash="hash", in_memory=True)

    assert client.dispatcher.updates_queue.maxsize == 256

    for _ in range(client.dispatcher.updates_queue.maxsize):
        assert await client.dispatcher.enqueue_update(object(), {}, {})

    assert not await client.dispatcher.enqueue_update(object(), {}, {})
    assert client.dispatcher.stats["enqueued_updates"] == 256
    assert client.dispatcher.stats["dropped_updates"] == 1
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_session_update_ingestion_is_bounded(monkeypatch):
    client = Client("session_backpressure_test", api_id=1, api_hash="hash", in_memory=True)
    gate = asyncio.Event()

    async def blocked_handle_updates(_body):
        await gate.wait()

    monkeypatch.setattr(client, "handle_updates", blocked_handle_updates)
    session = Session(client, 1, b"x" * 256, False)

    for _ in range(Session.MAX_PENDING_UPDATES):
        session._schedule_update(object())
    await asyncio.sleep(0)

    assert session._pending_updates == Session.MAX_PENDING_UPDATES

    session._schedule_update(object())
    assert session._dropped_updates == 1

    gate.set()
    deadline = asyncio.get_running_loop().time() + 2
    while session._pending_updates and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)

    assert session._pending_updates == 0
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_run_in_background_holds_task_until_completion():
    completed = False

    async def job():
        nonlocal completed
        await asyncio.sleep(0.02)
        completed = True

    task = run_in_background(job(), asyncio.get_running_loop())
    del task
    gc.collect()
    await asyncio.sleep(0.05)

    assert completed
