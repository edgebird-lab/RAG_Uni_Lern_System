# Podcast mit zwei Stimmen

Seite **🎙️ Podcast**: Dokumente wählen, Form und Länge festlegen, Gespräch schreiben lassen, Text prüfen, vertonen.

## Ablauf

1. `plan.py`: wichtige Aussagen je Quellabschnitt sammeln, daraus einen Sendeplan machen
2. `dialogue.py`: je Themenblock ein Gespräch schreiben (natürlicher Ton gleich dabei), danach gegen die Quellen prüfen
3. `schema.py`: Text zum Bearbeiten (`#` Themenblock, `~` leiser Einwurf, `[S1]` Quelle)
4. Vertonen, wählbar auf der Seite (`PODCAST_ENGINE`):
   - `gemini_tts.py` (Standard): Google Gemini. Der Text geht an Google. Die Gratis-Stufe zählt Anfragen (10 am Tag), nicht Zeichen: `gemini_pack.py` packt deshalb benachbarte Themenblöcke in eine Anfrage bis `MAX_CHARS` (7.000 Zeichen, ca. 8 min) und schneidet die Antwort an der leisesten Stelle nahe der Blockgrenze wieder auseinander (Kapitelmarken, Pausen). Fertige Anfragen liegen in `data/podcasts/parts`; eine Änderung von `MAX_CHARS` macht sie ungültig.
   - `voices.py`: Chatterbox mit eigenen Stimmen, alles auf diesem PC
5. `mix.py`: Pausen setzen, kurze Einwürfe über das Satzende legen
6. `pipeline.py`: alles verbinden und speichern

## Dateien

- Stimmen: `data/voice/reference.wav` (Robin), `data/voice/rosa.wav` (Rosa, 40 s)
- Gespräch: `data/podcasts/<id>.json`, Ton: `data/audio_overviews/<id>.wav`
- Der Eintrag steht auch in `audio_overviews`, damit der Hörbuch-Export funktioniert.

## Gemini

- Modell: `PODCAST_GEMINI_MODEL` (Standard `gemini-3.8-flash-tts`)
- Stimmen: vorgefertigte Google-Stimmen, Rosa = Aoede, Robin = Charon
- Schlüssel: zwei Plätze in `ragapp/podcast/gemini_keys.py`: kostenlos `data/gemini.key` (Tageslimit, wird gezählt) und bezahlt `data/gemini-paid.key` (kein Tageslimit, wird nicht gezählt). Beide nur im Datenordner, nie im Git. Die Wahl steht in `data/podcasts/gemini_key.json`; fehlt die Datei des gewählten Platzes, gilt der kostenlose. `GEMINI_API_KEY` überschreibt beides.
- Sprache: jede Anfrage schickt `speechConfig.languageCode` = `de-DE`, der erste Wortwechsel jeder Anfrage bekommt den Stil „Hochdeutsch“ (sonst startete die Stimme manchmal mit amerikanischem Akzent).
- Stimme steuern (3.8-Modelle): `Turn.style` geht als `speechMetadata.style` mit (kurz, z. B. „überrascht“). Im Text englische Tags in spitzen Klammern (`<laugh>`, `<short pause>` …, Liste `schema.KNOWN_TAGS`) und Zwischenrufe `|mhm|`; Zahlen- und Aussprache-Korrekturen lassen Tags unverändert (`gemini_tts.spoken_text`), bei nur einer Stimme fallen `|…|` weg. In der Textform steht der Stil hinter dem Namen: `Rosa (nachdenklich): …`. Ohne Stil und Tags bleibt die Anfrage wie früher, gespeicherte Teile gelten weiter.
- Fertige Blöcke liegen 60 Tage in `data/podcasts/parts/`. Nach einem Limit fehlt dann nur der Rest,
  und nach einer Textänderung werden nur geänderte Blöcke neu gesprochen.
- `quota.py` zählt die Aufnahmen pro Tag (`PODCAST_GEMINI_DAILY_LIMIT`, gratis 10, 0 = ohne Limit). Neustart ist
  Mitternacht in Kalifornien, hier meist 9 Uhr. Andere Programme kennt der Zähler nicht. Meldet Google das
  Limit, gilt Googles Zahl. Ist es erreicht, nach dem Neustart noch einmal vertonen.

Die Quellenprüfung macht ein Sprachmodell. Sie kann Fehler übersehen oder richtige Sätze melden.

Tests: `.venv/bin/python -m pytest -q tests/test_podcast.py tests/test_podcast_gemini.py tests/test_podcast_voice_tags.py`
