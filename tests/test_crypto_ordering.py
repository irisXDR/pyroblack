import pytest



def test_explicit_crypto_backend_selection(monkeypatch):
    import importlib
    import pyrogram.crypto.aes as aes

    monkeypatch.setenv("PYROBLACK_CRYPTO_BACKEND", "pyaes")
    reloaded = importlib.reload(aes)
    assert reloaded.BACKEND == "pyaes"

    monkeypatch.setenv("PYROBLACK_CRYPTO_BACKEND", "auto")
    reloaded = importlib.reload(aes)
    assert reloaded.BACKEND in {"tgcrypto", "pyaes"}


def test_warpcrypto_backend_contract_when_installed(monkeypatch):
    pytest.importorskip("warpcrypto")

    import importlib
    import os
    import pyrogram.crypto.aes as aes

    monkeypatch.setenv("PYROBLACK_CRYPTO_BACKEND", "warpcrypto")
    reloaded = importlib.reload(aes)
    assert reloaded.BACKEND == "warpcrypto"

    key = os.urandom(32)
    iv = os.urandom(32)
    data = os.urandom(1024)
    encrypted = reloaded.ige256_encrypt(data, key, iv)
    assert encrypted != data
    assert reloaded.ige256_decrypt(encrypted, key, iv) == data

    monkeypatch.setenv("PYROBLACK_CRYPTO_BACKEND", "auto")
    importlib.reload(aes)
