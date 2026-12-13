from types import SimpleNamespace

import pytest

from pyrogram import Client, raw, types
from pyrogram.dispatcher import Dispatcher


@pytest.mark.asyncio
async def test_ephemeral_message_parses_with_receiver_metadata():
    client = Client("ephemeral_parse_test", api_id=1, api_hash="hash", in_memory=True)
    users = {
        1: raw.types.User(id=1, first_name="Sender", usernames=[]),
        2: raw.types.User(id=2, first_name="Receiver", usernames=[]),
    }
    message = raw.types.EphemeralMessage(
        id=10,
        from_id=raw.types.PeerUser(user_id=1),
        peer_id=raw.types.PeerUser(user_id=2),
        receiver_id=2,
        date=1,
        message="secret",
    )

    parsed = await types.Message._parse(client, message, users, {})

    assert parsed.text == "secret"
    assert parsed.is_ephemeral is True
    assert parsed.receiver_id == 2
    assert parsed._raw is message
    client.executor.shutdown(wait=False)


def test_ephemeral_updates_are_registered_with_message_parsers():
    assert raw.types.UpdateNewEphemeralMessage in Dispatcher.NEW_MESSAGE_UPDATES
    assert raw.types.UpdateEditEphemeralMessage in Dispatcher.EDIT_MESSAGE_UPDATES
    assert raw.types.UpdateDeleteEphemeralMessages in Dispatcher.DELETE_MESSAGES_UPDATES


@pytest.mark.asyncio
async def test_send_and_delete_ephemeral_message_rpc_shapes(monkeypatch):
    client = Client("ephemeral_rpc_test", api_id=1, api_hash="hash", in_memory=True)
    calls = []

    async def resolve_peer(value):
        return raw.types.InputUser(user_id=value, access_hash=1)

    async def invoke(query):
        calls.append(query)
        if isinstance(query, raw.functions.ephemeral.DeleteMessage):
            return True
        return SimpleNamespace(updates=[], users=[], chats=[])

    monkeypatch.setattr(client, "resolve_peer", resolve_peer)
    monkeypatch.setattr(client, "invoke", invoke)

    assert await client.send_ephemeral_message(100, 2, "hello") is None
    assert await client.delete_ephemeral_message(100, 2, 10) is True

    send, delete = calls
    assert isinstance(send, raw.functions.ephemeral.SendMessage)
    assert send.receiver_id.user_id == 2
    assert send.message == "hello"
    assert isinstance(delete, raw.functions.ephemeral.DeleteMessage)
    assert delete.id == 10
    client.executor.shutdown(wait=False)



def test_ephemeral_management_surface():
    import pyrogram

    for name in (
        "edit_ephemeral_message_caption",
        "edit_ephemeral_message_media",
        "edit_ephemeral_message_reply_markup",
        "get_ephemeral_callback_answer",
        "get_welcome_messages",
        "delete_welcome_message",
        "delete_all_welcome_messages",
    ):
        assert hasattr(pyrogram.Client, name), name
