from pyrogram.connection import Connection
from pyrogram.connection.transport import TCPAbridged, TCPFull


def test_protocol_factory_overrides_connection_mode():
    connection = Connection(
        2,
        False,
        False,
        None,
        mode=1,
        protocol_factory=TCPFull,
    )
    assert connection.mode is TCPFull

    default = Connection(2, False, False, None, mode=1)
    assert default.mode is TCPAbridged
