# ADR-0016: Video is its soundtrack's transcript plus scene frames read by OCR; the viewer plays an H.264 copy

Status: accepted (M12) · Date: 2026-12-01

## Context
Brief §2: video was deferred, "reusing the audio pipeline plus frame extraction"; §8A: video uses the same speech
pipeline on its extracted audio track; §7: Audio/Video locations are start/end ms + word timestamps (+ frame/bbox).
Owner (2026-12-01) chose video as the next milestone (M12) and decided: speech + on-screen text (OCR of scene
frames) + labelled AI vision for frames without text; 500 MB and 60 minutes for video, and audio lowered to 60
minutes too; `.mp4 .mov .m4v .webm .mkv`; evals skipped; no MoviePy. Machine: M2, 8 GB. Evidence D21. Rules that
apply: 1, 2, 3, 4, 5, 6, 7.

## Decision
1. **Speech** goes through the audio pipeline unchanged. Its steps (decode, VAD, diarization, recognition, the
   transcript rendition) moved from the audio extractor into the format-free `transcription/speech.py`, which both
   formats call. A video with no audio track, or no speech, is read from its frames alone.
2. **Scene frames in one decode pass** (`formats/video/frames.py`): ffmpeg hands over one upright frame a second
   (rotation and non-square pixels applied, long side at most 1920). A frame is kept when it differs from the last
   kept frame (> 0.4% of a 160×90 grey thumbnail moved) and has held still for a second (< 0.2%), or after 60 s of
   continuous motion. The first frame is always kept. Only two thumbnails are held at a time. Spike D21: this caught
   every slide change exactly, where a 9×16 difference hash missed 3 of 5 and ffmpeg's `scdet` caught only a cut to
   motion.
3. **Kept frames are OCR'd** with `backend/ocr` (as M10). A frame showing the same words as the scene before it
   extends that scene; blank frames are skipped; at most 400 scenes. Headings on screen become the section path,
   and speech blocks take the section of the last heading shown, so a question about a slide finds what was said
   over it. A frame with fewer than 20 recognised characters is described whole by the vision model (labelled AI,
   as M10); unread ink and figure regions inside frames are not sent (camera footage would trigger them constantly).
4. **Location**: `VideoLocation{kind:"video", regions:[AudioRegion], frames:[{index, start_ms, end_ms, rects}],
   speaker}`. Speech fills `regions` (as audio, over the same transcript rendition); on-screen text fills `frames`
   (the scene and normalised boxes of the upright picture). Labels: "Speaker 2, 12:04–12:31" or "on screen at 12:04".
5. **Playback copy** (`formats/video/playback.py`): H.264 + AAC in MP4, index first. H.264 (8-bit 4:2:0) originals
   are remuxed in seconds with no quality loss; other audio is converted alone; anything else is transcoded with
   libx264 (veryfast, CRF 26, short side ≤ 720). VP9/AV1 were not chosen as the target because Safari's support is
   uneven (WebKit bug 216652; WebM only via MSE). Metadata (phone GPS), subtitles and data streams are dropped.
6. **Large renditions as files**: `ExtractLimits.out_dir` is a directory the pipeline owns and deletes; the extractor
   writes the playback copy there and names it in `ExtractResult.rendition_files`, and the pipeline streams it to
   storage (`Storage.put_file`, hashed in pieces). A 500 MB video never crosses the sandbox pipe as bytes.
   Other renditions: `transcript.json` (as audio), `frames.json` (scene times and titles), `frames.webp` (one
   thumbnail sprite), `poster.webp` (the first scene, painted before any video data arrives).
7. **Detection**: MP4/QuickTime by first box type; Matroska/WebM only with a video track in its header. `.webm` is
   shared with audio, so `registry.detect` now tries every format claiming an extension and takes the first whose
   signature matches (video is listed before audio). An upload cap per format (`upload_limit_mb`): video
   `MAX_VIDEO_MB` 500, everything else `MAX_UPLOAD_MB`.
8. **Corrections** work on video transcripts: a format's `correct()` now receives the version's current blocks, and
   video puts its rebuilt speech blocks back in time order among the unchanged scene blocks.
9. **Viewer**: the audio viewer became the shared `viewers/media/MediaViewer`. Video adds the picture on a dark stage,
   cited on-screen words boxed over it (the image viewer's marks; dashed for AI descriptions) while their scene
   shows, and a scene strip that follows playback, seeks, and carries citation numbers. Watch / Correct modes.
   Navigating to on-screen evidence pauses on the scene.
10. **No MoviePy**: it is an editing library over the same ffmpeg pipe, and brings imageio, imageio-ffmpeg (with its
   own ffmpeg binary), proglog and decorator for nothing this needs.

## Consequences
- No new dependency. ffmpeg's libx264 encoder is used for transcodes. ffmpeg stays a separate program, never
  linked, as in ADR-0014. H.264 patent licensing for a hosted service is not assessed here: it is noted for M-Prod.
- Cost on the M2 (D21): a 60-minute 1080p video adds ~2 min of frame decoding and ~2–3 min of OCR to speech
  (~13–15 min). A remux takes seconds; a transcode ~12 min (8 threads). Real models through the sandbox on a
  205 s clip: 52 s, 963 MB peak.
- Not built: frame text in the viewer's find (it searches the transcript); motion that never holds still is sampled
  once a minute; scenes past 400 are not read; checkpoint/resume (as audio).
