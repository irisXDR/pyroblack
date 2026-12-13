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
