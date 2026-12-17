"""Step F: speak a transcript with two cloned Chatterbox voices."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Optional

from ragapp.podcast.mix import Clip, match_level, mix, trim_silence
from ragapp.podcast.schema import PodcastError, Transcript

Progress = Optional[Callable[[int, int, str], None]]

_NUMBER = re.compile(r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?(?![\w]|[.,:]\d)")


def speak_numbers(text: str) -> str:
    """"3,5 %" -> "drei Komma fünf Prozent". Ordinals such as "3. Mai" are left alone."""
    text = re.sub(r"(?<=\d)\s*%", " Prozent", text)
    try:
        from num2words import num2words
    except ImportError:
        return text

    def replace(match: "re.Match[str]") -> str:
        if text[match.end():match.end() + 2] == ". " and text[match.end() + 2:match.end() + 3].isalpha() \
                and match.group(2) is None and len(match.group(1)) <= 2:
            return match.group(0)
        whole = int(match.group(1).replace(".", ""))
        is_year = len(match.group(1)) == 4 and 1100 <= whole <= 1999
        words = num2words(whole, lang="de", to="year" if is_year else "cardinal")
        if match.group(2):
            words += " Komma " + " ".join(num2words(int(d), lang="de") for d in match.group(2))
        return words
    return _NUMBER.sub(replace, text)


MIN_SENTENCE_CHARS = 20
MAX_TRIES = 3


def merge_short(sentences: list[str]) -> list[str]:
    """Chatterbox babbles on fragments like "Hm.", so they share a call with a neighbour."""
    out: list[str] = []
    for sentence in sentences:
        if out and (len(out[-1]) < MIN_SENTENCE_CHARS or len(sentence) < MIN_SENTENCE_CHARS):
            out[-1] += " " + sentence
        else:
            out.append(sentence)
    return out


def duration_ok(text: str, seconds: float) -> bool:
    """Plausible speaking time? The library's own "forcing EOS" log fires on complete sentences too."""
    expected = len(text) / 14.0
    return expected * 0.5 <= seconds <= expected * 1.9 + 1.2


def speak_sentence(generate: Callable[[str], Any], sentence: str, sr: int) -> tuple[Any, bool]:
    """Best of up to ``MAX_TRIES`` takes -> (wave, plausible)."""
    takes = []
    for _try in range(MAX_TRIES):
        wav = trim_silence(generate(sentence).detach().cpu(), sr)
        seconds = wav.shape[-1] / sr
        if duration_ok(sentence, seconds):
            return wav, True
        takes.append((abs(seconds - len(sentence) / 14.0), wav))
    return min(takes, key=lambda t: t[0])[1], False


def voice_paths() -> dict[str, Path]:
    """Reference recording per voice name."""
    from ragapp.config import PROJECT_ROOT, settings
    return {"Robin": PROJECT_ROOT / settings.AUDIO_REFERENCE_WAV,
            "Rosa": PROJECT_ROOT / settings.PODCAST_SECOND_VOICE_WAV}


def require_voices(transcript: Transcript) -> dict[str, Path]:
    known = voice_paths()
    result: dict[str, Path] = {}
    for role in {t.role for t in transcript.turns()}:
        name = transcript.names[role]
        path = known.get(name)
        if path is None or not path.is_file():
            raise PodcastError(f"Für {name} fehlt die Stimmaufnahme ({path or 'unbekannte Stimme'}).")
        result[role] = path
    return result


def synthesize(transcript: Transcript, output: Path, *, progress: Progress = None,
               check: Optional[Callable[[], None]] = None) -> dict:
    """Writes the podcast WAV. Returns segment marks and sentences that stayed cut off."""
    import torch
    import torchaudio
    from ragapp import audio_overview as ao
    from ragapp.config import settings

    paths = require_voices(transcript)
    jobs: list[tuple[str, bool, bool, list[str]]] = []
    marks: list[tuple[int, str]] = []
    for segment in transcript.segments:
        for index, turn in enumerate(segment.turns):
            if index == 0:
                marks.append((len(jobs), segment.title))
            spoken = ao._apply_pronunciation_fixes(speak_numbers(turn.text))
            sentences = merge_short(ao._split_sentences(spoken))
            if sentences:
                jobs.append((turn.role, turn.interjection, index == 0, sentences))
    total = sum(len(j[3]) for j in jobs)
    if not total:
        raise PodcastError("Kein vertonbarer Text gefunden.")

    if not ao.tts_is_loaded():
        ok, message = ao._prepare_vram_for_tts()
        if not ok:
            raise PodcastError(message)
    model = ao._get_tts()
    conditions: dict[str, Any] = {}
    for role, path in paths.items():      # embed each voice once, then only swap
        model.prepare_conditionals(str(path), exaggeration=settings.AUDIO_TTS_EXAGGERATION)
        conditions[role] = model.conds
    options = dict(exaggeration=settings.AUDIO_TTS_EXAGGERATION, cfg_weight=settings.AUDIO_TTS_CFG_WEIGHT,
                   temperature=settings.AUDIO_TTS_TEMPERATURE,
                   repetition_penalty=settings.AUDIO_TTS_REPETITION_PENALTY,
                   min_p=settings.AUDIO_TTS_MIN_P, top_p=settings.AUDIO_TTS_TOP_P)
    clips: list[Clip] = []
    cut_off: list[dict] = []
    done = 0
    for role, interjection, starts, sentences in jobs:
        parts = []
        for sentence in sentences:
            if check:
                check()
            ao._touch_tts()               # keeps the idle watchdog from unloading mid-run
            model.conds = conditions[role]
            wav, plausible = speak_sentence(
                lambda text: model.generate(text, language_id=settings.AUDIO_LANGUAGE, **options),
                sentence, model.sr)
            if not plausible and not interjection:
                cut_off.append({"index": done, "text": sentence})
            parts.append(wav)
            done += 1
            if progress:
                progress(done, total, sentence[:40])
        pause = torch.zeros(1, int(model.sr * settings.AUDIO_TTS_PAUSE_MS / 1000))
        joined = [parts[0]]
        for part in parts[1:]:
            joined += [pause, part]
        clips.append(Clip(match_level(torch.cat(joined, dim=-1)), role, interjection, starts))
    wav, starts_s = mix(clips, model.sr)
    seconds = wav.shape[-1] / model.sr
    wav, rate = ao._loudnorm_or_same(wav, model.sr)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".part.wav")   # an aborted write never replaces a good file
    torchaudio.save(str(temporary), wav, rate)
    temporary.replace(output)
    chapters = [{"title": title, "start_s": round(max(0.0, starts_s[i]), 1)}
                for i, title in marks if i < len(starts_s)]
    return {"chapters": chapters, "cut_off": cut_off, "seconds": round(seconds, 1),
            "skipped": sum(1 for s in starts_s if s < 0)}
