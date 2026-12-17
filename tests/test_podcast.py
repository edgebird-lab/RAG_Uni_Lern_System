"""Podcast: transcript text form, planning, dialogue parsing, mixing, storage (no models)."""
import json

import pytest

from ragapp.podcast import dialogue, pipeline, plan, voices
from ragapp.podcast.schema import (DEFAULT_NAMES, EXPERT, HOST, PodcastError, Segment, Transcript, Turn,
                                   clean_spoken, from_text, size_for, to_text)

NAMES = dict(DEFAULT_NAMES)


def sample():
    return Transcript("T", [Segment("Eins", [
        Turn(HOST, "Was ist das?", ["S1"]), Turn(EXPERT, "Das: ein Test.", ["S1", "S2"], warning="unklar"),
        Turn(HOST, "Mhm.", [], True), Turn(EXPERT, "Weiter geht es.")])], dict(NAMES), {"S1": "a", "S2": "b"})


class FakeLLM:
    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def generate_json(self, prompt, **_kw):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_text_roundtrip_keeps_everything():
    t = sample()
    assert from_text(to_text(t), t).to_dict() == t.to_dict()
    assert Transcript.from_dict(json.loads(json.dumps(t.to_dict()))).to_dict() == t.to_dict()


def test_edited_turn_loses_old_warning():
    t = sample()
    edited = from_text(to_text(t).replace("ein Test", "ein anderer Test"), t)
    assert edited.turns()[1].warning == ""


@pytest.mark.parametrize("text", ["Hans: Hallo", "nur Text", "", "# Titel"])
def test_bad_text_is_reported(text):
    with pytest.raises(PodcastError):
        from_text(text, sample())


def test_clean_spoken():
    assert clean_spoken("**Hallo** (lacht) du [S1] .") == "Hallo du."
    assert clean_spoken(None) == ""


def test_sizes():
    assert size_for("brief", "long")[0] == 1
    assert size_for("deep_dive", "long") > size_for("deep_dive", "short")


def test_sources_are_numbered_and_short_ones_dropped():
    out = plan.split_sections([("d", "A", "x" * 200), ("d", "B", "kurz"), ("d", "C", "y" * 300)],
                              lambda b, _n: [b[:150], b[150:]], lambda d: d.upper())
    assert [s.key for s in out] == ["S1", "S2", "S3", "S4"] and out[0].title == "D: A"


def test_one_failed_section_does_not_stop_the_rest():
    src = [plan.Source("S1", "a", "x"), plan.Source("S2", "b", "y"), plan.Source("S3", "c", "z")]
    llm = FakeLLM({"facts": ["F"]}, RuntimeError("weg"), None)
    assert [s.key for s in plan.extract_facts(llm, src)] == ["S1"]


def test_connection_failure_is_not_hidden():
    with pytest.raises(RuntimeError, match="weg"):
        plan.extract_facts(FakeLLM(RuntimeError("weg")), [plan.Source("S1", "a", "x")])


def test_no_facts_is_an_error():
    with pytest.raises(PodcastError):
        plan.extract_facts(FakeLLM({"facts": []}), [plan.Source("S1", "a", "x")])


def test_facts_block_keeps_every_source():
    src = [plan.Source(f"S{i}", "t", "b", ["f" * 300] * 6) for i in range(1, 41)]
    text = plan.facts_block(src, 5000)
    assert all(f"[S{i}]" in text for i in range(1, 41))


def test_plan_drops_unknown_sources():
    p = plan.parse_plan({"title": "T", "segments": [
        {"title": "A", "sources": ["S1", "S9"]}, {"title": "B", "sources": ["S9"]}, "x"]}, {"S1"}, 5)
    assert [s.sources for s in p.segments] == [["S1"]]
    assert plan.parse_plan([], {"S1"}, 2) is None


def turns_json(*pairs):
    return {"turns": [{"speaker": s, "text": t, "sources": ["S1", "S7"]} for s, t in pairs]}


def test_parse_turns_merges_and_filters():
    data = turns_json(("Rosa", "Hallo."), ("rosa", "Noch was."), ("Fremd", "Weg."), ("Robin", "Ja."))
    out = dialogue.parse_turns(data, NAMES, {"S1"}, False)
    assert [(t.role, t.text) for t in out] == [(HOST, "Hallo. Noch was."), (EXPERT, "Ja.")]
    assert out[0].sources == ["S1"]
    assert dialogue.parse_turns("quatsch", NAMES, set(), False) == []


def test_interjection_only_between_turns_of_other_speaker():
    data = {"turns": [{"speaker": "Rosa", "text": "Mhm."}, {"speaker": "Robin", "text": "Das ist so."},
                      {"speaker": "Rosa", "text": "Ach so."}, {"speaker": "Robin", "text": "Genau deshalb."}]}
    out = dialogue.parse_turns(data, NAMES, set(), False)
    assert [t.interjection for t in out] == [False, False, True, False]


def test_check_marks_and_survives_failure():
    seg = sample().segments[0]
    assert dialogue.check_segment(FakeLLM({"problems": [{"number": 1, "reason": "falsch"}, {"number": 99},
                                                        "x"]}), seg, []) == 1
    assert seg.turns[1].warning == "falsch"
    assert dialogue.check_segment(FakeLLM(RuntimeError("x")), seg, []) is None


def test_full_run_with_fake_model():
    long = " ".join(["Wort"] * 200)
    talk = turns_json(("Rosa", long), ("Robin", long))
    llm = FakeLLM({"facts": ["F"]},
                  {"title": "Folge", "hook": "H", "segments": [{"title": "A", "sources": ["S1"]}]},
                  talk, {"problems": []})
    steps = []
    t, notes = pipeline.build_transcript(llm, [plan.Source("S1", "a", "QUELLTEXT")], format_key="deep_dive",
                                         length_key="short", focus="einfach", names=NAMES,
                                         progress=lambda d, n, l: steps.append((d, n)))
    assert t.title == "Folge" and len(t.turns()) == 2 and notes == []
    assert "QUELLTEXT" in llm.prompts[2] and "einfach" in llm.prompts[2]
    assert steps[-1][0] == steps[-1][1]


def test_cancel_stops_the_run():
    def stop():
        raise KeyError("stop")
    with pytest.raises(KeyError):
        pipeline.build_transcript(FakeLLM({"facts": ["F"]}), [plan.Source("S1", "a", "x")],
                                  format_key="brief", length_key="short", focus="", names=NAMES, check=stop)


@pytest.mark.parametrize("bad", ["", "../x", "g" * 16])
def test_bad_ids_are_no_podcast(bad):
    assert pipeline.is_podcast(bad) is False


def test_numbers_are_spoken():
    pytest.importorskip("num2words")
    assert voices.speak_numbers("3,5 % sind viel") == "drei Komma fünf Prozent sind viel"
    assert "dreitausend" in voices.speak_numbers("Es sind 3.000.")
    assert voices.speak_numbers("am 3. Mai") == "am 3. Mai"
    assert voices.speak_numbers("IPv4 und 10.0.0.1") == "IPv4 und 10.0.0.1"
    assert "neunzehnhundert" in voices.speak_numbers("Im Jahr 1995 war das")


def test_missing_voice_is_reported(monkeypatch, tmp_path):
    monkeypatch.setattr(voices, "voice_paths", lambda: {"Robin": tmp_path / "x", "Rosa": tmp_path / "y"})
    with pytest.raises(PodcastError, match="Stimmaufnahme"):
        voices.require_voices(sample())


def test_mix_overlaps_interjection_and_drops_long_one():
    torch = pytest.importorskip("torch")
    from ragapp.podcast.mix import Clip, match_level, mix, trim_silence
    one = torch.full((1, 1000), 0.2)
    wav, starts = mix([Clip(one, EXPERT, False, True), Clip(one[:, :300], HOST, True),
                       Clip(one, EXPERT), Clip(torch.ones(1, 5000), HOST, True)], 1000)
    assert starts[0] == 0 and starts[1] == 0.65 and starts[3] == -1.0
    assert wav.shape[-1] == 1000 + 250 + 1000
    assert float(wav[0, 700]) == pytest.approx(0.3)
    padded = torch.cat([torch.zeros(1, 500), one, torch.zeros(1, 500)], dim=-1)
    assert trim_silence(padded, 1000).shape[-1] == pytest.approx(1080, abs=2)
    assert float(match_level(torch.full((1, 10), 0.5)).max()) == pytest.approx(0.08)


def test_short_real_answer_is_no_interjection():
    from ragapp.podcast.schema import is_interjection
    assert is_interjection("Ach so.") and not is_interjection("Das ist so.") and not is_interjection("Echt?")


def test_questions_are_not_checked_and_block_prefix_is_removed():
    seg = Segment("x", [Turn(HOST, "Stimmt das?")])
    assert dialogue.check_segment(FakeLLM(), seg, []) == 0
    p = plan.parse_plan({"segments": [{"title": "Block 2: Git", "sources": ["S1"]}]}, {"S1"}, 1)
    assert p.segments[0].title == "Git"


def test_short_sentences_share_a_call():
    assert voices.merge_short(["Hm.", "Und wie sieht das nun aus?", "Das ist ein ganz normaler Satz."]) == [
        "Hm. Und wie sieht das nun aus?", "Das ist ein ganz normaler Satz."]
    assert voices.merge_short(["Ein langer erster Satz hier.", "Passt."]) == ["Ein langer erster Satz hier. Passt."]


def test_implausible_take_is_repeated_then_best_kept():
    torch = pytest.importorskip("torch")
    text = "x" * 28                                     # about two seconds
    takes = iter([torch.full((1, 30000), 0.2), torch.full((1, 2000), 0.2)])
    wav, ok = voices.speak_sentence(lambda _t: next(takes), text, 1000)
    assert ok and wav.shape[-1] == 2000
    lengths = iter([30000, 9000, 40000])
    wav, ok = voices.speak_sentence(lambda _t: torch.full((1, next(lengths)), 0.2), text, 1000)
    assert not ok and wav.shape[-1] == 9000


def test_copied_turns_are_dropped():
    old = Turn(HOST, "Das ist ein ziemlich langer Satz, der später noch einmal wörtlich auftaucht, leider.")
    new = Turn(EXPERT, "Hier steht etwas ganz anderes über Kapitalwerte und ihre Berechnung im Unternehmen.")
    assert dialogue.drop_repeats([Turn(HOST, old.text), new, Turn(HOST, "Genau.")], [old]) == [new, Turn(HOST, "Genau.")]
