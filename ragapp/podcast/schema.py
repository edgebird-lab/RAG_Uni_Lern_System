"""Data model, presets and the editable text form of a podcast transcript.

Text form (what the user edits)::

    # Segment title
    Rosa: A spoken turn. [S1, S3]
    Robin (nachdenklich): Hm <short pause> gute Frage.
    ~Robin: Mhm.

``~`` marks a short interjection that is mixed quietly over the end of the
previous turn. ``[S1]`` names the source sections a turn is based on.
``(…)`` after the name is the delivery style for the voice (Gemini ``speechMetadata.style``).
Voice tags stay in the text: ``<laugh>``, ``<short pause>`` (events) and ``|mhm|`` (the
other speaker reacts during the turn).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

HOST, EXPERT = "host", "expert"
DEFAULT_NAMES = {HOST: "Rosa", EXPERT: "Robin"}
MAX_INTERJECTION_WORDS = 4
WORDS_PER_MINUTE = 145
MAX_STYLE_CHARS = 80
TAG = re.compile(r"<[a-z][a-z -]{0,30}>|\|[^|\n]{1,30}\|")
# Tags Gemini 3.8 TTS documents (prompting guide, Dec 2026). The model may only use these.
KNOWN_TAGS = frozenset(
    "argh breath cackle cheer chuckle chuckles cough cry exhales gasp giggle groan growl grunt grr "
    "hiss laugh laughter moan pant pff phew scream shout shriek sigh sighs sneeze snicker snort sob "
    "tsk whimper whispers whispering yawn throat-clearing".split()) | {"heavy breath", "short pause", "long pause"}
_LISTENING = frozenset("mhm hm hmm aha ah ach so oh ja genau okay ok klar stimmt verstehe wow krass echt".split())


class PodcastError(RuntimeError):
    """A failure the user should see (no sources, no voice, no usable answer)."""


@dataclass
class Turn:
    role: str
    text: str
    sources: list[str] = field(default_factory=list)
    interjection: bool = False
    warning: str = ""
    style: str = ""                 # how the voice says it, e.g. "überrascht"; empty = natural


@dataclass
class Segment:
    title: str
    turns: list[Turn] = field(default_factory=list)


@dataclass
class Transcript:
    title: str
    segments: list[Segment] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_NAMES))
    sources: dict[str, str] = field(default_factory=dict)   # "S1" -> "file.pdf: section"

    def turns(self) -> list[Turn]:
        return [turn for segment in self.segments for turn in segment.turns]

    def word_count(self) -> int:
        return sum(len(turn.text.split()) for turn in self.turns())

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Transcript":
        return cls(
            title=data["title"],
            segments=[Segment(s["title"], [Turn(**{k: v for k, v in t.items() if k in _TURN_FIELDS})
                                           for t in s["turns"]])
                      for s in data["segments"]],
            names=dict(data["names"]), sources=dict(data.get("sources") or {}))


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    solo: bool
    brief: str


FORMATS: dict[str, Format] = {f.key: f for f in (
    Format("deep_dive", "Deep Dive – lebhaftes Gespräch", False,
           "{host} führt durch die Folge, fragt neugierig nach und bringt Vergleiche aus dem Alltag. "
           "{expert} erklärt anschaulich anhand der Quellen. Die beiden sind nicht immer sofort einer Meinung."),
    Format("brief", "Kurz – ein Sprecher, etwa 2 Minuten", True,
           "{expert} spricht allein und nennt knapp nur die wichtigsten Punkte."),
    Format("critique", "Kritik – Stärken und Schwächen", False,
           "{host} und {expert} beurteilen die Quellen fair: Was ist gut begründet, was fehlt, was ist unklar? "
           "Jede Kritik bezieht sich auf eine konkrete Stelle."),
    Format("debate", "Debatte – zwei Standpunkte", False,
           "{host} und {expert} vertreten zwei gegensätzliche Standpunkte, die sich mit den Quellen begründen "
           "lassen. Beide bleiben fair und ziehen am Ende ein gemeinsames Fazit."),
)}

# key -> (label, number of segments, target words)
LENGTHS: dict[str, tuple[str, int, int]] = {
    "short": ("Kürzer (etwa 5 Minuten)", 3, 5 * WORDS_PER_MINUTE),
    "standard": ("Standard (etwa 12 Minuten)", 5, 12 * WORDS_PER_MINUTE),
    "long": ("Länger (etwa 25 Minuten)", 8, 25 * WORDS_PER_MINUTE),
}


def size_for(format_key: str, length_key: str) -> tuple[int, int]:
    """(number of segments, target words)."""
    if FORMATS[format_key].solo:
        return 1, 2 * WORDS_PER_MINUTE
    _, segments, words = LENGTHS[length_key]
    return segments, words


_TURN_FIELDS = frozenset(Turn.__dataclass_fields__)


def clean_style(text: object) -> str:
    """One short line; long "director's notes" make the Gemini voice drift."""
    text = re.sub(r"[\s()\[\]<>|]+", " ", str(text or "")).strip(" .,;:-")
    return text[:MAX_STYLE_CHARS].strip()


# German stage directions the writing model sometimes puts between bars (|kurze Pause|): Gemini would read them aloud.
STAGE = ((re.compile(r"lange\s+pause", re.I), "<long pause>"), (re.compile(r"pause", re.I), "<short pause>"),
         (re.compile(r"lach", re.I), "<laugh>"), (re.compile(r"kicher|schmunzel|grins", re.I), "<chuckle>"),
         (re.compile(r"seufz", re.I), "<sigh>"), (re.compile(r"atm|luft hol", re.I), "<breath>"))


def stage_to_tag(match: "re.Match[str]") -> str:
    inner = match.group(1)
    if inner.strip().lower() in KNOWN_TAGS:                   # |chuckle|: an English tag written as a reaction
        return f" <{inner.strip().lower()}> "
    for pattern, tag in STAGE:
        if pattern.search(inner):
            return f" {tag} "
    return match.group(0)


def keep_known_tags(text: str) -> str:
    """For model output: unknown <…> tags would be spoken, so they go; |…| reactions stay, but German stage
    directions like |kurze Pause| or |lacht| become the English tag."""
    def check(match: "re.Match[str]") -> str:
        tag = match.group(0)
        return tag if tag.startswith("|") or tag[1:-1].strip() in KNOWN_TAGS else " "
    text = re.sub(r"\|\s*\(?([^|\n]{1,30}?)\)?\s*\|", stage_to_tag, text)
    text = re.sub(r"<[^<>\n]{0,40}>", check, text)
    return re.sub(r"\s+", " ", text).strip()


def spoken_only(text: str) -> str:
    """Text without event tags; |reactions| count as spoken words."""
    return re.sub(r"\s+", " ", TAG.sub(lambda m: m.group(0).strip("|") if m.group(0).startswith("|") else " ", text)).strip()


def clean_spoken(text: str) -> str:
    """Drops markup and stage directions that a voice would read out loud."""
    text = re.sub(r"[*_`#]+", "", str(text or ""))
    text = re.sub(r"\((?:lacht|lachen|seufzt|pause|laughs)\)|\[[^\]]*\]", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"\s+([,.;:!?])", r"\1", text).strip()


def is_interjection(text: str) -> bool:
    """Only listening sounds count; a short real answer must stay a normal turn."""
    words = re.findall(r"\w+", text.casefold())
    return (0 < len(words) <= MAX_INTERJECTION_WORDS and "?" not in text
            and all(word in _LISTENING for word in words))


def to_text(transcript: Transcript) -> str:
    lines: list[str] = []
    for segment in transcript.segments:
        lines += ["", f"# {segment.title}"]
        for turn in segment.turns:
            mark = "~" if turn.interjection else ""
            refs = f" [{', '.join(turn.sources)}]" if turn.sources else ""
            style = f" ({turn.style})" if turn.style else ""
            lines.append(f"{mark}{transcript.names[turn.role]}{style}: {turn.text}{refs}")
    return "\n".join(lines).strip()


def from_text(text: str, base: Transcript) -> Transcript:
    """Parses edited text. Lines without a known speaker are an error, never dropped silently."""
    roles = {name.casefold(): role for role, name in base.names.items()}
    old_warnings = {(t.role, t.text): t.warning for t in base.turns()}
    result = Transcript(base.title, [], dict(base.names), dict(base.sources))
    for number, raw in enumerate((text or "").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            result.segments.append(Segment(line.lstrip("# ").strip() or "Abschnitt"))
            continue
        name, colon, spoken = line.lstrip("~").partition(":")
        style = ""
        styled = re.fullmatch(r"\s*([^()]+?)\s*\(([^()]*)\)\s*", name)
        if styled:
            name, style = styled.group(1), clean_style(styled.group(2))
        role = roles.get(name.strip().casefold())
        if not colon or role is None:
            expected = " oder ".join(f"„{n}:“" for n in base.names.values())
            raise PodcastError(f"Zeile {number} muss mit {expected} beginnen: {line[:60]}")
        refs: list[str] = []
        match = re.search(r"\[(S\d+(?:\s*,\s*S\d+)*)\]\s*$", spoken)
        if match:
            refs = [r.strip() for r in match.group(1).split(",")]
            spoken = spoken[:match.start()]
        spoken = clean_spoken(spoken)
        if not spoken:
            continue
        if not result.segments:
            result.segments.append(Segment("Start"))
        result.segments[-1].turns.append(Turn(
            role, spoken, refs, line.startswith("~") and is_interjection(spoken),
            old_warnings.get((role, spoken), ""), style))
    result.segments = [s for s in result.segments if s.turns]
    if not result.segments:
        raise PodcastError("Das Transkript ist leer.")
    return result
