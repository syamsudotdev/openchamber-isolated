"""Check the CodeVideo conventions of an animated SVG.

Usage: uv run --no-project python -I lint_codevideo.py <file.svg> [--duration <seconds>] [--json]

Errors (exit 1):
  - an `animation` names a @keyframes block that does not exist
  - animations do not share one duration (or differ from --duration)
  - timing function other than `linear` or `steps(1,end)`
  - fill mode other than `both` or `forwards`; iteration count other than 1
  - a @keyframes stop outside 0%..100%, or stops out of order
  - a group animated with rotate() or scale() lacks the pivot pattern: an outer
    <g transform="translate(...)"> parent and an inner <g> with class `joint`
    (rule `.joint{transform-origin:0px 0px;transform-box:view-box}` present)
  - SMIL `dur` differs from the shared duration
Warnings:
  - keyframe names without the `kf_` prefix
  - stop percentages with more than 4 decimals
  - CSS `d: path()` in keyframes: Chrome 52+ and Firefox 97+ animate it, Safari
    (27.2, 2026) does not (MDN browser-compat-data css.properties.d)
  - selectors that are not simple class selectors (not checked for the pivot pattern)
"""
import argparse
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

SVG = "{http://www.w3.org/2000/svg}"
TIME = re.compile(r"^(\d+(?:\.\d+)?|\.\d+)(ms|s)$")


def seconds(token):
    m = TIME.match(token)
    return float(m.group(1)) / (1000 if m.group(2) == "ms" else 1) if m else None


def split_blocks(css):
    """Return ({name: body}, [(selector, declarations)]) from CSS text."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    keyframes, rules, i = {}, [], 0
    while i < len(css):
        m = re.compile(r"@keyframes\s+([^\s{]+)\s*\{").search(css, i)
        end = m.start() if m else len(css)
        for sel, decl in re.findall(r"([^{}]+)\{([^{}]*)\}", css[i:end]):
            rules.append((sel.strip(), decl.strip()))
        if not m:
            break
        depth, j = 1, m.end()
        while j < len(css) and depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        keyframes[m.group(1)] = css[m.end():j - 1]
        i = j
    return keyframes, rules


def declarations(text):
    out = {}
    for part in text.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def split_commas(value):
    parts, depth, cur = [], 0, ""
    for ch in value:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return parts + [cur.strip()] if cur.strip() else parts


def parse_animation(value):
    """One shorthand item -> dict(name, duration, timing, iterations, fill)."""
    tokens = re.findall(r"[\w.%-]+\([^)]*\)|[^\s]+", value)
    item = {"name": None, "duration": None, "timing": "ease", "iterations": "1", "fill": "none"}
    times = []
    for tok in tokens:
        s = seconds(tok)
        if s is not None:
            times.append(s)
        elif tok in ("linear", "ease", "ease-in", "ease-out", "ease-in-out", "step-start", "step-end") \
                or tok.startswith(("steps(", "cubic-bezier(", "linear(")):
            item["timing"] = tok.replace(" ", "")
        elif tok in ("both", "forwards", "backwards", "none"):
            item["fill"] = tok
        elif tok == "infinite" or re.fullmatch(r"\d+(\.\d+)?", tok):
            item["iterations"] = tok
        elif tok in ("normal", "reverse", "alternate", "alternate-reverse", "running", "paused"):
            continue
        else:
            item["name"] = tok
    if times:
        item["duration"] = times[0]
    return item


def stops(body):
    out = []
    for sel, decl in re.findall(r"([^{}]+)\{([^{}]*)\}", body):
        for p in sel.split(","):
            p = p.strip()
            p = {"from": "0%", "to": "100%"}.get(p, p)
            out.append((p, decl))
    return out


def lint(path, want=None):
    text = pathlib.Path(path).read_text(encoding="utf-8")
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):
        return {"errors": ["DOCTYPE/ENTITY declarations are not allowed"], "warnings": []}
    root = ET.fromstring(text)
    errors, warnings = [], []
    css = "\n".join((s.text or "") for s in root.iter(SVG + "style"))
    keyframes, rules = split_blocks(css)
    parent = {c: p for p in root.iter() for c in p}
    joint_ok = any(
        "joint" in re.findall(r"\.([\w-]+)", sel)
        and re.sub(r"\s", "", declarations(d).get("transform-origin", "")) in ("0px0px", "00", "0px0", "00px")
        and declarations(d).get("transform-box") == "view-box"
        for sel, d in rules)
    animations, durations = [], set()
    for sel, decl in rules:
        d = declarations(decl)
        items = [parse_animation(v) for v in split_commas(d["animation"])] if "animation" in d else []
        if "animation-name" in d:
            items.append({"name": d["animation-name"], "duration": seconds(d.get("animation-duration", "0s")),
                          "timing": d.get("animation-timing-function", "ease").replace(" ", ""),
                          "iterations": d.get("animation-iteration-count", "1"),
                          "fill": d.get("animation-fill-mode", "none")})
        for it in items:
            it["selector"] = sel
            animations.append(it)
            if it["name"] not in keyframes:
                errors.append(f"{sel}: animation {it['name']!r} has no @keyframes")
            if it["duration"] is None:
                errors.append(f"{sel}: animation without a duration")
            else:
                durations.add(round(it["duration"], 6))
            if it["timing"] not in ("linear", "steps(1,end)", "steps(1,jump-end)"):
                errors.append(f"{sel}: timing {it['timing']} (use linear or steps(1,end))")
            if it["fill"] not in ("both", "forwards"):
                errors.append(f"{sel}: fill mode {it['fill']} (use both or forwards)")
            if it["iterations"] != "1":
                errors.append(f"{sel}: iteration count {it['iterations']} (use 1; one shared timeline)")
    smil = [el for el in root.iter() if el.tag in (SVG + "animate", SVG + "animateTransform", SVG + "animateMotion", SVG + "set")]
    for el in smil:
        s = seconds(el.get("dur", ""))
        if s is None:
            errors.append(f"SMIL <{el.tag.split('}')[1]}> without a dur in seconds")
        else:
            durations.add(round(s, 6))
    if want is not None:
        durations.add(round(want, 6))
    if len(durations) > 1:
        errors.append(f"animations do not share one duration: {sorted(durations)}")
    for name, body in keyframes.items():
        if not name.startswith("kf_"):
            warnings.append(f"@keyframes {name}: name should start with kf_")
        last = -1.0
        for p, decl in stops(body):
            m = re.fullmatch(r"(\d+(?:\.(\d+))?)%", p)
            if not m:
                errors.append(f"@keyframes {name}: bad stop {p!r}")
                continue
            v = float(m.group(1))
            if m.group(2) and len(m.group(2)) > 4:
                warnings.append(f"@keyframes {name}: stop {p} has more than 4 decimals")
            if not 0 <= v <= 100 or v < last:
                errors.append(f"@keyframes {name}: stop {p} out of range or out of order")
            last = max(last, v)
            if re.search(r"(^|;)\s*d\s*:", decl):
                warnings.append(f"@keyframes {name}: CSS d:path() animates in Chrome 52+ and Firefox 97+, "
                                "not in Safari; prefer a steps(1,end) opacity pose switch")
    # Pivot pattern for rotating or scaling groups.
    pivots = 0
    for it in animations:
        body = keyframes.get(it["name"], "")
        if not re.search(r"\b(rotate|scale)\(", body):
            continue
        classes = re.fullmatch(r"(?:g)?((?:\.[\w-]+)+)", it["selector"].replace(" ", ""))
        if not classes:
            warnings.append(f"{it['selector']}: not a simple class selector; pivot pattern not checked")
            continue
        need = set(classes.group(1).strip(".").split("."))
        targets = [el for el in root.iter() if need <= set((el.get("class") or "").split())]
        if not targets:
            errors.append(f"{it['selector']}: no element has these classes")
        for el in targets:
            par = parent.get(el)
            ok = (el.tag == SVG + "g" and "joint" in (el.get("class") or "").split() and joint_ok
                  and par is not None and par.tag == SVG + "g"
                  and (par.get("transform") or "").strip().startswith("translate("))
            if ok:
                pivots += 1
            else:
                errors.append(f"{it['selector']}: rotate/scale needs <g transform=\"translate(x y)\"> > "
                              "<g class=\"... joint\"> and the .joint pivot rule")
    return {"file": str(path), "errors": errors, "warnings": warnings, "keyframes": len(keyframes),
            "animations": len(animations), "smil": len(smil), "durations": sorted(durations), "pivots": pivots}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("svg")
    ap.add_argument("--duration", type=float)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    rep = lint(a.svg, a.duration)
    if a.json:
        print(json.dumps(rep, indent=1))
    else:
        for e in rep["errors"]:
            print("ERROR", e)
        for w in rep["warnings"]:
            print("WARN ", w)
        print(f"{len(rep['errors'])} errors, {len(rep['warnings'])} warnings; keyframes={rep['keyframes']} "
              f"animations={rep['animations']} durations={rep['durations']} pivots={rep['pivots']}")
    sys.exit(1 if rep["errors"] else 0)


if __name__ == "__main__":
    main()
