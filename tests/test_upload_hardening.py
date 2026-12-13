import asyncio
import contextlib
import time
from types import SimpleNamespace

import pytest

from pyrogram import Client, raw


class FakeUploadSession:
    def __init__(self, delay=0):
        self.delay = delay
        self.calls = []
        self.is_started = asyncio.Event()
        self.is_started.set()
        self._closed = False

    async def invoke(self, query, **kwargs):
        self.calls.append(query)
        if self.delay:
            await asyncio.sleep(self.delay)
        return True


def make_client(name):
    client = Client(name, api_id=1, api_hash="hash", in_memory=True)
    client.me = SimpleNamespace(is_bot=False, is_premium=False)
    return client


def install_fake_pool(monkeypatch, client, sessions):
    async def dc_id():
        return 1

    @contextlib.asynccontextmanager
    async def fake_media_pool(dc, n):
        async def result():
            return sessions

        yield result()

    monkeypatch.setattr(client.storage, "dc_id", dc_id)
    monkeypatch.setattr(client, "_media_pool", fake_media_pool)


@pytest.mark.asyncio
async def test_save_file_uploads_all_parts_with_persistent_pool(monkeypatch, tmp_path):
    client = make_client("upload_success")
    session = FakeUploadSession()
    install_fake_pool(monkeypatch, client, [session])
    path = tmp_path / "upload.bin"
    payload = b"x" * (512 * 1024 + 10)
    path.write_bytes(payload)

    result = await client.save_file(path)

    assert isinstance(result, raw.types.InputFile)
    assert result.parts == 2
    assert len(session.calls) == 2
    assert [call.file_part for call in session.calls] == [0, 1]
    stats = client.upload_stats
    assert stats["queued_parts"] == 2
    assert stats["acked_parts"] == 2
    assert stats["flood_waits"] == 0
    assert 1 in stats["dc_pacers"]
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_save_file_rejects_out_of_range_file_part(tmp_path):
    client = make_client("upload_part_validation")
    path = tmp_path / "upload.bin"
    path.write_bytes(b"x" * (512 * 1024 + 10))

    with pytest.raises(ValueError, match="file_part must be in range"):
        await client.save_file(path, file_id=123, file_part=2)

    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_upload_cancellation_cancels_workers_promptly(monkeypatch, tmp_path):
    client = make_client("upload_cancel")
    session = FakeUploadSession(delay=60)
    install_fake_pool(monkeypatch, client, [session])
    path = tmp_path / "upload.bin"
    path.write_bytes(b"x" * (500 * 1024))

    task = asyncio.create_task(client.save_file(path))
    deadline = time.monotonic() + 2
    while not session.calls and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    assert session.calls

    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert time.monotonic() - started < 5
    client.executor.shutdown(wait=False)


def test_upload_pacer_is_shared_and_premium_is_paced():
    client = make_client("upload_pacer")

    first = client._get_upload_pacer(1, is_bot=False, is_premium=True)
    second = client._get_upload_pacer(1, is_bot=False, is_premium=True)

    assert first is second
    assert first.rate == 300
    assert first._ceiling == 400
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_upload_prefetch_memory_is_accounted_and_released(monkeypatch, tmp_path):
    client = make_client("upload_budget")
    session = FakeUploadSession(delay=0.05)
    install_fake_pool(monkeypatch, client, [session])
    path = tmp_path / "upload.bin"
    path.write_bytes(b"x" * (512 * 1024 * 3))

    initial_slots = client.read_ahead_slots._value
    task = asyncio.create_task(client.save_file(path))
    deadline = time.monotonic() + 2
    while not session.calls and time.monotonic() < deadline:
        await asyncio.sleep(0.01)

    assert session.calls
    assert client.read_ahead_slots._value < initial_slots

    result = await task
    assert result.parts == 3
    assert client.read_ahead_slots._value == initial_slots
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_upload_progress_can_opt_in_to_structured_metadata(monkeypatch, tmp_path):
    client = make_client("upload_progress_meta")
    session = FakeUploadSession()
    install_fake_pool(monkeypatch, client, [session])
    path = tmp_path / "upload.bin"
    path.write_bytes(b"x" * (512 * 1024 + 10))
    reports = []

    async def progress(current, total, metadata):
        reports.append((current, total, metadata))

    progress.wants_transfer_metadata = True
    result = await client.save_file(path, progress=progress)

    assert result.parts == 2
    assert reports
    final = reports[-1][2]
    assert final["transfer_type"] == "upload"
    assert final["total_parts"] == 2
    assert final["telemetry"]["acked_parts"] == 2
    client.executor.shutdown(wait=False)
