"""Checks for scripts/compose.py: both audio embeddings, the duration rule and the player.

Usage: uv run --no-project python -I compose_check.py [--work DIR]
Fixtures are written here (original subject: a weather vane with a sun and one subtitle):
  visual  .vane  animation: kf_vane 3s linear 1s both, kf_glow 2500ms steps(1,end) both
          .sun   animation-duration: 4s, 750ms
          <animate dur="1500ms">
  text    .sub-1 animation: kf_sub_1 6s steps(1,end) both
  audio   a hand-written CodeAudio track: rate 16000, samples 8000, hop 512 (codeaudio_validate.py accepts it)
Expected values come from the compose.py usage text and references/composition.md, not from compose.py:
  - audio duration = samples / rate = 8000 / 16000 = 0.5 s; every animation duration (each item of the
    animation shorthand, each value of animation-duration, each SMIL dur) becomes 0.5 s; a second time
    value in a shorthand item is the delay (CSS Animations) and stays 1s
  - cdata mode: the first child of the root is <metadata id="av-export-audio"> whose CDATA is
    <svg xmlns="http://www.w3.org/2000/svg"> + the audio wrapper + </svg>; no native urn:audio-mdct element
  - native mode: the first <g> of the document is the audio wrapper; exactly one urn:audio-mdct element
  - player: one <script>, the last child of the root, whose text is svg-codeaudio/assets/codeaudio-player.js;
    none with --no-player or without audio
  - --keep-durations fails when any duration differs from the audio duration (also a later value of an
    animation-duration list) and passes when all match
Prints one JSON line per check and a summary; exit 1 when a check fails.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = pathlib.Path(__file__).resolve().parent
SKILL = HERE.parent
S = SKILL.parent
COMPOSE = SKILL / "scripts" / "compose.py"
VALIDATE = S / "svg-codeaudio" / "scripts" / "codeaudio_validate.py"
PLAYER = S / "svg-codeaudio" / "assets" / "codeaudio-player.js"
SVG = "{http://www.w3.org/2000/svg}"
AUDIO = "{urn:audio-mdct}audio"
PY = ["uv", "run", "--no-project", "python", "-I"]
PYN = ["uv", "run", "--no-project", "--with", "numpy==2.3.5", "python", "-I"]

EDGES = [0, 10, 19, 32, 51, 77, 115, 160, 224, 301, 397, 512]  # spec item 9, hop 512 at 16 kHz
BANDS = "".join(f'<band lo="{EDGES[b]}" hi="{EDGES[b + 1]}" knots="0s:-100 0.512s:-100"/>' for b in range(11))
WRAPPER = ('<g id="audio-sound" data-language="und"><metadata><audio xmlns="urn:audio-mdct" '
           'profile="mdct-r16000-h512-q9-legacybg" rate="16000" samples="8000" duration="0.5s" noiseGain="0.5" '
           'peak="0.99"><g id="mdct-main"><g at="0s" gainDb="-20"><cosine at="0s" gainOffsetDb="0" bins="14:9"/>'
           f'</g></g><g id="stochastic-background">{BANDS}</g></audio></metadata></g>')
AUDIO_PART = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 80">{WRAPPER}</svg>\n'
AUDIO_SECONDS = 0.5

VISUAL = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">
<style>
@keyframes kf_vane{0%{transform:rotate(0deg)}100%{transform:rotate(90deg)}}
@keyframes kf_glow{0%{opacity:0}100%{opacity:1}}
.vane{animation: kf_vane DUR_A linear 1s both, kf_glow DUR_B steps(1,end) both}
.sun{animation-name: kf_glow, kf_glow; animation-duration: DUR_C, DUR_D; animation-timing-function: linear}
</style>
<g id="g-vane" data-role="object" data-object-id="vane"><g class="vane"><rect x="90" y="40" width="20" height="4"/></g></g>
<g id="g-sun" data-role="object" data-object-id="sun" class="sun"><circle cx="20" cy="20" r="10">
<animate attributeName="r" values="10;12;10" dur="DUR_E" fill="freeze"/></circle></g>
</svg>
"""
TEXT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">
<style>@keyframes kf_sub_1{0%{opacity:1}50%,100%{opacity:0}}
.sub-1{animation: kf_sub_1 DUR_F steps(1,end) both}</style>
<g id="sub-1" class="sub-1"><text x="100" y="90" font-size="8" font-family="sans-serif">The vane turns</text></g>
</svg>
"""
AUTHORED = dict(DUR_A="3s", DUR_B="2500ms", DUR_C="4s", DUR_D="750ms", DUR_E="1500ms", DUR_F="6s")
AT_AUDIO = {k: "0.5s" for k in AUTHORED}
TIME = re.compile(r"^(\d+(?:\.\d+)?|\.\d+)(m?s)$")
RESULTS = []


def check(name, ok, **detail):
    RESULTS.append(bool(ok))
    print(json.dumps({"check": name, "pass": bool(ok), **detail}))


def fill(template, values):
    for k, v in values.items():
        template = template.replace(k, v)
    return template


def seconds(token):
    m = TIME.match(token)
    return float(m.group(1)) / (1000 if m.group(2) == "ms" else 1) if m else None


def timings(root):
    """Durations and delays read independently of compose.py: CSS from every <style>, SMIL dur attributes."""
    css = "\n".join("".join(s.itertext()) for s in root.iter(SVG + "style"))
    css = re.sub(r"@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    durations, delays = [], []
    for prop, value in re.findall(r"([\w-]+)\s*:\s*([^;{}]+)", css):
        if prop == "animation":
            for item in re.split(r",(?![^()]*\))", value):
                times = [seconds(t) for t in re.findall(r"steps\([^)]*\)|\S+", item) if seconds(t) is not None]
                durations.append(times[0] if times else None)
                delays.extend(times[1:2])
        elif prop == "animation-duration":
            durations.extend(seconds(v.strip()) for v in value.split(","))
    durations.extend(seconds(e.get("dur")) for e in root.iter() if e.tag in
                     (SVG + "animate", SVG + "animateTransform", SVG + "animateMotion", SVG + "set"))
    return durations, delays


def compose(work, name, *args):
    out = work / f"{name}.svg"
    r = subprocess.run(PY + [str(COMPOSE), *map(str, args), "--out", str(out)], capture_output=True, text=True)
    return r, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work")
    a = ap.parse_args()
    work = pathlib.Path(a.work or tempfile.mkdtemp(prefix="compose-check-"))
    work.mkdir(parents=True, exist_ok=True)
    (work / "visual.svg").write_text(fill(VISUAL, AUTHORED), encoding="utf-8")
    (work / "visual-at-audio.svg").write_text(fill(VISUAL, AT_AUDIO), encoding="utf-8")
    (work / "visual-second-off.svg").write_text(fill(VISUAL, {**AT_AUDIO, "DUR_D": "750ms"}), encoding="utf-8")
    (work / "text.svg").write_text(fill(TEXT, AUTHORED), encoding="utf-8")
    (work / "audio.svg").write_text(AUDIO_PART, encoding="utf-8")
    player = PLAYER.read_text(encoding="utf-8")

    v = subprocess.run(PYN + [str(VALIDATE), str(work / "audio.svg")], capture_output=True, text=True)
    check("fixture: audio part is valid CodeAudio", v.returncode == 0, out=v.stdout.strip()[:120])

    # --- cdata mode (default)
    r, out = compose(work, "cdata", "--visual", work / "visual.svg", "--text", work / "text.svg", "--audio", work / "audio.svg")
    check("cdata: compose exits 0", r.returncode == 0, stderr=r.stderr[-300:])
    raw = out.read_text(encoding="utf-8")
    root = ET.fromstring(raw)
    metas = [e for e in root.iter(SVG + "metadata") if e.get("id") == "av-export-audio"]
    check("cdata: one <metadata id=av-export-audio>", len(metas) == 1, count=len(metas))
    check("cdata: it is the first child of the root", len(root) and root[0] is (metas or [None])[0],
          first=root[0].tag if len(root) else None)
    check("cdata: payload is written as CDATA", '<metadata id="av-export-audio"><![CDATA[<svg' in raw)
    inner = metas[0].text if metas else ""
    check("cdata: payload = <svg xmlns=...> + audio wrapper + </svg>",
          inner == f'<svg xmlns="http://www.w3.org/2000/svg">{WRAPPER}</svg>', chars=len(inner or ""))
    check("cdata: no native urn:audio-mdct element", not list(root.iter(AUDIO)))
    v = subprocess.run(PYN + [str(VALIDATE), str(out)], capture_output=True, text=True)
    check("cdata: codeaudio_validate accepts the composed file with 8000 samples",
          v.returncode == 0 and json.loads(v.stdout).get("samples") == 8000, out=v.stdout.strip()[:120])
    durations, delays = timings(root)
    check("cdata: every animation duration = 0.5 s", len(durations) == 6 and all(d == AUDIO_SECONDS for d in durations),
          durations=durations)
    check("cdata: shorthand delay kept at 1s", delays == [1.0], delays=delays)
    ids = [e.get("id") for e in root.iter() if e.get("id") in ("g-vane", "g-sun", "sub-1")]
    check("cdata: text group sits on top of the visual", ids == ["g-vane", "g-sun", "sub-1"], order=ids)
    scripts = list(root.iter(SVG + "script"))
    check("player: one <script>", len(scripts) == 1, count=len(scripts))
    check("player: it is the last child of the root", len(root) and root[-1] is (scripts or [None])[0],
          last=root[-1].tag if len(root) else None)
    check("player: script text = codeaudio-player.js", scripts and (scripts[0].text or "").strip() == player.strip())

    # --- native mode
    r, out = compose(work, "native", "--visual", work / "visual.svg", "--audio", work / "audio.svg", "--audio-mode", "native")
    check("native: compose exits 0", r.returncode == 0, stderr=r.stderr[-300:])
    root = ET.fromstring(out.read_text(encoding="utf-8"))
    first_g = next(root.iter(SVG + "g"), None)
    check("native: first <g> is the audio wrapper", first_g is not None and first_g.get("id") == "audio-sound",
          first=first_g.get("id") if first_g is not None else None)
    tracks = list(root.iter(AUDIO))
    check("native: exactly one urn:audio-mdct element, inside the first <g>",
          len(tracks) == 1 and tracks[0] in list(first_g.iter(AUDIO)), count=len(tracks))
    check("native: no av-export-audio metadata", not [e for e in root.iter(SVG + "metadata") if e.get("id") == "av-export-audio"])
    v = subprocess.run(PYN + [str(VALIDATE), str(out)], capture_output=True, text=True)
    check("native: codeaudio_validate accepts the composed file with 8000 samples",
          v.returncode == 0 and json.loads(v.stdout).get("samples") == 8000, out=v.stdout.strip()[:120])
    durations, _ = timings(root)
    check("native: every animation duration = 0.5 s", len(durations) == 5 and all(d == AUDIO_SECONDS for d in durations),
          durations=durations)
    check("native: player attached", len(list(root.iter(SVG + "script"))) == 1)

    # --- player options and no audio
    r, out = compose(work, "no-player", "--visual", work / "visual.svg", "--audio", work / "audio.svg", "--no-player")
    root = ET.fromstring(out.read_text(encoding="utf-8"))
    check("--no-player: no <script>", r.returncode == 0 and not list(root.iter(SVG + "script")))
    r, out = compose(work, "no-audio", "--visual", work / "visual.svg")
    root = ET.fromstring(out.read_text(encoding="utf-8"))
    durations, _ = timings(root)
    check("no audio: no <script>, durations unchanged",
          r.returncode == 0 and not list(root.iter(SVG + "script")) and durations == [3.0, 2.5, 4.0, 0.75, 1.5],
          durations=durations)

    # --- --keep-durations
    r, _ = compose(work, "keep-bad", "--visual", work / "visual.svg", "--audio", work / "audio.svg", "--keep-durations")
    check("--keep-durations: mismatch fails", r.returncode != 0 and "durations differ" in r.stderr, stderr=r.stderr[-200:])
    r, _ = compose(work, "keep-bad-list", "--visual", work / "visual-second-off.svg", "--audio", work / "audio.svg",
                   "--keep-durations")
    check("--keep-durations: mismatch in a later animation-duration value fails",
          r.returncode != 0 and "750ms" in r.stderr, stderr=r.stderr[-200:])
    r, out = compose(work, "keep-ok", "--visual", work / "visual-at-audio.svg", "--audio", work / "audio.svg", "--keep-durations")
    check("--keep-durations: matching durations pass", r.returncode == 0, stderr=r.stderr[-200:])

    print(json.dumps({"passed": sum(RESULTS), "failed": len(RESULTS) - sum(RESULTS), "work": str(work)}))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
