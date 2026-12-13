import asyncio
from types import SimpleNamespace

import pytest

from pyrogram import Client, raw
from pyrogram.errors import AuthKeyUnregistered
from pyrogram.raw.core import FutureSalt
from pyrogram.session import Session
from pyrogram.session.internals import MsgId


def dc_option(id, ip, port=443, *, ipv6=False, media_only=False, cdn=False):
    return raw.types.DcOption(
        id=id,
        ip_address=ip,
        port=port,
        ipv6=ipv6,
        media_only=media_only,
        cdn=cdn,
    )


def test_dc_endpoint_selection_rotates_and_respects_flags():
    client = Client("dc_options", api_id=1, api_hash="hash", in_memory=True)
    client._set_dc_options(
        [
            dc_option(2, "10.0.0.1", 443),
            dc_option(2, "10.0.0.2", 8443),
            dc_option(2, "10.0.0.3", 443, media_only=True),
            dc_option(2, "2001:db8::1", 443, ipv6=True),
            dc_option(2, "10.0.0.4", 443, cdn=True),
        ]
    )

    assert client._get_dc_endpoint(
        2, test_mode=False, ipv6=False, media=False, attempt=0
    ) == ("10.0.0.1", 443)
    assert client._get_dc_endpoint(
        2, test_mode=False, ipv6=False, media=False, attempt=1
    ) == ("10.0.0.2", 8443)
    assert client._get_dc_endpoint(
        2, test_mode=False, ipv6=False, media=True, attempt=0
    ) == ("10.0.0.3", 443)
    assert client._get_dc_endpoint(
        2, test_mode=False, ipv6=True, media=False, attempt=0
    ) == ("2001:db8::1", 443)
    assert client._get_dc_endpoint(
        2, test_mode=False, ipv6=False, media=False, cdn=True, attempt=0
    ) == ("10.0.0.4", 443)
    client.executor.shutdown(wait=False)


def test_future_salts_promote_at_valid_since():
    session = Session(SimpleNamespace(), 2, b"k" * 256, False)
    now = int(MsgId.now())
    session.future_salts = [
        FutureSalt(valid_since=now + 100, valid_until=now + 200, salt=456),
        FutureSalt(valid_since=now - 1, valid_until=now + 100, salt=123),
    ]
    session.future_salts.sort(key=lambda salt: salt.valid_since)

    assert session._current_salt(now) == 123
    assert session.salt_valid_until == now + 100
    assert len(session.future_salts) == 1


@pytest.mark.asyncio
async def test_transport_404_is_fatal_and_fails_pending_requests():
    client = SimpleNamespace(
        loop=asyncio.get_running_loop(), disconnect_handler=None
    )
    session = Session(client, 2, b"k" * 256, False)

    class FatalConnection:
        async def recv(self):
            return (-404).to_bytes(4, "little", signed=True)

        async def close(self):
            pass

    session.connection = FatalConnection()
    result = session.results[123] = type("Result", (), {})()
    result.value = None
    result.event = asyncio.Event()

    await asyncio.wait_for(session.network_worker(), timeout=2)

    assert session._closed
    assert isinstance(session._start_exc, AuthKeyUnregistered)
    assert isinstance(result.value, AuthKeyUnregistered)
    assert session.recovery_stats["fatal_auth_failures"] == 1


@pytest.mark.asyncio
async def test_failed_connect_is_not_published_as_session_transport():
    class FailingConnection:
        async def connect(self):
            raise OSError("connect failed")

        async def close(self):
            pass

    client = SimpleNamespace(
        loop=asyncio.get_running_loop(),
        connection_factory=lambda *args, **kwargs: FailingConnection(),
        ipv6=False,
        proxy=None,
        disconnect_handler=None,
        _get_dc_endpoint=lambda *args, **kwargs: ("127.0.0.1", 443),
    )
    session = Session(client, 2, b"k" * 256, False)
    session.MAX_RETRIES = 1

    with pytest.raises(OSError):
        await session.start()

    assert session.connection is None
