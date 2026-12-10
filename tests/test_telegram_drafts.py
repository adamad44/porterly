"""Offline checks for Telegram draft callbacks and the plugin's allow-list."""
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import hermes_plugin as plugin
from companion_core import config, mail, runner, store


@pytest.fixture
def draft(monkeypatch):
    monkeypatch.setattr(store, "_inited", False)
    did = store.run("INSERT INTO drafts(to_addr,subject,body,created_at,updated_at,msg_id) VALUES(?,?,?,?,?,?)",
                    ("you@example.com", "Draft", "Original text", 0, 0, 42))
    return mail.get_draft(did)


def test_confirm_button_requires_a_pending_approval_for_this_user_card_and_revision(draft, monkeypatch):
    chat = "-42"
    did = str(draft["id"])
    msg_id = draft["msg_id"]
    edit = Mock()
    monkeypatch.setattr(config, "chat_id", lambda: chat)
    monkeypatch.setattr(plugin.tg, "edit", edit)

    def tap(action, args, *, user=42, message=msg_id, source=chat):
        return plugin._button(action, args, message, source, user_id=user)

    def buttons():
        assert tap("dsend", [did]) == ""
        markup = edit.call_args.args[2]
        return [button["callback_data"].split(":")[2:] for button in markup["inline_keyboard"][0]]

    assert tap("dsend2", [did, "unknown"]) == "Open the draft and confirm again."
    confirm, cancel = buttons()
    assert tap("dsend2", confirm, user=43) == "Open the draft and confirm again."
    assert tap("dsend2", confirm, message=43) == "Open the draft and confirm again."
    assert tap("dsend2", confirm, source="-43") == "Open the draft and confirm again."
    assert tap("dback", cancel) == ""
    assert tap("dsend2", confirm) == "Open the draft and confirm again."

    confirm, _ = buttons()
    mail.update_draft(draft["id"], body="Changed text")
    mail.update_draft(draft["id"], body=draft["body"])
    assert tap("dsend2", confirm) == "Please check the draft."
    assert mail.get_draft(draft["id"])["status"] == "draft"
    assert not store.rows("SELECT * FROM events WHERE kind='dry_send'")

    confirm, _ = buttons()
    assert tap("dsend2", confirm) == "Sent ✓"
    assert tap("dsend2", confirm) == "That draft has already been dealt with."
    assert len(store.rows("SELECT * FROM events WHERE kind='dry_send'")) == 1


def test_companion_tool_cannot_send_email(draft):
    result = plugin._dispatch({"action": "email_send", "id": draft["id"],
                               "confirmed": mail.draft_content(draft), "version": mail.draft_version(draft)})
    assert "Unknown action" in result["error"]
    assert mail.get_draft(draft["id"])["status"] == "draft"


def test_existing_drafts_get_a_revision(monkeypatch):
    monkeypatch.setattr(store, "_inited", False)
    config.DATA.mkdir()
    with sqlite3.connect(config.DATA / "companion.db") as con:
        con.execute("CREATE TABLE drafts(id INTEGER PRIMARY KEY, to_addr TEXT, cc TEXT, subject TEXT, body TEXT, "
                    "status TEXT, updated_at REAL)")
        con.execute("INSERT INTO drafts VALUES(1,?,?,?,?,?,0)", ("you@example.com", "", "Draft", "Original", "draft"))

    existing = mail.get_draft(1)
    changed = mail.update_draft(1, body="Updated")
    assert existing["revision"] == 0
    assert changed["revision"] == 1
    assert mail.draft_version(changed) != mail.draft_version(existing)


def test_telegram_message_filters_deny_an_empty_allow_list(monkeypatch):
    class Filter:
        def __init__(self, predicate=lambda _: True):
            self.predicate = predicate

        def filter(self, message):
            return self.predicate(message)

        def __and__(self, other):
            return Filter(lambda message: self.filter(message) and other.filter(message))

        def __or__(self, other):
            return Filter(lambda message: self.filter(message) or other.filter(message))

    filters = SimpleNamespace(MessageFilter=Filter, ALL=Filter(), LOCATION=Filter(), TEXT=Filter(),
                              UpdateType=SimpleNamespace(MESSAGE=Filter()), ChatType=SimpleNamespace(PRIVATE=Filter()))
    ext = SimpleNamespace(filters=filters, CallbackQueryHandler=Mock(), MessageHandler=Mock())
    monkeypatch.setitem(sys.modules, "telegram.ext", ext)
    monkeypatch.setattr(runner, "start_background", Mock())
    monkeypatch.setattr(config, "chat_id", lambda: "")
    allowed = set()
    monkeypatch.setattr(config, "allowed_users", lambda: allowed)
    plugin._wire(Mock(), None)
    location_filter, _ = next(call.args for call in ext.MessageHandler.call_args_list
                              if call.args[1].__name__ == "on_location")
    message = SimpleNamespace(from_user=SimpleNamespace(id=42))
    assert not location_filter.filter(message)
    allowed.add(42)
    assert location_filter.filter(message)


def test_expired_send_approval_is_refused_and_not_sent(draft, monkeypatch):
    chat = "-42"
    did = str(draft["id"])
    msg_id = draft["msg_id"]
    edit = Mock()
    monkeypatch.setattr(config, "chat_id", lambda: chat)
    monkeypatch.setattr(plugin.tg, "edit", edit)
    now = 1_000_000.0
    monkeypatch.setattr(plugin.time, "time", lambda: now)

    assert plugin._button("dsend", [did], msg_id, chat, user_id=42) == ""
    markup = edit.call_args.args[2]
    confirm = markup["inline_keyboard"][0][0]["callback_data"].split(":")[2:]

    monkeypatch.setattr(plugin.time, "time", lambda: now + plugin.SEND_APPROVAL_TTL_S + 1)
    assert plugin._button("dsend2", confirm, msg_id, chat, user_id=42) == "Open the draft and confirm again."
    assert not store.rows("SELECT * FROM events WHERE kind='dry_send'")
    assert mail.get_draft(draft["id"])["status"] == "draft"
    assert store.kv_get(f"draft_send:{did}") is None
