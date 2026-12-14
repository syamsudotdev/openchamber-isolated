"""Generate original 16 kHz mono test signals (no third-party audio).

Usage: uv run --no-project --with numpy==2.3.5 python -I make_test_signals.py <out_dir>
Writes float32 raw files (.f32) plus a JSON index. Signals:
  tone   - 1.5 s, 440 Hz + 660 Hz with a 20 ms attack and release
  vowels - 2.0 s, formant-synthesised /a/ /i/ /u/ with a pitch glide (speech-like)
  noise  - 1.0 s, white-noise burst shaped by a 1 kHz to 3 kHz band-pass and a decay
"""
import json
import pathlib
import sys

import numpy as np

RATE = 16000
out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(20261211)


def envelope(n, attack=0.02, release=0.02):
    env = np.ones(n)
    a, r = int(attack * RATE), int(release * RATE)
    env[:a] = np.linspace(0, 1, a)
    env[-r:] = np.linspace(1, 0, r)
    return env


def tone():
    t = np.arange(int(1.5 * RATE)) / RATE
    return 0.3 * (np.sin(2 * np.pi * 440 * t) + 0.6 * np.sin(2 * np.pi * 660 * t)) * envelope(len(t))


def resonator(x, freq, bw):
    # Two-pole resonator (direct form), unity gain near the centre frequency.
    r = np.exp(-np.pi * bw / RATE)
    c1, c2 = 2 * r * np.cos(2 * np.pi * freq / RATE), -r * r
    y = np.zeros_like(x)
    for i in range(len(x)):
        y[i] = x[i] + c1 * (y[i - 1] if i else 0) + c2 * (y[i - 2] if i > 1 else 0)
    return y * (1 - r)


def vowels():
    formants = [[(730, 90), (1090, 110), (2440, 170)],
                [(270, 60), (2290, 100), (3010, 150)],
                [(300, 60), (870, 80), (2240, 150)]]
    seg = int(0.6 * RATE)
    parts = []
    for i, fs in enumerate(formants):
        f0 = np.linspace(120 + 20 * i, 140 + 20 * i, seg)
        phase = np.cumsum(f0 / RATE)
        pulses = (np.diff(np.floor(phase), prepend=0) > 0).astype(float)
        src = np.convolve(pulses, np.hanning(24), mode="same")
        y = sum(resonator(src, f, b) for f, b in fs)
        parts.append(y * envelope(seg, 0.03, 0.05))
        parts.append(np.zeros(int(0.06 * RATE)))
    x = np.concatenate(parts)[: int(2.0 * RATE)]
    return 0.5 * x / np.max(np.abs(x))


def noise():
    n = int(1.0 * RATE)
    w = rng.standard_normal(n)
    spec = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1 / RATE)
    spec[(f < 1000) | (f > 3000)] = 0
    y = np.fft.irfft(spec, n)
    y *= np.exp(-np.arange(n) / (0.35 * RATE)) * envelope(n, 0.005, 0.02)
    return 0.4 * y / np.max(np.abs(y))


index = {}
for name, fn in {"tone": tone, "vowels": vowels, "noise": noise}.items():
    x = fn().astype(np.float32)
    x.tofile(out / f"{name}.f32")
    index[name] = {"samples": len(x), "rate": RATE, "peak": float(np.max(np.abs(x)))}
    print(name, index[name], flush=True)
(out / "signals.json").write_text(json.dumps(index, indent=1))
