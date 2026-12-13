import pytest

from pyrogram.connection import Connection
from pyrogram.connection.transport.tcp.tcp import TCP
from pyrogram.connection.transport.tcp.tcp_mtproxy_abridged import TCPMTProxyAbridged
from pyrogram.connection.transport.tcp.tcp_mtproxy_padded_intermediate import (
    TCPMTProxyPaddedIntermediate,
)
from pyrogram.connection.transport.tcp.web_proxy_carrier import (
    FRAME_HEADER_SIZE,
    FrameType,
    derive_bridge_capability,
    parse_frame_message,
    serialize_frame,
)


def test_web_frame_roundtrip():
    payload = b"x" * 300
    wire = serialize_frame(FrameType.DATA, stream_id=7, payload=payload)

    assert len(wire) == FRAME_HEADER_SIZE + len(payload)
    frames = parse_frame_message(wire)
    assert len(frames) == 1
    assert frames[0].type is FrameType.DATA
    assert frames[0].stream_id == 7
    assert frames[0].payload == payload


def test_web_frame_rejects_trailing_partial_and_unknown_type():
    frame = serialize_frame(FrameType.DATA, stream_id=1, payload=b"abc")
    with pytest.raises(ValueError, match="trailing partial"):
        parse_frame_message(frame + b"\x02")
    with pytest.raises(ValueError, match="unknown type"):
        parse_frame_message(b"\xff" + bytes(7))


def test_web_bridge_capability_stable_shape():
    capability = derive_bridge_capability("relay.example.com", secret=b"s" * 16)
    assert len(capability) == 43
    assert "=" not in capability
    assert capability != derive_bridge_capability("other.example.com", secret=b"s" * 16)


def test_connection_selects_mtproxy_framing_for_web_relay():
    proxy = {
        "scheme": "web",
        "hostname": "relay.example.com",
        "secret": "00" * 16,
    }
    connection = Connection(2, False, False, proxy)
    assert connection.mode is TCPMTProxyAbridged

    proxy["secret"] = "dd" + "00" * 16
    connection = Connection(2, False, False, proxy)
    assert connection.mode is TCPMTProxyPaddedIntermediate


def test_web_hostname_validation():
    assert TCP._canonical_web_hostname("Relay.Example.COM.") == "relay.example.com"
    with pytest.raises(ValueError, match="IP literal"):
        TCP._canonical_web_hostname("127.0.0.1")
    with pytest.raises(ValueError, match="single-label"):
        TCP._canonical_web_hostname("localhost")


@pytest.mark.asyncio
async def test_tcp_send_and_recv_delegate_to_web_carrier():
    class Carrier:
        def __init__(self):
            self.sent = []
            self.incoming = bytearray(b"abcdef")

        async def send(self, data):
            self.sent.append(data)

        async def recv(self, length):
            out = bytes(self.incoming[:length])
            del self.incoming[:length]
            return out

    tcp = TCP(False, {"scheme": "web", "hostname": "relay.example.com", "secret": "00" * 16})
    tcp.is_connected = True
    tcp.web_carrier = Carrier()

    await tcp._send_unlocked(b"hello")
    assert tcp.web_carrier.sent == [b"hello"]
    assert await tcp.recv(3) == b"abc"
    assert await tcp.recv(3) == b"def"
