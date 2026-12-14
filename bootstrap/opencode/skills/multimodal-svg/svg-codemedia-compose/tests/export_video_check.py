"""Checks for scripts/export_video.py. Every expected value comes from an oracle outside export_video.py:
  frames    render_frames.cjs screenshots at t = k/fps (a separate renderer run, decoded here)
  counts    ceil(T*fps), T = samples/rate from the <audio> tag or the CSS animation duration (regex here)
  audio     the codeaudio_decode.py CLI WAV, read with the RIFF reader below
  streams   PyAV stream and frame inspection of the written files (in place of ffprobe)
Fixtures: assets/example-kettle.svg (CDATA audio), svg-codevideo/assets/example-paper-boat.svg
(no audio), tests/fixtures/odd-pinwheel.svg (333x201, no audio) and a copy of it with the kettle
track inserted natively as the first <g> (written to the output directory).

Usage: uv run --no-project --with av==19.0.2 --with numpy==2.3.5 python -I export_video_check.py [--out-dir DIR]
Prints one JSON line per check and a summary line; exit 1 when a check fails.
"""
import argparse
import json
import math
import pathlib
import re
import struct
import subprocess
import sys
import tempfile
from fractions import Fraction

import av
import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
SKILL = HERE.parent
S = SKILL.parent
EXPORT = SKILL / "scripts" / "export_video.py"
RENDER = SKILL / "scripts" / "render_frames.cjs"
DECODE = S / "svg-codeaudio" / "scripts" / "codeaudio_decode.py"
KETTLE = SKILL / "assets" / "example-kettle.svg"
BOAT = S / "svg-codevideo" / "assets" / "example-paper-boat.svg"
PINWHEEL = HERE / "fixtures" / "odd-pinwheel.svg"
FPS = 30
FRAME_KS = [0, 17, 36, 45, 60, 72, 101, 119]  # start, lid rattle 1.2-2.4 s, subtitle cue change, end
RESULTS = []


def record(check, ok, **detail):
    RESULTS.append(bool(ok))
    print(json.dumps({"check": check, "pass": bool(ok), **detail}), flush=True)


def export(svg, out, *extra):
    res = subprocess.run([sys.executable, "-I", "-B", str(EXPORT), str(svg), "--out", str(out), "--fps", str(FPS), *extra],
                         stdout=subprocess.PIPE, text=True)
    try:
        info = json.loads(res.stdout)
    except ValueError:
        info = {"errors": ["no JSON: " + res.stdout[-300:]]}
    return res.returncode, info


def read_wav(path):
    data = pathlib.Path(path).read_bytes()
    pos, fmt, payload = 12, None, None
    while pos + 8 <= len(data):
        tag, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        body = data[pos + 8:pos + 8 + size]
        if tag == b"fmt ":
            fmt = struct.unpack("<HHIIHH", body[:16])
        elif tag == b"data":
            payload = body
        pos += 8 + size + (size & 1)
    assert fmt[0] == 3 and fmt[1] == 1 and fmt[5] == 32, fmt
    return fmt[2], np.frombuffer(payload, dtype="<f4").astype(np.float64)


def oracle_wav(svg, tmp):
    wav = pathlib.Path(tmp) / (svg.stem + ".oracle.wav")
    subprocess.run([sys.executable, "-I", "-B", str(DECODE), str(svg), str(wav)], check=True, stdout=subprocess.DEVNULL)
    return read_wav(wav)


def oracle_duration(svg):
    text = svg.read_text(encoding="utf-8")
    tag = re.search(r'<audio xmlns="urn:audio-mdct"[^>]*>', text)
    if tag:
        return Fraction(int(re.search(r'samples="(\d+)"', tag.group(0)).group(1)),
                        int(re.search(r'rate="(\d+)"', tag.group(0)).group(1)))
    return max(Fraction(d) for d in re.findall(r"animation:\s*\S+\s+(\d+(?:\.\d+)?)s", text))


def inspect(path):
    """Streams, decoded RGB frames and decoded audio. YUV frames are converted with the matrix and
    range that the file declares, as a player does."""
    with av.open(str(path)) as box:
        vs = [s for s in box.streams if s.type == "video"]
        aus = [s for s in box.streams if s.type == "audio"]
        info = {"video": [{"codec": s.codec_context.name, "pix_fmt": s.codec_context.pix_fmt, "width": s.width,
                           "height": s.height, "colorspace": int(s.codec_context.colorspace),
                           "color_range": int(s.codec_context.color_range)} for s in vs],
                "audio": [{"codec": s.codec_context.name, "rate": s.rate, "channels": s.codec_context.channels}
                          for s in aus]}
        frames, pts = [], []
        for f in box.decode(video=0):
            pts.append(f.pts * f.time_base)
            if f.format.name.startswith("yuv"):
                frames.append(f.reformat(format="rgb24", src_colorspace=f.colorspace,
                                         src_color_range=f.color_range).to_ndarray())
            else:
                frames.append(f.to_ndarray(format="rgb24"))
        info["frame_count"] = len(frames)
        info["video_s"] = float(pts[-1] + Fraction(1, FPS)) if pts else 0.0
        audio = None
        if aus:
            box.seek(0)
            parts = [f.to_ndarray().reshape(-1).astype(np.float64) for f in box.decode(audio=0)]
            audio = np.concatenate(parts)
            info["audio_samples"] = int(audio.size)
            info["audio_s"] = audio.size / aus[0].rate
    return info, frames, audio


def png_rgb(path):
    with av.open(str(path)) as box:
        return next(box.decode(video=0)).to_ndarray(format="rgb24")


def psnr(a, b):
    mse = np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)
    return float("inf") if mse == 0 else 10 * math.log10(255.0 ** 2 / mse)


def lag_ms(ref, got, rate, window=800):
    n = min(ref.size, got.size)
    size = 1 << (2 * n).bit_length()
    corr = np.fft.irfft(np.fft.rfft(got[:n], size) * np.conj(np.fft.rfft(ref[:n], size)), size)
    lags = np.r_[np.arange(0, window + 1), np.arange(-window, 0)]
    best = int(lags[int(np.argmax(corr[lags]))])  # got[i + best] matches ref[i]
    a, b = (ref[:n - best], got[best:n]) if best >= 0 else (ref[-best:n], got[:n + best])
    return 1000.0 * best / rate, float(np.corrcoef(a, b)[0, 1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="export-video-check-") as tmp:
        out = pathlib.Path(a.out_dir or tmp)
        out.mkdir(parents=True, exist_ok=True)

        # Native-embedding fixture: the kettle track moved from CDATA to the first <g> of the pinwheel.
        cdata = re.search(r"<!\[CDATA\[<svg[^>]*>(.*)</svg>\]\]>", KETTLE.read_text(encoding="utf-8"), re.S).group(1)
        pin = PINWHEEL.read_text(encoding="utf-8")
        native = out / "odd-pinwheel-native.svg"
        native.write_text(re.sub(r"(<svg\b[^>]*>)", lambda m: m.group(1) + "\n" + cdata, pin, count=1), encoding="utf-8")
        # Page-error fixture: proves that check 6 can fail.
        broken = out / "page-error.svg"
        broken.write_text(pin.replace("</svg>", '<script>throw new Error("fixture page error")</script></svg>'),
                          encoding="utf-8")

        runs = {
            "kettle.mp4": export(KETTLE, out / "kettle.mp4"),
            "kettle.mkv": export(KETTLE, out / "kettle.mkv", "--lossless"),
            "paper-boat.mp4": export(BOAT, out / "paper-boat.mp4"),
            "odd-pinwheel.mp4": export(PINWHEEL, out / "odd-pinwheel.mp4"),
            "odd-pinwheel-native.mkv": export(native, out / "odd-pinwheel-native.mkv", "--lossless"),
            "odd-pinwheel-native.mp4": export(native, out / "odd-pinwheel-native.mp4"),
        }
        sources = {"kettle.mp4": KETTLE, "kettle.mkv": KETTLE, "paper-boat.mp4": BOAT, "odd-pinwheel.mp4": PINWHEEL,
                   "odd-pinwheel-native.mkv": native, "odd-pinwheel-native.mp4": native}

        # 6. zero console and page errors (and the error path works)
        bad = {k: (rc, v.get("errors")) for k, (rc, v) in runs.items() if rc != 0 or v.get("errors")}
        neg_rc, neg = export(broken, out / "page-error.mp4")
        neg_ok = neg_rc == 1 and any("fixture page error" in e for e in neg.get("errors", [])) \
            and not (out / "page-error.mp4").exists()
        record("6 zero console/page errors", not bad and neg_ok, exports=len(runs), failing=bad,
               negative_fixture={"exit": neg_rc, "errors": neg.get("errors"), "output_written": (out / "page-error.mp4").exists()})
        if bad:
            print(json.dumps({"summary": "exports failed; later checks skipped"}))
            return 1

        # 1. frame exactness against independent render_frames.cjs screenshots
        times = ",".join("%.10f" % (k / FPS) for k in FRAME_KS)
        ref_dir = out / "oracle-frames"
        rf = subprocess.run(["node", str(RENDER), str(KETTLE), str(ref_dir), "--times", times, "--size", "1024x576"],
                            stdout=subprocess.PIPE, text=True)
        refs = [png_rgb(f["png"]) for f in json.loads(rf.stdout)["frames"]]
        _, lossless, _ = inspect(out / "kettle.mkv")
        diffs = {k: int(np.count_nonzero(np.any(lossless[k] != r, axis=2))) for k, r in zip(FRAME_KS, refs)}
        # The pinned frames must differ from each other, or the check could not see a wrong time mapping.
        moving = sum(int(not np.array_equal(refs[i], refs[i + 1])) for i in range(len(refs) - 1))
        record("1a lossless frame k == render_frames(t=k/fps)", rf.returncode == 0 and all(v == 0 for v in diffs.values())
               and moving == len(refs) - 1, ks=FRAME_KS, different_pixels=diffs, distinct_neighbour_refs=moving)
        _, h264, _ = inspect(out / "kettle.mp4")
        scores = {k: round(psnr(h264[k], r), 2) for k, r in zip(FRAME_KS, refs)}
        record("1b H.264 PSNR vs render_frames", min(scores.values()) >= 35, psnr_db=scores,
               min_db=min(scores.values()), note="pass floor 35 dB is this check's own threshold")

        # 2. frame count and duration
        rows = {}
        for name, svg in sources.items():
            info, _, _ = inspect(out / name)
            want = math.ceil(oracle_duration(svg) * FPS)
            gap = abs(info["video_s"] - info["audio_s"]) if "audio_s" in info else None
            rows[name] = {"frames": info["frame_count"], "expected": want, "video_s": info["video_s"],
                          "audio_s": info.get("audio_s"), "gap_s": gap,
                          "ok": info["frame_count"] == want and (gap is None or gap <= 1 / FPS + 1e-9)}
        record("2 frame count = ceil(T*fps); |video-audio| <= 1 frame", all(r["ok"] for r in rows.values()), files=rows)

        # 3. audio
        for name in ("kettle.mkv", "odd-pinwheel-native.mkv"):
            rate, ref = oracle_wav(sources[name], tmp)
            _, _, got = inspect(out / name)
            same_len = got.size == ref.size
            maxdiff = float(np.max(np.abs(got[:ref.size] - ref[:got.size])))
            record("3a lossless audio == codeaudio_decode WAV (%s)" % name, same_len and maxdiff <= 1 / 32768,
                   samples=[int(got.size), int(ref.size)], rate=rate, max_abs_diff=maxdiff, resampling="none (16 kHz both)")
        for name in ("kettle.mp4", "odd-pinwheel-native.mp4"):
            rate, ref = oracle_wav(sources[name], tmp)
            _, _, got = inspect(out / name)
            lag, corr = lag_ms(ref, got, rate)
            record("3b AAC cross-correlation lag (%s)" % name, abs(lag) <= 1.0, lag_ms=lag, correlation=round(corr, 4),
                   samples=[int(got.size), int(ref.size)])

        # 4. even dimensions from an odd viewBox
        dims = {}
        for name in ("odd-pinwheel.mp4", "odd-pinwheel-native.mkv"):
            v = inspect(out / name)[0]["video"][0]
            dims[name] = [v["width"], v["height"]]
        record("4 odd viewBox 333x201 gives even size", all(w % 2 == 0 and h % 2 == 0 for w, h in dims.values()), sizes=dims)

        # 5. no audio track gives no audio stream
        counts = {}
        for name in ("paper-boat.mp4", "odd-pinwheel.mp4"):
            with av.open(str(out / name)) as box:
                counts[name] = len(box.streams.audio)
        record("5 no CodeAudio gives 0 audio streams", all(c == 0 for c in counts.values()), audio_streams=counts)

        # 7. end to end MP4 streams
        def streams(name):
            with av.open(str(out / name)) as box:
                return {"format": box.format.name,
                        "video": [(s.codec_context.name, s.codec_context.pix_fmt, s.width, s.height) for s in box.streams.video],
                        "color": [(int(s.codec_context.colorspace), int(s.codec_context.color_range)) for s in box.streams.video],
                        "audio": [(s.codec_context.name, s.rate, s.codec_context.channels) for s in box.streams.audio]}
        k, b = streams("kettle.mp4"), streams("paper-boat.mp4")
        ok = (k["video"] == [("h264", "yuv420p", 1024, 576)] and k["audio"] == [("aac", 16000, 1)]
              and b["video"] == [("h264", "yuv420p", 1024, 576)] and b["audio"] == [] and "mp4" in k["format"]
              and k["color"] == [(1, 1)])  # BT.709, limited range
        record("7 end-to-end MP4 streams", ok, kettle=k, paper_boat=b,
               outputs=[str(out / "kettle.mp4"), str(out / "paper-boat.mp4")])

    failed = RESULTS.count(False)
    print(json.dumps({"summary": "%d checks, %d failed" % (len(RESULTS), failed)}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
