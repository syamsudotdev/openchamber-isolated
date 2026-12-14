"""Lint the CodeLanguage conventions of an SVG document (text, glyphs, subtitles).

Usage:
  uv run --no-project python -I lint_codelanguage.py <file.svg>
      [--lines lines.txt] [--text "..."] [--text-file f.txt] [--json]

Errors (exit 1):
  - <text> without x/y, or without an effective font-size / font-family
    (own attribute or an ancestor's)
  - with --lines: <text> count differs from the non-blank input lines, or a
    textContent differs from its input line in appearance order
  - glyph groups (g[data-text]) whose data-text sequence differs from the
    non-space characters of --text / --text-file
  - a glyph group without path.ink (or g.ink)
  - a non-integer number in ink path data
  - a glyph group or its ink path without a negative y scale (flip) in its own
    or the path's transform
  - median paths whose data-order is not 1..n within a glyph
  - subtitle animations that do not use steps(1,end) or do not share one duration
Warnings:
  - more than 2,000 path characters per glyph on average (token cost)
  - median paths present without <metadata id="median-license">
"""
import argparse
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

SVG = "{http://www.w3.org/2000/svg}"
TIME = re.compile(r"^(\d+(?:\.\d+)?|\.\d+)(ms|s)$")
TRANSFORM = re.compile(r"(matrix|scale)\s*\(([^)]*)\)")
NUMBER = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def classes(el):
    return (el.get("class") or "").split()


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
            key, value = part.split(":", 1)
            out[key.strip().lower()] = value.strip()
    return out


def parse_animation(value):
    tokens = re.findall(r"[\w.%-]+\([^)]*\)|[^\s]+", value)
    item = {"name": None, "duration": None, "timing": "ease"}
    for token in tokens:
        total = seconds(token)
        if total is not None:
            item["duration"] = total
        elif token.startswith(("steps(", "cubic-bezier(", "linear(")) \
                or token in ("linear", "ease", "ease-in", "ease-out", "ease-in-out"):
            item["timing"] = token.replace(" ", "")
        elif token in ("both", "forwards", "backwards", "none", "infinite",
                       "normal", "reverse", "alternate", "alternate-reverse",
                       "running", "paused") or re.fullmatch(r"\d+(\.\d+)?", token):
            continue
        else:
            item["name"] = token
    return item


def effective(el, parent, name):
    node = el
    while node is not None:
        value = node.get(name)
        if value is not None and value.strip():
            return value
        node = parent.get(node)
    return None


def flips(value):
    """True if the transform has a negative y scale."""
    for kind, args in TRANSFORM.findall(value or ""):
        nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", args)]
        if kind == "matrix" and len(nums) == 6 and nums[3] < 0:
            return True
        if kind == "scale" and nums and (nums[-1] < 0 or (len(nums) == 1 and nums[0] < 0)):
            return True
    return False


def ink_number_error(d):
    for token in NUMBER.findall(d or ""):
        if "." in token or "e" in token.lower():
            return token
    return None


def lint(path, lines_path=None, text=None, text_file=None):
    errors, warnings = [], []
    source = pathlib.Path(path).read_text(encoding="utf-8")
    if "<!DOCTYPE" in source.upper() or "<!ENTITY" in source.upper():
        return {"file": str(path), "errors": ["DOCTYPE/ENTITY declarations are not allowed"],
                "warnings": [], "texts": 0, "glyphs": 0, "median_paths": 0, "subtitles": 0}
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        return {"file": str(path), "errors": [f"XML parse error: {exc}"],
                "warnings": [], "texts": 0, "glyphs": 0, "median_paths": 0, "subtitles": 0}
    parent = {child: el for el in root.iter() for child in el}

    texts = [el for el in root.iter() if local(el.tag) == "text"]
    for el in texts:
        for name in ("x", "y"):
            if el.get(name) is None:
                errors.append(f'<text id="{el.get("id", "?")}"> has no {name}')
        for name in ("font-size", "font-family"):
            if effective(el, parent, name) is None:
                errors.append(f'<text id="{el.get("id", "?")}"> has no effective {name}')

    if lines_path:
        raw = [line for line in pathlib.Path(lines_path).read_text(
            encoding="utf-8").splitlines() if line.strip()]
        # A subtitle file ("<start> <end> <text>") compares against its text field.
        subtitle = bool(raw) and all(
            re.match(r"^\s*[-+]?\d+(?:\.\d+)?\s+[-+]?\d+(?:\.\d+)?\s+\S", line)
            for line in raw)
        wanted = [line.split(None, 2)[2] for line in raw] if subtitle else raw
        got = [el.text or "" for el in texts]
        if len(got) != len(wanted):
            errors.append(f"<text> count {len(got)} != non-blank input lines {len(wanted)}")
        for number, (actual, expected) in enumerate(zip(got, wanted), 1):
            if actual != expected:
                errors.append(f"text {number} {actual!r} != input line {expected!r}")

    glyphs = [el for el in root.iter() if local(el.tag) == "g" and el.get("data-text") is not None]
    if text is not None or text_file is not None:
        wanted = text if text is not None else pathlib.Path(text_file).read_text(encoding="utf-8")
        sequence = [ch for ch in wanted if not ch.isspace()]
        got = [el.get("data-text") for el in glyphs]
        if got != sequence:
            errors.append(
                f"glyph data-text sequence ({len(got)}) != input non-space characters "
                f"({len(sequence)})")
    path_chars, median_paths = 0, 0
    for group in glyphs:
        gid = group.get("id", "?")
        ink = [el for el in group.iter()
               if el is not group and "ink" in classes(el)
               and local(el.tag) in ("path", "g")]
        if not ink:
            errors.append(f'glyph {gid}: no path.ink (or g.ink)')
        for el in ink:
            if local(el.tag) == "path":
                bad = ink_number_error(el.get("d"))
                if bad is not None:
                    errors.append(f'glyph {gid}: non-integer number {bad!r} in ink path data')
                path_chars += len(el.get("d") or "")
        flipped = flips(group.get("transform")) or any(
            flips(el.get("transform")) for el in ink if local(el.tag) == "path")
        if not flipped:
            errors.append(f"glyph {gid}: no negative y scale (flip) in its own or ink path transform")
        medians = [el for el in group.iter() if el is not group and "median" in classes(el)]
        median_paths += len(medians)
        orders = []
        for el in medians:
            try:
                orders.append(int(el.get("data-order", "")))
            except ValueError:
                errors.append(f"glyph {gid}: median path without an integer data-order")
        if orders and orders != list(range(1, len(orders) + 1)):
            errors.append(f"glyph {gid}: median data-order {orders} is not 1..{len(orders)}")
    if glyphs and path_chars / len(glyphs) > 2000:
        warnings.append(f"{path_chars / len(glyphs):.0f} path characters per glyph on average "
                        "(above 2000)")
    if median_paths:
        meta = [el for el in root.iter() if local(el.tag) == "metadata"
                and el.get("id") == "median-license"]
        if not meta:
            warnings.append('median paths without <metadata id="median-license">')

    css = "\n".join((el.text or "") for el in root.iter() if local(el.tag) == "style")
    keyframes, rules = split_blocks(css)
    durations, subtitles = set(), 0
    for selector, decl in rules:
        values = declarations(decl)
        if "animation" not in values:
            continue
        item = parse_animation(values["animation"])
        if "sub-" not in selector and not (item["name"] or "").startswith("kf_sub_"):
            continue
        subtitles += 1
        timing = item["timing"]
        if timing not in ("steps(1,end)", "steps(1,jump-end)"):
            errors.append(f"{selector}: subtitle animation timing {timing} (use steps(1,end))")
        if item["duration"] is None:
            errors.append(f"{selector}: subtitle animation without a duration")
        else:
            durations.add(round(item["duration"], 6))
    if len(durations) > 1:
        errors.append(f"subtitle animations do not share one duration: {sorted(durations)}")
    if subtitles and not keyframes:
        errors.append("subtitle animations without @keyframes")

    return {"file": str(path), "errors": errors, "warnings": warnings,
            "texts": len(texts), "glyphs": len(glyphs),
            "median_paths": median_paths, "subtitles": subtitles}


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("svg")
    ap.add_argument("--lines")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--text")
    group.add_argument("--text-file")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    report = lint(a.svg, a.lines, a.text, a.text_file)
    if a.json:
        print(json.dumps(report, indent=1, ensure_ascii=False))
    else:
        for error in report["errors"]:
            print("ERROR", error)
        for warning in report["warnings"]:
            print("WARN ", warning)
        print(f"{len(report['errors'])} errors, {len(report['warnings'])} warnings; "
              f"texts={report['texts']} glyphs={report['glyphs']} "
              f"median_paths={report['median_paths']} subtitles={report['subtitles']}")
    sys.exit(1 if report["errors"] else 0)


if __name__ == "__main__":
    main()
