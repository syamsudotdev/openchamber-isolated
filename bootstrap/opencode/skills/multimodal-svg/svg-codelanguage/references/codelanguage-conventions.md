# CodeLanguage conventions

CodeLanguage is the text layer of a Qwen-SVG document. Text appears in two ways: as editable
`<text>` (typesetting, subtitles) and as glyph outlines (`<path>`, for calligraphy and
lettering that must look the same everywhere). Sources: the Qwen-SVG technical report
(pages 2, 5, 7, 10) and structure statistics of the published calligraphy and combined samples
(structure only, no text or outlines). `scripts/lint_codelanguage.py` checks the rules.

## Contents
1. Typesetting with `<text>`
2. Vertical text
3. Subtitles
4. Glyph outlines: form A and form B
5. Stroke-order medians
6. Licenses
7. Worked example: an original four-line poem
8. Token cost

## 1. Typesetting with `<text>`

- One `<text>` per line, with `x`, `y` and `xml:space="preserve"`. Lines of a paragraph share
  `x` and a fixed baseline step (font-size × line-height).
- A paragraph is a group that carries the shared style:
  ```xml
  <g id="para-1" data-paragraph="1" font-family="Georgia, serif" font-size="36" letter-spacing="0" fill="#222">
    <text id="line-1" x="120" y="200" xml:space="preserve">The lighthouse keeps its patient flame,</text>
    <text id="line-2" x="120" y="254" xml:space="preserve">a paper boat leans into the wind,</text>
  </g>
  ```
- The text content is the exact line: escape `&`, `<`, `>`; do not re-wrap, trim or "fix"
  punctuation. A model or a person edits the words without touching geometry.
- Fonts are a request, not a guarantee: use generic fallbacks (`serif`, `sans-serif`) after
  the family name. When the exact look matters, use glyph outlines (section 4).

## 2. Vertical text

East Asian vertical text: one `<text>` per column with `writing-mode="vertical-rl"`, columns
from right to left (each column's `x` decreases by about 1.5 × font-size), all columns starting
at the same top `y`.

## 3. Subtitles

Each cue is a group whose opacity switches on at its start and off at its end on the shared
timeline T:

```xml
<style>
  /* sub-1: 0.2s-1.8s */
  @keyframes kf_sub_1{0%{opacity:0}5%{opacity:1}45%,100%{opacity:0}}
  .sub-1{opacity:0;animation:kf_sub_1 4s steps(1,end) 1 both}
</style>
<g id="sub-1" class="sub-1">
  <text x="512" y="540" text-anchor="middle" paint-order="stroke" stroke="#000" stroke-width="6"
        font-family="sans-serif" font-size="30" fill="#fff" xml:space="preserve">The water starts to stir.</text>
</g>
```

- Percent = seconds / T × 100 (0.2 s of 4 s → 5 %). `steps(1,end)` holds each value until the
  next stop, so the cue is visible exactly during [start, end).
- `paint-order="stroke"` with a dark stroke keeps light text readable over any picture.
- T is the audio duration when the file has sound.

## 4. Glyph outlines: form A and form B

Outlines come from a font file in font units (y up), so each glyph is flipped with a negative
y scale. Path data is integer and absolute (`M L Q C Z`).

Form A (rows, editable per character):

```xml
<g id="g-poem" data-role="object" data-object-id="poem">
  <g id="glyph-01" data-role="part" data-object-id="poem" data-text="T" data-char-index="0">
    <path class="ink" d="M … Z" transform="matrix(0.0469 0 0 -0.0469 80 160)"/>  <!-- 96 px / 2048 upem -->
  </g>
  …
</g>
```

Form B (vertical columns, calligraphy):

```xml
<g id="verse-1" data-verse="1" transform="translate(700 0)">
  <g id="glyph-01" data-glyph="01" data-text="灯" transform="translate(0 196) scale(0.096 -0.096)">
    <path class="ink" d="M …Z"/>
    <path class="median" data-order="1" d="M … L …" fill="none" stroke="#c00" stroke-width="24"/>  <!-- optional -->
  </g>
</g>
```

- One glyph group per non-space character, in reading order (`data-text` holds the character).
- Spaces advance the pen and make no group.
- `glyph_paths.py` writes both forms from a font the user supplies and records the font family,
  its copyright and the license the user states in `<desc>`.

## 5. Stroke-order medians

Medians are centre lines of each stroke in writing order. They guide brush animation (a CSS
`stroke-dashoffset` reveal per stroke) or teaching overlays. They are not part of the glyph
shape and are optional. `median_guides.py` adds them from data the user supplies, for example
the Make Me a Hanzi `graphics.txt` layout (1024-unit em, y up, baseline 124 units above the
bottom). Medians only line up with outlines from the font they were fitted to; with another
font they are approximate. The calligraphy sample also clipped each stroke region with a
`clipPath`; that multiplies the size and is not done here.

## 6. Licenses

- Glyph outlines are derived from the font. Use a font whose license allows embedding outlines
  in documents: SIL Open Font License fonts qualify; most commercial fonts restrict it. The
  script refuses fonts whose OS/2 `fsType` has the restricted-embedding bit and requires
  `--font-license` with the license the user states.
- Stroke data has its own license (Make Me a Hanzi data is under the Arphic Public License);
  `median_guides.py` embeds the license text the user supplies in the file.
- Text content: typeset only text the user wrote or may use. Do not reproduce copyrighted poems
  or lyrics; offer an original text instead.

## 7. Worked example: an original four-line poem

`assets/example-poem-en.txt` (original):

```
The lighthouse keeps its patient flame,
a paper boat leans into the wind,
the kettle sings the evening's name,
and every harbor lets us in.
```

`assets/example-poem.svg` is the typeset result (one paragraph, 4 `<text>` lines);
`assets/example-poem-zh.txt` is an original five-character quatrain (4 lines × 5 characters)
and `assets/example-poem-vertical.svg` its vertical typesetting. As outlines:

```bash
uv run --no-project --with fonttools==4.69.1 python -I scripts/glyph_paths.py --font MyOFLBrush.ttf \
    --font-license "OFL-1.1" --text-file assets/example-poem-zh.txt --form b --size 64 --x 700 --y 100 --out poem-brush.svg
```

## 8. Token cost

| Representation | Cost |
|---|---|
| `<text>` line | about the length of the line plus 40 tokens of attributes |
| subtitle cue | about 60 tokens of CSS plus the `<text>` |
| Latin glyph outline (Liberation Sans) | 30–520 path characters per glyph |
| CJK brush glyph outline (Ma Shan Zheng) | 1,000–3,700 path characters per glyph |
| calligraphy sample with medians and clip regions | about 8,800 tokens per character |

Prefer `<text>` unless the exact letterforms matter; prefer form B without medians unless
stroke order is needed.
