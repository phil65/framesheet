// Pure logic: Python-compatible formatting, duration detection, layout (no browser).
import { describe, expect, it } from "vitest";
import { checkParked, Geometry } from "../src/analysis.js";
import { autoTile, defaultColumns, sheetLayout } from "../src/compose.js";
import type { AnimationTiming } from "../src/models.js";
import { fixed, g, pct, pyRound } from "../src/pyfmt.js";
import { looksLikeSvg, parseSize, svgSize } from "../src/sources.js";
import { detectDuration, FALLBACK_SECONDS, loopProbe, MAX_SEAMS, sampleTimes } from "../src/timing.js";

function anim(
  duration: number,
  { start = 0, iterations = null as number | null, alternate = false } = {},
): AnimationTiming {
  return {
    kind: "css-animation",
    target: null,
    name: null,
    start,
    duration,
    iterations,
    direction: alternate ? "alternate" : "normal",
    period: duration * (alternate ? 2 : 1),
    end: iterations === null ? null : start + duration * iterations,
    transform_box: null,
  };
}

describe("python formatting", () => {
  it("rounds half to even on the exact value", () => {
    expect(pyRound(0.125, 2)).toBe(0.12);
    expect(pyRound(0.375, 2)).toBe(0.38);
    expect(pyRound(2.5)).toBe(2);
    expect(pyRound(3.5)).toBe(4);
    expect(pyRound(2.675, 2)).toBe(2.67); // binary value is below the tie
    expect(pyRound(1 / 3, 4)).toBe(0.3333);
    expect(pyRound(-0.0001, 2)).toBe(0);
  });
  it("formats like f-strings", () => {
    expect(fixed(0.125, 2)).toBe("0.12");
    expect(fixed(2.9833, 2)).toBe("2.98");
    expect(g(3)).toBe("3");
    expect(g(2.5)).toBe("2.5");
    expect(g(0.016667)).toBe("0.016667");
    expect(g(1 / 60)).toBe("0.0166667");
    expect(g(60)).toBe("60");
    expect(g(1234567)).toBe("1.23457e+06");
    expect(g(0.00001)).toBe("1e-05");
    expect(pct(0.0037, 2)).toBe("0.37%");
    expect(pct(0.028, 1)).toBe("2.8%");
  });
});

describe("duration detection (port of tests/test_timing.py)", () => {
  it("falls back", () => {
    const info = detectDuration([]);
    expect(info.method).toBe("fallback");
    expect(info.seconds).toBe(FALLBACK_SECONDS);
  });
  it("override wins", () => {
    const info = detectDuration([anim(2)], 5);
    expect([info.method, info.seconds]).toEqual(["override", 5]);
  });
  it("uses the LCM of periods", () => expect(detectDuration([anim(2), anim(3)]).seconds).toBeCloseTo(6));
  it("uses the longest of incommensurate periods", () => {
    const info = detectDuration([anim(1.7), anim(2.3)]);
    expect(info.seconds).toBeCloseTo(2.3);
    expect(info.detail).toContain("longest");
  });
  it("doubles alternate periods", () => expect(detectDuration([anim(1.5, { alternate: true })]).seconds).toBeCloseTo(3));
  it("adds positive warm-up only", () => {
    expect(detectDuration([anim(2, { start: 1 })]).seconds).toBeCloseTo(3);
    expect(detectDuration([anim(2, { start: -0.5 })]).seconds).toBeCloseTo(2);
  });
  it("uses finite end", () => {
    const info = detectDuration([anim(1.5, { start: 0.5, iterations: 2 })]);
    expect(info.seconds).toBeCloseTo(3.5);
    expect(info.looping).toBe(false);
  });
  it("caps", () => expect(detectDuration([anim(100, { iterations: 1 })]).seconds).toBe(60));
  it("samples one frame before the end", () => {
    const times = sampleTimes(3, 4);
    expect(times.slice(0, 3)).toEqual([0, 1, 2]);
    expect(times[3]).toBeCloseTo(3 - 1 / 60, 4);
  });
  it("detail text matches Python", () => {
    expect(detectDuration([{ ...anim(2), kind: "smil", start: 1 }]).detail).toBe(
      "loop period 2s; + 1s positive begin/delay before the first loop (1 animation(s): smil)",
    );
  });
  it("preserves ms precision and probes steady-state cycles (#8, #18)", () => {
    expect(detectDuration([anim(0.295)]).seconds).toBeCloseTo(0.295, 4);
    expect(detectDuration([anim(0.25), anim(0.375)]).seconds).toBeCloseTo(0.75, 4);
    const staggered = [anim(1.2, { start: 0 }), anim(1.2, { start: 0.2 }), anim(1.2, { start: 0.4 })];
    const pStaggered = loopProbe(staggered, detectDuration(staggered));
    // each dot at its own restart, the last one at the end of the cycle
    expect(pStaggered.seams).toEqual([
      { end: 1.188, start: 1.2001, step: 1.2121 },
      { end: 1.388, start: 1.4001, step: 1.4121 },
      { end: 1.588, start: 0.4, step: 0.412 },
    ]);
    const intro = [anim(2.2), anim(3, { iterations: 1 })];
    const pIntro = loopProbe(intro, detectDuration(intro));
    expect(pIntro.seams).toEqual([{ end: 4.3833, start: 4.4001, step: 4.4168 }]);
    const slow = [anim(100)];
    expect(loopProbe(slow, detectDuration(slow)).skipReason).toContain("60s");
    const many = Array.from({ length: 20 }, (_, i) => anim(1, { start: i / 50 }));
    expect(loopProbe(many, detectDuration(many)).seams).toHaveLength(MAX_SEAMS);
    const zero = [anim(0)];
    expect(loopProbe(zero, detectDuration(zero)).skipReason).toBe("zero-length loop");
    const incomm = [anim(1.7), anim(2.3)];
    expect(loopProbe(incomm, detectDuration(incomm)).skipReason).toContain("common multiple");
  });
});

describe("sources and layout", () => {
  it("parses sizes and sniffs svg", () => {
    expect(parseSize("640x360")).toEqual([640, 360]);
    expect(() => parseSize("big")).toThrow(/WIDTHxHEIGHT/);
    expect(() => parseSize("0x0")).toThrow(/both > 0/);
    expect(() => parseSize("640x0")).toThrow(/both > 0/);
    expect(looksLikeSvg('<?xml version="1.0"?>\n<!-- c -->\n<svg/>')).toBe(true);
    expect(looksLikeSvg("<div>hi</div>")).toBe(false);
    // Same cases as tests/test_sources.py::test_looks_like_svg_after_long_comment_and_bom
    const header = `<!--${"license text ".repeat(400)}-->\n`;
    expect(looksLikeSvg(`${header}<svg/>`)).toBe(true);
    expect(looksLikeSvg(`<?xml version="1.0"?>\n${header}<!-- c --><svg/>`)).toBe(true);
    expect(looksLikeSvg("\ufeff<svg/>")).toBe(true);
    expect(looksLikeSvg(`${header}<html></html>`)).toBe(false);
    expect(looksLikeSvg("<!-- unclosed <svg/>")).toBe(false);
    // Regression (#7): CSS absolute length units convert to CSS px.
    const doc = (attrs: [string, string, string][]) => ({
      error: null,
      rootTag: "svg",
      rootNs: "http://www.w3.org/2000/svg",
      elements: [{ tag: "svg", attrs, text: null }],
    });
    expect(
      svgSize(
        doc([
          ["width", "width", "210mm"],
          ["height", "height", "297mm"],
          ["viewBox", "viewBox", "0 0 210 297"],
        ]),
      ),
    ).toEqual([794, 1123]);
    expect(
      svgSize(
        doc([
          ["width", "width", "2in"],
          ["height", "height", "6pc"],
        ]),
      ),
    ).toEqual([192, 96]);
    expect(
      svgSize(
        doc([
          ["width", "width", "72pt"],
          ["height", "height", "40Q"],
        ]),
      ),
    ).toEqual([96, 38]);
  });
  it("lays out a sheet like compose.py", () => {
    // Same numbers as tests/test_inspect.py::test_sheet_geometry (fly_out.svg, 400x200).
    const cols = defaultColumns(12, 2);
    const tile = autoTile(cols);
    const layout = sheetLayout([400, 200], 12, {});
    const rows = Math.ceil(12 / cols);
    expect(layout.width).toBe(2 * 12 + cols * (tile + 2) + (cols - 1) * 12);
    expect(layout.height).toBe(66 + 2 * 12 + rows * (Math.round(tile / 2) + 2 + 34) + (rows - 1) * 12);
    expect(layout.width).toBeLessThanOrEqual(1568);
    // tests/test_inspect.py::test_custom_frames_and_columns
    const custom = sheetLayout([400, 200], 4, { columns: 4, tile: 100 });
    expect(custom.width).toBe(Math.max(2 * 12 + 4 * 102 + 3 * 12, 560));
    expect(custom.height).toBe(66 + 2 * 12 + 50 + 2 + 34);
  });

  it("does not false-alarm parked-at-origin in centred viewBoxes (#15)", () => {
    const mk = (boxes: [number, number, number, number][]) =>
      Geometry.build(
        [{ i: 0, tag: "circle", label: "circle[1]", svg: true, parent: -1 }],
        boxes.map((b, k) => ({ t: k * 0.5, geometry: [[0, b, b, true]], overflow: [] })),
        { canvas: [0, 0, 200, 200], viewbox: [-100, -100, 200, 200], targets: {}, animations: [], isSvgDoc: true },
      );
    // Stays centred at (0,0) across all frames -> not parked.
    expect(
      checkParked(
        mk([
          [-15, -15, 30, 30],
          [-10, -10, 20, 20],
          [-15, -15, 30, 30],
        ]),
      ),
    ).toEqual([]);
    // Grows past the size limit without leaving the centre.
    expect(
      checkParked(
        mk([
          [-5, -5, 10, 10],
          [-45, -45, 90, 90],
          [-85, -85, 170, 170],
        ]),
      ),
    ).toEqual([]);
    // Sits at (0,0) then moves away -> still flagged.
    expect(
      checkParked(
        mk([
          [-8, -8, 16, 16],
          [40, 40, 16, 16],
          [60, 60, 16, 16],
        ]),
      ).map((f) => f.code),
    ).toEqual(["parked-at-origin"]);
  });
});
