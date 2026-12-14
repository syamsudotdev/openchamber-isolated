"""Token cost of a Code* SVG, split by modality.

Usage: uv run --no-project python -I token_report.py <file.svg>... [--tokenizer tokenizer.json] [--json]
       (add `--with tokenizers==0.22.1` to the uv command when you pass --tokenizer)

The Qwen-SVG tokenizer is not published. With --tokenizer (for example the Qwen3-8B
tokenizer.json, which gave the same counts as Qwen2.5-7B-Instruct on the sample files) the
counts are real counts of that tokenizer; without it they are an ESTIMATE of characters / 1.4
(CodeAudio XML measured 1.36-1.48 characters per token), and the output says so.
Segments, cut in this order:
  audio   <audio xmlns="urn:audio-mdct">...</audio> (native or inside CDATA)
  script  <script> bodies          style   <style> bodies (keyframes, subtitles)
  text    <text> elements          glyph   <g ... data-text=...> glyph groups
  visual  the rest (geometry, gradients, groups)
Audio tokens per second use samples/rate of the track. Reference: the two published sample
tracks cost 1,871 and 1,956 tokens per second.
"""
import argparse
import json
import pathlib
import re
import sys

SEGMENTS = [
    ("audio", r'<audio xmlns="urn:audio-mdct".*?</audio>'),
    ("script", r"<script\b.*?</script>"),
    ("style", r"<style\b.*?</style>"),
    ("text", r"<text\b.*?</text>"),
    ("glyph", r'<g\b[^>]*\bdata-text="[^"]*"[^>]*>.*?</g>'),
]


def counter(path):
    if not path:
        return (lambda s: round(len(s) / 1.4)), "estimate: characters / 1.4"
    from tokenizers import Tokenizer  # optional dependency
    tok = Tokenizer.from_file(path)
    return (lambda s: len(tok.encode(s, add_special_tokens=False).ids)), f"tokenizer: {path}"


def report(path, count):
    raw = pathlib.Path(path).read_text(encoding="utf-8")
    rest, seg = raw, {}
    for name, pat in SEGMENTS:
        found = re.findall(pat, rest, re.S)
        seg[name] = {"chars": sum(map(len, found)), "tokens": sum(count(f) for f in found)}
        rest = re.sub(pat, "", rest, flags=re.S)
    seg["visual"] = {"chars": len(rest), "tokens": count(rest)}
    row = {"file": pathlib.Path(path).name, "chars": len(raw), "tokens": count(raw), "segments": seg}
    tag = re.search(r'<audio xmlns="urn:audio-mdct"[^>]*>', raw)
    if tag:
        rate = int(re.search(r'\brate="(\d+)"', tag.group(0)).group(1))
        samples = int(re.search(r'\bsamples="(\d+)"', tag.group(0)).group(1))
        row["audio_seconds"] = round(samples / rate, 3)
        row["audio_tokens_per_second"] = round(seg["audio"]["tokens"] * rate / samples, 1)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("svg", nargs="+")
    ap.add_argument("--tokenizer")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    count, label = counter(a.tokenizer)
    rows = [report(p, count) for p in a.svg]
    if a.json:
        print(json.dumps({"count": label, "files": rows}, indent=1))
        return
    print(f"# token count: {label}")
    for r in rows:
        parts = " ".join(f"{k}={v['tokens']}" for k, v in r["segments"].items() if v["chars"])
        extra = f" audio_tps={r['audio_tokens_per_second']}" if "audio_tokens_per_second" in r else ""
        print(f"{r['file']}: total={r['tokens']} {parts}{extra}")


if __name__ == "__main__":
    sys.exit(main())
