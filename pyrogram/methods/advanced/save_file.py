#  Pyroblack - Telegram MTProto API Client Library for Python
#  Copyright (C) 2017-2024 Dan <https://github.com/delivrance>
#  Copyright (C) 2024-present eyMarv <https://github.com/eyMarv>
#  Maintainer: irisXDR <https://github.com/irisXDR>
#
#  This file is part of Pyroblack.
#
#  Pyroblack is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Lesser General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Pyroblack is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Lesser General Public License for more details.
#
#  Pyroblack is a continuation fork of Pyrogram <https://github.com/pyrogram/pyrogram>
#
#  You should have received a copy of the GNU Lesser General Public License
#  along with Pyroblack.  If not, see <http://www.gnu.org/licenses/>.

from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
import io
import logging
import math
import os
import sys
import time
from hashlib import md5
from typing import BinaryIO, Callable

import pyrogram
from pyrogram import StopTransmission, raw
from pyrogram.errors import Flood, FloodExhaustedError, RPCError
from pyrogram.session import Session
from pyrogram.streaming import AdaptiveBucket, ReadAhead
from pyrogram.utils import run_sync

log = logging.getLogger(__name__)

PART_SIZE = 512 * 1024
# Upload workers run two in-flight parts per media session (wzgram model): each
# session is a dedicated TCP connection, and per-connection shaping — not CPU —
# is what bounds one link. Throughput scales with session count.
WORKERS_PER_SESSION = 2
POOL_SIZE = 20
MAX_RETRIES = 16
STALL_TIMEOUT = 900
READ_BUFFER = 4 * 1024 * 1024
MAX_BATCH = 4 * 1024 * 1024
PACER_BURST = 16


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


async def _stop_workers(
    queue: asyncio.Queue, workers: list, *, drain: bool = True
) -> list:
    """Retire upload workers with bounded graceful drain and cancellation.

    Happy-path shutdown delivers one sentinel per worker. If the bounded queue
    stays full or a worker is inside a long retry, cancel instead of parking
    the client-wide upload semaphore behind a consumer that no longer exists.
    """
    if not drain:
        for t in workers:
            if not t.done():
                t.cancel()
        try:
            return await asyncio.wait_for(
                asyncio.gather(*workers, return_exceptions=True), timeout=3
            )
        except asyncio.TimeoutError:
            return [None for _ in workers]

    delivered = 0

    for _ in workers:
        if all(t.done() for t in workers):
            break

        try:
            await asyncio.wait_for(queue.put(None), timeout=5)
        except asyncio.TimeoutError:
            break

        delivered += 1

    if delivered < len(workers):
        for t in workers:
            if not t.done():
                t.cancel()

    gather = asyncio.gather(*workers, return_exceptions=True)
    try:
        return await asyncio.wait_for(gather, timeout=10)
    except asyncio.TimeoutError:
        for t in workers:
            if not t.done():
                t.cancel()
        # The cancellation above normally completes immediately. This second
        # short gather also consumes worker exceptions, avoiding both leaks and
        # "exception was never retrieved" noise during shutdown.
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(
                asyncio.gather(*workers, return_exceptions=True), timeout=2
            )
        return [
            t.exception() if t.done() and not t.cancelled() else None
            for t in workers
        ]


class SaveFile:
    def _get_upload_pacer(
        self,
        dc_id: int,
        *,
        is_bot: bool,
        is_premium: bool,
    ) -> AdaptiveBucket:
        """Return the shared account/DC admission bucket for uploads."""
        if is_bot:
            rate = _env_int("PYROBLACK_UPLOAD_RATE_BOT", 32)
            ceiling = _env_int("PYROBLACK_UPLOAD_RATE_CEILING_BOT", 64)
        elif is_premium:
            rate = _env_int("PYROBLACK_UPLOAD_RATE_PREMIUM", 300)
            ceiling = _env_int("PYROBLACK_UPLOAD_RATE_CEILING_PREMIUM", 400)
        else:
            rate = _env_int("PYROBLACK_UPLOAD_RATE_USER", 32)
            ceiling = _env_int("PYROBLACK_UPLOAD_RATE_CEILING_USER", 64)

        pacer = self._upload_pacers.get(dc_id)
        if pacer is None:
            pacer = AdaptiveBucket(
                rate=rate,
                ceiling=max(rate, ceiling),
                burst=PACER_BURST,
                step=1.0,
            )
            self._upload_pacers[dc_id] = pacer
        return pacer

    async def save_file(
        self: pyrogram.Client,
        path: str | BinaryIO,
        file_id: int | None = None,
        file_part: int = 0,
        progress: Callable | None = None,
        progress_args: tuple = (),
    ):
        """Upload a file onto Telegram servers, without actually sending the message to anyone.

        Useful whenever an InputFile type is required.

        .. include:: /_includes/usable-by/users-bots.rst

        Parameters
        ----------
            path (``str`` | ``BinaryIO``):
                The path of the file you want to upload that exists on your local machine or a binary file-like object
                with its attribute ".name" set for in-memory uploads.

            file_id (``int``, *optional*):
                In case a file part expired, pass the file_id and the file_part to retry uploading that specific chunk.

            file_part (``int``, *optional*):
                In case a file part expired, pass the file_id and the file_part to retry uploading that specific chunk.

            progress (``Callable``, *optional*):
                Pass a callback function to view the file transmission progress.
                The function must take *(current, total)* as positional arguments (look at Other Parameters below for a
                detailed description) and will be called back each time a new file chunk has been successfully
                transmitted.

            progress_args (``tuple``, *optional*):
                Extra custom arguments for the progress callback function.

        Returns
        -------
            ``InputFile | InputFileBig``: On success, the uploaded file is returned.

        Raises
        ------
            RPCError: In case of a Telegram RPC error.

        """
        async with self.save_file_semaphore:
            if path is None:
                return None

            async def worker(session) -> None:
                while True:
                    data = await queue.get()

                    if data is None:
                        return

                    try:
                        await _send_part(session, data)
                        _acked[0] += 1
                        self._upload_telemetry["acked_parts"] += 1
                        _pacer.on_success()
                    finally:
                        data = None
                        budget.release()

            async def _send_part(session, data) -> None:
                for attempt in range(MAX_RETRIES):
                    # Idempotent parts may be retried on another pooled lane.
                    # Rotate the primary lane first, then its healthy siblings;
                    # this avoids parking a part behind one restarting socket.
                    lanes = [session] + [s for s in pool if s is not session]
                    healthy = [
                        lane
                        for lane in lanes
                        if lane.is_started.is_set() and not lane._closed
                    ]
                    lane = (healthy or lanes)[attempt % len(healthy or lanes)]

                    try:
                        # MEDIA_WAIT_TIMEOUT gives a loaded lane room to answer;
                        # sleep_threshold=0 surfaces every FloodWait to the
                        # pacer instead of sleeping it away inside invoke.
                        if not await lane.invoke(
                            data,
                            timeout=Session.MEDIA_WAIT_TIMEOUT,
                            sleep_threshold=0,
                        ):
                            raise OSError("part not accepted by the server")
                        break
                    except StopTransmission:
                        raise
                    except (OSError, TimeoutError, RPCError, asyncio.TimeoutError) as e:
                        if (
                            isinstance(e, RPCError)
                            and not isinstance(e, Flood)
                            and not 500 <= (e.CODE or 0) < 600
                        ):
                            raise
                        if attempt == MAX_RETRIES - 1:
                            log.exception(
                                "Upload part failed after %d attempts",
                                MAX_RETRIES,
                            )
                            if isinstance(e, Flood):
                                raise FloodExhaustedError(
                                    f"upload part remained flood-limited after {MAX_RETRIES} attempts"
                                ) from e
                            raise
                        delay = min(2**attempt, 30)
                        if isinstance(e, Flood):
                            if isinstance(e.value, int):
                                delay = min(e.value, 300)
                            _pacer.on_flood()
                            self._upload_telemetry["flood_waits"] += 1
                            if isinstance(e.value, (int, float)):
                                self._upload_telemetry["flood_wait_seconds"] += e.value
                        log.warning(
                            "Retrying upload part (attempt %d/%d): %s",
                            attempt + 1,
                            MAX_RETRIES,
                            str(e)[:120],
                        )
                        await asyncio.sleep(delay)

            async def read_batch():
                batch_size = min(PART_SIZE * n_workers, MAX_BATCH)
                # Reserve one read-ahead slot per part-sized slice of the
                # prefetch before the bytes exist. The reservation is released
                # when the batch is consumed; queued parts keep their own
                # reservations until acknowledgement, so transient overlap is
                # deliberately conservative rather than unaccounted memory.
                reserved_slots = max(1, math.ceil(batch_size / PART_SIZE))
                for _ in range(reserved_slots):
                    await budget.acquire()

                data = await self.loop.run_in_executor(
                    self.executor,
                    fp.read,
                    batch_size,
                )
                used_slots = math.ceil(len(data) / PART_SIZE) if data else 0
                for _ in range(reserved_slots - used_slots):
                    budget.release()
                return data, used_slots

            part_size = PART_SIZE

            if isinstance(path, (str, os.PathLike)):
                fp = open(path, "rb", buffering=READ_BUFFER)
            elif isinstance(path, io.IOBase) and not isinstance(
                path,
                io.TextIOBase,
            ):
                fp = path
            else:
                msg = "Invalid file. Expected a file path as string or a binary (not text) file pointer"
                raise ValueError(
                    msg,
                )

            file_name = getattr(fp, "name", "file.jpg")

            fp.seek(0, os.SEEK_END)
            file_size = fp.tell()
            fp.seek(0)

            if file_size == 0:
                msg = "File size equals to 0 B"
                raise ValueError(msg)

            is_bot = bool(getattr(self.me, "is_bot", False))
            is_premium = bool(getattr(self.me, "is_premium", False))

            file_size_limit_mib = 4000 if is_premium else 2000

            if file_size > file_size_limit_mib * 1024 * 1024:
                msg = f"Can't upload files bigger than {file_size_limit_mib} MiB"
                raise ValueError(
                    msg,
                )

            file_total_parts = math.ceil(file_size / part_size)
            if file_part < 0 or file_part >= file_total_parts:
                msg = (
                    f"file_part must be in range 0..{file_total_parts - 1}, "
                    f"got {file_part}"
                )
                raise ValueError(msg)

            is_big = file_size > 10 * 1024 * 1024

            # Account-scaled pool sizing (wzgram): a session is a TCP
            # connection, and per-link shaping is what more sessions bypass.
            # Bots and free accounts also get an adaptive part-rate pacer —
            # hammering saveFilePart without one just earns FloodWaits, which
            # cost more throughput than the pacer does.
            pool_cap = max(1, math.ceil((file_total_parts - file_part) / 2))
            if is_bot:
                pool_size = min(
                    _env_int("PYROBLACK_UPLOAD_POOL_BOT", 8), POOL_SIZE, pool_cap
                )
            elif is_premium:
                pool_size = min(
                    _env_int("PYROBLACK_UPLOAD_POOL_PREMIUM", 14),
                    POOL_SIZE,
                    pool_cap,
                )
            else:
                pool_size = min(
                    _env_int("PYROBLACK_UPLOAD_POOL_USER", 12), POOL_SIZE, pool_cap
                )

            is_missing_part = file_id is not None
            file_id = file_id or self.rnd_id()
            md5_sum = md5() if not is_big and not is_missing_part else None

            # Reuse the persistent media-session pool instead of building and
            # tearing down sessions per file. This is the core stability +
            # throughput improvement: no per-upload reconnect / InitConnection.
            dc_id = await self.storage.dc_id()
            pool_lease = contextlib.AsyncExitStack()

            try:
                pool_task = await pool_lease.enter_async_context(
                    self._media_pool(dc_id, pool_size)
                )
                pool = await pool_task

                if not pool:
                    msg = f"No media session available for DC {dc_id}"
                    raise OSError(msg)

                _acked = [0]

                n_workers = len(pool) * WORKERS_PER_SESSION
                queue = asyncio.Queue(n_workers)
                budget = ReadAhead(self.read_ahead_slots)
                workers = [
                    self.loop.create_task(worker(pool[i % len(pool)]))
                    for i in range(n_workers)
                ]
            except BaseException:
                await pool_lease.aclose()
                raise

            next_batch_task = None
            _pacer = self._get_upload_pacer(
                dc_id,
                is_bot=is_bot,
                is_premium=is_premium,
            )
            # Every account type is admitted through the shared bucket. Premium
            # gets a higher configured rate/ceiling, not an unpaced bypass.
            _paced = True
            _stalled_since = 0.0
            _last_reported = -1

            async def _report(parts: int) -> None:
                nonlocal _last_reported

                if not progress or parts == _last_reported:
                    return

                _last_reported = parts

                metadata = {
                    "transfer_type": "upload",
                    "bytes_transferred": min(parts * part_size, file_size),
                    "total_size": file_size,
                    "part_size": part_size,
                    "parts_acknowledged": parts,
                    "total_parts": file_total_parts,
                    "queue_size": queue.qsize(),
                    "workers": len(workers),
                    "telemetry": dict(self._upload_telemetry),
                }
                args = (
                    (
                        min(parts * part_size, file_size),
                        file_size,
                        metadata,
                        *progress_args,
                    )
                    if getattr(progress, "wants_transfer_metadata", False)
                    else (min(parts * part_size, file_size), file_size, *progress_args)
                )
                func = functools.partial(progress, *args)

                try:
                    if inspect.iscoroutinefunction(progress):
                        await func()
                    else:
                        await self.loop.run_in_executor(self.executor, func)
                except StopTransmission:
                    raise
                except Exception as e:
                    log.warning(f"Upload progress callback error: {e}")

            try:
                fp.seek(part_size * file_part)
                next_batch_task = self.loop.create_task(read_batch())

                while True:
                    batch, batch_slots = await next_batch_task
                    next_batch_task = self.loop.create_task(read_batch())

                    if not batch:
                        next_batch_task.cancel()
                        if not is_big and not is_missing_part:
                            md5_sum = md5_sum.hexdigest()
                        break

                    async def _check_workers() -> None:
                        for t in workers:
                            # asking a cancelled task for its exception re-raises
                            if t.done() and not t.cancelled():
                                exc = t.exception()
                                if exc is not None:
                                    raise exc

                    await _check_workers()

                    for start in range(0, len(batch), part_size):
                        chunk = batch[start : start + part_size]

                        if is_big:
                            rpc = raw.functions.upload.SaveBigFilePart(
                                file_id=file_id,
                                file_part=file_part,
                                file_total_parts=file_total_parts,
                                bytes=chunk,
                            )
                        else:
                            rpc = raw.functions.upload.SaveFilePart(
                                file_id=file_id,
                                file_part=file_part,
                                bytes=chunk,
                            )

                        if _paced:
                            await _pacer.acquire()

                        await budget.acquire()

                        while True:
                            try:
                                await asyncio.wait_for(queue.put(rpc), timeout=30)
                                self._upload_telemetry["queued_parts"] += 1
                                _stalled_since = 0.0
                                break
                            except asyncio.TimeoutError:
                                await _check_workers()
                                _now = time.monotonic()
                                if _stalled_since == 0.0:
                                    _stalled_since = _now
                                    self._upload_telemetry["queue_full_events"] += 1
                                    log.warning(
                                        "Upload queue full: workers throttled (flood/connection churn), "
                                        "waiting up to %ss",
                                        STALL_TIMEOUT,
                                    )
                                else:
                                    # A server-directed FloodWait cooldown is
                                    # legitimate waiting, not a stuck worker.
                                    # Start the stall clock only after that
                                    # cooldown ends, while keeping a broad
                                    # absolute cap for pathological repeats.
                                    cooldown_end = _pacer.last_flood_at + 300
                                    stall_base = max(_stalled_since, cooldown_end)
                                    absolute = _now - _stalled_since
                                    if (
                                        _now - stall_base > STALL_TIMEOUT
                                        or absolute > STALL_TIMEOUT * 4
                                    ):
                                        msg = (
                                            "Upload stalled: no part completed for "
                                            f"{STALL_TIMEOUT}s outside flood cooldown "
                                            "(workers alive but not draining)"
                                        )
                                        raise TimeoutError(msg)
                                await asyncio.sleep(1)

                        if is_missing_part:
                            next_batch_task.cancel()
                            results = await _stop_workers(queue, workers)
                            for r in results:
                                if isinstance(r, BaseException) and not isinstance(
                                    r,
                                    asyncio.CancelledError,
                                ):
                                    raise r
                            return None

                        if not is_big and not is_missing_part:
                            md5_sum.update(chunk)

                        rpc = None
                        chunk = None
                        file_part += 1

                        # Report what the server actually acknowledged — queued
                        # parts aren't progress, and a stall the user can't see
                        # is how "100 MB/s, 0 parts delivered" happens.
                        await _report(_acked[0])

                    for _ in range(batch_slots):
                        budget.release()
                    batch = None

            except StopTransmission:
                raise
            except Exception as e:
                log.exception(e)
                raise
            else:
                results = await _stop_workers(queue, workers)

                for r in results:
                    if isinstance(r, BaseException) and not isinstance(
                        r,
                        asyncio.CancelledError,
                    ):
                        raise r

                await _report(file_total_parts)

                if is_big:
                    return raw.types.InputFileBig(
                        id=file_id,
                        parts=file_total_parts,
                        name=file_name,
                    )
                return raw.types.InputFile(
                    id=file_id,
                    parts=file_total_parts,
                    name=file_name,
                    md5_checksum=md5_sum,
                )
            finally:
                if next_batch_task is not None and not next_batch_task.done():
                    next_batch_task.cancel()

                # Drain workers so they finish queued parts, but DO NOT stop the
                # sessions — they live in the persistent pool for reuse.
                try:
                    await _stop_workers(
                        queue, workers, drain=sys.exc_info()[0] is None
                    )
                finally:
                    budget.release_all()
                    await pool_lease.aclose()

                    if isinstance(path, (str, os.PathLike)):
                        fp.close()

    async def preload(self, fp, part_size):
        """Pre-read up to *part_size* bytes from *fp* off the event loop.

        Restored for pyroblack <= 2.7.6 compatibility — ``Client.preload`` was a
        public method on the Advanced mixin. The rebased ``save_file`` now reads
        chunks inline, so this helper is unused by the upload path; it is kept
        purely so external callers of ``await client.preload(fp, n)`` still work.
        """
        return await run_sync(fp.read, part_size)
