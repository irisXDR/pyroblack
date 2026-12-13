import pytest

from pyrogram.streaming import RequestGate

@pytest.mark.asyncio
async def test_request_gate_coalesces_concurrent_flood_episode():
    gate = RequestGate(8, cooldown_s=30)

    await gate.acquire()
    await gate.release(flood=True)
    first_slots = gate.slots

    await gate.acquire()
    await gate.release(flood=True)

    assert first_slots == 4
    assert gate.slots == 4


@pytest.mark.asyncio
async def test_request_gate_latency_pressure_does_not_collapse_parallelism():
    gate = RequestGate(8, cooldown_s=30)

    for _ in range(7):
        await gate.acquire()
        await gate.release(pressure=True)

    assert gate.slots == 8
