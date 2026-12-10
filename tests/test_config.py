"""Offline tests for companion_core.config (settings, locale helpers, feature flags)."""
import importlib

import pytest

from companion_core import config as _config_module

KEYS = ["TIMEZONE", "OWNER_NAME", "PERSONA_NAME", "LOCALE", "SPELLING", "CURRENCY_SYMBOL", "COMPANION_MODEL",
        "ENABLE_BUSINESS", "BUSINESS_CMD", "ENABLE_PRESENCE", "PHONE_MAC", "COMPANION_NO_PRESENCE",
        "ENABLE_GMAIL", "HERMES_PROFILE"]


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("COMPANION_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERMES_PROFILE_DIR", str(tmp_path / "profile"))
    (tmp_path / "home").mkdir()
    (tmp_path / "profile").mkdir()

    def load(**values):
        text = "".join(f"{k}={v}\n" for k, v in values.items())
        (tmp_path / "home" / ".env").write_text(text)
        return importlib.reload(_config_module)

    yield load
    monkeypatch.undo()
    importlib.reload(_config_module)


def test_defaults(cfg):
    c = cfg()
    assert c.TZ.key == "UTC"
    assert c.tz_name() == "UTC"
    assert c.owner_name() == ""
    assert c.persona_name() == "Assistant"
    assert c.locale() == "en-GB"
    assert c.gmail_enabled() is True
    assert c.model().startswith("deepseek/")


def test_timezone(cfg):
    assert cfg(TIMEZONE="Europe/Paris").TZ.key == "Europe/Paris"


def test_bad_timezone_falls_back(cfg):
    c = cfg(TIMEZONE="Not/AZone")
    assert c.TZ.key == "UTC" and c.tz_name() == "UTC"


def test_english_variant(cfg):
    assert cfg(LOCALE="en-US").english_variant() == "American"
    assert cfg(LOCALE="en-GB").english_variant() == "British"
    assert cfg(LOCALE="en-US", SPELLING="british").english_variant() == "British"
    assert cfg(LOCALE="en-GB", SPELLING="american").english_variant() == "American"


def test_currency_symbol(cfg):
    assert cfg(LOCALE="en-GB").currency_symbol() == "£"
    assert cfg(LOCALE="en-US").currency_symbol() == "$"
    assert cfg(LOCALE="en-IE").currency_symbol() == "€"
    assert cfg(LOCALE="en-US", CURRENCY_SYMBOL="¥").currency_symbol() == "¥"


def test_business_needs_flag_and_cmd(cfg):
    assert cfg().business_enabled() is False
    assert cfg(ENABLE_BUSINESS="true").business_enabled() is False
    assert cfg(BUSINESS_CMD="/usr/local/bin/biz").business_enabled() is False
    assert cfg(ENABLE_BUSINESS="true", BUSINESS_CMD="/usr/local/bin/biz").business_enabled() is True


def test_presence_needs_phone_mac(cfg):
    assert cfg().presence_enabled() is False
    assert cfg(PHONE_MAC="aa:bb:cc:dd:ee:ff").presence_enabled() is True
    assert cfg(PHONE_MAC="aa:bb:cc:dd:ee:ff", ENABLE_PRESENCE="false").presence_enabled() is False
    assert cfg(PHONE_MAC="aa:bb:cc:dd:ee:ff", COMPANION_NO_PRESENCE="1").presence_enabled() is False


def test_owner_name(cfg):
    assert cfg().owner_name() == ""
    assert cfg(OWNER_NAME="Sam").owner_name() == "Sam"
