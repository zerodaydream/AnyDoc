"""Who spoke when: pyannote segmentation 3.0 + 3D-Speaker CAM++ voice embeddings, clustered by sherpa-onnx, then
voices merged across the whole recording (`merge_voices`). Speakers are anonymous ("Speaker 2"): a voice is never
matched to a person. Runs in the sandbox. Evidence D20."""

from collections.abc import Callable
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from backend.core.config import get_settings
from backend.transcription import models
from backend.transcription.media import SR, Audio
from backend.transcription.types import SpeakerTurn, Word

ENGINE = "pyannote-segmentation-3.0 + campplus-en (sherpa-onnx)"
# Merging (D20): on long recordings the clustering splits one voice into several clusters (110 min: 28 found for
# 5). Clusters whose voices are this similar (cosine of mean embeddings) are one speaker: 0.8 kept two close
# synthetic voices (0.75) apart and joined every split voice (0.81-0.98).
MERGE_SIM = 0.8
MIN_SHARE = 0.03  # a cluster with less of the speech than this is folded into the nearest bigger voice
# A voice heard in one short turn is folded too: its centroid is that turn, so it would always claim it back. A
# 2-minute two-person call (owner sample) got a third speaker from one 3.5 s turn (4.3% of speech, 0.65 alike).
MIN_TURNS, LONE_TURN_MS = 2, 10_000
EMBED_MIN_MS, EMBED_MAX_MS, CENTROID_MIN_MS = 1000, 10_000, 1500

Vector = NDArray[np.float32]
Embed = Callable[[int, int], Vector]  # (start_ms, end_ms) -> unit voice embedding


class Diarizer(Protocol):
    name: str

    def turns(self, audio: Audio, progress: Callable[[float], None]) -> list[SpeakerTurn]:
        """Speaker turns over the whole recording, speakers numbered from 0 in any order."""
        ...


class Pyannote:
    name = ENGINE

    def __init__(self) -> None:
        import sherpa_onnx as so

        s = get_settings()
        seg = models.ensure(models.SEGMENTATION) / "model.int8.onnx"
        emb = models.ensure(models.EMBEDDING) / next(iter(models.EMBEDDING.files))
        cfg = so.OfflineSpeakerDiarizationConfig(
            segmentation=so.OfflineSpeakerSegmentationModelConfig(
                pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(seg)), num_threads=s.asr_threads
            ),
            embedding=so.SpeakerEmbeddingExtractorConfig(model=str(emb), num_threads=s.asr_threads),
            # Distance threshold: 0.6 found 5 of 5 voices in the spike; 0.5 split voices, 0.7 merged them.
            clustering=so.FastClusteringConfig(num_clusters=-1, threshold=s.diarization_threshold),
            min_duration_on=0.3,
            min_duration_off=0.5,
        )
        self._sd: Any = so.OfflineSpeakerDiarization(cfg)
        self._ext: Any = so.SpeakerEmbeddingExtractor(
            so.SpeakerEmbeddingExtractorConfig(model=str(emb), num_threads=s.asr_threads)
        )

    def turns(self, audio: Audio, progress: Callable[[float], None]) -> list[SpeakerTurn]:
        def tick(done: int, total: int) -> int:
            progress(0.95 * done / max(1, total))
            return 0

        result = self._sd.process(audio, callback=tick).sort_by_start_time()
        raw = [SpeakerTurn(round(t.start * 1000), round(t.end * 1000), int(t.speaker)) for t in result]

        def embed(start: int, end: int) -> Vector:
            stream = self._ext.create_stream()
            stream.accept_waveform(SR, audio[start * SR // 1000 : end * SR // 1000])
            stream.input_finished()
            v = np.asarray(self._ext.compute(stream), dtype=np.float32)
            return (v / (float(np.linalg.norm(v)) or 1.0)).astype(np.float32)

        merged = merge_voices(raw, embed)
        progress(1.0)
        return merged


def merge_voices(turns: list[SpeakerTurn], embed: Embed) -> list[SpeakerTurn]:
    """Join clusters that are one voice, fold tiny or one-short-turn ones into the nearest voice, then give every
    turn long enough to embed the nearest remaining voice. Speaker ids in the result are cluster ids of the input."""
    vecs = {i: embed(t.start, min(t.end, t.start + EMBED_MAX_MS)) for i, t in enumerate(turns) if t.ms >= EMBED_MIN_MS}
    speech: dict[int, float] = {}
    sums: dict[int, Vector] = {}
    count: dict[int, int] = {}  # turns behind each voice
    for i, t in enumerate(turns):
        speech[t.speaker] = speech.get(t.speaker, 0) + t.ms
        count[t.speaker] = count.get(t.speaker, 0) + 1
        if i in vecs and t.ms >= CENTROID_MIN_MS:
            sums[t.speaker] = sums.get(t.speaker, 0) + vecs[i] * min(t.ms, EMBED_MAX_MS)
    if not sums:
        return turns
    voices = {k: v / (float(np.linalg.norm(v)) or 1.0) for k, v in sums.items()}
    weight = {k: speech[k] for k in voices}
    parent = {k: k for k in speech}
    while len(voices) > 1:  # agglomerative: join the closest two while they are one voice
        ks = list(voices)
        sim = np.stack([voices[k] for k in ks]) @ np.stack([voices[k] for k in ks]).T
        np.fill_diagonal(sim, -1.0)
        a, b = np.unravel_index(int(np.argmax(sim)), sim.shape)
        if sim[a, b] < MERGE_SIM:
            break
        ka, kb = ks[int(a)], ks[int(b)]
        v = voices[ka] * weight[ka] + voices[kb] * weight[kb]
        voices[ka], weight[ka] = v / (float(np.linalg.norm(v)) or 1.0), weight[ka] + weight[kb]
        count[ka] += count[kb]
        del voices[kb]
        parent[kb] = ka
    total = sum(weight.values())
    kept = {
        k: v
        for k, v in voices.items()
        if weight[k] >= MIN_SHARE * total and (count[k] >= MIN_TURNS or weight[k] >= LONE_TURN_MS)
    } or voices

    def root(k: int) -> int:
        while parent[k] != k:
            k = parent[k]
        return k

    def nearest(v: Vector) -> int:
        return max(kept, key=lambda k: float(v @ kept[k]))

    out: list[SpeakerTurn] = []
    for i, t in enumerate(turns):
        r = root(t.speaker)
        if i in vecs:
            speaker = nearest(vecs[i])
        elif r in kept:
            speaker = r
        elif r in voices:
            speaker = nearest(voices[r])
        else:  # a cluster too short to embed at all: its neighbour's voice
            speaker = out[-1].speaker if out else next(iter(kept))
        out.append(SpeakerTurn(t.start, t.end, speaker))
    return out


def assign(words: list[Word], turns: list[SpeakerTurn]) -> int:
    """Give each word the speaker whose turn overlaps it most (the nearest turn when none does). Speakers are
    renumbered by first appearance. Returns how many speakers the words have."""
    if not turns:
        return 1
    order: dict[int, int] = {}
    j = 0
    for w in words:
        while j + 1 < len(turns) and turns[j].end <= w.start:  # turns are sorted by start; skip those ended
            j += 1
        # Overlap is negative (minus the gap) for a turn that misses the word, so the largest is also the nearest.
        best = max(turns[max(0, j - 2) : j + 4], key=lambda t: min(w.end, t.end) - max(w.start, t.start))
        w.speaker = order.setdefault(best.speaker, len(order))
    return max(1, len(order))
