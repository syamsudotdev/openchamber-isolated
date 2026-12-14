"""Validator for the CodeAudio track format (rule numbers: 1 container, 2 track attributes, 3 layers, 4 time grid, 5 segments, 6 rows,
7 bins grammar, 8 dequantization, 9 bands, 10 knots, 11 noise fill, 12 synthesis, 13 peak limit,
14 output count; see references/codeaudio-spec.md).

This module implements rules 1-10:
container, track attributes, layers, time grid, segments, rows, bins
grammar, bands and knots.  All grid arithmetic uses exact rationals
(``fractions.Fraction``); no float is used for the time grid.

Public interface
----------------
``CodeAudioError``
    Raised for every invalid document.  The message names the rule
    number and the offending attribute.
``extract_audio_document(svg_text)``
    If the text has a ``<metadata id="av-export-audio">`` element,
    return its text content (the CDATA content, verbatim).  Otherwise
    return the input unchanged.
``parse(text)``
    Validate the text and return a ``Track``.

Choices where the spec is silent
--------------------------------
The spec leaves the following points open.  Each one is resolved with
the strictest reasonable reading.

1.  Whitespace in ``bins`` and ``knots``: exactly one ASCII space
    separates tokens.  A leading space, a trailing space, a doubled
    space or any other whitespace character is rejected.
2.  Integer syntax is ``^-?(0|[1-9][0-9]*)$`` for every integer-valued
    field (samples, profile hop, gainDb, gainOffsetDb, bin values, band
    lo/hi, knot dB): ``-0`` is accepted and reads as 0, so it fails only
    where the range excludes 0 (for example samples).  ``+`` and leading
    zeros (``03``, ``-030``) are rejected.  A bin run start keeps the
    unsigned form ``^(0|[1-9][0-9]*)$``, so ``-0:3`` and ``03:3`` are
    rejected.
    The knot ``at`` part is a time, not an integer: it uses the item 4
    grammar and grid rule (``^\\d+(\\.\\d{1,7})?s$``, exact multiple of
    hop/rate), and the frame index is derived with exact rationals.
3.  ``noiseGain`` and ``peak`` text: ``(0|[1-9][0-9]*)(\\.[0-9]+)?``.
    A sign, an exponent or a leading zero is rejected.  ``peak`` must
    equal 0 or 0.99 as a float, so ``0.990`` is accepted.
4.  The profile hop is also a canonical integer (no leading zeros) and
    must be one of the allowed hop values.
5.  Exactly one ``audio`` element in ``urn:audio-mdct`` is required and
    the root must be an SVG ``<svg>``.  The ``g#audio-...`` and
    ``metadata`` wrappers are not otherwise validated.
6.  The ``audio`` element must have exactly two element children:
    ``g#mdct-main`` then ``g#stochastic-background``.
7.  Unknown extra attributes are accepted and ignored on every element
    (audio, layer ``g``, segment ``g``, ``cosine``, ``band``).  Unknown
    element children are rejected, and comments or whitespace-only text
    between elements are accepted.
8.  Zero segments and zero rows inside a segment are accepted; the spec
    gives no minimum.  Exactly 11 bands are required, in edge order.
9.  A band covers the half-open bin range ``[lo, hi)``; the 11 bands
    partition ``[0, N)`` because their edges are shared.
10. ``Track.duration`` stores the numeric part of the ``duration``
    attribute without the trailing ``s``.
11. ``Track.gain`` contains an entry only for a frame that has a
    ``cosine`` row, because ``g = gainDb + gainOffsetDb`` needs a row.
12. ``extract_audio_document`` returns CDATA content verbatim.  For a
    metadata element without CDATA it returns the element text with XML
    character references unescaped.
13. The ``<!DOCTYPE`` / ``<!ENTITY`` check is case-insensitive and runs
    on the extracted text, before XML parsing.
14. ``--json`` is accepted; the summary JSON is printed with or without
    it.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction

AUDIO_NS = "urn:audio-mdct"
SVG_NS = "http://www.w3.org/2000/svg"
MAX_INPUT = 2_000_000
RATES = (16000, 24000)
HOPS = frozenset({128, 192, 256, 384, 512, 576, 768, 1024, 1152, 1536})
HZ_EDGES = (0, 150, 300, 500, 800, 1200, 1800, 2500, 3500, 4700, 6200)

_AUDIO = "{%s}audio" % AUDIO_NS
_G = "{%s}g" % AUDIO_NS
_BAND = "{%s}band" % AUDIO_NS
_COSINE = "{%s}cosine" % AUDIO_NS

_INT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_UINT_RE = re.compile(r"^(?:0|[1-9][0-9]*)$")
_DEC_RE = re.compile(r"^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")
_DURATION_RE = re.compile(r"^([0-9]+)(?:\.([0-9]+))?s$")
_AT_RE = re.compile(r"^([0-9]+)(?:\.([0-9]{1,7}))?s$")
_PROFILE_RE = re.compile(r"^mdct-r(16000|24000)-h([0-9]+)-q9-legacybg$")

_META_OPEN_RE = re.compile(
    r"<metadata\b[^>]*?\bid\s*=\s*([\"'])av-export-audio\1[^>]*>",
    re.DOTALL,
)


class CodeAudioError(ValueError):
    """Invalid CodeAudio document (message names rule and attribute)."""


@dataclass
class Track:
    rate: int
    samples: int
    duration: str
    hop: int
    frame_count: int
    noise_gain: float
    peak: float
    q: dict
    gain: dict
    bands: list


# --------------------------------------------------------------------------
# Container extraction
# --------------------------------------------------------------------------

def extract_audio_document(svg_text: str) -> str:
    """Return the CodeAudio text carried by an ``av-export-audio`` metadata."""
    match = _META_OPEN_RE.search(svg_text)
    if match is None:
        return svg_text
    rest = svg_text[match.end():]
    stripped = rest.lstrip()
    if stripped.startswith("<![CDATA["):
        body = stripped[len("<![CDATA["):]
        end = body.find("]]>")
        if end < 0:
            return rest
        return body[:end]
    end = rest.find("</metadata")
    if end < 0:
        return rest
    return html.unescape(rest[:end])


# --------------------------------------------------------------------------
# Attribute helpers
# --------------------------------------------------------------------------

def _strict_int(text, name, rule):
    if text is None or not _INT_RE.match(text):
        raise CodeAudioError(
            "rule %d: attribute %s=%r is not a canonical integer" % (rule, name, text)
        )
    return int(text)


def _strict_uint(text, name, rule):
    if text is None or not _UINT_RE.match(text):
        raise CodeAudioError(
            "rule %d: attribute %s=%r is not a canonical non-negative integer"
            % (rule, name, text)
        )
    return int(text)


def _require_attrs(elem, required, optional, rule, what):
    for key in required:
        if key not in elem.attrib:
            raise CodeAudioError(
                "rule %d: missing attribute %r on %s" % (rule, key, what)
            )


def _frame_from_at(value, rate, hop, frame_count, rule):
    """Parse an ``at`` time, check the exact grid, return the frame index."""
    if value is None:
        raise CodeAudioError("rule %d: missing attribute 'at'" % rule)
    match = _AT_RE.match(value)
    if match is None:
        raise CodeAudioError(
            "rule %d: attribute at=%r does not match ^\\d+(\\.\\d{1,7})?s$"
            % (rule, value)
        )
    number = match.group(1)
    if match.group(2):
        number += "." + match.group(2)
    seconds = Fraction(number)
    position = seconds * rate / hop
    if position.denominator != 1:
        raise CodeAudioError(
            "rule 4: attribute at=%r is not an exact multiple of hop/rate"
            % (value,)
        )
    frame = int(position)
    if frame >= frame_count:
        raise CodeAudioError(
            "rule 4: attribute at=%r gives frame %d >= frameCount %d"
            % (value, frame, frame_count)
        )
    return frame


def _parse_bins(text, hop):
    """Parse a bins attribute; return (bin -> q, run count, value count)."""
    if text is None:
        raise CodeAudioError("rule 7: missing attribute 'bins'")
    if text == "":
        raise CodeAudioError("rule 7: attribute bins is empty")
    tokens = text.split(" ")
    if any(token == "" for token in tokens):
        raise CodeAudioError(
            "rule 7: attribute bins must use exactly one space between runs"
        )
    n = hop
    edges = (n // 16, n // 4, n // 2, n)
    values: dict[int, int] = {}
    previous_end = 0
    run_count = 0
    value_count = 0
    first = True
    for token in tokens:
        if ":" not in token:
            raise CodeAudioError(
                "rule 7: bins run %r does not match ^\\d+:-?\\d+(,-?\\d+)*$" % (token,)
            )
        start_text, list_text = token.split(":", 1)
        start = _strict_uint(start_text, "bins run start", 7)
        parts = list_text.split(",")
        if not (1 <= len(parts) <= 16):
            raise CodeAudioError(
                "rule 7: bins run %r has %d values; 1 to 16 are allowed"
                % (token, len(parts))
            )
        if not first and start < previous_end:
            raise CodeAudioError(
                "rule 7: bins run start %d is before the end %d of the previous run"
                % (start, previous_end)
            )
        if start >= n:
            raise CodeAudioError(
                "rule 7: bins run start %d is not below N=%d" % (start, n)
            )
        edge = None
        for candidate in edges:
            if candidate > start:
                edge = candidate
                break
        if edge is None:
            raise CodeAudioError(
                "rule 7: bins run start %d has no edge above it" % start
            )
        if start + len(parts) > edge:
            raise CodeAudioError(
                "rule 7: bins run %r crosses the edge %d (start + count > edge)"
                % (token, edge)
            )
        for offset, part in enumerate(parts):
            value = _strict_int(part, "bins value", 7)
            if not -9 <= value <= 9:
                raise CodeAudioError(
                    "rule 7: bins value %d is outside -9..9" % value
                )
            values[start + offset] = value
        previous_end = start + len(parts)
        run_count += 1
        value_count += len(parts)
        first = False
    return values, run_count, value_count


def _parse_knots(text, rate, hop, frame_count):
    if text is None:
        raise CodeAudioError("rule 10: missing attribute 'knots'")
    if text == "":
        raise CodeAudioError("rule 10: attribute knots is empty")
    tokens = text.split(" ")
    if any(token == "" for token in tokens):
        raise CodeAudioError(
            "rule 10: attribute knots must use exactly one space between knots"
        )
    knots = []
    previous = -1
    for token in tokens:
        if ":" not in token:
            raise CodeAudioError(
                "rule 10: knot %r does not match ^\\d+(\\.\\d{1,7})?s:-?\\d+$"
                % (token,)
            )
        at_text, db_text = token.split(":", 1)
        frame = _frame_from_at(at_text, rate, hop, frame_count, 10)
        decibel = _strict_int(db_text, "knot dB", 10)
        if not -120 <= decibel <= 10:
            raise CodeAudioError(
                "rule 10: knot dB %d is outside -120..10" % decibel
            )
        if frame <= previous:
            raise CodeAudioError(
                "rule 10: knot frames are not strictly increasing at %d" % frame
            )
        if not 0 <= frame <= frame_count - 1:
            raise CodeAudioError(
                "rule 10: knot frame %d is outside 0..%d" % (frame, frame_count - 1)
            )
        knots.append((frame, decibel))
        previous = frame
    if not knots:
        raise CodeAudioError("rule 10: attribute knots is empty")
    if knots[0][0] != 0:
        raise CodeAudioError("rule 10: first knot is at frame %d, not 0" % knots[0][0])
    if knots[-1][0] != frame_count - 1:
        raise CodeAudioError(
            "rule 10: last knot is at frame %d, not frameCount-1=%d"
            % (knots[-1][0], frame_count - 1)
        )
    return knots


def _band_edges(rate, hop):
    n = hop
    edges = []
    for hz in list(HZ_EDGES) + [Fraction(rate, 2)]:
        value = Fraction(2) * Fraction(hz) * n / rate - Fraction(1, 2)
        cell = -((-value.numerator) // value.denominator)
        edges.append(max(0, min(n, cell)))
    return edges


# --------------------------------------------------------------------------
# Parse
# --------------------------------------------------------------------------

def _parse_impl(text):
    if not isinstance(text, str):
        raise CodeAudioError("rule 1: input is not text")
    if len(text) > MAX_INPUT:
        raise CodeAudioError(
            "rule 1: input length %d exceeds %d characters"
            % (len(text), MAX_INPUT)
        )
    lowered = text.lower()
    if "<!doctype" in lowered:
        raise CodeAudioError("rule 1: <!DOCTYPE declaration is not allowed")
    if "<!entity" in lowered:
        raise CodeAudioError("rule 1: <!ENTITY declaration is not allowed")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise CodeAudioError("rule 1: XML parse error: %s" % (exc,)) from exc

    if root.tag != "{%s}svg" % SVG_NS:
        raise CodeAudioError("rule 1: root element is not an SVG <svg>")

    audio_elems = [elem for elem in root.iter(_AUDIO)]
    if len(audio_elems) != 1:
        raise CodeAudioError(
            "rule 1: expected exactly one audio element in namespace %s, found %d"
            % (AUDIO_NS, len(audio_elems))
        )
    audio = audio_elems[0]

    _require_attrs(
        audio,
        ("rate", "samples", "duration", "profile", "noiseGain", "peak"),
        (),
        2,
        "audio element",
    )

    rate = _strict_int(audio.get("rate"), "rate", 2)
    if rate not in RATES:
        raise CodeAudioError("rule 2: attribute rate=%d is not 16000 or 24000" % rate)

    samples = _strict_int(audio.get("samples"), "samples", 2)
    if not 1 <= samples <= 1_440_000:
        raise CodeAudioError(
            "rule 2: attribute samples=%d is outside 1..1440000" % samples
        )

    duration_match = _DURATION_RE.match(audio.get("duration") or "")
    if duration_match is None:
        raise CodeAudioError(
            "rule 2: attribute duration=%r does not match ^\\d+(\\.\\d+)?s$"
            % (audio.get("duration"),)
        )
    duration_number = duration_match.group(1)
    if duration_match.group(2):
        duration_number += "." + duration_match.group(2)
    duration_value = Fraction(duration_number)
    if abs(duration_value * rate - samples) > Fraction(2, 1000):
        raise CodeAudioError(
            "rule 2: attribute duration=%r disagrees with samples=%d at rate=%d"
            % (audio.get("duration"), samples, rate)
        )

    profile_match = _PROFILE_RE.match(audio.get("profile") or "")
    if profile_match is None:
        raise CodeAudioError(
            "rule 2: attribute profile=%r does not match "
            "^mdct-r(16000|24000)-h(\\d+)-q9-legacybg$" % (audio.get("profile"),)
        )
    profile_rate = int(profile_match.group(1))
    if profile_rate != rate:
        raise CodeAudioError(
            "rule 2: profile rate %d does not match rate=%d" % (profile_rate, rate)
        )
    hop = _strict_int(profile_match.group(2), "profile hop", 2)
    if hop not in HOPS:
        raise CodeAudioError(
            "rule 2: profile hop %d is not an allowed hop" % hop
        )

    noise_text = audio.get("noiseGain")
    if noise_text is None or not _DEC_RE.match(noise_text):
        raise CodeAudioError(
            "rule 2: attribute noiseGain=%r is not a plain decimal" % (noise_text,)
        )
    noise_gain = float(noise_text)
    if not 0.0 <= noise_gain <= 2.0:
        raise CodeAudioError(
            "rule 2: attribute noiseGain=%r is outside 0..2" % (noise_text,)
        )

    peak_text = audio.get("peak")
    if peak_text is None or not _DEC_RE.match(peak_text):
        raise CodeAudioError(
            "rule 2: attribute peak=%r is not a plain decimal" % (peak_text,)
        )
    peak = float(peak_text)
    if peak != 0.0 and peak != 0.99:
        raise CodeAudioError(
            "rule 2: attribute peak=%r is not 0 or 0.99" % (peak_text,)
        )

    frame_count = (samples + hop - 1) // hop + 1

    # -- rule 3: layers -----------------------------------------------------
    layers = [child for child in audio if isinstance(child.tag, str)]
    if len(layers) != 2:
        raise CodeAudioError(
            "rule 3: audio element must have exactly two children, found %d"
            % len(layers)
        )
    main_layer, noise_layer = layers
    if main_layer.tag != _G or main_layer.get("id") != "mdct-main":
        raise CodeAudioError(
            "rule 3: first layer is not <g id=\"mdct-main\">"
        )
    if noise_layer.tag != _G or noise_layer.get("id") != "stochastic-background":
        raise CodeAudioError(
            "rule 3: second layer is not <g id=\"stochastic-background\">"
        )
    _require_attrs(main_layer, ("id",), (), 3, "mdct-main layer")
    _require_attrs(noise_layer, ("id",), (), 3, "stochastic-background layer")

    # -- rules 5 and 6: segments and rows -----------------------------------
    q: dict[int, dict[int, int]] = {}
    gain: dict[int, int] = {}
    previous_segment = -1
    previous_row = -1
    segment_count = 0
    row_count = 0
    run_count = 0
    value_count = 0

    for segment in main_layer:
        if not isinstance(segment.tag, str):
            continue
        if segment.tag != _G:
            raise CodeAudioError(
                "rule 5: mdct-main contains a non-<g> child element %r" % (segment.tag,)
            )
        _require_attrs(segment, ("at", "gainDb"), (), 5, "segment <g>")
        start = _frame_from_at(segment.get("at"), rate, hop, frame_count, 5)
        if start % 16 != 0:
            raise CodeAudioError(
                "rule 5: segment at=%r starts at frame %d, not a multiple of 16"
                % (segment.get("at"), start)
            )
        if start <= previous_segment:
            raise CodeAudioError(
                "rule 5: segment at=%r is not strictly after the previous segment"
                % (segment.get("at"),)
            )
        previous_segment = start
        segment_count += 1
        gain_db = _strict_int(segment.get("gainDb"), "gainDb", 5)
        if not -200 <= gain_db <= 60:
            raise CodeAudioError(
                "rule 5: segment gainDb=%d is outside -200..60" % gain_db
            )
        for row in segment:
            if not isinstance(row.tag, str):
                continue
            if row.tag != _COSINE:
                raise CodeAudioError(
                    "rule 6: segment contains a non-<cosine> child element %r"
                    % (row.tag,)
                )
            _require_attrs(row, ("at", "gainOffsetDb", "bins"), (), 6, "<cosine>")
            frame = _frame_from_at(row.get("at"), rate, hop, frame_count, 6)
            if not start <= frame < start + 16:
                raise CodeAudioError(
                    "rule 6: row at=%r (frame %d) is outside the segment [%d, %d)"
                    % (row.get("at"), frame, start, start + 16)
                )
            if frame <= previous_row:
                raise CodeAudioError(
                    "rule 6: row at=%r is not strictly after the previous row"
                    % (row.get("at"),)
                )
            previous_row = frame
            offset = _strict_int(row.get("gainOffsetDb"), "gainOffsetDb", 6)
            if not -260 <= offset <= 260:
                raise CodeAudioError(
                    "rule 6: gainOffsetDb=%d is outside -260..260" % offset
                )
            total = gain_db + offset
            if not -200 <= total <= 60:
                raise CodeAudioError(
                    "rule 6: total gain g=%d (gainDb %d + gainOffsetDb %d) "
                    "is outside -200..60" % (total, gain_db, offset)
                )
            bin_values, runs, values_n = _parse_bins(row.get("bins"), hop)
            q[frame] = bin_values
            gain[frame] = total
            row_count += 1
            run_count += runs
            value_count += values_n

    # -- rules 9 and 10: bands and knots ------------------------------------
    band_children = [child for child in noise_layer if isinstance(child.tag, str)]
    if len(band_children) != 11:
        raise CodeAudioError(
            "rule 9: stochastic-background must have exactly 11 bands, found %d"
            % len(band_children)
        )
    edges = _band_edges(rate, hop)
    bands = []
    for index, band in enumerate(band_children):
        if band.tag != _BAND:
            raise CodeAudioError(
                "rule 9: stochastic-background contains a non-<band> child element %r"
                % (band.tag,)
            )
        _require_attrs(band, ("lo", "hi", "knots"), (), 9, "<band>")
        lo = _strict_int(band.get("lo"), "lo", 9)
        hi = _strict_int(band.get("hi"), "hi", 9)
        if lo != edges[index] or hi != edges[index + 1]:
            raise CodeAudioError(
                "rule 9: band %d has lo=%d hi=%d, expected lo=%d hi=%d"
                % (index, lo, hi, edges[index], edges[index + 1])
            )
        knots = _parse_knots(band.get("knots"), rate, hop, frame_count)
        bands.append((lo, hi, knots))

    track = Track(
        rate=rate,
        samples=samples,
        duration=duration_number,
        hop=hop,
        frame_count=frame_count,
        noise_gain=noise_gain,
        peak=peak,
        q=q,
        gain=gain,
        bands=bands,
    )
    stats = {
        "rows": row_count,
        "segments": segment_count,
        "runs": run_count,
        "coefficients": value_count,
        "bands": len(bands),
    }
    return track, stats


def parse(text: str) -> Track:
    """Validate a CodeAudio document and return its ``Track``."""
    track, _stats = _parse_impl(text)
    return track


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Validate an a.4 CodeAudio track."
    )
    parser.add_argument("file")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        with open(args.file, "r", encoding="utf-8") as handle:
            raw = handle.read()
        track, stats = _parse_impl(extract_audio_document(raw))
    except CodeAudioError as exc:
        print(json.dumps({"valid": False, "error": str(exc)}))
        return 1
    except (OSError, UnicodeError) as exc:
        print(json.dumps({"valid": False, "error": "cannot read input: %s" % (exc,)}))
        return 1
    summary = {
        "valid": True,
        "rate": track.rate,
        "samples": track.samples,
        "hop": track.hop,
        "frameCount": track.frame_count,
        "rows": stats["rows"],
        "segments": stats["segments"],
        "runs": stats["runs"],
        "coefficients": stats["coefficients"],
        "bands": stats["bands"],
    }
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
