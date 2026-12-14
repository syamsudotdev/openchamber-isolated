"""Decode the fixed regression cases with codeaudio_decode.py and compare with the stored
reference outputs (see regression/expected/SOURCE.txt).

Usage: uv run --no-project --with numpy==2.3.5 python -I check_regressions.py
Pass: same sample count and |ref - y| <= 1e-6 * max(1, |ref|) for every sample. Exit 1 on failure.
"""
import json
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from codeaudio_decode import decode  # noqa: E402

fails = 0
for svg in sorted((HERE / "regression").glob("*.svg")):
    ref = np.fromfile(HERE / "regression" / "expected" / f"{svg.stem}.f32", dtype="<f4").astype(np.float64)
    rate, y = decode(svg.read_text(encoding="utf-8"))
    ok = len(y) == len(ref)
    err = float(np.max(np.abs(ref - y) / np.maximum(1.0, np.abs(ref)))) if ok else float("inf")
    ok = ok and err <= 1e-6
    fails += not ok
    print(json.dumps({"case": svg.stem, "samples": len(y), "expected": len(ref), "max_rel_diff": err, "pass": ok}))
sys.exit(1 if fails else 0)
