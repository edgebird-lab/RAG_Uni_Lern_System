"""Podcast: counter for Gemini's daily limit (no network)."""
import json
from datetime import datetime, timedelta

import pytest

from ragapp import config
from ragapp.podcast import gemini_tts as g, quota
from ragapp.podcast.schema import DEFAULT_NAMES, EXPERT, HOST, PodcastError, Segment, Transcript, Turn
from tests.test_podcast_gemini import NAMES, TURNS, answer, http, no_waiting, pcm, script  # noqa: F401

M = "modell"
DAILY = json.dumps({"error": {"message": "Generate content requests per day limit exceeded",
                              "details": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                           "quotaValue": "10"}]}}, indent=1)


def at(monkeypatch, *when):
    monkeypatch.setattr(quota, "_now", lambda: datetime(*when, tzinfo=quota.ZONE))


def test_counts_and_starts_again_at_californian_midnight(monkeypatch):
    at(monkeypatch, 2026, 12, 3, 23, 59)
    quota.count(M), quota.count(M)
    state = quota.status(M)
    assert (state.used, state.limit, state.left) == (2, 10, 8)
    assert state.reset.astimezone(quota.ZONE).strftime("%d %H:%M") == "04 00:00"
    assert quota.status("anderes").used == 0
    at(monkeypatch, 2026, 12, 4, 0, 0)
    assert quota.status(M).used == 0


def test_number_of_google_wins_and_stays_known(monkeypatch):
    at(monkeypatch, 2026, 12, 3, 12)
    quota.count(M)
    quota.reached(M, 25)
    assert (quota.status(M).used, quota.status(M).left, quota.status(M).confirmed) == (25, 0, True)
    at(monkeypatch, 2026, 12, 4, 12)
    state = quota.status(M)
    assert (state.used, state.limit, state.confirmed) == (0, 25, False)


def test_no_limit(monkeypatch):
    monkeypatch.setattr(config.settings, "PODCAST_GEMINI_DAILY_LIMIT", 0)
    quota.count(M)
    assert quota.status(M).left is None and quota.status(M).used == 1


@pytest.mark.parametrize("content", ["", "[]", "{kaputt", '{"modell": 3}', '{"modell": {"day": 1, "used": "x"}}'])
def test_damaged_file(tmp_path, content):
    (tmp_path / "podcasts").mkdir()
    (tmp_path / "podcasts" / "gemini_usage.json").write_text(content)
    assert quota.status(M).used == 0
    quota.count(M)
    assert quota.status(M).used == 1


def test_unwritable_folder_does_not_stop_anything(tmp_path):
    (tmp_path / "podcasts").write_text("a file, not a folder")
    quota.count(M)
    assert quota.status(M).used == 0


def test_daily_limit_is_told_apart():
    assert quota.daily_limit(DAILY) == 10
    assert quota.daily_limit("requests per minute, limit: 3") is None


def test_requests_are_counted_and_limit_is_learned(monkeypatch):
    script(monkeypatch, http(429, "per minute"), http(503, "busy"), answer(pcm()))
    g.request_part(TURNS, NAMES, M)
    assert quota.status(M).used == 2            # short limit not counted, failed and good request are
    script(monkeypatch, http(429, DAILY))
    with pytest.raises(PodcastError, match="Tageslimit.*Uhr"):
        g.request_part(TURNS, NAMES, M)
    assert quota.status(M).left == 0


def test_preview_knows_finished_parts(monkeypatch):
    monkeypatch.setattr(g, "MAX_CHARS", 80)      # one request per block
    t = Transcript("T", [Segment("A", TURNS), Segment("B", [Turn(HOST, "Noch was?"), Turn(EXPERT, "Nein.")])],
                   dict(DEFAULT_NAMES))
    assert g.missing_parts(t, M) == (2, 2)
    path = g.part_path(TURNS, t.names, M)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    assert g.missing_parts(t, M) == (2, 2)
    path.write_bytes(pcm(1))
    assert g.missing_parts(t, M) == (1, 2)


def test_reset_text():
    now = datetime.now().astimezone()
    assert quota.describe_reset(now).startswith("heute um")
    assert quota.describe_reset(now + timedelta(days=1)).startswith("morgen um")
