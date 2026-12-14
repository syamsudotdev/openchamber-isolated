"""Synthesis decoder for the CodeAudio track format (rule numbers: 1 container, 2 track attributes, 3 layers, 4 time grid, 5 segments, 6 rows,
7 bins grammar, 8 dequantization, 9 bands, 10 knots, 11 noise fill, 12 synthesis, 13 peak limit,
14 output count; see references/codeaudio-spec.md).

Implements rules 8, 11, 12, 13 and 14 on a
``Track`` produced by ``codeaudio_validate.parse``:

* item 8  -- dequantization ``a = sgn(q) * 10**(g/20) * (|q|/9)**2``;
* item 11 -- xorshift32 noise fill for bins whose main coefficient is 0;
* item 12 -- float32 accumulation of the windowed cosine basis;
* item 13 -- peak limit when ``peak`` is 0.99;
* item 14 -- the output has exactly ``samples`` samples.

Interface
---------
``decode(text)`` -> ``(rate, float32 ndarray)``
``write_wav(path, rate, samples)`` -- IEEE-float mono WAV, format tag 3.

CLI: ``codeaudio_decode.py <in.svg> <out.wav> [--f32 <out.f32>]``.

Notes on the numeric model
--------------------------
The mix buffer is float32.  Each add reads the current float32 value as
float64, adds ``a * basis_k`` in float64, and rounds the result to
float32.  Bins are added in ascending order inside each frame, and
frames run in ascending order.  A coefficient that is exactly 0 is
skipped, which does not change the float32 value.

The window and every basis function have length ``2N`` (``j = 0 ..
2N-1``): ``w[j] = sin(pi*(j+0.5)/(2N))`` and
``basis_k[j] = w[j] * cos(pi/N * (j + 0.5 + N/2) * (k + 0.5))``.  Frame
``t`` adds to ``mix[tN .. tN+2N-1]``, so neighbouring frames overlap by
``N`` samples (MDCT window 2N, hop N).  The basis is computed with
``np.cos`` in float64 rather than with the Chebyshev recurrence of the
sample decoder.  The two agree well inside the 1e-6 absolute
differential tolerance.  The matrix is cached per hop.

Choices where the spec is silent
--------------------------------
1.  The noise fill runs for every frame ``0 .. frameCount-1``, even a
    frame with no ``cosine`` row (the band envelopes span all frames).
2.  Band ``b`` owns the half-open bin range ``[lo_b, hi_b)``; the 11
    bands partition ``[0, N)``.
3.  The noise state advances for every bin whose main ``q`` is 0,
    including bins whose amplitude ``A`` is 0, as item 11 states.
4.  ``peak`` in the CLI summary is the measured maximum ``|y|`` of the
    decoded signal, not the declared ``peak`` attribute.
5.  ``decode_ms`` times the whole ``decode`` call (parse and synthesis).
6.  A float32 WAV needs no ``fact`` chunk; the file is RIFF/WAVE with a
    16-byte ``fmt `` chunk (tag 3, mono, 32-bit) and a ``data`` chunk.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import pathlib
import struct
import sys
import time

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from codeaudio_validate import (  # noqa: E402
    CodeAudioError,
    extract_audio_document,
    parse,
)

_BASIS_CACHE = {}
_SEED = 73421
_TWO31 = 2147483648.0


def _basis(hop):
    """Windowed cosine basis, shape (hop, 2*hop), cached per hop."""
    cached = _BASIS_CACHE.get(hop)
    if cached is not None:
        return cached
    n = hop
    j = np.arange(2 * n, dtype=np.float64)
    weight = np.sin(np.pi * (j + 0.5) / (2.0 * n))
    k = np.arange(n, dtype=np.float64)
    argument = (np.pi / n) * np.outer(k + 0.5, j + 0.5 + n / 2.0)
    basis = weight[None, :] * np.cos(argument)
    _BASIS_CACHE[hop] = basis
    return basis


class _XorShift32:
    """xorshift32 with int32 semantics; ``next`` returns the unsigned word."""

    __slots__ = ("state",)

    def __init__(self, seed=_SEED):
        self.state = seed & 0xFFFFFFFF

    def next(self):
        state = self.state
        state ^= (state << 13) & 0xFFFFFFFF
        state &= 0xFFFFFFFF
        state ^= state >> 17
        state &= 0xFFFFFFFF
        state ^= (state << 5) & 0xFFFFFFFF
        state &= 0xFFFFFFFF
        self.state = state
        return state


def _envelope(knots, frame):
    """Linear interpolation in dB per frame."""
    if frame <= knots[0][0]:
        return float(knots[0][1])
    if frame >= knots[-1][0]:
        return float(knots[-1][1])
    for index in range(len(knots) - 1):
        frame0, value0 = knots[index]
        frame1, value1 = knots[index + 1]
        if frame0 <= frame <= frame1:
            if frame1 == frame0:
                return float(value0)
            return value0 + (value1 - value0) * (frame - frame0) / (frame1 - frame0)
    return float(knots[-1][1])


def _synthesize(track):
    rate = track.rate
    n = track.hop
    samples = track.samples
    frame_count = track.frame_count
    basis = _basis(n)
    mix = np.zeros(samples + 3 * n, dtype=np.float32)
    rng = _XorShift32(_SEED)
    sqrt3 = math.sqrt(3.0)
    noise_gain = track.noise_gain
    band_ranges = [(lo, hi) for lo, hi, _knots in track.bands]
    band_knots = [knots for _lo, _hi, knots in track.bands]

    for frame in range(frame_count):
        row = track.q.get(frame)
        gain = track.gain.get(frame)
        coefficients = np.zeros(n, dtype=np.float64)

        if row:
            scale = 10.0 ** (gain / 20.0)
            for index, value in row.items():
                if value == 0:
                    continue
                magnitude = scale * (abs(value) / 9.0) ** 2
                coefficients[index] = -magnitude if value < 0 else magnitude

        for band_index in range(11):
            lo, hi = band_ranges[band_index]
            decibel = _envelope(band_knots[band_index], frame)
            if decibel <= -100.0:
                amplitude = 0.0
            else:
                amplitude = noise_gain * 10.0 ** (decibel / 20.0) * sqrt3
            for index in range(lo, hi):
                if row is not None and row.get(index, 0) != 0:
                    continue
                word = rng.next()
                coefficients[index] = amplitude * (word / _TWO31 - 1.0)

        base = frame * n
        span = slice(base, base + 2 * n)
        for index in range(n):
            amplitude = coefficients[index]
            if amplitude == 0.0:
                continue
            mix[span] = (
                mix[span].astype(np.float64) + amplitude * basis[index]
            ).astype(np.float32)

    output = mix[n:n + samples].copy()

    if track.peak == 0.99 and output.size:
        peak = float(np.max(np.abs(output)))
        if peak > 0.99:
            output = (output.astype(np.float64) * (0.99 / peak)).astype(np.float32)

    return rate, output


def decode(text):
    """Validate ``text`` and return ``(rate, float32 samples)``."""
    track = parse(extract_audio_document(text))
    return _synthesize(track)


def write_wav(path, rate, samples):
    """Write mono IEEE-float (format tag 3) 32-bit WAV."""
    payload = np.asarray(samples, dtype="<f4").tobytes()
    fmt = struct.pack("<HHIIHH", 3, 1, int(rate), int(rate) * 4, 4, 32)
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    chunks += b"data" + struct.pack("<I", len(payload)) + payload
    header = b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE"
    with open(path, "wb") as handle:
        handle.write(header + chunks)


def _summary(rate, samples, decode_ms):
    payload = np.asarray(samples, dtype="<f4").tobytes()
    if samples.size:
        peak = float(np.max(np.abs(samples)))
        rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    else:
        peak = 0.0
        rms = 0.0
    return {
        "rate": int(rate),
        "samples": int(samples.size),
        "duration_s": samples.size / rate if rate else 0.0,
        "peak": peak,
        "rms": rms,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "decode_ms": decode_ms,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Decode a CodeAudio track to a float32 WAV.")
    parser.add_argument("input")
    parser.add_argument("output")
    parser.add_argument("--f32", dest="f32_out", default=None)
    args = parser.parse_args(argv)

    try:
        with open(args.input, "r", encoding="utf-8") as handle:
            raw = handle.read()
        started = time.perf_counter()
        rate, samples = decode(raw)
        decode_ms = (time.perf_counter() - started) * 1000.0
        write_wav(args.output, rate, samples)
        if args.f32_out:
            np.asarray(samples, dtype="<f4").tofile(args.f32_out)
        print(json.dumps(_summary(rate, samples, decode_ms)))
        return 0
    except CodeAudioError as exc:
        print(json.dumps({"valid": False, "error": str(exc)}))
        return 1
    except (OSError, UnicodeError) as exc:
        print(json.dumps({"valid": False, "error": "I/O error: %s" % (exc,)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
