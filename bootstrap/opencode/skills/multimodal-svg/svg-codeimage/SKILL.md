---
name: svg-codeimage
description: Draw structured, editable SVG illustrations in the Qwen-SVG "CodeImage" style - every object and part in a named group (g-object / g-object-part with data-role), gradients for light and material, reusable shapes placed with <use>, integer absolute path data - and lint them. Use this skill whenever the user asks for an SVG scene, illustration, icon set or picture that should be clean, grouped, animatable or machine-editable, wants a CodeImage or Qwen-SVG style image, or wants to prepare artwork for animation, subtitles or sound in one SVG, even if they only say "draw me an SVG of ...".
---

# CodeImage: pictures as structured SVG

Qwen-SVG (QwenLM, 2026) describes SVG documents in which a model writes the picture as
grouped, named vector code. **Qwen-SVG publishes no model and no code.** This skill reproduces
the representation conventions and gives you a linter, so that the pictures you write by hand
follow them. Do not claim that a Qwen model produced the result.

Read `references/codeimage-conventions.md` before you draw: it has the group and id scheme, the
geometry rules, the light-and-material recipes and a fully worked lighthouse example
(`assets/example-lighthouse.svg`).

## Content rules

- Draw original subjects. If the user asks for a copyrighted or trademarked character, mascot
  or logo, decline to draw it and offer an original character with a similar mood (for example
  "a round blue robot cat" becomes an original round robot with its own colours and shape).
- No external resources: no remote images, fonts, scripts or stylesheets.

## Workflow

1. **Plan the scene as objects.** List objects back to front (sky, sea, rock, lighthouse …),
   their parts (tower, gallery, lantern, roof), and effects (glow, haze, reflection). Choose a
   viewBox (default `0 0 1024 576`). Decide which parts will move later and give them their own
   part group; CodeVideo needs a pivot point for each moving part.
2. **Write `<defs>` first**: gradients for each material (`r-…`), clip paths, and one
   `r-shape-…` for each repeated shape.
3. **Write the groups** in paint order:
   ```xml
   <g id="g-lighthouse" data-role="object" data-object-id="lighthouse">
     <g id="g-lighthouse-tower" data-role="part" data-object-id="lighthouse">
       <path d="M 488 196 L 536 196 L 556 430 L 468 430 Z" fill="url(#r-tower)"/>
     </g>
   </g>
   <g id="g-lantern-glow" data-role="effect"><circle cx="512" cy="172" r="70" fill="url(#r-glow)"/></g>
   ```
   Integer coordinates, absolute commands only (`M L H V Q C Z`), no arcs. Place repeats with
   `<use href="#r-shape-bird" transform="translate(x y) rotate(a) scale(s)"/>`.
4. **Lint** and fix every error:
   ```bash
   uv run --no-project python -I $SKILL/scripts/lint_codeimage.py scene.svg
   ```
   (`SKILL` is this skill's base directory.) The linter checks the id schemes, data-role values,
   data-object-id, that every `url(#…)`/`href` resolves, no script or external references, the
   absolute-command ratio (≥ 0.9), the integer ratio (≥ 0.7), depth (≤ 12) and role coverage.
5. **Render check** in Chromium (zero console errors), and the structure report:
   ```bash
   node $SKILL/../svg-codemedia-compose/scripts/render_check.cjs scene.svg
   uv run --no-project python -I $SKILL/../svg-codemedia-compose/scripts/structure_report.py scene.svg
   ```
   To look at the result, render a PNG with
   `node $SKILL/../svg-codemedia-compose/scripts/render_frames.cjs scene.svg out/ --times 0`.

## Editing an existing CodeImage

- To change one thing, edit inside its group only; the ids tell you where ("make the roof
  green" → `g-lighthouse-roof`).
- To add an object, add a new object group at the right paint depth, with its own gradients.
- To move an object, prefer changing its coordinates; if it will be animated, wrap it in the
  pivot structure from the svg-codevideo skill instead.
- After an edit, run the linter again.

## Common lint errors

| Message | Fix |
|---|---|
| `group id 'tower' should start with g-` | rename to `g-<object>-tower` and add data-role/data-object-id |
| `resource id 'skyGrad' should start with r-` | rename to `r-sky` and update every `url(#…)` |
| `url(#r-x) does not resolve` | add the gradient to `<defs>` or fix the id |
| `absolute path-command ratio … < 0.9` | rewrite relative `l`, `c`, `q` commands as absolute |
| `integer-coordinate ratio … < 0.7` | round coordinates to whole units |
| `data-role=part needs data-object-id` | add the enclosing object's id |

## Next steps

- Motion: the `svg-codevideo` skill (CSS keyframes on the part groups).
- Text, subtitles, calligraphy: `svg-codelanguage`.
- Sound and one combined file: `svg-codeaudio`, then `svg-codemedia-compose`.
