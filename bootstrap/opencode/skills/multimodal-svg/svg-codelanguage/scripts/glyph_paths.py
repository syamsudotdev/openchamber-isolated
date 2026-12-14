"""Draw text as font glyph outlines in an SVG document (calligraphy, lettering).

Usage:
  uv run --no-project --with fonttools==4.69.1 python -I glyph_paths.py --font F.ttf
      [--font-number 0] --font-license "OFL-1.1" (--text "..." | --text-file f.txt)
      --out out.svg [--form a|b] [--size 96] [--x 80] [--y 160]
      [--object poem] [--fill "#111"] [--title ...] [--lang ...]

Forms:
  a (default)  One row per input line, top to bottom. Each non-space character
               becomes <g id="glyph-NN" data-role="part" data-object-id=...
               data-text="..." data-char-index="i"> with an ink <path> in font
               units (y up) and transform="matrix(s 0 0 -s tx ty)".
               Characters advance by their hmtx advance width times s.
  b            One column per input line, columns right to left. Each column is
               <g id="verse-N" data-verse="N" transform="translate(x 0)">, each
               character <g id="glyph-NN" data-glyph="NN" data-text="..."
               transform="translate(0 y) scale(s -s)"> with an ink <path>.
               Every character advances size*1.1 vertically.

Path data is in font units, integer, absolute M L Q C Z, from fontTools
SVGPathPen (H/V and implicit pairs are expanded to L). The scale is
s = size / unitsPerEm. Spaces advance the pen and make no group. The root
carries data-units-per-em for median_guides.py, and <desc> records the font
family, copyright, the license string and name ID 14 when present.
A font whose OS/2 fsType has bit 0x0002 (restricted embedding) is refused.
Missing glyphs are reported with the characters they are needed for.
Prints a JSON summary on stdout.
"""
import argparse
import json
import pathlib
import re
from xml.sax.saxutils import escape

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

SVG_NS = "http://www.w3.org/2000/svg"
TOKEN = re.compile(r"[A-Za-z]|-?\d+(?:\.\d+)?")


def num(v, places=4):
    text = f"{float(v):.{places}f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def attr(v):
    return escape(str(v), {'"': "&quot;"})


def canonicalize(data):
    """Expand H/V and implicit repeat pairs into absolute M L Q C Z, integers."""
    tokens = TOKEN.findall(data)
    out, i, cmd = [], 0, None
    cx = cy = sx = sy = 0
    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd == "Z":
                out.append("Z")
                cx, cy = sx, sy
                cmd = None
                continue
            if cmd.islower() or cmd not in "MLQCHVZ":
                raise SystemExit(f"unexpected path command {cmd!r}")
        values = []
        while i < len(tokens) and not tokens[i].isalpha():
            values.append(int(round(float(tokens[i]))))
            i += 1
        if cmd is None:
            raise SystemExit("path data without a command")
        if cmd == "M":
            if len(values) % 2:
                raise SystemExit("M needs coordinate pairs")
            for k in range(0, len(values), 2):
                x, y = values[k], values[k + 1]
                if k == 0:
                    out.append(f"M{x} {y}")
                    sx, sy = x, y
                else:
                    out.append(f"L{x} {y}")
                cx, cy = x, y
        elif cmd == "L":
            if len(values) % 2:
                raise SystemExit("L needs coordinate pairs")
            for k in range(0, len(values), 2):
                x, y = values[k], values[k + 1]
                out.append(f"L{x} {y}")
                cx, cy = x, y
        elif cmd == "Q":
            if len(values) % 4:
                raise SystemExit("Q needs 4 coordinates per segment")
            for k in range(0, len(values), 4):
                x1, y1, x, y = values[k:k + 4]
                out.append(f"Q{x1} {y1} {x} {y}")
                cx, cy = x, y
        elif cmd == "C":
            if len(values) % 6:
                raise SystemExit("C needs 6 coordinates per segment")
            for k in range(0, len(values), 6):
                x1, y1, x2, y2, x, y = values[k:k + 6]
                out.append(f"C{x1} {y1} {x2} {y2} {x} {y}")
                cx, cy = x, y
        elif cmd == "H":
            for x in values:
                out.append(f"L{x} {cy}")
                cx = x
        elif cmd == "V":
            for y in values:
                out.append(f"L{cx} {y}")
                cy = y
    result = "".join(out)
    if "." in result:
        raise SystemExit("path data still has a decimal point")
    return result


def glyph_path(font, glyph_set, name):
    pen = SVGPathPen(glyph_set, ntos=lambda v: str(round(v)))
    glyph_set[name].draw(pen)
    return canonicalize(pen.getCommands())


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--font", required=True)
    ap.add_argument("--font-number", type=int, default=0)
    ap.add_argument("--font-license", required=True)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--text")
    group.add_argument("--text-file")
    ap.add_argument("--out", required=True)
    ap.add_argument("--form", choices=("a", "b"), default="a")
    ap.add_argument("--size", type=float, default=96)
    ap.add_argument("--x", type=float, default=80)
    ap.add_argument("--y", type=float, default=160)
    ap.add_argument("--object", default="poem")
    ap.add_argument("--fill", default="#111")
    ap.add_argument("--title")
    ap.add_argument("--lang")
    a = ap.parse_args()

    if not a.font_license.strip():
        raise SystemExit("--font-license must not be empty")
    if a.size <= 0:
        raise SystemExit("--size must be > 0")

    try:
        font = TTFont(a.font, fontNumber=a.font_number)
    except Exception as exc:  # font file missing or unsupported
        raise SystemExit(f"cannot open font {a.font}: {exc}")
    if "OS/2" in font and (font["OS/2"].fsType & 0x0002):
        raise SystemExit(
            f"font {a.font} has OS/2 fsType bit 0x0002 (restricted embedding); outlines "
            "may not be embedded in this document")
    table = font["name"]
    family = table.getDebugName(1) or ""
    copyright_text = " ".join((table.getDebugName(0) or "").split())
    license_url = table.getDebugName(14) or ""

    upem = font["head"].unitsPerEm
    scale = a.size / upem
    glyph_set = font.getGlyphSet()
    cmap = font.getBestCmap()
    hmtx = font["hmtx"]

    if a.text is not None:
        lines = a.text.split("\n")
    else:
        lines = pathlib.Path(a.text_file).read_text(encoding="utf-8").splitlines()

    missing = []
    for line in lines:
        for ch in line:
            if not ch.isspace() and ord(ch) not in cmap and ch not in missing:
                missing.append(ch)
    if missing:
        raise SystemExit(
            f'missing glyphs in font "{family}" for characters: '
            + " ".join(missing))

    names = {ord(ch): cmap[ord(ch)] for line in lines for ch in line
             if not ch.isspace()}

    body, glyph_no = [], 0
    total_chars = sum(len(line) for line in lines)
    path_chars = 0

    if a.form == "a":
        body.append(f'  <g id="g-{attr(a.object)}" data-role="object"'
                    f' data-object-id="{attr(a.object)}">')
        row_step = a.size * 1.5
        for row, line in enumerate(lines):
            baseline = a.y + row * row_step
            pen_x = a.x
            for index, ch in enumerate(line):
                if ch.isspace():
                    if ord(ch) in cmap:
                        pen_x += hmtx[cmap[ord(ch)]][0] * scale
                    elif ch == " ":
                        pen_x += a.size * 0.5
                    continue
                name = names[ord(ch)]
                d = glyph_path(font, glyph_set, name)
                glyph_no += 1
                path_chars += len(d)
                body.append(
                    f'    <g id="glyph-{glyph_no:02d}" data-role="part"'
                    f' data-object-id="{attr(a.object)}" data-text="{attr(ch)}"'
                    f' data-char-index="{index}">')
                body.append(
                    f'      <path class="ink" d="{d}"'
                    f' transform="matrix({num(scale)} 0 0 -{num(scale)}'
                    f' {num(pen_x, 2)} {num(baseline, 2)})" fill="{attr(a.fill)}"/>')
                body.append("    </g>")
                pen_x += hmtx[name][0] * scale
        body.append("  </g>")
    else:
        columns = len(lines)
        pitch = a.size * 1.1
        for col, line in enumerate(lines):
            col_x = a.x + (columns - 1 - col) * pitch
            body.append(f'  <g id="verse-{col + 1}" data-verse="{col + 1}"'
                        f' transform="translate({num(col_x, 2)} 0)">')
            pen_y = a.y
            for ch in line:
                if ch.isspace():
                    pen_y += pitch
                    continue
                name = names[ord(ch)]
                d = glyph_path(font, glyph_set, name)
                glyph_no += 1
                path_chars += len(d)
                body.append(
                    f'    <g id="glyph-{glyph_no:02d}" data-glyph="{glyph_no:02d}"'
                    f' data-text="{attr(ch)}"'
                    f' transform="translate(0 {num(pen_y, 2)})'
                    f' scale({num(scale)} -{num(scale)})">')
                body.append(f'      <path class="ink" d="{d}" fill="{attr(a.fill)}"/>')
                body.append("    </g>")
                pen_y += pitch
            body.append("  </g>")

    root = [f'<svg xmlns="{SVG_NS}" viewBox="0 0 1024 576"'
            f' data-units-per-em="{upem}"'
            + (f' xml:lang="{attr(a.lang)}"' if a.lang else "")
            + ">"]
    if a.title:
        root.append(f"  <title>{escape(a.title)}</title>")
    desc = [f"Font: {family}.", f"License: {a.font_license.strip()}."]
    if copyright_text:
        desc.insert(1, "Copyright: " + copyright_text
                    + ("" if copyright_text.endswith(".") else "."))
    if license_url:
        desc.append(f"License URL: {license_url}.")
    root.append(f"  <desc>{escape(' '.join(desc))}</desc>")
    out = "\n".join(root + body + ["</svg>"]) + "\n"
    path = pathlib.Path(a.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(out, encoding="utf-8")

    print(json.dumps({"glyphs": glyph_no, "chars": total_chars,
                      "path_chars": path_chars, "form": a.form,
                      "font_family": family}, ensure_ascii=False))


if __name__ == "__main__":
    main()
