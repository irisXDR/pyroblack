#!/usr/bin/env python3
"""Opt-in real Telegram large-file transfer benchmark.

Credentials are read only from environment variables. The benchmark writes a
machine-readable JSON result incrementally so partial failures are still
visible. It uploads each generated binary to the user's Saved Messages,
downloads it back, compares SHA-256 exactly, and deletes the Telegram message.

Required environment:
  PYRO_BENCH_API_ID, PYRO_BENCH_API_HASH, PYRO_BENCH_SESSION_STRING
Optional environment:
  PYRO_BENCH_OUTPUT (default /tmp/pyroblack-real-transfer-benchmark.json)
  PYRO_BENCH_WORKDIR (default /tmp/pyroblack-real-transfer-benchmark)
  PYRO_BENCH_SIZES_GIB (default "1.5,3")
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import resource
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pyrogram import Client

CHUNK = 1024 * 1024
RANDOM_BLOCK_SIZE = 64 * 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def generate_payload(path: Path, size: int) -> None:
    if path.exists() and path.stat().st_size == size:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    block = os.urandom(RANDOM_BLOCK_SIZE)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as f:
        remaining = size
        while remaining:
            part = block[: min(len(block), remaining)]
            f.write(part)
            remaining -= len(part)
    tmp.replace(path)


def mib_per_second(size: int, seconds: float) -> float:
    return round(size / (1024 * 1024) / seconds, 3) if seconds > 0 else 0.0


def environment_metadata() -> dict:
    from pyrogram import Client
    from pyrogram.crypto import aes, mtproto

    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[1],
            text=True,
        ).strip()
    except Exception:
        commit = None

    return {
        "commit": commit,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "crypto_backend": aes.BACKEND,
        "native_mtproto": mtproto.HAS_NATIVE_MTPROTO,
        "transport": "TCPAbridged",
        "proxy": False,
        "upload_part_size_bytes": 512 * 1024,
        "download_chunk_size_bytes": 1024 * 1024,
        "download_pool_size": Client.DOWNLOAD_POOL_SIZE,
        "media_pool_cap": Client.MEDIA_POOL_CAP,
        "max_read_ahead_chunks": Client.MAX_READ_AHEAD_CHUNKS,
        "max_concurrent_transmissions": Client.MAX_CONCURRENT_TRANSMISSIONS,
        "download_budget_bytes": 0,
        "payload_random_seed": None,
        "payload_note": "repeating 64 MiB os.urandom block; Telegram transfer bytes are incompressible random data",
        "pid": os.getpid(),
    }


def write_human_summary(output: Path, payload: dict) -> None:
    lines = [
        "# Real Telegram transfer benchmark",
        "",
        f"Commit: `{payload.get('environment', {}).get('commit')}`",
        f"Crypto backend: `{payload.get('environment', {}).get('crypto_backend')}`",
        "",
        "| Size | Upload MiB/s | Upload s | Download MiB/s | Download s | Exact | FloodWaits | FloodWait seconds |",
        "| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for result in payload.get("results", []):
        upload = result.get("upload", {})
        download = result.get("download", {})
        stats = result.get("download_stats_delta", {})
        lines.append(
            "| {label} | {up_s:.3f} | {up_t:.3f} | {dn_s:.3f} | {dn_t:.3f} | {exact} | {flood} | {flood_seconds} |".format(
                label=result.get("label"),
                up_s=upload.get("mib_per_second", 0),
                up_t=upload.get("seconds", 0),
                dn_s=download.get("mib_per_second", 0),
                dn_t=download.get("seconds", 0),
                exact=download.get("exact_match"),
                flood=stats.get("flood_waits", 0),
                flood_seconds=stats.get("flood_wait_seconds", 0),
            )
        )
    lines.append("")
    output.with_suffix(".md").write_text("\n".join(lines))


async def run_one(client: Client, size: int, workdir: Path) -> dict:
    label = f"{size / (1024**3):.1f}GiB"
    source = workdir / f"bench-{label}.bin"
    target = workdir / f"bench-{label}.downloaded.bin"
    generate_payload(source, size)
    source_hash = sha256_file(source)

    progress = {
        "upload_reports": 0,
        "download_reports": 0,
        "last_upload_metadata": None,
        "last_download_metadata": None,
    }

    async def upload_progress(current, total, metadata):
        progress["upload_reports"] += 1
        if current >= progress.get("last_upload_current", -1):
            progress["last_upload_current"] = current
            progress["last_upload_metadata"] = metadata

    upload_progress.wants_transfer_metadata = True

    async def download_progress(current, total, metadata):
        # Download progress notifications are intentionally non-blocking and
        # can complete out of order. Keep the highest-offset report as the
        # final metadata sample instead of letting an older task overwrite it.
        progress["download_reports"] += 1
        if current >= progress.get("last_download_current", -1):
            progress["last_download_current"] = current
            progress["last_download_metadata"] = metadata

    download_progress.wants_transfer_metadata = True

    before_stats = client.download_stats
    before_upload_stats = client.upload_stats
    rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result = {
        "label": label,
        "bytes": size,
        "source_sha256": source_hash,
        "started_unix": time.time(),
    }

    message = None
    try:
        upload_started = time.perf_counter()
        message = await client.send_document(
            "me",
            str(source),
            caption=f"pyroblack real transfer benchmark {label}",
            progress=upload_progress,
        )
        upload_seconds = time.perf_counter() - upload_started
        result["upload"] = {
            "seconds": round(upload_seconds, 3),
            "mib_per_second": mib_per_second(size, upload_seconds),
            "progress_reports": progress["upload_reports"],
            "last_metadata": progress["last_upload_metadata"],
        }

        if target.exists():
            target.unlink()
        download_started = time.perf_counter()
        downloaded = await client.download_media(
            message,
            file_name=str(target),
            progress=download_progress,
        )
        download_seconds = time.perf_counter() - download_started
        downloaded_path = Path(downloaded)
        download_hash = sha256_file(downloaded_path)
        exact = (
            downloaded_path.stat().st_size == size
            and download_hash == source_hash
        )
        result["download"] = {
            "seconds": round(download_seconds, 3),
            "mib_per_second": mib_per_second(size, download_seconds),
            "progress_reports": progress["download_reports"],
            "last_metadata": progress["last_download_metadata"],
            "sha256": download_hash,
            "exact_match": exact,
        }
        result["ok"] = exact
    except Exception as e:
        result["ok"] = False
        result["error_type"] = type(e).__name__
        result["error"] = str(e)[:500]
        result["traceback_tail"] = traceback.format_exc().splitlines()[-8:]
    finally:
        if message is not None:
            try:
                await message.delete()
                result["telegram_message_deleted"] = True
            except Exception as e:
                result["telegram_message_deleted"] = False
                result["delete_error"] = f"{type(e).__name__}: {str(e)[:200]}"
        if target.exists():
            target.unlink()
        if source.exists():
            source.unlink()

    after_stats = client.download_stats
    rss_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["memory"] = {
        "maxrss_before_kib": rss_before,
        "maxrss_after_kib": rss_after,
    }
    result["download_stats_delta"] = {
        key: after_stats.get(key, 0) - before_stats.get(key, 0)
        for key in (
            "fetched_chunks",
            "yielded_chunks",
            "flood_waits",
            "flood_wait_seconds",
            "file_reference_refreshes",
            "worker_failures",
        )
    }
    after_upload_stats = client.upload_stats
    result["upload_stats_delta"] = {
        key: after_upload_stats.get(key, 0) - before_upload_stats.get(key, 0)
        for key in (
            "queued_parts",
            "acked_parts",
            "flood_waits",
            "flood_wait_seconds",
            "queue_full_events",
        )
    }
    result["upload_stats_after"] = after_upload_stats
    result["download_stats_after"] = after_stats
    result["finished_unix"] = time.time()
    return result


async def main() -> int:
    output = Path(os.environ.get("PYRO_BENCH_OUTPUT", "/tmp/pyroblack-real-transfer-benchmark.json"))
    workdir = Path(os.environ.get("PYRO_BENCH_WORKDIR", "/tmp/pyroblack-real-transfer-benchmark"))
    sizes = [int(float(x) * 1024**3) for x in os.environ.get("PYRO_BENCH_SIZES_GIB", "1.5,3").split(",")]

    client = Client(
        "pyroblack-real-transfer-benchmark",
        api_id=int(os.environ["PYRO_BENCH_API_ID"]),
        api_hash=os.environ["PYRO_BENCH_API_HASH"],
        session_string=os.environ["PYRO_BENCH_SESSION_STRING"],
        in_memory=True,
    )
    payload = {
        "benchmark": "real-telegram-transfer",
        "environment": environment_metadata(),
        "sizes_bytes": sizes,
        "results": [],
    }
    output.write_text(json.dumps(payload, indent=2))

    async with client:
        me = await client.get_me()
        payload["account"] = {
            "is_premium": bool(getattr(me, "is_premium", False)),
            "is_bot": bool(getattr(me, "is_bot", False)),
        }
        write_human_summary(output, payload)
        output.write_text(json.dumps(payload, indent=2))
        for size in sizes:
            result = await run_one(client, size, workdir)
            payload["results"].append(result)
            output.write_text(json.dumps(payload, indent=2))

    payload["ok"] = all(r.get("ok") for r in payload["results"])
    write_human_summary(output, payload)
    output.write_text(json.dumps(payload, indent=2))
    print(json.dumps({"ok": payload["ok"], "output": str(output), "summary": str(output.with_suffix(".md"))}))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
