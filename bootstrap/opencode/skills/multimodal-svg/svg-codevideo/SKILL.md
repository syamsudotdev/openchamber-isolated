---
name: svg-codevideo
description: Animate a structured SVG in the Qwen-SVG "CodeVideo" style - CSS @keyframes named kf_*, one shared duration, linear or steps(1,end) timing, a pivot pattern for rotating parts - generated from a timed pose track in seconds and linted. Use this skill whenever the user wants an animated SVG, a short SVG video or loop-free motion clip, moving parts in an illustration (a boat that sails, a lid that rattles, a character that waves), keyframes for SVG groups, or motion that must stay in sync with sound or subtitles, even if they just say "make this SVG move".
---

# CodeVideo: motion as SVG keyframes

Qwen-SVG (QwenLM, 2026) writes motion as CSS keyframes on the named groups of a CodeImage.
**Qwen-SVG publishes no model and no code.** This skill reproduces the motion conventions and
gives you a generator and a linter, so that the timing is exact and the file follows the
format. Do not claim that a Qwen model produced the result.

Read `references/codevideo-conventions.md` first: it explains the shared timeline, the keyframe
format, the pivot pattern, the motion types, the pose-track JSON and a worked paper-boat
example (`assets/example-paper-boat.svg`).

## Content rules

- Animate original subjects only. If the user wants a copyrighted character animated, decline
  that part and offer an original character instead.
- Motion should stay inside the viewBox for the whole duration and end in a sensible pose,
  because `fill: both` keeps the last frame on screen.

## Workflow

1. **Start from a CodeImage** (see the svg-codeimage skill). Every moving part needs the pivot
   structure: an outer `<g transform="translate(px py)">` at the pivot point and an inner
   `<g class="<id>-motion joint">` whose content is drawn around (0,0). Add
   `.joint{transform-origin:0px 0px;transform-box:view-box}` to the `<style>` (the generator adds
   it when it is missing). Restructure the artwork first if the part is not drawn this way.
2. **Write a pose track** (JSON, times in seconds). One track per moving part; the track id
   matches the class prefix (`boat` → `.boat-motion`). Plan the story in time: when it starts,
   holds, overshoots and settles. A hold is two keys with the same value. A pose switch is an
   opacity track with `"timing": "steps(1,end)"` on each of two sibling groups.
3. **Generate the CSS** into the SVG:
   ```bash
   uv run --no-project python -I $SKILL/scripts/keyframes_from_track.py track.json \
       --svg base.svg --out animated.svg          # add --duration T to rescale to a new length
   ```
   (`SKILL` is this skill's base directory.) It writes `@keyframes kf_<id>` with percentages of
   T (≤ 4 decimals), comma-joined holds, and `.<id>-motion{animation:kf_<id> Ts linear 1 both}`.
   With `--css out.css` it writes the CSS only.
4. **Lint**:
   ```bash
   uv run --no-project python -I $SKILL/scripts/lint_codevideo.py animated.svg [--duration T]
   uv run --no-project python -I $SKILL/../svg-codeimage/scripts/lint_codeimage.py animated.svg
   ```
   It fails on a missing `@keyframes`, different durations, timing other than `linear` or
   `steps(1,end)`, fill other than `both`/`forwards`, repeat counts other than 1, and a rotating
   or scaling group without the pivot pattern. It warns on CSS `d: path()` (Safari does not
   animate it) and on names without `kf_`.
5. **Check frames at exact times** (pixels are rendered with paused, seeked animations, so two
   renders at the same time are identical):
   ```bash
   node $SKILL/../svg-codemedia-compose/scripts/render_check.cjs animated.svg
   node $SKILL/../svg-codemedia-compose/scripts/render_frames.cjs animated.svg frames/ --times 0,1,2,3.95
   node $SKILL/../svg-codemedia-compose/scripts/render_frames.cjs --compare frames/animated-t0.png frames/animated-t2000.png
   ```
   A share of different pixels near 0 between t = 0 and T/2 means nothing moves.

## Writing keyframes by hand

When you edit CSS directly instead of using a track:

- Percent = t / T × 100, at most 4 decimals (1 s of 3 s → `33.3333%`).
- Keep the function list identical in every stop: `translate(Xpx,Ypx) rotate(Rdeg) scale(S)`.
- Put the animation on the inner `joint` group, never on a group that has a `transform`
  attribute you want to keep.
- Every animation in the file uses the same T; extend a short motion with a hold to the end
  rather than giving it a shorter duration.
- SMIL (`<animateTransform … dur="Ts" fill="freeze">`) is allowed with the same T, but CSS is the
  default because the published samples use CSS only and `document.getAnimations()` can seek it.

## Sync with sound and subtitles

Use the audio duration as T (`--duration` rescales a track). The svg-codemedia-compose skill
sets every duration to the audio duration and attaches the player, which drives all
animations from the audio clock.
