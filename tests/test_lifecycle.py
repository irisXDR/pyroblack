import asyncio

import pytest

from pyrogram import Client


def test_client_constructed_before_asyncio_run_uses_running_loop():
    client = Client("loop_binding_test", api_id=1, api_hash="hash", in_memory=True)

    async def check():
        assert client.loop is asyncio.get_running_loop()

    asyncio.run(check())
    client.executor.shutdown(wait=False)


def test_handler_registration_before_loop_starts_is_synchronous():
    client = Client("early_handler_test", api_id=1, api_hash="hash", in_memory=True)
    handler = object()

    client.add_handler(handler, 3)

    assert handler in client.dispatcher.groups[3]
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_initialize_does_not_start_watchdog_when_updates_disabled(monkeypatch):
    client = Client(
        "no_updates_watchdog_test",
        api_id=1,
        api_hash="hash",
        in_memory=True,
        no_updates=True,
    )
    client.is_connected = True

    async def start_dispatcher():
        return None

    monkeypatch.setattr(client, "load_plugins", lambda: None)
    monkeypatch.setattr(client.dispatcher, "start", start_dispatcher)

    await client.initialize()

    assert client.is_initialized
    assert client.updates_watchdog_task is None
    assert client.media_pool_reaper_task is not None

    client.media_pool_reaper_task.cancel()
    try:
        await client.media_pool_reaper_task
    except asyncio.CancelledError:
        pass
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_dispatcher_stop_can_preserve_handlers_for_restart():
    client = Client("preserve_handlers_test", api_id=1, api_hash="hash", in_memory=True)
    handler = object()
    client.dispatcher.groups[4] = [handler]

    await client.dispatcher.stop(clear_handlers=False)
    assert client.dispatcher.groups[4] == [handler]

    await client.dispatcher.stop(clear_handlers=True)
    assert 4 not in client.dispatcher.groups
    client.executor.shutdown(wait=False)
