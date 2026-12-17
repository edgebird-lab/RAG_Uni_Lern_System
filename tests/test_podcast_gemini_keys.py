"""Podcast: switch between the free and the paid Gemini key (no network)."""
import pytest

from ragapp import config
from ragapp.podcast import gemini_keys as keys, gemini_tts as g, quota


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / "gemini.key").write_text("free-key\n", encoding="utf-8")
    return tmp_path


def test_free_is_default_and_paid_needs_its_file(data):
    assert keys.chosen() == "free" and g.load_key() == "free-key" and not keys.is_paid()
    with pytest.raises(keys.KeyChoiceError, match="kein Schlüssel"):
        keys.choose("paid")
    with pytest.raises(keys.KeyChoiceError, match="Unbekannt"):
        keys.choose("gold")
    assert keys.listing() == {"use": "free", "slots": [
        {"key": "free", "label": keys.LABELS["free"], "ready": True},
        {"key": "paid", "label": keys.LABELS["paid"], "ready": False}]}


def test_switch_to_paid_and_back(data):
    (data / "gemini-paid.key").write_text("paid-key", encoding="utf-8")
    keys.choose("paid")
    assert keys.chosen() == "paid" and g.load_key() == "paid-key" and keys.is_paid()
    assert "paid-key" not in str(keys.listing())                              # the UI never sees a key
    keys.choose("free")
    assert g.load_key() == "free-key"


def test_paid_key_has_no_daily_limit_and_is_not_counted(data):
    (data / "gemini-paid.key").write_text("paid-key", encoding="utf-8")
    quota.count("m")
    assert quota.status("m").used == 1 and quota.status("m").limit > 0
    keys.choose("paid")
    quota.count("m")
    quota.reached("m", 10)
    state = quota.status("m")
    assert state.limit == 0 and state.left is None and state.used == 1
    keys.choose("free")
    assert quota.status("m").used == 1 and not quota.status("m").confirmed


def test_missing_paid_file_falls_back_to_free(data):
    (data / "gemini-paid.key").write_text("paid-key", encoding="utf-8")
    keys.choose("paid")
    (data / "gemini-paid.key").unlink()
    assert keys.chosen() == "free" and g.load_key() == "free-key"


def test_environment_key_wins(data, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-key")
    assert g.load_key() == "env-key" and not keys.is_paid()
