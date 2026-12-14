"""Assemble one multimodal SVG from CodeImage/CodeVideo, CodeLanguage and CodeAudio parts.

Usage:
  uv run --no-project python -I compose.py --visual scene.svg [--text subtitles.svg ...] [--audio audio.svg]
      --out composed.svg [--audio-mode cdata|native] [--no-player] [--keep-durations] [--title "..."]

Layer order in the output:
  1. audio (native mode: the <g id="audio-..."> wrapper is the first <g> of the document;
     cdata mode: <metadata id="av-export-audio"><![CDATA[<svg ...>wrapper</svg>]]></metadata>)
  2. the visual document's children (defs, style, groups) unchanged
  3. each text document's <style> merged into one extra <style>, then its groups on top
  4. the player <script> (../svg-codeaudio/assets/codeaudio-player.js), unless --no-player
Sync contract: with an audio part, every CSS animation duration (animation shorthand and
animation-duration) and every SMIL dur becomes the audio duration samples/rate, so one
timeline drives picture, subtitles and sound. Key percentages are kept, so motion authored
for another duration stretches; author motion with that duration instead (keyframes_from_track.py
--duration). The script prints each change. --keep-durations skips the rewrite and fails
when durations differ from the audio duration.
Parts must not contain DOCTYPE/ENTITY declarations. Ids must be unique across parts.
"""
import argparse
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction

HERE = pathlib.Path(__file__).resolve().parent
PLAYER = HERE.parent.parent / "svg-codeaudio" / "assets" / "codeaudio-player.js"
ROOT_OPEN = re.compile(r"<svg\b[^>]*>", re.S)
TIME = r"(\d+(?:\.\d+)?|\.\d+)(m?s)"


def read(path):
    text = pathlib.Path(path).read_text(encoding="utf-8")
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):
        raise SystemExit(f"{path}: DOCTYPE/ENTITY declarations are not allowed")
    text = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", text)
    ET.fromstring(text)  # must be well-formed
    return text


def split_root(text):
    m = ROOT_OPEN.search(text)
    end = text.rfind("</svg>")
    if not m or end < 0:
        raise SystemExit("no <svg> root")
    return text[:m.end()], text[m.end():end], text[end:]


def audio_wrapper(text):
    m = re.search(r'<g id="audio-[^"]*"[^>]*>\s*<metadata>.*?</metadata>\s*</g>', text, re.S)
    if not m:
        raise SystemExit("audio part has no <g id=\"audio-...\"><metadata><audio ...> wrapper")
    wrapper = m.group(0)
    a = re.search(r'<audio xmlns="urn:audio-mdct"[^>]*>', wrapper).group(0)
    rate = int(re.search(r'\brate="(\d+)"', a).group(1))
    samples = int(re.search(r'\bsamples="(\d+)"', a).group(1))
    return wrapper, Fraction(samples, rate)


def fmt_seconds(value):
    return (f"{float(value):.6f}".rstrip("0").rstrip(".") or "0") + "s"


def rewrite_durations(css_or_xml, target, changes, where):
    """Set every CSS animation duration and SMIL dur to target seconds."""
    new = fmt_seconds(target)

    def shorthand(m):
        items = []
        for item in m.group(2).split(","):
            t = re.search(r"(?<![\w.(-])" + TIME + r"(?![\w%(])", item)
            if t:
                old = t.group(0)
                if float(t.group(1)) / (1000 if t.group(2) == "ms" else 1) != float(target):
                    changes.append(f"{where}: animation {old} -> {new}")
                item = item[:t.start()] + new + item[t.end():]
            items.append(item)
        return m.group(1) + ",".join(items)

    out = re.sub(r"(animation\s*:\s*)([^;}]+)", shorthand, css_or_xml)

    def longhand(m):
        values = []
        for value in m.group(2).split(","):  # one duration per animation name
            t = re.search(TIME, value)
            if t:
                if float(t.group(1)) / (1000 if t.group(2) == "ms" else 1) != float(target):
                    changes.append(f"{where}: animation-duration {t.group(0)} -> {new}")
                value = value[:t.start()] + new + value[t.end():]
            values.append(value)
        return m.group(1) + ",".join(values)

    out = re.sub(r"(animation-duration\s*:\s*)([^;}]+)", longhand, out)

    def smil(m):
        if float(m.group(2)) / (1000 if m.group(3) == "ms" else 1) != float(target):
            changes.append(f"{where}: SMIL dur {m.group(0)} -> {new}")
        return f'{m.group(1)}"{new}"'

    return re.sub(r'(<(?:animate|animateTransform|animateMotion|set)\b[^>]*?\bdur=)"' + TIME + '"', smil, out)


def text_part(text):
    _, body, _ = split_root(text)
    styles = re.findall(r"<style\b[^>]*>(.*?)</style>", body, re.S)
    body = re.sub(r"<style\b[^>]*>.*?</style>", "", body, flags=re.S)
    body = re.sub(r"<title\b[^>]*>.*?</title>|<desc\b[^>]*>.*?</desc>", "", body, flags=re.S)
    css = "\n".join(s.replace("<![CDATA[", "").replace("]]>", "") for s in styles)
    return body.strip(), css.strip()


def compose(a):
    visual = read(a.visual)
    head, body, tail = split_root(visual)
    if a.title and "<title" not in body:
        body = f"<title>{a.title}</title>" + body
    extra_css, overlays = [], []
    for t in a.text or []:
        b, css = text_part(read(t))
        overlays.append(b)
        if css:
            extra_css.append(css)
    if extra_css:
        overlays.insert(0, "<style>\n" + "\n".join(extra_css) + "\n</style>")
    out_body = body + "\n" + "\n".join(overlays)
    changes, duration = [], None
    prefix = ""
    if a.audio:
        wrapper, duration = audio_wrapper(read(a.audio))
        if a.keep_durations:
            probe = []
            rewrite_durations(out_body, duration, probe, "check")
            if probe:
                raise SystemExit("durations differ from the audio duration:\n" + "\n".join(probe))
        else:
            out_body = rewrite_durations(out_body, duration, changes, "composed")
        if a.audio_mode == "native":
            prefix = "\n" + wrapper
        else:
            inner = f'<svg xmlns="http://www.w3.org/2000/svg">{wrapper}</svg>'
            if "]]>" in inner:
                raise SystemExit("audio part contains ']]>'")
            prefix = f'\n<metadata id="av-export-audio"><![CDATA[{inner}]]></metadata>'
    script = ""
    if a.audio and not a.no_player:
        js = PLAYER.read_text(encoding="utf-8")
        if "]]>" in js:
            raise SystemExit("player script contains ']]>'")
        script = f"\n<script><![CDATA[\n{js}\n]]></script>\n"
    result = head + prefix + out_body + script + tail
    root = ET.fromstring(result)
    ids = [el.get("id") for el in root.iter() if el.get("id")]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise SystemExit(f"duplicate ids across parts: {dup}")
    if a.audio and a.audio_mode == "native":
        first_g = next(el for el in root.iter("{http://www.w3.org/2000/svg}g"))
        if not (first_g.get("id") or "").startswith("audio-"):
            raise SystemExit("native audio wrapper is not the first <g>")
    pathlib.Path(a.out).write_text(result, encoding="utf-8")
    return {"out": a.out, "chars": len(result), "audio_seconds": float(duration) if duration else None,
            "audio_mode": a.audio_mode if a.audio else None, "player": bool(script),
            "text_parts": len(a.text or []), "duration_changes": changes}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--visual", required=True)
    ap.add_argument("--text", action="append")
    ap.add_argument("--audio")
    ap.add_argument("--audio-mode", choices=["cdata", "native"], default="cdata")
    ap.add_argument("--no-player", action="store_true")
    ap.add_argument("--keep-durations", action="store_true")
    ap.add_argument("--title")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print(json.dumps(compose(a), indent=1))


if __name__ == "__main__":
    sys.exit(main())
