#  Pyroblack - Telegram MTProto API Client Library for Python
#  Copyright (C) 2017-2024 Dan <https://github.com/delivrance>
#  Copyright (C) 2024-present eyMarv <https://github.com/eyMarv>
#  Maintainer: irisXDR <https://github.com/irisXDR>

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
from typing import TYPE_CHECKING

from pyrogram.crypto import aes

from .tcp import TCP
from .tcp_abridged_o import TCPAbridgedO

if TYPE_CHECKING:
    import asyncio

log = logging.getLogger(__name__)

OBFUSCATED2_SECRET_SIZE = 16
ABRIDGED_OBFUSCATE_TAG = b"\xef\xef\xef\xef"


def decode_mtproxy_secret(secret: str | bytes) -> bytes:
    """Decode a classic hex/base64 MTProxy secret without logging it.

    ``dd`` (random padding) and ``ee`` (fake-TLS) prefixed secrets are
    recognised so unsupported modes fail explicitly instead of silently using
    the wrong key bytes.
    """
    if isinstance(secret, bytes):
        encoded = secret
    else:
        encoded = secret.strip().encode()

    try:
        decoded = bytes.fromhex(encoded.decode())
    except (ValueError, UnicodeDecodeError):
        padding = b"=" * (-len(encoded) % 4)
        try:
            decoded = base64.b64decode(encoded + padding, altchars=b"-_", validate=True)
        except (binascii.Error, ValueError) as e:
            msg = "MTProxy secret must be hex, base64url, or base64"
            raise ValueError(msg) from e

    if decoded[:1] in {b"\xdd", b"\xee"}:
        msg = "dd/ee MTProxy secrets require padded/fake-TLS transports"
        raise ValueError(msg)
    if len(decoded) != OBFUSCATED2_SECRET_SIZE:
        msg = f"MTProxy secret must decode to {OBFUSCATED2_SECRET_SIZE} bytes"
        raise ValueError(msg)
    return decoded


class TCPMTProxyAbridged(TCPAbridgedO):
    """Abridged MTProto framing carried by classic obfuscated2 MTProxy."""

    RESERVED = TCPAbridgedO.RESERVED + (b"\xdd" * 4, b"\xee" * 4)

    def __init__(
        self,
        ipv6: bool,
        proxy: dict,
        crypto_executor=None,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        super().__init__(ipv6, proxy, crypto_executor, loop)
        self.dc_id = None

    def _build_header(self) -> bytes:
        if self.dc_id is None:
            msg = "MTProxy transport requires a protocol dc_id"
            raise ValueError(msg)

        secret = decode_mtproxy_secret(self.proxy.get("secret", ""))

        while True:
            nonce = bytearray(os.urandom(64))
            if (
                nonce[0] != 0xEF
                and bytes(nonce[:4]) not in self.RESERVED
                and nonce[4:8] != b"\x00" * 4
            ):
                break

        reversed_tail = bytearray(nonce[55:7:-1])
        encrypt_key = hashlib.sha256(bytes(nonce[8:40]) + secret).digest()
        encrypt_iv = bytearray(nonce[40:56])
        decrypt_key = hashlib.sha256(bytes(reversed_tail[0:32]) + secret).digest()
        decrypt_iv = bytearray(reversed_tail[32:48])

        self.encrypt = (encrypt_key, encrypt_iv, bytearray(1))
        self.decrypt = (decrypt_key, decrypt_iv, bytearray(1))

        nonce[56:60] = ABRIDGED_OBFUSCATE_TAG
        nonce[60:62] = self.dc_id.to_bytes(2, "little", signed=True)
        # Encrypting the complete nonce both encodes the tag/dc bytes and
        # advances the keystream by the 64-byte header exactly once.
        nonce[56:64] = aes.ctr256_encrypt(bytes(nonce), *self.encrypt)[56:64]
        return bytes(nonce)

    async def connect(self, address: tuple) -> None:
        # TCP.connect has already connected to the proxy address for the
        # mtproxy scheme. The address argument remains the Telegram DC address
        # and is intentionally not dialed directly.
        await TCP.connect(self, address)
        header = self._build_header()
        await TCP.send(self, header)
        log.info("Using classic MTProxy %s", self.proxy.get("hostname"))
