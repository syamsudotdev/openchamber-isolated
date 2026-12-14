"""Attach stroke medians (Make Me a Hanzi graphics.txt layout) to glyph outlines.

Usage:
  uv run --no-project python -I median_guides.py <glyphs.svg>
      --medians medians.jsonl --license-file LICENSE.txt --out out.svg
      [--source-em 1024] [--y-shift 124] [--stroke-width 24]

Input: each medians.jsonl line is {"character": "灯", "medians": [[[x, y], ...], ...]}
in the source em (default 1024 units, y up, baseline after subtracting --y-shift).
Map each point to font units with
  font_x = x * upem / source_em
  font_y = (y - y_shift) * upem / source_em
where upem is read from data-units-per-em on the root <svg> (written by
glyph_paths.py). For every glyph group (g[data-text]) whose character has
medians, append one <path class="median" data-order="k" .../> per stroke, in the
same coordinate system as the ink path (form A copies the ink path's transform;
form B inherits the group transform). No clip regions are used.

The license text is embedded as
<metadata id="median-license"><![CDATA[...]]></metadata>; a license text that
contains "]]>" is refused. Prints a JSON summary on stdout.
"""
import argparse
import json
import pathlib
import xml.etree.ElementTree as ET

SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", "http://www.w3.org/2000/svg")


def num(v, places=4):
    text = f"{float(v):.{places}f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def classes(el):
    return (el.get("class") or "").split()


def load_medians(path):
    table = {}
    for number, raw in enumerate(pathlib.Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
            char = row["character"]
            strokes = row["medians"]
        except (ValueError, KeyError) as exc:
            raise SystemExit(f"{path}:{number}: bad median line: {exc}")
        if not isinstance(strokes, list) or not strokes:
            raise SystemExit(f"{path}:{number}: medians must be a non-empty list")
        for stroke in strokes:
            if not isinstance(stroke, list) or len(stroke) < 2:
                raise SystemExit(f"{path}:{number}: each median needs at least 2 points")
        table[char] = strokes
    if not table:
        raise SystemExit(f"{path}: no median records")
    return table


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("glyphs")
    ap.add_argument("--medians", required=True)
    ap.add_argument("--license-file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--source-em", type=float, default=1024)
    ap.add_argument("--y-shift", type=float, default=124)
    ap.add_argument("--stroke-width", type=float, default=24)
    a = ap.parse_args()

    if a.source_em <= 0:
        raise SystemExit("--source-em must be > 0")
    source = pathlib.Path(a.glyphs).read_text(encoding="utf-8")
    if "<!DOCTYPE" in source.upper() or "<!ENTITY" in source.upper():
        raise SystemExit("DOCTYPE/ENTITY declarations are not allowed")
    root = ET.fromstring(source)
    if root.tag != SVG + "svg":
        raise SystemExit("root element is not <svg>")

    upem_text = root.get("data-units-per-em")
    if not upem_text:
        raise SystemExit("the SVG has no data-units-per-em attribute (run glyph_paths.py)")
    try:
        upem = float(upem_text)
    except ValueError:
        raise SystemExit(f"bad data-units-per-em: {upem_text!r}")
    if upem <= 0:
        raise SystemExit("data-units-per-em must be > 0")

    license_path = pathlib.Path(a.license_file)
    license_text = license_path.read_text(encoding="utf-8")
    if not license_text.strip():
        raise SystemExit(f"{license_path}: license text is empty")
    if "]]>" in license_text:
        raise SystemExit(f"{license_path}: license text contains ']]>' and cannot be a CDATA block")

    table = load_medians(a.medians)
    matched, medians, missing = 0, 0, []
    for char in table:
        groups = [g for g in root.iter(SVG + "g") if g.get("data-text") == char]
        if not groups:
            missing.append(char)
            continue
        for group in groups:
            ink = next((el for el in group.iter()
                        if el is not group and "ink" in classes(el)
                        and el.tag in (SVG + "path", SVG + "g")), None)
            if ink is None:
                raise SystemExit(f'glyph group for {char!r} has no path.ink')
            ink_transform = ink.get("transform") if ink.tag == SVG + "path" else None
            got = 0
            for order, stroke in enumerate(table[char], 1):
                points = [
                    (round(float(x) * upem / a.source_em),
                     round((float(y) - a.y_shift) * upem / a.source_em))
                    for x, y in stroke]
                d = "M " + " L ".join(f"{x} {y}" for x, y in points)
                attrs = {"class": "median", "data-order": str(order), "d": d,
                         "fill": "none", "stroke": "#c00",
                         "stroke-width": num(a.stroke_width)}
                if ink_transform:
                    attrs["transform"] = ink_transform
                ET.SubElement(group, SVG + "path", attrs)
                got += 1
            if got:
                matched += 1
                medians += got

    metadata = f'<metadata id="median-license"><![CDATA[{license_text}]]></metadata>'
    ET.indent(root, space="  ")
    text = ET.tostring(root, encoding="unicode")
    closing = "</svg>"
    if not text.rstrip().endswith(closing):
        raise SystemExit("cannot find the closing </svg> tag")
    text = text.rstrip()[:-len(closing)] + metadata + closing + "\n"
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")

    print(json.dumps({"glyphs_with_medians": matched, "medians": medians,
                      "missing": missing}, ensure_ascii=False))


if __name__ == "__main__":
    main()
