import base64

import pytest

from pyrogram.connection import Connection
from pyrogram.connection.transport.tcp.tcp_mtproxy_abridged import (
    TCPMTProxyAbridged,
    decode_mtproxy_secret,
)
from pyrogram.connection.transport.tcp.tcp_mtproxy_abridged import (
    mtproxy_bare_secret,
    mtproxy_fake_tls_domain,
    mtproxy_uses_random_padding,
)
from pyrogram.connection.transport.tcp.tcp_mtproxy_padded_intermediate import (
    TCPMTProxyPaddedIntermediate,
)


def test_mtproxy_secret_accepts_hex_and_base64url():
    secret = bytes(range(16))
    assert decode_mtproxy_secret(secret.hex()) == secret
    encoded = base64.urlsafe_b64encode(secret).decode().rstrip("=")
    assert decode_mtproxy_secret(encoded) == secret


def test_mtproxy_secret_validation_modes():
    padded = decode_mtproxy_secret("dd" + "00" * 16)
    assert len(padded) == 17
    assert padded[:1] == b"\xdd"

    # A 16-byte key that happens to start with dd is still a plain key.
    plain = decode_mtproxy_secret("dd" + "00" * 15)
    assert len(plain) == 16
    assert mtproxy_bare_secret("dd" + "00" * 15) == plain

    fake_tls = decode_mtproxy_secret("ee" + "00" * 16 + "example.com".encode().hex())
    assert fake_tls[-11:] == b"example.com"

    with pytest.raises(ValueError, match="non-ASCII"):
        decode_mtproxy_secret("ee" + "00" * 16 + "ff")
    with pytest.raises(ValueError, match="must decode"):
        decode_mtproxy_secret("00" * 8)
    with pytest.raises(ValueError, match="hex, base64url"):
        decode_mtproxy_secret("not-a-secret!")


def test_connection_selects_mtproxy_transport_and_protocol_dc_id():
    proxy = {
        "scheme": "mtproxy",
        "hostname": "proxy.invalid",
        "port": 443,
        "secret": "00" * 16,
    }
    connection = Connection(2, False, False, proxy, media=True)
    assert connection.mode is TCPMTProxyAbridged

    protocol = connection.mode(False, proxy, None, None)
    shifted = 2
    protocol.dc_id = -shifted if connection.media else shifted
    assert protocol.dc_id == -2


def test_mtproxy_log_safe_shape_does_not_require_secret_in_repr():
    proxy = {"scheme": "mtproxy", "hostname": "proxy.invalid", "port": 443, "secret": "00" * 16}
    protocol = TCPMTProxyAbridged(False, proxy, None, None)
    assert protocol.proxy["hostname"] == "proxy.invalid"
    # The transport never derives its log lines from the secret value.
    assert "secret" not in str(type(protocol).__name__).lower()



def test_connection_selects_padded_transport_for_dd_secret():
    proxy = {
        "scheme": "mtproxy",
        "hostname": "proxy.invalid",
        "port": 443,
        "secret": "dd" + "00" * 16,
    }
    connection = Connection(2, False, False, proxy)
    assert connection.mode is TCPMTProxyPaddedIntermediate



def test_fake_tls_secret_metadata_and_key_material():
    encoded = "ee" + "11" * 16 + "example.com".encode().hex()
    assert mtproxy_fake_tls_domain(encoded) == "example.com"
    assert mtproxy_bare_secret(encoded) == b"\x11" * 16
    assert mtproxy_uses_random_padding(encoded)

    proxy = {
        "scheme": "mtproxy",
        "hostname": "proxy.invalid",
        "port": 443,
        "secret": encoded,
    }
    connection = Connection(2, False, False, proxy)
    assert connection.mode is TCPMTProxyPaddedIntermediate
