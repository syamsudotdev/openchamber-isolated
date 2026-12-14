# CodeImage conventions

CodeImage is the picture layer of a Qwen-SVG document: plain SVG that a language model can read
and edit object by object. The rules below come from the Qwen-SVG technical report (pages 5–6
and 11–12) and from structure statistics of the published sample images (numbers only).
`scripts/lint_codeimage.py` checks them.

## Contents
1. Document
2. Groups: objects, parts, effects
3. Resources and reuse
4. Geometry
5. Light and material
6. Worked example: a lighthouse at dusk
7. Measured ranges

## 1. Document

- Root `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 W H">`. The samples use
  512×288, 1024×683, 1316×720 and 436×454; 1024×576 (16:9) is a good default.
- A `<title>` that names the scene helps both readers and models.
- Paint order is document order: background objects first, foreground last, effects (glow,
  shadow, haze) where they must overlap.
- No `<script>`, no `<foreignObject>`, no external URLs, no `<image>` with a remote href. Motion,
  text and sound are added by the other Code* skills.

## 2. Groups: objects, parts, effects

| Group | id | Attributes |
|---|---|---|
| object | `g-<object>` | `data-role="object" data-object-id="<object>"` |
| part | `g-<object>-<part>` | `data-role="part" data-object-id="<object>"` (the enclosing object's id) |
| effect | `g-<name>` | `data-role="effect"` (light, glow, atmosphere, shadow, reflection) |

- One object = one thing a person would name ("lighthouse", "rock", "boat"). Parts are the
  pieces you would edit or animate separately ("lantern", "roof", "sail").
- Names are lowercase with hyphens. Every drawable element sits inside some role group.
- Keep nesting shallow: object › part › shapes, plus at most a clip group. Samples have depth 5–11.

## 3. Resources and reuse

- Gradients, clip paths, masks, patterns, filters and reusable shapes live in `<defs>` with ids
  that start with `r-` (`r-sky`, `r-glow`, `r-clip-tower`, `r-shape-wave`).
- A shape that repeats (leaves, birds, waves, windows) is defined once as `r-shape-<name>` and
  placed with `<use href="#r-shape-<name>" transform="translate(x y) rotate(a) scale(s)"/>`.
  Use `href`, not `xlink:href`. Every `url(#…)` and `href="#…"` must resolve.

## 4. Geometry

- Integer coordinates. Absolute path commands `M L H V Q C Z` (no lowercase relative commands,
  no arcs `A`; approximate arcs with `Q`/`C`). Basic shapes (`rect`, `circle`, `ellipse`) are fine.
- Gradient attributes (`offset`, `x1` 0–1, `stop-opacity`) are fractions; that is normal and
  counts against the integer ratio only a little.
- Draw each object around its real position; reserve `transform` for `<use>` placement and for
  the pivot groups that CodeVideo needs.

## 5. Light and material

- Light direction: a `linearGradient` across a cylinder (dark–light–dark) reads as round; across
  the sky top to bottom it reads as dusk or noon.
- Glow: a `radialGradient` whose last stop has `stop-opacity="0"`, in an effect group.
- Glass and water: gradient stops with `stop-opacity` 0.6–0.95 over a darker shape.
- Shadows and reflections: a dark or light shape with `fill-opacity` 0.2–0.5 in an effect group.

## 6. Worked example: a lighthouse at dusk

`assets/example-lighthouse.svg` (original artwork, 7.5 KB) shows every rule. Its outline:

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 576">
  <title>A striped lighthouse on a dark rock at dusk, …</title>
  <defs>
    <linearGradient id="r-sky" x1="0" y1="0" x2="0" y2="1">…</linearGradient>
    <linearGradient id="r-tower" x1="0" y1="0" x2="1" y2="0">…</linearGradient>   <!-- round tower -->
    <radialGradient id="r-glow" cx="0.5" cy="0.5" r="0.5">…</radialGradient>       <!-- lantern light -->
    <clipPath id="r-clip-tower"><path d="M 488 196 L 536 196 L 556 430 L 468 430 Z"/></clipPath>
    <path id="r-shape-bird" d="M 0 0 Q 8 -8 16 0 Q 24 -8 32 0 Q 24 -4 16 4 Q 8 -4 0 0 Z"/>
  </defs>
  <g id="g-sky" data-role="object" data-object-id="sky">…</g>
  <g id="g-sunset-haze" data-role="effect">…</g>
  <g id="g-birds" data-role="object" data-object-id="birds">
    <use href="#r-shape-bird" transform="translate(180 110) rotate(-6) scale(1)"/> …
  </g>
  <g id="g-sea" data-role="object" data-object-id="sea">
    <g id="g-sea-water" data-role="part" data-object-id="sea">…</g>
    <g id="g-sea-waves" data-role="part" data-object-id="sea">…</g>
  </g>
  <g id="g-rock" data-role="object" data-object-id="rock">…</g>
  <g id="g-lighthouse" data-role="object" data-object-id="lighthouse">
    <g id="g-lighthouse-tower" data-role="part" data-object-id="lighthouse">
      <path d="M 488 196 L 536 196 L 556 430 L 468 430 Z" fill="url(#r-tower)"/>
      <g clip-path="url(#r-clip-tower)">…stripes…</g>
    </g>
    <g id="g-lighthouse-gallery" …/> <g id="g-lighthouse-lantern" …/> <g id="g-lighthouse-roof" …/>
  </g>
  <g id="g-lantern-glow" data-role="effect"><circle cx="512" cy="172" r="70" fill="url(#r-glow)"/></g>
  <g id="g-reflection" data-role="effect">…</g>
</svg>
```

Lint result: 0 errors, 0 warnings; 5 objects, 8 parts, 4 effects; absolute ratio 1.0; integer
ratio 0.98; depth 5.

## 7. Measured ranges (published samples, numbers only)

| Measure | Samples | Lint threshold |
|---|---|---|
| nesting depth | 5–11 | ≤ 12 |
| absolute path-command ratio | 0.938–1.0 | ≥ 0.9 |
| decimal numbers in geometry | 0 % | integer ratio ≥ 0.7 |
| data-role values | object, part, effect | same |
| `<use>` copies | 42–52 in two samples | — |
