"""Compare an original signal with a decoded CodeAudio signal.

Usage: uv run --no-project --with numpy==2.3.5 python -I audio_metrics.py <orig.wav|.f32> <decoded.wav|.f32>
           [--rate 16000] [--hop 512]

Prints JSON:
  snr_db            10*log10(sum x^2 / sum (x - y)^2) over the common length.
  lsd_db            log-spectral distance: STFT (512-point Hann, hop 128), frames
                    within 60 dB of the loudest frame, both power spectra clamped at
                    80 dB below the loudest original bin, RMS of the dB difference per
                    frame, mean over frames.
  band_error_db     per noise band (11 CodeAudio bands, MDCT at --hop): |10*log10(E_dec / E_orig)|
                    where E is the band energy summed over active frames (frame peak within
                    60 dB of the loudest frame); only active bands (E_orig within 30 dB of
                    the strongest band) are listed.
  band_error_max_db the largest active-band error.
The original is resampled to --rate when its WAV rate differs. Raw .f32 input is taken at --rate.
"""
import argparse
import json
import math
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from codeaudio_encode import analyse, band_edges, read_audio, resample  # noqa: E402


def stft_power(s):
    win = np.hanning(512)
    frames = [s[i:i + 512] * win for i in range(0, len(s) - 512 + 1, 128)]
    if not frames:
        frames = [np.pad(s, (0, 512 - len(s))) * win]
    return np.abs(np.fft.rfft(np.array(frames), axis=1)) ** 2


def metrics(x, y, rate, hop):
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    err = np.sum((x - y) ** 2)
    snr = 10 * math.log10(np.sum(x ** 2) / err) if err > 0 else float("inf")
    px, py = stft_power(x), stft_power(y)
    energy = px.sum(axis=1)
    mask = energy > energy.max() * 1e-6
    floor = px.max() * 1e-8
    rx = 10 * np.log10(np.maximum(px[mask], floor))
    ry = 10 * np.log10(np.maximum(py[mask], floor))
    lsd = float(np.mean(np.sqrt(np.mean((rx - ry) ** 2, axis=1))))
    cx, cy = analyse(x, hop), analyse(y, hop)
    peaks = np.max(np.abs(cx), axis=1)
    active = peaks > peaks.max() * 1e-3
    edges = band_edges(hop, rate)
    ex = np.array([np.sum(cx[active, edges[b]:edges[b + 1]] ** 2) for b in range(11)])
    ey = np.array([np.sum(cy[active, edges[b]:edges[b + 1]] ** 2) for b in range(11)])
    strong = ex >= ex.max() * 1e-3
    bands = {str(b): round(abs(10 * math.log10(max(ey[b], 1e-300) / ex[b])), 3) for b in range(11) if strong[b]}
    return {"samples_orig": len(x), "snr_db": round(snr, 2), "lsd_db": round(lsd, 2),
            "band_error_db": bands, "band_error_max_db": max(bands.values())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("orig")
    ap.add_argument("decoded")
    ap.add_argument("--rate", type=int, default=16000)
    ap.add_argument("--hop", type=int, default=512)
    a = ap.parse_args()
    rx, x = read_audio(a.orig, a.rate)
    ry, y = read_audio(a.decoded, a.rate)
    x, y = resample(x, rx, a.rate), resample(y, ry, a.rate)
    out = metrics(x, y, a.rate, a.hop)
    out["samples_decoded"] = len(y)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
