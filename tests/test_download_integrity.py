import asyncio

import pytest

from pyrogram import Client, raw
from pyrogram.errors import DownloadWorkerError, PartialDownloadError
from pyrogram.file_id import FileId, FileType

CHUNK = 1024 * 1024
FILE_SIZE = CHUNK * 3


def make_file_id():
    return FileId(
        file_type=FileType.DOCUMENT,
        dc_id=1,
        media_id=1,
        access_hash=1,
    )


class FakeMediaSession:
    def __init__(self, fail_offsets=()):
        self.fail_offsets = set(fail_offsets)

    async def invoke(self, query, **kwargs):
        if query.offset in self.fail_offsets:
            raise OSError("injected worker failure")
        size = max(0, min(query.limit, FILE_SIZE - query.offset))
        return raw.types.upload.File(
            type=raw.types.storage.FileUnknown(),
            mtime=0,
            bytes=b"x" * size,
        )


def make_client(monkeypatch, session):
    client = Client("download_integrity_test", api_id=1, api_hash="hash", in_memory=True)

    async def fake_pool(dc_id, n):
        return [session]

    monkeypatch.setattr(client, "_get_media_session_pool", fake_pool)
    return client


@pytest.mark.asyncio
async def test_parallel_worker_failure_raises_instead_of_deadlocking(monkeypatch):
    session = FakeMediaSession(fail_offsets={CHUNK})
    client = make_client(monkeypatch, session)

    async def collect():
        async for _ in client.get_file(
            make_file_id(), file_size=FILE_SIZE, chunk_size=CHUNK
        ):
            pass

    with pytest.raises(DownloadWorkerError, match="injected worker failure"):
        await asyncio.wait_for(collect(), timeout=5)

    assert client.download_stats["worker_failures"] == 1

    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_handle_download_does_not_promote_incomplete_file(monkeypatch, tmp_path):
    session = FakeMediaSession(fail_offsets={CHUNK})
    client = make_client(monkeypatch, session)

    with pytest.raises(DownloadWorkerError):
        await client.handle_download(
            (make_file_id(), tmp_path, "partial.bin", False, FILE_SIZE, None, ())
        )

    assert not (tmp_path / "partial.bin").exists()
    assert not (tmp_path / "partial.bin.temp").exists()
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_handle_download_accepts_exact_file(monkeypatch, tmp_path):
    session = FakeMediaSession()
    client = make_client(monkeypatch, session)

    result = await client.handle_download(
        (make_file_id(), tmp_path, "exact.bin", False, FILE_SIZE, None, ())
    )

    assert result == str(tmp_path / "exact.bin")
    assert (tmp_path / "exact.bin").stat().st_size == FILE_SIZE
    stats = client.download_stats
    assert stats["fetched_chunks"] == 3
    assert stats["yielded_chunks"] == 3
    assert stats["byte_budget_total"] == 0
    assert client._media_pool_demand == {}
    client.executor.shutdown(wait=False)


class CountingFakeMediaSession(FakeMediaSession):
    def __init__(self, file_size):
        super().__init__()
        self.file_size = file_size
        self.calls = 0

    async def invoke(self, query, **kwargs):
        self.calls += 1
        size = max(0, min(query.limit, self.file_size - query.offset))
        return raw.types.upload.File(
            type=raw.types.storage.FileUnknown(),
            mtime=0,
            bytes=b"x" * size,
        )


@pytest.mark.asyncio
async def test_parallel_download_readahead_is_bounded(monkeypatch):
    small_chunk = 4096
    file_size = small_chunk * 200
    session = CountingFakeMediaSession(file_size)
    client = make_client(monkeypatch, session)

    stream = client.get_file(
        make_file_id(), file_size=file_size, chunk_size=small_chunk
    )
    first = await stream.__anext__()
    second = await stream.__anext__()
    assert len(first) == len(second) == small_chunk

    await asyncio.sleep(0.2)

    # 200 chunks are available and the fake responds immediately. An
    # unbounded worker pool would request nearly all of them while the
    # consumer is suspended; the mandatory read-ahead budget must cap that
    # close to MAX_READ_AHEAD_CHUNKS (64) plus already consumed chunks.
    assert session.calls <= 70

    await stream.aclose()
    client.executor.shutdown(wait=False)


class HangingFakeMediaSession(CountingFakeMediaSession):
    def __init__(self, file_size, hang_offset):
        super().__init__(file_size)
        self.hang_offset = hang_offset

    async def invoke(self, query, **kwargs):
        self.calls += 1
        if query.offset == self.hang_offset:
            await asyncio.sleep(60)
        size = max(0, min(query.limit, self.file_size - query.offset))
        return raw.types.upload.File(
            type=raw.types.storage.FileUnknown(),
            mtime=0,
            bytes=b"x" * size,
        )


@pytest.mark.asyncio
async def test_parallel_download_close_cancels_workers_promptly(monkeypatch):
    small_chunk = 4096
    file_size = small_chunk * 200
    hang_offset = small_chunk * 20
    session = HangingFakeMediaSession(file_size, hang_offset)
    client = make_client(monkeypatch, session)

    stream = client.get_file(
        make_file_id(), file_size=file_size, chunk_size=small_chunk
    )
    await stream.__anext__()
    await stream.__anext__()
    await asyncio.sleep(0.05)

    await asyncio.wait_for(stream.aclose(), timeout=5)
    client.executor.shutdown(wait=False)



@pytest.mark.asyncio
async def test_handle_download_raises_partial_error_on_short_eof(monkeypatch, tmp_path):
    session = CountingFakeMediaSession(FILE_SIZE - CHUNK)
    client = make_client(monkeypatch, session)

    with pytest.raises(PartialDownloadError, match="download incomplete"):
        await client.handle_download(
            (make_file_id(), tmp_path, "short.bin", False, FILE_SIZE, None, ())
        )

    assert not (tmp_path / "short.bin").exists()
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_download_progress_can_opt_in_to_structured_metadata(monkeypatch):
    session = FakeMediaSession()
    client = make_client(monkeypatch, session)
    reports = []

    async def progress(current, total, metadata):
        reports.append((current, total, metadata))

    progress.wants_transfer_metadata = True

    async for _ in client.get_file(
        make_file_id(),
        file_size=CHUNK,
        chunk_size=CHUNK,
        progress=progress,
    ):
        pass

    assert reports
    assert reports[-1][2]["transfer_type"] == "download"
    assert reports[-1][2]["chunk_size"] == CHUNK
    client.executor.shutdown(wait=False)


class PatternFakeMediaSession:
    def __init__(self, file_size):
        self.file_size = file_size

    async def invoke(self, query, **kwargs):
        size = max(0, min(query.limit, self.file_size - query.offset))
        return raw.types.upload.File(
            type=raw.types.storage.FileUnknown(),
            mtime=0,
            bytes=bytes((query.offset + i) % 251 for i in range(size)),
        )


@pytest.mark.asyncio
async def test_iter_download_exact_range_closes_underlying_stream(monkeypatch):
    small_chunk = 4096
    file_size = small_chunk * 8 + 123
    offset = 1000
    limit = small_chunk + 500
    session = PatternFakeMediaSession(file_size)
    client = make_client(monkeypatch, session)

    received = bytearray()
    async for chunk in client.iter_download(
        make_file_id(),
        offset=offset,
        limit=limit,
        file_size=file_size,
        chunk_size=small_chunk,
    ):
        received.extend(chunk)

    expected = bytes((offset + i) % 251 for i in range(limit))
    assert bytes(received) == expected
    assert client._media_pool_demand == {}
    client.executor.shutdown(wait=False)


@pytest.mark.asyncio
async def test_handle_download_cancellation_closes_stream(monkeypatch, tmp_path):
    client = make_client(monkeypatch, FakeMediaSession())
    closed = False

    async def fake_get_file(*args, **kwargs):
        nonlocal closed
        try:
            yield b"x" * 4096
            await asyncio.sleep(60)
        finally:
            closed = True

    monkeypatch.setattr(client, "get_file", fake_get_file)
    task = asyncio.create_task(
        client.handle_download(
            (make_file_id(), tmp_path, "cancelled.bin", False, FILE_SIZE, None, ())
        )
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert closed
    assert not (tmp_path / "cancelled.bin.temp").exists()
    assert client._media_pool_demand == {}
    client.executor.shutdown(wait=False)
