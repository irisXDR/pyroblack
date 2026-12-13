from pyrogram import raw
from pyrogram.raw.all import layer, objects
from pyrogram import types


def test_schema_is_stable_layer_234_not_preview():
    assert layer == 234


def test_layer234_inventory_is_generated_and_legacy_aliases_remain():
    assert len(objects) > 2600
    assert hasattr(raw.functions.ephemeral, "SendMessage")
    assert raw.objects[0xF40C0224].__name__ == "CreateForumTopic"


def test_layer234_keyboard_button_wire_roundtrip():
    button = types.KeyboardButton("phone", request_contact=True).write()
    assert isinstance(button.type, raw.types.ButtonTypeRequestPhone)

    payload = button.write()
    clone = raw.types.KeyboardButton.read(__import__("io").BytesIO(payload[4:]))

    parsed = types.KeyboardButton.read(clone)
    assert parsed.text == "phone"
    assert parsed.request_contact is True
