"""Step F (default): speak a transcript with Google's Gemini voices, several topic blocks per request.

Finished blocks are kept in ``data/podcasts/parts``. After a quota error the next run only
requests what is missing, and an edited podcast only renews the changed blocks.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any, Callable, Optional

from ragapp.podcast import gemini_pack, quota
from ragapp.podcast.schema import TAG, PodcastError, Transcript, Turn, spoken_only
from ragapp.podcast.voices import Progress, speak_numbers

API = "https://generativelanguage.googleapis.com/v1beta/models"
VOICES = {"Rosa": "Aoede", "Robin": "Charon"}
RATE = 24000
MAX_CHARS = 7000              # about 8 minutes of speech: the free tier counts requests, an answer may last ~10 min
TRIES = 4
SEGMENT_PAUSE_S = 0.8
PART_PAUSE_S = 0.25
KEEP_PARTS_DAYS = 60
# Without a language the model guesses it from the text and sometimes starts with an English accent (17.12.2026,
# "Stell dir vor" sounded American). Google: accents are steered by a style prompt, so the first part says it too.
LANGUAGE = "de-DE"
ACCENT = "Hochdeutsch"


def _key_file() -> Path:
    from ragapp.config import DATA_DIR
    return DATA_DIR / "gemini.key"


def load_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        try:
            key = _key_file().read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            key = ""
    if not key:
        raise PodcastError(f"Der Gemini-Schlüssel fehlt. Speichere ihn in {_key_file()}.")
    return key


def has_key() -> bool:
    try:
        return bool(load_key())
    except PodcastError:
        return False


def split_turns(turns: list[Turn], limit: int = 0) -> list[list[Turn]]:
    """Groups turns into requests of at most ``limit`` characters (a longer turn stands alone)."""
    limit = limit or MAX_CHARS
    groups: list[list[Turn]] = []
    size = 0
    for turn in turns:
        if not groups or size + len(turn.text) > limit:
            groups.append([])
            size = 0
        groups[-1].append(turn)
        size += len(turn.text)
    return groups


UNITS = ((re.compile(r"\s*\b(?:T€|TEUR|Tsd\.\s*€)"), " tausend Euro"), (re.compile(r"\s*\bMio\.\s*€"), " Millionen Euro"))


def spoken_text(text: str) -> str:
    """Numbers and pronunciation fixes for the words only; voice tags pass unchanged. "16 T€" is said as "sechzehn tausend Euro"."""
    from ragapp import audio_overview as ao
    for pattern, words in UNITS:
        text = pattern.sub(words, text)
    out, last = [], 0
    for match in TAG.finditer(text):
        out += [ao._apply_pronunciation_fixes(speak_numbers(text[last:match.start()])), match.group(0)]
        last = match.end()
    out.append(ao._apply_pronunciation_fixes(speak_numbers(text[last:])))
    return "".join(out)


def build_body(turns: list[Turn], names: dict[str, str]) -> dict:
    """Request in the form the 3.8 models expect: one part per turn with speaker and optional style."""
    used = {t.role for t in turns}
    unknown = sorted(names[r] for r in used if names[r] not in VOICES)
    if unknown:
        raise PodcastError(f"Für {', '.join(unknown)} gibt es keine Gemini-Stimme.")
    parts: list[dict] = []
    for index, turn in enumerate(turns):
        text = turn.text if len(used) > 1 else re.sub(r"\s*\|[^|\n]{1,30}\|", "", turn.text)   # nobody to react
        part: dict[str, Any] = {"text": spoken_text(text)}
        meta = {"speaker": names[turn.role]} if len(used) > 1 else {}
        style = ", ".join(x for x in (ACCENT if index == 0 else "", getattr(turn, "style", "")) if x)
        if style:
            meta["style"] = style
        if meta:
            part["speechMetadata"] = meta
        parts.append(part)

    def voice(role: str) -> dict:
        return {"prebuiltVoiceConfig": {"voiceName": VOICES[names[role]]}}
    if len(used) == 1:
        speech: dict = {"voiceConfig": voice(next(iter(used)))}
    else:
        speech = {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [
            {"speaker": names[r], "voiceConfig": voice(r)} for r in sorted(used)]}}
    speech["languageCode"] = LANGUAGE
    return {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": speech}}


def _post(model: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"{API}/{model}:generateContent", data=json.dumps(body).encode("utf-8"),
        headers={"x-goog-api-key": load_key(), "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=300) as reply:
        return json.load(reply)


def _pause(seconds: float, check: Optional[Callable[[], None]]) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check:
            check()
        time.sleep(min(1.0, max(0.0, end - time.monotonic())))


def explain(code: int, text: str, model: str = "") -> PodcastError:
    if code == 429 and model and quota.daily_limit(text):
        when = quota.describe_reset(quota.status(model).reset)
        return PodcastError("Das Gemini-Tageslimit ist erreicht. Fertige Teile sind gespeichert. Ab "
                            f"{when} noch einmal vertonen, dann geht es an derselben Stelle weiter.")
    if code == 429:
        return PodcastError("Das Gemini-Limit ist erreicht. Fertige Teile sind gespeichert. Später noch "
                            "einmal vertonen, dann geht es an derselben Stelle weiter.")
    if code == 402:
        return PodcastError("Für dieses Google-Konto ist kein Guthaben mehr da.")
    if code in (401, 403) or (code == 400 and "API key" in text):
        return PodcastError("Google lehnt den Gemini-Schlüssel ab. Bitte einen neuen Schlüssel speichern.")
    if code == 404:
        return PodcastError("Dieses Gemini-Modell gibt es nicht (mehr). Siehe PODCAST_GEMINI_MODEL.")
    return PodcastError(f"Gemini meldet Fehler {code}: {text[:200]}")


def to_pcm(data: bytes) -> bytes:
    """16-bit mono samples. New models send a WAV file, older ones raw samples."""
    if data[:4] != b"RIFF":
        return data[:len(data) // 2 * 2]
    try:
        with wave.open(io.BytesIO(data)) as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (RATE, 1, 2):
                raise PodcastError("Gemini hat ein unerwartetes Tonformat geschickt.")
            return wav.readframes(wav.getnframes())
    except (wave.Error, EOFError) as exc:
        raise PodcastError(f"Gemini hat kaputten Ton geschickt: {exc}") from exc


def plausible(turns: list[Turn], seconds: float) -> bool:
    """Catches answers that stop early or never end."""
    expected = sum(len(spoken_only(t.text)) for t in turns) / 15.0
    expected += 0.8 * sum(t.text.count("<long pause>") for t in turns)
    return expected * 0.55 <= seconds <= expected * 1.9 + 4


def request_part(turns: list[Turn], names: dict[str, str], model: str,
                 check: Optional[Callable[[], None]] = None) -> tuple[bytes, bool]:
    """(samples, plausible). Waits out short limits, reports a daily limit at once."""
    body = build_body(turns, names)
    last: bytes = b""
    error = PodcastError("Gemini hat keinen Ton geschickt. Bitte noch einmal versuchen.")
    for attempt in range(TRIES):
        if check:
            check()
        try:
            reply = _post(model, body)
            quota.count(model)
            part = reply["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
            last = to_pcm(base64.b64decode(part))
            if plausible(turns, len(last) / 2 / RATE):
                return last, True
            if attempt >= 1:          # a second odd take is kept and reported
                return last, False
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            limit = quota.daily_limit(text) if exc.code == 429 else None
            if limit:
                quota.reached(model, limit)
            elif exc.code != 429:
                quota.count(model)    # Google may count failed requests too
            error = explain(exc.code, text, model)
            daily = re.search(r"per ?day|limit: 0\b", text, re.IGNORECASE)
            if exc.code not in (429, 500, 502, 503, 504) or (exc.code == 429 and daily):
                raise error from exc
            hint = re.search(r'"retryDelay":\s*"(\d+)', text)
            if attempt + 1 < TRIES:
                _pause(min(90, int(hint.group(1)) + 2 if hint else 15 * (attempt + 1)), check)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            error = PodcastError(f"Keine Verbindung zu Google: {exc}")
            if attempt + 1 < TRIES:
                _pause(5, check)
        except (KeyError, IndexError, TypeError, ValueError):
            if attempt + 1 < TRIES:
                _pause(3, check)
    if last:
        return last, False
    raise error


def part_path(turns: list[Turn], names: dict[str, str], model: str) -> Path:
    from ragapp.config import DATA_DIR
    digest = hashlib.sha256(json.dumps([model, build_body(turns, names)], sort_keys=True).encode()).hexdigest()
    return DATA_DIR / "podcasts" / "parts" / f"{digest[:24]}.pcm"


def missing_parts(transcript: Transcript, model: str) -> tuple[int, int]:
    """(requests still needed, requests in total) for this text."""
    groups = requests_for(transcript)
    open_parts = 0
    for request in groups:
        path = part_path(gemini_pack.turns_of(request), transcript.names, model)
        open_parts += not (path.is_file() and path.stat().st_size)
    return open_parts, len(groups)


def requests_for(transcript: Transcript) -> list[list[gemini_pack.Piece]]:
    return gemini_pack.plan(transcript, MAX_CHARS, split_turns)


def prune_parts(folder: Path, days: int = KEEP_PARTS_DAYS) -> None:
    for path in folder.glob("*.pcm"):
        try:
            if path.stat().st_mtime < time.time() - days * 86400:
                path.unlink()
        except OSError:
            continue


def synthesize(transcript: Transcript, output: Path, *, progress: Progress = None,
               check: Optional[Callable[[], None]] = None) -> dict:
    """Writes the podcast WAV. Same result as ``voices.synthesize``."""
    import numpy as np
    import torch
    import torchaudio
    from ragapp import audio_overview as ao
    from ragapp.config import settings

    model = settings.PODCAST_GEMINI_MODEL
    jobs = requests_for(transcript)
    if not jobs:
        raise PodcastError("Kein vertonbarer Text gefunden.")
    load_key()
    pieces: list[Any] = []
    chapters: list[dict] = []
    odd: list[dict] = []
    position = 0
    for done, request in enumerate(jobs):
        if check:
            check()
        if progress:
            progress(done, len(jobs), request[0].title)
        turns = gemini_pack.turns_of(request)
        path = part_path(turns, transcript.names, model)
        if path.is_file() and path.stat().st_size:
            pcm, good = path.read_bytes(), True
        else:
            pcm, good = request_part(turns, transcript.names, model, check)
            if good:                  # odd takes are not kept, so the next run tries again
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(".tmp")
                temporary.write_bytes(pcm)
                temporary.replace(path)
        if not good:
            odd.append({"index": done, "text": f"{request[0].title}: {turns[0].text[:80]}"})
        samples = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768.0
        for piece, audio in zip(request, gemini_pack.cut(samples, request, RATE)):
            if pieces:
                gap = np.zeros(int(RATE * (SEGMENT_PAUSE_S if piece.starts else PART_PAUSE_S)), dtype="float32")
                pieces.append(gap)
                position += len(gap)
            if piece.starts:
                chapters.append({"title": piece.title, "start_s": round(position / RATE, 1)})
            pieces.append(audio)
            position += len(audio)
    if progress:
        progress(len(jobs), len(jobs), "Wird gespeichert")
    wav = torch.from_numpy(np.concatenate(pieces))[None]
    seconds = wav.shape[-1] / RATE
    wav, rate = ao._loudnorm_or_same(wav, RATE)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".part.wav")
    torchaudio.save(str(temporary), wav, rate)
    temporary.replace(output)
    prune_parts(part_path(gemini_pack.turns_of(jobs[0]), transcript.names, model).parent)
    return {"chapters": chapters, "cut_off": odd, "seconds": round(seconds, 1), "skipped": 0,
            "engine": "gemini", "model": model}
