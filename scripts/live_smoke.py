#!/usr/bin/env python3
"""Minimal opt-in live Telegram smoke test.

Reads credentials only from environment variables and never prints them:
PYRO_SMOKE_API_ID, PYRO_SMOKE_API_HASH, PYRO_SMOKE_BOT_TOKEN and
PYRO_SMOKE_SESSION_STRING. The test logs in both accounts in memory, uploads a
64 KiB document to the premium user's Saved Messages, downloads it, compares
bytes exactly, then deletes the message.
"""

import asyncio
import hashlib
import json
import os
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pyrogram import Client


async def main():
    api_id = int(os.environ["PYRO_SMOKE_API_ID"])
    api_hash = os.environ["PYRO_SMOKE_API_HASH"]
    results = {"user": {}, "bot": {}, "transfer": {}}

    user = Client(
        "pyroblack-live-user-smoke",
        api_id=api_id,
        api_hash=api_hash,
        session_string=os.environ["PYRO_SMOKE_SESSION_STRING"],
        in_memory=True,
    )
    async with user:
        me = await user.get_me()
        results["user"] = {"ok": True, "is_premium": bool(getattr(me, "is_premium", False))}

        payload = os.urandom(64 * 1024)
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "upload.bin")
            target = os.path.join(tmp, "download.bin")
            with open(source, "wb") as f:
                f.write(payload)

            message = await user.send_document(
                "me",
                source,
                caption="pyroblack implementation smoke artifact",
            )
            try:
                downloaded = await user.download_media(message, file_name=target)
                with open(downloaded, "rb") as f:
                    received = f.read()
                results["transfer"] = {
                    "ok": received == payload,
                    "bytes": len(received),
                    "sha256": hashlib.sha256(received).hexdigest()[:12],
                }
            finally:
                try:
                    await message.delete()
                except Exception:
                    pass

    bot = Client(
        "pyroblack-live-bot-smoke",
        api_id=api_id,
        api_hash=api_hash,
        bot_token=os.environ["PYRO_SMOKE_BOT_TOKEN"],
        in_memory=True,
    )
    async with bot:
        bot_me = await bot.get_me()
        results["bot"] = {"ok": True, "is_bot": bool(getattr(bot_me, "is_bot", False))}

    print(json.dumps(results, sort_keys=True))

asyncio.run(main())
