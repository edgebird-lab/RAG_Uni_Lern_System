"""Podcast page: two voices discuss the chosen documents (logic in ragapp/podcast)."""
from __future__ import annotations

import pathlib
import sys

_p = pathlib.Path(__file__).resolve()
for _anc in _p.parents:
    if (_anc / "ragapp").is_dir():
        sys.path.insert(0, str(_anc))
        break

import streamlit as st

from ragapp.ui._loading import page_boot, skeleton
page_boot("🎙️ Podcast", page_title="Podcast", icon="🎙️", layout="wide", accent="podcast")

from ragapp.ui._style import delete_button

with skeleton("Podcast wird geladen …"):
    from ragapp import audio_convert, audiobook, jobs, manifest
    from ragapp.config import AUDIO_DIR, SUBJECT_LABELS, settings
    from ragapp.llm import list_installed_models
    from ragapp.podcast import gemini_tts, pipeline, quota, voices
    from ragapp.podcast.schema import (EXPERT, FORMATS, HOST, LENGTHS, WORDS_PER_MINUTE, PodcastError,
                                       from_text, to_text)

JOB = "podcast"
st.caption("Zwei Stimmen unterhalten sich über deine Dokumente. Erst entsteht das Gespräch als Text, "
           "den du prüfen kannst. Danach wird es vertont.")


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def _run(title, work) -> None:
    def _task(ctx):
        return work(lambda done, total, label: ctx.progress(label, step=done, total=total), ctx.check)
    if not jobs.start(JOB, title, _task)[1]:
        st.warning("Es läuft schon ein Podcast-Auftrag.")
        return
    st.rerun()


@st.fragment(run_every=2)
def _show_job() -> None:
    job = jobs.get(JOB)
    if job is None or job.status != jobs.RUNNING:
        st.rerun()
    st.markdown(f"##### {job.title}")
    st.progress(min(1.0, job.step / job.total) if job.total else 0.0)
    st.caption(f"{job.message or 'Wird vorbereitet …'} · {job.step} von {job.total or '?'}")
    if st.button("Abbrechen", key="podcast_cancel", disabled=job.cancel_requested):
        jobs.cancel(JOB)


_job = jobs.get(JOB)
if _job is not None and _job.status == jobs.RUNNING:
    _show_job()
    st.stop()
if _job is not None:
    jobs.dismiss(JOB)
    if _job.status == jobs.ERROR:
        st.error(_job.error)
    elif _job.status == jobs.CANCELLED:
        st.info("Abgebrochen.")
    elif isinstance(_job.result, dict):            # a fresh transcript
        st.session_state["podcast_draft"] = _job.result
        st.session_state.pop("podcast_text", None)
    elif _job.result:                              # id of a spoken podcast
        st.session_state.pop("podcast_draft", None)
        st.session_state.pop("podcast_text", None)
        st.session_state.pop(f"podcast_edit_{_job.result}", None)
        st.session_state["podcast_choice"] = _job.result


def _editor(transcript, key: str):
    """Text area plus checks. Returns the parsed transcript or None."""
    for turn in transcript.turns():
        if turn.warning:
            st.warning(f"**{transcript.names[turn.role]}:** {turn.text}\n\nGrund: {turn.warning}")
    text = st.text_area("Gespräch", value=to_text(transcript), height=460, key=key,
                        help="# = neuer Themenblock, ~ = leiser Einwurf, [S1] = Quelle (wird nicht vorgelesen)")
    with st.expander("Quellen"):
        for ref, title in transcript.sources.items():
            st.markdown(f"**{ref}** {title}")
    try:
        parsed = from_text(text, transcript)
    except PodcastError as exc:
        st.error(str(exc))
        return None
    words = parsed.word_count()
    st.caption(f"{words} Wörter, etwa {max(1, round(words / WORDS_PER_MINUTE))} Minuten")
    return parsed


ENGINE_LABELS = {"gemini": "Google Gemini (klingt am natürlichsten)", "chatterbox": "Eigene Stimmen (auf diesem PC)"}


def _quota_line() -> "quota.Status":
    state = quota.status(settings.PODCAST_GEMINI_MODEL)
    if state.limit:
        st.progress(min(1.0, state.used / state.limit),
                    text=f"Gemini heute: {min(state.used, state.limit)} von {state.limit} Aufnahmen benutzt. "
                         f"Neustart {quota.describe_reset(state.reset)}.")
        if not state.confirmed:
            st.caption("Gezählt werden nur Aufnahmen aus dieser App.")
    else:
        st.caption(f"Gemini heute: {state.used} Aufnahmen aus dieser App.")
    return state


def _quota_preview(parsed) -> None:
    """Says before the start whether today's recordings are enough."""
    state = _quota_line()
    if parsed is None:
        return
    try:
        need, total = gemini_tts.missing_parts(parsed, settings.PODCAST_GEMINI_MODEL)
    except PodcastError as exc:
        st.error(str(exc))
        return
    ready = f" ({total - need} von {total} sind schon fertig)" if need < total else ""
    if not need:
        st.success("Alle Aufnahmen sind schon fertig gespeichert. Das Vertonen braucht keine neue.")
    elif state.left is None or need <= state.left:
        st.info(f"Dieser Podcast braucht {need} Aufnahme(n){ready}. "
                + ("" if state.left is None else f"Danach bleiben heute noch {state.left - need}."))
    else:
        st.warning(f"Dieser Podcast braucht {need} Aufnahme(n){ready}, heute sind noch {state.left} übrig. "
                   f"Fertige Teile werden gespeichert. Den Rest vertonst du ab "
                   f"{quota.describe_reset(state.reset)}.")


def _engine_choice(key: str, parsed) -> tuple[str, bool]:
    """(engine, ready). The user always sees when the text leaves the computer."""
    engine = st.radio("Stimmen", list(ENGINE_LABELS), format_func=ENGINE_LABELS.get, horizontal=True, key=key,
                      index=list(ENGINE_LABELS).index(settings.PODCAST_ENGINE)
                      if settings.PODCAST_ENGINE in ENGINE_LABELS else 0)
    if engine == "gemini":
        st.caption("Der Text des Gesprächs wird zum Vertonen an Google geschickt. Je nach Google-Konto kann "
                   "das etwas kosten oder ein Tageslimit haben.")
        if not gemini_tts.has_key():
            st.warning("Der Gemini-Schlüssel fehlt. Speichere ihn in der Datei data/gemini.key.")
            return engine, False
        _quota_preview(parsed)
        return engine, True
    missing = [name for name, path in voices.voice_paths().items() if not path.is_file()]
    if missing:
        st.warning(f"Stimmaufnahme fehlt: {', '.join(missing)}.")
    return engine, not missing


_podcasts = {o["overview_id"]: o for o in manifest.list_audio_overviews()
             if pipeline.is_podcast(o["overview_id"])}
_draft = st.session_state.get("podcast_draft")

if _draft is not None:
    st.markdown("##### Gespräch prüfen")
    for _note in _draft["notes"]:
        st.info(_note)
    _draft["transcript"].title = st.text_input("Titel", value=_draft["transcript"].title,
                                               key="podcast_title").strip() or "Podcast"
    _parsed = _editor(_draft["transcript"], "podcast_text")
    _engine, _ready = _engine_choice("podcast_engine_new", _parsed)
    _c1, _c2 = st.columns(2)
    if _c1.button("🎙️ Jetzt vertonen", type="primary", disabled=_parsed is None or not _ready, width="stretch"):
        _info = {k: _draft[k] for k in ("subject", "doc_ids", "model")}
        _run("Podcast wird vertont", lambda progress, check: pipeline.record(
            _parsed, engine=_engine, progress=progress, check=check, **_info))
    if _c2.button("Verwerfen", width="stretch"):
        st.session_state.pop("podcast_draft")
        st.session_state.pop("podcast_text", None)
        st.rerun()
    st.stop()

if st.session_state.get("podcast_choice") not in _podcasts:
    st.session_state["podcast_choice"] = ""
_choice = st.selectbox("Podcast wählen", ["", *_podcasts], key="podcast_choice",
                       format_func=lambda i: "➕ Neuer Podcast" if not i else _podcasts[i]["title"])

if not _choice:
    if settings.PODCAST_ENGINE == "gemini" and gemini_tts.has_key():
        _quota_line()
    _docs = [dict(d) for d in manifest.list_documents() if d["use_rag"] and d["num_chunks"] > 0]
    if not _docs:
        st.info("Noch keine Dokumente vorhanden. Füge sie auf der Seite 📥 Import hinzu.")
        st.stop()
    _subject = st.selectbox("Fach", [None, *sorted({d["subject"] for d in _docs if d["subject"]})],
                            format_func=lambda s: "Alle" if s is None else SUBJECT_LABELS.get(s, s))
    _by_id = {d["doc_id"]: d for d in _docs if _subject is None or d["subject"] == _subject}
    _ids = st.multiselect("Dokumente", list(_by_id), format_func=lambda i: _by_id[i]["filename"],
                          placeholder="Auswählen …")
    _l, _r = st.columns(2)
    _format = _l.selectbox("Form", list(FORMATS), format_func=lambda f: FORMATS[f].label)
    _length = _r.selectbox("Länge", list(LENGTHS), format_func=lambda x: LENGTHS[x][0],
                           disabled=FORMATS[_format].solo)
    _focus = st.text_input("Schwerpunkt (freiwillig)", max_chars=400,
                           placeholder="z. B. nur Kapitel 2, für Anfänger erklärt")
    _host = _l.radio("Wer fragt?", ["Rosa", "Robin"], horizontal=True,
                     help="Die andere Person erklärt.", disabled=FORMATS[_format].solo)
    _models = [None, *sorted(list_installed_models() or [])]
    _model = _r.selectbox("Sprachmodell", _models, format_func=lambda m: m or
                          f"Standard ({settings.author_model()})")
    _check = st.checkbox("Aussagen gegen die Quellen prüfen (dauert etwas länger)", value=True)
    if st.button("📝 Gespräch schreiben", type="primary", disabled=not _ids):
        _names = {HOST: _host, EXPERT: "Robin" if _host == "Rosa" else "Rosa"}

        def _write(progress, check):
            transcript, notes = pipeline.generate(
                _ids, format_key=_format, length_key=_length, focus=_focus, names=_names, model=_model,
                fact_check=_check, progress=progress, check=check)
            return {"transcript": transcript, "notes": notes, "subject": _subject, "doc_ids": _ids,
                    "model": _model or settings.author_model()}
        _run("Gespräch wird geschrieben", _write)
    st.stop()

try:
    _transcript, _audio = pipeline.load(_choice)
except PodcastError as exc:
    st.error(str(exc))
    st.stop()
_path = AUDIO_DIR / _podcasts[_choice]["audio_path"]
if _path.is_file():
    _start = st.session_state.get(f"podcast_at_{_choice}", 0)
    st.audio(str(_path), start_time=int(_start))
    for _i, _chapter in enumerate(_audio.get("chapters") or []):
        if st.button(f"{_clock(_chapter['start_s'])}  {_chapter['title']}", key=f"podcast_ch_{_choice}_{_i}"):
            st.session_state[f"podcast_at_{_choice}"] = _chapter["start_s"]
            st.rerun()
    for _cut in _audio.get("cut_off") or []:
        st.warning(f"Bitte anhören, diese Stelle klingt vielleicht falsch: {_cut['text']}")
    _l, _r = st.columns(2)
    if _l.button("Als M4A vorbereiten", width="stretch"):
        try:
            st.session_state[f"podcast_m4a_{_choice}"] = audio_convert.convert_wav_bytes(
                _path.read_bytes(), "m4a")
        except audio_convert.AudioConvertError as exc:
            st.error(str(exc))
    if st.session_state.get(f"podcast_m4a_{_choice}"):
        _l.download_button("⬇️ M4A herunterladen", st.session_state[f"podcast_m4a_{_choice}"],
                           file_name=f"{_transcript.title}.m4a", mime="audio/mp4", width="stretch")
    if _r.button("📚 Als Hörbuch exportieren", width="stretch"):
        try:
            _zip = audiobook.export_audiobook([_choice], _transcript.title)
            st.session_state[f"podcast_zip_{_choice}"] = str(_zip)
        except audiobook.AudiobookError as exc:
            st.error(str(exc))
    _zip_path = pathlib.Path(st.session_state.get(f"podcast_zip_{_choice}", ""))
    if _zip_path.is_file():
        _r.download_button("⬇️ ZIP herunterladen", _zip_path.read_bytes(), file_name=_zip_path.name,
                           mime="application/zip", width="stretch")
else:
    st.error("Die Audiodatei fehlt. Bitte neu vertonen.")

with st.expander("Gespräch lesen und bearbeiten"):
    _edited = _editor(_transcript, f"podcast_edit_{_choice}")
    _engine, _ready = _engine_choice(f"podcast_engine_{_choice}", _edited)
    if st.button("Speichern und neu vertonen", disabled=_edited is None or not _ready):
        _run("Podcast wird neu vertont", lambda progress, check: pipeline.record(
            _edited, subject=None, doc_ids=[], model=None, overview_id=_choice, engine=_engine,
            progress=progress, check=check))
with st.expander("Löschen"):
    if delete_button("Podcast löschen", token=f"podcast:{_choice}", key=f"podcast_del_{_choice}",
                     body=f"Podcast **{_transcript.title}** wirklich löschen?"):
        pipeline.delete(_choice)
        st.rerun()
