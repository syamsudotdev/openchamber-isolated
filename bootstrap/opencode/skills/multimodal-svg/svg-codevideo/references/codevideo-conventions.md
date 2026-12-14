# CodeVideo conventions

CodeVideo is the motion layer of a Qwen-SVG document: CSS `@keyframes` (or SMIL) that move or
switch the groups of a CodeImage. Sources: the Qwen-SVG technical report (pages 2, 5–7, 13–17)
and structure statistics of the two published animated samples (numbers only).
`scripts/lint_codevideo.py` checks the rules; `scripts/keyframes_from_track.py` writes them.

## Contents
1. One timeline
2. Keyframes
3. Pivot pattern
4. Motion types
5. Pose track (input of keyframes_from_track.py)
6. Worked example: a paper boat crossing a pond
7. Browser support

## 1. One timeline

- Every animation in a file has the same duration T, plays once and keeps its end state:
  `animation: kf_<name> <T>s linear 1 both` (or `forwards`). The samples use T = 5 s and 4.4 s,
  all animations equal.
- Timing is `linear` for motion and `steps(1,end)` for switches (visibility, pose swaps,
  subtitles). Easing is written as extra keyframes, not as `ease-in-out`, so that a model reads
  every position directly.
- When the file also has sound, T equals the audio duration and the audio clock drives all
  animations (see the svg-codemedia-compose skill).

## 2. Keyframes

- Names start with `kf_` (`kf_boat`, `kf_sail`, `kf_lid`); the rule that applies them uses a
  class that describes the moving thing (`.boat-motion`).
- Stops are percentages of T with at most 4 decimals: 1.5 s of 4 s → `37.5%`.
- Holds are comma-joined stops with the same value: `25%,40%{transform:…}` keeps a pose from
  1.0 s to 1.6 s.
- Always write the same function list in every stop of one keyframes block
  (`translate(…) rotate(…) scale(…)`), so that the browser interpolates each number linearly.

## 3. Pivot pattern

Rotation and scaling need a fixed pivot. Use two nested groups:

```xml
<style>.joint{transform-origin:0px 0px;transform-box:view-box}</style>
<g id="g-boat-sail" data-role="part" data-object-id="boat" transform="translate(0 -30)">  <!-- pivot -->
  <g class="sail-motion joint">                                                            <!-- animated -->
    … sail drawn so that its foot is at (0,0) …
  </g>
</g>
```

The outer `translate` puts the pivot in place; the inner group's animated `transform` then
rotates around its local (0,0). Do not put the animation on the outer group: the CSS transform
would replace its `translate` attribute.

## 4. Motion types

| Motion | How |
|---|---|
| move, bob, travel | `translate` keyframes on the inner group |
| swing, tilt, nod | `rotate` keyframes around the pivot |
| grow, squash, breathe | `scale` keyframes (number or `sx,sy`) |
| pose switch (open/closed eye, two arm poses) | two sibling groups with opacity keyframes and `steps(1,end)` |
| camera move | one top-level group around the whole scene with `translate`/`scale` keyframes |
| shape morph | CSS `d: path('…')` keyframes; same command list in every stop; **not supported in Safari** |
| SMIL alternative | `<animateTransform attributeName="transform" type="rotate" dur="4s" fill="freeze" …/>` with the same T |

## 5. Pose track

`keyframes_from_track.py` reads JSON with times in seconds:

```json
{"duration": 4.0, "tracks": [
  {"id": "boat", "timing": "linear", "keys": [{"t": 0, "translate": [0, 0]}, {"t": 1.0, "translate": [180, -6]}]},
  {"id": "sail", "keys": [{"t": 0, "rotate": -6}, {"t": 1.0, "rotate": 6}, {"t": 1.6, "rotate": 6}]},
  {"id": "lamp", "timing": "steps(1,end)", "keys": [{"t": 0, "opacity": 0}, {"t": 2.5, "opacity": 1}]}]}
```

- Key fields: `t` (strictly increasing, 0 ≤ t ≤ duration), `translate` [x, y] px, `rotate`
  degrees, `scale` (number or [sx, sy]), or `opacity` (0–1). A missing transform field takes its
  default (translate [0,0], rotate 0, scale 1); it does not inherit from the previous key.
- Before the first key the first value holds; after the last key the last value holds.
- Between keys every number is interpolated linearly (`linear`) or holds until the next key
  (`steps(1,end)`). Rotation interpolates the degree number (0 → 350 turns through 175).
- Matrix at time t: Translate(x, y) · Rotate(r) · Scale(sx, sy).
- Track `id` must match the class prefix: track `boat` animates `.boat-motion`.

## 6. Worked example: a paper boat crossing a pond

`assets/paper-boat-base.svg` (original artwork) + `assets/paper-boat.track.json` →
`assets/example-paper-boat.svg`:

```bash
uv run --no-project python -I scripts/keyframes_from_track.py assets/paper-boat.track.json \
    --svg assets/paper-boat-base.svg --out assets/example-paper-boat.svg
```

Generated CSS (excerpt):

```css
.joint{transform-origin:0px 0px;transform-box:view-box}
@keyframes kf_boat{0%{transform:translate(0px,0px) rotate(0deg) scale(1)}25%{transform:translate(180px,-6px) rotate(0deg) scale(1)}…100%{transform:translate(700px,0px) rotate(0deg) scale(1)}}
.boat-motion{animation:kf_boat 4s linear 1 both}
@keyframes kf_sail{0%{…rotate(-6deg)…}25%,40%{…rotate(6deg)…}70%{…rotate(-6deg)…}100%{…rotate(0deg)…}}
.sail-motion{animation:kf_sail 4s linear 1 both}
```

The sail group sits inside the boat's animated group, so it travels with the boat and swings
around its own foot. Lint: 0 errors, 2 pivots, one duration (4 s).

## 7. Browser support (MDN browser-compat-data, December 2026)

| Feature | Chrome | Firefox | Safari |
|---|---|---|---|
| CSS animations on SVG groups | yes | yes | yes |
| `transform-box: view-box` | 64 | 55 | 11 |
| `document.getAnimations()` | 84 | 75 | 14 |
| CSS `d: path()` (shape morph) | 52 | 97 | not supported (27.2) |
| SMIL `setCurrentTime`, `pauseAnimations` | yes | yes | yes |

`document.getAnimations()` does not return SMIL animations; the player seeks those with
`setCurrentTime` instead.
