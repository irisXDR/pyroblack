from types import SimpleNamespace

import pytest

from pyrogram import Client, raw


@pytest.mark.asyncio
async def test_delete_scheduled_messages_uses_peer_and_ids(monkeypatch):
    client = Client("scheduled_methods_delete", api_id=1, api_hash="hash", in_memory=True)
    calls = []

    async def resolve_peer(chat_id):
        assert chat_id == "chat"
        return SimpleNamespace(write=lambda: b"peer")

    async def invoke(query):
        calls.append(query)
        return SimpleNamespace(
            updates=[raw.types.UpdateDeleteScheduledMessages(peer=raw.types.PeerChannel(channel_id=1), messages=[1])]
        )

    monkeypatch.setattr(client, "resolve_peer", resolve_peer)
    monkeypatch.setattr(client, "invoke", invoke)

    assert await client.delete_scheduled_messages("chat", [1, 2]) is True
    assert isinstance(calls[0], raw.functions.messages.DeleteScheduledMessages)
    assert calls[0].id == [1, 2]
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_send_scheduled_messages_normalizes_single_id(monkeypatch):
    client = Client("scheduled_methods_send", api_id=1, api_hash="hash", in_memory=True)
    calls = []

    async def resolve_peer(chat_id):
        return SimpleNamespace(write=lambda: b"peer")

    async def invoke(query):
        calls.append(query)
        return SimpleNamespace(updates=[], users=[], chats=[])

    monkeypatch.setattr(client, "resolve_peer", resolve_peer)
    monkeypatch.setattr(client, "invoke", invoke)

    assert await client.send_scheduled_messages("chat", 7) is None
    assert isinstance(calls[0], raw.functions.messages.SendScheduledMessages)
    assert calls[0].id == [7]
    client.executor.shutdown(wait=False)
