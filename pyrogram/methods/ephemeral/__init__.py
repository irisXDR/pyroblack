from .delete_ephemeral_message import DeleteEphemeralMessage
from .edit_ephemeral_message_text import EditEphemeralMessageText
from .report_ephemeral_message import ReportEphemeralMessage
from .send_ephemeral_message import SendEphemeralMessage


class Ephemeral(
    SendEphemeralMessage,
    DeleteEphemeralMessage,
    EditEphemeralMessageText,
    ReportEphemeralMessage,
):
    pass
