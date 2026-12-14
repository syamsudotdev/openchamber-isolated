"""Check the CodeImage conventions of an SVG file.

Usage: uv run --no-project python -I lint_codeimage.py <file.svg> [--json] [--allow-script]
           [--min-absolute 0.9] [--min-integer 0.7] [--max-depth 12]

Errors (exit 1):
  - not an <svg> root in the SVG namespace, or no viewBox; DOCTYPE/ENTITY present
  - <script> (unless --allow-script), <foreignObject> outside a player, external
    references (http/https/file URLs, <image> without a data: URL, @import)
  - a url(#id) or href="#id" that does not resolve
  - group ids that do not start with "g-" (ids of other modalities are allowed:
    audio-*, mdct-*, stochastic-*, verse-*, glyph-*, line-*, para-*, sub-*, codeaudio-*)
  - ids of reusable resources (gradients, patterns, clipPath, mask, filter,
    symbol and shapes inside <defs>) that do not start with "r-"
  - data-role other than object | part | effect; an object or part group without data-object-id
  - absolute path-command ratio below --min-absolute; integer-coordinate ratio
    below --min-integer (a number counts by its value: 1e3 and 1.0 are integers); nesting
    depth above --max-depth
Warnings:
  - a part whose data-object-id differs from its enclosing object's
  - a part id that does not start with g-<object>-
  - drawable elements outside any data-role group (coverage below 90 %)
"""
import argparse
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal

SVG = "{http://www.w3.org/2000/svg}"
XLINK = "{http://www.w3.org/1999/xlink}href"
DRAWABLE = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "use"}
RESOURCES = {"linearGradient", "radialGradient", "pattern", "clipPath", "mask", "filter", "symbol", "marker"}
GEOMETRY = ("x", "y", "width", "height", "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2", "y2")
OTHER_PREFIXES = ("audio-", "mdct-", "stochastic-", "verse-", "glyph-", "line-", "para-", "sub-", "codeaudio-")
NUM = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def local(tag):
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def is_integer(token):
    """Integer by value, so 1e3 and 1.0 count (exact decimal arithmetic, no float overflow)."""
    value = Decimal(token)
    return value == value.to_integral_value()


def depth_of(el, d=1):
    return max([d] + [depth_of(c, d + 1) for c in el])


def lint(path, allow_script=False, min_abs=0.9, min_int=0.7, max_depth=12):
    text = pathlib.Path(path).read_text(encoding="utf-8")
    errors, warnings = [], []
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):
        return {"file": str(path), "errors": ["DOCTYPE/ENTITY declarations are not allowed"], "warnings": []}
    root = ET.fromstring(text)
    if root.tag != SVG + "svg":
        errors.append("root is not <svg> in the SVG namespace")
    if not root.get("viewBox"):
        errors.append("root has no viewBox")
    audio_meta = set()
    for meta in root.iter(SVG + "metadata"):
        audio_meta.update(meta.iter())
    elements = [el for el in root.iter() if el not in audio_meta and el.tag.startswith(SVG)]
    ids = {el.get("id") for el in root.iter() if el.get("id")}
    parent = {c: p for p in root.iter() for c in p}

    def inside(el, name):
        p = parent.get(el)
        while p is not None:
            if local(p.tag) == name:
                return True
            p = parent.get(p)
        return False

    n_abs = n_cmd = n_int = n_num = 0
    drawable = covered = 0
    roles = {"object": 0, "part": 0, "effect": 0}
    for el in elements:
        name = local(el.tag)
        eid = el.get("id")
        if name == "script" and not allow_script:
            errors.append("<script> is not allowed in CodeImage (use --allow-script for a composed file)")
        if name == "foreignObject" and not allow_script:
            errors.append("<foreignObject> is not allowed in CodeImage")
        for attr, val in el.attrib.items():
            for ref in re.findall(r"url\(\s*['\"]?#([^)'\"]+)['\"]?\s*\)", val):
                if ref not in ids:
                    errors.append(f"url(#{ref}) does not resolve")
            if re.search(r"(https?|file):", val) and attr in ("href", XLINK, "style", "fill", "stroke", "src"):
                errors.append(f"external reference in {name}@{local(attr)}: {val[:60]}")
        href = el.get("href") or el.get(XLINK)
        if href:
            if href.startswith("#"):
                if href[1:] not in ids:
                    errors.append(f"href {href} does not resolve")
            elif not (name == "image" and href.startswith("data:")):
                errors.append(f"external href on <{name}>: {href[:60]}")
        if name == "style" and "@import" in (el.text or ""):
            errors.append("@import in <style>")
        if name == "g" and eid and not eid.startswith("g-") and not eid.startswith(OTHER_PREFIXES):
            errors.append(f"group id {eid!r} should start with g-")
        if eid and (name in RESOURCES or (inside(el, "defs") and name in DRAWABLE | {"g"})) \
                and not eid.startswith("r-") and not eid.startswith(OTHER_PREFIXES):
            errors.append(f"resource id {eid!r} should start with r-")
        role = el.get("data-role")
        if role is not None:
            if role not in roles:
                errors.append(f"{eid or name}: data-role {role!r} is not object, part or effect")
            else:
                roles[role] += 1
            if role in ("object", "part") and not el.get("data-object-id"):
                errors.append(f"{eid or name}: data-role={role} needs data-object-id")
            if role == "part":
                p = parent.get(el)
                while p is not None and p.get("data-role") != "object":
                    p = parent.get(p)
                obj = p.get("data-object-id") if p is not None else None
                if obj and obj != el.get("data-object-id"):
                    warnings.append(f"{eid}: part of object {obj!r} but data-object-id={el.get('data-object-id')!r}")
                if eid and obj and not eid.startswith(f"g-{obj}-") and not eid.startswith(OTHER_PREFIXES):
                    warnings.append(f"{eid}: part id should start with g-{obj}-")
        if name in DRAWABLE and not inside(el, "defs") and not inside(el, "clipPath") and not inside(el, "mask"):
            drawable += 1
            p = parent.get(el)
            while p is not None and p.get("data-role") is None:
                p = parent.get(p)
            covered += p is not None
        if name == "path" and el.get("d"):
            letters = re.findall(r"[A-Za-z]", NUM.sub(" ", el.get("d")))  # the e of 1e3 is not a command
            n_cmd += len(letters)
            n_abs += sum(c.isupper() for c in letters)
        values = [el.get(a) for a in GEOMETRY if el.get(a) is not None]
        if name == "path" and el.get("d"):
            values.append(el.get("d"))
        if name in ("polygon", "polyline") and el.get("points"):
            values.append(el.get("points"))
        for v in values:
            for tok in NUM.findall(v):
                n_num += 1
                n_int += is_integer(tok)
    abs_ratio = n_abs / n_cmd if n_cmd else 1.0
    int_ratio = n_int / n_num if n_num else 1.0
    depth = depth_of(root)
    if abs_ratio < min_abs:
        errors.append(f"absolute path-command ratio {abs_ratio:.3f} < {min_abs}")
    if int_ratio < min_int:
        errors.append(f"integer-coordinate ratio {int_ratio:.3f} < {min_int}")
    if depth > max_depth:
        errors.append(f"nesting depth {depth} > {max_depth}")
    coverage = covered / drawable if drawable else 1.0
    if coverage < 0.9:
        warnings.append(f"only {coverage:.0%} of drawable elements sit inside a data-role group")
    return {"file": str(path), "errors": errors, "warnings": warnings, "roles": roles,
            "absolute_ratio": round(abs_ratio, 3), "integer_ratio": round(int_ratio, 3), "depth": depth,
            "role_coverage": round(coverage, 3), "drawable": drawable}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("svg")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-script", action="store_true")
    ap.add_argument("--min-absolute", type=float, default=0.9)
    ap.add_argument("--min-integer", type=float, default=0.7)
    ap.add_argument("--max-depth", type=int, default=12)
    a = ap.parse_args()
    rep = lint(a.svg, a.allow_script, a.min_absolute, a.min_integer, a.max_depth)
    if a.json:
        print(json.dumps(rep, indent=1))
    else:
        for e in rep["errors"]:
            print("ERROR", e)
        for w in rep["warnings"]:
            print("WARN ", w)
        print(f"{len(rep['errors'])} errors, {len(rep['warnings'])} warnings; roles={rep.get('roles')} "
              f"absolute={rep.get('absolute_ratio')} integer={rep.get('integer_ratio')} depth={rep.get('depth')} "
              f"coverage={rep.get('role_coverage')}")
    sys.exit(1 if rep["errors"] else 0)


if __name__ == "__main__":
    main()
