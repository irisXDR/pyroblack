import pytest

from pyrogram import raw, types
from pyrogram.dispatcher import Dispatcher
from pyrogram.handlers import (
    SharedWidgetQueryHandler,
    TonWalletStateHandler,
    WidgetQueryHandler,
)


def test_widget_and_wallet_update_parser_registration():
    assert Dispatcher.TON_WALLET_STATE_UPDATES == (raw.types.UpdateWalletState,)
    assert Dispatcher.WIDGET_QUERY_UPDATES == (
        raw.types.UpdateBotWidgetQuery,
        raw.types.UpdateInlineBotWidgetQuery,
    )
    assert Dispatcher.SHARED_WIDGET_QUERY_UPDATES == (
        raw.types.UpdateBotWidgetCopyQuery,
    )
    assert TonWalletStateHandler is not None
    assert WidgetQueryHandler is not None
    assert SharedWidgetQueryHandler is not None


@pytest.mark.asyncio
async def test_shared_widget_query_parser():
    wallet = raw.types.UserWallet(
        address="UQwallet",
        balance=42,
        public_key=b"k" * 32,
        state_init=b"state",
    )
    update = raw.types.UpdateBotWidgetCopyQuery(
        query_id=99,
        query_type=raw.types.WidgetQueryTypeSentTransaction(
            wallet=wallet,
            msg_hash="abc",
        ),
        user_id=123,
        data=b"payload",
        widget_id=77,
    )
    user = raw.types.User(id=123, first_name="Widget")

    parsed = await types.SharedWidgetQuery._parse(
        None, update, {123: user}, {}
    )

    assert parsed.id == "99"
    assert parsed.widget_id == "77"
    assert parsed.data == "payload"
    assert parsed.from_user.id == 123
    assert parsed.type.wallet.address == "UQwallet"
    assert parsed.type.wallet.amount == "42"
    assert parsed.type.wallet.public_key == (b"k" * 32).hex()
    assert parsed.type.msg_hash == "abc"


def test_area_position_and_ton_nft_card_types_exist():
    assert hasattr(types, "AreaPosition")
    assert hasattr(types, "TonNft")
    assert hasattr(types, "TonNftAttribute")
    assert hasattr(types, "TonWalletCard")
    assert hasattr(types, "TonWalletCardSticker")
