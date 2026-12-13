import asyncio

import pytest

from pyrogram.media_pool import MediaPoolLease
from pyrogram.tasks import BackgroundTasks


@pytest.mark.asyncio
async def test_background_tasks_tracks_success_failure_and_cancellation():
    owner = BackgroundTasks("test")

    async def success():
        return 1

    async def failure():
        raise RuntimeError("boom")

    done = owner.create(success())
    failed = owner.create(failure())
    await asyncio.gather(done, failed, return_exceptions=True)

    assert owner.created_count == 2
    assert owner.failed_count == 1
    assert owner.pending_count == 0

    blocker = owner.create(asyncio.sleep(60))
    assert owner.pending_count == 1
    await owner.cancel_all(timeout=1)
    assert blocker.cancelled()
    assert owner.cancelled_count == 1
    assert owner.pending_count == 0


@pytest.mark.asyncio
async def test_media_pool_lease_releases_demand_exactly_once():
    class Client:
        MEDIA_POOL_CAP = 4

        def __init__(self):
            self._media_pool_demand = {}
            self.requests = []

        async def _get_media_session_pool(self, dc_id, n):
            self.requests.append((dc_id, n))
            return [object()]

    client = Client()
    lease = MediaPoolLease(client, 2, 3)
    task = await lease.__aenter__()
    assert client._media_pool_demand == {2: 3}
    assert await task
    await lease.__aexit__(None, None, None)
    await lease.__aexit__(None, None, None)
    assert client._media_pool_demand == {}
    assert client.requests == [(2, 3)]
