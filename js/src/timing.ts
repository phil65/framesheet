/** Duration detection and sample-time planning (port of timing.py). */

import type { AnimationTiming, DurationInfo } from "./models.js";
import { g, pyRound } from "./pyfmt.js";

export const FALLBACK_SECONDS = 3.0;
export const MAX_SECONDS = 60.0;
/** Use the LCM of loop periods only if it is at most this many times the longest period. */
export const LCM_FACTOR = 4;
/** One 60 fps frame: the last tile and the loop probe sit this far before the cycle end. */
export const EPSILON = 1 / 60;
/** Loops with more different delays are checked at this many of their restarts. */
export const MAX_SEAMS = 8;
/** Restarts this close (in seconds) to the start of the cycle count as part of it. */
export const RESTART_TOLERANCE = 0.0005;

/** Normalise raw runtime output (`window.__framesheet.timings()`) to full records. */
export function parseTimings(raw: unknown[]): AnimationTiming[] {
  return raw.map((item) => {
    const r = item as Record<string, unknown>;
    return {
      kind: r.kind as AnimationTiming["kind"],
      target: (r.target as string | null | undefined) ?? null,
      name: (r.name as string | null | undefined) ?? null,
      start: Number(r.start),
      duration: Number(r.duration),
      iterations: r.iterations == null ? null : Number(r.iterations),
      direction: (r.direction as string | undefined) ?? "normal",
      period: Number(r.period),
      end: r.end == null ? null : Number(r.end),
      transform_box: (r.transform_box as string | null | undefined) ?? null,
    };
  });
}

function gcd(a: number, b: number): number {
  while (b) [a, b] = [b, a % b];
  return a;
}

function lcm(periods: number[]): number {
  if (periods.length === 1) return periods[0];
  const ticks = periods.map((p) => Math.max(1, pyRound(p * 1000))); // 1 ms resolution
  const limit = MAX_SECONDS * 1000;
  let cur = ticks[0];
  for (let i = 1; i < ticks.length; i++) {
    cur = (cur / gcd(cur, ticks[i])) * ticks[i];
    if (cur > limit) return Number.POSITIVE_INFINITY;
  }
  return cur / 1000;
}

/** A time at which a loop starts over: `end` -> `start` should look like one step. */
export interface Seam {
  end: number;
  start: number;
  step: number;
}

/** Where to measure the loop seams (or why no complete cycle can be checked). */
export interface LoopProbe {
  seams: Seam[];
  skipReason: string | null;
}

/**
 * The seams of one cycle, after all delays and finite animations (the page repeats then).
 *
 * Every loop can jump only where it starts over itself. With different delays, or after an
 * intro, that is not where the cycle starts, so each of these times gets a probe.
 */
export function loopProbe(animations: AnimationTiming[], info: DurationInfo): LoopProbe {
  const skip = (skipReason: string): LoopProbe => ({ seams: [], skipReason });
  if (info.method === "fallback") return skip("cycle length unknown (JS-driven); pass --duration");
  if (!info.looping) return skip("finite animation (does not repeat)");
  if (info.method === "override") {
    const eps = epsilon(info.seconds);
    return { seams: [{ end: pyRound(info.seconds - eps, 4), start: 0, step: pyRound(eps, 4) }], skipReason: null };
  }
  const infinite = animations.filter((a) => a.iterations === null && a.period > 0);
  const periods = [...new Set(infinite.map((a) => pyRound(a.period, 3)))].sort((a, b) => a - b);
  const cycle = periods.length ? lcm(periods) : 0;
  const ends = animations.filter((a) => a.iterations !== null).map((a) => a.end ?? 0);
  const start = Math.max(0, ...infinite.map((a) => a.start), ...ends);
  if (cycle <= 0) return skip("zero-length loop");
  if (periods.length > 1 && (cycle > LCM_FACTOR * periods[periods.length - 1] || cycle > MAX_SECONDS)) {
    return skip("multiple loop periods without a short common multiple");
  }
  if (start + cycle > MAX_SECONDS) return skip(`no complete cycle within ${g(MAX_SECONDS)}s`);
  const eps = epsilon(cycle);
  const seams = restarts(infinite, start, cycle, eps).map((offset): Seam => {
    // At the end of the cycle the frame at its start is the same. Elsewhere it's taken
    // 0.1 ms late: a rounded time may otherwise be just before the restart.
    const first = offset === cycle ? start : start + offset + 0.0001;
    return { end: pyRound(start + offset - eps, 4), start: pyRound(first, 4), step: pyRound(first + eps, 4) };
  });
  return { seams, skipReason: null };
}

/** Seconds after `start` at which loops start over, at most `MAX_SEAMS` of them. */
function restarts(infinite: AnimationTiming[], start: number, cycle: number, eps: number): number[] {
  const offsets = new Set<number>();
  for (const a of infinite) {
    const elapsed = (start - a.start) % a.period;
    let offset = a.period - elapsed;
    if (Math.min(elapsed, offset) < RESTART_TOLERANCE) offset = cycle;
    else if (offset < eps) offset += a.period; // the frame before it would be before `start`
    offsets.add(pyRound(offset, 4));
  }
  const out = [...offsets].sort((a, b) => a - b);
  if (out.length <= MAX_SEAMS) return out;
  return Array.from({ length: MAX_SEAMS }, (_, i) => out[Math.floor((i * out.length) / MAX_SEAMS)]);
}

/**
 * Pick the time span to sample.
 *
 * - Infinite animations contribute their loop period (`duration`, doubled for
 *   `alternate`). Several periods are combined with their least common multiple if that
 *   stays reasonable, otherwise the longest period wins.
 * - A positive start (`begin`/`delay`) of a looping animation is added, so the warm-up
 *   before the first iteration is visible.
 * - Finite animations contribute their end time (delay + duration x iterations).
 */
export function detectDuration(animations: AnimationTiming[], override?: number | null): DurationInfo {
  const infinite = animations.filter((a) => a.iterations === null);
  const finite = animations.filter((a) => a.iterations !== null && a.end !== null);
  const looping = infinite.length > 0;
  if (override != null) {
    return {
      seconds: override,
      method: "override",
      looping,
      detail: `--duration ${g(override)}s`,
      animations,
    };
  }
  if (animations.length === 0) {
    return {
      seconds: FALLBACK_SECONDS,
      method: "fallback",
      looping: false,
      detail:
        `no SMIL/CSS/Web Animations found; sampled the ${g(FALLBACK_SECONDS)}s ` +
        "fallback (pass --duration for JS-driven animation)",
      animations: [],
    };
  }
  const parts: string[] = [];
  let seconds = 0;
  if (infinite.length) {
    const periods = [...new Set(infinite.map((a) => pyRound(a.period, 3)))].sort((a, b) => a - b);
    let cycle = lcm(periods);
    const longest = periods[periods.length - 1];
    const list = periods.map((p) => `${g(p)}s`).join(", ");
    if (periods.length === 1) {
      parts.push(`loop period ${g(periods[0])}s`);
    } else if (cycle <= LCM_FACTOR * longest && cycle <= MAX_SECONDS) {
      parts.push(`LCM of loop periods ${list}`);
    } else {
      cycle = longest;
      parts.push(`longest of loop periods ${list} (no short common multiple)`);
    }
    seconds = cycle;
    const warmup = Math.max(Math.max(...infinite.map((a) => a.start)), 0);
    if (warmup > 0) {
      seconds = Math.max(seconds, warmup + cycle);
      parts.push(`+ ${g(warmup)}s positive begin/delay before the first loop`);
    }
  }
  if (finite.length) {
    const lastEnd = Math.max(...finite.map((a) => a.end ?? 0));
    if (lastEnd > seconds) {
      seconds = lastEnd;
      parts.push(`finite animations end at ${g(lastEnd)}s`);
    }
  }
  const kinds = [...new Set(animations.map((a) => a.kind))].sort();
  let detail = `${parts.join("; ")} (${animations.length} animation(s): ${kinds.join(", ")})`;
  if (seconds > MAX_SECONDS) {
    detail += `; capped at ${g(MAX_SECONDS)}s`;
    seconds = MAX_SECONDS;
  }
  if (seconds <= 0) {
    seconds = FALLBACK_SECONDS;
    detail += `; zero-length, using ${g(FALLBACK_SECONDS)}s`;
  }
  return { seconds: pyRound(seconds, 3), method: "detected", looping, detail, animations };
}

/** The probe offset for loop checks: one 60 fps frame, or 1% of very short cycles. */
export function epsilon(duration: number): number {
  return Math.min(EPSILON, duration / 100);
}

/**
 * Evenly spaced times over `[0, duration]`. The last sample is one 60 fps frame *before*
 * the end: at exactly `t=end` an infinite animation has already wrapped to its first
 * frame, which would make every loop look seamless.
 */
export function sampleTimes(duration: number, frames: number): number[] {
  if (frames < 2) return [0];
  const times = Array.from({ length: frames }, (_, i) => pyRound((duration * i) / (frames - 1), 4));
  times[times.length - 1] = pyRound(duration - epsilon(duration), 4);
  return times;
}
