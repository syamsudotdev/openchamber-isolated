---
name: svg-codeaudio
description: Encode sound, speech or music into CodeAudio, the Qwen-SVG audio format that stores MDCT coefficients and noise envelopes as XML inside an SVG, and validate, decode, measure and play it. Use this skill whenever the user wants audio inside an SVG, an SVG that makes a sound, a "sound effect as SVG/XML", a CodeAudio or urn:audio-mdct track, a Qwen-SVG audio file decoded to WAV, or needs to check why such a file is silent or rejected, even if they never say "CodeAudio".
---

# CodeAudio: audio as SVG markup

Qwen-SVG (QwenLM, 2026) describes one SVG document that carries image, motion, text and
sound. **Qwen-SVG publishes no model and no code.** This skill reproduces the file format and
gives you deterministic tools for it: you encode real audio with a signal-processing encoder,
not with a model. Do not claim that a Qwen model produced or can produce the result.

The format, in one paragraph: audio at 16 or 24 kHz is cut into frames with an MDCT (hop N,
window 2N). Each coded frame is a `<cosine>` row of small signed integers (−9…9) on a square-law
scale with one gain in dB; rows sit in 16-frame segments. Eleven noise bands carry dB envelopes
that fill the zeroed coefficients with seeded pseudo-random noise. A browser script decodes the
XML and plays it with Web Audio. The full rules are in `references/codeaudio-spec.md`; read it
before you write or edit CodeAudio by hand.

## Content rules

- Make original sound only. If the user asks you to voice, imitate or recreate a copyrighted
  character, song or recording, decline that part and offer an original alternative (for
  example a generic cartoon "boing" or an original melody). Encode only audio the user owns or
  has the right to use, and say so if the source is unclear.
- Never hand-write coefficients to "imitate" a sound. Synthesize or record a WAV first, then
  encode it with the script. Hand-written rows are only for tests of the grammar.

## Tools

Set `SKILL` to this skill's base directory. Python runs through uv with pinned versions:

```bash
PY="uv run --no-project --with numpy==2.3.5 python -I"
```

| Script | Purpose |
|---|---|
| `scripts/codeaudio_encode.py` | WAV (PCM or float, any rate, any channels) or raw float32 → CodeAudio SVG |
| `scripts/codeaudio_validate.py` | checks every grammar rule; exit 1 with the rule number on failure |
| `scripts/codeaudio_decode.py` | CodeAudio SVG (also a composed file) → float32 WAV; matches the browser decoder within 1e-6 (tested on 238 files) |
| `scripts/audio_metrics.py` | SNR, log-spectral distance, per-band energy error between original and decoded |
| `assets/codeaudio-player.js` | browser decoder + player (also `require()`-able in Node with a DOMParser) |

## Workflow

1. **Get a source WAV.** Use the user's file, or synthesize one (numpy) for effects such as
   beeps, whistles or chimes. Keep it ≤ 90 s at 16 kHz (≤ 60 s at 24 kHz). Mono is used; stereo
   is mixed down; other rates are resampled.
2. **Encode.**
   ```bash
   $PY $SKILL/scripts/codeaudio_encode.py in.wav out-audio.svg            # quality defaults
   $PY $SKILL/scripts/codeaudio_encode.py in.wav out-audio.svg --with-player --kind speech --language en
   ```
   Defaults: 16 kHz, hop 512, qmin 2, noise `auto`, 24 knots per band. The script validates
   its own output and prints JSON with `audio_chars`, `tokens_per_second` (an estimate:
   characters / 1.42) and `snr_db` (the SNR of the decoded output, after the peak limit).
   - `--with-player` embeds `assets/codeaudio-player.js`, so the file plays when opened.
   - `--kind sound|speech|music` sets the wrapper id `audio-<kind>`; `--language` sets
     `data-language` (`und` for non-speech).
3. **Choose a budget.** Token cost matters when the SVG goes into a language model's context.
   - Fidelity first (default): hop 512, qmin 2 → about 18.5–21.5 dB SNR, 3,000–12,000 tokens/s
     (noisy sounds cost the most).
   - Sample-like budget: `--hop 1024 --target-tps 1900` → about 1,900 tokens/s (the published
     samples cost 1,871 and 1,956 tokens/s) at about 16–19 dB SNR. The encoder binary-searches a
     per-frame top-k limit and gives the noise knots about a quarter of the budget. Pass
     `--tokenizer path/to/tokenizer.json` (and `--with tokenizers==0.22.1`) for real token
     counts instead of the estimate.
   - Very short clips cannot reach low rates at hop 512 (one row per 32 ms costs tokens even with
     one coefficient); the encoder warns and you should use hop 1024.
   - Noise layer: `auto` (default) means `off` without `--target-tps` and `match` with it.
     `off` writes all bands at −100 dB; at qmin ≤ 2 it keeps band energy within about 0.6 dB and
     gives the best SNR and LSD. `match` fills the coefficients the quantizer dropped with noise of
     the same band energy; it costs about 1 dB of SNR and helps when many coefficients are dropped
     (token budgets, qmin 3). Keep the default unless the user asks for a texture-first encode.
4. **Validate and decode.**
   ```bash
   $PY $SKILL/scripts/codeaudio_validate.py out-audio.svg
   $PY $SKILL/scripts/codeaudio_decode.py out-audio.svg decoded.wav
   $PY $SKILL/scripts/audio_metrics.py in.wav decoded.wav --hop 512
   ```
   Report the decoded sample count (it must equal `samples`), the SNR and the LSD. Typical
   results: tonal sounds 19–22 dB SNR, speech-like 18–20 dB, LSD 1–8 dB (the whistle test sound:
   18.8 dB, 7.6 dB; `--qmin 1` or `--hop 256` lowers LSD at about 2.5× the tokens). SNR is not perceptual
   quality; say so when you report it.
5. **Check in a browser** (when the file has a player or will be composed):
   ```bash
   node $SKILL/../svg-codemedia-compose/scripts/render_check.cjs out-audio.svg
   ```
   Expect zero console errors and `audioState: "playing"` (the check runs Chromium with the
   autoplay flag). In a normal browser the state is `autoplay-blocked` until a click; that is
   expected, and the player shows a play hint.
6. **Combine with pictures or text** with the `svg-codemedia-compose` skill.

## Writing or fixing CodeAudio by hand

Use this only to repair or explain files. Check each change with the validator.

- Times are exact multiples of hop/rate with at most 7 decimals: at 16 kHz hop 512, frame t is
  at t·0.032 s. At 24 kHz use hops 192, 384, 576, 768, 1152 or 1536 only.
- A segment starts on a frame divisible by 16; rows stay inside their segment; frames only
  increase.
- A run never crosses N/16, N/4, N/2 (32, 128, 256 for N = 512) and holds at most 16 values.
- The 11 bands have fixed `lo`/`hi` (table in the spec); knots run from frame 0 to frame
  frameCount − 1 = ceil(samples/N).
- Common validator messages: "crosses the edge" (split the run at the edge), "not an exact
  multiple of hop/rate" (round the time to the grid), "last knot" (add a knot at the last
  frame), "duration" (duration·rate must equal samples within 0.002).

## Decoding a third-party file

`codeaudio_decode.py` accepts a full composed SVG (it extracts `<metadata id="av-export-audio">`
CDATA when present). Treat downloaded SVGs as untrusted: run Python with `-I`, never execute
their scripts outside a browser sandbox, and note that the decoder rejects DOCTYPE/ENTITY.

## Tests

`tests/` holds the checks that back these tools: `check_regressions.py` (fixed reference
outputs), `encoder_checks.py` (perfect reconstruction, round-trip quality thresholds in
`thresholds.json`, rate control), `check_reported_snr.py` (the encoder's `snr_db` equals the SNR
of the decoded output, also when the peak limit engages), `gen_valid_docs.py` and `mutations.py`
(generated and mutated documents for differential tests against a reference decoder),
`make_test_signals.py` and `make_whistle.py` (original test audio).
