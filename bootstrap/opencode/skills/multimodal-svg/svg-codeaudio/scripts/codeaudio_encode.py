"""Encode audio as a CodeAudio SVG (profile mdct-r{rate}-h{hop}-q9-legacybg).

Usage:
  uv run --no-project --with numpy==2.3.5 python -I codeaudio_encode.py <in.wav|in.f32> <out.svg>
      [--rate 16000] [--hop 512] [--qmin 2] [--maxgap 2] [--topk 0] [--knots 24]
      [--noise auto|match|off] [--noise-gain 0.5] [--silence-db -70]
      [--target-tps 1900] [--chars-per-token 1.42] [--background-share 0.25] [--tokenizer tokenizer.json]
      [--kind sound|speech|music] [--language und] [--with-player] [--input-rate 16000]
  ... codeaudio_encode.py --tdac-check <in.wav|in.f32> [--hop 512]

Add `--with tokenizers==0.22.1` to the uv command when you pass --tokenizer.

Format: references/codeaudio-spec.md. Frame t covers decoder mix samples
[t*N, t*N + 2N); the decoder drops the first N samples. Quantization is the q9
square law a = sgn(q) * 10^(g/20) * (|q|/9)^2 with one gain g per coded frame.
Runs hold 1-16 values and never cross the bin edges N/16, N/4, N/2, N. The 11
noise bands carry dB knots on the frame grid from frame 0 to frameCount-1.

Noise layer (--noise): "match" sets each band envelope to the RMS of the coefficients the
quantizer zeroed, which keeps band energy when many bins are dropped (low token budgets);
"off" writes every band at -100 dB (silent). On the test signals at qmin <= 2, "off" gave
equal band energy (within 0.6 dB) and higher SNR and lower LSD than "match", so "auto"
(the default) uses "off" without --target-tps and "match" with it.

Rate control (--target-tps): binary search over the per-frame top-k limit so
that the audio element costs about the target number of tokens per second.
Without --tokenizer the token count is an estimate: characters / --chars-per-token
(Qwen3 and Qwen2.5 tokenizers give about 1.36-1.48 characters per token on
CodeAudio XML). With --tokenizer the real count of that tokenizer is used.

Output JSON: snr_db is the SNR of the decoder output against the input (codeaudio_decode.py:
noise layer, float32 synthesis and the peak limit included).

Input: WAV (PCM 8/16/24/32-bit or IEEE float, any channel count, mixed to
mono) or raw little-endian float32 (.f32, rate from --input-rate). Other rates
are resampled to --rate with an FFT resampler. Maximum 90 s at 16 kHz.
"""
import argparse
import json
import math
import pathlib
import struct
import sys
from fractions import Fraction

import numpy as np

BAND_HZ = [0, 150, 300, 500, 800, 1200, 1800, 2500, 3500, 4700, 6200]
HOPS = (128, 192, 256, 384, 512, 576, 768, 1024, 1152, 1536)
MAX_SAMPLES = 1440000
HERE = pathlib.Path(__file__).resolve().parent


# ----------------------------------------------------------------- audio I/O

def read_audio(path, input_rate=16000):
    """Return (rate, float64 mono samples)."""
    data = pathlib.Path(path).read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return input_rate, np.frombuffer(data, dtype="<f4").astype(np.float64)
    pos, fmt, raw = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        body = data[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            tag, ch, rate, _, _, bits = struct.unpack("<HHIIHH", body[:16])
            if tag == 0xFFFE and len(body) >= 26:
                tag = struct.unpack("<H", body[24:26])[0]
            fmt = (tag, ch, rate, bits)
        elif cid == b"data":
            raw = body
        pos += 8 + size + (size & 1)
    if fmt is None or raw is None:
        raise SystemExit("WAV file without fmt or data chunk")
    tag, ch, rate, bits = fmt
    width = bits // 8
    raw = raw[:len(raw) - len(raw) % (width * ch)]
    if tag == 3 and bits in (32, 64):
        x = np.frombuffer(raw, dtype="<f4" if bits == 32 else "<f8").astype(np.float64)
    elif tag == 1 and bits == 8:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128) / 128
    elif tag == 1 and bits in (16, 32):
        x = np.frombuffer(raw, dtype="<i2" if bits == 16 else "<i4").astype(np.float64) / 2 ** (bits - 1)
    elif tag == 1 and bits == 24:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        x = np.where(v >= 1 << 23, v - (1 << 24), v).astype(np.float64) / 2 ** 23
    else:
        raise SystemExit(f"unsupported WAV format tag {tag} with {bits} bits")
    return rate, x.reshape(-1, ch).mean(axis=1)


def resample(x, src, dst):
    if src == dst:
        return x
    n_out = int(round(len(x) * dst / src))
    spec = np.fft.rfft(x)
    keep = min(len(spec), n_out // 2 + 1)
    out = np.zeros(n_out // 2 + 1, dtype=complex)
    out[:keep] = spec[:keep]
    return np.fft.irfft(out, n_out) * (n_out / len(x))


# ------------------------------------------------------------------ MDCT

def basis(n):
    j = np.arange(2 * n)
    w = np.sin(np.pi * (j + 0.5) / (2 * n))
    c = np.cos(np.pi / n * np.outer(j + 0.5 + n / 2, np.arange(n) + 0.5))
    return w, c


def analyse(x, n):
    """Coefficients c[t, k] for t in 0..frameCount-1 (frameCount = ceil(len/n) + 1)."""
    frames = math.ceil(len(x) / n) + 1
    xp = np.zeros((frames + 1) * n)
    xp[n:n + len(x)] = x
    w, c = basis(n)
    blocks = np.stack([xp[t * n:t * n + 2 * n] for t in range(frames)])
    return (2.0 / n) * (blocks * w) @ c


def synthesise(coef, n, length):
    """Float64 inverse of analyse (main layer only, no Float32 rounding)."""
    w, c = basis(n)
    mix = np.zeros(length + 3 * n)
    for t, row in enumerate(coef):
        mix[t * n:t * n + 2 * n] += w * (c @ row)
    return mix[n:n + length]


# ---------------------------------------------------------------- format

def seconds(t, n, rate):
    value = Fraction(t * n, rate)
    text = f"{float(value):.7f}".rstrip("0").rstrip(".")
    if Fraction(text) != value:
        raise ValueError(f"frame {t} at hop {n} and rate {rate} has no exact 7-decimal time")
    return text + "s"


def check_hop(rate, n):
    if rate not in (16000, 24000):
        raise SystemExit("rate must be 16000 or 24000")
    if n not in HOPS:
        raise SystemExit(f"hop must be one of {HOPS}")
    if Fraction(n, rate) * 10 ** 7 != int(Fraction(n, rate) * 10 ** 7):
        ok = [h for h in HOPS if (Fraction(h, rate) * 10 ** 7).denominator == 1]
        raise SystemExit(f"hop {n} gives inexact frame times at {rate} Hz; use one of {ok}")


def band_edges(n, rate):
    return [max(0, min(n, math.ceil(hz * 2 * n / rate - 0.5))) for hz in BAND_HZ + [rate / 2]]


def runs_for(q, n, maxgap):
    """Run-length text: zero gaps up to maxgap become fillers; runs stop at 16 values and at edges."""
    edges = [n // 16, n // 4, n // 2, n]
    nz = [int(k) for k in np.flatnonzero(q)]
    runs, i = [], 0
    while i < len(nz):
        start = nz[i]
        limit = min(e for e in edges if e > start)
        last = start
        i += 1
        while i < len(nz) and nz[i] - last <= maxgap + 1 and nz[i] - start < 16 and nz[i] < limit:
            last = nz[i]
            i += 1
        runs.append(f"{start}:" + ",".join(str(int(v)) for v in q[start:last + 1]))
    return " ".join(runs)


def simplify(curve, budget):
    """Greedy knot placement: add the frame with the largest linear-interpolation error."""
    keep = {0, len(curve) - 1}
    while len(keep) < min(budget, len(curve)):
        ks = sorted(keep)
        approx = np.interp(np.arange(len(curve)), ks, curve[ks])
        err = np.abs(approx - curve)
        err[ks] = -1
        keep.add(int(np.argmax(err)))
    return sorted(keep)


def quantise(coef, qmin, topk, silence_db):
    frames, n = coef.shape
    peak = np.max(np.abs(coef)) if coef.size else 0.0
    q = np.zeros(coef.shape, dtype=int)
    gains = np.zeros(frames, dtype=int)
    coded = np.zeros(frames, dtype=bool)
    for t in range(frames):
        m = np.max(np.abs(coef[t]))
        if m <= 0 or peak <= 0 or 20 * math.log10(m / peak) < silence_db:
            continue
        g = math.ceil(20 * math.log10(m))
        if g < -200:
            continue
        g = min(g, 60)
        qt = np.rint(9 * np.sqrt(np.abs(coef[t]) / 10 ** (g / 20))).astype(int)
        qt = np.minimum(qt, 9) * np.sign(coef[t]).astype(int)
        qt[np.abs(qt) < qmin] = 0
        if topk:
            order = np.argsort(-np.abs(coef[t]), kind="stable")
            qt[order[topk:]] = 0
        if qt.any():
            q[t], gains[t], coded[t] = qt, g, True
    return q, gains, coded


def build_audio(x, rate, n, q, gains, coded, coef, opts):
    frames = coef.shape[0]
    main = []
    for s in range(0, frames, 16):
        rows = [t for t in range(s, min(s + 16, frames)) if coded[t]]
        if not rows:
            continue
        base = int(np.clip(round(float(np.median(gains[rows]))), -200, 60))
        body = "".join(
            f'<cosine at="{seconds(t, n, rate)}" gainOffsetDb="{int(gains[t] - base)}" '
            f'bins="{runs_for(q[t], n, opts.maxgap)}"/>' for t in rows)
        main.append(f'<g at="{seconds(s, n, rate)}" gainDb="{base}">{body}</g>')
    edges = band_edges(n, rate)
    bands = []
    for b in range(11):
        lo, hi = edges[b], edges[b + 1]
        curve = np.full(frames, -100.0)
        if opts.noise == "match":
            for t in range(frames):
                resid = coef[t, lo:hi][q[t, lo:hi] == 0]
                if resid.size:
                    rms = math.sqrt(float(np.mean(resid ** 2)))
                    if rms > 0:
                        curve[t] = max(-100.0, min(10.0, 20 * math.log10(rms / opts.noise_gain)))
        ks = simplify(curve, opts.knots)
        knots = " ".join(f"{seconds(t, n, rate)}:{int(np.clip(round(curve[t]), -120, 10))}" for t in ks)
        bands.append(f'<band lo="{lo}" hi="{hi}" knots="{knots}"/>')
    duration = Fraction(len(x), rate)
    dur = f"{float(duration):.9f}".rstrip("0").rstrip(".") + "s"
    return (f'<audio xmlns="urn:audio-mdct" profile="mdct-r{rate}-h{n}-q9-legacybg" rate="{rate}" '
            f'samples="{len(x)}" duration="{dur}" noiseGain="{opts.noise_gain:g}" peak="0.99">'
            f'<g id="mdct-main">{"".join(main)}</g><g id="stochastic-background">{"".join(bands)}</g></audio>')


class TokenCounter:
    def __init__(self, path, chars_per_token):
        self.cpt = chars_per_token
        self.tok = None
        if path:
            from tokenizers import Tokenizer  # optional dependency
            self.tok = Tokenizer.from_file(path)

    def __call__(self, text):
        if self.tok is None:
            return len(text) / self.cpt
        return len(self.tok.encode(text, add_special_tokens=False).ids)

    @property
    def label(self):
        return "tokenizer" if self.tok else f"estimate (characters / {self.cpt})"


def encode(x, rate, opts, counter):
    n = opts.hop
    coef = analyse(x, n)
    secs = len(x) / rate

    def attempt(topk):
        q, gains, coded = quantise(coef, opts.qmin, topk, opts.silence_db)
        audio = build_audio(x, rate, n, q, gains, coded, coef, opts)
        return audio, q, gains, coded, counter(audio) / secs

    if not opts.target_tps:
        audio, q, gains, coded, tps = attempt(opts.topk)
        chosen = opts.topk
    else:
        # Give the noise bands about --background-share of the budget: each knot costs
        # about 11 characters ("1.984s:-63 "), and there are 11 bands.
        budget_chars = opts.target_tps * secs * opts.chars_per_token
        opts.knots = min(opts.knots, max(2, int(opts.background_share * budget_chars / (11 * 11))))
        lo, hi = 1, n
        best = None
        while lo <= hi:
            mid = (lo + hi) // 2
            res = attempt(mid)
            if best is None or abs(res[4] - opts.target_tps) < abs(best[1][4] - opts.target_tps):
                best = (mid, res)
            if res[4] > opts.target_tps:
                hi = mid - 1
            else:
                lo = mid + 1
        chosen, (audio, q, gains, coded, tps) = best
        if tps > opts.target_tps * 1.25:
            print(f"warning: {tps:.0f} tokens/s even with one coefficient per frame; "
                  f"use a larger --hop (fewer rows per second)", file=sys.stderr)
    # SNR of what a player hears: the decoder output with the noise layer, float32 synthesis
    # and the peak limit (spec items 11-13), not the float64 main layer before the limit.
    sys.path.insert(0, str(HERE))
    from codeaudio_decode import decode  # noqa: E402 (same directory)
    _, y = decode(f'<svg xmlns="http://www.w3.org/2000/svg"><g id="audio-{opts.kind}"><metadata>{audio}</metadata></g></svg>')
    err = np.sum((x - y.astype(np.float64)) ** 2)
    snr = 10 * math.log10(np.sum(x ** 2) / err) if err > 0 and np.sum(x ** 2) > 0 else float("inf")
    stats = {"rate": rate, "hop": n, "samples": len(x), "seconds": round(secs, 6), "frames": coef.shape[0],
             "coded_frames": int(coded.sum()), "nonzero_coefficients": int((q != 0).sum()), "topk": chosen,
             "noise": opts.noise, "knots_per_band": opts.knots,
             "audio_chars": len(audio), "tokens_per_second": round(tps, 1), "token_count": counter.label,
             "snr_db": round(snr, 2)}
    return audio, stats


def wrap(audio, opts, rate_hint):
    wrapper = (f'<g id="audio-{opts.kind}" data-language="{opts.language}"><metadata>{audio}</metadata></g>')
    script = ""
    if opts.with_player:
        js = (HERE.parent / "assets" / "codeaudio-player.js").read_text(encoding="utf-8")
        script = f"<script><![CDATA[\n{js}\n]]></script>"
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 80">'
            f"{wrapper}{script}</svg>\n")


def self_validate(svg_text):
    sys.path.insert(0, str(HERE))
    from codeaudio_validate import parse  # noqa: E402 (same directory)
    parse(svg_text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inp")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--rate", type=int, default=16000)
    ap.add_argument("--input-rate", type=int, default=16000, help="rate of raw .f32 input")
    ap.add_argument("--hop", type=int, default=512)
    ap.add_argument("--qmin", type=int, default=2)
    ap.add_argument("--maxgap", type=int, default=2)
    ap.add_argument("--topk", type=int, default=0)
    ap.add_argument("--knots", type=int, default=24)
    ap.add_argument("--noise", choices=["auto", "match", "off"], default="auto")
    ap.add_argument("--noise-gain", type=float, default=0.5)
    ap.add_argument("--silence-db", type=float, default=-70.0)
    ap.add_argument("--target-tps", type=float, default=0.0)
    ap.add_argument("--chars-per-token", type=float, default=1.42)
    ap.add_argument("--background-share", type=float, default=0.25,
                    help="with --target-tps: share of the budget for the noise-band knots")
    ap.add_argument("--tokenizer")
    ap.add_argument("--kind", choices=["sound", "speech", "music"], default="sound")
    ap.add_argument("--language", default="und")
    ap.add_argument("--with-player", action="store_true")
    ap.add_argument("--no-validate", action="store_true")
    ap.add_argument("--tdac-check", action="store_true")
    a = ap.parse_args()
    if a.noise == "auto":
        a.noise = "match" if a.target_tps else "off"
    if not 0 <= a.noise_gain <= 2:
        raise SystemExit("--noise-gain must be in 0..2")
    if not 2 <= a.knots:
        raise SystemExit("--knots must be at least 2")
    check_hop(a.rate, a.hop)
    src_rate, x = read_audio(a.inp, a.input_rate)
    x = resample(x, src_rate, a.rate)
    if a.tdac_check:
        y = synthesise(analyse(x, a.hop), a.hop, len(x))
        err = np.sum((x - y) ** 2)
        print(json.dumps({"hop": a.hop, "samples": len(x),
                          "snr_db": round(10 * math.log10(np.sum(x ** 2) / max(err, 1e-300)), 1)}))
        return 0
    if not 1 <= len(x) <= MAX_SAMPLES:
        raise SystemExit(f"length {len(x)} samples is outside 1..{MAX_SAMPLES}")
    if not a.out:
        raise SystemExit("output path missing")
    audio, stats = encode(x, a.rate, a, TokenCounter(a.tokenizer, a.chars_per_token))
    svg = wrap(audio, a, a.rate)
    if not a.no_validate:
        self_validate(svg)
        stats["validated"] = True
    pathlib.Path(a.out).write_text(svg, encoding="utf-8")
    print(json.dumps({"out": a.out, **stats}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
