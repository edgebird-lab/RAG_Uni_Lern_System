"""Podcast: Gemini voices (no network)."""
import base64
import io
import urllib.error
import wave

import pytest

from ragapp import config
from ragapp.podcast import gemini_tts as g, pipeline
from ragapp.podcast.schema import DEFAULT_NAMES, EXPERT, HOST, PodcastError, Segment, Transcript, Turn

NAMES = dict(DEFAULT_NAMES)
TURNS = [Turn(HOST, "Na, was ist denn das hier eigentlich?"), Turn(EXPERT, "Das ist nur ein kleiner Test, mehr nicht.")]
MODEL = "m"


def pcm(seconds=5.0):
    return b"\x10\x00" * int(g.RATE * seconds)


def answer(data):
    return {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(data).decode()}}]}}]}


def http(code, text):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(text.encode()))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "_pause", lambda *_a: None)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "k")


def script(monkeypatch, *answers):
    calls, queue = [], list(answers)

    def post(model, body):
        calls.append(body)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    monkeypatch.setattr(g, "_post", post)
    return calls


def test_each_turn_names_its_speaker_and_voice():
    body = g.build_body(TURNS, NAMES)
    assert [p["speechMetadata"]["speaker"] for p in body["contents"][0]["parts"]] == ["Rosa", "Robin"]
    voices = body["generationConfig"]["speechConfig"]["multiSpeakerVoiceConfig"]["speakerVoiceConfigs"]
    assert {v["speaker"]: v["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] for v in voices} == \
        {"Rosa": "Aoede", "Robin": "Charon"}


def test_one_speaker_and_unknown_name():
    body = g.build_body(TURNS[:1], NAMES)
    assert body["contents"][0]["parts"][0]["speechMetadata"] == {"style": "Hochdeutsch"}     # no speaker when alone
    assert body["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Aoede"
    with pytest.raises(PodcastError, match="Unbekannt"):
        g.build_body(TURNS, {HOST: "Unbekannt", EXPERT: "Robin"})


def test_groups_keep_order_and_limit():
    turns = [Turn(HOST, "x" * n) for n in (40, 40, 40, 200, 10)]
    groups = g.split_turns(turns, 100)
    assert [t for group in groups for t in group] == turns
    assert [len(group) for group in groups] == [2, 1, 1, 1]
    assert g.split_turns([], 100) == []


def test_wav_and_raw_answers_give_the_same_samples():
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1), wav.setsampwidth(2), wav.setframerate(g.RATE)
        wav.writeframes(pcm(0.1))
    assert g.to_pcm(out.getvalue()) == g.to_pcm(pcm(0.1)) == pcm(0.1)
    with pytest.raises(PodcastError):
        g.to_pcm(b"RIFFkaputt")


def test_short_limit_is_waited_out(monkeypatch):
    calls = script(monkeypatch, http(429, "per minute"), http(503, "busy"), {}, answer(pcm()))
    assert g.request_part(TURNS, NAMES, MODEL) == (pcm(), True)
    assert len(calls) == 4


@pytest.mark.parametrize("code,text,message", [
    (429, "GenerateRequestsPerDayPerProject", "Limit"), (429, "free_tier, limit: 0, model", "Limit"),
    (402, "", "Guthaben"), (403, "", "Schlüssel"), (400, "API key not valid", "Schlüssel"), (404, "", "Modell")])
def test_final_errors_stop_at_once(monkeypatch, code, text, message):
    calls = script(monkeypatch, http(code, text))
    with pytest.raises(PodcastError, match=message):
        g.request_part(TURNS, NAMES, MODEL)
    assert len(calls) == 1


def test_network_failure_and_odd_length(monkeypatch):
    script(monkeypatch, *[urllib.error.URLError("weg")] * g.TRIES)
    with pytest.raises(PodcastError, match="Verbindung"):
        g.request_part(TURNS, NAMES, MODEL)
    script(monkeypatch, answer(pcm(0.2)), answer(pcm(90)))
    assert g.request_part(TURNS, NAMES, MODEL)[1] is False


def test_missing_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    assert not g.has_key()
    with pytest.raises(PodcastError, match="gemini.key"):
        g.load_key()


def test_finished_blocks_survive_a_limit(monkeypatch, tmp_path):
    pytest.importorskip("torchaudio")
    monkeypatch.setattr(g, "MAX_CHARS", 100)     # one request per block
    from ragapp import audio_overview as ao
    monkeypatch.setattr(ao, "_loudnorm_or_same", lambda wav, sr: (wav, sr))
    t = Transcript("T", [Segment("Eins", TURNS), Segment("Zwei", [Turn(HOST, "Und jetzt kommt noch ein zweiter Teil."),
                                                                  TURNS[1]])], NAMES)
    calls = script(monkeypatch, answer(pcm()), http(429, "PerDay"))
    with pytest.raises(PodcastError):
        g.synthesize(t, tmp_path / "a.wav")
    assert len(calls) == 2 and not (tmp_path / "a.wav").exists()
    calls = script(monkeypatch, answer(pcm()))
    result = g.synthesize(t, tmp_path / "a.wav")
    assert len(calls) == 1 and (tmp_path / "a.wav").is_file()
    assert [c["title"] for c in result["chapters"]] == ["Eins", "Zwei"]
    assert result["chapters"][1]["start_s"] == 5.8 and result["cut_off"] == []


def test_unknown_engine_is_reported():
    with pytest.raises(PodcastError, match="Vertonung"):
        pipeline.record(Transcript("T"), subject=None, doc_ids=[], model=None, engine="xy")
