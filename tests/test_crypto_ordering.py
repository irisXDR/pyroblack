

def test_explicit_crypto_backend_selection(monkeypatch):
    import importlib
    import pyrogram.crypto.aes as aes

    monkeypatch.setenv("PYROBLACK_CRYPTO_BACKEND", "pyaes")
    reloaded = importlib.reload(aes)
    assert reloaded.BACKEND == "pyaes"

    monkeypatch.setenv("PYROBLACK_CRYPTO_BACKEND", "auto")
    reloaded = importlib.reload(aes)
    assert reloaded.BACKEND in {"tgcrypto", "pyaes"}
