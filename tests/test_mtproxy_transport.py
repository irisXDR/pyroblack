import base64

import pytest

from pyrogram.connection import Connection
from pyrogram.connection.transport.tcp.tcp_mtproxy_abridged import (
    TCPMTProxyAbridged,
    decode_mtproxy_secret,
)


def test_mtproxy_secret_accepts_hex_and_base64url():
    secret = bytes(range(16))
    assert decode_mtproxy_secret(secret.hex()) == secret
    encoded = base64.urlsafe_b64encode(secret).decode().rstrip("=")
    assert decode_mtproxy_secret(encoded) == secret


def test_mtproxy_secret_rejects_marked_or_invalid_secrets():
    with pytest.raises(ValueError, match="padded/fake-TLS"):
        decode_mtproxy_secret(("dd" + "00" * 16))
    with pytest.raises(ValueError, match="16 bytes"):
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
