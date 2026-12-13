import time

import pytest

from pyrogram import raw
from pyrogram.storage import MongoStorage, RedisStorage
from pyrogram.storage.remote_storage import RemoteStorage


class MemoryRemoteStorage(RemoteStorage):
    def __init__(self, name="remote-test"):
        super().__init__(name)
        self.session = None
        self.peers = {}
        self.username_map = {}
        self.states = {}
        self.version_number = None
        self.upsert_calls = 0

    async def _connect(self):
        pass

    async def _disconnect(self):
        pass

    async def _load_session(self):
        return self.session.copy() if self.session is not None else None

    async def _save_session(self, fields):
        self.session = {**(self.session or {}), **fields}

    async def _upsert_peers(self, rows):
        self.upsert_calls += 1
        for peer_id, access_hash, peer_type, _usernames, phone_number in rows:
            self.peers[peer_id] = (access_hash, peer_type, phone_number, int(time.time()))

    async def _fetch_peer(self, peer_id):
        row = self.peers.get(peer_id)
        return (peer_id, row[0], row[1], row[3]) if row else None

    async def _fetch_peer_by_username(self, username):
        peer_id = self.username_map.get(username)
        return await self._fetch_peer(peer_id) if peer_id is not None else None

    async def _fetch_peer_by_phone(self, phone_number):
        for peer_id, row in self.peers.items():
            if row[2] == phone_number:
                return await self._fetch_peer(peer_id)
        return None

    async def _replace_usernames(self, usernames):
        for peer_id, names in usernames:
            for username, existing in list(self.username_map.items()):
                if existing == peer_id:
                    del self.username_map[username]
            for username in names:
                self.username_map[username] = peer_id

    async def _load_states(self):
        return sorted(self.states.values(), key=lambda state: state[3] or 0)

    async def _save_state(self, state):
        self.states[state[0]] = tuple(state)

    async def _delete_state(self, state_id):
        self.states.pop(state_id, None)

    async def _purge(self, remove_peers):
        self.session = None
        self.states.clear()
        if remove_peers:
            self.peers.clear()
            self.username_map.clear()

    async def _iter_peers(self, limit=None):
        rows = [
            (
                peer_id,
                row[0],
                row[1],
                [u for u, i in self.username_map.items() if i == peer_id],
                row[2],
            )
            for peer_id, row in self.peers.items()
        ]
        return rows[:limit] if limit is not None else rows

    async def _load_version(self):
        return self.version_number

    async def _save_version(self, version):
        self.version_number = version


@pytest.mark.asyncio
async def test_remote_storage_session_peers_usernames_state_and_export():
    storage = MemoryRemoteStorage()
    await storage.open()

    assert await storage.dc_id() == 2
    await storage.dc_id(4)
    await storage.api_id(123)
    await storage.test_mode(False)
    await storage.auth_key(b"x" * 256)
    await storage.user_id(42)
    await storage.is_bot(False)

    session_string = await storage.export_session_string()
    clone = MemoryRemoteStorage("remote-clone")
    await clone.open()
    await clone.load_session_string(session_string)
    assert await clone.dc_id() == 4
    assert await clone.api_id() == 123
    assert await clone.auth_key() == b"x" * 256
    assert await clone.user_id() == 42

    peer = (100, 555, "user", ["example"], "+1555")
    await storage.update_peers([peer])
    first_calls = storage.upsert_calls
    await storage.update_peers([peer])
    assert storage.upsert_calls == first_calls

    assert isinstance(await storage.get_peer_by_id(100), raw.types.InputPeerUser)
    assert isinstance(await storage.get_peer_by_username("example"), raw.types.InputPeerUser)
    assert isinstance(await storage.get_peer_by_phone_number("+1555"), raw.types.InputPeerUser)

    changed_username = (100, 555, "user", ["new-example"], "+1555")
    await storage.update_peers([changed_username])
    assert isinstance(await storage.get_peer_by_username("new-example"), raw.types.InputPeerUser)
    with pytest.raises(KeyError):
        await storage.get_peer_by_username("example")

    await storage.update_state((0, 10, 9, 100, 5))
    assert await storage.update_state() == [(0, 10, 9, 100, 5)]
    await storage.update_state(0)
    assert await storage.update_state() == []

    exported = await storage.export_peers()
    assert exported == [(100, 555, "user", ["new-example"], "+1555")]
    await storage.close()


def test_remote_storage_optional_engine_exports():
    redis_storage = RedisStorage("redis-session", connection=object())
    mongo_storage = MongoStorage("mongo-session", connection=object())
    assert redis_storage.name == "redis-session"
    assert mongo_storage.name == "mongo-session"


@pytest.mark.asyncio
async def test_redis_storage_roundtrip_with_fake_backend():
    fakeredis = pytest.importorskip("fakeredis.aioredis")

    client = fakeredis.FakeRedis()
    storage = RedisStorage("redis-roundtrip", connection=client)
    await storage.open()
    await storage.update_peers([(100, 55, "user", ["redis-user"], "123")])
    await storage.update_state((0, 4, 3, 2, 1))

    assert (await storage.get_peer_by_id(100)).user_id == 100
    assert (await storage.get_peer_by_username("redis-user")).user_id == 100
    assert (await storage.get_peer_by_phone_number("123")).user_id == 100
    assert await storage.update_state() == [(0, 4, 3, 2, 1)]
    assert await storage.export_peers() == [(100, 55, "user", ["redis-user"], "123")]
    await storage.close()


@pytest.mark.asyncio
async def test_mongo_storage_roundtrip_with_fake_backend():
    mongomock_motor = pytest.importorskip("mongomock_motor")

    client = mongomock_motor.AsyncMongoMockClient()
    storage = MongoStorage("mongo-roundtrip", connection=client)
    await storage.open()
    await storage.update_peers([(100, 55, "user", ["mongo-user"], "123")])
    await storage.update_state((0, 4, 3, 2, 1))

    assert (await storage.get_peer_by_id(100)).user_id == 100
    assert (await storage.get_peer_by_username("mongo-user")).user_id == 100
    assert (await storage.get_peer_by_phone_number("123")).user_id == 100
    assert await storage.update_state() == [(0, 4, 3, 2, 1)]
    assert await storage.export_peers() == [(100, 55, "user", ["mongo-user"], "123")]
    await storage.close()


@pytest.mark.asyncio
async def test_remote_backend_warms_hybrid_storage(tmp_path):
    fakeredis = pytest.importorskip("fakeredis.aioredis")
    from pyrogram.storage import HybridStorage

    client = fakeredis.FakeRedis()
    backend = RedisStorage("redis-hybrid-backend", connection=client)
    await backend.open()
    await backend.update_peers([(100, 55, "user", ["warm-user"], "123")])

    hybrid = HybridStorage("redis-hybrid", backend, workdir=tmp_path)
    await hybrid.open()
    try:
        assert (await hybrid.get_peer_by_id(100)).user_id == 100
    finally:
        await hybrid.close()
