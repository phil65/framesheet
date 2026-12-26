// End-to-end: real Chromium, the deliberately flawed fixtures of the Python test suite.
import { mkdtempSync, readFileSync } from "node:fs";
import { createSocket } from "node:dgram";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { type Inspection, type InspectOptions, inspect } from "../src/index.js";
import { decode } from "../src/pixels.js";
import { fixture, useBrowser } from "./helpers.js";

const browser = useBrowser();
const cache = new Map<string, Promise<Inspection>>();
function inspected(name: string, options: InspectOptions = {}): Promise<Inspection> {
  const key = `${name} ${JSON.stringify(options)}`;
  if (!cache.has(key)) cache.set(key, inspect(fixture(name), { browser: browser(), ...options }));
  return cache.get(key)!;
}
const codes = (r: Inspection, check?: string) =>
  new Set(r.findings.filter((f) => !check || f.check === check).map((f) => f.code));
const tmp = () => mkdtempSync(join(tmpdir(), "framesheet-js-"));

describe("inspect() on the Python fixtures", () => {
  it("parked dot before a positive begin", async () => {
    const r = await inspected("parked_dot.svg");
    expect(codes(r)).toContain("positive-begin");
    expect(codes(r)).toContain("parked-at-origin");
    const parked = r.findings.find((f) => f.code === "parked-at-origin")!;
    expect(parked.element).toBe("circle#dot");
    expect(parked.times![0]).toBe(0);
    expect(parked.times!.every((t) => t < 1)).toBe(true);
    expect(r.report.duration.seconds).toBeCloseTo(3);
    expect(r.report.duration.method).toBe("detected");
  });

  it("text overflowing its card", async () => {
    const r = await inspected("text_overflow.svg");
    const f = r.findings.find((x) => x.code === "text-overflow")!;
    expect(f.element!.startsWith("text#label")).toBe(true);
    expect(f.message).toContain("rect#card");
  });

  it("element flying outside the viewBox mid-animation", async () => {
    const r = await inspected("fly_out.svg");
    const f = r.findings.find((x) => x.code === "outside-bounds")!;
    expect(f.element).toBe("rect#box");
    expect(f.times).not.toContain(0);
    expect(f.times!.some((t) => t >= 0.8 && t <= 1.2)).toBe(true);
    expect(r.report.loop.seamless).toBe(true);
  });

  it("non-seamless loop", async () => {
    const r = await inspected("non_seamless.svg");
    expect(codes(r)).toContain("non-seamless-loop");
    const { loop } = r.report;
    expect(loop.checked).toBe(true);
    expect(loop.seamless).toBe(false);
    expect(loop.seam_ratio!).toBeGreaterThan(loop.step_ratio!);
  });

  it("CSS rotation without transform-box", async () => {
    const r = await inspected("rotate_no_box.svg");
    expect(codes(r, "static")).toContain("transform-without-box");
    expect(codes(r, "render")).toContain("svg-transform-box");
    expect(codes(r)).toContain("outside-bounds");
  });

  it("rAF canvas animation is JS-driven", async () => {
    const r = await inspected("raf_canvas.html");
    expect(r.report.duration.method).toBe("fallback");
    expect(codes(r)).toContain("js-driven-motion");
    expect(r.report.loop.detail).toContain("--duration");
    expect(r.report.frames.slice(1).some((f) => f.changed_ratio > 0)).toBe(true);
  });

  it("rAF canvas position matches virtual time", async () => {
    const r = await inspected("raf_canvas.html", { frames: 3, duration: 2, at: 1, heatFrames: 0 });
    const full = decode(r.images.full);
    // The dot is at x = 320 + 220*cos(pi*t): at t=1.0s it is leftmost, centred on x=100.
    const green: number[] = [];
    for (let x = 0; x < 640; x++) if (full.data[(180 * full.width + x) * 4 + 1] > 150) green.push(x);
    expect(green.length).toBeGreaterThan(0);
    expect(Math.abs((green[0] + green[green.length - 1]) / 2 - 100)).toBeLessThanOrEqual(4);
  });

  it("clean fixture has no warnings", async () => {
    const r = await inspected("pipeline.svg");
    expect(r.findings.filter((f) => f.severity !== "info")).toEqual([]);
    expect(r.report.duration.seconds).toBeCloseTo(4);
    expect(r.report.loop.seamless).toBe(true);
    expect(r.report.elements.map((e) => e.element)).toContain("rect.pl-spin[4]");
  });

  it("Web Animation with alternate direction", async () => {
    const r = await inspected("waapi.html");
    expect(new Set(r.report.duration.animations.map((a) => a.kind))).toEqual(new Set(["web-animation"]));
    expect(r.report.duration.seconds).toBeCloseTo(3);
    expect(r.report.loop.seamless).toBe(true);
  });

  it("finite animation", async () => {
    const r = await inspected("finite.svg");
    expect(r.report.duration.looping).toBe(false);
    expect(r.report.duration.seconds).toBeCloseTo(2);
    expect(r.report.loop.checked).toBe(false);
    const track = r.report.elements.find((e) => e.element === "rect#bar")!;
    const first = track.boxes[0];
    const last = track.boxes[track.boxes.length - 1];
    expect(first === null || first[2] < 1).toBe(true);
    expect(last![2]).toBeGreaterThan(250);
  });

  it("HTML text overflow", async () => {
    const r = await inspected("html_overflow.html");
    const f = r.findings.find((x) => x.code === "text-overflow")!;
    expect(f.element!.startsWith("div.badge")).toBe(true);
  });

  it("a line-height below the font height is no text overflow", async () => {
    const h1 = (id: string, lh: string, css = "") =>
      `<h1 id="${id}" style="margin:0;font:700 48px/${lh} sans-serif;${css}">Typo<b>graphy</b></h1>`;
    const html = `<!doctype html>${h1("one", "1")}${h1("less", ".9")}${h1("low", "1", "height:30px")}`;
    const r = await inspect(html, { browser: browser(), frames: 2, heatFrames: 0 });
    const overflow = r.findings.filter((f) => f.code === "text-overflow");
    expect(overflow.map((f) => f.element)).toEqual(["h1#low"]);
  });

  it("sheet geometry and last tile time", async () => {
    const r = await inspected("fly_out.svg");
    const sheet = decode(r.images.sheet);
    expect(r.report.times).toHaveLength(12);
    expect(sheet.width).toBe(1494);
    expect(sheet.width).toBeLessThanOrEqual(1568);
    expect(r.report.times[11]).toBeCloseTo(2 - 1 / 60, 3);
  });

  it("custom frames and columns", async () => {
    const r = await inspected("fly_out.svg", { frames: 4, columns: 4, tile: 100, heatFrames: 0 });
    const sheet = decode(r.images.sheet);
    expect(r.report.times).toHaveLength(4);
    expect(sheet.width).toBe(Math.max(2 * 12 + 4 * 102 + 3 * 12, 560));
    expect(sheet.height).toBe(66 + 2 * 12 + 50 + 2 + 34);
  });

  it("writes report.json and images with out", async () => {
    const out = tmp();
    const r = await inspect(fixture("parked_dot.svg"), { browser: browser(), out, keepFrames: true, frames: 4 });
    expect(r.files!.sheet).toBe(join(out, "sheet.png"));
    const data = JSON.parse(readFileSync(join(out, "report.json"), "utf8"));
    expect(data.duration.seconds).toBeCloseTo(3);
    expect(data.frames).toHaveLength(4);
    expect(data.frames[1].path).toBe(join(out, "frames", "frame_001.png"));
    expect(readFileSync(join(out, "frames", "frame_003.png")).equals(r.images.frames![3])).toBe(true);
    const full = decode(readFileSync(join(out, "full.png")));
    expect([full.width, full.height]).toEqual([400, 200]);
  });

  it("is deterministic (same input, same PNG bytes)", async () => {
    const a = await inspect(fixture("pipeline.svg"), { browser: browser() });
    const b = await inspect(fixture("pipeline.svg"), { browser: browser() });
    for (const key of ["full", "sheet", "heatmap"] as const) {
      expect(a.images[key].equals(b.images[key]), key).toBe(true);
    }
    expect(JSON.stringify(a.report)).toBe(JSON.stringify(b.report));
  });

  it("markup snippets and explicit size", async () => {
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><title>x</title>' +
      '<rect width="100" height="50" fill="red"/></svg>';
    const r = await inspect(svg, { browser: browser(), size: [200, 100], frames: 2, heatFrames: 0 });
    expect(r.report.kind).toBe("svg");
    expect(r.report.source).toBe("<snippet>");
    expect(r.report.viewport).toEqual([200, 100]);
    expect(codes(r)).toContain("no-motion");
    const full = decode(r.images.full);
    expect([full.width, full.height]).toEqual([200, 100]);
    expect(r.files).toBeNull();
  });

  it("auto-scales small SVGs", async () => {
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><title>i</title><circle cx="12" cy="12" r="8"/></svg>';
    const r = await inspect(svg, { browser: browser(), frames: 2, heatFrames: 0 });
    expect(r.report.device_scale_factor).toBeGreaterThan(1);
    expect(decode(r.images.full).width).toBe(Math.round(24 * r.report.device_scale_factor));
  });

  it("blocks the network for untrusted markup", async () => {
    const html =
      '<img src="https://example.invalid/x.png"><div style="width:40px;height:40px;background:red"></div>';
    const r = await inspect(html, { browser: browser(), frames: 2, heatFrames: 0, blockNetwork: true });
    expect(r.report.kind).toBe("html");
    expect(r.report.console_errors.join(" ")).toMatch(/ERR_BLOCKED_BY_CLIENT|Failed to load/);
  });

  it("blockNetwork stops fetch, images and WebSockets (counted by a local server)", async () => {
    const hits: string[] = [];
    let page = "";
    const server = createServer((req, res) => {
      if (req.url === "/page.html") {
        res.setHeader("content-type", "text/html");
        res.end(page);
        return;
      }
      hits.push(`http ${req.url}`);
      res.end("ok");
    });
    server.on("upgrade", (req, socket) => {
      hits.push(`ws ${req.url}`);
      socket.destroy();
    });
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    const { port } = server.address() as AddressInfo;
    page =
      `<!DOCTYPE html><img src="/img.png"><script>fetch("/fetch").catch(() => {});` +
      `new WebSocket("ws://127.0.0.1:${port}/ws");</script>`;
    const url = `http://127.0.0.1:${port}/page.html`;
    try {
      const opts = { browser: browser(), frames: 2, heatFrames: 0, duration: 0.5 };
      await inspect(url, { ...opts, blockNetwork: true }); // the page itself still loads
      expect(hits).toEqual([]);
      await inspect(url, opts); // control: without blocking, all three reach the server
      expect(new Set(hits)).toEqual(new Set(["http /img.png", "http /fetch", "ws /ws"]));
    } finally {
      server.close();
    }
  });

  it("blockNetwork also covers workers, WebRTC, WebTransport and speculation rules", async () => {
    const arrived = new Set<string>();
    let all = () => {};
    const see = (what: string) => {
      arrived.add(what);
      if (expected.every((e) => arrived.has(e))) all();
    };
    const listener = createServer((req, res) => {
      see(`http ${req.url}`);
      res.end();
    });
    listener.on("connection", () => see("a connection"));
    listener.on("upgrade", (req, socket) => {
      see(`ws ${req.url}`);
      socket.destroy();
    });
    listener.on("clientError", (_err, socket) => {
      see("webrtc tcp"); // not HTTP
      socket.destroy();
    });
    await new Promise<void>((r) => listener.listen(0, "127.0.0.1", r));
    const { port } = listener.address() as AddressInfo;
    const udp = createSocket("udp4");
    udp.on("message", (m) => see(m.length < 1000 ? "webrtc udp" : "webtransport")); // QUIC starts with >= 1200 bytes
    await new Promise<void>((r) => udp.bind(0, "127.0.0.1", r));
    const udpPort = udp.address().port;

    const expected = ["http /img", "http /prefetch", "ws /worker", "ws /shared", "ws /service", "webrtc udp", "webrtc tcp", "webtransport"];
    const rtc =
      `try{const c=new RTCPeerConnection({iceServers:[{urls:"stun:127.0.0.1:${udpPort}"},` +
      `{urls:"turn:127.0.0.1:${port}?transport=tcp",username:"u",credential:"c"}]});` +
      `c.createDataChannel("d");c.createOffer().then((o)=>c.setLocalDescription(o))}catch{}`;
    const script = (path: string) => `URL.createObjectURL(new Blob(['new WebSocket("ws://127.0.0.1:${port}/${path}")']))`;
    const html = `<!DOCTYPE html><img src="http://127.0.0.1:${port}/img"><img src="/wait">
      <script type="speculationrules">{"prefetch":[{"source":"list","urls":["http://127.0.0.1:${port}/prefetch"]}]}</script>
      <script>
        new Worker(${script("worker")});
        new SharedWorker(${script("shared")});
        navigator.serviceWorker?.register("/service.js").catch(() => {});
        if (window.WebTransport) new WebTransport("https://127.0.0.1:${udpPort}/").ready.catch(() => {});
        ${rtc}
      </script>
      <iframe srcdoc='<script>${rtc}</script>'></iframe>`;
    const server = createServer((req, res) => {
      if (req.url === "/service.js") {
        res.setHeader("content-type", "text/javascript");
        res.end(`new WebSocket("ws://127.0.0.1:${port}/service")`);
      } else if (req.url === "/wait") {
        const timer = setTimeout(() => res.end(), 10_000);
        all = () => {
          clearTimeout(timer);
          res.end();
        };
        see("the page");
      } else {
        res.setHeader("content-type", "text/html");
        res.end(html);
      }
    });
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/`;
    try {
      const opts = { browser: browser(), frames: 2, heatFrames: 16, duration: 0.5 };
      for (const source of [url, html]) {
        await inspect(source, { ...opts, blockNetwork: true });
        expect([...arrived]).toEqual([]);
      }
      await inspect(url, opts); // control: without blocking, everything arrives
      expect([...arrived]).toEqual(expect.arrayContaining(expected));
    } finally {
      server.close();
      listener.close();
      udp.close();
    }
  });

  it("blockNetwork follows redirects of the input", async () => {
    const server = createServer((req, res) => {
      if (req.url === "/old") res.writeHead(302, { location: "/new" }).end();
      else res.setHeader("content-type", "text/html").end("<script>console.error(location.pathname + location.hash)</script>");
    });
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/old#top`;
    try {
      const r = await inspect(url, { browser: browser(), blockNetwork: true, frames: 2, heatFrames: 0 });
      expect(r.report.console_errors).toEqual(["console.error: /new#top"]);
    } finally {
      server.close();
    }
  });

  it("summary has the Python CLI format", async () => {
    const r = await inspected("non_seamless.svg");
    const lines = r.summary().split("\n");
    expect(lines[0]).toMatch(/^framesheet: .*non_seamless\.svg \(svg, 400x200 @1x\)$/);
    expect(lines[1]).toBe("duration: 3s detected: loop period 3s (1 animation(s): css-animation) [looping]");
    expect(lines).toContain("images:");
  });

  it("validates options", async () => {
    await expect(inspect(fixture("finite.svg"), { browser: browser(), frames: 1 })).rejects.toThrow(/frames/);
    await expect(inspect(fixture("finite.svg"), { browser: browser(), scale: 0 })).rejects.toThrow(/scale/);
    await expect(inspect(fixture("finite.svg"), { browser: browser(), scale: -1 })).rejects.toThrow(/scale/);
    await expect(inspect(fixture("missing.svg"), { browser: browser() })).rejects.toThrow(/Input not found/);
  });

  it("blockNetwork allows unnormalised forms of the input URL (#14)", async () => {
    const server = createServer((req, res) => {
      res.setHeader("content-type", "text/html");
      res.end("<p>hello</p>");
    });
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    const { port } = server.address() as AddressInfo;
    try {
      for (const url of [
        `http://127.0.0.1:${port}`,
        `http://127.0.0.1:${port}/#top`,
        `http://127.0.0.1:${port}/a b`,
      ]) {
        const r = await inspect(url, { browser: browser(), blockNetwork: true, frames: 2, heatFrames: 0 });
        expect(r.report.kind).toBe("html");
      }
    } finally {
      server.close();
    }
  });

  it("resolves percent-encoded file:// URLs (#21)", async () => {
    const { mkdtempSync, mkdirSync, rmSync, writeFileSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    const { join } = await import("node:path");
    const { pathToFileURL } = await import("node:url");
    const dir = mkdtempSync(join(tmpdir(), "fs-fileurl-"));
    try {
      const sub = join(dir, "my dir");
      mkdirSync(sub, { recursive: true });
      const file = join(sub, "a.svg");
      writeFileSync(
        file,
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><title>x</title><rect width="10" height="10"/></svg>',
      );
      const r = await inspect(pathToFileURL(file).href, { browser: browser(), frames: 2, heatFrames: 0 });
      expect(r.report.kind).toBe("svg");
      expect(r.report.viewport).toEqual([20, 20]);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it("finds the jump of a loop with another start", async () => {
    // The boxes restart at 1 s and 1.5 s: only the first one jumps, in the middle of the cycle
    const page =
      "<!doctype html><style>@media (prefers-reduced-motion:reduce){*{animation:none}}" +
      "@keyframes m{to{transform:translateX(600px)}} @keyframes p{50%{opacity:.2}}" +
      "i{display:block;width:90px;height:90px;margin:20px;background:red}" +
      "#a{animation:m 1s linear infinite} #b{animation:p 1s linear .5s infinite}</style>" +
      "<i id=a></i><i id=b></i>";
    const { report } = await inspect(page, { browser: browser(), frames: 4, heatFrames: 0 });
    expect(report.loop.seamless).toBe(false);
    expect(report.findings.find((f) => f.code === "non-seamless-loop")?.times).toEqual([0.99, 1.0001]);
  });

  it("removes stale frame_*.png files on keepFrames re-run (#24)", async () => {
    const { mkdtempSync, readdirSync, rmSync, writeFileSync } = await import("node:fs");
    const { tmpdir } = await import("node:os");
    const { join } = await import("node:path");
    const out = mkdtempSync(join(tmpdir(), "fs-keep-"));
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><title>x</title><path d="M9 9h7v7z"/></svg>';
    try {
      await inspect(svg, { browser: browser(), frames: 6, heatFrames: 0, keepFrames: true, out });
      writeFileSync(join(out, "frames", "notes.txt"), "keep me");
      writeFileSync(join(out, "frames", "frame_final.png"), "not one of ours");
      await inspect(svg, { browser: browser(), frames: 3, heatFrames: 0, keepFrames: true, out });
      expect(readdirSync(join(out, "frames")).sort()).toEqual([
        "frame_000.png",
        "frame_001.png",
        "frame_002.png",
        "frame_final.png",
        "notes.txt",
      ]);
    } finally {
      rmSync(out, { recursive: true, force: true });
    }
  });
});

describe("inspect() on content that a script adds", () => {
  it("SMIL in an inserted SVG starts at its insertion", async () => {
    const svg =
      '<svg width="400" height="40"><rect width="40" height="40" fill="red">' +
      '<animate attributeName="x" from="0" to="300" dur="1s" fill="freeze"/></rect></svg>';
    const r = await inspect(
      "<!doctype html><style>body{margin:0}svg{display:block}</style><div id='h'></div>" +
        `<script>setTimeout(()=>{h.innerHTML='${svg}'},400)</script>`,
      { browser: browser(), duration: 1.6, frames: 9, heatFrames: 0, keepFrames: true },
    );
    const xs = r.images.frames!.map((png) => {
      const { data, width } = decode(png);
      for (let x = 0; x < width; x++) if (data[(20 * width + x) * 4 + 1] < 128) return x;
      return null;
    });
    expect(xs.slice(0, 2)).toEqual([null, null]);
    [0, 60, 120, 180, 240, 300].forEach((x, i) => expect(Math.abs(xs[i + 2]! - x)).toBeLessThanOrEqual(2));
  });

  const toast = (x: string) =>
    `<div id="toast" style="position:absolute;left:${x}px;width:90px;height:20px">Saved</div>`;

  it("checks the added elements", async () => {
    const r = await inspect(
      "<!doctype html><style>body{margin:0}</style><p>a</p><script>setTimeout(()=>" +
        `document.body.insertAdjacentHTML('beforeend','${toast("350")}<p>b</p>'),100)</script>`,
      { browser: browser(), size: [400, 300], duration: 1, frames: 3, heatFrames: 0 },
    );
    const f = r.findings.find((x) => x.code === "outside-bounds")!;
    expect(f.element).toBe('div#toast "Saved"');
    expect(f.times).toEqual(r.report.times.slice(1));
    const boxes = Object.fromEntries(r.report.elements.map((e) => [e.element, e.boxes]));
    expect(boxes['div#toast "Saved"'].map((b) => b && [b[0], b[2]])).toEqual([null, [350, 90], [350, 90]]);
    expect(Object.keys(boxes)).toContain('p[2] "b"');
  });

  it("treats an element that is rendered anew for every frame as one", async () => {
    const r = await inspect(
      "<!doctype html><style>body{margin:0}</style><div id='h'></div><script>let n=0;" +
        `const draw=()=>{h.innerHTML=\`<section>${toast("${350+n}")}</section>\`;n+=10};` +
        "draw();setInterval(draw,300)</script>",
      { browser: browser(), size: [400, 300], duration: 1, frames: 5, heatFrames: 0 },
    );
    const outside = r.findings.filter((f) => f.code === "outside-bounds");
    expect(outside.map((f) => f.times)).toEqual([r.report.times]);
    const track = r.report.elements.find((e) => e.element === 'div#toast "Saved"')!;
    expect(track.boxes.map((b) => b && b[0])).toEqual([350, 350, 360, 370, 380]);
  });

  it("resolves references to added ids", async () => {
    const r = await inspect(
      "<!doctype html><svg width='50' height='50'><use href='#early'/><use href='#late'/><use href='#gone'/></svg>" +
        "<script>const add=(id)=>document.body.insertAdjacentHTML('beforeend'," +
        "`<svg width='0' height='0'><symbol id='${id}'><path d=''/></symbol></svg>`);" +
        "add('early');setTimeout(()=>{early.remove();add('late')},500)</script>",
      { browser: browser(), duration: 1, frames: 3, heatFrames: 0 },
    );
    const broken = r.findings.filter((f) => f.code === "broken-ref").map((f) => f.message);
    expect(broken).toEqual(["Broken internal reference '#gone' (no matching id)."]);
  });
});
