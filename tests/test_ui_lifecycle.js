// Zero-dependency Node regression suite for UI lifecycle, adaptive cadence,
// stale-source fail-safes, GPS consent/provenance, and service worker lifecycle.
// Run from any directory: node tests/test_ui_lifecycle.js
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const repoRoot = path.resolve(__dirname, "..");
const readRepoFile = (relPath) => fs.readFileSync(path.join(repoRoot, relPath), "utf8");

const engineSrcRaw = readRepoFile("static/js/nivis_engine.js");
const appUiSrcRaw = readRepoFile("static/js/app_ui.js");
const swSrc = readRepoFile("static/sw.js");
const cssSrc = readRepoFile("static/css/styles.css");

const EXPECTED_SW_CACHE = "nivis-v25-revokes-geofence";

// 0. Unsafe DOM sink scan
for (const [name, src] of [
  ["static/js/app_ui.js", appUiSrcRaw],
  ["static/js/nivis_engine.js", engineSrcRaw],
  ["static/sw.js", swSrc],
]) {
  const hits = src
    .split(/\r?\n/)
    .filter((l) => /\.innerHTML\b|\.outerHTML\b|document\.write|insertAdjacentHTML|\beval\s*\(|new\s+Function/.test(l));
  assert.strictEqual(hits.length, 0, `Unsafe DOM sinks in ${name}: ${hits.join(" | ")}`);
}
console.log("PASS 0: Unsafe DOM sink scan (0 hits)");

const engineSrc = engineSrcRaw.replace(/^export\s+/gm, "");
const appUiSrc = appUiSrcRaw.replace(/^import\s*\{[\s\S]*?\}\s*from\s*["'][^"']+["'];?/m, "");

function makeAppContext(opts = {}) {
  let nowPerf = opts.startPerfMs ?? 1000;
  let nowWall = opts.startWallMs ?? 1700000000000;
  const elements = new Map();
  const docListeners = new Map();
  const winListeners = new Map();
  let nextTimerId = 1;
  let nextRafId = 1;
  let nextVfcId = 1;
  let nextUrlId = 1;
  const timers = new Map();
  const rafs = new Map();
  const vfcs = new Map();
  const revokedUrls = [];
  const fetchCalls = [];
  let fullscreenEl = null;
  let exitFullscreenCalls = 0;
  let wakeLockCalls = 0;
  let wakeLockReleases = 0;
  const wakeLockBehavior = opts.wakeLockBehavior || "ok";
  const navBtns = [];
  const tabPanels = [];

  const makeClassList = (init = []) => {
    const s = new Set(init);
    return {
      add: (...c) => c.forEach((x) => s.add(x)),
      remove: (...c) => c.forEach((x) => s.delete(x)),
      toggle: (c, f) =>
        f === undefined ? (s.has(c) ? (s.delete(c), false) : (s.add(c), true)) : f ? (s.add(c), true) : (s.delete(c), false),
      contains: (c) => s.has(c),
    };
  };

  const makeCtx = (w = 480, h = 270) => {
    let filledBlack = false;
    return {
      fillStyle: "",
      strokeStyle: "",
      lineWidth: 1,
      font: "",
      fillRect(x, y, rw, rh) {
        if (x === 0 && y === 0 && rw === w && rh === h && this.fillStyle === "#040404") {
          filledBlack = true;
        }
      },
      strokeRect() {},
      clearRect() {},
      beginPath() {},
      moveTo() {},
      lineTo() {},
      closePath() {},
      stroke() {},
      fill() {},
      arc() {},
      ellipse() {},
      setLineDash() {},
      fillText() {},
      drawImage() {
        filledBlack = false;
      },
      measureText: (t) => ({ width: String(t).length * 7 }),
      createLinearGradient: () => ({ addColorStop() {} }),
      createRadialGradient: () => ({ addColorStop() {} }),
      save() {},
      restore() {},
      translate() {},
      scale() {},
      rotate() {},
      getImageData: (_x, _y, iw = w, ih = h) => {
        if (filledBlack) {
          filledBlack = false;
          const blk = new Uint8ClampedArray(iw * ih * 4);
          for (let i = 0; i < blk.length; i += 4) {
            blk[i] = 4;
            blk[i + 1] = 4;
            blk[i + 2] = 4;
            blk[i + 3] = 255;
          }
          return { width: iw, height: ih, data: blk };
        }
        return {
          width: iw,
          height: ih,
          data: opts.getFrameBytes ? opts.getFrameBytes(iw, ih) : new Uint8ClampedArray(iw * ih * 4),
        };
      },
      createImageData: (iw, ih) => ({ width: iw, height: ih, data: new Uint8ClampedArray(iw * ih * 4) }),
      putImageData() {},
    };
  };

  const makeEl = (id, tag = "div") => {
    if (elements.has(id)) return elements.get(id);
    const l = new Map();
    const el = {
      id,
      tagName: tag.toUpperCase(),
      value: "",
      checked: false,
      disabled: false,
      hidden: false,
      textContent: "",
      innerText: "",
      className: "",
      style: {},
      dataset: {},
      children: [],
      attributes: {},
      options: [{ text: "Scenario 1" }],
      selectedIndex: 0,
      width: 480,
      height: 270,
      readyState: 4,
      currentTime: 0,
      src: "",
      srcObject: null,
      paused: false,
      classList: makeClassList(id === "tab-live" ? ["active"] : []),
      addEventListener(t, fn) {
        if (!l.has(t)) l.set(t, []);
        l.get(t).push(fn);
      },
      removeEventListener() {},
      dispatch(t, e = {}) {
        (l.get(t) || []).forEach((fn) => fn(e));
      },
      appendChild(c) {
        this.children.push(c);
        return c;
      },
      append(...c) {
        this.children.push(...c);
      },
      replaceChildren(...c) {
        this.children = [...c];
      },
      setAttribute(k, v) {
        this.attributes[k] = String(v);
      },
      getAttribute(k) {
        return this.attributes[k] ?? null;
      },
      removeAttribute(k) {
        delete this.attributes[k];
      },
      getContext: () => makeCtx(el.width, el.height),
      play: opts.videoPlay || (async () => {}),
      pause() {
        this.paused = true;
      },
      load() {},
      querySelector: (sel) => (sel === "#corridorTable tbody" ? makeEl("__corridor_tbody", "tbody") : null),
      querySelectorAll: () => [],
      closest: () => null,
      focus() {},
      click() {
        this.dispatch("click", {});
      },
      requestFullscreen:
        opts.requestFullscreen ||
        (async function () {
          fullscreenEl = this;
        }),
      requestVideoFrameCallback(cb) {
        const h = nextVfcId++;
        vfcs.set(h, cb);
        return h;
      },
      cancelVideoFrameCallback(h) {
        vfcs.delete(h);
      },
    };
    if (id === "scenarioSelect") el.value = "led_glare_backlit_cattle";
    if (id === "tierSelect") el.value = "tier1_phone_rgb";
    if (id === "speedSlider") el.value = "0";
    if (id === "vehicleSelect") el.value = "passenger_car";
    if (id === "horizonSlider") el.value = "48";
    if (id === "postedSelect") el.value = "auto";
    elements.set(id, el);
    return el;
  };

  [
    "scenarioSelect",
    "tierSelect",
    "speedSlider",
    "vehicleSelect",
    "horizonSlider",
    "postedSelect",
    "tab-live",
    "tab-map",
    "tab-bench",
    "hiddenVideo",
    "srcCanvas",
    "baseCanvas",
    "nivisCanvas",
    "btnLogSanjaya",
    "btnSim",
    "btnCamera",
    "videoUpload",
    "gpsConsentCheckbox",
    "nightCockpit",
  ].forEach((id) => makeEl(id));

  const btnTabLive = makeEl("__nav_live", "button");
  btnTabLive.dataset.tab = "tab-live";
  btnTabLive.classList.add("active");
  const btnTabMap = makeEl("__nav_map", "button");
  btnTabMap.dataset.tab = "tab-map";
  navBtns.push(btnTabLive, btnTabMap);
  tabPanels.push(makeEl("tab-live"), makeEl("tab-map"), makeEl("tab-bench"));

  const document = {
    hidden: false,
    body: makeEl("body", "body"),
    get fullscreenElement() {
      return fullscreenEl;
    },
    exitFullscreen: async () => {
      exitFullscreenCalls++;
      fullscreenEl = null;
    },
    getElementById: (id) => makeEl(id),
    createElement: (t) => makeEl(`__tmp_${Math.random()}`, t),
    createElementNS: (_n, t) => makeEl(`__ns_${Math.random()}`, t),
    createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
    querySelector: (sel) => (sel === "#corridorTable tbody" ? makeEl("__corridor_tbody", "tbody") : null),
    querySelectorAll: (sel) => (sel === "nav.tabs button" ? navBtns : sel === ".tab-panel" ? tabPanels : []),
    addEventListener(t, fn) {
      if (!docListeners.has(t)) docListeners.set(t, []);
      docListeners.get(t).push(fn);
    },
    dispatch(t, e = {}) {
      (docListeners.get(t) || []).forEach((fn) => fn(e));
    },
  };

  const navigator = {
    mediaDevices: {
      enumerateDevices: async () => [],
      getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }),
    },
    geolocation: { watchPosition: () => 1, clearWatch() {} },
    serviceWorker: { register: async () => ({}) },
    onLine: true,
  };
  if (wakeLockBehavior !== "unsupported") {
    navigator.wakeLock = {
      async request(t) {
        assert.strictEqual(t, "screen");
        wakeLockCalls++;
        if (wakeLockBehavior === "reject") throw new Error("denied");
        return {
          released: false,
          async release() {
            this.released = true;
            wakeLockReleases++;
          },
          addEventListener() {},
        };
      },
    };
  }

  const sandbox = {
    console,
    Math,
    Date: class extends Date {
      constructor(...a) {
        super(...(a.length ? a : [nowWall]));
      }
      static now() {
        return nowWall;
      }
    },
    performance: { now: () => nowPerf },
    document,
    navigator,
    window: null,
    location: { origin: "http://localhost:8000", protocol: "http:", host: "localhost:8000", href: "http://localhost:8000/" },
    URL: { createObjectURL: () => `blob:mock-${nextUrlId++}`, revokeObjectURL: (u) => revokedUrls.push(u) },
    AbortController: globalThis.AbortController,
    Uint8ClampedArray,
    Uint8Array,
    Float32Array,
    Int32Array,
    Map,
    Set,
    Array,
    Object,
    Number,
    String,
    Boolean,
    JSON,
    Promise,
    RegExp,
    Error,
    RangeError,
    setTimeout: (fn, ms) => {
      const id = nextTimerId++;
      timers.set(id, { fn, ms });
      return id;
    },
    clearTimeout: (id) => timers.delete(id),
    requestAnimationFrame: (fn) => {
      const id = nextRafId++;
      rafs.set(id, fn);
      return id;
    },
    cancelAnimationFrame: (id) => rafs.delete(id),
    localStorage: opts.localStorage,
    L: opts.L,
    fetch: async (url, init) => {
      fetchCalls.push({ url, init });
      if (opts.fetchHandler) return opts.fetchHandler(url, init);
      if (String(url).includes("/api/sanjaya/log")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ status: "logged", total_live_logs: fetchCalls.length, event: JSON.parse(init.body) }),
        };
      }
      return { ok: true, status: 200, json: async () => ({ corridors: [], features: [], summary: {} }) };
    },
    alert() {},
    AudioContext: undefined,
    webkitAudioContext: undefined,
    crypto: { randomUUID: () => `00000000-0000-4000-8000-${String(fetchCalls.length).padStart(12, "0")}` },
    addEventListener(t, fn) {
      if (!winListeners.has(t)) winListeners.set(t, []);
      winListeners.get(t).push(fn);
    },
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(engineSrc, sandbox, { filename: "nivis_engine.js" });
  vm.runInContext(appUiSrc, sandbox, { filename: "app_ui.js" });
  vm.runInContext("cancelScheduledLoop()", sandbox);

  return {
    sandbox,
    document,
    elements,
    timers,
    rafs,
    vfcs,
    revokedUrls,
    fetchCalls,
    btnTabLive,
    btnTabMap,
    setNowPerf: (v) => {
      nowPerf = v;
    },
    getFullscreenEl: () => fullscreenEl,
    setFullscreenEl: (el) => {
      fullscreenEl = el;
    },
    getExitFsCalls: () => exitFullscreenCalls,
    getWakeLockStats: () => ({ calls: wakeLockCalls, releases: wakeLockReleases }),
    fireNextVfc: () => {
      const e = [...vfcs.entries()];
      vfcs.clear();
      e.forEach(([, cb]) => cb(nowPerf, {}));
    },
    eval: (c) => vm.runInContext(c, sandbox),
  };
}

function makeFrameBytes(w, h, mode = "daytime") {
  const buf = new Uint8ClampedArray(w * h * 4);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      const tex = (((x * 3 + y * 5) % 7) - 3) * 2;
      let r = 24 + tex;
      let g = 26 + tex;
      let b = 30 + tex;
      if (mode === "glare") {
        if (x > w * 0.15 && x < w * 0.35 && y > h * 0.35 && y < h * 0.52) {
          r = 255;
          g = 255;
          b = 255;
        }
      } else if (mode === "daytime") {
        r = 128 + tex * 3;
        g = 132 + tex * 3;
        b = 136 + tex * 3;
        if (x % 40 < 4 && y > h * 0.5) {
          r = 215;
          g = 215;
          b = 210;
        }
      } else if (mode === "black") {
        r = 2;
        g = 2;
        b = 2;
      } else if (mode === "obstacle") {
        r = 14 + tex;
        g = 16 + tex;
        b = 20 + tex;
        if (x >= 250 && x < 280 && y >= 135 && y < 225) {
          r = 190;
          g = 190;
          b = 190;
        }
      } else if (mode === "weak") {
        const checker = (((x >> 2) ^ (y >> 2)) & 1) ? 10 : -10;
        r = 24 + checker;
        g = 24 + checker;
        b = 24 + checker;
      }
      buf[i] = Math.max(0, Math.min(255, r));
      buf[i + 1] = Math.max(0, Math.min(255, g));
      buf[i + 2] = Math.max(0, Math.min(255, b));
      buf[i + 3] = 255;
    }
  }
  return buf;
}

const flush = async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve();
};

(async () => {
  {
    const a = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    a.eval('inputMode="camera"; speedSlider.value="30"; hiddenVideo.readyState=4; hiddenVideo.currentTime=1; tick()');
    assert.strictEqual(a.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    const fix = (speed, age) => {
      a.sandbox.pos = { timestamp: a.eval("Date.now()") - age, coords: { speed, accuracy: 5, latitude: 20.1796, longitude: 85.6168 } };
      a.eval("updateCameraFix(pos); hiddenVideo.currentTime += 0.1; tick()");
    };
    fix(32, 0);
    assert.strictEqual(a.elements.get("hudSpeed").textContent, "115.2");
    // Known built-in/seeded blackspot within 500 m MUST alert during valid live-camera GPS
    assert.strictEqual(a.eval("Boolean(activeGeofenceAlert && activeGeofenceAlert.active)"), true);
    assert.strictEqual(a.eval("activeGeofenceAlert.corridorId"), "OD-NH16-KHD-01");
    // Non-live simulation logs must still be filtered out during live-camera checks
    assert.strictEqual(a.eval('isEligibleLiveGeofenceCorridor({ is_seeded: true, id: "S1" })'), true);
    assert.strictEqual(a.eval('isEligibleLiveGeofenceCorridor({ record_type: "session_logged_simulation", coordinate_source: "demo_fallback_khurda" })'), false);
    assert.strictEqual(a.eval('isEligibleLiveGeofenceCorridor({ record_type: "session_logged_live_camera", coordinate_source: "device_gps_unverified", geofence_qualified: true })'), true);
    assert.strictEqual(a.eval('isEligibleLiveGeofenceCorridor({ record_type: "session_logged_live_camera", coordinate_source: "device_gps_unverified", geofence_qualified: false })'), false);
    fix(null, 0);
    assert.strictEqual(a.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    fix(10, 4000);
    assert.strictEqual(a.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    assert.strictEqual(a.eval("activeGeofenceAlert"), null);
    assert.strictEqual(a.eval("evaluateSpeedPhysics({speedKmh:45, glareIndex:0, postedSpeedLimitKmh:10}).hudAdvisoryKmh"), 10);
    assert.strictEqual(a.eval('evaluateSpeedPhysics({speedKmh:45, glareIndex:0, lightingRegime:"daytime", curveRadiusM:10}).riskLevel'), "CAUTION");
    assert.strictEqual(a.eval("findNearestBlackspotAlert({lat:20.1796,lon:85.6168,maxSpeedKmh:20}).advisorySpeedKmh"), 20);
    console.log("PASS live GPS, geofence and advisory bounds");
  }
  {
    // Queue replay test: explicitly clear pendingLogPayload before second click so replay MUST come from failedLogQueue
    const a = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    const sent = [];
    a.sandbox.crypto.randomUUID = () => "key-" + sent.length;
    a.sandbox.fetch = async (url, opts) => {
      sent.push(JSON.parse(opts.body));
      return { ok: sent.length > 1, status: sent.length > 1 ? 200 : 503, json: async () => ({ total_live_logs: 1 }) };
    };
    a.eval('invalidateSessionMetrics(); speedSlider.value="30"; tick()');
    a.elements.get("btnLogSanjaya").click();
    await flush();
    assert.strictEqual(sent.length, 1);
    assert.strictEqual(a.eval("failedLogQueue.length"), 1);

    a.eval('invalidateSessionMetrics(); pendingLogPayload = null; speedSlider.value="60"; tick()');
    assert.strictEqual(a.eval("pendingLogPayload"), null);
    assert.strictEqual(a.eval("failedLogQueue.length"), 1);
    a.elements.get("btnLogSanjaya").click();
    await flush();
    assert.strictEqual(sent.length, 2);
    assert.deepStrictEqual(sent[1], sent[0]);
    assert.strictEqual(a.eval("failedLogQueue.length"), 0);
    console.log("PASS queue replay from failedLogQueue after pendingLogPayload cleared");
  }
  {
    // Revoke retention & retry: key stays in pendingRevokeKeys on 503 and on purged:false, clears only on purged:true
    const a = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    let callNum = 0;
    a.sandbox.fetch = async (url, opts) => {
      callNum++;
      if (callNum === 1) return { ok: false, status: 503, json: async () => ({ error: "unavailable" }) };
      if (callNum === 2) return { ok: true, status: 200, json: async () => ({ status: "revoked", purged: false }) };
      return { ok: true, status: 200, json: async () => ({ status: "revoked", purged: true }) };
    };
    await a.eval('revokeGpsLogOnServer("rev-key-1")');
    assert.strictEqual(a.eval('pendingRevokeKeys.has("rev-key-1")'), true);
    await a.eval('flushPendingRevokes()');
    await flush();
    assert.strictEqual(a.eval('pendingRevokeKeys.has("rev-key-1")'), true);
    await a.eval('flushPendingRevokes()');
    await flush();
    assert.strictEqual(a.eval('pendingRevokeKeys.has("rev-key-1")'), false);
    assert.strictEqual(callNum, 3);
    console.log("PASS revoke retention & retry until server confirms purged=true");
  }
  {
    // Tier 2 selection preserved across camera mode -> simulation return
    const a = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    a.elements.get("tierSelect").value = "tier2_nir_850nm";
    a.elements.get("tierSelect").dispatch("change");
    assert.strictEqual(a.eval("getEffectiveSensorTier()"), "tier2_nir_850nm");
    a.eval('inputMode = "camera"; updateSourceAndLogMeta();');
    assert.strictEqual(a.elements.get("tierSelect").value, "tier2_nir_850nm");
    assert.strictEqual(a.eval("getEffectiveSensorTier()"), "tier1_phone_rgb");
    assert.strictEqual(a.elements.get("previewTierBadge").textContent, "TIER 1");
    a.elements.get("btnSim").click();
    assert.strictEqual(a.elements.get("tierSelect").value, "tier2_nir_850nm");
    assert.strictEqual(a.eval("getEffectiveSensorTier()"), "tier2_nir_850nm");
    assert.strictEqual(a.elements.get("previewTierBadge").textContent, "TIER 2 NIR");
    console.log("PASS Tier 2 selection preserved across camera -> sim switch");
  }

  // FINDING 1: Physics-only ticks use per-tick dtS (not cumulative elapsed time)
  {
    const app = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    const dtLog = [];
    app.sandbox.__recordDt = (dt) => dtLog.push(dt);
    app.eval(`
      const _origUpd = hysteresis.update.bind(hysteresis);
      hysteresis.update = function(arg) { __recordDt(arg.dtS); return _origUpd(arg); };
      inputMode = "camera"; currentTargetFps = 5; lastTickMs = null; lastPhysicsTickMs = null;
      lastVideoArrivalMs = null; videoFrameCbHandle = null; hiddenVideo.readyState = 4; speedSlider.value = "40";
    `);
    app.setNowPerf(1000);
    app.eval("hiddenVideo.currentTime = 1.0; tick();");
    for (let i = 1; i <= 5; i++) {
      app.setNowPerf(1000 + i * 100);
      app.eval("forcePhysicsRefresh = true; tick();");
    }
    assert.strictEqual(dtLog.length, 6);
    for (let i = 1; i <= 5; i++) {
      assert.ok(Math.abs(dtLog[i] - 0.1) < 1e-6, `Physics tick ${i} expected dtS=0.1, got ${dtLog[i]}`);
    }
    assert.strictEqual(app.eval("lastTickMs"), 1000);
    assert.strictEqual(app.eval("lastPhysicsTickMs"), 1500);
    console.log("PASS F1: Physics-only ticks use per-tick dtS (0.1s each, not cumulative 0.1..0.5s)");
  }

  // FINDING 2: Older upload resolving/rejecting after source switch cannot override active source
  {
    const resolvers = [];
    let playCall = 0;
    const app = makeAppContext({
      videoPlay: () =>
        new Promise((res, rej) => {
          playCall++;
          resolvers.push({ n: playCall, res, rej });
        }),
    });
    app.elements.get("videoUpload").dispatch("change", { target: { files: [{ name: "A.mp4" }] } });
    const urlA = app.eval("activeVideoObjectUrl");
    app.elements.get("btnSim").click();
    assert.strictEqual(app.eval("inputMode"), "sim");
    assert.ok(app.revokedUrls.includes(urlA));
    resolvers[0].res();
    await flush();
    assert.strictEqual(app.eval("inputMode"), "sim");
    assert.strictEqual(app.eval("videoFrameCbHandle"), null);

    resolvers.length = 0;
    app.elements.get("videoUpload").dispatch("change", { target: { files: [{ name: "B.mp4" }] } });
    const urlB = app.eval("activeVideoObjectUrl");
    app.elements.get("videoUpload").dispatch("change", { target: { files: [{ name: "C.mp4" }] } });
    const urlC = app.eval("activeVideoObjectUrl");
    resolvers[0].rej(new Error("aborted"));
    await flush();
    assert.strictEqual(app.eval("activeVideoObjectUrl"), urlC);
    assert.ok(app.revokedUrls.includes(urlB));
    resolvers[1].res();
    await flush();
    assert.strictEqual(app.eval("inputMode"), "video");
    assert.strictEqual(app.eval("activeVideoObjectUrl"), urlC);
    console.log("PASS F2: Stale upload A (resolved) cannot override sim; stale upload B (rejected) cannot tear down upload C");
  }

  // FINDING 3: Scenario/source change invalidates metrics & blocks immediate logging
  {
    const app = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    app.eval('inputMode = "sim"; speedSlider.value = "40"; tick();');
    assert.ok(app.eval("latestMetrics !== null && latestMetrics.gen === sessionGen"));

    app.elements.get("scenarioSelect").value = "clear_night_highway";
    app.elements.get("scenarioSelect").dispatch("change");
    assert.strictEqual(app.eval("latestMetrics"), null);
    app.elements.get("btnLogSanjaya").click();
    await flush();
    assert.strictEqual(app.fetchCalls.filter((c) => String(c.url).includes("/api/sanjaya/log")).length, 0);

    app.eval("tick();");
    app.elements.get("btnLogSanjaya").click();
    await flush();
    assert.strictEqual(app.fetchCalls.filter((c) => String(c.url).includes("/api/sanjaya/log")).length, 1);

    app.eval("sessionGen++;");
    app.elements.get("btnLogSanjaya").click();
    await flush();
    assert.strictEqual(app.fetchCalls.filter((c) => String(c.url).includes("/api/sanjaya/log")).length, 1);

    app.eval("tick();");
    assert.ok(app.eval("latestMetrics !== null"));
    app.elements.get("btnSim").click();
    assert.strictEqual(app.eval("latestMetrics"), null);

    // Toggling btnOcclude invalidates metrics, resets timing/hysteresis/temporal stack, and blocks immediate logging
    app.eval("tick();");
    assert.ok(app.eval("latestMetrics !== null && latestMetrics.gen === sessionGen"));
    app.eval("hysteresis.warningActive = true; hysteresis.highOhiElapsedS = 0.7;");
    app.elements.get("btnOcclude").click();
    assert.strictEqual(app.eval("latestMetrics"), null);
    assert.strictEqual(app.eval("lastVisionOut"), null);
    assert.strictEqual(app.eval("pendingLogPayload"), null);
    assert.strictEqual(app.eval("lastTickMs"), null);
    assert.strictEqual(app.eval("lastPhysicsTickMs"), null);
    assert.strictEqual(app.eval("processor.ringCount"), 0);
    assert.strictEqual(app.eval("hysteresis.warningActive"), false);
    assert.strictEqual(app.eval("hysteresis.highOhiElapsedS"), 0);
    app.elements.get("btnLogSanjaya").click();
    await flush();
    assert.strictEqual(app.fetchCalls.filter((c) => String(c.url).includes("/api/sanjaya/log")).length, 1);
    app.eval("tick();");
    assert.strictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    app.elements.get("btnOcclude").click();
    assert.strictEqual(app.eval("latestMetrics"), null);
    app.eval("tick();");
    assert.notStrictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    app.elements.get("btnLogSanjaya").click();
    await flush();
    assert.strictEqual(app.fetchCalls.filter((c) => String(c.url).includes("/api/sanjaya/log")).length, 2);
    console.log("PASS F3: Scenario/source/occlusion changes invalidate metrics and independently block stale logging");
  }

  // FINDING 4: Hidden-tab / non-Live-tab resume resets temporal history, hysteresis, and requires fresh frame
  {
    const app = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    app.eval(`
      inputMode = "camera"; currentTargetFps = 5; lastTickMs = null; lastPhysicsTickMs = null;
      lastVideoArrivalMs = null; videoFrameCbHandle = null; hiddenVideo.readyState = 4;
      Object.assign(gpsState, {speedKmh: 40, accuracyM: 8, lastFixMs: Date.now()});
      hiddenVideo.currentTime = 1.0; tick();
      hiddenVideo.currentTime = 1.2; tick();
      hysteresis.warningActive = true;
      hysteresis.highOhiElapsedS = 0.9;
    `);
    assert.strictEqual(app.eval("processor.ringCount"), 2);
    app.document.hidden = true;
    app.document.dispatch("visibilitychange");
    app.document.hidden = false;
    app.document.dispatch("visibilitychange");
    assert.strictEqual(app.eval("processor.ringCount"), 0);
    assert.strictEqual(app.eval("hysteresis.warningActive"), false);
    assert.strictEqual(app.eval("hysteresis.highOhiElapsedS"), 0);
    assert.strictEqual(app.eval("lastTickMs"), null);
    assert.strictEqual(app.eval("lastPhysicsTickMs"), null);
    assert.strictEqual(app.eval("latestMetrics"), null);

    app.setNowPerf(1500);
    app.eval("tick();");
    assert.strictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");

    app.setNowPerf(1600);
    app.fireNextVfc();
    app.eval("hiddenVideo.currentTime = 1.4; tick();");
    assert.notStrictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    // Logging works again after fresh post-resume frame
    app.elements.get("btnLogSanjaya").click();
    await flush();
    assert.strictEqual(app.fetchCalls.filter((c) => String(c.url).includes("/api/sanjaya/log")).length, 1);

    app.eval("hysteresis.warningActive = true; hysteresis.highOhiElapsedS = 0.8;");
    app.btnTabMap.click();
    app.eval("tick();");
    app.btnTabLive.click();
    assert.strictEqual(app.eval("processor.ringCount"), 0);
    assert.strictEqual(app.eval("hysteresis.warningActive"), false);
    assert.strictEqual(app.eval("latestMetrics"), null);
    console.log("PASS F4: Hidden-tab and non-Live-tab resume reset temporal stack + hysteresis, require fresh frame, allow log after recovery");
  }

  // FINDING 5: Frozen / paused uploaded video -> UNASSESSABLE and recovers on fresh frame
  {
    const app = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    app.eval(`
      inputMode = "video"; currentTargetFps = 5; lastTickMs = null; lastPhysicsTickMs = null;
      lastVideoArrivalMs = null; videoFrameCbHandle = null; hiddenVideo.readyState = 4;
      hiddenVideo.paused = false; speedSlider.value = "40";
    `);
    app.setNowPerf(1000);
    app.eval("hiddenVideo.currentTime = 1.0; tick();");
    assert.notStrictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    app.setNowPerf(1750);
    app.eval("tick();");
    assert.strictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    assert.ok(app.eval("latestMetrics.physics.unassessableReason").includes("Uploaded video frame stale"));
    app.setNowPerf(1850);
    app.eval("hiddenVideo.currentTime = 1.2; tick();");
    assert.notStrictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    app.setNowPerf(1900);
    app.eval("hiddenVideo.paused = true; tick();");
    assert.strictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    assert.ok(app.eval("latestMetrics.physics.unassessableReason").includes("paused"));
    app.setNowPerf(2000);
    app.eval("hiddenVideo.paused = false; hiddenVideo.currentTime = 1.4; tick();");
    assert.notStrictEqual(app.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    console.log("PASS F5: Uploaded video stalled/paused -> UNASSESSABLE; recovers on fresh frame");
  }

  // FINDING 6: Pending heavy_rain confirmation boosts cadence 2 -> 15 FPS, confirms, and decays cleanly
  {
    const app = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "obstacle") });
    app.eval(`
      const hrId = Object.keys(SCENARIO_META).find(k => SCENARIO_META[k].weather === "heavy_rain");
      scenarioSelect.value = hrId; inputMode = "sim"; speedSlider.value = "0";
      currentTargetFps = 2; lastTickMs = null; lastPhysicsTickMs = null; processor.reset();
    `);
    app.setNowPerf(1000);
    app.eval("tick();");
    assert.strictEqual(app.eval("processor.persistCount"), 1);
    assert.strictEqual(app.eval("latestMetrics.out.nivis.detected"), false);
    assert.strictEqual(app.eval("currentTargetFps"), 15);
    app.setNowPerf(1067);
    app.eval("tick();");
    assert.strictEqual(app.eval("processor.persistCount"), 2);
    assert.strictEqual(app.eval("latestMetrics.out.nivis.detected"), true);
    assert.strictEqual(app.eval("currentTargetFps"), 15);
    const fpsIdle = app.eval(
      'computeTargetFps({ speedKmh: 0, occluded: false, metrics: { out: { unassessable: false, glareIndex: 0.02, nivis: { detected: false } }, physics: { riskLevel: "SAFE", visionStatus: "OK", ohi: 0.3 } }, persistPending: false })'
    );
    const fpsPend = app.eval(
      'computeTargetFps({ speedKmh: 0, occluded: false, metrics: { out: { unassessable: false, glareIndex: 0.02, nivis: { detected: false } }, physics: { riskLevel: "SAFE", visionStatus: "OK", ohi: 0.3 } }, persistPending: true })'
    );
    assert.strictEqual(fpsIdle, 2);
    assert.strictEqual(fpsPend, 15);

    const ectx = { performance: { now: () => 1000 }, Math, Float32Array, Uint8ClampedArray, Uint8Array, Array, Object, Number, String, Boolean, RangeError };
    vm.createContext(ectx);
    vm.runInContext(engineSrc, ectx);
    const proc = vm.runInContext("new OnDeviceNivisProcessor()", ectx);
    proc.persistCount = 1;
    proc.prevWidthPx = 42;
    proc.processFrame(makeFrameBytes(480, 270, "weak"), { sensorTier: "tier1_phone_rgb", weather: "heavy_rain", fps: 15, horizonFrac: 0.48, width: 480, height: 270 });
    assert.strictEqual(proc.persistCount, 0);
    assert.strictEqual(proc.prevWidthPx, null);
    console.log("PASS F6: Pending heavy_rain confirmation escalates 2 -> 15 FPS; weak frame decays 1 -> 0 and clears prevWidthPx");
  }

  // FINDING 7: HUD fullscreen request race
  {
    const fsResolvers = [];
    const app = makeAppContext({
      requestFullscreen: function () {
        const el = this;
        return new Promise((res, rej) => fsResolvers.push({ el, res, rej }));
      },
    });
    const openP = app.eval("openNightHud()");
    await app.eval("closeNightHud()");
    app.setFullscreenEl(app.elements.get("nightCockpit"));
    fsResolvers[0].res();
    await openP;
    assert.strictEqual(app.getExitFsCalls(), 1);
    assert.strictEqual(app.getFullscreenEl(), null);
    assert.strictEqual(app.getWakeLockStats().calls, 0);

    fsResolvers.length = 0;
    const p1 = app.eval("openNightHud()");
    await app.eval("closeNightHud()");
    const exitBefore = app.getExitFsCalls();
    const p2 = app.eval("openNightHud()");
    app.setFullscreenEl(app.elements.get("nightCockpit"));
    fsResolvers[0].res();
    await p1;
    assert.strictEqual(app.getExitFsCalls(), exitBefore);
    fsResolvers[1].res();
    await p2;
    assert.strictEqual(app.getWakeLockStats().calls, 1);
    await app.eval("closeNightHud()");

    const appRej = makeAppContext({ requestFullscreen: async () => { throw new Error("blocked"); } });
    await appRej.eval("openNightHud()");
    assert.strictEqual(appRej.eval("nightHudOpen"), true);
    assert.strictEqual(appRej.getWakeLockStats().calls, 0);
    console.log("PASS F7: HUD fullscreen race (close-before-resolve exits, stale request spares new HUD, reject handled)");
  }

  // FINDING 8: CSS .seg-btn minimum 48x48 on desktop and mobile
  {
    const allMatches = cssSrc.match(/\.seg-btn\s*\{[^}]*\}/g) || [];
    assert.ok(allMatches.length >= 2);
    for (const m of allMatches) {
      assert.ok(/min-width:\s*48px/.test(m), `Missing min-width: 48px: ${m}`);
      assert.ok(/min-height:\s*48px/.test(m), `Missing min-height: 48px: ${m}`);
    }
    console.log(`PASS F8: All ${allMatches.length} .seg-btn CSS rules enforce min-width: 48px and min-height: 48px`);
  }

  // REGRESSION CHECKS
  {
    const app = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "glare") });
    app.sandbox.__origReset = app.eval("processor.resetTemporalStack.bind(processor)");
    app.sandbox.__rc = 0;
    app.sandbox.__gb = null;
    app.sandbox.__ga = null;
    app.eval(
      'processor.resetTemporalStack = function() { __rc++; __gb = processor.smoothedGlare; __origReset(); __ga = processor.smoothedGlare; }; inputMode="camera"; currentTargetFps=2; lastTickMs=null; lastVideoArrivalMs=null; videoFrameCbHandle=null; hiddenVideo.readyState=4; speedSlider.value="0";'
    );
    app.setNowPerf(1000);
    app.eval("hiddenVideo.currentTime=0.0; tick();");
    app.eval("currentTargetFps=2;");
    app.setNowPerf(1500);
    app.eval("hiddenVideo.currentTime=0.5; tick();");
    assert.strictEqual(app.sandbox.__rc, 0);
    app.eval("currentTargetFps=2;");
    app.setNowPerf(2300);
    app.eval("hiddenVideo.currentTime=1.3; tick();");
    assert.strictEqual(app.sandbox.__rc, 1);
    assert.strictEqual(app.sandbox.__ga, app.sandbox.__gb);

    for (const { fps, okAge, staleAge } of [
      { fps: 15, okAge: 749, staleAge: 750 },
      { fps: 5, okAge: 749, staleAge: 750 },
      { fps: 2, okAge: 1499, staleAge: 1500 },
    ]) {
      const a = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
      a.eval(`inputMode="camera"; currentTargetFps=${fps}; lastTickMs=null; lastVideoArrivalMs=null; videoFrameCbHandle=null; hiddenVideo.readyState=4; Object.assign(gpsState, {speedKmh: ${fps === 2 ? 0 : 40}, accuracyM: 8, lastFixMs: Date.now()});`);
      a.setNowPerf(1000);
      a.eval("hiddenVideo.currentTime=1.0; tick();");
      a.eval(`currentTargetFps=${fps};`);
      a.setNowPerf(1000 + okAge);
      a.eval("tick();");
      assert.notStrictEqual(a.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
      a.eval(`currentTargetFps=${fps};`);
      a.setNowPerf(1000 + staleAge);
      a.eval("tick();");
      assert.strictEqual(a.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
      a.setNowPerf(1000 + staleAge + 100);
      a.eval("hiddenVideo.currentTime=2.0; tick();");
      assert.notStrictEqual(a.eval("latestMetrics.physics.riskLevel"), "UNASSESSABLE");
    }

    const ag = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    ag.eval('inputMode="camera"; gpsState.lat=20.123456; gpsState.lon=85.654321; gpsState.speedKmh=12; gpsState.accuracyM=8; gpsState.lastFixMs=Date.now(); hiddenVideo.readyState=4; hiddenVideo.currentTime=1.0; tick();');
    ag.elements.get("btnLogSanjaya").click();
    await flush();
    let logBody = JSON.parse(ag.fetchCalls.find((c) => String(c.url).includes("/api/sanjaya/log")).init.body);
    assert.strictEqual(logBody.coordinate_source, "demo_fallback_khurda");
    assert.strictEqual(logBody.gps_consent, false);

    ag.elements.get("gpsConsentCheckbox").checked = true;
    ag.elements.get("btnLogSanjaya").click();
    await flush();
    logBody = JSON.parse(ag.fetchCalls.filter((c) => String(c.url).includes("/api/sanjaya/log"))[1].init.body);
    assert.strictEqual(logBody.coordinate_source, "device_gps_unverified");
    assert.strictEqual(logBody.gps_consent, true);
    assert.strictEqual(logBody.speed_kmh, 12);
    assert.strictEqual(logBody.lat, 20.123);
    assert.strictEqual(logBody.lon, 85.654);

    const ar = makeAppContext({ getFrameBytes: (w, h) => makeFrameBytes(w, h, "daytime") });
    ar.eval('inputMode="camera"; currentTargetFps=5; lastTickMs=1000; startVideoFrameTracking();');
    ar.setNowPerf(1033);
    ar.fireNextVfc();
    assert.strictEqual(ar.timers.size + ar.rafs.size, 0);
    ar.setNowPerf(1200);
    ar.fireNextVfc();
    assert.strictEqual(ar.timers.size + ar.rafs.size, 1);
    ar.document.hidden = true;
    ar.document.dispatch("visibilitychange");
    assert.strictEqual(ar.timers.size + ar.rafs.size + ar.vfcs.size, 0);
    ar.document.hidden = false;
    ar.document.dispatch("visibilitychange");
    assert.strictEqual(ar.timers.size + ar.rafs.size, 1);
    assert.strictEqual(ar.vfcs.size, 1);

    // Service worker lifecycle & isolation
    const listeners = {};
    const cacheStore = new Map([["nivis-v6-perf-lifecycle", {}], ["other-app-v1", {}]]);
    let failAddAll = true;
    const swCtx = {
      URL,
      Promise,
      console,
      self: null,
      caches: {
        async open(n) {
          if (!cacheStore.has(n)) cacheStore.set(n, {});
          return {
            async addAll() {
              if (failAddAll) throw new Error("fail");
            },
            async put() {},
            async match() {
              return null;
            },
          };
        },
        async keys() {
          return [...cacheStore.keys()];
        },
        async delete(n) {
          return cacheStore.delete(n);
        },
      },
      fetch: async () => ({ status: 200 }),
      addEventListener(t, fn) {
        listeners[t] = fn;
      },
      skipWaiting() {},
      clients: { claim: async () => {} },
    };
    swCtx.self = swCtx;
    vm.createContext(swCtx);
    vm.runInContext(swSrc, swCtx);
    assert.strictEqual(vm.runInContext("CACHE_NAME", swCtx), EXPECTED_SW_CACHE);
    assert.strictEqual(vm.runInContext("CACHE_PREFIX", swCtx), "nivis-");
    let rej = false;
    let p;
    listeners.install({ waitUntil: (pr) => { p = pr; } });
    try {
      await p;
    } catch {
      rej = true;
    }
    assert.strictEqual(rej, true);
    failAddAll = false;
    listeners.install({ waitUntil: (pr) => { p = pr; } });
    await p;
    listeners.activate({ waitUntil: (pr) => { p = pr; } });
    await p;
    assert.strictEqual(cacheStore.has("nivis-v6-perf-lifecycle"), false);
    assert.strictEqual(cacheStore.has("other-app-v1"), true);
    assert.strictEqual(cacheStore.has(EXPECTED_SW_CACHE), true);
    let apiIntercept = false;
    listeners.fetch({ request: { method: "GET", url: "http://localhost:8000/api/corridors" }, respondWith: () => { apiIntercept = true; } });
    assert.strictEqual(apiIntercept, false);
    let staticResp = null;
    listeners.fetch({ request: { method: "GET", url: "http://localhost:8000/index.html" }, respondWith: (r) => { staticResp = r; } });
    assert.strictEqual((await staticResp).status, 200);

    // Engine buffer reuse + RangeError + occluded
    const ectx = { performance: { now: () => 1000 }, Math, Float32Array, Uint8ClampedArray, Uint8Array, Array, Object, Number, String, Boolean, RangeError };
    vm.createContext(ectx);
    vm.runInContext(engineSrc, ectx);
    const proc = vm.runInContext("new OnDeviceNivisProcessor()", ectx);
    const d480 = makeFrameBytes(480, 270, "daytime");
    proc.processFrame(d480, { sensorTier: "tier1_phone_rgb", weather: "dry", fps: 15, horizonFrac: 0.48, width: 480, height: 270 });
    const cRef = proc.curr;
    proc.processFrame(d480, { sensorTier: "tier1_phone_rgb", weather: "dry", fps: 15, horizonFrac: 0.48, width: 480, height: 270 });
    assert.strictEqual(proc.curr, cRef);
    assert.strictEqual(
      proc.processFrame(makeFrameBytes(160, 90, "black"), { sensorTier: "tier1_phone_rgb", weather: "dry", fps: 15, horizonFrac: 0.48, width: 160, height: 90 }).unassessable,
      true
    );
    let threw = false;
    try {
      proc.processFrame(new Uint8ClampedArray(10), { sensorTier: "tier1_phone_rgb", weather: "dry", fps: 15, horizonFrac: 0.48, width: 160, height: 90 });
    } catch (e) {
      threw = e instanceof RangeError;
    }
    assert.strictEqual(threw, true);

    console.log(`PASS REG: temporal reset, stale camera 15/5/2 FPS, GPS consent/coarsening, rVFC, SW (${EXPECTED_SW_CACHE}), buffer reuse, occluded, RangeError`);
  }

  // MAP: 4 Sourcery review findings (authoritative empty clears cache, failed fetch preserves cache,
  // online->offline visibility switch, toggle-back recovery, startup cache restore, empty state, stale reqId)
  {
    const makeStore = (init = {}) => {
      const m = new Map(Object.entries(init));
      return {
        getItem: (k) => (m.has(k) ? m.get(k) : null),
        setItem: (k, v) => m.set(k, String(v)),
        removeItem: (k) => m.delete(k),
        has: (k) => m.has(k),
      };
    };
    const makeMockLeaflet = () => {
      const tileHandlers = {};
      const markers = [];
      const mapObj = {
        setView() { return mapObj; },
        invalidateSize() {},
        removeLayer() {},
      };
      const tileObj = {
        addTo() { return tileObj; },
        on(evt, fn) { tileHandlers[evt] = fn; return tileObj; },
      };
      return {
        tileHandlers,
        markers,
        L: {
          map: () => mapObj,
          tileLayer: () => tileObj,
          circleMarker: () => {
            const mk = { addTo() { markers.push(mk); return mk; }, bindPopup() { return mk; } };
            return mk;
          },
        },
      };
    };
    const sampleCorridor = {
      id: "OD-NH16-KHD-01",
      name: "NH-16 Khurda-Jatni",
      district: "Khurda, Odisha",
      road_type: "National Highway",
      lat: 20.1825,
      lon: 85.6168,
      avg_night_speed_kmh: 84,
      measured_d_vis_m: 34,
      peak_ohi: 2.48,
      recommended_fix: "Median screen",
      est_fix_cost_inr: 145000,
      severity: "CRITICAL",
      record_type: "seeded_illustrative",
      coordinate_source: "corridor_reference_coords",
      is_seeded: true,
    };

    // 1. Authoritative empty response clears persisted cache & prevents resurrection via loadOfflineGeofenceCorridors
    {
      const ls = makeStore({ nivis_corridors_cache: JSON.stringify([sampleCorridor]) });
      const a = makeAppContext({
        localStorage: ls,
        fetchHandler: async (url) => {
          if (String(url).includes("/api/corridors")) {
            return { ok: true, status: 200, json: async () => ({ corridors: [] }) };
          }
          return { ok: true, status: 200, json: async () => ({ selected_corridors: [], deferred_corridors: [], summary: {}, allocated_inr: 0, budget_inr: 500000 }) };
        },
      });
      await vm.runInContext("initOrRefreshMap()", a.sandbox);
      assert.strictEqual(ls.getItem("nivis_corridors_cache"), "[]", "Empty authoritative response must persist literal [] marker");
      assert.deepStrictEqual(vm.runInContext("cachedCorridors", a.sandbox), []);
      assert.deepStrictEqual(vm.runInContext("loadOfflineGeofenceCorridors()", a.sandbox), []);
      assert.strictEqual(a.elements.get("mapEmptyOverlay").hidden, false);

      // 1b. Reload simulation with persisted "[]" + offline startup: Live geofencing must NOT resurrect embedded baseline
      const reloadedEmpty = makeAppContext({
        localStorage: ls,
        fetchHandler: async () => ({ ok: false, status: 0, json: async () => ({}) }),
      });
      await vm.runInContext("initOrRefreshMap()", reloadedEmpty.sandbox);
      assert.deepStrictEqual(vm.runInContext("loadOfflineGeofenceCorridors()", reloadedEmpty.sandbox), [], "Reloaded offline Live geofencing must stay empty after authoritative []");
      assert.strictEqual(vm.runInContext("cachedCorridors.length", reloadedEmpty.sandbox), 0);
      assert.strictEqual(reloadedEmpty.elements.get("mapEmptyOverlay").hidden, false);

      // 1c. Missing storage key on first-run offline startup still uses embedded baseline for Live geofencing
      const freshNoKey = makeAppContext({
        localStorage: makeStore(),
        fetchHandler: async () => ({ ok: false, status: 0, json: async () => ({}) }),
      });
      assert.strictEqual(
        vm.runInContext("loadOfflineGeofenceCorridors().length", freshNoKey.sandbox),
        vm.runInContext("OFFLINE_SANJAYA_BLACKSPOTS.length", freshNoKey.sandbox),
        "Missing storage key must still fall back to OFFLINE_SANJAYA_BLACKSPOTS"
      );

      // 1d. Corrupt storage JSON safely falls back to embedded baseline for Live and empty for Map
      const corruptApp = makeAppContext({
        localStorage: makeStore({ nivis_corridors_cache: "{not-json" }),
        fetchHandler: async () => ({ ok: false, status: 0, json: async () => ({}) }),
      });
      await vm.runInContext("initOrRefreshMap()", corruptApp.sandbox);
      assert.strictEqual(vm.runInContext("cachedCorridors.length", corruptApp.sandbox), 0);
      assert.strictEqual(
        vm.runInContext("loadOfflineGeofenceCorridors().length", corruptApp.sandbox),
        vm.runInContext("OFFLINE_SANJAYA_BLACKSPOTS.length", corruptApp.sandbox),
        "Corrupt cache JSON must retain safe embedded fallback"
      );
    }

    // 2. Failed HTTP & invalid payload preserve persisted cache and restore it on startup
    {
      const ls = makeStore({ nivis_corridors_cache: JSON.stringify([sampleCorridor]) });
      let mode = "fail";
      const a = makeAppContext({
        localStorage: ls,
        fetchHandler: async (url) => {
          if (String(url).includes("/api/corridors")) {
            if (mode === "fail") return { ok: false, status: 500, json: async () => ({}) };
            if (mode === "invalid") return { ok: true, status: 200, json: async () => ({ corridors: null }) };
          }
          return { ok: false, status: 500, json: async () => ({}) };
        },
      });
      await vm.runInContext("initOrRefreshMap()", a.sandbox);
      assert.strictEqual(ls.has("nivis_corridors_cache"), true, "Failed API must preserve persisted cache");
      assert.strictEqual(vm.runInContext("cachedCorridors.length", a.sandbox), 1, "Startup API failure must restore cached corridors");
      assert.strictEqual(a.elements.get("mapEmptyOverlay").hidden, true, "Restored cache must hide empty overlay");
      assert.ok(a.elements.get("mapProvenancePill").textContent.includes("OFFLINE CACHE"));
      assert.ok(a.elements.get("offlineCorridorSvg").children.some((n) => n.attributes && n.attributes.class === "offline-pt"), "Offline SVG must render cached corridor marker");

      mode = "invalid";
      await vm.runInContext("initOrRefreshMap()", a.sandbox);
      assert.strictEqual(ls.has("nivis_corridors_cache"), true, "Invalid API payload must preserve persisted cache");
      assert.strictEqual(vm.runInContext("cachedCorridors.length", a.sandbox), 1);
    }

    // 3 & 4. Online mode -> API failure switches visibility to offline; user click toggles back to online without sticking
    {
      const ml = makeMockLeaflet();
      let failCorridors = false;
      const ls = makeStore();
      const a = makeAppContext({
        localStorage: ls,
        L: ml.L,
        fetchHandler: async (url) => {
          if (String(url).includes("/api/corridors")) {
            if (failCorridors) return { ok: false, status: 500, json: async () => ({}) };
            return { ok: true, status: 200, json: async () => ({ corridors: [sampleCorridor] }) };
          }
          return { ok: true, status: 200, json: async () => ({ selected_corridors: [], deferred_corridors: [], summary: { selected_count: 0, total_candidates: 0, avg_fatal_risk_drop_pct: 0 }, allocated_inr: 0, budget_inr: 500000 }) };
        },
      });
      const settle = async () => {
        for (let i = 0; i < 4; i++) await flush();
      };
      // Switch from default offline -> online
      a.elements.get("btnToggleOfflineMap").click();
      await settle();
      assert.strictEqual(a.elements.get("sanjayaMap").style.display, "block");
      assert.strictEqual(a.elements.get("offlineMapWrap").style.display, "none");
      assert.strictEqual(a.elements.get("btnToggleOfflineMap").attributes["aria-checked"], "false");

      // API failure while online -> must hide Leaflet and show offline SVG + check switch
      failCorridors = true;
      await vm.runInContext("initOrRefreshMap()", a.sandbox);
      assert.strictEqual(a.elements.get("sanjayaMap").style.display, "none", "API failure must hide sanjayaMap");
      assert.strictEqual(a.elements.get("offlineMapWrap").style.display, "block", "API failure must show offlineMapWrap");
      assert.strictEqual(a.elements.get("btnToggleOfflineMap").attributes["aria-checked"], "true");

      // API recovers; single user click must toggle cleanly back to online (not stuck!)
      failCorridors = false;
      a.elements.get("btnToggleOfflineMap").click();
      await settle();
      assert.strictEqual(a.elements.get("sanjayaMap").style.display, "block", "Single click after fallback must return online");
      assert.strictEqual(a.elements.get("offlineMapWrap").style.display, "none");
      assert.strictEqual(a.elements.get("btnToggleOfflineMap").attributes["aria-checked"], "false");

      // 3 tile errors -> automatic fallback; single click retries online cleanly
      ml.tileHandlers.tileerror();
      ml.tileHandlers.tileerror();
      ml.tileHandlers.tileerror();
      assert.strictEqual(a.elements.get("sanjayaMap").style.display, "none");
      assert.strictEqual(a.elements.get("offlineMapWrap").style.display, "block");
      assert.strictEqual(a.elements.get("btnToggleOfflineMap").attributes["aria-checked"], "true");
      a.elements.get("btnToggleOfflineMap").click();
      await settle();
      assert.strictEqual(a.elements.get("sanjayaMap").style.display, "block");
      assert.strictEqual(a.elements.get("btnToggleOfflineMap").attributes["aria-checked"], "false");
    }

    // 6. No cached records on API failure -> empty-state route + overlay shown
    {
      const ls = makeStore();
      const a = makeAppContext({
        localStorage: ls,
        fetchHandler: async () => ({ ok: false, status: 0, json: async () => ({}) }),
      });
      await vm.runInContext("initOrRefreshMap()", a.sandbox);
      assert.strictEqual(vm.runInContext("cachedCorridors.length", a.sandbox), 0);
      assert.strictEqual(a.elements.get("mapEmptyOverlay").hidden, false);
      assert.strictEqual(a.elements.get("mapProvenancePill").textContent, "API UNAVAILABLE");
      assert.strictEqual(a.elements.get("offlineCorridorSvg").children.some((n) => n.attributes && n.attributes.class === "offline-pt"), false);
    }

    // 7. Stale request ID cannot overwrite newer map state
    {
      const ls = makeStore();
      const resolvers = [];
      const a = makeAppContext({
        localStorage: ls,
        fetchHandler: (url) => {
          if (String(url).includes("/api/corridors")) {
            return new Promise((res) => resolvers.push(res));
          }
          return Promise.resolve({ ok: true, status: 200, json: async () => ({ selected_corridors: [], deferred_corridors: [], summary: { selected_count: 0, total_candidates: 0, avg_fatal_risk_drop_pct: 0 }, allocated_inr: 0, budget_inr: 500000 }) });
        },
      });
      const p1 = vm.runInContext("initOrRefreshMap()", a.sandbox); // older
      vm.runInContext("inFlightGets.clear()", a.sandbox); // force a distinct second request
      const p2 = vm.runInContext("initOrRefreshMap()", a.sandbox); // newer
      resolvers[1]({ ok: true, status: 200, json: async () => ({ corridors: [sampleCorridor] }) });
      await p2;
      assert.strictEqual(vm.runInContext("cachedCorridors.length", a.sandbox), 1);
      // Stale older response returns empty — must be ignored!
      resolvers[0]({ ok: true, status: 200, json: async () => ({ corridors: [] }) });
      await p1;
      assert.strictEqual(vm.runInContext("cachedCorridors.length", a.sandbox), 1, "Stale reqId must not overwrite newer map state");
      assert.strictEqual(ls.has("nivis_corridors_cache"), true, "Stale reqId must not clear persisted cache");
    }

    console.log("PASS MAP: authoritative empty clear, fail/invalid preserve, online->offline switch, toggle-back, cache restore, empty state, stale reqId");
  }

  await flush();
  console.log("ALL_SLICE_CHECKS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
