"""Packs several topic blocks into one Gemini request and cuts the answer apart again.

The free Gemini tier counts requests, not characters. Blocks are short (2-3.5k characters), so
one request per block wastes most of the daily quota. Here neighbouring blocks share a request
up to ``limit`` characters; afterwards the audio is split at the quietest moment near the
place where the text of the next block begins.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ragapp.podcast.schema import Transcript, Turn, spoken_only

SEARCH_S = 6.0        # look this far around the estimated border for a pause
WINDOW_S = 0.25       # length of the stretch whose loudness is compared


@dataclass
class Piece:
    title: str
    starts: bool                 # first piece of its topic block (chapter mark, longer pause)
    turns: list[Turn]

    @property
    def chars(self) -> int:
        return sum(len(spoken_only(t.text)) for t in self.turns)


def plan(transcript: Transcript, limit: int,
         split_turns: Callable[[list[Turn], int], list[list[Turn]]]) -> list[list[Piece]]:
    """Requests in speaking order; each holds pieces of at most ``limit`` characters together."""
    requests: list[list[Piece]] = []
    size = 0
    for segment in transcript.segments:
        for index, turns in enumerate(split_turns(segment.turns, limit)):
            piece = Piece(segment.title, index == 0, turns)
            if not requests or size + piece.chars > limit:
                requests.append([])
                size = 0
            requests[-1].append(piece)
            size += piece.chars
    return requests


def turns_of(request: list[Piece]) -> list[Turn]:
    return [turn for piece in request for turn in piece.turns]


def _quietest(samples, start: int, end: int, window: int) -> int:
    """Sample index in the middle of the quietest ``window`` between ``start`` and ``end``."""
    import numpy as np
    stretch = np.abs(samples[start:end].astype("float32"))
    if len(stretch) <= window:
        return (start + end) // 2
    energy = np.convolve(stretch, np.ones(window, dtype="float32"), mode="valid")
    return start + int(np.argmin(energy)) + window // 2


def cut(samples, pieces: list[Piece], rate: int) -> list:
    """Splits one answer into one array per piece (proportional to the text, moved into a pause)."""
    if len(pieces) == 1:
        return [samples]
    total = sum(p.chars for p in pieces) or 1
    length = len(samples)
    search, window = int(SEARCH_S * rate), max(1, int(WINDOW_S * rate))
    borders, done, previous = [], 0, 0
    for piece in pieces[:-1]:
        done += piece.chars
        guess = int(length * done / total)
        low = max(previous + window, guess - search)
        high = min(length - window, guess + search)
        border = _quietest(samples, low, high, window) if low < high else min(max(guess, previous), length)
        borders.append(border)
        previous = border
    edges = [0, *borders, length]
    return [samples[a:b] for a, b in zip(edges, edges[1:])]
