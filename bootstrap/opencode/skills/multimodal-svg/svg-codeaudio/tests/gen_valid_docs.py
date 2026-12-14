"""Generate random valid CodeAudio documents for differential decoder tests.

Usage: uv run --no-project python -I gen_valid_docs.py <out_dir> [--seed 20261211] [--count 200]

Every document follows references/codeaudio-spec.md: valid rate/hop pairs,
segments on 16-frame boundaries, runs that respect the bin edges N/16, N/4,
N/2, N, zero fillers, 11 bands with knots from frame 0 to frameCount-1, and
noise bands above and below -100 dB. Documents are short (at most 40 frames)
so a decoder in Node finishes each in well under a second.
Writes <out_dir>/gen-NNN.svg and <out_dir>/manifest.json, and prints the seed
and the case count.
"""
import argparse
import json
import math
import pathlib
import random
from fractions import Fraction

HOPS = {16000: [128, 192, 256, 384, 512, 576, 768, 1024, 1152, 1536],
        24000: [192, 384, 576, 768, 1152, 1536]}
BAND_HZ = [0, 150, 300, 500, 800, 1200, 1800, 2500, 3500, 4700, 6200]


def band_edges(rate, hop):
    return [max(0, min(hop, math.ceil(hz * 2 * hop / rate - 0.5))) for hz in BAND_HZ + [rate // 2]]


def fmt_time(frame, hop, rate, rng):
    value = Fraction(frame * hop, rate)
    text = f"{float(value):.7f}".rstrip("0").rstrip(".")
    assert Fraction(text) == value
    if "." in text and rng.random() < 0.1:
        text += "0" * (7 - len(text.split(".")[1]))  # trailing zeros are legal
    return text + "s"


def runs(rng, hop):
    edges = [hop // 16, hop // 4, hop // 2, hop]
    out, pos = [], rng.randrange(0, max(1, hop // 8))
    while pos < hop and len(out) < rng.randint(1, 12):
        limit = min(e for e in edges if e > pos)
        count = rng.randint(1, min(16, limit - pos))
        if rng.random() < 0.15:
            count = min(16, limit - pos)  # end exactly at an edge
        values = [rng.randint(-9, 9) for _ in range(count)]
        if all(v == 0 for v in values):
            values[0] = rng.choice([-9, -4, 3, 9])
        out.append(f"{pos}:" + ",".join(map(str, values)))
        pos += count + rng.randint(0, hop // 6)
        if rng.random() < 0.2:
            pos = min(e for e in edges if e > pos - 1) if pos < hop else pos  # jump to an edge
    return " ".join(out)


def document(rng, index):
    rate = 24000 if rng.random() < 0.3 else 16000
    hop = rng.choice(HOPS[rate])
    shape = rng.random()
    if shape < 0.05:
        samples = 1
    elif shape < 0.15:
        samples = hop * rng.randint(1, 30)
    else:
        samples = rng.randint(1, 38 * hop)
    frame_count = -(-samples // hop) + 1
    dur = Fraction(samples, rate)
    dur_text = (f"{float(dur):.9f}".rstrip("0").rstrip(".") or "0") + "s"
    noise_gain = rng.choice(["0", "0.5", "1", "2", "0.25", "1.75", "0.5"])
    peak = rng.choice(["0.99", "0.99", "0"])
    loud = rng.random() < 0.2
    segs = []
    for start in range(0, frame_count, 16):
        if rng.random() < 0.25:
            continue
        frames = sorted(rng.sample(range(start, min(start + 16, frame_count)),
                                   rng.randint(1, min(16, frame_count - start))))
        base = rng.randint(-40, 20) if loud else rng.randint(-70, -10)
        if rng.random() < 0.03:
            base = rng.choice([-200, 60])
        rows = []
        for t in frames:
            g = rng.randint(-200, 60) if rng.random() < 0.03 else base + rng.randint(-15, 15)
            g = max(-200, min(60, g))
            rows.append(f'<cosine at="{fmt_time(t, hop, rate, rng)}" gainOffsetDb="{g - base}" bins="{runs(rng, hop)}"/>')
        segs.append(f'<g at="{fmt_time(start, hop, rate, rng)}" gainDb="{base}">{"".join(rows)}</g>')
    edges = band_edges(rate, hop)
    bands = []
    for b in range(11):
        n = rng.randint(2, min(24, frame_count)) if frame_count > 2 else 2
        inner = sorted(rng.sample(range(1, frame_count - 1), min(n - 2, max(0, frame_count - 2))))
        knot_frames = [0] + inner + [frame_count - 1]
        quiet = rng.random() < 0.4
        knots = " ".join(
            f"{fmt_time(f, hop, rate, rng)}:{rng.randint(-120, -100) if quiet else rng.randint(-120, 10)}"
            for f in knot_frames)
        bands.append(f'<band lo="{edges[b]}" hi="{edges[b + 1]}" knots="{knots}"/>')
    audio = (f'<audio xmlns="urn:audio-mdct" profile="mdct-r{rate}-h{hop}-q9-legacybg" rate="{rate}" '
             f'samples="{samples}" duration="{dur_text}" noiseGain="{noise_gain}" peak="{peak}">'
             f'<g id="mdct-main">{"".join(segs)}</g><g id="stochastic-background">{"".join(bands)}</g></audio>')
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 80">'
           f'<g id="audio-sound" data-language="und"><metadata>{audio}</metadata></g></svg>')
    return svg, {"file": f"gen-{index:03d}.svg", "rate": rate, "hop": hop, "samples": samples,
                 "frameCount": frame_count, "segments": len(segs), "loud": loud, "peak": peak,
                 "noiseGain": noise_gain}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=20261211)
    ap.add_argument("--count", type=int, default=200)
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(a.seed)
    manifest = []
    for i in range(a.count):
        svg, meta = document(rng, i)
        (out / meta["file"]).write_text(svg, encoding="utf-8")
        manifest.append(meta)
    (out / "manifest.json").write_text(json.dumps({"seed": a.seed, "count": a.count, "docs": manifest}, indent=1))
    print(json.dumps({"seed": a.seed, "count": a.count, "out": str(out)}), flush=True)


if __name__ == "__main__":
    main()
