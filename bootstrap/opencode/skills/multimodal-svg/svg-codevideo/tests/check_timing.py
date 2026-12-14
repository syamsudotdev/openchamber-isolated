"""Keyframe timing check: Chromium's animated values against an independent interpolator.

Usage: uv run --no-project python -I check_timing.py <work_dir> [<track.json> <base.svg>]...
Default tracks: tests/timing-track.json on tests/timing-base.svg, and the paper-boat example.
For each track file: keyframes_from_track.py writes the animated SVG; timing_probe.cjs reads
getComputedStyle(transform, opacity) of every track's group at t = 0, T/3, T/2, T - 0.05 with
paused, seeked animations; pose_reference.py (written separately from the generator, from the
pose-track spec) gives the expected pose. Tolerances: translation 0.5 px, rotation 0.5 degrees,
scale 0.005, opacity 0.001. Exit 1 on any mismatch.
"""
import json
import math
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(HERE))
from pose_reference import pose_at  # noqa: E402

DEFAULT = [(HERE / "timing-track.json", HERE / "timing-base.svg"),
           (SKILL / "assets" / "paper-boat.track.json", SKILL / "assets" / "paper-boat-base.svg")]


def parse_matrix(text):
    if text == "none":
        return [1, 0, 0, 1, 0, 0]
    vals = [float(v) for v in text[text.index("(") + 1:-1].split(",")]
    if text.startswith("matrix3d"):
        return [vals[0], vals[1], vals[4], vals[5], vals[12], vals[13]]
    return vals


def main():
    work = pathlib.Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    pairs = [(pathlib.Path(a), pathlib.Path(b)) for a, b in zip(sys.argv[2::2], sys.argv[3::2])] or DEFAULT
    checked, fails = 0, 0
    for track_path, base in pairs:
        doc = json.loads(track_path.read_text())
        T = float(doc["duration"])
        out = work / f"{track_path.stem}-animated.svg"
        subprocess.run([sys.executable, "-I", str(SKILL / "scripts" / "keyframes_from_track.py"), str(track_path),
                        "--svg", str(base), "--out", str(out)], check=True, capture_output=True)
        ids = [t["id"] for t in doc["tracks"]]
        times = [0.0, T / 3, T / 2, T - 0.05]
        probe = subprocess.run(["node", str(HERE / "timing_probe.cjs"), str(out), ",".join(ids),
                                ",".join(f"{t:.6f}" for t in times)], check=True, capture_output=True, text=True)
        for line in probe.stdout.splitlines():
            row = json.loads(line)
            if "errors" in row:
                print("FAIL browser errors", row["errors"])
                fails += 1
                continue
            ref = pose_at(doc, row["id"], row["t"])
            checked += 1
            if ref["matrix"] is None:
                ok = abs(row["opacity"] - ref["opacity"]) <= 1e-3
                detail = f"opacity {row['opacity']:.4f} vs {ref['opacity']:.4f}"
            else:
                a, b, c, d, e, f = parse_matrix(row["transform"])
                ra, rb, rc, rd, re_, rf = ref["matrix"]
                ang = math.degrees(math.atan2(b, a))
                rang = math.degrees(math.atan2(rb, ra))
                dang = abs((ang - rang + 180) % 360 - 180)
                sx, sy = math.hypot(a, b), math.hypot(c, d)
                rsx, rsy = math.hypot(ra, rb), math.hypot(rc, rd)
                ok = (abs(e - re_) <= 0.5 and abs(f - rf) <= 0.5 and dang <= 0.5
                      and abs(sx - rsx) <= 5e-3 and abs(sy - rsy) <= 5e-3)
                detail = (f"translate ({e:.3f},{f:.3f}) vs ({re_:.3f},{rf:.3f}); rotate {ang:.3f} vs {rang:.3f}; "
                          f"scale ({sx:.4f},{sy:.4f}) vs ({rsx:.4f},{rsy:.4f})")
            fails += not ok
            print(f"{'PASS' if ok else 'FAIL'} {track_path.stem}:{row['id']} t={row['t']:.4f} {detail}")
    print(json.dumps({"check": "keyframe timing", "samples": checked, "fails": fails}))
    sys.exit(1 if fails or not checked else 0)


if __name__ == "__main__":
    main()
