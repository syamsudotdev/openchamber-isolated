---
name: svg-codelanguage
description: Put text into SVG the Qwen-SVG "CodeLanguage" way - exact, editable <text> lines in paragraph groups, vertical right-to-left columns, timed subtitles with steps(1,end) opacity keyframes, and calligraphy or lettering as font glyph outlines (one group per character, optional stroke-order medians) - with scripts that typeset, extract outlines with fontTools and lint the result. Use this skill whenever the user wants a poem, caption, title card, subtitles or lyrics-free captions in an SVG, vertical Chinese/Japanese text, calligraphy or hand-lettering as SVG paths, or text converted to outlines, even if they just say "add this text to the SVG".
---

# CodeLanguage: text inside SVG

Qwen-SVG (QwenLM, 2026) writes text into SVG either as `<text>` elements or as glyph outline
paths. **Qwen-SVG publishes no model and no code.** This skill reproduces those conventions and
gives you scripts for exact typesetting, subtitles and font outlines. Do not claim that a Qwen
model produced the result.

Read `references/codelanguage-conventions.md` for the element structure (paragraph groups,
vertical columns, subtitle keyframes, glyph forms A and B, medians), the license rules, the
worked poem example and the token costs.

## Content rules

- Typeset only text the user wrote or may use. Do not reproduce copyrighted poems, lyrics or
  book passages; offer to write an original text in the requested style. Do not draw copyrighted
  characters next to the text; offer an original character instead.
- Glyph outlines need a font file the user supplies and a license that allows embedding outlines
  (SIL OFL fonts qualify). Ask for the font and its license; never take outlines from a
  commercial font without that permission. The script refuses fonts flagged "restricted".
- Stroke-order medians are optional input data from the user (for example Make Me a Hanzi under
  the Arphic Public License); the license text goes into the file.

## Tools

`SKILL` is this skill's base directory.

| Script | Purpose |
|---|---|
| `scripts/text_layout.py` | lines → `<text>` per line (horizontal paragraphs, vertical columns) or timed subtitles |
| `scripts/glyph_paths.py` | text + font → glyph outline groups, form A (rows) or B (columns); needs `--with fonttools==4.69.1` |
| `scripts/median_guides.py` | adds stroke-order median paths from user-supplied data |
| `scripts/lint_codelanguage.py` | checks text, glyph and subtitle structure; with `--lines`/`--text-file` also the exact content |

## Workflow

1. **Choose the representation.** Editable words → `<text>`. Exact letterforms (calligraphy,
   logo-like lettering, text that must not depend on installed fonts) → glyph outlines. Text that
   appears and disappears with time → subtitles.
2. **Write the text to a UTF-8 file**, one line per line (blank line = new paragraph; for
   subtitles `start end text` per line, seconds).
3. **Typeset**:
   ```bash
   uv run --no-project python -I $SKILL/scripts/text_layout.py poem.txt --out poem.svg \
       --x 120 --y 200 --font-size 36 --font-family "Georgia, serif" --title "…" --lang en
   uv run --no-project python -I $SKILL/scripts/text_layout.py poem-zh.txt --mode vertical --out v.svg --x 200 --y 100 --font-size 48 --lang zh
   uv run --no-project python -I $SKILL/scripts/text_layout.py cues.txt --mode subtitles --duration 4 --out subs.svg --y 36
   ```
   Horizontal: `--x` left margin, `--y` first baseline. Vertical: `--x` distance of the first
   (rightmost) column from the right edge, `--y` top. Subtitles: centred, `--y` = baseline distance from the bottom; `--duration` is the
   shared timeline T (the audio duration when there is sound).
4. **Or draw outlines**:
   ```bash
   uv run --no-project --with fonttools==4.69.1 python -I $SKILL/scripts/glyph_paths.py \
       --font brush.ttf --font-license "OFL-1.1" --text-file poem-zh.txt --form b --size 64 --out brush.svg
   uv run --no-project python -I $SKILL/scripts/median_guides.py brush.svg --medians medians.jsonl \
       --license-file ARPHICPL.txt --out brush-medians.svg            # optional
   ```
5. **Lint** (and check exact content):
   ```bash
   uv run --no-project python -I $SKILL/scripts/lint_codelanguage.py poem.svg --lines poem.txt
   uv run --no-project python -I $SKILL/scripts/lint_codelanguage.py brush.svg --text-file poem-zh.txt
   node $SKILL/../svg-codemedia-compose/scripts/render_check.cjs poem.svg
   ```
   The text check is byte for byte: `<text>` count = non-blank lines, each `textContent` = its line,
   glyph `data-text` sequence = the non-space characters.
   If you add a background, frame, ornaments or any other drawing around the text, draw it the
   svg-codeimage way (object/part/effect groups with `g-` ids, `r-` ids for gradients and
   filters, absolute integer path data) and lint the file with both linters:
   `uv run --no-project python -I $SKILL/../svg-codeimage/scripts/lint_codeimage.py card.svg`,
   then `structure_report.py card.svg --lines poem.txt` (svg-codemedia-compose) must pass.
6. **Merge** into a picture or a sound scene with the svg-codemedia-compose skill
   (`compose.py --text subs.svg`), which puts the text on top and aligns subtitle timing with the
   audio.

## Writing by hand

- Keep one `<text>` per line; never put several lines in one element with `<tspan dy>` when the
  lines must stay editable as lines.
- Put shared style (font-family, font-size, fill, letter-spacing) on the paragraph group.
- For a subtitle cue from s to e on timeline T: `0%{opacity:0} P%{opacity:1} Q%{opacity:0}` with
  P = s/T·100 and Q = e/T·100 (at most 4 decimals), `steps(1,end)`, duration T, fill `both`,
  and a `kf_` name.
- Glyph groups: one per non-space character, `data-text` set, outline flipped with a negative y
  scale, integer path data.
