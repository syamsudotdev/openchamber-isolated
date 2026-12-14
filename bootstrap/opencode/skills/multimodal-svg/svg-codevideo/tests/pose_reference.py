"""Independent reference interpolator for the pose-track format.

This is a deliberately simple, literal test oracle for rules 1-6 of
``pose-track.md``.  It uses only the standard library.

Interface
---------
``pose_at(doc, track_id, t)`` -> dict with keys

* ``translate`` -- ``[x, y]``
* ``rotate``    -- degrees
* ``scale``     -- ``[sx, sy]``
* ``opacity``   -- value, or ``None`` for a transform track
* ``matrix``    -- ``[a, b, c, d, e, f]``, or ``None`` for an opacity track

CLI: ``pose_reference.py <track.json> <t1> [<t2> ...]`` prints one JSON
object per line, ``{"t": t, "id": track_id, ...pose}``, for every track
and every time.

Choices where the spec is silent
--------------------------------
1.  For an opacity track, ``translate`` is ``[0, 0]``, ``rotate`` is 0
    and ``scale`` is ``[1, 1]``; ``matrix`` is ``None``.
2.  A key of an opacity track with no ``opacity`` field is an error.
3.  A track that mixes transform fields and ``opacity`` is an error.
4.  The output order is track-major: every time is printed for one track
    before the next track starts.
"""

from __future__ import annotations

import json
import math
import sys

_TRANSFORM_FIELDS = ("translate", "rotate", "scale")


def _scale_pair(value):
    if isinstance(value, (list, tuple)):
        if len(value) != 2:
            raise ValueError("scale must be a number or [sx, sy]")
        return float(value[0]), float(value[1])
    number = float(value)
    return number, number


def _transform_values(key):
    translate = key.get("translate", [0, 0])
    if not isinstance(translate, (list, tuple)) or len(translate) != 2:
        raise ValueError("translate must be [x, y]")
    x = float(translate[0])
    y = float(translate[1])
    rotate = float(key.get("rotate", 0))
    sx, sy = _scale_pair(key.get("scale", 1))
    return x, y, rotate, sx, sy


def _kind(track):
    has_transform = any(
        any(field in key for field in _TRANSFORM_FIELDS) for key in track["keys"]
    )
    has_opacity = any("opacity" in key for key in track["keys"])
    if has_transform and has_opacity:
        raise ValueError("track %r mixes transform and opacity fields" % (track["id"],))
    if has_opacity:
        return "opacity"
    if has_transform:
        return "transform"
    raise ValueError("track %r has no transform or opacity fields" % (track["id"],))


def _check_times(track, duration):
    times = [float(key["t"]) for key in track["keys"]]
    if not times:
        raise ValueError("track %r has no keys" % (track["id"],))
    for time in times:
        if not 0.0 <= time <= duration:
            raise ValueError("key time %r is outside 0..%r" % (time, duration))
    for index in range(len(times) - 1):
        if times[index] >= times[index + 1]:
            raise ValueError("key times in track %r are not strictly increasing"
                             % (track["id"],))
    return times


def _interval(times, t):
    """Return (i, fraction) with times[i] <= t < times[i+1]."""
    if t <= times[0]:
        return 0, 0.0
    if t >= times[-1]:
        return len(times) - 1, 0.0
    for index in range(len(times) - 1):
        if times[index] <= t < times[index + 1]:
            span = times[index + 1] - times[index]
            return index, (t - times[index]) / span
    return len(times) - 1, 0.0


def _matrix(x, y, rotate, sx, sy):
    radians = math.radians(rotate)
    cos = math.cos(radians)
    sin = math.sin(radians)
    return [sx * cos, sx * sin, -sy * sin, sy * cos, x, y]


def pose_at(doc: dict, track_id: str, t: float) -> dict:
    """Return the pose of ``track_id`` at time ``t``."""
    duration = float(doc["duration"])
    if not duration > 0.0:
        raise ValueError("duration must be greater than 0")
    track = None
    for candidate in doc["tracks"]:
        if candidate["id"] == track_id:
            track = candidate
            break
    if track is None:
        raise ValueError("no track with id %r" % (track_id,))

    timing = track.get("timing", "linear")
    if timing not in ("linear", "steps(1,end)"):
        raise ValueError("unknown timing %r" % (timing,))
    kind = _kind(track)
    times = _check_times(track, duration)
    keys = track["keys"]
    t = float(t)
    index, fraction = _interval(times, t)
    if timing == "steps(1,end)":
        fraction = 0.0

    if kind == "opacity":
        if "opacity" not in keys[index]:
            raise ValueError("opacity key at t=%r has no opacity" % (keys[index]["t"],))
        value0 = float(keys[index]["opacity"])
        if timing == "linear" and fraction:
            if "opacity" not in keys[index + 1]:
                raise ValueError("opacity key at t=%r has no opacity"
                                 % (keys[index + 1]["t"],))
            value1 = float(keys[index + 1]["opacity"])
            opacity = value0 + (value1 - value0) * fraction
        else:
            opacity = value0
        return {
            "translate": [0.0, 0.0],
            "rotate": 0.0,
            "scale": [1.0, 1.0],
            "opacity": opacity,
            "matrix": None,
        }

    values0 = _transform_values(keys[index])
    if timing == "linear" and fraction:
        values1 = _transform_values(keys[index + 1])
        values = [
            value0 + (value1 - value0) * fraction
            for value0, value1 in zip(values0, values1)
        ]
    else:
        values = list(values0)
    x, y, rotate, sx, sy = values
    return {
        "translate": [x, y],
        "rotate": rotate,
        "scale": [sx, sy],
        "opacity": None,
        "matrix": _matrix(x, y, rotate, sx, sy),
    }


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) < 2:
        sys.stderr.write("usage: pose_reference.py <track.json> <t1> [<t2> ...]\n")
        return 2
    with open(argv[0], "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    times = [float(value) for value in argv[1:]]
    for track in doc["tracks"]:
        for time in times:
            record = {"t": time, "id": track["id"]}
            record.update(pose_at(doc, track["id"], time))
            print(json.dumps(record))
    return 0


if __name__ == "__main__":
    sys.exit(main())
