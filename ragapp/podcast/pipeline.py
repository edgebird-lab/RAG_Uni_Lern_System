"""Glue: documents -> transcript -> audio, plus saving. No Streamlit in here."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Callable, Optional

from ragapp.podcast import dialogue, gemini_tts, plan as planning, voices
from ragapp.podcast.schema import PodcastError, Transcript, size_for, to_text

Progress = Optional[Callable[[int, int, str], None]]
Check = Optional[Callable[[], None]]
ENGINES = {"gemini": gemini_tts, "chatterbox": voices}


def build_transcript(llm, sources: list[planning.Source], *, format_key: str, length_key: str,
                     focus: str, names: dict[str, str], fact_check: bool = True,
                     progress: Progress = None, check: Check = None) -> tuple[Transcript, list[str]]:
    """Pure generation on given sources. Returns (transcript, notes for the user)."""
    def step(done: int, total: int, label: str) -> None:
        if check:
            check()
        if progress:
            progress(done, total, label)

    count, words = size_for(format_key, length_key)
    later = 1 + count * (2 if fact_check else 1)
    total = len(sources) + later
    usable = planning.extract_facts(llm, sources, lambda i, _n, t: step(i, total, f"Lese: {t}"))
    plan = planning.make_plan(llm, usable, format_key, count, focus, names)
    done = len(sources) + 1
    total = done + len(plan.segments) * (2 if fact_check else 1)
    step(done, total, "Sendeplan steht")
    by_key = {s.key: s for s in usable}
    transcript = planning.empty_transcript(plan, usable, names)
    notes: list[str] = []
    unchecked = flagged = 0
    for index, part in enumerate(plan.segments):
        segment = dialogue.write_segment(
            llm, plan, index, by_key, transcript.turns(), format_key=format_key, focus=focus,
            words=max(120, words // len(plan.segments)), names=names)
        transcript.segments.append(segment)
        done += 1
        step(done, total, f"Gespräch: {part.title}")
        if fact_check:
            result = dialogue.check_segment(llm, segment, [by_key[k] for k in part.sources])
            unchecked += result is None
            flagged += result or 0
            done += 1
            step(done, total, f"Geprüft: {part.title}")
    if flagged:
        notes.append(f"{flagged} Aussage(n) sind vielleicht nicht durch die Quellen belegt. Bitte unten prüfen.")
    if unchecked:
        notes.append(f"{unchecked} Themenblock/-blöcke konnten nicht gegen die Quellen geprüft werden.")
    unused = len(usable) - len({k for p in plan.segments for k in p.sources})
    if unused > 0:
        notes.append(f"{unused} von {len(usable)} Quellabschnitten kommen nicht vor. "
                     "Für mehr Inhalt eine längere Folge wählen.")
    return transcript, notes


def generate(doc_ids: list[str], *, format_key: str, length_key: str, focus: str,
             names: dict[str, str], model: Optional[str] = None, fact_check: bool = True,
             progress: Progress = None, check: Check = None) -> tuple[Transcript, list[str]]:
    from ragapp import manifest
    from ragapp.audio_overview import _split_section_body
    from ragapp.config import settings
    from ragapp.llm import get_llm, llm_task
    from ragapp.study_plan import _granular_sections

    def label_of(doc_id: str) -> str:
        row = manifest.get_document(doc_id)
        return Path(row["filename"]).stem if row else doc_id

    sources = planning.split_sections(_granular_sections(doc_ids), _split_section_body, label_of)
    if not sources:
        raise PodcastError("Die gewählten Dokumente enthalten keinen indexierten Text.")
    used = model or settings.author_model()
    with llm_task(used):
        return build_transcript(get_llm(used), sources, format_key=format_key, length_key=length_key,
                                focus=focus, names=names, fact_check=fact_check,
                                progress=progress, check=check)


def _directory() -> Path:
    from ragapp.config import DATA_DIR
    return DATA_DIR / "podcasts"


def _json_path(overview_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{16}", overview_id or ""):
        raise PodcastError("Ungültige Podcast-Kennung.")
    return _directory() / f"{overview_id}.json"


def is_podcast(overview_id: str) -> bool:
    try:
        return _json_path(overview_id).is_file()
    except PodcastError:
        return False


def load(overview_id: str) -> tuple[Transcript, dict]:
    try:
        data = json.loads(_json_path(overview_id).read_text(encoding="utf-8"))
        return Transcript.from_dict(data["transcript"]), data.get("audio") or {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PodcastError(f"Der Podcast lässt sich nicht lesen: {exc}") from exc


def record(transcript: Transcript, *, subject: Optional[str], doc_ids: list[str], model: Optional[str],
           overview_id: Optional[str] = None, engine: Optional[str] = None,
           progress: Progress = None, check: Check = None) -> str:
    """Speaks and saves. The overview row makes player, conversion and audiobook export work."""
    from ragapp import manifest
    from ragapp.config import AUDIO_DIR, settings
    engine = engine or settings.PODCAST_ENGINE
    if engine not in ENGINES:
        raise PodcastError(f"Unbekannte Vertonung: {engine}")
    new = overview_id is None
    overview_id = overview_id or uuid.uuid4().hex[:16]
    target = _json_path(overview_id)
    audio = ENGINES[engine].synthesize(transcript, AUDIO_DIR / f"{overview_id}.wav", progress=progress, check=check)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"transcript": transcript.to_dict(), "audio": audio},
                                 ensure_ascii=False, indent=1), encoding="utf-8")
    if new:
        manifest.create_audio_overview(
            title=transcript.title, subject=subject, doc_ids=doc_ids, script_text=to_text(transcript),
            audio_path=f"{overview_id}.wav", model=model, overview_id=overview_id,
            forced_eos=audio["cut_off"])
    else:
        manifest.update_audio_overview(overview_id, title=transcript.title,
                                       script_text=to_text(transcript), forced_eos=audio["cut_off"])
    return overview_id


def delete(overview_id: str) -> None:
    from ragapp import manifest
    path = _json_path(overview_id)
    manifest.delete_audio_overview(overview_id)
    path.unlink(missing_ok=True)
