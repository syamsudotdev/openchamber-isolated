"""Export a Code* SVG (animation, subtitles, optional CodeAudio track) to a video file.

Usage:
  uv run --no-project --with av==19.0.2 --with numpy==2.3.5 python -I export_video.py <in.svg>
      [--out out.mp4] [--fps 30] [--size WxH | --scale S] [--duration T] [--lossless]
      [--crf 18] [--frames-dir DIR] [--wav out.wav]

Steps:
  1. Frames: Chromium (Playwright; only file: and data: requests; autoplay blocked, so the player
     never drives the clock) pauses every CSS/Web animation and SMIL animation, seeks it to
     t_k = k/fps and takes a screenshot, for k = 0 .. ceil(T*fps)-1. t_k is rounded to whole
     milliseconds (half up), the same seek that render_frames.cjs does.
  2. Audio: codeaudio_decode.py (svg-codeaudio skill) decodes the urn:audio-mdct track, in CDATA
     inside <metadata id="av-export-audio"> or native as the first <g>. No track: no audio stream.
  3. Mux with PyAV (the FFmpeg libraries):
       default     MP4: H.264 (libx264, yuv420p, BT.709 limited range, CRF 18) + AAC, faststart;
       --lossless  MKV: FFV1 (bgr0, RGB values exact) + PCM float32 (decoded samples exact).
T: --duration, else samples/rate of the audio track, else the longest animation duration that
structure_report.py finds. Size: --size, else the root width/height (or viewBox size) times
--scale; each side is rounded to an even number and the SVG is rendered at that size, so no
pixel resampling happens. The audio is cut at the end of the last frame, ceil(T*fps)/fps, so it
never runs past the video (the video always keeps ceil(T*fps) frames).
Progress goes to stderr. Prints JSON; exit 1 on a console or page error, an invalid audio track
or an unknown duration (no output file is written then).
"""
import argparse
import json
import math
import pathlib
import re
import subprocess
import sys
import tempfile
import time
from fractions import Fraction

import av
import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ in this skill or the svg-codeaudio skill
sys.path.insert(0, str(HERE.parent.parent / "svg-codeaudio" / "scripts"))
sys.path.insert(0, str(HERE))

from codeaudio_decode import decode, write_wav  # noqa: E402
from structure_report import report  # noqa: E402

PROGRESS_EVERY = 30

# Same steps as render_frames.cjs: idle 1.5 s until the player's autoplay attempt has failed,
# hide the play hint, pause and seek all animations, wait two animation frames, screenshot.
RENDER_JS = r"""
"use strict";
const fs = require("fs");
const path = require("path");
const pw = require(process.env.PLAYWRIGHT_PATH || "/usr/local/lib/node_modules/playwright");
(async () => {
  const cfg = JSON.parse(fs.readFileSync(0, "utf8"));
  const browser = await pw.chromium.launch({ args: ["--autoplay-policy=document-user-activation-required"] });
  const page = await browser.newPage({ viewport: { width: cfg.width, height: cfg.height } });
  const errors = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/*", (r) => (/^(file|data):/.test(r.request().url()) ? r.continue() : r.abort()));
  await page.goto(cfg.url, { waitUntil: "load" });
  await page.waitForTimeout(1500);
  let animations = 0;
  for (let k = 0; k < cfg.ms.length; k++) {
    animations = await page.evaluate(async (ms) => {
      const svg = document.documentElement;
      const hint = document.getElementById("codeaudio-play-hint");
      if (hint) hint.setAttribute("display", "none");
      if (svg.pauseAnimations) { svg.pauseAnimations(); svg.setCurrentTime(ms / 1000); }
      const anims = document.getAnimations ? document.getAnimations() : [];
      for (const a of anims) { a.pause(); a.currentTime = ms; }
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      return anims.length;
    }, cfg.ms[k]);
    await page.screenshot({ path: path.join(cfg.dir, "f" + String(k).padStart(6, "0") + ".png") });
    if ((k + 1) % cfg.every === 0 || k + 1 === cfg.ms.length)
      console.error(JSON.stringify({ step: "render", done: k + 1, total: cfg.ms.length, errors: errors.length }));
  }
  await browser.close();
  console.log(JSON.stringify({ errors, animations }));
})().catch((e) => { console.log(JSON.stringify({ errors: [String((e && e.stack) || e)], animations: 0 })); process.exit(1); });
"""


def even(x):
    return max(2, 2 * int(x / 2 + 0.5))


def svg_size(text):
    root = re.search(r"<svg\b[^>]*>", text)
    attrs = root.group(0) if root else ""
    num = lambda name: re.search(r'\b%s\s*=\s*["\']\s*([0-9.]+)\s*(?:px)?\s*["\']' % name, attrs)
    w, h = num("width"), num("height")
    if w and h:
        return float(w.group(1)), float(h.group(1))
    vb = re.search(r'\bviewBox\s*=\s*["\']([^"\']+)["\']', attrs)
    if vb:
        parts = [float(v) for v in re.split(r"[\s,]+", vb.group(1).strip())]
        if len(parts) == 4:
            return parts[2], parts[3]
    return 1024.0, 576.0


def audio_embedding(text):
    if re.search(r"<metadata\b[^>]*\bid\s*=\s*[\"']av-export-audio[\"']", text):
        return "cdata"
    return "native" if "urn:audio-mdct" in text else None


def render_frames(svg, width, height, ms, frames_dir):
    cfg = {"url": svg.resolve().as_uri(), "width": width, "height": height, "ms": ms,
           "dir": str(frames_dir), "every": PROGRESS_EVERY}
    res = subprocess.run(["node", "-e", RENDER_JS], input=json.dumps(cfg), stdout=subprocess.PIPE, text=True)
    lines = res.stdout.strip().splitlines()
    out = json.loads(lines[-1]) if lines else {"errors": ["renderer printed nothing"], "animations": 0}
    if res.returncode and not out["errors"]:
        out["errors"].append("renderer exit code %d" % res.returncode)
    return out


def mux(out, frames, fps, width, height, audio, lossless, crf):
    options = {} if lossless else {"movflags": "+faststart"}
    with av.open(str(out), "w", format="matroska" if lossless else "mp4", options=options) as box:
        vs = box.add_stream("ffv1" if lossless else "libx264", rate=fps)
        vs.width, vs.height = width, height
        vs.pix_fmt = "bgr0" if lossless else "yuv420p"
        if lossless:
            vs.options = {"level": "3"}
        else:
            vs.options = {"crf": str(crf), "preset": "medium"}
            cc = vs.codec_context
            cc.colorspace, cc.color_primaries, cc.color_trc, cc.color_range = 1, 1, 1, 1  # BT.709, limited
        if audio is not None:
            rate, samples = audio
            fmt = "flt" if lossless else "fltp"
            ast = box.add_stream("pcm_f32le" if lossless else "aac", rate=rate, layout="mono")
            ast.format = fmt
            if not lossless:
                ast.bit_rate = 96000
            size = 1024
            for start in range(0, len(samples), size):
                chunk = np.ascontiguousarray(samples[start:start + size], dtype=np.float32).reshape(1, -1)
                frame = av.AudioFrame.from_ndarray(chunk, format=fmt, layout="mono")
                frame.sample_rate, frame.pts, frame.time_base = rate, start, Fraction(1, rate)
                box.mux(ast.encode(frame))
            box.mux(ast.encode(None))
        for k, png in enumerate(frames):
            with av.open(str(png)) as src:
                img = next(src.decode(video=0))
            if (img.width, img.height) != (width, height):
                raise RuntimeError("frame %d is %dx%d, expected %dx%d" % (k, img.width, img.height, width, height))
            frame = img.reformat(format="bgr0") if lossless else img.reformat(
                format="yuv420p", dst_colorspace=av.video.reformatter.Colorspace.ITU709,
                dst_color_range=av.video.reformatter.ColorRange.MPEG)  # data must match the stream tags
            frame.pts, frame.time_base = k, 1 / fps
            box.mux(vs.encode(frame))
            if (k + 1) % PROGRESS_EVERY == 0 or k + 1 == len(frames):
                print(json.dumps({"step": "encode", "done": k + 1, "total": len(frames), "errors": 0}),
                      file=sys.stderr, flush=True)
        box.mux(vs.encode(None))


def main():
    ap = argparse.ArgumentParser(description="Export a Code* SVG to MP4 (H.264 + AAC) or lossless MKV.")
    ap.add_argument("svg")
    ap.add_argument("--out", help="output path (default <stem>.mp4, or <stem>.mkv with --lossless)")
    ap.add_argument("--fps", default="30", help="frames per second, integer or fraction such as 30000/1001")
    ap.add_argument("--size", help="WxH in pixels (each side rounded to even)")
    ap.add_argument("--scale", type=float, default=1.0, help="factor on the SVG size when --size is absent")
    ap.add_argument("--duration", help="T in seconds (default: audio duration, else longest animation)")
    ap.add_argument("--lossless", action="store_true", help="MKV with FFV1 video and PCM float32 audio")
    ap.add_argument("--crf", type=int, default=18, help="H.264 quality, lower is better (default 18)")
    ap.add_argument("--frames-dir", help="keep the PNG frames in this directory")
    ap.add_argument("--wav", help="also write the decoded audio track as a float32 WAV")
    a = ap.parse_args()

    started = time.perf_counter()
    svg = pathlib.Path(a.svg)
    text = svg.read_text(encoding="utf-8")
    out = pathlib.Path(a.out or svg.stem + (".mkv" if a.lossless else ".mp4"))
    if a.lossless and out.suffix.lower() != ".mkv":
        sys.exit("--lossless writes Matroska; use an .mkv output path")
    fps = Fraction(a.fps)
    if fps <= 0:
        sys.exit("--fps must be positive")

    embedding = audio_embedding(text)
    audio = decode(text) if embedding else None  # an invalid track stops the export
    if a.wav and audio is not None:
        write_wav(a.wav, *audio)

    if a.duration:
        duration, source = Fraction(a.duration), "option"
    elif audio is not None:
        duration, source = Fraction(len(audio[1]), audio[0]), "audio"
    else:
        ranges = json.loads((HERE.parent / "tests" / "structure_ranges.json").read_text())
        durs = report(svg, ranges)["info"].get("durations") or []
        if not durs:
            sys.exit("no audio track and no animation duration found; pass --duration")
        duration, source = Fraction(str(max(durs))), "animations"
    count = math.ceil(duration * fps)
    if count < 1:
        sys.exit("duration gives no frames")

    if a.size:
        w, h = (float(v) for v in a.size.lower().split("x"))
    else:
        w, h = (v * a.scale for v in svg_size(text))
    width, height = even(w), even(h)

    ms = [math.floor(Fraction(1000 * k) / fps + Fraction(1, 2)) for k in range(count)]
    with tempfile.TemporaryDirectory(prefix="export-video-") as tmp:
        frames_dir = pathlib.Path(a.frames_dir or tmp)
        frames_dir.mkdir(parents=True, exist_ok=True)
        rendered = render_frames(svg, width, height, ms, frames_dir)
        if rendered["errors"]:
            print(json.dumps({"input": str(svg), "errors": rendered["errors"]}, indent=1))
            sys.exit(1)
        if audio is not None:
            keep = min(len(audio[1]), int(Fraction(count, 1) / fps * audio[0]))
            audio = (audio[0], audio[1][:keep])
        frames = [frames_dir / ("f%06d.png" % k) for k in range(count)]
        mux(out, frames, fps, width, height, audio, a.lossless, a.crf)

    print(json.dumps({
        "input": str(svg), "output": str(out), "container": "mkv" if a.lossless else "mp4",
        "duration_s": float(duration), "duration_source": source,
        "video": {"codec": "ffv1" if a.lossless else "h264", "pix_fmt": "bgr0" if a.lossless else "yuv420p",
                  "width": width, "height": height, "fps": str(fps), "frames": count,
                  "seconds": float(count / fps), "animations": rendered["animations"]},
        "audio": None if audio is None else {
            "codec": "pcm_f32le" if a.lossless else "aac", "embedding": embedding,
            "rate": audio[0], "samples": len(audio[1]), "seconds": len(audio[1]) / audio[0]},
        "errors": [], "elapsed_s": round(time.perf_counter() - started, 2)}, indent=1))


if __name__ == "__main__":
    main()
