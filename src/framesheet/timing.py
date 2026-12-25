"""Duration detection and sample-time planning."""

from dataclasses import dataclass
from functools import reduce
import math
from typing import Any

from framesheet.models import AnimationTiming, DurationInfo


FALLBACK_SECONDS = 3.0
MAX_SECONDS = 60.0
LCM_FACTOR = 4
"""Use the LCM of loop periods only if it is at most this many times the longest period."""
EPSILON = 1 / 60
"""One 60 fps frame: the last tile and the loop probe sit this far before the cycle end."""


def parse_timings(raw: list[dict[str, Any]]) -> list[AnimationTiming]:
    return [AnimationTiming.model_validate(item) for item in raw]


def _lcm(periods: list[float]) -> float:
    if len(periods) == 1:
        return periods[0]
    ticks = [max(1, round(p * 1000)) for p in periods]  # 1 ms resolution
    return reduce(math.lcm, ticks) / 1000


@dataclass(frozen=True)
class LoopProbe:
    """Where to measure the loop seam (or why no complete cycle can be checked)."""

    start: float | None = None
    step: float | None = None
    end: float | None = None
    skip_reason: str | None = None


def loop_probe(animations: list[AnimationTiming], info: DurationInfo) -> LoopProbe:
    """Return the steady-state repeating cycle ``[start, start + cycle]`` for loop checking."""
    if not info.looping:
        return LoopProbe(skip_reason="finite animation (does not repeat)")
    if info.method == "fallback":
        return LoopProbe(skip_reason="cycle length unknown (JS-driven); pass --duration")
    if info.method == "override":
        eps = epsilon(info.seconds)
        return LoopProbe(start=0.0, step=round(eps, 4), end=round(info.seconds - eps, 4))
    infinite = [a for a in animations if a.iterations is None]
    periods = sorted({round(a.period, 3) for a in infinite})
    cycle = _lcm(periods) if periods else 0.0
    finite = [a for a in animations if a.iterations is not None and a.end is not None]
    start = max(
        0.0,
        max((a.start for a in infinite), default=0.0),
        max((a.end or 0.0 for a in finite), default=0.0),
    )
    skip: str | None = None
    if not periods:
        skip = "finite animation (does not repeat)"
    elif len(periods) > 1 and (cycle > LCM_FACTOR * periods[-1] or cycle > MAX_SECONDS):
        skip = "multiple loop periods without a short common multiple"
    elif start + cycle > MAX_SECONDS:
        skip = f"cycle exceeds {MAX_SECONDS:g}s cap"
    if skip is not None:
        return LoopProbe(skip_reason=skip)
    eps = epsilon(cycle)
    return LoopProbe(
        start=round(start, 4),
        step=round(start + eps, 4),
        end=round(start + cycle - eps, 4),
    )


def detect_duration(
    animations: list[AnimationTiming], override: float | None = None
) -> DurationInfo:
    """Pick the time span to sample.

    * Infinite animations contribute their loop period (``duration``, doubled for
      ``alternate``). Several periods are combined with their least common multiple if
      that stays reasonable, otherwise the longest period wins.
    * A positive start (``begin``/``delay``) of a looping animation is added, so the
      warm-up before the first iteration is visible.
    * Finite animations contribute their end time (delay + duration x iterations).
    """
    infinite = [a for a in animations if a.iterations is None]
    finite = [a for a in animations if a.iterations is not None and a.end is not None]
    looping = bool(infinite)
    if override is not None:
        return DurationInfo(
            seconds=override,
            method="override",
            looping=looping,
            detail=f"--duration {override:g}s",
            animations=animations,
        )
    if not animations:
        return DurationInfo(
            seconds=FALLBACK_SECONDS,
            method="fallback",
            looping=False,
            detail=f"no SMIL/CSS/Web Animations found; sampled the {FALLBACK_SECONDS:g}s "
            "fallback (pass --duration for JS-driven animation)",
        )
    parts: list[str] = []
    seconds = 0.0
    if infinite:
        periods = sorted({round(a.period, 3) for a in infinite})
        cycle = _lcm(periods)
        if len(periods) == 1:
            parts.append(f"loop period {periods[0]:g}s")
        elif cycle <= LCM_FACTOR * periods[-1] and cycle <= MAX_SECONDS:
            parts.append(f"LCM of loop periods {', '.join(f'{p:g}s' for p in periods)}")
        else:
            cycle = periods[-1]
            parts.append(
                f"longest of loop periods {', '.join(f'{p:g}s' for p in periods)} "
                "(no short common multiple)"
            )
        seconds = cycle
        warmup = max(max(a.start for a in infinite), 0.0)
        if warmup > 0:
            seconds = max(seconds, warmup + cycle)
            parts.append(f"+ {warmup:g}s positive begin/delay before the first loop")
    if finite:
        last_end = max(a.end or 0.0 for a in finite)
        if last_end > seconds:
            seconds = last_end
            parts.append(f"finite animations end at {last_end:g}s")
    kinds = sorted({a.kind for a in animations})
    detail = f"{'; '.join(parts)} ({len(animations)} animation(s): {', '.join(kinds)})"
    if seconds > MAX_SECONDS:
        detail += f"; capped at {MAX_SECONDS:g}s"
        seconds = MAX_SECONDS
    if seconds <= 0:
        seconds = FALLBACK_SECONDS
        detail += f"; zero-length, using {FALLBACK_SECONDS:g}s"
    return DurationInfo(
        seconds=round(seconds, 3),
        method="detected",
        looping=looping,
        detail=detail,
        animations=animations,
    )


def sample_times(duration: float, frames: int) -> list[float]:
    """Evenly spaced times over ``[0, duration]``.

    The last sample is taken one 60 fps frame *before* the end: at exactly ``t=end`` an
    infinite animation has already wrapped to its first frame, which would make every
    loop look seamless.
    """
    if frames < 2:  # noqa: PLR2004
        return [0.0]
    times = [round(duration * i / (frames - 1), 4) for i in range(frames)]
    times[-1] = round(duration - epsilon(duration), 4)
    return times


def epsilon(duration: float) -> float:
    """The probe offset for loop checks: one 60 fps frame, or 1% of very short cycles."""
    return min(EPSILON, duration / 100)
