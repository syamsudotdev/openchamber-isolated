"""Typeset plain text into an SVG document (lines, vertical columns or subtitles).

Usage:
  uv run --no-project python -I text_layout.py <lines.txt> --out <file.svg>
      [--mode horizontal|vertical|subtitles]
      [--x 80] [--y 120] [--font-size 32] [--line-height 1.5]
      [--letter-spacing 0] [--fill "#222"] [--font-family "serif"]
      [--width 1024] [--height 576] [--duration <seconds>]
      [--title <text>] [--lang <tag>]

Modes:
  horizontal  One <text> per non-blank input line, top to bottom. Blank lines
              start a new paragraph group (<g id="para-N" data-paragraph="N">).
              --x is the left margin; --y is the first baseline.
  vertical    One <text> per non-blank input line, one column per line, columns
              right to left with writing-mode="vertical-rl". --x is the right
              margin of the first (rightmost) column; --y is the top.
  subtitles   Each input line is "<start_s> <end_s> <text>". The script writes
              one <g id="sub-N" class="sub-N"> per cue and a @keyframes block
              that keeps the cue visible exactly during [start, end).
              --duration is required and every cue must lie inside [0, T].
              Cues are centred (x = width / 2); --y is the distance of the
              baseline from the bottom edge (y = height - --y).

The root is <svg xmlns=... viewBox="0 0 W H"> with <title> when --title and
xml:lang when --lang are given. Text content escapes &, < and >.
Prints a JSON summary on stdout.
"""
import argparse
import json
import pathlib
from xml.sax.saxutils import escape

SVG_NS = "http://www.w3.org/2000/svg"
FONT_STROKE = ("#000", 6)


def num(v, places=4):
    text = f"{float(v):.{places}f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def attr(v):
    return escape(str(v), {'"': "&quot;"})


def read_lines(path):
    return pathlib.Path(path).read_text(encoding="utf-8").splitlines()


def paragraphs(lines):
    out, cur = [], []
    for line in lines:
        if line.strip():
            cur.append(line)
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def layout_horizontal(lines, a):
    parts, line_no = [], 0
    size = float(a.font_size)
    step = size * float(a.line_height)
    for p_no, para in enumerate(paragraphs(lines), 1):
        parts.append(
            f'  <g id="para-{p_no}" data-paragraph="{p_no}"'
            f' font-family="{attr(a.font_family)}" font-size="{num(size)}"'
            f' letter-spacing="{num(a.letter_spacing)}" fill="{attr(a.fill)}">')
        for line in para:
            y = float(a.y) + line_no * step
            line_no += 1
            parts.append(
                f'    <text id="line-{line_no}" x="{num(a.x)}" y="{num(y)}"'
                f' xml:space="preserve">{escape(line)}</text>')
        parts.append("  </g>")
    return parts, line_no


def layout_vertical(lines, a):
    parts, line_no = [], 0
    size = float(a.font_size)
    pitch = size * float(a.line_height)
    for p_no, para in enumerate(paragraphs(lines), 1):
        parts.append(
            f'  <g id="para-{p_no}" data-paragraph="{p_no}"'
            f' font-family="{attr(a.font_family)}" font-size="{num(size)}"'
            f' letter-spacing="{num(a.letter_spacing)}" fill="{attr(a.fill)}">')
        for line in para:
            col_x = float(a.width) - float(a.x) - line_no * pitch
            line_no += 1
            parts.append(
                f'    <text id="line-{line_no}" x="{num(col_x)}" y="{num(a.y)}"'
                f' writing-mode="vertical-rl" xml:space="preserve">{escape(line)}</text>')
        parts.append("  </g>")
    return parts, line_no


def cue_lines(lines):
    cues = []
    for raw in lines:
        if not raw.strip():
            continue
        fields = raw.split(None, 2)
        if len(fields) != 3:
            raise SystemExit(f"bad subtitle line (want '<start> <end> <text>'): {raw!r}")
        try:
            start, end = float(fields[0]), float(fields[1])
        except ValueError:
            raise SystemExit(f"bad subtitle times: {raw!r}")
        cues.append((start, end, fields[2]))
    return cues


def keyframe_stops(start, end, total):
    """Opacity stops: 1 exactly on [start, end), 0 elsewhere."""
    a = round(100.0 * start / total, 4)
    b = round(100.0 * end / total, 4)
    values = {0.0: 0.0, 100.0: 0.0}
    values[a] = 1.0
    values[b] = 0.0
    groups = []
    for pct in sorted(values):
        value = values[pct]
        if groups and groups[-1][1] == value:
            groups[-1][0].append(pct)
        else:
            groups.append([[pct], value])
    return groups


def layout_subtitles(lines, a):
    if a.duration is None:
        raise SystemExit("--mode subtitles requires --duration")
    total = float(a.duration)
    if total <= 0:
        raise SystemExit("--duration must be > 0")
    cues = cue_lines(lines)
    for start, end, text in cues:
        if not 0 <= start < end <= total + 1e-9:
            raise SystemExit(f"cue {start}-{end}s lies outside 0..{num(total)} or is empty")
    style_parts, body_parts = ["  <style>"], []
    for n, (start, end, text) in enumerate(cues, 1):
        groups = keyframe_stops(start, end, total)
        body = "".join(
            ",".join(f"{num(p)}%" for p in pcts)
            + "{opacity:" + num(value) + "}"
            for pcts, value in groups)
        style_parts.append(f"    /* sub-{n}: {num(start, 3)}s-{num(end, 3)}s */")
        style_parts.append(f"    @keyframes kf_sub_{n}{{{body}}}")
        style_parts.append(
            f"    .sub-{n}{{opacity:0;animation:kf_sub_{n} {num(total)}s steps(1,end) 1 both}}")
        body_parts.append(f'  <g id="sub-{n}" class="sub-{n}">')
        body_parts.append(
            f'    <text x="{num(float(a.width) / 2)}" y="{num(float(a.height) - float(a.y))}"'
            f' text-anchor="middle" paint-order="stroke" stroke="{FONT_STROKE[0]}"'
            f' stroke-width="{FONT_STROKE[1]}" font-family="{attr(a.font_family)}"'
            f' font-size="{num(a.font_size)}" fill="{attr(a.fill)}"'
            f' xml:space="preserve">{escape(text)}</text>')
        body_parts.append("  </g>")
    style_parts.append("  </style>")
    return style_parts + body_parts, len(cues), cues


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("lines")
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=("horizontal", "vertical", "subtitles"),
                    default="horizontal")
    ap.add_argument("--x", type=float, default=80)
    ap.add_argument("--y", type=float, default=120)
    ap.add_argument("--font-size", type=float, default=32)
    ap.add_argument("--line-height", type=float, default=1.5)
    ap.add_argument("--letter-spacing", type=float, default=0)
    ap.add_argument("--fill", default="#222")
    ap.add_argument("--font-family", default="serif")
    ap.add_argument("--width", type=float, default=1024)
    ap.add_argument("--height", type=float, default=576)
    ap.add_argument("--duration", type=float)
    ap.add_argument("--title")
    ap.add_argument("--lang")
    a = ap.parse_args()

    if a.font_size <= 0 or a.line_height <= 0:
        raise SystemExit("--font-size and --line-height must be > 0")
    lines = read_lines(a.lines)
    cues = None
    if a.mode == "subtitles":
        body, count, cues = layout_subtitles(lines, a)
    elif a.mode == "vertical":
        body, count = layout_vertical(lines, a)
    else:
        body, count = layout_horizontal(lines, a)

    head = [f'<svg xmlns="{SVG_NS}" viewBox="0 0 {num(a.width)} {num(a.height)}"'
            + (f' xml:lang="{attr(a.lang)}"' if a.lang else "")
            + ">"]
    if a.title:
        head.append(f"  <title>{escape(a.title)}</title>")
    out = "\n".join(head + body + ["</svg>"]) + "\n"
    path = pathlib.Path(a.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(out, encoding="utf-8")

    if a.mode == "subtitles":
        summary = {"mode": a.mode, "cues": count,
                   "chars": sum(len(text) for _, _, text in cues)}
    else:
        summary = {"mode": a.mode, "lines": count,
                   "paragraphs": len(paragraphs(lines)),
                   "chars": sum(len(line) for line in lines if line.strip())}
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
