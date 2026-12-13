from pyrogram import raw, types


def test_stars_status_and_transaction_parser():
    user = raw.types.User(id=123, first_name="Stars")
    transaction = raw.types.StarsTransaction(
        id="tx1",
        amount=raw.types.StarsAmount(amount=7, nanos=500000000),
        date=1_700_000_000,
        peer=raw.types.StarsTransactionPeer(peer=raw.types.PeerUser(user_id=123)),
        title="Payment",
        description="Description",
        bot_payload=b"payload",
        msg_id=44,
        refund=True,
    )
    status = raw.types.payments.StarsStatus(
        balance=raw.types.StarsAmount(amount=10, nanos=0),
        history=[transaction],
        next_offset="next",
        chats=[],
        users=[user],
    )

    parsed = types.StarsStatus._parse(None, status)

    assert parsed.balance.star_count == 10
    assert parsed.balance_amount == 10
    assert parsed.next_offset == "next"
    assert len(parsed.history) == 1
    tx = parsed.history[0]
    assert tx.id == "tx1"
    assert tx.stars == 7.5
    assert tx.peer.id == 123
    assert tx.payload == "payload"
    assert tx.message_id == 44
    assert tx.is_refund is True


def test_input_stars_transaction_write():
    import asyncio

    async def write():
        return await types.InputStarsTransaction(id="tx1", is_refund=True).write()

    raw_tx = asyncio.run(write())
    assert isinstance(raw_tx, raw.types.InputStarsTransaction)
    assert raw_tx.id == "tx1"
    assert raw_tx.refund is True
