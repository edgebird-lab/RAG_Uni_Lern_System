"""Podcast: delivery style per turn and inline voice tags (no network)."""
import json

from ragapp.podcast import dialogue, gemini_tts as g
from ragapp.podcast.schema import (DEFAULT_NAMES, EXPERT, HOST, Segment, Transcript, Turn, clean_style, from_text,
                                   keep_known_tags, spoken_only, to_text)

NAMES = dict(DEFAULT_NAMES)


def test_style_goes_into_speech_metadata_only_when_set():
    body = g.build_body([Turn(HOST, "Echt?", style="überrascht"), Turn(EXPERT, "Ja.")], NAMES)
    parts = body["contents"][0]["parts"]
    assert parts[0]["speechMetadata"] == {"speaker": "Rosa", "style": "Hochdeutsch, überrascht"}
    assert parts[1]["speechMetadata"] == {"speaker": "Robin"}
    solo = g.build_body([Turn(EXPERT, "Hallo.", style="ruhig")], NAMES)["contents"][0]["parts"][0]
    assert solo["speechMetadata"] == {"style": "Hochdeutsch, ruhig"}
    second = g.build_body([Turn(EXPERT, "Hallo."), Turn(EXPERT, "Tschüss.")], NAMES)["contents"][0]["parts"]
    assert second[0]["speechMetadata"] == {"style": "Hochdeutsch"} and "speechMetadata" not in second[1]


def test_tags_survive_numbers_and_pronunciation_fixes():
    text = g.spoken_text("Das kostet 3 Euro <laugh> per SSH |echt?| <short pause> ja")
    assert "<laugh>" in text and "|echt?|" in text and "<short pause>" in text
    assert "drei" in text and "Es-Es-Ha" in text


def test_every_request_is_german_and_starts_with_the_accent_style():
    body = g.build_body([Turn(HOST, "Was sind 5 Prozent?"), Turn(EXPERT, "Wenig.")], NAMES)
    assert body["generationConfig"]["speechConfig"]["languageCode"] == "de-DE"
    assert body["contents"][0]["parts"][0] == {"text": "Was sind fünf Prozent?",
                                               "speechMetadata": {"speaker": "Rosa", "style": "Hochdeutsch"}}
    assert body["contents"][0]["parts"][1]["speechMetadata"] == {"speaker": "Robin"}


def test_tags_do_not_count_as_speaking_time():
    plain = [Turn(HOST, "x" * 150)]
    tagged = [Turn(HOST, "x" * 150 + " <laugh> <short pause> <throat-clearing>")]
    assert g.plausible(plain, 6.0) and g.plausible(tagged, 6.0)
    assert spoken_only("Ja |mhm| <sigh> klar") == "Ja mhm klar"


def test_model_output_keeps_known_tags_and_style():
    data = {"turns": [{"speaker": "Rosa", "text": "Moment <laugh> mal <räuspert sich> |aha| ok", "style": " (verblüfft) "}]}
    turn = dialogue.parse_turns(data, NAMES, set(), False)[0]
    assert turn.text == "Moment <laugh> mal |aha| ok" and turn.style == "verblüfft"
    assert keep_known_tags("a <short pause> b <boom> c") == "a <short pause> b c"
    assert clean_style("x" * 200) == "x" * 80


def test_style_in_text_form_and_dict_roundtrip():
    t = Transcript("T", [Segment("Eins", [Turn(HOST, "Hm <sigh> gut.", style="nachdenklich, langsam"),
                                          Turn(EXPERT, "Ja.")])], dict(NAMES))
    text = to_text(t)
    assert "Rosa (nachdenklich, langsam): Hm <sigh> gut." in text
    assert from_text(text, t).to_dict() == t.to_dict()
    old = json.loads(json.dumps(t.to_dict()))
    for seg in old["segments"]:
        for turn in seg["turns"]:
            turn.pop("style")              # podcasts saved before styles existed
    assert Transcript.from_dict(old).turns()[0].style == ""


def test_reactions_are_dropped_when_only_one_voice_speaks():
    part = g.build_body([Turn(EXPERT, "Das ist |mhm| wichtig.")], NAMES)["contents"][0]["parts"][0]
    assert part["text"] == "Das ist wichtig."


def test_thousand_euro_is_spoken_in_words():
    out = g.spoken_text("Bei zehn T€ und 16 T€ <sigh> bzw. 2 Mio. € oder 5 TEUR.")
    assert "zehn tausend Euro" in out and "sechzehn tausend Euro <sigh>" in out
    assert "zwei Millionen Euro" in out and "fünf tausend Euro" in out and "€" not in out


def test_german_stage_directions_between_bars_become_tags():
    from ragapp.podcast.schema import keep_known_tags
    assert keep_known_tags("Zu viel Geld. |kurze Pause| Das kostet.") == "Zu viel Geld. <short pause> Das kostet."
    assert keep_known_tags("Na ja |lacht| genau.") == "Na ja <laugh> genau."
    assert keep_known_tags("Puh |(seufzt)| okay. |lange Pause| Weiter.") == "Puh <sigh> okay. <long pause> Weiter."
    assert keep_known_tags("Das kostet |echt?| richtig viel |mhm|.") == "Das kostet |echt?| richtig viel |mhm|."


def test_english_tag_names_between_bars_become_tags():
    from ragapp.podcast.schema import keep_known_tags
    assert keep_known_tags("Teuer. |chuckle| Und weg. |Sigh| Na gut.") == "Teuer. <chuckle> Und weg. <sigh> Na gut."
    assert keep_known_tags("Echt |ach so| klar.") == "Echt |ach so| klar."
