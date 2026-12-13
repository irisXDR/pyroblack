from pyrogram import raw, types


def test_ton_wallet_state_parser():
    state = types.TonWalletState._parse(
        raw.types.WalletState(
            address="UQtest",
            public_key=b"k" * 32,
            balance=123456789,
            backup_enabled=True,
            can_export_phrase=False,
            can_enable_backup=False,
        )
    )

    assert state.wallet_address == "UQtest"
    assert state.public_key == b"k" * 32
    assert state.gram_amount == 123456789
    assert state.is_backup_enabled is True
    assert state.can_export_phrase is False


def test_empty_ton_wallet_state_parser():
    state = types.TonWalletState._parse(raw.types.WalletStateEmpty(creating=True))
    assert state.is_being_created is True
    assert state.wallet_address is None


def test_wallet_raw_surface_and_replacement_shape():
    proof = raw.types.WalletOwnershipProof(timestamp=123, signature=b"sig")
    replacement = raw.types.InputWalletImported(
        public_key=b"k" * 32,
        proof=proof,
        anchor_public_key=b"a" * 32,
    )
    query = raw.functions.wallet.ReplaceWallet(wallet=replacement, password=None)

    assert isinstance(query.wallet, raw.types.InputWalletImported)
    assert query.wallet.proof.timestamp == 123
    assert raw.functions.wallet.GetState.ID is not None
    assert raw.functions.wallet.GetUserAddresses.ID is not None
