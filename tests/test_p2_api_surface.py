from pyrogram import Client, enums, types


def test_sticker_admin_surface_is_exposed():
    expected = [
        "add_favorite_sticker",
        "add_recent_sticker",
        "change_sticker_set",
        "clear_recent_stickers",
        "create_new_sticker_set",
        "delete_sticker_from_set",
        "delete_sticker_set",
        "get_favorite_stickers",
        "get_owned_sticker_sets",
        "get_recent_stickers",
        "get_suggested_sticker_set_name",
        "remove_favorite_sticker",
        "remove_recent_sticker",
        "reorder_installed_sticker_sets",
        "replace_sticker_in_set",
        "search_sticker_sets",
        "search_stickers",
        "set_custom_emoji_sticker_set_thumbnail",
        "set_sticker_emoji_list",
        "set_sticker_keywords",
        "set_sticker_mask_position",
        "set_sticker_position_in_set",
        "set_sticker_set_thumbnail",
        "set_sticker_set_title",
        "upload_sticker_file",
    ]
    for name in expected:
        assert callable(getattr(Client, name)), name


def test_input_sticker_and_format_are_public():
    sticker = types.InputSticker(
        sticker="sticker.webp",
        format=enums.StickerFormat.STATIC,
        emoji_list=["🔥"],
    )
    assert sticker.format is enums.StickerFormat.STATIC
    assert sticker.emoji_list == ["🔥"]


def test_poll_results_surface_is_exposed():
    assert callable(Client.get_poll_results)


def test_remaining_high_demand_convenience_surface():
    assert callable(Client.get_chat_administrators)
    assert callable(Client.get_user_personal_chat_messages_count)
    assert callable(Client.pin_forum_topic)
    assert callable(Client.unpin_forum_topic)



def test_poll_stats_surface():
    import pyrogram

    assert hasattr(pyrogram.Client, "get_poll_stats")
    assert hasattr(pyrogram.types, "PollStats")



def test_forum_management_surface():
    import pyrogram

    for name in (
        "close_general_forum_topic",
        "reopen_general_forum_topic",
        "hide_general_forum_topic",
        "unhide_general_forum_topic",
        "edit_general_forum_topic",
        "toggle_slow_mode",
        "toggle_forum",
    ):
        assert hasattr(pyrogram.Client, name), name



def test_advanced_widget_share_theme_and_no_paid_surface():
    import pyrogram

    for name in (
        "get_rich_message",
        "send_message_draft",
        "summarize_text",
        "compose_text_with_ai",
        "on_widget_query",
        "on_shared_widget_query",
        "on_ton_wallet_state",
        "edit_message_widget_data",
        "edit_shared_widget_data",
        "send_shared_widget",
        "send_widget",
        "answer_widget_query",
        "get_share_theme_backdrops",
        "set_share_theme",
        "export_no_paid_messages_token",
        "import_no_paid_messages_token",
        "toggle_no_paid_messages_exception",
    ):
        assert hasattr(pyrogram.Client, name), name

    assert hasattr(pyrogram.types, "ShareTheme")
    assert hasattr(pyrogram.types, "ShareThemeBackdrop")


def test_experimental_preview_schema_source_contains_preview_constructors():
    from pathlib import Path

    schema = Path("compiler/api/source/main_api_preview.tl").read_text()
    assert "feedSettings#" in schema
    assert "wallet.getStakingInfo#" in schema
    assert "keyboardButtonCallback#" in schema
