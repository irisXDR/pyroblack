#!/usr/bin/env python3
"""Reproducible local crypto/MTProto microbenchmark.

The benchmark is intentionally synthetic: it measures CPU cost of the exact
crypto and packing primitives used by PyroBlack without claiming end-to-end
Telegram throughput. Run with::

    python benchmarks/crypto_benchmark.py --json
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pyrogram.crypto import aes, mtproto  # noqa: E402


def time_operation(func, *, iterations: int, payload_size: int) -> dict:
    samples = []
    for _ in range(iterations):
        started = time.perf_counter()
        func()
        samples.append(time.perf_counter() - started)
    total = sum(samples)
    return {
        "iterations": iterations,
        "payload_bytes": payload_size,
        "mean_ms": statistics.mean(samples) * 1000,
        "median_ms": statistics.median(samples) * 1000,
        "min_ms": min(samples) * 1000,
        "mib_per_second": (payload_size * iterations / (1024 * 1024)) / total,
    }


def bench_aes(payload: bytes, iterations: int) -> dict:
    key = bytes(range(32))
    iv = bytes(range(32))
    ctr_iv = bytearray(iv[:16])
    state = bytearray(1)

    def ige_roundtrip():
        encrypted = aes.ige256_encrypt(payload, key, iv)
        aes.ige256_decrypt(encrypted, key, iv)

    def ctr_encrypt():
        # Fresh state per invocation measures one-frame cost rather than
        # incorrectly reusing advanced stream state.
        aes.ctr256_encrypt(payload, key, bytearray(ctr_iv), bytearray(state))

    return {
        "ige256_roundtrip": time_operation(
            ige_roundtrip,
            iterations=iterations,
            payload_size=len(payload) * 2,
        ),
        "ctr256_encrypt": time_operation(
            ctr_encrypt,
            iterations=iterations,
            payload_size=len(payload),
        ),
    }


def bench_pack(payload: bytes, iterations: int) -> dict:
    auth_key = sha256(b"pyroblack benchmark auth key").digest() * 8
    auth_key = auth_key[:256]
    auth_key_id = sha256(auth_key).digest()[:8]
    session_id = b"benchsid"

    def pack_one():
        mtproto.pack_serialized(
            1,
            1,
            payload,
            1,
            session_id,
            auth_key,
            auth_key_id,
        )

    return time_operation(
        pack_one,
        iterations=iterations,
        payload_size=len(payload),
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--include-python", action="store_true", help="also benchmark the pure-Python fallback")
    parser.add_argument("--iterations", type=int, default=10)
    parser.add_argument("--size", type=int, default=256 * 1024)
    args = parser.parse_args()

    payload = bytes((i * 31) % 256 for i in range(args.size))
    result = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "backend": aes.BACKEND,
        "native_mtproto": mtproto.HAS_NATIVE_MTPROTO,
        "size_bytes": args.size,
        "measurements": {
            "aes": bench_aes(payload, args.iterations),
            "mtproto_pack_serialized": bench_pack(payload, args.iterations),
        },
    }

    if args.include_python:
        native_funcs = (
            aes.ige256_encrypt,
            aes.ige256_decrypt,
            aes.ctr256_encrypt,
            aes.ctr256_decrypt,
            aes.xor,
        )
        try:
            pure = aes._bind_pyaes()
            (
                aes.ige256_encrypt,
                aes.ige256_decrypt,
                aes.ctr256_encrypt,
                aes.ctr256_decrypt,
                aes.xor,
            ) = pure
            # Pure Python is orders of magnitude slower; keep the benchmark bounded.
            small = payload[: min(len(payload), 16 * 1024)]
            result["measurements"]["pure_python_aes"] = bench_aes(
                small,
                max(1, min(args.iterations, 3)),
            )
        finally:
            (
                aes.ige256_encrypt,
                aes.ige256_decrypt,
                aes.ctr256_encrypt,
                aes.ctr256_decrypt,
                aes.xor,
            ) = native_funcs

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"backend={result['backend']} native_mtproto={result['native_mtproto']}")
        for group, values in result["measurements"].items():
            if group == "mtproto_pack_serialized":
                print(
                    f"{group}: {values['mib_per_second']:.1f} MiB/s "
                    f"mean={values['mean_ms']:.2f}ms"
                )
            else:
                for name, measurement in values.items():
                    print(
                        f"{group}.{name}: {measurement['mib_per_second']:.1f} MiB/s "
                        f"mean={measurement['mean_ms']:.2f}ms"
                    )


if __name__ == "__main__":
    main()
