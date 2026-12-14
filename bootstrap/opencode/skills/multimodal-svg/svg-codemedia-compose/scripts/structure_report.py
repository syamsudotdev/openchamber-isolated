"""Structure report of a Code* SVG, compared with the ranges measured on the Qwen-SVG samples.

Usage: uv run --no-project python -I structure_report.py <file.svg> [--text-file chars.txt | --text "..."]
           [--lines lines.txt] [--ranges ../tests/structure_ranges.json] [--json]

Detects which modalities the file holds and checks each one:
  image     group ids g-* (r-* inside <defs>; other-modality prefixes allowed), resource ids r-*,
            data-role in object|part|effect, absolute path-command ratio, integer-number ratio, depth
  video     keyframe names kf_*, one shared duration, timing linear|steps(1,end), fill both|forwards,
            pivot pattern (outer <g transform="translate"> > inner <g class="... joint">) on every
            group whose keyframes rotate or scale
  language  <text> count = non-blank lines of --lines; glyph groups (g[data-text]) = non-space
            characters of --text/--text-file, in order
  audio     number of <audio xmlns="urn:audio-mdct"> tracks (native or in CDATA), its duration
Prints a report (or JSON) and exits 1 when a check fails.
"""
import argparse
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal

SVG = "{http://www.w3.org/2000/svg}"
HERE = pathlib.Path(__file__).resolve().parent
NUM = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
GEOM = ("x", "y", "width", "height", "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2", "y2", "points", "d")
RESOURCES = {"linearGradient", "radialGradient", "pattern", "clipPath", "mask", "filter", "symbol", "marker"}


def local(tag):
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def depth(el, d=1):
    return max([d] + [depth(c, d + 1) for c in el])


def css_blocks(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    frames = {}
    for m in re.finditer(r"@keyframes\s+([^\s{]+)\s*\{", css):
        i, lvl = m.end(), 1
        while lvl and i < len(css):
            lvl += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        frames[m.group(1)] = css[m.end():i - 1]
    rest = re.sub(r"@keyframes\s+[^\s{]+\s*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", rest)
    return frames, [(s.strip(), d) for s, d in rules]


def report(path, ranges, text=None, lines=None):
    raw = pathlib.Path(path).read_text(encoding="utf-8")
    if re.search(r"<!(DOCTYPE|ENTITY)", raw, re.I):
        return {"file": str(path), "checks": [("no DOCTYPE/ENTITY", False, "present")]}
    root = ET.fromstring(raw)
    other = tuple(ranges["other_modality_id_prefixes"])
    parent = {c: p for p in root.iter() for c in p}
    meta = {e for m in root.iter(SVG + "metadata") for e in m.iter()}
    checks, info = [], {}

    def check(name, ok, detail):
        checks.append((name, bool(ok), detail))

    def in_defs(el):
        p = parent.get(el)
        while p is not None:
            if local(p.tag) == "defs":
                return True
            p = parent.get(p)
        return False

    els = [e for e in root.iter() if e not in meta and e.tag.startswith(SVG)]
    # image
    ci = ranges["codeimage"]
    gids = [e.get("id") for e in els if local(e.tag) == "g" and e.get("id")]
    bad_g = [i for i in gids if not i.startswith(tuple(ci["group_id_prefixes"])) and not i.startswith(other)]
    rids = [e.get("id") for e in els if e.get("id") and (local(e.tag) in RESOURCES or (in_defs(e) and local(e.tag) != "g"))]
    bad_r = [i for i in rids if not i.startswith(tuple(ci["resource_id_prefixes"])) and not i.startswith(other)]
    roles = [e.get("data-role") for e in els if e.get("data-role")]
    # numbers are removed first, so the e of 1e3 is not a command
    letters = [c for e in els if local(e.tag) == "path" for c in re.findall(r"[A-Za-z]", NUM.sub(" ", e.get("d", "")))]
    abs_ratio = sum(c.isupper() for c in letters) / len(letters) if letters else 1.0
    nums = [Decimal(n) for e in els if local(e.tag) not in ("stop",) for a in GEOM if e.get(a) for n in NUM.findall(e.get(a))]
    # integer by value (1e3 and 1.0 count); exact decimal arithmetic, no float overflow
    int_ratio = sum(n == n.to_integral_value() for n in nums) / len(nums) if nums else 1.0
    d = depth(root)
    info.update(groups=len(gids), roles={r: roles.count(r) for r in set(roles)}, absolute_ratio=round(abs_ratio, 3),
                integer_ratio=round(int_ratio, 3), depth=d)
    check("image: group ids g-* (or another modality's prefix)", not bad_g, bad_g[:5])
    check("image: resource ids r-*", not bad_r, bad_r[:5])
    check("image: data-role in object|part|effect", set(roles) <= set(ci["roles"]), sorted(set(roles)))
    def in_glyph(el):
        p = parent.get(el)
        while p is not None:
            if p.get("data-text") is not None:
                return True
            p = parent.get(p)
        return False

    shapes = [e for e in els if local(e.tag) in ("path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "use")
              and not in_defs(e) and not in_glyph(e)]
    if shapes:  # pictures need role groups; text-only documents do not
        check("image: data-role groups present", bool(roles), f"{len(roles)} role groups for {len(shapes)} shapes")
    check(f"image: absolute path commands >= {ci['min_absolute_ratio']}", abs_ratio >= ci["min_absolute_ratio"], round(abs_ratio, 3))
    check(f"image: integer numbers >= {ci['min_integer_ratio']}", int_ratio >= ci["min_integer_ratio"], round(int_ratio, 3))
    check(f"image: depth <= {ci['max_depth']}", d <= ci["max_depth"], d)
    # video
    cv = ranges["codevideo"]
    css = "\n".join("".join(s.itertext()) for s in root.iter(SVG + "style"))
    frames, rules = css_blocks(css)
    smil = [e for e in els if local(e.tag) in ("animate", "animateTransform", "animateMotion", "set")]
    if frames or smil:
        anims = []
        for sel, decl in rules:
            m = re.search(r"animation\s*:\s*([^;]+)", decl)
            if m:
                for item in re.split(r",(?![^()]*\))", m.group(1)):
                    toks = re.findall(r"steps\([^)]*\)|cubic-bezier\([^)]*\)|\S+", item.strip())
                    times = [float(t[:-2]) / 1000 if t.endswith("ms") else float(t[:-1])
                             for t in toks if re.fullmatch(r"\d+(\.\d+)?m?s", t)]
                    anims.append({"sel": sel, "name": next((t for t in toks if t in frames), None),
                                  "dur": times[0] if times else None,
                                  "timing": next((t.replace(" ", "") for t in toks if t == "linear" or t.startswith(("steps", "ease", "cubic"))), "ease"),
                                  "fill": next((t for t in toks if t in ("both", "forwards", "backwards", "none")), "none")})
        smil_durs = {float(m.group(1)) / (1000 if m.group(2) == "ms" else 1)
                     for m in (re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s)", e.get("dur", "")) for e in smil) if m}
        durs = {a["dur"] for a in anims} | smil_durs
        info.update(keyframes=len(frames), animations=len(anims), smil=len(smil), durations=sorted(d for d in durs if d is not None))
        check("video: keyframe names kf_*", all(k.startswith(cv["keyframe_prefix"]) for k in frames), [k for k in frames if not k.startswith("kf_")][:5])
        check("video: every animation names a @keyframes", all(a["name"] for a in anims), [a["sel"] for a in anims if not a["name"]][:5])
        check("video: one shared duration", len(durs) == 1 and None not in durs, sorted(map(str, durs)))
        check("video: timing linear|steps(1,end)", all(a["timing"] in cv["timings"] for a in anims), sorted({a["timing"] for a in anims}))
        check("video: fill both|forwards", all(a["fill"] in cv["fills"] for a in anims), sorted({a["fill"] for a in anims}))
        joint = any("joint" in s and "view-box" in dd for s, dd in rules)
        bad_pivot = []
        for a in anims:
            if a["name"] and re.search(r"\b(rotate|scale)\(", frames[a["name"]]):
                cls = re.findall(r"\.([\w-]+)", a["sel"])
                for e in els:
                    if cls and set(cls) <= set((e.get("class") or "").split()):
                        p = parent.get(e)
                        if not (joint and "joint" in (e.get("class") or "").split() and p is not None
                                and (p.get("transform") or "").strip().startswith("translate(")):
                            bad_pivot.append(e.get("class"))
        check("video: pivot pattern on rotating/scaling groups", not bad_pivot, bad_pivot[:5])
    # language
    texts = [e for e in els if local(e.tag) == "text"]
    glyphs = [e for e in els if local(e.tag) == "g" and e.get("data-text") is not None]
    info.update(text_elements=len(texts), glyph_groups=len(glyphs))
    if lines is not None:
        want = [ln for ln in lines if ln.strip()]
        got = ["".join(t.itertext()) for t in texts]
        check("language: <text> count = non-blank lines", len(got) == len(want), f"{len(got)} vs {len(want)}")
        check("language: <text> content = input lines", got == want, [g for g, w in zip(got, want) if g != w][:3])
    if text is not None:
        want = [c for c in text if not c.isspace()]
        got = [g.get("data-text") for g in glyphs]
        check("language: glyph groups = non-space characters", got == want, f"{len(got)} groups vs {len(want)} characters")
    # audio
    native = len(list(root.iter("{urn:audio-mdct}audio")))
    cdata = re.findall(r'<metadata id="av-export-audio"><!\[CDATA\[(.*?)\]\]></metadata>', raw, re.S)
    tracks = native + sum(len(re.findall(r'<audio xmlns="urn:audio-mdct"', c)) for c in cdata)
    if tracks:
        src = cdata[0] if cdata else raw
        tag = re.search(r'<audio xmlns="urn:audio-mdct"[^>]*>', src)
        rate = re.search(r'\brate="(\d+)"', tag.group(0)) if tag else None
        count = re.search(r'\bsamples="(\d+)"', tag.group(0)) if tag else None
        info.update(audio_tracks=tracks, audio_embedding="cdata" if cdata else "native")
        if rate and count:
            rate, samples = int(rate.group(1)), int(count.group(1))
            info["audio_seconds"] = samples / rate
            if info.get("durations"):
                check("audio: animation duration = audio duration",
                      all(abs(x - samples / rate) < 1e-3 for x in info["durations"]), info["durations"])
        check("audio: exactly one urn:audio-mdct track", tracks == 1, tracks)
    return {"file": str(path), "info": info, "checks": checks}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("svg")
    ap.add_argument("--text")
    ap.add_argument("--text-file")
    ap.add_argument("--lines")
    ap.add_argument("--ranges", default=str(HERE.parent / "tests" / "structure_ranges.json"))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    ranges = json.loads(pathlib.Path(a.ranges).read_text())
    text = a.text if a.text is not None else (pathlib.Path(a.text_file).read_text(encoding="utf-8") if a.text_file else None)
    lines = pathlib.Path(a.lines).read_text(encoding="utf-8").splitlines() if a.lines else None
    rep = report(a.svg, ranges, text, lines)
    failed = [c for c in rep["checks"] if not c[1]]
    if a.json:
        print(json.dumps({**rep, "checks": [{"check": c, "pass": p, "detail": d} for c, p, d in rep["checks"]],
                          "pass": not failed}, ensure_ascii=False, indent=1))
    else:
        for c, p, d in rep["checks"]:
            print(f"{'PASS' if p else 'FAIL'} {c}: {d}")
        print(json.dumps(rep["info"], ensure_ascii=False))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
