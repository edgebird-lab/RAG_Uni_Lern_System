"""Podcast: several topic blocks share one Gemini request (no network)."""
import base64

import numpy as np
import pytest

from ragapp import config
from ragapp.podcast import gemini_pack as pack, gemini_tts as g
from ragapp.podcast.schema import DEFAULT_NAMES, EXPERT, HOST, Segment, Transcript, Turn

NAMES = dict(DEFAULT_NAMES)
RATE = 1000


def block(title, chars):
    return Segment(title, [Turn(HOST, "a" * (chars // 2)), Turn(EXPERT, "b" * (chars - chars // 2))])


def test_blocks_are_packed_up_to_the_limit():
    t = Transcript("T", [block("A", 3000), block("B", 3000), block("C", 3000)], NAMES)
    requests = pack.plan(t, 7000, g.split_turns)
    assert [[p.title for p in r] for r in requests] == [["A", "B"], ["C"]]
    assert all(p.starts for r in requests for p in r)


def test_a_long_block_is_split_and_only_its_first_piece_starts_a_chapter():
    t = Transcript("T", [Segment("Lang", [Turn(HOST, "x" * 60), Turn(EXPERT, "y" * 60)]), block("Kurz", 20)], NAMES)
    requests = pack.plan(t, 100, g.split_turns)
    assert [[(p.title, p.starts) for p in r] for r in requests] == [[("Lang", True)], [("Lang", False), ("Kurz", True)]]


def test_empty_transcript_gives_no_request():
    assert pack.plan(Transcript("T", [], NAMES), 7000, g.split_turns) == []


def test_cut_moves_the_border_into_the_pause():
    loud = np.full(4 * RATE, 0.5, dtype="float32")
    samples = np.concatenate([loud, np.zeros(RATE // 2, dtype="float32"), loud])     # pause at 4.0-4.5 s
    pieces = [pack.Piece("A", True, [Turn(HOST, "a" * 30)]), pack.Piece("B", True, [Turn(HOST, "b" * 70)])]
    first, second = pack.cut(samples, pieces, RATE)       # text says 30 %, i.e. 2.55 s
    assert 4.0 * RATE <= len(first) <= 4.5 * RATE
    assert len(first) + len(second) == len(samples)


def test_cut_of_a_single_piece_and_of_silence():
    samples = np.zeros(RATE, dtype="float32")
    one = [pack.Piece("A", True, [Turn(HOST, "a")])]
    assert pack.cut(samples, one, RATE)[0] is samples
    three = one * 3
    parts = pack.cut(np.zeros(10, dtype="float32"), three, RATE)     # too short to search: still three pieces
    assert len(parts) == 3 and sum(len(p) for p in parts) == 10


@pytest.fixture
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "_pause", lambda *_a: None)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "k")


def test_two_blocks_one_request_two_chapters(monkeypatch, tmp_path, offline):
    pytest.importorskip("torchaudio")
    from ragapp import audio_overview as ao
    monkeypatch.setattr(ao, "_loudnorm_or_same", lambda wav, sr: (wav, sr))
    t = Transcript("T", [block("Eins", 150), block("Zwei", 150)], NAMES)
    speech = np.full(20 * g.RATE, 3000, dtype="<i2")
    speech[10 * g.RATE: 10 * g.RATE + g.RATE // 2] = 0                    # pause at 10.0-10.5 s
    calls = []

    def post(model, body):
        calls.append(body)
        return {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(speech.tobytes()).decode()}}]}}]}
    monkeypatch.setattr(g, "_post", post)
    result = g.synthesize(t, tmp_path / "a.wav")
    assert len(calls) == 1 and len(calls[0]["contents"][0]["parts"]) == 4
    assert [c["title"] for c in result["chapters"]] == ["Eins", "Zwei"]
    assert 10.0 <= result["chapters"][1]["start_s"] <= 11.4
    assert g.missing_parts(t, "x") == (1, 1)
