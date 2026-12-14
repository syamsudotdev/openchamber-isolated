"""Encoder checks: perfect reconstruction, generated encodes, round-trip quality, rate control.

Usage (numpy pinned; add tokenizers==0.22.1 for `rate`):
  uv run --no-project --with numpy==2.3.5 python -I encoder_checks.py tdac
  uv run --no-project --with numpy==2.3.5 python -I encoder_checks.py encodes <out_dir> [--seed 20261211] [--cases 50]
  uv run --no-project --with numpy==2.3.5 python -I encoder_checks.py quality <signals_dir> <work_dir>
  uv run --no-project --with numpy==2.3.5 --with tokenizers==0.22.1 python -I encoder_checks.py rate <signals_dir> <work_dir> <tokenizer.json>

tdac     float64 analysis + synthesis without quantization on random signals; SNR >= 200 dB.
encodes  random signals, lengths and encoder settings for (16000, 512), (16000, 1024),
         (24000, 384), (24000, 768); writes <out_dir>/<case>.svg and manifest.json with the
         declared sample count. A reference decoder must then accept every file with that count.
quality  the three test signals (make_test_signals.py): noise off -> SNR and LSD limits;
         noise match -> band-energy error limit (thresholds.json).
rate     --target-tps on the vowels signal with a real tokenizer -> tokens/s inside the range.
Generated-input modes print the seed and the case count.
"""
import argparse
import json
import math
import pathlib
import subprocess
import sys
import types

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import codeaudio_encode as enc  # noqa: E402
from audio_metrics import metrics  # noqa: E402
from codeaudio_decode import decode  # noqa: E402

LIMITS = json.loads((HERE / "thresholds.json").read_text())


def random_signal(rng, n, rate):
    kind = rng.integers(0, 5)
    t = np.arange(n) / rate
    if kind == 0:
        x = rng.standard_normal(n) * 0.2
    elif kind == 1:
        x = sum(rng.uniform(0.05, 0.3) * np.sin(2 * np.pi * rng.uniform(60, rate / 2.2) * t + rng.uniform(0, 6))
                for _ in range(rng.integers(1, 6)))
    elif kind == 2:
        f0, f1 = rng.uniform(80, 400), rng.uniform(400, rate / 2.5)
        x = 0.4 * np.sin(2 * np.pi * (f0 * t + (f1 - f0) * t ** 2 / (2 * max(t[-1], 1e-3))))
    elif kind == 3:
        x = np.zeros(n)
        x[rng.integers(0, n, size=max(1, n // 2000))] = rng.uniform(-0.9, 0.9)
    else:
        x = rng.standard_normal(n) * 0.3 * (np.arange(n) % 4000 < 1500)
    return np.asarray(x, dtype=np.float64)


def cmd_tdac(a):
    cfg = LIMITS["tdac"]
    rng = np.random.default_rng(cfg["seed"])
    worst, fails = math.inf, 0
    for hop in cfg["hops"]:
        for i in range(cfg["cases"]):
            n = int(rng.integers(1, 40000))
            x = random_signal(rng, n, 16000)
            if not np.any(x):
                x[0] = 0.5
            y = enc.synthesise(enc.analyse(x, hop), hop, n)
            err = np.sum((x - y) ** 2)
            snr = 10 * math.log10(np.sum(x ** 2) / err) if err > 0 else 999.0
            worst = min(worst, snr)
            fails += snr < cfg["min_snr_db"]
    print(json.dumps({"check": "tdac", "seed": cfg["seed"], "cases": cfg["cases"] * len(cfg["hops"]),
                      "hops": cfg["hops"], "min_snr_db": round(worst, 1), "threshold": cfg["min_snr_db"],
                      "fails": fails}))
    return 1 if fails else 0


def options(**kw):
    base = dict(hop=512, qmin=2, maxgap=2, topk=0, knots=24, noise="match", noise_gain=0.5, silence_db=-70.0,
                target_tps=0.0, chars_per_token=1.42, background_share=0.25, kind="sound", language="und",
                with_player=False)
    base.update(kw)
    return types.SimpleNamespace(**base)


def cmd_encodes(a):
    rng = np.random.default_rng(a.seed)
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = []
    for rate, hop in [(16000, 512), (16000, 1024), (24000, 384), (24000, 768)]:
        for i in range(a.cases):
            n = int(rng.choice([1, 7, hop, hop + 1])) if i < 4 else int(rng.integers(1, int(1.6 * rate)))
            x = random_signal(rng, n, rate)
            o = options(hop=hop, qmin=int(rng.integers(1, 4)), maxgap=int(rng.integers(0, 4)),
                        topk=int(rng.choice([0, 0, 8, 40])), knots=int(rng.integers(2, 25)),
                        noise=str(rng.choice(["match", "off"])), noise_gain=float(rng.choice([0.25, 0.5, 1.0])))
            audio, stats = enc.encode(x, rate, o, enc.TokenCounter(None, 1.42))
            name = f"enc-r{rate}-h{hop}-{i:02d}"
            (out / f"{name}.svg").write_text(enc.wrap(audio, o, rate), encoding="utf-8")
            manifest.append({"file": name, "rate": rate, "hop": hop, "samples": n})
        print(f"[encodes] rate={rate} hop={hop} cases={a.cases} done", flush=True)
    (out / "manifest.json").write_text(json.dumps({"seed": a.seed, "cases": len(manifest), "docs": manifest}, indent=1))
    print(json.dumps({"check": "encodes", "seed": a.seed, "cases": len(manifest), "out": str(out)}))
    return 0


def roundtrip(x, rate, o, work, tag):
    audio, stats = enc.encode(x, rate, o, enc.TokenCounter(None, 1.42))
    svg = enc.wrap(audio, o, rate)
    (work / f"{tag}.svg").write_text(svg, encoding="utf-8")
    r, y = decode(svg)
    assert len(y) == len(x), (len(y), len(x))
    m = metrics(x, y.astype(np.float64), rate, o.hop)
    return {"tag": tag, "audio_chars": stats["audio_chars"], **m}


def cmd_quality(a):
    sig = pathlib.Path(a.signals)
    work = pathlib.Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    off, match = LIMITS["quality_noise_off"], LIMITS["quality_noise_match"]
    rows, fails = [], 0
    for name in ("tone", "vowels", "noise"):
        x = np.fromfile(sig / f"{name}.f32", dtype="<f4").astype(np.float64)
        for hop in off["hops"]:
            for qmin in off["qmin"]:
                r = roundtrip(x, 16000, options(hop=hop, qmin=qmin, noise="off"), work, f"{name}-h{hop}-q{qmin}-off")
                r["pass"] = r["snr_db"] >= off["min_snr_db"] and r["lsd_db"] <= off["max_lsd_db"]
                rows.append(r)
                r = roundtrip(x, 16000, options(hop=hop, qmin=qmin, noise="match"), work, f"{name}-h{hop}-q{qmin}-match")
                r["pass"] = r["band_error_max_db"] <= match["max_band_error_db"]
                rows.append(r)
    for r in rows:
        fails += not r["pass"]
        print(f"{'PASS' if r['pass'] else 'FAIL'} {r['tag']:24s} snr={r['snr_db']:6.2f} lsd={r['lsd_db']:5.2f} "
              f"band_err_max={r['band_error_max_db']:5.2f} chars={r['audio_chars']}")
    print(json.dumps({"check": "quality", "cases": len(rows), "fails": fails}))
    (work / "quality.json").write_text(json.dumps(rows, indent=1))
    return 1 if fails else 0


def cmd_rate(a):
    cfg = LIMITS["rate_control"]
    x = np.fromfile(pathlib.Path(a.signals) / f"{cfg['signal']}.f32", dtype="<f4").astype(np.float64)
    work = pathlib.Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    o = options(hop=cfg["hop"], target_tps=cfg["target_tps"])
    audio, stats = enc.encode(x, 16000, o, enc.TokenCounter(a.tokenizer, 1.42))
    svg = enc.wrap(audio, o, 16000)
    (work / "rate.svg").write_text(svg, encoding="utf-8")
    r, y = decode(svg)
    m = metrics(x, y.astype(np.float64), 16000, cfg["hop"])
    ok = cfg["min_tps"] <= stats["tokens_per_second"] <= cfg["max_tps"]
    print(json.dumps({"check": "rate", "target_tps": cfg["target_tps"], "tokens_per_second": stats["tokens_per_second"],
                      "range": [cfg["min_tps"], cfg["max_tps"]], "topk": stats["topk"],
                      "knots_per_band": stats["knots_per_band"], "snr_db": m["snr_db"], "lsd_db": m["lsd_db"],
                      "pass": ok}))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tdac")
    p = sub.add_parser("encodes")
    p.add_argument("out")
    p.add_argument("--seed", type=int, default=20261211)
    p.add_argument("--cases", type=int, default=50)
    p = sub.add_parser("quality")
    p.add_argument("signals")
    p.add_argument("work")
    p = sub.add_parser("rate")
    p.add_argument("signals")
    p.add_argument("work")
    p.add_argument("tokenizer")
    a = ap.parse_args()
    return {"tdac": cmd_tdac, "encodes": cmd_encodes, "quality": cmd_quality, "rate": cmd_rate}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
