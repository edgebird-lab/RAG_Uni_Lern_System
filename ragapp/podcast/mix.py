"""Step G: place spoken clips on one time line. Pure tensor logic, no models."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

INTERJECTION_GAIN = 0.5
OVERLAP_S = 0.35
MAX_INTERJECTION_S = 1.6      # longer clips are TTS artefacts: text has at most 4 words
EDGE_S = 0.04


@dataclass
class Clip:
    wav: Any                  # torch tensor, shape (1, n)
    role: str
    interjection: bool = False
    starts_segment: bool = False


def trim_silence(wav: Any, sr: int, threshold: float = 0.01) -> Any:
    """Cuts silence at both ends so that our own pauses decide the rhythm."""
    import torch
    loud = torch.nonzero(wav.abs().amax(dim=0) > threshold).flatten()
    if loud.numel() == 0:
        return wav
    edge = int(EDGE_S * sr)
    return wav[:, max(0, int(loud[0]) - edge):int(loud[-1]) + edge + 1]


def match_level(wav: Any, target_rms: float = 0.08) -> Any:
    """Same loudness for both voices; peaks stay below full scale."""
    import torch
    voiced = wav[wav.abs() > 0.01]
    if voiced.numel() == 0:
        return wav
    gain = target_rms / float(torch.sqrt((voiced ** 2).mean()))
    peak = float(wav.abs().max())
    return wav * min(gain, 0.95 / peak)


def gap_seconds(previous: Clip, clip: Clip, position: int) -> float:
    """Pauses vary a little (fixed pattern, so a mix is reproducible)."""
    if clip.starts_segment:
        return 0.9
    if previous.role == clip.role:
        return 0.25
    return (0.18, 0.28, 0.22, 0.34)[position % 4]


def mix(clips: list[Clip], sr: int) -> tuple[Any, list[float]]:
    """Returns (waveform, start time in seconds of every clip; -1.0 = left out)."""
    import torch
    placed: list[tuple[int, Any]] = []
    starts: list[float] = []
    end = 0
    last: Clip | None = None
    for position, clip in enumerate(clips):
        length = int(clip.wav.shape[-1])
        if clip.interjection and last is not None:
            if length > MAX_INTERJECTION_S * sr:
                starts.append(-1.0)
                continue
            start = max(0, end - int(OVERLAP_S * sr))
            placed.append((start, clip.wav * INTERJECTION_GAIN))
            starts.append(start / sr)
            end = max(end, start + length)
            continue                      # ``last`` stays: the other person simply goes on
        start = end if last is None else end + int(gap_seconds(last, clip, position) * sr)
        placed.append((start, clip.wav))
        starts.append(start / sr)
        end = start + length
        last = clip
    out = torch.zeros(1, end)
    for start, wav in placed:
        out[:, start:start + wav.shape[-1]] += wav
    return out.clamp(-1.0, 1.0), starts
