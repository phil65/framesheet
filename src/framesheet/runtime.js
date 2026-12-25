// framesheet in-page runtime. Evaluated once after load; exposes window.__framesheet.
// Everything returns plain JSON so the Python side stays simple.
// Shared by both implementations: the Python package loads this file as package data and
// the npm package (js/) embeds a byte-identical copy at build time (checked in CI).
(() => {
  if (window.__framesheet) return;

  const SMIL_SELECTOR = "animate, animateTransform, animateMotion, set, animateColor";
  const NON_RENDERED = new Set([
    "defs", "clippath", "mask", "symbol", "marker", "pattern", "lineargradient",
    "radialgradient", "filter", "style", "script", "title", "desc", "metadata",
    "head", "meta", "link", "template", "noscript", "animate", "animatetransform",
    "animatemotion", "set", "animatecolor", "mpath", "stop",
    "fegaussianblur", "feoffset", "feblend", "fecolormatrix", "femerge", "femergenode",
    "feflood", "fecomposite", "fedropshadow",
  ]);
  const MAX_ELEMENTS = 4000;
  const animState = new WeakMap();
  const settleAnims = new WeakSet();
  const pausedSvgs = new Set();
  const svgBirths = new WeakMap();
  const labels = new WeakMap();
  let lastSeekT = null;
  let fontsDone = !(document.fonts && document.fonts.ready);
  if (!fontsDone) {
    document.fonts.ready.then(() => { fontsDone = true; }, () => { fontsDone = true; });
  }
  // Optional subtree (one component of a running app). null = the whole document, which is
  // all the Python CLI uses. Time is always global; the scope limits what is measured.
  let scopeEl = null;

  function inScope(el) {
    return !scopeEl || (!!el && scopeEl.contains(el));
  }

  // Position among the elements with the same tag; ones added later count on from there, so
  // that every label stays unique.
  const nth = new WeakMap();
  const tagCounts = new Map();
  function countTags() {
    for (const el of document.querySelectorAll("*")) {
      if (nth.has(el)) continue;
      const tag = el.tagName.toLowerCase();
      const n = (tagCounts.get(tag) || 0) + 1;
      tagCounts.set(tag, n);
      nth.set(el, n);
    }
  }

  const isSvgDoc = document.documentElement instanceof SVGSVGElement;

  function outerSvgRoots() {
    return [...document.querySelectorAll("svg")].filter((s) => !s.ownerSVGElement);
  }

  function label(el) {
    if (!el || !el.tagName) return null;
    if (labels.has(el)) return labels.get(el);
    const tag = el.tagName.toLowerCase();
    let text;
    if (el.id) {
      text = `${tag}#${el.id}`;
    } else {
      if (!nth.has(el)) countTags();
      const idx = nth.get(el) || 1;
      const cls = el.classList && el.classList.length ? `.${el.classList[0]}` : "";
      text = `${tag}${cls}[${idx}]`;
    }
    if (tag === "text" || (!(el instanceof SVGElement) && el.children.length === 0)) {
      const content = (el.textContent || "").trim().replace(/\s+/g, " ");
      if (content) text += ` "${content.length > 24 ? content.slice(0, 23) + "…" : content}"`;
    }
    labels.set(el, text);
    return text;
  }

  function clockSeconds(value) {
    // SMIL clock values: "2s", "500ms", "1.5", "0:01.5", "1min", "1h".
    if (value == null) return null;
    const v = String(value).trim();
    let m;
    if ((m = v.match(/^(-?[\d.]+)(ms|s|min|h)?$/))) {
      const n = parseFloat(m[1]);
      return { ms: n / 1000, s: n, min: n * 60, h: n * 3600, undefined: n }[m[2]];
    }
    if ((m = v.match(/^(?:(\d+):)?(\d+):([\d.]+)$/))) {
      return (parseInt(m[1] || "0", 10) * 3600) + parseInt(m[2], 10) * 60 + parseFloat(m[3]);
    }
    return null;
  }

  function smilTiming(el) {
    let start = 0;
    try { start = el.getStartTime(); } catch (e) {
      const first = (el.getAttribute("begin") || "0").split(";")[0];
      const parsed = clockSeconds(first);
      if (parsed == null) return null; // event-based begin: not time-driven
      start = parsed;
    }
    let duration;
    try { duration = el.getSimpleDuration(); } catch (e) { duration = clockSeconds(el.getAttribute("dur")); }
    if (duration == null || !isFinite(duration) || duration <= 0) return null;
    const rc = el.getAttribute("repeatCount");
    const rd = el.getAttribute("repeatDur");
    let iterations = 1;
    if (rc === "indefinite" || rd === "indefinite") iterations = null;
    else if (rc != null && !isNaN(parseFloat(rc))) iterations = parseFloat(rc);
    else if (rd != null && clockSeconds(rd) != null) iterations = clockSeconds(rd) / duration;
    const target = el.targetElement || el.parentElement;
    return {
      kind: "smil",
      target: label(target),
      name: el.tagName + (el.getAttribute("attributeName") ? `:${el.getAttribute("attributeName")}` : ""),
      start, duration, iterations, direction: "normal", period: duration,
      end: iterations == null ? null : start + duration * iterations,
    };
  }

  function animationKind(a) {
    if (typeof CSSAnimation !== "undefined" && a instanceof CSSAnimation) return "css-animation";
    if (typeof CSSTransition !== "undefined" && a instanceof CSSTransition) return "css-transition";
    return "web-animation";
  }

  const TRANSFORM_PROPS = ["transform", "rotate", "scale", "translate"];

  function waapiTiming(a) {
    const effect = a.effect;
    if (!effect || !effect.getComputedTiming) return null;
    const rate = Math.abs(a.playbackRate);
    if (!(rate > 0)) return null;
    const t = effect.getComputedTiming();
    const duration = (typeof t.duration === "number" ? t.duration : 0) / 1000 / rate;
    if (!(duration > 0)) return null;
    const iterations = t.iterations === Infinity ? null : t.iterations;
    const alternate = String(t.direction || "normal").startsWith("alternate");
    const start = (t.delay || 0) / 1000 / rate;
    const endDelay = (t.endDelay || 0) / 1000 / rate;
    const target = effect.target || null;
    let transformBox = null;
    if (target instanceof SVGElement && !(target instanceof SVGSVGElement)) {
      let frames = [];
      try { frames = effect.getKeyframes(); } catch (e) { frames = []; }
      const animatesTransform = frames.some((f) => TRANSFORM_PROPS.some((p) => p in f));
      if (animatesTransform) transformBox = getComputedStyle(target).transformBox || "view-box";
    }
    return {
      kind: animationKind(a),
      target: label(target),
      name: a.animationName || a.transitionProperty || a.id || null,
      start, duration, iterations,
      direction: t.direction || "normal",
      period: alternate ? duration * 2 : duration,
      end: iterations == null ? null : start + duration * iterations + endDelay,
      transform_box: transformBox,
    };
  }

  function timings() {
    const out = [];
    for (const el of document.querySelectorAll(SMIL_SELECTOR)) {
      if (!(el instanceof SVGElement)) continue;
      if (!inScope(el.targetElement || el.parentElement)) continue;
      const t = smilTiming(el);
      if (t) out.push(t);
    }
    for (const a of document.getAnimations()) {
      if (settleAnims.has(a) || a.timeline !== document.timeline) continue;
      const st = animState.get(a);
      if (st ? st.ignored : a.playState === "paused" || a.playState === "idle") continue;
      if (!inScope(a.effect && a.effect.target)) continue;
      const t = waapiTiming(a);
      if (t) out.push(t);
    }
    return out;
  }

  // End of the last iteration plus delays, in ms of the animation's own time.
  function animationEnd(a) {
    const timing = a.effect && a.effect.getComputedTiming ? a.effect.getComputedTiming() : null;
    return timing && typeof timing.endTime === "number" ? timing.endTime : Infinity;
  }

  // Where a run begins: 0, or the end if it plays backwards.
  function startTime(a) {
    if (!(a.playbackRate < 0)) return 0;
    const end = animationEnd(a);
    if (Number.isFinite(end)) return end;
    return typeof a.currentTime === "number" ? a.currentTime : 0;
  }

  function seek(t) {
    lastSeekT = t;
    for (const svg of outerSvgRoots()) {
      if (svg.pauseAnimations) {
        // The timeline of an <svg> starts when it is inserted, so one that a script adds
        // later begins at the virtual time it was first seen (like animations below).
        if (!svgBirths.has(svg)) svgBirths.set(svg, t);
        if (!svg.animationsPaused()) pausedSvgs.add(svg);
        svg.pauseAnimations();
        svg.setCurrentTime(t - svgBirths.get(svg));
      }
    }
    for (const a of document.getAnimations()) {
      if (settleAnims.has(a) || a.timeline !== document.timeline) continue;
      // Animations created later by script (class toggles, el.animate()) start at the
      // virtual time they were first seen, so their local time stays consistent.
      let st = animState.get(a);
      if (!st) {
        const origPlayState = a.playState;
        const ignored = origPlayState === "paused" || origPlayState === "idle" || a.playbackRate === 0;
        st = { ignored, origPlayState, birth: t, base: 0, rate: a.playbackRate, finished: false };
        animState.set(a, st);
        if (!ignored) st.base = startTime(a);
      }
      const rate = a.playbackRate;
      if (st.ignored) {
        if (a.playState !== "running" || rate === 0) {
          st.base = typeof a.currentTime === "number" ? a.currentTime : 0;
          continue;
        }
        // The page started it: it goes on from where it stood.
        st.ignored = false;
        st.origPlayState = "running";
        st.birth = t;
        st.rate = rate;
      } else if (st.finished) {
        // seek() leaves animations paused or finished, so a running one was started again
        // by the page (play() or reverse(), often in onfinish): a new run begins here.
        if (a.playState !== "running" || rate === 0) continue;
        st.finished = false;
        st.birth = t;
        st.base = startTime(a);
        st.rate = rate;
      }
      const endTime = animationEnd(a);
      let local = st.base + Math.max(0, t - st.birth) * 1000 * st.rate;
      if (rate !== st.rate) {
        // Turned around or changed speed on the way: go on from the current position.
        local = Math.min(Math.max(local, 0), endTime);
        st.birth = t;
        st.base = local;
        st.rate = rate;
      }
      if ((rate > 0 && local >= endTime) || (rate < 0 && local <= 0)) {
        st.finished = true;
        try { a.finish(); } catch (e) { a.pause(); a.currentTime = rate > 0 ? endTime : 0; }
      } else {
        a.pause();
        a.currentTime = local;
      }
    }
    // Force style + layout so geometry queries and the next paint see the new state.
    void document.documentElement.getBoundingClientRect();
    return true;
  }

  // Outermost <svg> whose user space the scope's geometry is measured in (or null).
  function scopeSvg() {
    if (!scopeEl) return isSvgDoc ? document.documentElement : null;
    let root = scopeEl instanceof SVGElement ? (scopeEl.ownerSVGElement || scopeEl) : null;
    if (!root) {
      const inner = [...scopeEl.querySelectorAll("svg")].filter((s) => !s.ownerSVGElement);
      root = inner.length === 1 ? inner[0] : null;
    }
    while (root && root.ownerSVGElement) root = root.ownerSVGElement;
    return root;
  }

  function canvasRect() {
    if (scopeEl && !(scopeEl instanceof SVGSVGElement)) {
      const r = scopeEl.getBoundingClientRect();
      return [r.x, r.y, r.width, r.height];
    }
    if (isSvgDoc || scopeEl) {
      const root = scopeEl || document.documentElement;
      const vb = root.viewBox && root.viewBox.baseVal;
      const ctm = root.getScreenCTM();
      if (vb && vb.width > 0 && vb.height > 0 && ctm) {
        const p0 = new DOMPoint(vb.x, vb.y).matrixTransform(ctm);
        const p1 = new DOMPoint(vb.x + vb.width, vb.y + vb.height).matrixTransform(ctm);
        return [p0.x, p0.y, p1.x - p0.x, p1.y - p0.y];
      }
      const r = root.getBoundingClientRect();
      return [r.x, r.y, r.width, r.height];
    }
    return [0, 0, window.innerWidth, window.innerHeight];
  }

  function viewBox() {
    const root = scopeSvg();
    if (!root) return null;
    const vb = root.viewBox && root.viewBox.baseVal;
    if (vb && vb.width > 0 && vb.height > 0) return [vb.x, vb.y, vb.width, vb.height];
    const r = root.getBoundingClientRect();
    return [0, 0, r.width, r.height];
  }

  function nonRendered(el) {
    for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
      if (NON_RENDERED.has(n.tagName.toLowerCase())) return true;
    }
    return false;
  }

  function effectiveOpacity(el, cache) {
    if (!el || el === document) return 1;
    if (cache.has(el)) return cache.get(el);
    const cs = getComputedStyle(el);
    let op = parseFloat(cs.opacity);
    if (isNaN(op)) op = 1;
    const val = op * (el.parentElement ? effectiveOpacity(el.parentElement, cache) : 1);
    cache.set(el, val);
    return val;
  }

  function toUser(el, r) {
    let root = el.ownerSVGElement;
    if (!root) return null;
    while (root.ownerSVGElement) root = root.ownerSVGElement;
    const ctm = root.getScreenCTM();
    if (!ctm) return null;
    const inv = ctm.inverse();
    const a = new DOMPoint(r.x, r.y).matrixTransform(inv);
    const b = new DOMPoint(r.x + r.width, r.y + r.height).matrixTransform(inv);
    return [Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(b.x - a.x), Math.abs(b.y - a.y)];
  }

  function round(v) { return Math.round(v * 100) / 100; }

  let elementList = null;
  let indexOf = null;
  let descriptions = null; // of elementList, taken when the element was first seen
  // Ids an HTML page had at any snapshot, for references to elements that a script adds (a
  // standalone SVG has to work without scripts, as in <img>).
  const pageIds = new Set();
  let slots = null; // place in the document -> index, at the last update

  function parentIndex(el) {
    for (let p = el.parentElement; p; p = p.parentElement) {
      const i = indexOf.get(p);
      if (i != null) return i;
    }
    return -1;
  }

  // Append the elements that were added since the last call. One that took the place of a
  // removed element (a page that renders its markup anew for every frame) keeps its index.
  function updateElements() {
    const previous = slots;
    slots = new Map();
    const counts = new Map();
    const all = scopeEl ? [scopeEl, ...scopeEl.querySelectorAll("*")] : document.querySelectorAll("*");
    for (const el of all) {
      const tag = el.tagName.toLowerCase();
      if (tag === "html" || tag === "body" || el === document.documentElement) continue;
      if (nonRendered(el)) continue;
      const parent = parentIndex(el);
      const place = `${parent} ${tag} ${el.id}`;
      const n = (counts.get(place) || 0) + 1;
      counts.set(place, n);
      const slot = `${place} ${n}`;
      let i = indexOf.get(el);
      if (i == null || elementList[i] !== el) {
        i = previous.get(slot);
        if (i == null || elementList[i].isConnected) {
          if (elementList.length >= MAX_ELEMENTS) break;
          i = elementList.length;
          descriptions.push({ i, tag, label: label(el), svg: el instanceof SVGElement, parent });
        }
        elementList[i] = el;
        indexOf.set(el, i);
      }
      slots.set(slot, i);
    }
  }

  function elements() {
    if (!elementList) {
      elementList = [];
      indexOf = new WeakMap();
      descriptions = [];
      slots = new Map();
      updateElements();
    }
    return elementList;
  }

  function animatedTargets() {
    const out = {};
    const add = (el, kind) => {
      const i = el && indexOf.get(el);
      if (i == null) return;
      (out[i] = out[i] || []).includes(kind) || out[i].push(kind);
    };
    elements();
    for (const el of document.querySelectorAll(SMIL_SELECTOR)) add(el.targetElement || el.parentElement, "smil");
    for (const a of document.getAnimations()) {
      if (settleAnims.has(a) || a.timeline !== document.timeline) continue;
      const st = animState.get(a);
      if (st ? st.ignored : a.playState === "paused" || a.playState === "idle") continue;
      if (a.effect && a.effect.target) add(a.effect.target, animationKind(a));
    }
    return out;
  }

  // One geometry snapshot: [index, clientRect, userRect, visible] for every rendered element.
  // Also adds the elements and ids that a script created since the last snapshot.
  function measure() {
    const cache = new WeakMap();
    const out = [];
    elements();
    updateElements();
    if (!isSvgDoc) for (const el of document.querySelectorAll("[id]")) pageIds.add(el.id);
    for (const [i, el] of elementList.entries()) {
      if (!el.isConnected) continue;
      const r = el.getBoundingClientRect();
      if (!(r.width > 0 || r.height > 0)) continue;
      const cs = getComputedStyle(el);
      const visible = cs.visibility !== "hidden" && cs.display !== "none" && effectiveOpacity(el, cache) > 0.01;
      const user = el instanceof SVGElement ? toUser(el, r) : null;
      out.push([i, [r.x, r.y, r.width, r.height].map(round), user && user.map(round), visible]);
    }
    return out;
  }

  // Every element seen so far; call it after the last measure().
  function describe() {
    elements();
    return descriptions;
  }

  // How far the font box (ascent + descent) of the text in `el` reaches below its lines: it
  // is centred on them and higher than a small line-height, which cuts nothing off.
  let textMetrics = null;
  function fontOverhang(el) {
    textMetrics ||= new OffscreenCanvas(1, 1).getContext("2d");
    let max = 0;
    const texts = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) {
      if (!texts.currentNode.data.trim()) continue;
      const cs = getComputedStyle(texts.currentNode.parentElement);
      const lineHeight = parseFloat(cs.lineHeight); // NaN for "normal", which always fits
      textMetrics.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
      const m = textMetrics.measureText("x");
      const overhang = (m.fontBoundingBoxAscent + m.fontBoundingBoxDescent - lineHeight) / 2;
      if (overhang > max) max = overhang;
    }
    return max;
  }

  // HTML text overflow: elements with their own text whose content is larger than the box.
  function htmlOverflow() {
    const out = [];
    for (const [i, el] of elements().entries()) {
      if (el instanceof SVGElement) continue;
      const ownText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
      if (!ownText || el.clientWidth === 0) continue;
      const dx = el.scrollWidth - el.clientWidth;
      let dy = el.scrollHeight - el.clientHeight;
      if (dy > 1 && getComputedStyle(el).overflowY === "visible" && dy <= fontOverhang(el) + 1) dy = 0;
      if (dx > 1 || dy > 1) out.push([i, dx, dy]);
    }
    return out;
  }

  // play(), reverse() and updatePlaybackRate() of the page take effect at the next real
  // frame: until then `playbackRate` is the old one.
  async function seekSettled(t) {
    const pending = document.getAnimations().filter(
      (a) => a.pending && a.timeline === document.timeline && !settleAnims.has(a),
    );
    await Promise.allSettled(pending.map((a) => a.ready));
    return seek(t);
  }

  // Wait for real (compositor) frames. requestAnimationFrame and timers are faked by the
  // Playwright clock, but Web Animations still tick on the real document timeline.
  // If an event handler (animationend, onfinish) starts an animation during settle, a new
  // one, a finished one again or an <svg> it inserts, re-seek at the same virtual time so it
  // is pinned at its first frame deterministically.
  async function settle(count = 2) {
    const MAX_ROUNDS = 4;
    for (let round = 0; round < MAX_ROUNDS; round++) {
      for (let i = 0; i < count; i++) {
        const a = document.documentElement.animate([{}, {}], { duration: 1 });
        settleAnims.add(a);
        try { await a.finished; } catch (e) { /* cancelled */ }
        a.cancel();
      }
      if (lastSeekT === null) break;
      const hasNew = document.getAnimations().some(
        (a) => !settleAnims.has(a) && a.timeline === document.timeline
          && a.playState === "running" && a.playbackRate !== 0,
      ) || outerSvgRoots().some((svg) => svg.pauseAnimations && !svg.animationsPaused());
      if (!hasNew) break;
      await seekSettled(lastSeekT);
    }
    return true;
  }

  // Lazy images that Chromium does not load: outside the viewport, or not rendered at all
  // (display: none, closed <details>).
  function isOffscreenLazy(img) {
    if (img.loading !== "lazy") return false;
    if (img.checkVisibility && !img.checkVisibility()) return true;
    const r = img.getBoundingClientRect();
    return r.bottom < 0 || r.right < 0 || r.top > window.innerHeight || r.left > window.innerWidth;
  }

  function isReady() {
    if (!fontsDone && document.fonts && document.fonts.status !== "loaded") return false;
    return [...document.images].every((img) => img.complete || isOffscreenLazy(img));
  }

  async function ready() {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    const imgs = [...document.images].filter((img) => !img.complete && !isOffscreenLazy(img));
    await Promise.all(
      imgs.map(
        (img) => new Promise((res) => {
          img.addEventListener("load", res, { once: true });
          img.addEventListener("error", res, { once: true });
        }),
      ),
    );
    return true;
  }

  // Limit measuring to one element's subtree (npm inspectPage({ locator })). Call before
  // anything else; the Python package never calls it.
  function scope(el) {
    scopeEl = el || null;
    elementList = null;
    indexOf = null;
    return true;
  }

  // Hand the page back after an inspection of a running app: restore animations that
  // seek() touched (paused ones were never touched; finished ones stay finished).
  function resume() {
    lastSeekT = null;
    for (const svg of pausedSvgs) if (svg.isConnected) svg.unpauseAnimations();
    pausedSvgs.clear();
    for (const a of document.getAnimations()) {
      const st = animState.get(a);
      if (!st || st.ignored) continue;
      if (st.origPlayState === "finished") {
        if (a.playState !== "finished") {
          try { a.finish(); } catch (e) { /* infinite */ }
        }
      } else if (st.origPlayState === "running" && a.playState === "paused") {
        const endTime = animationEnd(a);
        const cur = typeof a.currentTime === "number" ? a.currentTime : 0;
        if ((a.playbackRate > 0 && Number.isFinite(endTime) && cur >= endTime)
            || (a.playbackRate < 0 && cur <= 0)) {
          try { a.finish(); } catch (e) { /* infinite */ }
        } else {
          a.play();
        }
      }
    }
    return true;
  }

  window.__framesheet = {
    isSvgDoc, timings, seek: seekSettled, settle, measure, describe, animatedTargets, canvasRect, viewBox, htmlOverflow,
    isReady, ready, scope, resume,
    pageIds: () => [...pageIds],
    hasScript: () => document.querySelectorAll("script").length > 0,
    canvasCount: () => document.querySelectorAll("canvas").length,
  };
})();
