"""Data-driven end-to-end check for the svg-codelanguage text and glyph scripts.

Usage:
  uv run --no-project python -I check_text_exact.py --work <dir>
      --latin-font <LiberationSans-Regular.ttf> --cjk-font <MaShanZheng-Regular.ttf>

Runs:
  text_layout.py  horizontal on assets/example-poem-en.txt
                  vertical   on assets/example-poem-zh.txt
                  subtitles  on assets/example-subtitles.txt (--duration 4)
  glyph_paths.py  form a on the English poem's first line (latin font)
                  form b on assets/example-poem-zh.txt (cjk font)

Then it re-reads the outputs with a separate stdlib parser (ElementTree) and
checks them against expected values computed from the input files:
  - <text> count equals the number of non-blank input lines
  - every textContent equals its input line byte for byte
  - every glyph data-text sequence equals the input's non-space characters
  - every subtitle keyframe percentage equals start/T*100 and end/T*100
    rounded to 4 decimals (opacity 1 at the start, 0 at the end)

Prints one PASS/FAIL line per check and a JSON summary; exits 1 on failure.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = pathlib.Path(__file__).resolve()
ROOT = HERE.parent.parent
ASSETS = ROOT / "assets"
SCRIPTS = ROOT / "scripts"


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def read_lines(path):
    return pathlib.Path(path).read_text(encoding="utf-8").splitlines()


def run(script, args, fonttools=False):
    cmd = ["uv", "run", "--no-project"]
    if fonttools:
        cmd += ["--with", "fonttools==4.69.1"]
    cmd += ["python", "-I", str(script)] + [str(arg) for arg in args]
    return subprocess.run(cmd, capture_output=True, text=True)


def texts_of(path):
    return [el.text or "" for el in ET.parse(path).getroot().iter()
            if local(el.tag) == "text"]


def glyph_texts(path):
    return [el.get("data-text") for el in ET.parse(path).getroot().iter()
            if local(el.tag) == "g" and el.get("data-text") is not None]


def css_of(path):
    return "\n".join((el.text or "") for el in ET.parse(path).getroot().iter()
                     if local(el.tag) == "style")


def keyframe_stop_values(css, name):
    match = re.search(r"@keyframes\s+" + re.escape(name) + r"\s*\{", css)
    if not match:
        return None
    depth, index = 1, match.end()
    while index < len(css) and depth:
        depth += {"{": 1, "}": -1}.get(css[index], 0)
        index += 1
    body = css[match.end():index - 1]
    stops = {}
    for selector, declaration in re.findall(r"([^{}]+)\{([^{}]*)\}", body):
        opacity = re.search(r"opacity\s*:\s*([0-9.]+)", declaration)
        if not opacity:
            continue
        for token in selector.split(","):
            token = token.strip()
            if token.endswith("%"):
                stops[float(token[:-1])] = float(opacity.group(1))
    return stops


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True)
    ap.add_argument("--latin-font", required=True)
    ap.add_argument("--cjk-font", required=True)
    a = ap.parse_args()

    work = pathlib.Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    en_path = ASSETS / "example-poem-en.txt"
    zh_path = ASSETS / "example-poem-zh.txt"
    sub_path = ASSETS / "example-subtitles.txt"
    en_lines = [line for line in read_lines(en_path) if line.strip()]
    zh_lines = [line for line in read_lines(zh_path) if line.strip()]
    cue_lines = [line for line in read_lines(sub_path) if line.strip()]

    horizontal = work / "horizontal.svg"
    vertical = work / "vertical.svg"
    subtitles = work / "subtitles.svg"
    glyph_a = work / "glyph-a.svg"
    glyph_b = work / "glyph-b.svg"
    duration = 4.0

    jobs = [
        ("horizontal", run(SCRIPTS / "text_layout.py",
                           [en_path, "--mode", "horizontal", "--out", horizontal])),
        ("vertical", run(SCRIPTS / "text_layout.py",
                         [zh_path, "--mode", "vertical", "--out", vertical])),
        ("subtitles", run(SCRIPTS / "text_layout.py",
                          [sub_path, "--mode", "subtitles", "--duration", "4",
                           "--out", subtitles])),
        ("glyph-a", run(SCRIPTS / "glyph_paths.py",
                        ["--font", a.latin_font, "--font-license", "OFL-1.1",
                         "--text", en_lines[0], "--out", glyph_a,
                         "--form", "a", "--size", "48", "--object", "poem"],
                        fonttools=True)),
        ("glyph-b", run(SCRIPTS / "glyph_paths.py",
                        ["--font", a.cjk_font, "--font-license", "OFL-1.1",
                         "--text-file", zh_path, "--out", glyph_b,
                         "--form", "b", "--size", "64", "--object", "verse"],
                        fonttools=True)),
    ]
    failed = {name: result for name, result in jobs if result.returncode != 0}
    for name, result in jobs:
        if result.returncode != 0:
            add(f"{name}-generated", False,
                (result.stderr or result.stdout).strip().splitlines()[-1] if
                (result.stderr or result.stdout).strip() else "generation failed")

    def source_failed(*names):
        return any(name in failed for name in names)

    if not source_failed("horizontal"):
        got = texts_of(horizontal)
        ok = len(got) == len(en_lines) and all(g == l for g, l in zip(got, en_lines))
        add("horizontal-text", ok,
            "" if ok else f"count {len(got)}/{len(en_lines)} or content differs")
    if not source_failed("vertical"):
        got = texts_of(vertical)
        ok = len(got) == len(zh_lines) and all(g == l for g, l in zip(got, zh_lines))
        add("vertical-text", ok,
            "" if ok else f"count {len(got)}/{len(zh_lines)} or content differs")
    if not source_failed("glyph-a"):
        expected = [ch for ch in en_lines[0] if not ch.isspace()]
        got = glyph_texts(glyph_a)
        ok = got == expected
        add("glyph-a-sequence", ok,
            "" if ok else f"got {len(got)} glyphs, expected {len(expected)}")
    if not source_failed("glyph-b"):
        expected = [ch for line in read_lines(zh_path) for ch in line if not ch.isspace()]
        got = glyph_texts(glyph_b)
        ok = got == expected
        add("glyph-b-sequence", ok,
            "" if ok else f"got {len(got)} glyphs, expected {len(expected)}")
    if not source_failed("subtitles"):
        css = css_of(subtitles)
        problems = []
        if len(cue_lines) != len(re.findall(r"@keyframes\s+kf_sub_\d+", css)):
            problems.append("keyframe count differs from cue count")
        for n, raw in enumerate(cue_lines, 1):
            fields = raw.split(None, 2)
            start, end = float(fields[0]), float(fields[1])
            expected_on = round(100.0 * start / duration, 4)
            expected_off = round(100.0 * end / duration, 4)
            stops = keyframe_stop_values(css, f"kf_sub_{n}")
            if stops is None:
                problems.append(f"kf_sub_{n} missing")
                continue
            on = sorted(p for p, v in stops.items() if v == 1.0)
            if on != [expected_on]:
                problems.append(f"kf_sub_{n} opacity 1 at {on}, expected [{expected_on}]")
            if stops.get(expected_off) != 0.0:
                problems.append(f"kf_sub_{n} opacity 0 at {expected_off}% missing")
        add("subtitle-keyframes", not problems, "; ".join(problems))

    passed = sum(1 for check in checks if check["ok"])
    for check in checks:
        print(("PASS " if check["ok"] else "FAIL ") + check["name"]
              + ("" if check["ok"] else f": {check['detail']}"))
    print(json.dumps({"passed": passed, "failed": len(checks) - passed,
                      "checks": checks}, ensure_ascii=False))
    sys.exit(0 if passed == len(checks) else 1)


if __name__ == "__main__":
    main()
