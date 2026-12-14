"""Synthesize an original kettle-whistle test sound (no recorded or third-party audio).

Usage: uv run --no-project --with numpy==2.3.5 python -I make_whistle.py <out.wav> [--seconds 4.0] [--rate 16000]

0.0-1.2 s: low bubbling (band-limited noise bursts); 1.2-4.0 s: a whistle that rises
from 1.6 kHz to 2.3 kHz with 6 Hz vibrato over breathy band-passed noise; 30 ms fades.
Writes 16-bit PCM mono WAV. Fixed seed 20261211, so the file is reproducible.
"""
import argparse
import struct

import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--seconds", type=float, default=4.0)
ap.add_argument("--rate", type=int, default=16000)
a = ap.parse_args()
rate, n = a.rate, int(a.seconds * a.rate)
rng = np.random.default_rng(20261211)
t = np.arange(n) / rate


def bandpass(x, lo, hi):
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / rate)
    spec[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(spec, len(x))


bubbles = bandpass(rng.standard_normal(n), 120, 900)
bubbles *= (np.sin(2 * np.pi * 7 * t) > 0.3) * np.clip(1.4 - t, 0, 1)
start = 1.2
on = np.clip((t - start) / 0.4, 0, 1)
f = 1600 + 700 * np.clip((t - start) / (a.seconds - start), 0, 1) + 25 * np.sin(2 * np.pi * 6 * t)
whistle = np.sin(2 * np.pi * np.cumsum(f) / rate) * on
breath = bandpass(rng.standard_normal(n), 1400, 2600) * on
x = 0.25 * bubbles / np.max(np.abs(bubbles)) + 0.45 * whistle + 0.12 * breath / np.max(np.abs(breath))
fade = int(0.03 * rate)
x[:fade] *= np.linspace(0, 1, fade)
x[-fade:] *= np.linspace(1, 0, fade)
x = 0.8 * x / np.max(np.abs(x))
pcm = np.round(x * 32767).astype("<i2").tobytes()
with open(a.out, "wb") as fh:
    fh.write(b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE")
    fh.write(b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16))
    fh.write(b"data" + struct.pack("<I", len(pcm)) + pcm)
print({"out": a.out, "samples": n, "rate": rate})
