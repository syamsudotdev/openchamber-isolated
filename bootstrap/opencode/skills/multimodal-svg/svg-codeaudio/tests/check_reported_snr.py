"""The SNR that codeaudio_encode.py reports is the SNR of what the decoder outputs (spec items 11-13:
noise fill, float32 synthesis, then the peak limit).

Usage: uv run --no-project --with numpy==2.3.5 python -I check_reported_snr.py [--work DIR]
Signals (original, generated here): a 220 Hz square buzzer, 0.6 s at 16 kHz, peak 0.6 or 0.9.
Oracle: the codeaudio_decode.py CLI output of the written file (a separate program from the encoder,
checked against the browser decoder in claim 2) and the SNR formula 10*log10(sum x^2 / sum (x - y)^2)
computed here. Case design: at peak 0.9 the decoded signal exceeds 0.99, so the limiter must engage
(decoded peak = 0.99, spec item 13); at peak 0.6 it must not (decoded peak < 0.99).
Prints one JSON line per case and a summary; exit 1 when a check fails.
"""
import argparse
import json
import math
import pathlib
import subprocess
import sys
import tempfile

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
PY = ["uv", "run", "--no-project", "--with", "numpy==2.3.5", "python", "-I"]
RATE = 16000
CASES = [  # name, peak, noise mode, limiter expected
    ("buzzer-0.6-off", 0.6, "off", False),
    ("buzzer-0.9-off", 0.9, "off", True),
    ("buzzer-0.9-match", 0.9, "match", True),
]


def run(args):
    out = subprocess.run(PY + [str(a) for a in args], capture_output=True, text=True, check=True).stdout
    return json.loads(out.strip().splitlines()[-1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work")
    a = ap.parse_args()
    work = pathlib.Path(a.work or tempfile.mkdtemp(prefix="reported-snr-"))
    work.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(0.6 * RATE)) / RATE
    fails = 0
    for name, peak, noise, limited in CASES:
        x = (peak * 0.999 * np.sign(np.sin(2 * np.pi * 220 * t))).astype("<f4")
        x.tofile(work / f"{name}.f32")
        stats = run([SCRIPTS / "codeaudio_encode.py", work / f"{name}.f32", work / f"{name}.svg", "--noise", noise])
        dec = run([SCRIPTS / "codeaudio_decode.py", work / f"{name}.svg", work / f"{name}.wav",
                   "--f32", work / f"{name}.dec.f32"])
        y = np.fromfile(work / f"{name}.dec.f32", dtype="<f4").astype(np.float64)
        xd = x.astype(np.float64)
        want = 10 * math.log10(np.sum(xd ** 2) / np.sum((xd - y) ** 2))
        got = stats.get("snr_db")
        limiter_ok = (abs(dec["peak"] - 0.99) < 1e-6) if limited else (dec["peak"] < 0.99)
        ok = got is not None and abs(got - want) <= 0.01 and limiter_ok
        fails += not ok
        print(json.dumps({"case": name, "pass": ok, "reported_snr_db": got, "decoded_snr_db": round(want, 2),
                          "decoded_peak": dec["peak"], "limiter_expected": limited, "limiter_ok": limiter_ok,
                          "other_stats": {k: v for k, v in stats.items() if "snr" in k and k != "snr_db"}}))
    print(json.dumps({"check": "reported-snr", "cases": len(CASES), "fails": fails, "work": str(work)}))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
