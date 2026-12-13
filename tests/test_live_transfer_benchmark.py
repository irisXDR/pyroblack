import importlib.util
from pathlib import Path


def load_benchmark_module():
    path = Path(__file__).parents[1] / "scripts" / "live_transfer_benchmark.py"
    spec = importlib.util.spec_from_file_location("live_transfer_benchmark", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_benchmark_environment_metadata_is_detailed():
    module = load_benchmark_module()
    metadata = module.environment_metadata()

    for key in (
        "commit",
        "python",
        "platform",
        "cpu_count",
        "crypto_backend",
        "native_mtproto",
        "transport",
        "proxy",
        "upload_part_size_bytes",
        "download_chunk_size_bytes",
        "download_pool_size",
        "media_pool_cap",
        "max_read_ahead_chunks",
        "max_concurrent_transmissions",
        "download_budget_bytes",
    ):
        assert key in metadata


def test_benchmark_human_summary(tmp_path):
    module = load_benchmark_module()
    output = tmp_path / "bench.json"
    payload = {
        "environment": {"commit": "abc", "crypto_backend": "tgcrypto"},
        "results": [
            {
                "label": "1.5GiB",
                "upload": {"mib_per_second": 20.0, "seconds": 76.8},
                "download": {"mib_per_second": 8.0, "seconds": 192.0, "exact_match": True},
                "download_stats_delta": {"flood_waits": 2},
            }
        ],
    }

    module.write_human_summary(output, payload)
    summary = (tmp_path / "bench.md").read_text()

    assert "1.5GiB" in summary
    assert "20.000" in summary
    assert "8.000" in summary
    assert "True" in summary
