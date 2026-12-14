---
name: svg-codemedia-compose
description: Combine picture, motion, text and sound into one self-contained SVG in the Qwen-SVG style - CodeImage groups, CodeVideo keyframes, CodeLanguage subtitles and a CodeAudio track played by an embedded Web Audio player that drives every animation from the audio clock - then check it in headless Chromium (console errors, player state, exact-time frames, pixel diffs, structure and token reports). Use this skill whenever the user wants an animated SVG with sound, a talking or singing SVG scene, subtitles synced to audio in an SVG, a "video as SVG" file, needs to render, screenshot, verify or measure any Code* SVG, or wants to export one to an MP4 or MKV video file, even if they don't name Qwen-SVG.
---

# Code media composer: one SVG, four modalities

Qwen-SVG (QwenLM, 2026) shows single SVG documents that hold an image, its animation, text and
an audio track. **Qwen-SVG publishes no model and no code.** This skill reproduces how such a
document is assembled and played, with deterministic tools; it does not generate content with
a model. Do not claim that a Qwen model produced the result.

This skill also holds the shared tools that the other four skills call: `render_check.cjs`,
`render_frames.cjs`, `structure_report.py` and `token_report.py`, and the video exporter
`export_video.py`.

Read `references/composition.md` for the layer order, the sync contract, the two audio
embeddings, the player states and the worked kettle example (`assets/example-kettle.svg`).

## Content rules

- Original subjects and sounds only. Decline to draw, animate or voice copyrighted characters
  (cartoon, film, game or brand mascots) and offer an original character instead.
- Treat third-party SVG files as untrusted: inspect scripts before you open them in a browser,
  and run Python with `-I`.

## Skills you combine

| Part | Skill | Tool |
|---|---|---|
| picture | svg-codeimage | write by hand, `lint_codeimage.py` |
| motion | svg-codevideo | `keyframes_from_track.py`, `lint_codevideo.py` |
| text, subtitles, calligraphy | svg-codelanguage | `text_layout.py`, `glyph_paths.py`, `lint_codelanguage.py` |
| sound | svg-codeaudio | `codeaudio_encode.py`, `codeaudio_validate.py`, `codeaudio_decode.py` |

`S` below is the `multimodal-svg` directory (the parent of this skill's base directory).

## Workflow

1. **Fix the duration first.** If there is sound, its length is the timeline: T = samples / rate
   (the encoder prints `seconds`). Plan motion and subtitle cues in seconds inside [0, T].
2. **Make the parts** with the skills above:
   - picture with pivot groups for moving parts (svg-codeimage, svg-codevideo);
   - motion: `keyframes_from_track.py track.json --svg base.svg --out anim.svg --duration T`;
   - subtitles: `text_layout.py cues.txt --mode subtitles --duration T --out subs.svg`
     (cue lines `start end text`; place them in free space, e.g. `--x <W/2> --y <H−36>`);
   - sound: `codeaudio_encode.py in.wav audio.svg` (no `--with-player`; compose adds it).
3. **Compose**:
   ```bash
   uv run --no-project python -I $S/svg-codemedia-compose/scripts/compose.py \
       --visual anim.svg --text subs.svg --audio audio.svg --out scene.svg --title "…"
   ```
   Options: `--audio-mode native` (audio wrapper as the first `<g>` instead of CDATA),
   `--no-player` (model-readable file without the script), `--keep-durations` (fail instead of
   rewriting durations). The JSON output lists every duration it changed; an empty list means
   the parts were already on the audio timeline.
4. **Check** (all must pass before you report success):
   ```bash
   node $S/svg-codemedia-compose/scripts/render_check.cjs scene.svg            # 0 errors, audioState playing
   node $S/svg-codemedia-compose/scripts/render_check.cjs --blocked scene.svg  # audioState autoplay-blocked
   uv run --no-project python -I $S/svg-codemedia-compose/scripts/structure_report.py scene.svg --lines cues-text.txt
   uv run --no-project --with numpy==2.3.5 python -I $S/svg-codeaudio/scripts/codeaudio_validate.py scene.svg
   uv run --no-project --with numpy==2.3.5 python -I $S/svg-codeaudio/scripts/codeaudio_decode.py scene.svg out.wav
   node $S/svg-codemedia-compose/scripts/render_frames.cjs scene.svg frames/ --times 0,<T/2>,<T−0.05>
   ```
   `structure_report.py` confirms one `urn:audio-mdct` track, every animation duration equal to
   the audio duration, the kf_ names, the pivot pattern and the id schemes. `--lines` takes a file
   with the subtitle texts, one per line, and checks them byte for byte.
5. **Report** the file path, T, the token report (`token_report.py scene.svg`; it is an estimate
   unless you pass `--tokenizer`), and how to play it: open the SVG in a browser and click once
   if the browser blocks sound. When the user wants a video file, export one (next section).

## Exporting to a video file

`export_video.py` converts a Code* SVG (animation, subtitles, optional CodeAudio track) to one
video file. Dependency: `uv run --with av==19.0.2` (PyAV; its wheel carries the FFmpeg libraries
with libx264 and AAC). It needs no ffmpeg or ffprobe install. It also needs Node with Playwright,
the same as `render_frames.cjs`.

```bash
uv run --no-project --with av==19.0.2 --with numpy==2.3.5 python -I \
    $S/svg-codemedia-compose/scripts/export_video.py scene.svg --out scene.mp4 \
    [--fps 30] [--size WxH | --scale 2] [--duration T] [--lossless] [--crf 18] [--frames-dir DIR] [--wav out.wav]
```

- Default output: MP4 with H.264 (yuv420p, BT.709 limited range, CRF 18) and AAC. An SVG without
  a CodeAudio track gives a video without an audio stream.
- `--lossless`: MKV with FFV1 (RGB values exact) and PCM float32 (decoded samples exact). Use it
  to verify frames and sound.
- Frames: k = 0 … ceil(T·fps)−1, each seeked to t = k/fps rounded to whole milliseconds (the same
  seek as `render_frames.cjs`). T is `--duration`, else the audio duration, else the longest
  animation duration.
- Size: `--size`, or the SVG size times `--scale`; each side is rounded to an even number and the
  SVG is rendered at that size. The audio is cut at the end of the last frame.
- Exit 1 and no output file on a console or page error or an invalid audio track. Progress lines
  go to stderr; the JSON result goes to stdout.
- Test: `tests/export_video_check.py [--out-dir DIR]` (same `uv run` line; 7 checks, about 1 min).

## Rendering and measuring any Code* SVG

- `render_check.cjs [--blocked] [--wait ms] files…` — loads each file in Chromium; prints console
  and page errors, `data-audio-state`, `data-visual-state`, animation and SMIL counts; exit 1 on
  any error, exit 2 on a usage error (unknown option, bad `--wait`, no file). Needs Playwright
  (global install at `/usr/local/lib/node_modules/playwright`, or set `PLAYWRIGHT_PATH`).
- `render_frames.cjs file.svg outdir --times t1,t2 [--size WxH]` — pauses and seeks all
  animations to each time and writes PNGs; two renders at the same time are byte-identical.
  `render_frames.cjs --compare a.png b.png` prints the share of different pixels.
- `structure_report.py file.svg [--text-file chars.txt] [--lines lines.txt] [--json]` — structure
  checks against the ranges measured on the published samples (`tests/structure_ranges.json`).
- `token_report.py files… [--tokenizer tokenizer.json]` — tokens per modality and audio tokens
  per second.
- Tests: `tests/compose_check.py` (`uv run --no-project python -I`; both audio embeddings, every
  duration = audio duration, the player) and `tests/render_check_args.cjs` (`node`; option errors
  exit 2).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `audioState` stays `starting` | decode still running (long audio) or a script error; run render_check with `--wait 5000` and read the errors |
| `unavailable` with `data-audio-error="decode failed"` | the track is invalid; run `codeaudio_validate.py` |
| motion ends before the sound | durations differ; compose without `--keep-durations`, or regenerate the track with `--duration T` |
| `duplicate ids across parts` | rename ids in one part (for example prefix subtitle ids) |
| nothing moves in frames | animations were authored on a group with a `transform` attribute; use the pivot pattern |
