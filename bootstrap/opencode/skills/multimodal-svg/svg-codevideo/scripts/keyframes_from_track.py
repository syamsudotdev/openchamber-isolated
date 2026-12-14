"""Turn a timed pose track (seconds) into CodeVideo CSS keyframes.

Usage:
  uv run --no-project python -I keyframes_from_track.py <track.json> --css <out.css>
  uv run --no-project python -I keyframes_from_track.py <track.json> --svg <base.svg> --out <animated.svg>
      [--duration <seconds>]   (override the track duration, e.g. to match an audio track)

Track format: references/codevideo-conventions.md ("Pose track"). For each track
"<id>" the script writes `@keyframes kf_<id>` and the rule
`.<id>-motion{animation:kf_<id> <T>s <timing> 1 both}`; every animation uses the
same duration T. Key times become percentages with at most 4 decimals. Keys
with equal values in a row become one comma-joined stop (a hold), e.g.
`25%,40%{...}`. A first key after 0 s or a last key before T is held to 0% / 100%.
Transform values always list translate, rotate and scale in this order so
that the browser interpolates each number linearly.
With --svg the CSS goes into the document's <style> element (created when
missing) together with the pivot rule `.joint{transform-origin:0px 0px;transform-box:view-box}`,
and every track id must have an element with class "<id>-motion".
"""
import argparse
import json
import pathlib
import re
import sys

JOINT_RULE = ".joint{transform-origin:0px 0px;transform-box:view-box}"
TIMINGS = ("linear", "steps(1,end)")
TRANSFORM_FIELDS = ("translate", "rotate", "scale")


def num(v, places=3):
    text = f"{float(v):.{places}f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def pct(t, total):
    return num(100.0 * t / total, 4) + "%"


def value_text(key, kind):
    if kind == "opacity":
        return f"opacity:{num(key['opacity'])}"
    x, y = key.get("translate", [0, 0])
    r = key.get("rotate", 0)
    s = key.get("scale", 1)
    sx, sy = (s, s) if isinstance(s, (int, float)) else s
    scale = num(sx) if sx == sy else f"{num(sx)},{num(sy)}"
    return f"transform:translate({num(x)}px,{num(y)}px) rotate({num(r)}deg) scale({scale})"


def track_kind(track):
    keys = track["keys"]
    has_t = any(f in k for k in keys for f in TRANSFORM_FIELDS)
    has_o = any("opacity" in k for k in keys)
    if has_t == has_o:
        raise SystemExit(f"track {track['id']}: keys must be all transform or all opacity")
    return "opacity" if has_o else "transform"


def check(doc, duration):
    if not duration > 0:
        raise SystemExit("duration must be > 0")
    seen = set()
    for tr in doc["tracks"]:
        tid = tr.get("id", "")
        if not re.fullmatch(r"[a-z][a-z0-9-]*", tid):
            raise SystemExit(f"track id {tid!r} must be lowercase letters, digits and hyphens")
        if tid in seen:
            raise SystemExit(f"duplicate track id {tid}")
        seen.add(tid)
        if tr.get("timing", "linear") not in TIMINGS:
            raise SystemExit(f"track {tid}: timing must be one of {TIMINGS}")
        times = [k["t"] for k in tr["keys"]]
        if not times or any(b <= a for a, b in zip(times, times[1:])):
            raise SystemExit(f"track {tid}: key times must be strictly increasing")
        if times[0] < 0 or times[-1] > duration + 1e-9:
            raise SystemExit(f"track {tid}: key times must lie in 0..{duration}")


def keyframes(track, duration):
    kind = track_kind(track)
    stops = [(k["t"], value_text(k, kind)) for k in track["keys"]]
    if stops[0][0] > 0:
        stops.insert(0, (0.0, stops[0][1]))
    if stops[-1][0] < duration:
        stops.append((duration, stops[-1][1]))
    groups = []  # [[percent, ...], value]
    for t, v in stops:
        p = pct(t, duration)
        if groups and groups[-1][1] == v:
            groups[-1][0].append(p)
        else:
            groups.append([[p], v])
    body = "".join(f"{','.join(ps)}{{{v}}}" for ps, v in groups)
    timing = track.get("timing", "linear")
    rule = f".{track['id']}-motion{{animation:kf_{track['id']} {num(duration, 4)}s {timing} 1 both}}"
    return f"@keyframes kf_{track['id']}{{{body}}}", rule


def build_css(doc, duration):
    parts = []
    for tr in doc["tracks"]:
        kf, rule = keyframes(tr, duration)
        parts += [kf, rule]
    return "\n".join(parts)


def insert_css(svg_text, css):
    block = JOINT_RULE + "\n" + css if JOINT_RULE not in svg_text else css
    m = re.search(r"<style\b[^>]*>(.*?)</style>", svg_text, re.S)
    if m:
        inner = m.group(1)
        if "<![CDATA[" in inner:
            new_inner = inner.replace("]]>", "\n" + block + "\n]]>", 1)
        else:
            new_inner = inner + "\n" + block + "\n"
        return svg_text[:m.start(1)] + new_inner + svg_text[m.end(1):]
    root = re.search(r"<svg\b[^>]*>", svg_text)
    if not root:
        raise SystemExit("no <svg> root found")
    return svg_text[:root.end()] + f"\n<style>\n{block}\n</style>" + svg_text[root.end():]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("track")
    ap.add_argument("--css")
    ap.add_argument("--svg")
    ap.add_argument("--out")
    ap.add_argument("--duration", type=float)
    a = ap.parse_args()
    doc = json.loads(pathlib.Path(a.track).read_text(encoding="utf-8"))
    duration = float(a.duration if a.duration else doc["duration"])
    if a.duration and a.duration != doc["duration"]:
        # Scale key times so the motion fills the new duration.
        factor = a.duration / doc["duration"]
        for tr in doc["tracks"]:
            for k in tr["keys"]:
                k["t"] = k["t"] * factor
    check(doc, duration)
    css = build_css(doc, duration)
    if a.css:
        pathlib.Path(a.css).write_text(css + "\n", encoding="utf-8")
    if a.svg:
        if not a.out:
            raise SystemExit("--svg needs --out")
        text = pathlib.Path(a.svg).read_text(encoding="utf-8")
        missing = [tr["id"] for tr in doc["tracks"]
                   if not re.search(r'class="[^"]*\b' + re.escape(tr["id"]) + r'-motion\b', text)]
        if missing:
            raise SystemExit(f"no element with class <id>-motion for tracks: {missing}")
        pathlib.Path(a.out).write_text(insert_css(text, css), encoding="utf-8")
    if not a.css and not a.svg:
        sys.stdout.write(css + "\n")
    print(json.dumps({"duration": duration, "tracks": len(doc["tracks"]),
                      "css_chars": len(css), "out": a.out or a.css}), file=sys.stderr)


if __name__ == "__main__":
    main()
