"""Grammar mutation cases for the CodeAudio validator (claim: validator accepts exactly
what a reference decoder accepts).

Usage: uv run --no-project python -I mutations.py <out_dir>
Writes <out_dir>/<case>.svg for every case and <out_dir>/cases.json with
{case, rule, spec_verdict}. spec_verdict is the verdict that the written spec
(references/codeaudio-spec.md) gives; "unspecified" marks cases where the spec
is silent. The reference verdict comes from running a decoder on the files;
expected_verdicts.json in this directory records the reference decoder's
verdicts (source given there).
"""
import copy
import json
import pathlib
import sys


def base_16k():
    # 16 kHz, hop 512, 8000 samples -> frameCount = ceil(8000/512) + 1 = 17 (frames 0..16).
    return {
        "rate": "16000", "samples": "8000", "duration": "0.5s", "profile": "mdct-r16000-h512-q9-legacybg",
        "noiseGain": "0.5", "peak": "0.99", "hop": 512, "frame_count": 17, "extra_audio": "",
        "segments": [
            {"at": "0s", "gainDb": "-30", "rows": [
                {"at": "0s", "off": "0", "bins": "3:9,-4,0,2 20:5 32:1,1"},
                {"at": "0.032s", "off": "-3", "bins": "120:2,0,0,-7,1,1,1,1"},
                {"at": "0.48s", "off": "4", "bins": "256:3"}]},
            {"at": "0.512s", "gainDb": "-36", "rows": [
                {"at": "0.512s", "off": "2", "bins": "500:-9,9"}]}],
        "bands": None,
    }


def edges(rate, hop):
    import math
    hz = [0, 150, 300, 500, 800, 1200, 1800, 2500, 3500, 4700, 6200, rate // 2]
    return [max(0, min(hop, math.ceil(h * 2 * hop / rate - 0.5))) for h in hz]


def default_bands(d):
    rate, hop, fc = int(d["rate"]), d["hop"], d["frame_count"]
    e = edges(rate, hop)
    from fractions import Fraction
    def t(f):
        v = Fraction(f * hop, rate)
        s = f"{float(v):.7f}".rstrip("0").rstrip(".")
        return s + "s"
    out = []
    for b in range(11):
        mid = fc // 2
        knots = f"{t(0)}:-100 {t(mid)}:{-60 - 3 * b} {t(fc - 1)}:-110"
        out.append({"lo": str(e[b]), "hi": str(e[b + 1]), "knots": knots})
    return out


def render(d):
    bands = d["bands"] if d["bands"] is not None else default_bands(d)
    nl = "\n  " if d.get("pretty") else ""
    segs = "".join(
        f'{nl}<g at="{s["at"]}" gainDb="{s["gainDb"]}">' + "".join(
            f'{nl}<cosine at="{r["at"]}" gainOffsetDb="{r["off"]}" bins="{r["bins"]}"{r.get("extra", "")}/>'
            f'{r.get("extra_xml", "")}' for r in s["rows"]) + f"{nl}</g>" for s in d["segments"])
    band_xml = "".join(f'{nl}<band lo="{b["lo"]}" hi="{b["hi"]}" knots="{b["knots"]}"/>' for b in bands)
    layers = d.get("layers") or ["main", "bg"]
    xml = {"main": f'<g id="mdct-main">{segs}</g>', "bg": f'<g id="stochastic-background">{band_xml}</g>'}
    attrs = (f'profile="{d["profile"]}" rate="{d["rate"]}" samples="{d["samples"]}" duration="{d["duration"]}"'
             + (f' noiseGain="{d["noiseGain"]}"' if d["noiseGain"] is not None else "")
             + f' peak="{d["peak"]}"{d["extra_audio"]}')
    audio = f'<audio xmlns="urn:audio-mdct" {attrs}>{"".join(xml[x] for x in layers)}</audio>'
    body = f'<g id="audio-sound" data-language="und"><metadata>{audio}</metadata></g>'
    root = d.get("root", "svg")
    prefix = d.get("prefix", "")
    tail = d.get("tail", "")
    if root == "svg":
        return f'{prefix}<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 80">{body}{tail}</svg>'
    return f'{prefix}<{root} xmlns="http://www.w3.org/1999/xhtml">{body}</{root}>'


CASES = []


def case(name, rule, verdict):
    def deco(fn):
        CASES.append((name, rule, verdict, fn))
        return fn
    return deco


def row(d, s, r):
    return d["segments"][s]["rows"][r]


@case("ok-base", "-", "accept")
def _(d): pass

@case("ok-run-ends-at-edge", 7, "accept")
def _(d): row(d, 0, 1)["bins"] = "120:2,0,0,-7,1,1,1,1"  # 120+8 = 128 = N/4

@case("run-crosses-n4", 7, "reject")
def _(d): row(d, 0, 1)["bins"] = "120:2,0,0,-7,1,1,1,1,1"

@case("run-crosses-n16", 7, "reject")
def _(d): row(d, 0, 0)["bins"] = "30:1,1,1"  # N/16 = 32

@case("run-crosses-n2", 7, "reject")
def _(d): row(d, 0, 2)["bins"] = "250:3,3,3,3,3,3,3"  # N/2 = 256

@case("run-17-values", 7, "reject")
def _(d): row(d, 0, 2)["bins"] = "300:" + ",".join(["1"] * 17)

@case("ok-run-16-values", 7, "accept")
def _(d): row(d, 0, 2)["bins"] = "300:" + ",".join(["1"] * 16)

@case("run-past-n", 7, "reject")
def _(d): row(d, 1, 0)["bins"] = "510:1,1,1"

@case("value-minus-zero", 2, "reject")
def _(d): row(d, 0, 0)["bins"] = "3:9,-0,1"

@case("value-10", 7, "reject")
def _(d): row(d, 0, 0)["bins"] = "3:10"

@case("value-plus-sign", 7, "reject")
def _(d): row(d, 0, 0)["bins"] = "3:+3"

@case("value-leading-zero", 2, "reject")
def _(d): row(d, 0, 0)["bins"] = "3:03"

@case("start-leading-zero", 2, "reject")
def _(d): row(d, 0, 0)["bins"] = "03:3"

@case("bins-empty", 7, "reject")
def _(d): row(d, 0, 0)["bins"] = ""

@case("runs-overlap", 7, "reject")
def _(d): row(d, 0, 0)["bins"] = "3:9,-4,0,2 5:5"

@case("ok-run-starts-at-previous-end", 7, "accept")
def _(d): row(d, 0, 0)["bins"] = "3:9,-4 5:5"

@case("bins-double-space", 7, "unspecified")
def _(d): row(d, 0, 0)["bins"] = "3:9,-4  20:5"

@case("gaindb-minus-zero", 2, "reject")
def _(d): d["segments"][0]["gainDb"] = "-0"

@case("gaindb-leading-zero", 2, "reject")
def _(d): d["segments"][0]["gainDb"] = "-030"

@case("gaindb-61", 5, "reject")
def _(d): d["segments"][0]["gainDb"] = "61"

@case("gain-sum-below-200", 6, "reject")
def _(d): d["segments"][0]["gainDb"] = "-190"; row(d, 0, 0)["off"] = "-20"

@case("ok-gain-sum-at-limits", 6, "accept")
def _(d): d["segments"][0]["gainDb"] = "-200"; row(d, 0, 0)["off"] = "260"; row(d, 0, 1)["off"] = "0"; row(d, 0, 2)["off"] = "0"

@case("offset-261", 6, "reject")
def _(d): d["segments"][0]["gainDb"] = "-200"; row(d, 0, 0)["off"] = "261"

@case("at-off-grid", 4, "reject")
def _(d): row(d, 0, 1)["at"] = "0.033s"

@case("at-8-decimals", 4, "reject")
def _(d): row(d, 0, 1)["at"] = "0.03200000s"

@case("ok-at-trailing-zeros", 4, "accept")
def _(d): row(d, 0, 1)["at"] = "0.0320000s"

@case("at-no-unit", 4, "reject")
def _(d): row(d, 0, 1)["at"] = "0.032"

@case("row-outside-segment", 6, "reject")
def _(d): d["segments"][0]["rows"].append({"at": "0.512s", "off": "0", "bins": "40:1"}); d["segments"][1]["rows"][0]["at"] = "0.512s"

@case("rows-not-increasing", 6, "reject")
def _(d): row(d, 0, 2)["at"] = "0.032s"

@case("segment-start-not-16", 5, "reject")
def _(d): d["segments"][1]["at"] = "0.256s"; d["segments"][1]["rows"][0]["at"] = "0.256s"

@case("segments-not-increasing", 5, "reject")
def _(d): d["segments"].append(copy.deepcopy(d["segments"][0]))

@case("frame-past-end", 4, "reject")
def _(d): d["segments"][1]["rows"].append({"at": "0.544s", "off": "0", "bins": "40:1"})  # frame 17

@case("ok-no-segments", 5, "unspecified")
def _(d): d["segments"] = []

@case("knots-short-of-end", 10, "reject")
def _(d):
    b = default_bands(d)
    b[3]["knots"] = b[3]["knots"].replace("0.512s:-110", "0.48s:-110")
    d["bands"] = b

@case("knots-not-from-zero", 10, "reject")
def _(d):
    b = default_bands(d)
    b[0]["knots"] = b[0]["knots"].replace("0s:-100", "0.032s:-100")
    d["bands"] = b

@case("knots-not-increasing", 10, "reject")
def _(d):
    b = default_bands(d)
    b[1]["knots"] = "0s:-100 0.256s:-60 0.256s:-70 0.512s:-110"
    d["bands"] = b

@case("knot-db-11", 10, "reject")
def _(d):
    b = default_bands(d)
    b[2]["knots"] = "0s:-100 0.256s:11 0.512s:-110"
    d["bands"] = b

@case("knot-db-minus-121", 10, "reject")
def _(d):
    b = default_bands(d)
    b[2]["knots"] = "0s:-121 0.256s:-60 0.512s:-110"
    d["bands"] = b

@case("ok-knot-db-limits", 10, "accept")
def _(d):
    b = default_bands(d)
    b[2]["knots"] = "0s:-120 0.256s:10 0.512s:-110"
    d["bands"] = b

@case("knot-off-grid", 10, "reject")
def _(d):
    b = default_bands(d)
    b[4]["knots"] = "0s:-100 0.25s:-60 0.512s:-110"
    d["bands"] = b

@case("band-wrong-lo", 9, "reject")
def _(d):
    b = default_bands(d)
    b[5]["lo"] = str(int(b[5]["lo"]) + 1)
    d["bands"] = b

@case("bands-10", 9, "reject")
def _(d): d["bands"] = default_bands(d)[:10]

@case("bands-12", 9, "reject")
def _(d): d["bands"] = default_bands(d) + default_bands(d)[:1]

@case("rate-profile-mismatch", 2, "reject")
def _(d): d["rate"] = "24000"; d["samples"] = "12000"

@case("profile-hop-500", 2, "reject")
def _(d): d["profile"] = "mdct-r16000-h500-q9-legacybg"

@case("profile-q8", 2, "reject")
def _(d): d["profile"] = "mdct-r16000-h512-q8-legacybg"

@case("rate-22050", 2, "reject")
def _(d): d["rate"] = "22050"; d["profile"] = "mdct-r22050-h512-q9-legacybg"

@case("r24k-h512-inexact", 4, "reject")
def _(d):
    # 24 kHz, hop 512: frame 16 is 16*512/24000 = 0.341333... s, which has no 7-decimal form.
    d.update(rate="24000", profile="mdct-r24000-h512-q9-legacybg", samples="8000", duration="0.3333333s",
             frame_count=17)
    d["segments"] = [{"at": "0s", "gainDb": "-30", "rows": [{"at": "0s", "off": "0", "bins": "3:9"}]},
                     {"at": "0.3413333s", "gainDb": "-30", "rows": [{"at": "0.3413333s", "off": "0", "bins": "3:9"}]}]
    d["bands"] = [{"lo": str(lo), "hi": str(hi), "knots": "0s:-100 0.3413333s:-100"}
                  for lo, hi in zip(edges(24000, 512), edges(24000, 512)[1:])]

@case("ok-r24k-h384", 4, "accept")
def _(d):
    # 24 kHz, hop 384 (16 ms): 12000 samples -> frameCount 33.
    d.update(rate="24000", profile="mdct-r24000-h384-q9-legacybg", samples="12000", duration="0.5s",
             hop=384, frame_count=33)
    d["segments"] = [{"at": "0s", "gainDb": "-30", "rows": [{"at": "0.016s", "off": "0", "bins": "3:9,1 96:4"}]},
                     {"at": "0.256s", "gainDb": "-30", "rows": [{"at": "0.272s", "off": "-2", "bins": "200:5"}]},
                     {"at": "0.512s", "gainDb": "-30", "rows": [{"at": "0.512s", "off": "1", "bins": "380:5,5,5,5"}]}]
    d["bands"] = None

@case("r24k-h128", 4, "reject")
def _(d):
    d.update(rate="24000", profile="mdct-r24000-h128-q9-legacybg", samples="1024", duration="0.0426667s",
             hop=128, frame_count=9)
    d["segments"] = [{"at": "0s", "gainDb": "-30", "rows": [{"at": "0s", "off": "0", "bins": "3:9"}]}]
    d["bands"] = [{"lo": str(lo), "hi": str(hi), "knots": "0s:-100 0.0426667s:-100"}
                  for lo, hi in zip(edges(24000, 128), edges(24000, 128)[1:])]

@case("duration-mismatch", 2, "reject")
def _(d): d["duration"] = "0.6s"

@case("ok-duration-within-tolerance", 2, "accept")
def _(d): d["duration"] = "0.50000001s"

@case("duration-no-unit", 2, "reject")
def _(d): d["duration"] = "0.5"

@case("samples-zero", 2, "reject")
def _(d): d["samples"] = "0"; d["duration"] = "0s"

@case("samples-too-many", 2, "reject")
def _(d): d["samples"] = "1440001"; d["duration"] = "90.0000625s"

@case("samples-plus", 2, "reject")
def _(d): d["samples"] = "+8000"

@case("samples-leading-zero", 2, "reject")
def _(d): d["samples"] = "08000"

@case("noisegain-2.5", 2, "reject")
def _(d): d["noiseGain"] = "2.5"

@case("noisegain-missing", 2, "reject")
def _(d): d["noiseGain"] = None

@case("ok-noisegain-0", 2, "accept")
def _(d): d["noiseGain"] = "0"

@case("peak-0.5", 2, "reject")
def _(d): d["peak"] = "0.5"

@case("ok-peak-0", 2, "accept")
def _(d): d["peak"] = "0"

@case("peak-0.990", 2, "unspecified")
def _(d): d["peak"] = "0.990"

@case("doctype", 1, "reject")
def _(d): d["prefix"] = "<!DOCTYPE svg>"

@case("two-audio", 1, "reject")
def _(d): d["tail"] = '<metadata><audio xmlns="urn:audio-mdct"/></metadata>'

@case("root-not-svg", 1, "reject")
def _(d): d["root"] = "html"

@case("too-long", 1, "reject")
def _(d): d["tail"] = "<!--" + "x" * 2000000 + "-->"

@case("layers-swapped", 3, "reject")
def _(d): d["layers"] = ["bg", "main"]

@case("layer-missing", 3, "reject")
def _(d): d["layers"] = ["main"]

@case("extra-attribute-on-cosine", 6, "unspecified")
def _(d): row(d, 0, 0)["extra"] = ' data-note="x"'

@case("extra-attribute-on-audio", 2, "unspecified")
def _(d): d["extra_audio"] = ' data-note="x"'

@case("offset-minus-zero", 6, "unspecified")
def _(d): row(d, 0, 0)["off"] = "-0"

@case("knot-db-minus-zero", 10, "unspecified")
def _(d):
    b = default_bands(d)
    b[2]["knots"] = "0s:-100 0.256s:-0 0.512s:-110"
    d["bands"] = b

@case("samples-minus-zero", 2, "reject")
def _(d): d["samples"] = "-0"; d["duration"] = "0s"

@case("run-start-minus-zero", 7, "reject")
def _(d): row(d, 0, 0)["bins"] = "-0:3"

@case("pretty-printed", 3, "unspecified")
def _(d): d["pretty"] = True

@case("comment-in-main", 3, "unspecified")
def _(d): d["segments"][0]["rows"][0]["extra_xml"] = "<!-- note -->"

@case("unknown-element-in-segment", 6, "unspecified")
def _(d): d["segments"][0]["rows"][0]["extra_xml"] = '<note xmlns="urn:audio-mdct"/>'


def main():
    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    index = []
    for name, rule, verdict, fn in CASES:
        d = base_16k()
        fn(d)
        (out / f"{name}.svg").write_text(render(d), encoding="utf-8")
        index.append({"case": name, "rule": rule, "spec_verdict": verdict})
    (out / "cases.json").write_text(json.dumps(index, indent=1))
    print(json.dumps({"cases": len(index), "out": str(out)}))


if __name__ == "__main__":
    main()
