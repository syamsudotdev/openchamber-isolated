# CodeAudio format specification

Normative description of the CodeAudio track that Qwen-SVG documents carry. It was
reconstructed from the Qwen-SVG technical report (pages 3, 8–9, 16) and from black-box tests
against the decoder embedded in the published sample files. No decoder code from those files
is reproduced here; `assets/codeaudio-player.js` and `scripts/codeaudio_decode.py` are
independent implementations of this text. Rules marked **(tested)** were settled by running
the reference decoder on mutated documents (`tests/mutations.py`, 78 cases). The constants
below (PRNG seed and shifts, bin edges, input limits, tolerances) are part of the format: a
decoder must use the same values to accept the same files and produce the same samples.
The code comments cite rule numbers 1–14 in this order: container, track attributes, layers,
time grid, segments, rows, bins, dequantization, bands, knots, noise fill, synthesis, peak
limit, output count.

## Contents
1. Container
2. Track attributes
3. Time grid
4. Main layer (MDCT)
5. Background layer (noise bands)
6. Synthesis
7. Worked numbers
8. Embedding in a larger SVG

## 1. Container

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 80">
  <g id="audio-sound" data-language="und">
    <metadata>
      <audio xmlns="urn:audio-mdct" profile="mdct-r16000-h512-q9-legacybg" rate="16000"
             samples="64000" duration="4s" noiseGain="0.5" peak="0.99">
        <g id="mdct-main"> …segments… </g>
        <g id="stochastic-background"> …11 bands… </g>
      </audio>
    </metadata>
  </g>
</svg>
```

- The wrapper id is `audio-sound`, `audio-speech` or `audio-music`; `data-language` is a BCP 47
  tag or `und`.
- The decoder input must have an SVG root, exactly one `audio` element in the namespace
  `urn:audio-mdct`, no `<!DOCTYPE` and no `<!ENTITY`, and at most 2,000,000 characters.
- `audio` has exactly two element children, in this order: `g#mdct-main` and
  `g#stochastic-background`, both in the audio namespace (they inherit it from `audio`).
- Whitespace and comments between elements are allowed **(tested)**. Unknown child elements are
  rejected **(tested)**. Unknown extra attributes are ignored **(tested)**.

## 2. Track attributes

| Attribute | Rule |
|---|---|
| `rate` | 16000 or 24000 |
| `samples` | integer 1 … 1,440,000 (90 s at 16 kHz) |
| `duration` | `^\d+(\.\d+)?s$` and \|duration·rate − samples\| ≤ 0.002 |
| `profile` | `mdct-r<rate>-h<N>-q9-legacybg`, rate equal to `rate`, N ∈ {128, 192, 256, 384, 512, 576, 768, 1024, 1152, 1536} |
| `noiseGain` | required, decimal 0 … 2 (published samples: 0.5) |
| `peak` | required, 0 or 0.99 (`0.990` is accepted **(tested)**) |

Integers everywhere use `^-?(0|[1-9][0-9]*)$`: no `+`, no leading zeros. `-0` is accepted and
reads as 0 where 0 is in range **(tested)**.

## 3. Time grid

- N is the hop; the window is 2N. frameCount = ceil(samples / N) + 1, frames 0 … frameCount−1.
- Every time (`at` of segments and rows, the time part of knots) matches
  `^\d+(\.\d{1,7})?s$` and must equal t·N/rate exactly for an integer frame t < frameCount.
  Trailing zeros are allowed (`0.0320000s`) **(tested)**; 8 decimals are rejected **(tested)**.
- Exactness check: write the time as an integer count of 10⁻⁷ s; it must be a multiple of
  N·10⁷/rate. At 24 kHz only N ∈ {192, 384, 576, 768, 1152, 1536} give a 7-decimal time for
  every frame. With N = 512 at 24 kHz, frame 16 lies at 0.341333… s and cannot be written
  **(tested: rejected)**. `scripts/codeaudio_encode.py` refuses those hops.

## 4. Main layer (MDCT)

```xml
<g id="mdct-main">
  <g at="0s" gainDb="-31">                       <!-- segment: frames 0..15 -->
    <cosine at="0s" gainOffsetDb="2" bins="3:9,-4,0,2 20:5"/>
    <cosine at="0.032s" gainOffsetDb="-3" bins="120:2,0,0,-7"/>
  </g>
  <g at="0.512s" gainDb="-36"> … </g>            <!-- segment: frames 16..31 -->
</g>
```

- Segment `<g at gainDb>`: start frame divisible by 16, strictly increasing; `gainDb` integer
  −200 … 60. A segment may hold 0 … 16 rows; an empty `mdct-main` is valid **(tested)**.
- Row `<cosine at gainOffsetDb bins>`: frame in [segment start, start + 16), strictly increasing
  over the whole track. `gainOffsetDb` integer −260 … 260; the row gain g = gainDb +
  gainOffsetDb must lie in −200 … 60. Frames without a row have no main component.
- `bins`: runs separated by single spaces (a double space is rejected **(tested)**); each run is
  `start:v,v,…` matching `^\d+:-?\d+(,-?\d+)*$`; 1 … 16 values; each value an integer −9 … 9,
  0 allowed as a filler; `start` ≥ end of the previous run (runs may touch); a run must not
  cross the edges N/16, N/4, N/2, N: start + count ≤ the first edge greater than start
  (for N = 512: 32, 128, 256, 512). An empty `bins` is invalid.
- Dequantization (square law): a = sgn(q) · 10^(g/20) · (|q|/9)².
  Example: q = −4, g = −31 dB → a = −0.02818 · 0.1975 = −0.005566.

## 5. Background layer (noise bands)

```xml
<g id="stochastic-background">
  <band lo="0" hi="10" knots="0s:-100 0.64s:-71 3.968s:-100"/>
  … 11 bands …
</g>
```

- Exactly 11 bands. Hz edges [0, 150, 300, 500, 800, 1200, 1800, 2500, 3500, 4700, 6200,
  rate/2] map to bins clamp(ceil(hz·2N/rate − 0.5), 0, N); `lo`/`hi` of band b must equal edges
  b and b+1 (half-open range [lo, hi)).
- Knots: `at:dB` separated by single spaces; the time part follows section 3; dB integer −120 … 10;
  the first knot at frame 0, the last at frame frameCount−1, frames strictly increasing.
  The envelope is linear in dB between knots, evaluated per frame. The published samples use
  24 knots per band.
- Noise fill, per frame t ascending, band b ascending, bin k ascending, for every bin whose main
  value q is 0 (no row, a bin outside all runs, or a zero filler): advance a xorshift32 state
  (initial 73421, int32 arithmetic, state shared over the whole track, advanced even when the
  amplitude is 0): `s ^= s << 13; s ^= s >>> 17; s ^= s << 5`. Coefficient =
  A·((s >>> 0)/2³¹ − 1) with A = 0 when dB ≤ −100, else noiseGain·10^(dB/20)·√3. The RMS of
  the fill is noiseGain·10^(dB/20), so a band at −100 dB or lower is silent.

## 6. Synthesis

- w[j] = sin(π(j + 0.5)/(2N)) and basis_k[j] = w[j]·cos(π/N·(j + 0.5 + N/2)(k + 0.5)) for
  j = 0 … 2N−1 (the window is 2N long; frames overlap by N).
- mix is a float32 buffer of samples + 3N zeros. Frame t adds a_k·basis_k[j] to mix[tN + j]
  for every k with a_k ≠ 0, bins ascending; each add is computed in float64 and rounded to
  float32 (JavaScript `Float32Array` `+=`). No 1/N factor.
- Output = mix[N … N + samples − 1] (exactly `samples` values; the first hop is dropped).
- Peak limit: when `peak` = 0.99 and max|y| > 0.99, every sample is multiplied by 0.99/max.
- Analysis that inverts this synthesis (used by the encoder): c[t, k] = (2/N)·Σ_j w[j]·
  x_pad[tN + j]·cos(π/N·(j + 0.5 + N/2)(k + 0.5)) with x_pad = N zeros followed by the signal.
  Without quantization the round trip reconstructs the signal (SNR above 250 dB in float64).
- Quality ceiling: the q9 square law has a 21 % step between q = 8 and 9, which limits the
  main-layer SNR to about 20–22 dB.

## 7. Worked numbers

| Hop N | Rate | Hop time | Window | Band edges (bins) |
|---|---|---|---|---|
| 512 | 16000 | 32 ms | 64 ms | 0, 10, 19, 32, 51, 77, 115, 160, 224, 301, 397, 512 |
| 1024 | 16000 | 64 ms | 128 ms | 0, 19, 38, 64, 102, 154, 230, 320, 448, 602, 794, 1024 |
| 384 | 24000 | 16 ms | 32 ms | 0, 5, 10, 16, 26, 38, 58, 80, 112, 150, 198, 384 |

- 4.0 s at 16 kHz, N = 512: samples 64000, frameCount 126, segments at frames 0, 16, …, 112.
- Bin k covers about (k + 0.5)·rate/(2N) Hz: N = 512 at 16 kHz → 15.6 Hz per bin.
- Token cost: the published samples cost 1,871 and 1,956 tokens per second of audio with the
  Qwen3 tokenizer (about 1.36–1.48 characters per token).

## 8. Embedding in a larger SVG

- Native: the `<g id="audio-…">` wrapper sits in the document itself. Put it first, before any
  other `<g>`: a player that serializes the first `<g>` then finds it.
- CDATA: the whole audio document (an `<svg>` root holding the wrapper) is a string in
  `<metadata id="av-export-audio"><![CDATA[ … ]]></metadata>`. Use this when the visual
  document is large or when another tool would rewrite the audio element.
- Player contract (`assets/codeaudio-player.js`): root attributes `data-audio-state`
  (starting, playing, ended, autoplay-blocked, unavailable), `data-visual-state`
  (waiting, running, ended) and `data-playback-time`. Browsers block sound until a user
  gesture; the player then shows a play hint and starts on a click. While audio plays it
  pauses every animation and sets each one's current time from the audio clock on every frame.
