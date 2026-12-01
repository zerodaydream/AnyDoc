# ADR-0014: Audio is transcribed and diarized locally on sherpa-onnx; citations are timed word ranges

Status: accepted (M11) · Date: 2026-12-01

## Context
Brief §2 order: Audio after Images; §8A: most accurate local transcription in a small footprint, swappable
`Transcriber` / `Aligner` / `Diarizer`, FFmpeg + VAD chunking, word timings and confidence, low-confidence words
marked, never presented as verbatim truth; English only, language kept as a parameter. Owner (2026-12-01): speaker
labels in this milestone; `.mp3 .wav .m4a .flac .ogg .opus .webm`; evals skipped for now. Machine: M2, 8 GB.
Evidence D20. Rules that apply: 1, 2, 3, 4, 5, 6, 7.

## Decision
1. **One runtime: sherpa-onnx** (Apache-2.0, CPU, ONNX, no PyTorch). It runs the recogniser, Silero VAD and the
   diarization pipeline, so one dependency covers all three roles and fits next to the embedder in 8 GB.
2. **Recogniser: NVIDIA Parakeet TDT 0.6B v2, int8** (CC-BY-4.0, attribution in README). Best of the three
   candidates on every set (D20), and the only one that returned per-token times in this runtime. Each token
   carries start, duration and log-probability; a word's confidence is exp(mean token log-probability).
3. **Aligner: none.** Parakeet's own word starts measured 26 ms median / 68 ms p95 against exact references, so a
   separate forced aligner would add a model for no measurable gain. The `Aligner` protocol stays for an engine
   without good timings.
4. **Diarizer: pyannote segmentation 3.0 (MIT) + 3D-Speaker CAM++ English (Apache-2.0)**, clustered by distance
   threshold 0.6, then **voices merged across the recording** (`merge_voices`: clusters whose mean embeddings are
   ≥ 0.8 alike are one voice, clusters under 3% of the speech fold into the nearest, each turn re-assigned by its own
   embedding). Without the merge a 110-minute recording gave 28 voices for 5; with it 5, 95.8% right. Speakers are
   anonymous and numbered by first appearance ("Speaker 2"); a voice is never matched to a person. Off with
   `DIARIZATION_ENABLED=false`.
5. **Media through the ffmpeg program** (subprocess, never linked): probe, decode to 16 kHz mono float32, and an AAC
   M4A playback copy (`audio.m4a`, mono 64 kbit/s, faststart). The viewer always plays that copy: every browser plays
   it and seeks it exactly, so transcript times line up (VBR MP3 seeking in browsers does not). PyAV was rejected:
   its wheels bundle x264/x265 (GPL), as pillow-heif was rejected in M10.
6. **Memory**: the decoded recording is kept whole (~230 MB an hour) because clustering compares voices across all
   of it; `MAX_AUDIO_MINUTES` (180) is checked from the header and again while decoding (a lying header stops at the
   limit). Diarization runs first and its models are freed before the recogniser loads. Audio gets its own sandbox
   budget (`ASR_TIMEOUT_S` 7200: 180 min at ~0.45 × real time is ~81 min; `ASR_MEMORY_MB` 3072) through `registry.budget`.
7. **Blocks**: paragraphs of one speaker, split at pauses of 2 s, at a sentence end past 60 words or 40 s, and at
   120 words. Content starts "Speaker N: " when there are several voices, so search, the model and quotes see who
   spoke. `format_metadata.words` = `[char_start, char_end, start_ms, end_ms]` per word; block confidence is the mean
   word confidence, so the validator's existing `low_confidence` flag applies.
8. **Location**: `AudioLocation{kind:"audio", regions:[{start_ms, end_ms, word_start, word_end}], speaker}`, computed
   from the verified quote's words; labelled "Speaker 2, 12:04–12:31".
9. **Models** are fixed files from sherpa-onnx GitHub releases, fetched on first use into `ASR_MODEL_DIR`, each
   checked by SHA-256 and moved into place only after the check (`scripts/fetch_models.py` fetches ahead). A failed
   fetch is a `TransientError`; the sandbox now passes transient errors out, so the job retries instead of failing
   the file.
10. **Viewer** (`viewers/audio/`): player with waveform (from `transcript.json` peaks), ±10 s, speed; transcript in the
   serif voice with speaker dots and start times; the spoken word follows playback (marked through the DOM, not
   re-rendered); any word seeks; low-confidence words (< 0.7) dotted in warn; citations washed in the transcript and
   banded on the waveform, with "Play" for just the cited stretch; find; text zoom.

## Consequences
- New dependency: sherpa-onnx (+ sherpa-onnx-core, ~40 MB). System program: ffmpeg (Homebrew locally, apt in the
  image). ~520 MB of models on disk on first use.
- Speed on the M2 (2 threads, idle machine): the whole extractor 0.22 x real time (D20); an hour of audio takes
  ~13–15 minutes. Progress is reported per step ("Transcribing: 12:00 of 61:00").
- Not built: checkpoint/resume inside one recording (a retry starts the recording again); overlapping speech is
  given to one speaker per word; languages other than English.
- A cut at the 30 s VAD cap can split a word between two stretches (rare: only inside 30 s of unbroken speech).
