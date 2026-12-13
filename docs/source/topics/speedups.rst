Speedups
========

pyroblack's speed can be boosted up by using TgCrypto and uvloop.

.. contents:: Contents
    :backlinks: none
    :depth: 1
    :local:

-----

TgCrypto
--------

TgCrypto_ is a high-performance, easy-to-install cryptography library specifically written in C for pyroblack as a Python
extension. It is a replacement for a slower Python-only alternative and implements the cryptographic algorithms Telegram
requires, namely: AES-256-IGE, AES-256-CTR and AES-256-CBC.

Installation
^^^^^^^^^^^^

.. code-block:: bash

    $ pip3 install -U tgcrypto-pyroblack

Usage
^^^^^

pyroblack will automatically make use of TgCrypto when detected, all you need to do is to install it.

Reproducible benchmark
^^^^^^^^^^^^^^^^^^^^^^

The repository includes a synthetic benchmark for the exact AES and MTProto packing primitives used by the transport
layer. It measures CPU cost locally; it is not a claim about end-to-end Telegram throughput, which also depends on
network distance, flood control, DC load, storage, and account type.

.. code-block:: bash

    python benchmarks/crypto_benchmark.py
    python benchmarks/crypto_benchmark.py --json --include-python

The JSON output includes Python/platform details, payload size, iterations, mean/median latency and MiB/s so results
can be compared across machines and releases without relying on unsupported marketing multipliers.

Crypto backend selection
------------------------

The ``auto`` crypto mode prefers ``TgCrypto-pyroblack`` and falls back to the
pure-Python implementation. ``PYROBLACK_CRYPTO_BACKEND`` can force
``tgcrypto``, ``warpcrypto``, or ``pyaes``. WarpCrypto remains opt-in rather
than replacing the established default automatically; benchmark both native
backends on the target machine before selecting it for a deployment.

uvloop
------

uvloop_ is a fast, drop-in replacement of the built-in asyncio event loop. uvloop is implemented in Cython and uses
libuv under the hood. It makes asyncio 2-4x faster.

Installation
^^^^^^^^^^^^

.. code-block:: bash

    $ pip3 install -U uvloop

Usage
^^^^^

Call ``uvloop.install()`` before calling ``asyncio.run()`` or ``app.run()``.

.. code-block:: python

    import asyncio
    import uvloop

    from pyrogram import Client


    async def main():
        app = Client("my_account")

        async with app:
            print(await app.get_me())


    uvloop.install()
    asyncio.run(main())

The ``uvloop.install()`` call also needs to be placed before creating a Client instance.

.. code-block:: python

    import uvloop
    from pyrogram import Client

    uvloop.install()

    app = Client("my_account")


    @app.on_message()
    async def hello(client, message):
        print(await client.get_me())


    app.run()

.. _TgCrypto: https://github.com/eyMarv/tgcrypto-pyroblack
.. _uvloop: https://github.com/MagicStack/uvloop
