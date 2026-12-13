import pytest

from pyrogram import Client, raw, utils


def make_client(name):
    return Client(name, api_id=1, api_hash="hash", in_memory=True)


async def close_client(client):
    await client.storage.close()
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_update_state_does_not_regress_pts_or_qts():
    client = make_client("update_state_regression")
    await client.storage.open()

    await client._save_update_state((0, 10, 7, 100, 5))
    await client._save_update_state((0, 8, 9, 101, 6))

    assert await client.storage.update_state() == [(0, 10, 9, 101, 6)]
    await close_client(client)


@pytest.mark.asyncio
async def test_batch_state_commits_after_updates_are_accepted(monkeypatch):
    client = make_client("update_state_ordering")
    await client.storage.open()
    events = []

    async def enqueue(update, users, chats):
        events.append(("enqueue", type(update).__name__))
        return True

    monkeypatch.setattr(client.dispatcher, "enqueue_update", enqueue)

    original_save = client._save_update_state

    async def save(state):
        events.append(("save", state))
        await original_save(state)

    monkeypatch.setattr(client, "_save_update_state", save)

    updates = raw.types.Updates(
        updates=[
            raw.types.UpdateDeleteMessages(messages=[1], pts=5, pts_count=1),
            raw.types.UpdateBotStopped(user_id=1, date=100, stopped=True, qts=9),
        ],
        users=[],
        chats=[],
        date=100,
        seq=10,
    )

    await client.handle_updates(updates)

    assert [event[0] for event in events] == ["enqueue", "enqueue", "save"]
    assert await client.storage.update_state() == [(0, 5, 9, 100, 10)]
    await close_client(client)


@pytest.mark.asyncio
async def test_dropped_batch_update_does_not_commit_state(monkeypatch):
    client = make_client("update_state_drop")
    await client.storage.open()

    async def enqueue(update, users, chats):
        return False

    monkeypatch.setattr(client.dispatcher, "enqueue_update", enqueue)

    await client.handle_updates(
        raw.types.Updates(
            updates=[raw.types.UpdateDeleteMessages(messages=[1], pts=5, pts_count=1)],
            users=[],
            chats=[],
            date=100,
            seq=10,
        )
    )

    assert await client.storage.update_state() == []
    await close_client(client)


@pytest.mark.asyncio
async def test_too_long_updates_trigger_recovery(monkeypatch):
    client = make_client("update_too_long")
    await client.storage.open()
    calls = []

    def recover(key, pts):
        calls.append((key, pts))

    monkeypatch.setattr(client, "_recover_too_long", recover)

    await client.handle_updates(raw.types.UpdatesTooLong())
    assert calls == [(0, None)]

    calls.clear()
    channel_id = 123
    await client.handle_updates(
        raw.types.Updates(
            updates=[raw.types.UpdateChannelTooLong(channel_id=channel_id, pts=44)],
            users=[],
            chats=[],
            date=100,
            seq=10,
        )
    )
    assert calls == [(utils.get_channel_id(channel_id), 44)]
    await close_client(client)


@pytest.mark.asyncio
async def test_recover_gaps_uses_stored_qts(monkeypatch):
    client = make_client("recover_gaps_qts")
    await client.storage.open()
    await client._save_update_state((0, 5, 9, 50, 3))
    requests = []

    async def invoke(query, **kwargs):
        requests.append(query)
        return raw.types.updates.DifferenceEmpty(date=60, seq=4)

    monkeypatch.setattr(client, "invoke", invoke)

    assert await client.recover_gaps() == (0, 0)
    assert len(requests) == 1
    assert isinstance(requests[0], raw.functions.updates.GetDifference)
    assert requests[0].pts == 5
    assert requests[0].qts == 9
    await close_client(client)


@pytest.mark.asyncio
async def test_short_message_difference_uses_stored_qts(monkeypatch):
    client = make_client("short_message_qts")
    await client.storage.open()
    await client._save_update_state((0, 10, 9, 100, 5))
    requests = []

    async def invoke(query, **kwargs):
        requests.append(query)
        return raw.types.updates.DifferenceEmpty(date=101, seq=6)

    monkeypatch.setattr(client, "invoke", invoke)

    await client.handle_updates(
        raw.types.UpdateShortMessage(
            id=1,
            user_id=1,
            message="x",
            pts=11,
            pts_count=1,
            date=101,
        )
    )

    assert len(requests) == 1
    assert isinstance(requests[0], raw.functions.updates.GetDifference)
    assert requests[0].qts == 9
    assert await client.storage.update_state() == [(0, 11, 9, 101, 5)]
    await close_client(client)
