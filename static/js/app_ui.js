import {
  OnDeviceNivisProcessor,
  AlertHysteresisController,
  ImuRoughnessAndBrakeTracker,
  OFFLINE_SANJAYA_BLACKSPOTS,
  classifyCompoundNearMiss,
  evaluateSpeedPhysics,
  findNearestBlackspotAlert,
  drawSimulatedRuralFrame,
} from "/js/nivis_engine.js";

// Register offline Airplane-Mode PWA service worker
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

// Raised ROI analysis resolution: 480x270 (<12 ms on CPU)
const W = 480;
const H = 270;
const processor = new OnDeviceNivisProcessor(W, H);
const hysteresis = new AlertHysteresisController();
const imuTracker = new ImuRoughnessAndBrakeTracker();
let imuEnabled = false;
let manualRoughnessIndex = 0.0;
let lastNearMissToastMs = -99999;
const sessionStartedAtMs = Date.now();
let simulatedGeofenceCoords = null;
const lastGeofenceAlertById = new Map();
let activeGeofenceAlert = null;
const CORRIDORS_CACHE_KEY = "nivis_corridors_cache";

let hasAuthoritativeCorridors = false;

function readPersistedCorridors() {
  try {
    if (typeof localStorage !== "undefined") {
      const raw = localStorage.getItem(CORRIDORS_CACHE_KEY);
      if (raw !== null) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          return {
            hasCache: true,
            corridors: parsed.filter((c) => c && typeof c === "object" && !Array.isArray(c)),
          };
        }
      }
    }
  } catch {
    // Ignore storage read or JSON parse errors
  }
  return { hasCache: false, corridors: [] };
}

function loadOfflineGeofenceCorridors({ allowEmbeddedFallback = true } = {}) {
  if (hasAuthoritativeCorridors) {
    return Array.isArray(cachedCorridors) ? cachedCorridors : [];
  }
  if (Array.isArray(cachedCorridors) && cachedCorridors.length > 0) {
    return cachedCorridors;
  }
  const persisted = readPersistedCorridors();
  if (persisted.hasCache) {
    return persisted.corridors;
  }
  return allowEmbeddedFallback ? OFFLINE_SANJAYA_BLACKSPOTS : [];
}

function saveOfflineGeofenceCorridors(list) {
  if (!Array.isArray(list)) return;
  try {
    if (typeof localStorage !== "undefined") {
      if (list.length === 0) {
        localStorage.setItem(CORRIDORS_CACHE_KEY, "[]");
        return;
      }
      const compact = list.slice(0, 120).map((c) => ({
        id: c.id,
        name: c.name,
        district: c.district,
        road_type: c.road_type,
        avg_night_speed_kmh: c.avg_night_speed_kmh,
        recommended_fix: c.recommended_fix,
        est_fix_cost_inr: c.est_fix_cost_inr,
        severity: c.severity,
        record_type: c.record_type,
        coordinate_source: c.coordinate_source,
        gps_accuracy_m: c.gps_accuracy_m,
        geofence_qualified: typeof c.geofence_qualified === "boolean" ? c.geofence_qualified : undefined,
        lat: c.lat,
        lon: c.lon,
        peak_ohi: c.peak_ohi,
        measured_d_vis_m: c.measured_d_vis_m,
        proactive_near_miss: Boolean(c.proactive_near_miss),
        consensus_status: c.consensus_status,
        is_seeded: Boolean(c.is_seeded),
      }));
      localStorage.setItem(CORRIDORS_CACHE_KEY, JSON.stringify(compact));
    }
  } catch {
    // Ignore storage quota or private-mode errors
  }
}

const srcCanvas = document.getElementById("sourceCanvas");
const srcCtx = srcCanvas.getContext("2d", { willReadFrequently: true });
const baseCanvas = document.getElementById("canvasBaseline");
const baseCtx = baseCanvas.getContext("2d");
const nivisCanvas = document.getElementById("canvasNivis");
const nivisCtx = nivisCanvas.getContext("2d");
const hiddenVideo = document.getElementById("hiddenVideo");

// Offline Web Audio API cue engine (100% Airplane-Mode resilient; Web Speech optional fallback)
let audioCtx = null;
const audioBuffers = {};
const AUDIO_FILES = {
  caution: "/audio/caution.wav",
  slow_50: "/audio/slow_50.wav",
  slow_30: "/audio/slow_30.wav",
  glare_unassessable: "/audio/glare_unassessable.wav",
};
const SPEECH_FALLBACK_TEXT = {
  caution: "Caution. Visibility reduced.",
  slow_50: "Reduced visibility. Slow down.",
  slow_30: "Hazard ahead. Slow down.",
  glare_unassessable: "Sensor unassessable. Drive cautiously.",
};

async function initOfflineAudio() {
  if (!audioCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx) audioCtx = new Ctx();
  }
  if (audioCtx && audioCtx.state === "suspended") {
    await audioCtx.resume().catch(() => {});
  }
  for (const [key, url] of Object.entries(AUDIO_FILES)) {
    if (audioBuffers[key]) continue;
    try {
      const resp = await fetch(url);
      const buf = await resp.arrayBuffer();
      if (audioCtx) audioBuffers[key] = await audioCtx.decodeAudioData(buf);
    } catch {
      // Fallback handled at playback time
    }
  }
}

function playOfflineCue(cueKey) {
  if (!audioEnabled || !cueKey) return;
  if (audioCtx && audioBuffers[cueKey]) {
    try {
      const src = audioCtx.createBufferSource();
      src.buffer = audioBuffers[cueKey];
      src.connect(audioCtx.destination);
      src.start(0);
      return;
    } catch {}
  }
  // Optional fallback to Web Speech API only if Web Audio WAV unavailable
  if ("speechSynthesis" in window && SPEECH_FALLBACK_TEXT[cueKey]) {
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(SPEECH_FALLBACK_TEXT[cueKey]);
      u.rate = 1.05;
      window.speechSynthesis.speak(u);
    } catch {}
  }
}

const DEMO_FALLBACK_LAT = 20.1825;
const DEMO_FALLBACK_LON = 85.6168;
const PUBLIC_COORD_DECIMALS = 3;

// State
let inputMode = "sim"; // "sim" | "camera" | "video"
let frameIdx = 0;
let simDistanceM = 80.0;
let audioEnabled = false;
let simulateOccluded = false;
let liveStream = null;
let cameraStartSeq = 0;
let geoWatchId = null;
let geoWatchSeq = 0;
let activeVideoObjectUrl = null;
let latestMetrics = null;
let sanjayaMap = null;
let sanjayaMarkers = [];
let sanjayaTileErrs = 0;
let forceOfflineMap = true;
let effectiveOfflineMap = true;
let mapRefreshSeq = 0;
let isLoggingSanjaya = false;
let pendingLogPayload = null;
let activeLogAbortController = null;
let activeLogPayload = null;
let logLabelTimer = null;
let logKeySeq = 0;
let enhancedImageData = null;
let isProcessingFrame = false;
let loopTimerId = null;
let loopRafId = null;
let lastTickMs = null;
let lastPhysicsTickMs = null;
let sessionGen = 0;
let liveTabPaused = false;
let currentTargetFps = 15;
let lastProcessedVideoTime = -1;
let lastProcessedVideoKey = "";
let videoFrameSeq = 0;
let lastProcessedVideoSeq = -1;
let videoFrameCbHandle = null;
let videoFrameToken = 0;
let lastVideoArrivalMs = null;
let lastVisionOut = null;
let forceReprocessFrame = false;
let forcePhysicsRefresh = false;
const STALE_VIDEO_MS = 2000;
const TEMPORAL_RESET_GAP_S = 0.35;
const MIN_TICK_DT_S = 0.016;
const MAX_TICK_DT_S = 0.5;
let nightHudOpen = false;
let nightHudSessionSeq = 0;
let wakeLockSentinel = null;
let wakeLockReqSeq = 0;
let gpsState = {
  lat: DEMO_FALLBACK_LAT,
  lon: DEMO_FALLBACK_LON,
  speedKmh: null,
  accuracyM: null,
  lastFixMs: null,
};

function makeEl(tag, text = null, className = null) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== null && text !== undefined) el.textContent = String(text);
  return el;
}

function makeSvgEl(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  return el;
}

function formatCostInr(value) {
  return Number.isFinite(value) ? `INR ${value.toLocaleString("en-IN")}` : "N/A";
}

function generateIdempotencyKey() {
  if (typeof globalThis.crypto?.randomUUID === "function") {
    return globalThis.crypto.randomUUID();
  }
  let entropy;
  if (typeof globalThis.crypto?.getRandomValues === "function") {
    const bytes = new Uint8Array(12);
    globalThis.crypto.getRandomValues(bytes);
    entropy = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  } else {
    entropy = Math.random().toString(36).slice(2, 12);
  }
  logKeySeq++;
  return `nivis-log-${Date.now()}-${entropy}-${logKeySeq}`;
}

function isGpsBearingPayload(payload) {
  return Boolean(
    payload &&
      (payload.gps_consent === true || payload.coordinate_source === "device_gps_unverified")
  );
}

// Elements
const scenarioSelect = document.getElementById("scenarioSelect");
const tierSelect = document.getElementById("tierSelect");
const vehicleSelect = document.getElementById("vehicleSelect");
const postedSelect = document.getElementById("postedSelect");
const speedSlider = document.getElementById("speedSlider");
const speedLabel = document.getElementById("speedLabel");
const horizonSlider = document.getElementById("horizonSlider");
const horizonLabel = document.getElementById("horizonLabel");
const cameraSelect = document.getElementById("cameraSelect");
const gpsConsentCheckbox = document.getElementById("gpsConsentCheckbox");
const sourceModePill = document.getElementById("sourceModePill");
const assessPill = document.getElementById("assessPill");
const splitGrid = document.getElementById("splitGrid");
const logPreviewMeta = document.getElementById("logPreviewMeta");
const rulerVisBar = document.getElementById("rulerVisBar");
const rulerGapBar = document.getElementById("rulerGapBar");
const rulerStopTick = document.getElementById("rulerStopTick");
const rulerStatusText = document.getElementById("rulerStatusText");
const rulerScaleMax = document.getElementById("rulerScaleMax");

function getEffectiveSensorTier() {
  return inputMode === "camera" ? "tier1_phone_rgb" : tierSelect.value;
}

function isEligibleLiveGeofenceCorridor(c) {
  if (!c || typeof c !== "object") return false;
  if (c.is_seeded === true || c.record_type === "seeded_illustrative") return true;
  if (c.geofence_qualified === false) return false;
  if (c.record_type === "session_logged_live_camera") {
    return c.coordinate_source === "device_gps_unverified";
  }
  if (typeof c.record_type === "string" && c.record_type.startsWith("session_logged_")) {
    return false;
  }
  return c.coordinate_source !== "demo_fallback_khurda";
}

function updateSourceAndLogMeta() {
  const live = inputMode === "camera";
  speedSlider.disabled = live;
  scenarioSelect.disabled = live;
  tierSelect.disabled = live;
  const effectiveTier = getEffectiveSensorTier();
  const nivisTitle = document.getElementById("nivisTitle");
  if (nivisTitle) {
    nivisTitle.textContent =
      effectiveTier === "tier2_nir_850nm" ? "NIVIS Tier-2 NIR (Roadmap)" : "NIVIS Tier-1 Enhanced";
  }
  if (sourceModePill) {
    if (inputMode === "camera") {
      sourceModePill.textContent = "LIVE CAMERA · UNVERIFIED";
      sourceModePill.className = "pill warn";
    } else if (inputMode === "video") {
      sourceModePill.textContent = "UPLOADED VIDEO · UNVERIFIED";
      sourceModePill.className = "pill warn";
    } else {
      sourceModePill.textContent = "SIMULATED DEMO";
      sourceModePill.className = "pill prov-demo";
    }
  }
  const feedBadge = document.getElementById("previewFeedBadge");
  const inputTag = document.getElementById("previewInputBadge");
  if (feedBadge) {
    const label = inputMode === "camera" ? "LIVE CAMERA" : inputMode === "video" ? "UPLOADED MP4" : "DEMO FEED";
    feedBadge.replaceChildren(makeEl("span", null, "badge-dot"), makeEl("span", label));
  }
  if (inputTag) {
    const label = inputMode === "camera" ? "CAMERA INPUT" : inputMode === "video" ? "VIDEO INPUT" : "SIMULATED INPUT";
    inputTag.replaceChildren(makeEl("span", null, "badge-dot"), makeEl("span", label));
  }
  const tierBadge = document.getElementById("previewTierBadge");
  if (tierBadge && typeof tierSelect !== "undefined" && tierSelect) {
    tierBadge.textContent = effectiveTier === "tier2_nir_850nm" ? "TIER 2 NIR" : "TIER 1";
  }
  if (logPreviewMeta) {
    const hasConsent = Boolean(gpsConsentCheckbox?.checked);
    const hasFix = gpsState.lastFixMs !== null && Number.isFinite(gpsState.lat) && Number.isFinite(gpsState.lon);
    if (inputMode === "camera" && hasConsent && hasFix) {
      logPreviewMeta.textContent = "Pending payload: live camera session log with client GPS coarsened to ~110 m grid (unverified, not anonymous).";
    } else if (inputMode === "camera" && hasConsent) {
      logPreviewMeta.textContent = "Waiting for a valid GPS speed before logging.";
    } else if (inputMode === "video") {
      logPreviewMeta.textContent = "Pending payload: uploaded video session log using demo fallback coordinates (Khurda, Odisha).";
    } else if (inputMode === "camera") {
      logPreviewMeta.textContent = "Pending payload: live camera session log without GPS consent - uses demo fallback coordinates (Khurda, Odisha).";
    } else {
      logPreviewMeta.textContent = "Pending payload: simulated scenario using demo fallback coordinates (Khurda, Odisha).";
    }
  }
}

function setPreviewView(mode) {
  if (!splitGrid) return;
  const safeMode = mode === "processed" || mode === "raw" ? mode : "split";
  splitGrid.classList.remove("view-processed", "view-raw", "view-split");
  splitGrid.classList.add(`view-${safeMode}`);
  document.querySelectorAll(".seg-btn[data-view]").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === safeMode);
  });
}

document.querySelectorAll(".seg-btn[data-view]").forEach((btn) => {
  btn.addEventListener("click", () => setPreviewView(btn.dataset.view));
});
setPreviewView("processed");
updateSourceAndLogMeta();

// Unified Action Panel Drawer Accordion (keeps native <details> IDs & programmatic open intact)
const actionDrawerIds = ["controlsDrawer", "calibrationDrawer", "logSpotDrawer"];
const actionDrawerTriggers = Array.from(document.querySelectorAll(".drawer-trigger[data-drawer-target]"));

function syncActionDrawerTriggers() {
  actionDrawerTriggers.forEach((btn) => {
    const d = document.getElementById(btn.dataset.drawerTarget);
    btn.setAttribute("aria-expanded", d && d.open ? "true" : "false");
  });
}

actionDrawerTriggers.forEach((btn) => {
  btn.addEventListener("click", () => {
    const targetId = btn.dataset.drawerTarget;
    const target = document.getElementById(targetId);
    if (!target) return;
    const willOpen = !target.open;
    actionDrawerIds.forEach((id) => {
      const d = document.getElementById(id);
      if (d && d !== target) d.open = false;
    });
    target.open = willOpen;
    syncActionDrawerTriggers();
  });
});

actionDrawerIds.forEach((id) => {
  const d = document.getElementById(id);
  if (d) d.addEventListener("toggle", syncActionDrawerTriggers);
});

const SCENARIO_META = {
  led_glare_backlit_cattle: { weather: "dry", lamp: "white_led", regime: "night_glare", defaultSpeed: 78, postedLimit: 80 },
  pitch_black_black_clothes: { weather: "dry", lamp: "none", regime: "night_dark", defaultSpeed: 72, postedLimit: 80 },
  pitch_black_parked_tractor: { weather: "dry", lamp: "none", regime: "night_dark", defaultSpeed: 75, postedLimit: 80 },
  heavy_rain_wipers_glare: { weather: "heavy_rain", lamp: "white_led", regime: "night_glare", defaultSpeed: 70, postedLimit: 80 },
  halogen_glare_bumpy_road: { weather: "dry", lamp: "halogen", regime: "night_glare", defaultSpeed: 76, postedLimit: 80 },
  daytime_rural_village: { weather: "dry", lamp: "none", regime: "daytime", defaultSpeed: 75, postedLimit: 40 },
};

function invalidateSessionMetrics() {
  sessionGen++;
  latestMetrics = null;
  lastVisionOut = null;
  pendingLogPayload = null;
}

// Navigation Tabs with Keyboard Accessibility & Per-Tab Scroll Restoration
const tabScrollY = { "tab-live": 0, "tab-map": 0, "tab-bench": 0, "tab-hw": 0 };
const tabButtons = Array.from(document.querySelectorAll("nav.tabs button"));

function activateTab(btn, focusTab = false) {
  const prevActive = document.querySelector(".tab-panel.active");
  if (prevActive && prevActive.id) {
    tabScrollY[prevActive.id] = typeof window.scrollY === "number" ? window.scrollY : 0;
  }
  const livePanel = document.getElementById("tab-live");
  const wasLiveActive = Boolean(livePanel && livePanel.classList.contains("active"));
  tabButtons.forEach((b) => {
    b.classList.remove("active");
    if (typeof b.setAttribute === "function") {
      b.setAttribute("aria-selected", "false");
      b.setAttribute("tabindex", "-1");
    }
  });
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
  btn.classList.add("active");
  if (typeof btn.setAttribute === "function") {
    btn.setAttribute("aria-selected", "true");
    btn.setAttribute("tabindex", "0");
  }
  if (focusTab && typeof btn.focus === "function") {
    btn.focus();
  }
  const targetId = btn.dataset.tab;
  const targetPanel = document.getElementById(targetId);
  if (targetPanel) targetPanel.classList.add("active");
  const topbarSection = document.getElementById("topbarSection");
  if (topbarSection) {
    const sectionNames = { "tab-live": "Live", "tab-map": "Map", "tab-bench": "Tests", "tab-hw": "Spec" };
    topbarSection.textContent = sectionNames[targetId] || btn.textContent.trim();
  }
  if (typeof window.scrollTo === "function") {
    window.scrollTo(0, tabScrollY[targetId] || 0);
  }
  if (targetId === "tab-map") {
    initOrRefreshMap();
  } else if (targetId === "tab-bench") {
    loadBenchmarks();
  } else if (targetId === "tab-live") {
    if ((!wasLiveActive && !nightHudOpen) || liveTabPaused) {
      liveTabPaused = false;
      lastTickMs = null;
      lastPhysicsTickMs = null;
      lastVideoArrivalMs = null;
      processor.resetTemporalStack();
      hysteresis.reset();
      if (inputMode === "camera" || inputMode === "video") {
        invalidateSessionMetrics();
      }
    }
    forcePhysicsRefresh = true;
    scheduleNextTick(0);
  }
}

tabButtons.forEach((btn, idx) => {
  btn.addEventListener("click", () => activateTab(btn, false));
  btn.addEventListener("keydown", (e) => {
    if (!tabButtons.length) return;
    let nextIdx = null;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabButtons.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabButtons.length) % tabButtons.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = tabButtons.length - 1;
    if (nextIdx !== null) {
      e.preventDefault();
      activateTab(tabButtons[nextIdx], true);
    }
  });
});

// Escape closes fullscreen Night Cockpit HUD cleanly
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && nightHudOpen) {
    closeNightHud();
  }
});

// Daylight / Dark Field Theme Toggle (Night Cockpit HUD always remains true black OLED)
function applyFieldTheme(mode) {
  const isLight = mode === "light";
  if (document.documentElement && document.documentElement.dataset) {
    if (isLight) document.documentElement.dataset.theme = "light";
    else delete document.documentElement.dataset.theme;
  }
  const tBtn = document.getElementById("btnThemeToggle");
  if (tBtn) {
    tBtn.textContent = isLight ? "Dark" : "Daylight";
    if (typeof tBtn.setAttribute === "function") {
      tBtn.setAttribute("aria-pressed", isLight ? "true" : "false");
    }
  }
  try {
    if (typeof localStorage !== "undefined") {
      localStorage.setItem("nivis_theme", isLight ? "light" : "dark");
    }
  } catch {
    // Ignore private-mode storage errors
  }
}

(() => {
  let saved = "dark";
  try {
    if (typeof localStorage !== "undefined") {
      saved = localStorage.getItem("nivis_theme") || "dark";
    }
  } catch {
    saved = "dark";
  }
  applyFieldTheme(saved === "light" ? "light" : "dark");
})();

const themeToggleBtn = document.getElementById("btnThemeToggle");
if (themeToggleBtn) {
  themeToggleBtn.addEventListener("click", () => {
    const curLight = Boolean(document.documentElement?.dataset?.theme === "light");
    applyFieldTheme(curLight ? "dark" : "light");
    showToast(curLight ? "Switched to Dark Field Instrument mode" : "Switched to Daylight high-contrast mode", "info", { durationMs: 2400 });
  });
}

// Accessible Non-Blocking Toast Notifications (supports Undo action)
function showToast(message, variant = "info", opts = {}) {
  const stack = document.getElementById("toastStack");
  if (!stack) return;
  const durationMs = Number.isFinite(opts.durationMs) ? opts.durationMs : 4200;
  const item = makeEl("div", "", `toast-item ${variant}`);
  item.appendChild(makeEl("span", String(message || "")));
  let dismissed = false;
  const dismiss = () => {
    if (dismissed) return;
    dismissed = true;
    if (typeof item.remove === "function") item.remove();
    else if (item.parentNode && typeof item.parentNode.removeChild === "function") {
      item.parentNode.removeChild(item);
    }
  };
  if (opts.actionLabel && typeof opts.onAction === "function") {
    const actBtn = makeEl("button", opts.actionLabel, "toast-action");
    actBtn.type = "button";
    actBtn.addEventListener("click", () => {
      dismiss();
      opts.onAction();
    });
    item.appendChild(actBtn);
  }
  stack.appendChild(item);
  if (durationMs > 0) {
    setTimeout(dismiss, durationMs);
  }
}

function setFieldError(elementId, message) {
  const el = document.getElementById(elementId);
  if (!el) return;
  if (!message) {
    el.textContent = "";
    el.hidden = true;
  } else {
    el.textContent = String(message);
    el.hidden = false;
  }
}

// Global UI Error Boundary (vanilla JS equivalent of React ErrorBoundary + local error telemetry)
let lastReportedErrorAtMs = 0;
function showUiErrorBoundary(reasonText) {
  const box = document.getElementById("uiErrorBoundary");
  const txt = document.getElementById("uiErrorBoundaryText");
  const cleanMsg = String(reasonText || "runtime error").slice(0, 120);
  if (txt) {
    txt.textContent = `Display guard caught an error (${cleanMsg}). Core controls remain safe.`;
  }
  if (box) box.hidden = false;
  const now = Date.now();
  if (now - lastReportedErrorAtMs > 5000 && typeof fetch === "function") {
    lastReportedErrorAtMs = now;
    try {
      fetch("/api/telemetry/error", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: "ui_error", message: cleanMsg }),
      }).catch(() => {});
    } catch {
      // Never cascade error reporting
    }
  }
}

const reloadInstBtn = document.getElementById("btnReloadInstrument");
if (reloadInstBtn) {
  reloadInstBtn.addEventListener("click", () => {
    if (typeof window.location?.reload === "function") window.location.reload();
  });
}
if (typeof window.addEventListener === "function") {
  window.addEventListener("error", (ev) => {
    showUiErrorBoundary(ev?.message || "runtime error");
  });
  window.addEventListener("unhandledrejection", (ev) => {
    showUiErrorBoundary(ev?.reason?.message || ev?.reason || "async rejection");
  });
}

speedSlider.addEventListener("input", () => {
  speedLabel.textContent = `${speedSlider.value} km/h`;
  forcePhysicsRefresh = true;
  if (inputMode === "video" && !document.hidden) scheduleNextTick(0);
});

horizonSlider.addEventListener("input", () => {
  horizonLabel.textContent = `${horizonSlider.value}%`;
  forceReprocessFrame = true;
  if (!document.hidden) scheduleNextTick(0);
});

const roughnessSlider = document.getElementById("roughnessSlider");
const roughnessLabel = document.getElementById("roughnessLabel");
const btnImu = document.getElementById("btnImu");
const btnTestBrake = document.getElementById("btnTestBrake");
const circadianSelect = document.getElementById("circadianSelect");
const btnTestGeofence = document.getElementById("btnTestGeofence");
const geofenceBanner = document.getElementById("geofenceBanner");

function updateRoughnessReadout(r) {
  const pct = Math.round(r * 100);
  const iri = (1.5 + 7.5 * r).toFixed(1);
  if (roughnessLabel) roughnessLabel.textContent = `${pct}% (IRI ~${iri})`;
  if (roughnessSlider && imuEnabled) roughnessSlider.value = String(pct);
}

function getEffectiveRoughnessIndex() {
  if (imuEnabled && imuTracker.sampleCount >= 4) {
    return imuTracker.getState(Date.now()).roughnessIndex;
  }
  return manualRoughnessIndex;
}

function onDeviceMotion(ev) {
  if (!imuEnabled) return;
  const lin = ev?.acceleration;
  const inc = ev?.accelerationIncludingGravity;
  const hasLinear = Boolean(lin && Number.isFinite(lin.z));
  const src = hasLinear ? lin : inc;
  if (!src || !Number.isFinite(src.z)) return;
  const activeSpd = inputMode === "camera" ? gpsState.speedKmh : Number(speedSlider.value);
  const st = imuTracker.ingestMotion({
    az: src.z,
    ax: src.x || 0,
    ay: src.y || 0,
    hasLinear,
    speedKmh: activeSpd,
    nowMs: Date.now(),
  });
  updateRoughnessReadout(st.roughnessIndex);
  if (st.harshBrakeActive) {
    forcePhysicsRefresh = true;
    if (!document.hidden) scheduleNextTick(0);
  }
}

if (roughnessSlider) {
  roughnessSlider.addEventListener("input", () => {
    manualRoughnessIndex = Math.max(0, Math.min(1, Number(roughnessSlider.value) / 100.0));
    updateRoughnessReadout(manualRoughnessIndex);
    forcePhysicsRefresh = true;
    if (!document.hidden) scheduleNextTick(0);
  });
}

if (btnImu) {
  btnImu.addEventListener("click", async () => {
    if (imuEnabled) {
      imuEnabled = false;
      if (typeof window.removeEventListener === "function") {
        window.removeEventListener("devicemotion", onDeviceMotion);
      }
      imuTracker.reset();
      btnImu.textContent = "IMU Sensor: OFF";
      btnImu.classList.remove("active-toggle");
      updateRoughnessReadout(manualRoughnessIndex);
      showToast("IMU accelerometer disabled - using manual roughness", "info", { durationMs: 2600 });
      return;
    }
    if (typeof window.DeviceMotionEvent === "undefined") {
      showToast("Accelerometer unavailable on this device - use Pavement Roughness slider", "warn");
      return;
    }
    if (typeof window.DeviceMotionEvent.requestPermission === "function") {
      try {
        const perm = await window.DeviceMotionEvent.requestPermission();
        if (perm !== "granted") {
          showToast("Motion sensor permission denied - using manual roughness", "warn");
          return;
        }
      } catch {
        showToast("Motion sensor permission failed - using manual roughness", "warn");
        return;
      }
    }
    imuTracker.reset();
    imuEnabled = true;
    window.addEventListener("devicemotion", onDeviceMotion);
    btnImu.textContent = "IMU Sensor: ON";
    btnImu.classList.add("active-toggle");
    showToast("Live phone IMU active (IRI roughness + >0.4g harsh brake)", "safe", { durationMs: 3200 });
  });
}

if (btnTestBrake) {
  btnTestBrake.addEventListener("click", () => {
    imuTracker.triggerSimulatedBrake(0.48, Date.now());
    forcePhysicsRefresh = true;
    if (!document.hidden) scheduleNextTick(0);
  });
}

if (circadianSelect) {
  circadianSelect.addEventListener("change", () => {
    forcePhysicsRefresh = true;
    if (!document.hidden) scheduleNextTick(0);
  });
}

if (btnTestGeofence) {
  btnTestGeofence.addEventListener("click", () => {
    if (simulatedGeofenceCoords) {
      simulatedGeofenceCoords = null;
      btnTestGeofence.classList.remove("active-toggle");
      btnTestGeofence.textContent = "Test Geofence (320 m)";
    } else {
      // 322.5 m south of OD-NH16-KHD-01 (NH-16 Khurda-Jatni Undivided Transition)
      simulatedGeofenceCoords = { lat: 20.1796, lon: 85.6168 };
      btnTestGeofence.classList.add("active-toggle");
      btnTestGeofence.textContent = "Geofence Sim: ACTIVE";
    }
    forcePhysicsRefresh = true;
    if (!document.hidden) scheduleNextTick(0);
  });
}

vehicleSelect.addEventListener("change", () => {
  forcePhysicsRefresh = true;
  if (inputMode === "video" && !document.hidden) scheduleNextTick(0);
});

postedSelect.addEventListener("change", () => {
  forcePhysicsRefresh = true;
  if (inputMode === "video" && !document.hidden) scheduleNextTick(0);
});

scenarioSelect.addEventListener("change", () => {
  const m = SCENARIO_META[scenarioSelect.value];
  if (m) {
    speedSlider.value = m.defaultSpeed;
    speedLabel.textContent = `${m.defaultSpeed} km/h`;
  }
  simDistanceM = 80.0;
  lastTickMs = null;
  lastPhysicsTickMs = null;
  invalidateSessionMetrics();
  forceReprocessFrame = true;
  processor.reset();
  hysteresis.reset();
  if (!document.hidden) scheduleNextTick(0);
});

tierSelect.addEventListener("change", () => {
  processor.reset();
  hysteresis.reset();
  lastTickMs = null;
  lastPhysicsTickMs = null;
  invalidateSessionMetrics();
  forceReprocessFrame = true;
  const isNir = tierSelect.value === "tier2_nir_850nm";
  document.getElementById("nivisTitle").textContent = isNir
    ? "NIVIS Tier-2 NIR (Roadmap)"
    : "NIVIS Tier-1 Enhanced";
  updateSourceAndLogMeta();
  if (!document.hidden) scheduleNextTick(0);
});

// Offline Audio toggle
const btnAudio = document.getElementById("btnAudio");
btnAudio.addEventListener("click", async () => {
  audioEnabled = !audioEnabled;
  const lbl = document.getElementById("btnAudioLabel");
  if (lbl) lbl.textContent = audioEnabled ? "Audio cues: ON" : "Audio cues";
  else btnAudio.textContent = audioEnabled ? "Offline Audio Cues: ON" : "Offline Audio Cues: OFF";
  btnAudio.classList.toggle("active-toggle", audioEnabled);
  if (audioEnabled) {
    await initOfflineAudio();
    playOfflineCue("caution");
  }
});

// Occluded-lens fail-safe test button
const btnOcclude = document.getElementById("btnOcclude");
btnOcclude.addEventListener("click", () => {
  simulateOccluded = !simulateOccluded;
  forceReprocessFrame = true;
  lastTickMs = null;
  lastPhysicsTickMs = null;
  invalidateSessionMetrics();
  processor.resetTemporalStack();
  hysteresis.reset();
  btnOcclude.classList.toggle("active-toggle", simulateOccluded);
  btnOcclude.textContent = simulateOccluded ? "Occluded Lens: ON" : "Test Occluded Lens";
  if (!document.hidden) scheduleNextTick(0);
});

// Night Cockpit HUD + Fullscreen-gated Screen Wake Lock
const cockpit = document.getElementById("nightCockpit");

function isCockpitFullscreen() {
  return Boolean(document.fullscreenElement && document.fullscreenElement === cockpit);
}

async function releaseWakeLock() {
  wakeLockReqSeq++;
  const sentinel = wakeLockSentinel;
  wakeLockSentinel = null;
  if (sentinel && typeof sentinel.release === "function") {
    try {
      await sentinel.release();
    } catch {
      // Ignore already-released or browser-rejected release errors
    }
  }
}

async function requestWakeLockIfEligible() {
  if (!nightHudOpen || document.hidden || !isCockpitFullscreen()) return;
  if (wakeLockSentinel) return;
  if (typeof navigator === "undefined" || !navigator.wakeLock || typeof navigator.wakeLock.request !== "function") {
    return;
  }
  const reqToken = ++wakeLockReqSeq;
  try {
    const sentinel = await navigator.wakeLock.request("screen");
    if (reqToken !== wakeLockReqSeq || !nightHudOpen || document.hidden || !isCockpitFullscreen()) {
      if (sentinel && typeof sentinel.release === "function") {
        sentinel.release().catch(() => {});
      }
      return;
    }
    wakeLockSentinel = sentinel;
    if (typeof sentinel.addEventListener === "function") {
      sentinel.addEventListener("release", () => {
        if (wakeLockSentinel === sentinel) wakeLockSentinel = null;
      });
    }
  } catch {
    // Gracefully continue HUD without Wake Lock
  }
}

async function openNightHud() {
  const reqId = ++nightHudSessionSeq;
  nightHudOpen = true;
  cockpit.classList.add("open");
  if (typeof cockpit.requestFullscreen === "function" && !isCockpitFullscreen()) {
    try {
      await cockpit.requestFullscreen();
    } catch {
      // Fullscreen denied or unsupported - HUD still opens without Wake Lock
    }
  }
  if (reqId !== nightHudSessionSeq || !nightHudOpen) {
    if (!nightHudOpen && isCockpitFullscreen() && typeof document.exitFullscreen === "function") {
      try {
        await document.exitFullscreen();
      } catch {
        // Ignore exit errors
      }
    }
    return;
  }
  if (isCockpitFullscreen() && !document.hidden) {
    await requestWakeLockIfEligible();
  }
}

async function closeNightHud() {
  nightHudSessionSeq++;
  nightHudOpen = false;
  cockpit.classList.remove("open");
  await releaseWakeLock();
  if (isCockpitFullscreen() && typeof document.exitFullscreen === "function") {
    try {
      await document.exitFullscreen();
    } catch {
      // Ignore exit errors
    }
  }
}

document.getElementById("btnCockpit").addEventListener("click", () => {
  openNightHud();
});
document.getElementById("btnCloseCockpit").addEventListener("click", () => {
  closeNightHud();
});
document.addEventListener("fullscreenchange", () => {
  if (isCockpitFullscreen() && nightHudOpen && !document.hidden) {
    requestWakeLockIfEligible();
  } else {
    releaseWakeLock();
  }
});

// Offline Map toggle button (flip from currently visible effective mode so fallback never sticks)
document.getElementById("btnToggleOfflineMap").addEventListener("click", () => {
  forceOfflineMap = !effectiveOfflineMap;
  initOrRefreshMap();
});

// Switch back to controlled physics scenarios
document.getElementById("btnSim").addEventListener("click", () => {
  stopMedia();
  inputMode = "sim";
  simDistanceM = 80.0;
  lastTickMs = null;
  lastPhysicsTickMs = null;
  invalidateSessionMetrics();
  forceReprocessFrame = true;
  processor.reset();
  hysteresis.reset();
  document.getElementById("btnSim").classList.add("active-toggle");
  document.getElementById("btnCamera").classList.remove("active-toggle");
  updateSourceAndLogMeta();
  scheduleNextTick(0);
});

// Live Phone Rear Camera / USB-C UVC Camera
function updateCameraFix(pos) {
  const coords = pos?.coords;
  const speed = coords?.speed;
  gpsState = {
    lat: coords?.latitude ?? null,
    lon: coords?.longitude ?? null,
    accuracyM: coords?.accuracy ?? null,
    lastFixMs: Number.isFinite(pos?.timestamp) ? pos.timestamp : null,
    speedKmh: Number.isFinite(speed) && speed >= 0 ? Math.round(speed * 36) / 10 : null,
  };
  // Never pair a new position with the preceding frame's speed and OHI.
  latestMetrics = null;
  forcePhysicsRefresh = true;
  updateSourceAndLogMeta();
  if (!document.hidden) scheduleNextTick(0);
}

async function startCamera(deviceId = null) {
  stopMedia();
  const reqId = cameraStartSeq;
  try {
    const constraints = {
      video: deviceId
        ? { deviceId: { exact: deviceId }, width: { ideal: 640 }, height: { ideal: 360 } }
        : { facingMode: { ideal: "environment" }, width: { ideal: 640 }, height: { ideal: 360 } },
      audio: false,
    };
    const stream = await navigator.mediaDevices.getUserMedia(constraints);
    if (reqId !== cameraStartSeq) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    liveStream = stream;
    hiddenVideo.srcObject = stream;
    await hiddenVideo.play();
    if (reqId !== cameraStartSeq) return;
    inputMode = "camera";
    speedLabel.textContent = "Waiting for GPS speed";
    lastProcessedVideoTime = -1;
    lastProcessedVideoKey = "";
    lastProcessedVideoSeq = -1;
    lastVideoArrivalMs = null;
    invalidateSessionMetrics();
    lastTickMs = null;
    lastPhysicsTickMs = null;
    forceReprocessFrame = true;
    startVideoFrameTracking();
    processor.reset();
    hysteresis.reset();
    document.getElementById("btnCamera").classList.add("active-toggle");
    document.getElementById("btnSim").classList.remove("active-toggle");
    updateSourceAndLogMeta();
    scheduleNextTick(0);

    const devices = await navigator.mediaDevices.enumerateDevices();
    if (reqId !== cameraStartSeq) return;
    const cams = devices.filter((d) => d.kind === "videoinput");
    if (cams.length > 1) {
      cameraSelect.replaceChildren(
        ...cams.map((c, i) => {
          const opt = makeEl("option", c.label || `Camera ${i + 1}`);
          opt.value = c.deviceId || "";
          return opt;
        })
      );
      cameraSelect.style.display = "inline-block";
    }

    if ("geolocation" in navigator) {
      if (geoWatchId !== null) {
        navigator.geolocation.clearWatch(geoWatchId);
        geoWatchId = null;
      }
      const watchToken = ++geoWatchSeq;
      geoWatchId = navigator.geolocation.watchPosition(
        (pos) => {
          if (watchToken !== geoWatchSeq || geoWatchId === null) return;
          updateCameraFix(pos);
        },
        () => {
          if (watchToken === geoWatchSeq && geoWatchId !== null) updateCameraFix(null);
        },
        { enableHighAccuracy: true, maximumAge: 1000 }
      );
    }
  } catch {
    if (reqId !== cameraStartSeq) return;
    stopMedia();
    inputMode = "sim";
    document.getElementById("btnSim").classList.add("active-toggle");
    document.getElementById("btnCamera").classList.remove("active-toggle");
    updateSourceAndLogMeta();
    setFieldError("uploadErrorMsg", "Camera unavailable (mobile browsers require localhost via adb reverse or HTTPS). Use Demo Scene or Upload MP4.");
    showToast("Camera unavailable - switched back to Demo Scene", "warn");
  }
}

document.getElementById("btnCamera").addEventListener("click", () => {
  setFieldError("uploadErrorMsg", "");
  startCamera();
});
cameraSelect.addEventListener("change", () => startCamera(cameraSelect.value));

// Upload custom .MP4 dashcam clip (with MIME type & size validation + inline form errors)
const MAX_VIDEO_UPLOAD_BYTES = 250 * 1024 * 1024; // 250 MB safety cap for mobile memory
const ALLOWED_VIDEO_EXT_RE = /\.(mp4|webm|mov|m4v|mkv)$/i;

document.getElementById("videoUpload").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  const mimeOk = typeof file.type === "string" && file.type.startsWith("video/");
  const extOk = typeof file.name === "string" && ALLOWED_VIDEO_EXT_RE.test(file.name);
  if (file.type && !mimeOk && !extOk) {
    const msg = "Unsupported file type. Select an MP4, WebM, or MOV dashcam video.";
    setFieldError("uploadErrorMsg", msg);
    showToast(msg, "danger");
    e.target.value = "";
    return;
  }
  if (Number.isFinite(file.size) && file.size > MAX_VIDEO_UPLOAD_BYTES) {
    const msg = "Video exceeds 250 MB mobile memory limit. Please trim or use a shorter clip.";
    setFieldError("uploadErrorMsg", msg);
    showToast(msg, "danger");
    e.target.value = "";
    return;
  }
  setFieldError("uploadErrorMsg", "");
  stopMedia();
  const reqId = cameraStartSeq;
  const nextUrl = URL.createObjectURL(file);
  activeVideoObjectUrl = nextUrl;
  hiddenVideo.src = nextUrl;
  try {
    await hiddenVideo.play();
  } catch {
    if (reqId === cameraStartSeq && activeVideoObjectUrl === nextUrl) {
      stopMedia();
    }
    return;
  }
  if (reqId !== cameraStartSeq || activeVideoObjectUrl !== nextUrl) {
    return;
  }
  inputMode = "video";
  lastProcessedVideoTime = -1;
  lastProcessedVideoKey = nextUrl;
  lastProcessedVideoSeq = -1;
  lastVideoArrivalMs = null;
  invalidateSessionMetrics();
  lastTickMs = null;
  lastPhysicsTickMs = null;
  forceReprocessFrame = true;
  startVideoFrameTracking();
  processor.reset();
  hysteresis.reset();
  document.getElementById("btnSim").classList.remove("active-toggle");
  document.getElementById("btnCamera").classList.remove("active-toggle");
  updateSourceAndLogMeta();
  scheduleNextTick(0);
});

function stopVideoFrameTracking() {
  videoFrameToken++;
  if (videoFrameCbHandle !== null && typeof hiddenVideo.cancelVideoFrameCallback === "function") {
    hiddenVideo.cancelVideoFrameCallback(videoFrameCbHandle);
  }
  videoFrameCbHandle = null;
}

function startVideoFrameTracking() {
  stopVideoFrameTracking();
  if (document.hidden || (inputMode !== "camera" && inputMode !== "video")) return;
  const myToken = videoFrameToken;
  videoFrameSeq = 0;
  lastProcessedVideoSeq = 0;
  if (typeof hiddenVideo.requestVideoFrameCallback === "function") {
    const onVideoFrame = () => {
      videoFrameCbHandle = null;
      if (myToken !== videoFrameToken || document.hidden || (inputMode !== "camera" && inputMode !== "video")) {
        return;
      }
      videoFrameSeq++;
      lastVideoArrivalMs = performance.now();
      // Scheduler remains authority: never trigger faster than currentTargetFps (bounded 2..15 FPS)
      const targetIntervalMs = Math.floor(1000 / Math.max(2, Math.min(15, currentTargetFps)));
      const elapsedSinceLast = lastTickMs === null ? targetIntervalMs : performance.now() - lastTickMs;
      if (!isProcessingFrame && elapsedSinceLast >= targetIntervalMs) {
        scheduleNextTick(0);
      }
      if (
        myToken === videoFrameToken &&
        !document.hidden &&
        typeof hiddenVideo.requestVideoFrameCallback === "function" &&
        (inputMode === "camera" || inputMode === "video")
      ) {
        videoFrameCbHandle = hiddenVideo.requestVideoFrameCallback(onVideoFrame);
      }
    };
    videoFrameCbHandle = hiddenVideo.requestVideoFrameCallback(onVideoFrame);
  }
}

function stopMedia() {
  cameraStartSeq++;
  geoWatchSeq++;
  stopVideoFrameTracking();
  lastProcessedVideoTime = -1;
  lastProcessedVideoKey = "";
  lastProcessedVideoSeq = -1;
  lastVideoArrivalMs = null;
  invalidateSessionMetrics();
  lastTickMs = null;
  lastPhysicsTickMs = null;
  forceReprocessFrame = false;
  forcePhysicsRefresh = false;
  if (geoWatchId !== null && "geolocation" in navigator) {
    navigator.geolocation.clearWatch(geoWatchId);
    geoWatchId = null;
  }
  gpsState.lat = DEMO_FALLBACK_LAT;
  gpsState.lon = DEMO_FALLBACK_LON;
  gpsState.speedKmh = null;
  gpsState.accuracyM = null;
  gpsState.lastFixMs = null;
  speedLabel.textContent = `${speedSlider.value} km/h`;
  updateSourceAndLogMeta();

  if (liveStream) {
    liveStream.getTracks().forEach((t) => t.stop());
    liveStream = null;
  }
  hiddenVideo.pause();
  if (hiddenVideo.srcObject) {
    hiddenVideo.srcObject = null;
  }
  if (activeVideoObjectUrl) {
    hiddenVideo.removeAttribute("src");
    hiddenVideo.load();
    URL.revokeObjectURL(activeVideoObjectUrl);
    activeVideoObjectUrl = null;
  }
}

window.addEventListener("beforeunload", () => {
  cancelScheduledLoop();
  releaseWakeLock();
  stopMedia();
});
window.addEventListener("pagehide", () => {
  cancelScheduledLoop();
  releaseWakeLock();
});

const inFlightGets = new Map();
const MAX_DEAD_LETTER_LOGS = 20;
const failedLogQueue = [];

function dedupedGetJson(url, { timeoutMs = 8000, maxRetries = 2, baseDelayMs = 150 } = {}) {
  if (inFlightGets.has(url)) {
    return inFlightGets.get(url);
  }
  const promise = (async () => {
    let lastErr = null;
    let lastStatus = 0;
    for (let attempt = 0; attempt <= maxRetries; attempt++) {
      try {
        const res = await fetchWithTimeout(url, { cache: "no-cache" }, timeoutMs);
        lastStatus = res.status;
        if (res.ok) {
          const data = await res.json();
          return { ok: true, status: res.status, data };
        }
        // Retry only transient 5xx gateway/overload responses
        if (res.status !== 502 && res.status !== 503 && res.status !== 504) {
          return { ok: false, status: res.status, data: null };
        }
        lastErr = new Error(`HTTP ${res.status}`);
      } catch (err) {
        lastStatus = 0;
        lastErr = err;
      }
      if (attempt < maxRetries) {
        const delay = baseDelayMs * Math.pow(2, attempt) + Math.floor(Math.random() * 60);
        await new Promise((r) => setTimeout(r, delay));
      }
    }
    return { ok: false, status: lastStatus, error: lastErr, data: null };
  })().finally(() => {
    inFlightGets.delete(url);
  });
  inFlightGets.set(url, promise);
  return promise;
}

function enqueueFailedLog(payload) {
  if (!payload || !payload.idempotency_key) return;
  if (failedLogQueue.some((p) => p.idempotency_key === payload.idempotency_key)) return;
  if (failedLogQueue.length >= MAX_DEAD_LETTER_LOGS) failedLogQueue.shift();
  failedLogQueue.push(payload);
}

function purgeGpsFromDeadLetterQueue() {
  for (let i = failedLogQueue.length - 1; i >= 0; i--) {
    if (isGpsBearingPayload(failedLogQueue[i])) {
      failedLogQueue.splice(i, 1);
    }
  }
}

function setLogBtnStatus(text, resetAfterMs = 2200) {
  const btn = document.getElementById("btnLogSanjaya");
  if (logLabelTimer !== null) {
    clearTimeout(logLabelTimer);
    logLabelTimer = null;
  }
  btn.textContent = text;
  if (resetAfterMs > 0) {
    logLabelTimer = setTimeout(() => {
      logLabelTimer = null;
      if (pendingLogPayload) {
        btn.textContent = failedLogQueue.length > 1
          ? `Retry Failed Logs (${failedLogQueue.length}) -> Sanjaya`
          : "Retry Failed Log -> Sanjaya";
      } else if (failedLogQueue.length > 0) {
        btn.textContent = `Replay Queued Logs (${failedLogQueue.length}) -> Sanjaya`;
      } else {
        btn.textContent = "Log Glare Spot -> Sanjaya";
      }
    }, resetAfterMs);
  }
}

function fetchWithTimeout(url, opts = {}, timeoutMs = 8000) {
  if (typeof AbortController !== "function" || !timeoutMs || timeoutMs <= 0) {
    return fetch(url, opts);
  }
  const timerController = new AbortController();
  const externalSignal = opts.signal;
  const onExternalAbort = () => timerController.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      timerController.abort();
    } else if (typeof externalSignal.addEventListener === "function") {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }
  const timerId = setTimeout(() => timerController.abort(new Error("Request timed out")), timeoutMs);
  return fetch(url, { ...opts, signal: timerController.signal }).finally(() => {
    clearTimeout(timerId);
    if (externalSignal && typeof externalSignal.removeEventListener === "function") {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  });
}

function debounce(fn, delayMs = 200) {
  let timer = null;
  return (...args) => {
    if (timer !== null) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      fn(...args);
    }, delayMs);
  };
}

function renderTableSkeleton(tbody, colCount, rowCount = 3) {
  if (!tbody) return;
  const rows = [];
  for (let r = 0; r < rowCount; r++) {
    const tr = makeEl("tr");
    for (let c = 0; c < colCount; c++) {
      const td = makeEl("td");
      td.appendChild(makeEl("span", "", "skeleton-bar"));
      tr.appendChild(td);
    }
    rows.push(tr);
  }
  tbody.replaceChildren(...rows);
}

function renderTableEmptyState(tbody, colCount, message, actionLabel = null, onAction = null) {
  if (!tbody) return;
  const tr = makeEl("tr");
  const td = makeEl("td", "", "empty-state-cell");
  td.colSpan = colCount;
  td.appendChild(makeEl("span", message));
  if (actionLabel && typeof onAction === "function") {
    const btn = makeEl("button", actionLabel, "btn");
    btn.type = "button";
    btn.addEventListener("click", onAction);
    td.appendChild(btn);
  }
  tr.appendChild(td);
  tbody.replaceChildren(tr);
}

const PENDING_REVOKES_KEY = "nivis_pending_revokes";
const MAX_PENDING_REVOKES = 50;
const REVOKE_RETRY_BASE_MS = 2000;
const REVOKE_RETRY_MAX_MS = 30000;
const pendingRevokeKeys = new Set();
const revokeRetryTimers = new Map();
const revokeRetryAttempts = new Map();
const inFlightRevokes = new Set();

function loadPendingRevokeKeys() {
  try {
    if (typeof localStorage !== "undefined") {
      const raw = localStorage.getItem(PENDING_REVOKES_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          for (const k of parsed) {
            if (typeof k === "string" && k.trim()) {
              pendingRevokeKeys.add(k.trim());
            }
          }
        }
      }
    }
  } catch {
    // Ignore storage read or JSON parse errors
  }
}

function savePendingRevokeKeys() {
  try {
    if (typeof localStorage !== "undefined") {
      localStorage.setItem(PENDING_REVOKES_KEY, JSON.stringify(Array.from(pendingRevokeKeys)));
    }
  } catch {
    // Ignore storage quota or private-mode errors
  }
}

function scheduleRevokeRetry(idempotencyKey) {
  if (!pendingRevokeKeys.has(idempotencyKey) || revokeRetryTimers.has(idempotencyKey)) return;
  const attempt = (revokeRetryAttempts.get(idempotencyKey) || 0) + 1;
  revokeRetryAttempts.set(idempotencyKey, attempt);
  const delayMs = Math.min(REVOKE_RETRY_MAX_MS, REVOKE_RETRY_BASE_MS * Math.pow(2, Math.min(attempt - 1, 4)));
  const timerId = setTimeout(() => {
    revokeRetryTimers.delete(idempotencyKey);
    if (pendingRevokeKeys.has(idempotencyKey)) {
      revokeGpsLogOnServer(idempotencyKey, { isRetry: true });
    }
  }, delayMs);
  if (timerId && typeof timerId.unref === "function") timerId.unref();
  revokeRetryTimers.set(idempotencyKey, timerId);
}

function revokeGpsLogOnServer(idempotencyKey, { isRetry = false } = {}) {
  if (typeof idempotencyKey !== "string" || !idempotencyKey.trim()) return Promise.resolve(false);
  const key = idempotencyKey.trim();
  if (!pendingRevokeKeys.has(key)) {
    while (pendingRevokeKeys.size >= MAX_PENDING_REVOKES) {
      const oldest = pendingRevokeKeys.values().next().value;
      pendingRevokeKeys.delete(oldest);
      const t = revokeRetryTimers.get(oldest);
      if (t !== undefined) {
        clearTimeout(t);
        revokeRetryTimers.delete(oldest);
      }
      revokeRetryAttempts.delete(oldest);
    }
    pendingRevokeKeys.add(key);
    savePendingRevokeKeys();
  }
  if (inFlightRevokes.has(key)) return Promise.resolve(false);
  const existingTimer = revokeRetryTimers.get(key);
  if (existingTimer !== undefined) {
    clearTimeout(existingTimer);
    revokeRetryTimers.delete(key);
  }

  inFlightRevokes.add(key);
  return fetchWithTimeout("/api/sanjaya/revoke", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idempotency_key: key }),
  }, 6000)
    .then(async (response) => {
      if (!response.ok) throw new Error("Revoke failed");
      const data = await response.json().catch(() => null);
      if (!data || data.purged !== true) {
        throw new Error("Revoke purge not confirmed");
      }
      pendingRevokeKeys.delete(key);
      revokeRetryAttempts.delete(key);
      savePendingRevokeKeys();
      return true;
    })
    .catch(() => {
      scheduleRevokeRetry(key);
      if (!isRetry) {
        showToast("Server removal could not be confirmed. Retrying...", "danger", {
          durationMs: 7000,
          actionLabel: "Retry Now",
          onAction: () => flushPendingRevokes(),
        });
      }
      return false;
    })
    .finally(() => {
      inFlightRevokes.delete(key);
    });
}

function flushPendingRevokes() {
  for (const key of Array.from(pendingRevokeKeys)) {
    revokeRetryAttempts.delete(key);
    revokeGpsLogOnServer(key, { isRetry: true });
  }
}

loadPendingRevokeKeys();
if (pendingRevokeKeys.size > 0) {
  flushPendingRevokes();
}
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("online", () => {
    flushPendingRevokes();
  });
}

if (gpsConsentCheckbox) {
  gpsConsentCheckbox.addEventListener("change", () => {
    if (!gpsConsentCheckbox.checked) {
      const keys = new Set([activeLogPayload, pendingLogPayload, ...failedLogQueue]
        .filter(isGpsBearingPayload).map(p => p.idempotency_key));
      if (isGpsBearingPayload(activeLogPayload)) {
        if (activeLogAbortController) {
          activeLogAbortController.abort();
        }
      }
      if (isGpsBearingPayload(pendingLogPayload)) {
        pendingLogPayload = null;
      }
      purgeGpsFromDeadLetterQueue();
      for (const key of keys) revokeGpsLogOnServer(key);
      if (keys.size) {
        setLogBtnStatus("GPS consent revoked - log cancelled");
      }
    }
    updateSourceAndLogMeta();
  });
}

// Log current high-OHI / glare event to Sanjaya backend
document.getElementById("btnLogSanjaya").addEventListener("click", async () => {
  const btn = document.getElementById("btnLogSanjaya");
  if (isLoggingSanjaya) return;

  let payload = pendingLogPayload || failedLogQueue[0];
  if (isGpsBearingPayload(payload) && !gpsConsentCheckbox?.checked) {
    pendingLogPayload = null;
    purgeGpsFromDeadLetterQueue();
    setLogBtnStatus("Consent revoked - log cleared");
    return;
  }

  if (!payload) {
    if (
      !latestMetrics ||
      latestMetrics.gen !== sessionGen ||
      (inputMode === "camera" && (gpsState.lastFixMs === null || Date.now() - gpsState.lastFixMs > 3000)) ||
      latestMetrics.physics.riskLevel === "UNASSESSABLE" ||
      !Number.isFinite(latestMetrics.physics.dVis) ||
      !Number.isFinite(latestMetrics.physics.ohi)
    ) {
      setFieldError("logErrorMsg", "Cannot log while telemetry is stale or UNASSESSABLE. Wait for an assessable frame.");
      setLogBtnStatus("Cannot log: stale or UNASSESSABLE");
      return;
    }
    setFieldError("logErrorMsg", "");

    const sc = scenarioSelect.options[scenarioSelect.selectedIndex].text;
    const hasGpsConsent = Boolean(gpsConsentCheckbox?.checked);
    const hasRealGps =
      hasGpsConsent &&
      inputMode === "camera" &&
      gpsState.lastFixMs !== null &&
      Number.isFinite(gpsState.lat) &&
      Number.isFinite(gpsState.lon);

    // Coarsen device GPS to 3 decimals (~110 m grid; minimum precision reduction, not anonymity)
    const shareLat = hasRealGps ? +gpsState.lat.toFixed(PUBLIC_COORD_DECIMALS) : DEMO_FALLBACK_LAT;
    const shareLon = hasRealGps ? +gpsState.lon.toFixed(PUBLIC_COORD_DECIMALS) : DEMO_FALLBACK_LON;
    const coordSource = hasRealGps ? "device_gps_unverified" : "demo_fallback_khurda";

    const eventName =
      inputMode === "sim"
        ? `Simulation Log: ${sc.slice(0, 34)}`
        : inputMode === "video"
          ? "Uploaded Video Session Log"
          : "Live Camera Session Log";

    const imuSnap = imuTracker.getState(Date.now());
    const activeRoughness = getEffectiveRoughnessIndex();
    const nearMissTag = classifyCompoundNearMiss(latestMetrics.physics.ohi, imuSnap.harshBrakeG, activeRoughness);

    payload = {
      name: nearMissTag ? `Proactive Near-Miss: ${sc.slice(0, 28)}` : eventName,
      lat: shareLat,
      lon: shareLon,
      speed_kmh: latestMetrics.activeSpeedKmh,
      d_vis_m: latestMetrics.physics.dVis,
      ohi: latestMetrics.physics.ohi,
      road_roughness_index: +activeRoughness.toFixed(3),
      harsh_brake_g: imuSnap.harshBrakeActive ? imuSnap.harshBrakeG : 0.0,
      hazard: nearMissTag
        ? `${nearMissTag} (${imuSnap.harshBrakeG}g brake, IRI ~${latestMetrics.physics.iriProxyMPerKm}, ${inputMode})`
        : `${latestMetrics.physics.riskLevel} (${inputMode}, ${getEffectiveSensorTier()}, modelled D_vis)`,
      input_mode: inputMode,
      coordinate_source: coordSource,
      gps_consent: hasRealGps,
      gps_accuracy_m: hasRealGps && Number.isFinite(gpsState.accuracyM) ? +gpsState.accuracyM.toFixed(1) : null,
      idempotency_key: generateIdempotencyKey(),
    };
    pendingLogPayload = payload;
  }

  const controller = typeof AbortController === "function" ? new AbortController() : null;
  activeLogAbortController = controller;
  activeLogPayload = payload;
  isLoggingSanjaya = true;
  btn.disabled = true;
  setLogBtnStatus("Logging observation...", 0);
  try {
    const fetchOpts = {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    };
    if (controller) fetchOpts.signal = controller.signal;
    const res = await fetchWithTimeout("/api/sanjaya/log", fetchOpts, 8000);

    // If user revoked GPS consent while the response was returning, purge server-side and discard
    if (isGpsBearingPayload(payload) && !gpsConsentCheckbox?.checked) {
      pendingLogPayload = null;
      revokeGpsLogOnServer(payload.idempotency_key);
      setLogBtnStatus("GPS consent revoked - log cancelled");
      return;
    }

    if (!res.ok) {
      // Permanent validation/revocation/framing errors drop the retained payload; transient errors keep it for retry
      if (res.status === 400 || res.status === 409 || res.status === 413 || res.status === 501) {
        pendingLogPayload = null;
        const idx = failedLogQueue.indexOf(payload);
        if (idx >= 0) failedLogQueue.splice(idx, 1);
        const msg = res.status === 409 ? "GPS consent was revoked for this key." : `Observation rejected by server (HTTP ${res.status}).`;
        setFieldError("logErrorMsg", msg);
        setLogBtnStatus(res.status === 409 ? "GPS consent revoked - cancelled" : `Log rejected (${res.status})`);
      } else {
        enqueueFailedLog(payload);
        setFieldError("logErrorMsg", `Server returned HTTP ${res.status}. Saved to retry queue.`);
        setLogBtnStatus(`Log failed (${res.status}) - queued for retry`);
      }
      return;
    }
    const out = await res.json();
    if (isGpsBearingPayload(payload) && !gpsConsentCheckbox?.checked) {
      pendingLogPayload = null;
      revokeGpsLogOnServer(payload.idempotency_key);
      setLogBtnStatus("GPS consent revoked - log cancelled");
      return;
    }
    if (!out || typeof out !== "object" || !Number.isFinite(out.total_live_logs)) {
      setLogBtnStatus("Log failed - retry");
      return;
    }
    setFieldError("logErrorMsg", "");
    pendingLogPayload = null;
    const dlqIdx = failedLogQueue.findIndex((p) => p.idempotency_key === payload.idempotency_key);
    if (dlqIdx !== -1) failedLogQueue.splice(dlqIdx, 1);
    if (out.status === "duplicate") {
      setLogBtnStatus(`Already logged #${out.total_live_logs}`);
      showToast(`Observation already recorded (#${out.total_live_logs})`, "info");
    } else {
      const coordTag = out.event?.coordinate_source === "device_gps_unverified" ? "GPS unverified" : "demo coords";
      setLogBtnStatus(`Logged #${out.total_live_logs} (${coordTag})`);
      const undoKey = payload.idempotency_key;
      showToast(`Logged #${out.total_live_logs} (${coordTag}) to Sanjaya`, "safe", {
        durationMs: 7000,
        actionLabel: "Undo",
        onAction: async () => {
          const purged = await revokeGpsLogOnServer(undoKey);
          if (purged) {
            showToast("Observation undone and removed from Sanjaya", "warn");
            const mapPanel = document.getElementById("tab-map");
            if (mapPanel && mapPanel.classList.contains("active")) initOrRefreshMap();
          }
        },
      });
    }
  } catch (err) {
    if (controller?.signal.aborted || (isGpsBearingPayload(payload) && !gpsConsentCheckbox?.checked)) {
      pendingLogPayload = null;
      setLogBtnStatus("GPS consent revoked - log cancelled");
    } else {
      enqueueFailedLog(payload);
      setLogBtnStatus("Log failed - queued for retry");
    }
  } finally {
    if (activeLogAbortController === controller) {
      activeLogAbortController = null;
      activeLogPayload = null;
    }
    isLoggingSanjaya = false;
    btn.disabled = false;
  }
});

function drawBox(ctx, box, color, labelText) {
  if (!box) return;
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.strokeRect(box.x, box.y, box.w, box.h);
  ctx.fillStyle = color;
  ctx.font = "bold 11px monospace";
  const tw = ctx.measureText(labelText).width + 8;
  const ty = Math.max(14, box.y - 3);
  ctx.fillRect(box.x, ty - 12, tw, 13);
  ctx.fillStyle = "#05070c";
  ctx.fillText(labelText, box.x + 4, ty - 2);
}

function drawEnhancedToCanvas(ctx, luma, isNir) {
  if (!enhancedImageData || enhancedImageData.width !== W || enhancedImageData.height !== H) {
    enhancedImageData = ctx.createImageData(W, H);
  }
  const d = enhancedImageData.data;
  for (let i = 0, p = 0; i < luma.length; i++, p += 4) {
    const v = Math.min(255, Math.round(luma[i] * 1.45));
    if (isNir) {
      d[p] = Math.round(v * 0.72);
      d[p + 1] = Math.min(255, Math.round(v * 1.05));
      d[p + 2] = Math.round(v * 0.85);
    } else {
      d[p] = v;
      d[p + 1] = v;
      d[p + 2] = Math.min(255, Math.round(v * 1.06));
    }
    d[p + 3] = 255;
  }
  ctx.putImageData(enhancedImageData, 0, 0);
}

// Adaptive processing cadence (bounded 2..15 FPS; never implies higher confidence)
function computeTargetFps({ speedKmh, occluded, metrics, persistPending = false }) {
  if (occluded || !metrics) return 15;
  const { out, physics } = metrics;
  if (
    physics.riskLevel === "UNASSESSABLE" ||
    physics.riskLevel === "GLARE_BLACKOUT" ||
    physics.riskLevel === "BLIND_OVERSPEED" ||
    physics.visionStatus === "DEGRADED_BLACKOUT" ||
    out.unassessable ||
    out.glareIndex > 0.18 ||
    out.nivis?.detected ||
    persistPending ||
    (Number.isFinite(physics.ohi) && physics.ohi > 0.95)
  ) {
    return 15;
  }
  if (!Number.isFinite(speedKmh) || speedKmh <= 5) {
    return 2;
  }
  return 5;
}

function cancelScheduledLoop() {
  if (loopTimerId !== null) {
    clearTimeout(loopTimerId);
    loopTimerId = null;
  }
  if (loopRafId !== null) {
    if (typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(loopRafId);
    }
    loopRafId = null;
  }
}

function scheduleNextTick(delayMs = Math.round(1000 / currentTargetFps)) {
  cancelScheduledLoop();
  if (document.hidden) return;
  const boundedDelay = Math.max(0, Math.min(1000, delayMs));
  const fire = () => {
    loopTimerId = null;
    if (document.hidden) return;
    if (typeof requestAnimationFrame === "function") {
      loopRafId = requestAnimationFrame(() => {
        loopRafId = null;
        if (!document.hidden) tick();
      });
    } else {
      tick();
    }
  };
  if (boundedDelay <= 16) {
    fire();
  } else {
    loopTimerId = setTimeout(fire, boundedDelay);
  }
}

// Adaptive on-device processing loop (non-overlapping, hidden-tab aware, stale-frame safe)
function updateSpeedGauge(speedVal, riskLevel) {
  const track = document.getElementById("gaugeTrackArc");
  const arc = document.getElementById("gaugeActiveArc");
  const dot = document.getElementById("gaugeMarkerDot");
  if (!arc || !dot || !track) return;

  if (riskLevel === "UNASSESSABLE" || !Number.isFinite(speedVal)) {
    track.setAttribute("class", "gauge-track is-unassessable");
    arc.setAttribute("d", "");
    dot.hidden = true;
    return;
  }

  track.setAttribute("class", "gauge-track");
  const clamped = Math.max(0, Math.min(100, speedVal));
  const cx = 140;
  const cy = 140;
  const r = 102;
  const theta = Math.PI * (1 - clamped / 100);
  const ex = cx + r * Math.cos(theta);
  const ey = cy - r * Math.sin(theta);
  const strokeColor =
    riskLevel === "BLIND_OVERSPEED" || riskLevel === "GLARE_BLACKOUT"
      ? "var(--danger)"
      : riskLevel === "CAUTION"
        ? "var(--citron)"
        : "var(--safe)";

  arc.setAttribute("d", clamped > 0 ? `M 38 140 A ${r} ${r} 0 0 1 ${ex.toFixed(1)} ${ey.toFixed(1)}` : "");
  arc.style.stroke = strokeColor;
  dot.setAttribute("cx", ex.toFixed(1));
  dot.setAttribute("cy", ey.toFixed(1));
  dot.style.fill = strokeColor;
  dot.hidden = false;
}

const SCENARIO_CAPTIONS = {
  led_glare_backlit_cattle: "Rural NH-16 · 6000K LED glare + unlit cattle",
  pitch_black_black_clothes: "Rural SH · Pitch-black matte-black pedestrian",
  pitch_black_parked_tractor: "Rural road · Unlit stationary tractor",
  heavy_rain_wipers_glare: "Monsoon night · Rain, wipers & wet glare",
  halogen_glare_bumpy_road: "Rural highway · Halogen glare + bumpy surface",
  daytime_rural_village: "Daytime village entry · 40 km/h limit",
};

function renderSafetyReadouts({ out, physics, hystState, activeSpeedKmh, postedLimit }) {
  const banner = document.getElementById("advisoryBanner");
  const risk = physics.riskLevel;
  if (banner) {
    banner.className = `speed-verdict ${risk}`;
  }
  const riskBadge = document.getElementById("riskBadge");
  const riskBadgeText = document.getElementById("riskBadgeText");
  if (riskBadge && riskBadgeText) {
    riskBadge.className = `risk-pill ${risk}`;
    riskBadgeText.textContent = risk.replace(/_/g, " ");
  }
  const headlineEl = document.getElementById("advisoryHeadline");
  if (headlineEl) {
    headlineEl.textContent =
      risk === "UNASSESSABLE"
        ? "Sensor unassessable — advisory suppressed"
        : risk === "GLARE_BLACKOUT"
          ? "Glare blackout — vision severely blocked"
          : risk === "BLIND_OVERSPEED"
            ? "Stopping distance exceeds visible range"
            : risk === "CAUTION"
              ? "Reduced margin or speed limit active"
              : "Stopping distance within visible range";
  }
  document.getElementById("advisoryText").textContent = physics.advisory;
  document.getElementById("visionModePill").textContent = `${out.nivis.modeUsed} | ${physics.visionStatus}`;

  const previewCap = document.getElementById("previewSceneCaption");
  if (previewCap) {
    previewCap.textContent =
      inputMode === "camera"
        ? "Live camera · Active device feed"
        : inputMode === "video"
          ? "Uploaded clip · Dashcam session video"
          : SCENARIO_CAPTIONS[scenarioSelect.value] || "Rural road · Simulated scene";
  }

  if (assessPill) {
    if (risk === "UNASSESSABLE") {
      assessPill.textContent = "UNASSESSABLE";
      assessPill.className = "pill danger";
    } else {
      assessPill.textContent = "ASSESSABLE";
      assessPill.className = "pill safe";
    }
  }

  const kpiVsafe = document.getElementById("kpiVsafe");
  const kpiDvis = document.getElementById("kpiDvis");
  const kpiDstop = document.getElementById("kpiDstop");
  const kpiOhi = document.getElementById("kpiOhi");

  if (risk === "UNASSESSABLE") {
    updateSpeedGauge(null, "UNASSESSABLE");
    kpiOhi.textContent = "—";
    kpiOhi.className = "lk-val is-danger";
    kpiOhi.style.color = "";
    kpiVsafe.textContent = "—";
    kpiVsafe.className = "gauge-val is-danger";
    kpiVsafe.style.color = "";
    document.getElementById("kpiClampSub").textContent = "Speed estimate suppressed";
    kpiDvis.textContent = "—";
    kpiDvis.className = "lk-val is-danger";
    kpiDvis.style.color = "";
    kpiDstop.textContent = "—";
    document.getElementById("kpiGapSub").textContent = physics.unassessableReason || out.unassessableReason || "Fail-safe active";
    if (rulerVisBar && rulerGapBar && rulerStopTick && rulerStatusText && rulerScaleMax) {
      rulerVisBar.style.width = "0%";
      rulerGapBar.style.left = "0%";
      rulerGapBar.style.width = "0%";
      rulerStopTick.style.left = "0%";
      rulerStopTick.hidden = true;
      rulerStatusText.textContent = "Suppressed — UNASSESSABLE";
      rulerStatusText.className = "ruler-meta suppressed";
      rulerScaleMax.textContent = "—";
      ["rulerTick25", "rulerTick50", "rulerTick75"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.textContent = "—";
      });
    }
  } else {
    updateSpeedGauge(physics.hudAdvisoryKmh, risk);
    kpiOhi.textContent = `${physics.ohi.toFixed(2)}`;
    kpiOhi.className = `lk-val ${physics.ohi > 1.15 ? "is-danger" : physics.ohi > 0.95 ? "is-warn" : "is-safe"}`;
    kpiOhi.style.color = "";
    const circNote =
      physics.circadianDeltaS > 0
        ? ` · t_r ${physics.reactionTimeS.toFixed(2)}s (+${physics.circadianDeltaS.toFixed(2)}s circadian)`
        : "";
    document.getElementById("kpiHystSub").textContent =
      (hystState.warningActive ? "Alert State: LATCHED" : "Alert State: Clear (<0.95x)") + circNote;
    kpiVsafe.textContent = `${physics.hudAdvisoryKmh}`;
    kpiVsafe.className = `gauge-val ${risk === "BLIND_OVERSPEED" || risk === "GLARE_BLACKOUT" ? "is-danger" : risk === "CAUTION" ? "is-warn" : ""}`;
    kpiVsafe.style.color = "";
    document.getElementById("kpiClampSub").textContent = physics.clampedByPosted
      ? `Driven ${activeSpeedKmh} · Clamped to V_posted ${postedLimit} (V_vis ${physics.vVisKmh})`
      : `Driven ${activeSpeedKmh} · Posted ${postedLimit ?? "unknown"} · Advisory ${physics.vSafeKmh}`;
    kpiDvis.textContent = `${Math.round(physics.dVis)} m`;
    kpiDvis.className = "lk-val";
    kpiDvis.style.color = "";
    document.getElementById("kpiGlareSub").textContent = `Glare ${(out.glareIndex * 100).toFixed(0)}% (raw ${(out.rawGlareIndex * 100).toFixed(0)}%)`;
    kpiDstop.textContent = `${Math.round(physics.dStop)} m`;
    document.getElementById("kpiGapSub").textContent = `Blind Gap: ${physics.blindGapM} m`;
    if (rulerVisBar && rulerGapBar && rulerStopTick && rulerStatusText && rulerScaleMax) {
      const scaleMax = Math.max(100, Math.ceil(Math.max(physics.dVis, physics.dStop) / 25) * 25);
      const visPct = Math.min(100, (physics.dVis / scaleMax) * 100);
      const stopPct = Math.min(100, (physics.dStop / scaleMax) * 100);
      rulerVisBar.style.width = `${visPct.toFixed(1)}%`;
      if (physics.dStop > physics.dVis) {
        rulerGapBar.style.left = `${visPct.toFixed(1)}%`;
        rulerGapBar.style.width = `${Math.max(0, stopPct - visPct).toFixed(1)}%`;
        rulerStatusText.textContent = `Blind gap: ${physics.blindGapM} m`;
        rulerStatusText.className = "ruler-meta deficit";
      } else {
        rulerGapBar.style.left = "0%";
        rulerGapBar.style.width = "0%";
        rulerStatusText.textContent = `Margin: +${(physics.dVis - physics.dStop).toFixed(1)} m`;
        rulerStatusText.className = "ruler-meta ok";
      }
      rulerStopTick.hidden = false;
      rulerStopTick.style.left = `${stopPct.toFixed(1)}%`;
      const q = (f) => Math.round(scaleMax * f);
      const t25 = document.getElementById("rulerTick25");
      const t50 = document.getElementById("rulerTick50");
      const t75 = document.getElementById("rulerTick75");
      if (t25) t25.textContent = `${q(0.25)}`;
      if (t50) t50.textContent = `${q(0.5)}`;
      if (t75) t75.textContent = `${q(0.75)}`;
      rulerScaleMax.textContent = `${scaleMax} m`;
    }
  }

  document.getElementById("kpiMs").textContent = `${out.processingMs} ms`;
  document.getElementById("perfPill").textContent = `Live 480x270: ${out.processingMs} ms | ${currentTargetFps} FPS`;

  // Experimental / Future-Scope Oncoming Headlight Optical Looming (diagnostic only; never alters V_adv)
  const kpiLoom = document.getElementById("kpiLooming");
  const kpiLoomSub = document.getElementById("kpiLoomingSub");
  if (kpiLoom && kpiLoomSub) {
    const L = out.oncomingLooming;
    if (!L || physics.riskLevel === "UNASSESSABLE" || L.status === "UNASSESSABLE") {
      kpiLoom.textContent = "UNASSESSABLE";
      kpiLoom.style.color = "var(--danger-text)";
      kpiLoomSub.textContent = "Experimental · Fail-safe active";
    } else if (L.status === "TRACKING_EXPERIMENTAL" && Number.isFinite(L.tauS)) {
      kpiLoom.textContent = `tau ${L.tauS.toFixed(1)}s (Paired)`;
      kpiLoom.style.color = "var(--warn-text)";
      kpiLoomSub.textContent = `Sep ${L.separationPx}px · Future Scope (30 FPS cal.)`;
    } else if (L.status === "SINGLE_LAMP_AMBIGUOUS") {
      kpiLoom.textContent = "SINGLE-LAMP AMBIGUOUS";
      kpiLoom.style.color = "var(--warn-text)";
      kpiLoomSub.textContent = "2-wheeler vs 1-eyed truck · Future Scope";
    } else if (L.status === "UNRELIABLE_BLOOM") {
      kpiLoom.textContent = "BLOOM MERGED";
      kpiLoom.style.color = "var(--ink-muted)";
      kpiLoomSub.textContent = "Glare fused cores · Future Scope";
    } else if (L.status === "UNRELIABLE_SHAKE") {
      kpiLoom.textContent = "SHAKE SUPPRESSED";
      kpiLoom.style.color = "var(--ink-muted)";
      kpiLoomSub.textContent = "Sep jump filtered · Future Scope";
    } else if (L.lampTopology === "PAIRED_ONCOMING") {
      kpiLoom.textContent = `PAIRED (${L.separationPx}px)`;
      kpiLoom.style.color = "var(--safe-text)";
      kpiLoomSub.textContent = "Steady / acquiring · Future Scope";
    } else {
      kpiLoom.textContent = "Clear";
      kpiLoom.style.color = "var(--safe-text)";
      kpiLoomSub.textContent = "Experimental · Does not alter V_adv";
    }
  }

  // Night Cockpit HUD
  document.getElementById("hudSpeed").textContent = risk === "UNASSESSABLE" ? "—" : String(activeSpeedKmh);
  document.getElementById("hudSafe").textContent =
    physics.hudAdvisoryKmh !== null ? `SAFE ADVISORY: ${physics.hudAdvisoryKmh} KM/H` : "SENSOR UNASSESSABLE";
  document.getElementById("hudAlert").textContent =
    out.nivis.detected && physics.riskLevel !== "UNASSESSABLE"
      ? `UNLIT HAZARD ~${out.nivis.distanceM} m AHEAD: BRAKE`
      : activeGeofenceAlert && activeGeofenceAlert.active
        ? activeGeofenceAlert.message
        : physics.advisory;
  document.getElementById("hudDvis").textContent = physics.dVis !== null ? `${physics.dVis} m` : "N/A";
  document.getElementById("hudDstop").textContent = physics.dStop !== null ? `${physics.dStop} m` : "N/A";
  document.getElementById("hudOhi").textContent = physics.ohi !== null ? `${physics.ohi.toFixed(2)}x` : "N/A";
}

function tick() {
  if (document.hidden || isProcessingFrame) return;

  // Pause frame processing while non-Live tabs are active (unless Night HUD is open)
  const livePanel = document.getElementById("tab-live");
  if (livePanel && !livePanel.classList.contains("active") && !nightHudOpen) {
    liveTabPaused = true;
    lastTickMs = null;
    lastPhysicsTickMs = null;
    scheduleNextTick(500);
    return;
  }
  if (liveTabPaused) {
    liveTabPaused = false;
    lastTickMs = null;
    lastPhysicsTickMs = null;
    lastVideoArrivalMs = null;
    processor.resetTemporalStack();
    hysteresis.reset();
    if (inputMode === "camera" || inputMode === "video") {
      invalidateSessionMetrics();
    }
  }

  isProcessingFrame = true;
  try {
    const tickGen = sessionGen;
    const nowMs = performance.now();
    const rawDtS = lastTickMs !== null ? (nowMs - lastTickMs) / 1000.0 : 1.0 / Math.max(2, currentTargetFps);
    const dtS = Math.max(MIN_TICK_DT_S, Math.min(MAX_TICK_DT_S, rawDtS));
    const effectiveFps = 1.0 / dtS;
    const rawPhysicsDtS = lastPhysicsTickMs !== null ? (nowMs - lastPhysicsTickMs) / 1000.0 : 1.0 / Math.max(2, currentTargetFps);
    const physicsDtS = Math.max(MIN_TICK_DT_S, Math.min(MAX_TICK_DT_S, rawPhysicsDtS));

    // Avoid combining widely separated frames into the 3-frame temporal stack
    const expectedIntervalS = 1.0 / Math.max(2, currentTargetFps);
    const temporalResetGapS = Math.max(TEMPORAL_RESET_GAP_S, expectedIntervalS * 1.5);
    if (lastTickMs !== null && rawDtS > temporalResetGapS) {
      processor.resetTemporalStack();
    }

    const scId = scenarioSelect.value;
    const meta = SCENARIO_META[scId] || SCENARIO_META.led_glare_backlit_cattle;
    const useLiveGpsCheck = inputMode === "camera";
    const tier = getEffectiveSensorTier();
    const speedKmh = Number(speedSlider.value);
    const vehicleClass = vehicleSelect.value;
    const horizonFrac = Number(horizonSlider.value) / 100.0;
    const postedLimit = postedSelect.value === "auto" ? (useLiveGpsCheck ? null : meta.postedLimit) : Number(postedSelect.value);
    const gpsAgeS = useLiveGpsCheck && gpsState.lastFixMs !== null ? (Date.now() - gpsState.lastFixMs) / 1000 : null;
    const activeSpeedKmh = useLiveGpsCheck ? gpsState.speedKmh : speedKmh;

    const hasVideoCallback = typeof hiddenVideo.requestVideoFrameCallback === "function";
    let shouldRunVision = false;
    let videoUnassessableReason = null;

    if (simulateOccluded) {
      srcCtx.fillStyle = "#040404";
      srcCtx.fillRect(0, 0, W, H);
      lastProcessedVideoSeq = -1;
      lastProcessedVideoTime = -1;
      shouldRunVision = true;
    } else if (inputMode === "sim") {
      const vMs = speedKmh / 3.6;
      simDistanceM -= vMs * dtS;
      if (simDistanceM < 15.0) {
        simDistanceM = 80.0;
        processor.reset();
      }
      drawSimulatedRuralFrame(srcCtx, W, H, {
        scenario: scId,
        distanceM: simDistanceM,
        frameIdx,
        sensorTier: tier,
        horizonFrac,
      });
      shouldRunVision = true;
    } else {
      const ready = hiddenVideo.readyState >= 2;
      const curTime = hiddenVideo.currentTime;
      const curKey = inputMode === "video" ? activeVideoObjectUrl || hiddenVideo.src || "" : "camera";
      const hasNewSeq = hasVideoCallback && videoFrameCbHandle !== null && videoFrameSeq !== lastProcessedVideoSeq;
      const hasNewTime = curKey !== lastProcessedVideoKey || curTime !== lastProcessedVideoTime;
      const hasNewFrame = ready && (hasVideoCallback && videoFrameCbHandle !== null ? hasNewSeq : hasNewTime);

      if (hasNewFrame || (ready && forceReprocessFrame)) {
        srcCtx.drawImage(hiddenVideo, 0, 0, W, H);
        lastProcessedVideoKey = curKey;
        lastProcessedVideoTime = curTime;
        lastProcessedVideoSeq = videoFrameSeq;
        if (hasNewFrame) lastVideoArrivalMs = nowMs;
        shouldRunVision = true;
      } else if (inputMode === "camera" || inputMode === "video") {
        // Never silently retain stale SAFE/ASSESSABLE status when live camera or uploaded video stalls/pauses
        const expectedIntervalMs = Math.round(1000 / Math.max(2, currentTargetFps));
        const staleVideoMs = Math.max(750, Math.min(STALE_VIDEO_MS, expectedIntervalMs * 3));
        const videoAgeMs = lastVideoArrivalMs !== null ? nowMs - lastVideoArrivalMs : staleVideoMs;
        const srcLabel = inputMode === "camera" ? "Camera" : "Uploaded video";
        if (!ready) {
          videoUnassessableReason = inputMode === "camera" ? "Camera video stream unavailable" : "Uploaded video unavailable";
        } else if (inputMode === "video" && hiddenVideo.paused) {
          videoUnassessableReason = "Uploaded video paused (stale frame)";
        } else if (videoAgeMs >= staleVideoMs) {
          videoUnassessableReason = `${srcLabel} frame stale (${(videoAgeMs / 1000).toFixed(1)}s >= ${(staleVideoMs / 1000).toFixed(1)}s)`;
        }
      }
    }

    const doPhysicsOnly = !shouldRunVision && (videoUnassessableReason !== null || useLiveGpsCheck || forcePhysicsRefresh);
    if (!shouldRunVision && !doPhysicsOnly) {
      return;
    }
    forceReprocessFrame = false;
    forcePhysicsRefresh = false;

    let out;
    if (shouldRunVision) {
      lastTickMs = nowMs;
      frameIdx++;
      const rawFrame = srcCtx.getImageData(0, 0, W, H);
      out = processor.processFrame(rawFrame.data, {
        sensorTier: tier,
        weather: inputMode === "sim" ? meta.weather : "dry",
        fps: effectiveFps,
        horizonFrac,
        width: W,
        height: H,
      });
      lastVisionOut = out;

      // Render Left (Baseline)
      baseCtx.putImageData(rawFrame, 0, 0);
      if (out.unassessable) {
        document.getElementById("baseStatus").textContent = "UNASSESSABLE";
        document.getElementById("baseStatus").className = "pill danger";
      } else if (out.baseline.detected) {
        drawBox(baseCtx, out.baseline.bbox, "#D2C77A", `RAW ~${out.baseline.distanceM}m`);
        document.getElementById("baseStatus").textContent = `Detected ~${out.baseline.distanceM}m`;
        document.getElementById("baseStatus").className = "pill warn";
      } else {
        document.getElementById("baseStatus").textContent = out.glareIndex > 0.3 ? "BLIND IN GLARE" : "No Detection";
        document.getElementById("baseStatus").className = "pill danger";
      }

      // Render Right (NIVIS enhanced + subtle ego-lane trapezoid & horizon reticle)
      drawEnhancedToCanvas(nivisCtx, out.enhancedLuma, tier === "tier2_nir_850nm");
      const hyPx = Math.round(H * horizonFrac);
      nivisCtx.strokeStyle = "rgba(132,184,155,0.52)";
      nivisCtx.lineWidth = 1.25;
      nivisCtx.beginPath();
      nivisCtx.moveTo(W * 0.46, hyPx);
      nivisCtx.lineTo(W * 0.59, hyPx);
      nivisCtx.lineTo(W * 0.89, H * 0.94);
      nivisCtx.lineTo(W * 0.34, H * 0.94);
      nivisCtx.closePath();
      nivisCtx.stroke();

      // Horizontal horizon alignment line (subtle copper hairline)
      nivisCtx.strokeStyle = "rgba(193,123,85,0.4)";
      nivisCtx.setLineDash([5, 5]);
      nivisCtx.beginPath();
      nivisCtx.moveTo(0, hyPx);
      nivisCtx.lineTo(W, hyPx);
      nivisCtx.stroke();
      nivisCtx.setLineDash([]);

      // Subtle corner-bracket reticle at vanishing point (matches Figma reference)
      const rx0 = W * 0.5 - 24;
      const rx1 = W * 0.5 + 24;
      const ry0 = hyPx - 18;
      const ry1 = hyPx + 18;
      const br = 8;
      nivisCtx.strokeStyle = "rgba(231,227,215,0.55)";
      nivisCtx.lineWidth = 1.25;
      nivisCtx.beginPath();
      nivisCtx.moveTo(rx0, ry0 + br); nivisCtx.lineTo(rx0, ry0); nivisCtx.lineTo(rx0 + br, ry0);
      nivisCtx.moveTo(rx1 - br, ry0); nivisCtx.lineTo(rx1, ry0); nivisCtx.lineTo(rx1, ry0 + br);
      nivisCtx.moveTo(rx0, ry1 - br); nivisCtx.lineTo(rx0, ry1); nivisCtx.lineTo(rx0 + br, ry1);
      nivisCtx.moveTo(rx1 - br, ry1); nivisCtx.lineTo(rx1, ry1); nivisCtx.lineTo(rx1, ry1 - br);
      nivisCtx.stroke();

      if (out.wiperRejected) {
        nivisCtx.fillStyle = "rgba(210,199,122,0.92)";
        nivisCtx.font = "bold 12px monospace";
        nivisCtx.fillText("WIPER SWEEP MASKED", 150, 26);
      }
      if (out.unassessable) {
        nivisCtx.fillStyle = "rgba(224,82,70,0.92)";
        nivisCtx.font = "bold 13px monospace";
        nivisCtx.fillText("FAIL-SAFE: UNASSESSABLE", 132, H / 2);
      }
      if (inputMode === "sim" && !simulateOccluded) {
        nivisCtx.fillStyle = "rgba(10,17,17,0.82)";
        nivisCtx.fillRect(10, H - 28, 128, 18);
        nivisCtx.fillStyle = "#E7E3D7";
        nivisCtx.font = "bold 10px monospace";
        nivisCtx.fillText(`TRUE DIST: ${simDistanceM.toFixed(0)} m`, 16, H - 15);
      }
      if (out.nivis.detected) {
        const ttcTxt = out.nivis.ttcSec ? ` TTC ${out.nivis.ttcSec}s` : "";
        drawBox(nivisCtx, out.nivis.bbox, "#E05246", `HAZARD ~${out.nivis.distanceM}m${ttcTxt}`);
      }
    } else {
      out = lastVisionOut || {
        glareIndex: 0,
        rawGlareIndex: 0,
        roadContrast: 0,
        unassessable: true,
        unassessableReason: videoUnassessableReason || "No frame available",
        processingMs: 0,
        nivis: { detected: false, distanceM: null, ttcSec: null, modeUsed: "UNASSESSABLE" },
      };
    }

    const effectiveUnassessable = videoUnassessableReason || out.unassessableReason;
    const activeRoughness = getEffectiveRoughnessIndex();
    const imuSnap = imuTracker.getState(Date.now());
    const circMode = circadianSelect ? circadianSelect.value : "off";
    const circadianFatigueMode = circMode !== "off";
    const circadianHour = circMode === "sim_3am" ? 3 : circMode === "auto" ? new Date().getHours() : null;
    const sessionDriveMinutes = circadianFatigueMode ? Math.max(0, (Date.now() - sessionStartedAtMs) / 60000) : 0;

    const physics = evaluateSpeedPhysics({
      speedKmh: activeSpeedKmh,
      glareIndex: out.glareIndex,
      roadContrast: out.roadContrast,
      vehicleClass,
      weather: inputMode === "sim" ? meta.weather : "dry",
      sensorTier: tier,
      lightingRegime: inputMode === "sim" ? meta.regime : (out.nivis.modeUsed === "DAYTIME_CORRIDOR" ? "daytime" : (out.glareIndex > 0.12 ? "night_glare" : "night_dark")),
      oncomingLamp: inputMode === "sim" ? meta.lamp : "white_led",
      postedSpeedLimitKmh: postedLimit,
      cameraUnassessableReason: effectiveUnassessable,
      liveGpsMode: useLiveGpsCheck,
      gpsAgeS,
      gpsAccuracyM: gpsState.accuracyM,
      roadRoughnessIndex: activeRoughness,
      circadianFatigueMode,
      localHour: circadianHour,
      sessionDriveMinutes,
    });

    // Closed-Loop 500 m Offline Blackspot Geofence (Pre-Glare Advance Shield)
    const assessable = physics.riskLevel !== "UNASSESSABLE";
    if (useLiveGpsCheck) {
      speedLabel.textContent = assessable ? `${activeSpeedKmh} km/h (GPS)` : "Speed unavailable";
    }
    const position = useLiveGpsCheck ? gpsState : simulatedGeofenceCoords;
    activeGeofenceAlert =
      assessable && position
        ? findNearestBlackspotAlert({
            lat: position.lat,
            lon: position.lon,
            corridors: useLiveGpsCheck
              ? loadOfflineGeofenceCorridors().filter(isEligibleLiveGeofenceCorridor)
              : loadOfflineGeofenceCorridors(),
            maxSpeedKmh: physics.hudAdvisoryKmh,
            radiusM: 500.0,
          })
        : null;
    if (geofenceBanner) {
      if (activeGeofenceAlert && activeGeofenceAlert.active) {
        const tag = activeGeofenceAlert.proactiveNearMiss ? "PROACTIVE NEAR-MISS ZONE" : "OFFLINE 500M GEOFENCE";
        geofenceBanner.replaceChildren(
          makeEl("span", activeGeofenceAlert.message),
          makeEl("span", `${tag} · OHI ${activeGeofenceAlert.peakOhi ?? "--"}x`, "pill warn"),
        );
        geofenceBanner.hidden = false;
        const cid = activeGeofenceAlert.corridorId || "zone";
        const lastAlertAt = lastGeofenceAlertById.get(cid) || -99999;
        if (Date.now() - lastAlertAt > 30000) {
          lastGeofenceAlertById.set(cid, Date.now());
          playOfflineCue("caution");
          showToast("Approaching a glare zone", "warn", { durationMs: 5000 });
        }
      } else {
        geofenceBanner.hidden = true;
      }
    }

    const kpiPav = document.getElementById("kpiPavement");
    const kpiBrake = document.getElementById("kpiBrakeSub");
    if (kpiPav) {
      kpiPav.textContent = `mu ${physics.effectiveMu.toFixed(2)} | ${physics.pavementCondition}`;
      kpiPav.style.color =
        physics.pavementCondition === "SEVERE_ROUGH"
          ? "var(--danger-text)"
          : physics.pavementCondition === "PATCHED_RURAL"
            ? "var(--warn-text)"
            : "var(--safe-text)";
    }
    if (kpiBrake) {
      kpiBrake.textContent = `IRI ~${physics.iriProxyMPerKm} · ${imuEnabled ? "IMU Live" : "Manual"} · Brake ${imuSnap.harshBrakeG.toFixed(2)}g`;
    }

    const nearMissTag =
      physics.riskLevel !== "UNASSESSABLE"
        ? classifyCompoundNearMiss(physics.ohi, imuSnap.harshBrakeG, activeRoughness)
        : null;
    if (nearMissTag && Date.now() - lastNearMissToastMs > 6000) {
      lastNearMissToastMs = Date.now();
      const nmLabel =
        nearMissTag === "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE"
          ? `COMPOUND NEAR-MISS (${imuSnap.harshBrakeG}g brake + rough road @ OHI ${physics.ohi}x)`
          : `PROACTIVE NEAR-MISS (${imuSnap.harshBrakeG}g brake @ OHI ${physics.ohi}x)`;
      showToast(nmLabel, "danger", {
        durationMs: 6500,
        actionLabel: "Log Near-Miss",
        onAction: () => {
          const drawer = document.getElementById("logSpotDrawer");
          if (drawer) drawer.open = true;
          const logBtn = document.getElementById("btnLogSanjaya");
          if (logBtn) logBtn.click();
        },
      });
    }

    lastPhysicsTickMs = nowMs;
    const hystState = hysteresis.update({
      ohi: physics.ohi,
      riskLevel: physics.riskLevel,
      dtS: physicsDtS,
      nowMs: Date.now(),
      urgentHazard: Boolean(out.nivis.detected && out.nivis.distanceM <= 42 && physics.riskLevel !== "UNASSESSABLE"),
    });
    if (hystState.triggerCue) playOfflineCue(hystState.triggerCue);

    if (tickGen === sessionGen) {
      latestMetrics = { out, physics, activeSpeedKmh, gen: tickGen };
    }
    currentTargetFps = computeTargetFps({
      speedKmh: activeSpeedKmh,
      occluded: simulateOccluded,
      metrics: latestMetrics,
      persistPending: processor.persistCount > 0,
    });

    if (out.nivis.detected && physics.riskLevel !== "UNASSESSABLE") {
      document.getElementById("nivisStatus").textContent = `LOCKED ~${out.nivis.distanceM}m`;
      document.getElementById("nivisStatus").className = "pill safe";
      document.getElementById("kpiObs").textContent = `HAZARD ~${out.nivis.distanceM}m`;
      document.getElementById("kpiObs").style.color = "var(--danger-text)";
      document.getElementById("kpiTtc").textContent = out.nivis.ttcSec ? `Looming TTC: ${out.nivis.ttcSec}s` : `Mode: ${out.nivis.modeUsed}`;
    } else {
      const isUnass = physics.riskLevel === "UNASSESSABLE" || out.unassessable;
      document.getElementById("nivisStatus").textContent = isUnass
        ? "UNASSESSABLE"
        : out.wiperRejected
          ? "Wiper Masked"
          : physics.visionStatus === "DEGRADED_BLACKOUT"
            ? "GLARE BLACKOUT -> V_SAFE"
            : "Scanning Corridor";
      document.getElementById("nivisStatus").className =
        isUnass || physics.visionStatus === "DEGRADED_BLACKOUT" ? "pill danger" : "pill safe";
      document.getElementById("kpiObs").textContent = isUnass ? "UNASSESSABLE" : (physics.visionStatus === "DEGRADED_BLACKOUT" ? "DEGRADED" : "Clear");
      document.getElementById("kpiObs").style.color = isUnass ? "var(--danger-text)" : (physics.visionStatus === "DEGRADED_BLACKOUT" ? "var(--warn-text)" : "var(--safe-text)");
      document.getElementById("kpiTtc").textContent = `Mode: ${out.nivis.modeUsed}`;
    }

    renderSafetyReadouts({ out, physics, hystState, activeSpeedKmh, postedLimit });
  } catch {
    // Isolate any single-frame glitch so the live safety loop never stalls permanently
    processor.resetTemporalStack();
    invalidateSessionMetrics();
    activeGeofenceAlert = null;
    if (geofenceBanner) geofenceBanner.hidden = true;
    document.getElementById("hudSafe").textContent = "SENSOR UNASSESSABLE";
    document.getElementById("hudAlert").textContent = "Frame unavailable";
    document.getElementById("hudSpeed").textContent = "—";
    document.getElementById("kpiVsafe").textContent = "—";
    document.getElementById("advisoryHeadline").textContent = "Sensor unassessable";
    document.getElementById("advisoryText").textContent = "Frame unavailable";
    const assessEl = document.getElementById("assessPill");
    if (assessEl) {
      assessEl.textContent = "UNASSESSABLE";
      assessEl.className = "pill danger";
    }
  } finally {
    isProcessingFrame = false;
    if (!document.hidden) {
      const targetIntervalMs = Math.round(1000 / currentTargetFps);
      const elapsedMs = performance.now() - (lastTickMs ?? performance.now());
      scheduleNextTick(Math.max(16, targetIntervalMs - elapsedMs));
    }
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    cancelScheduledLoop();
    stopVideoFrameTracking();
    releaseWakeLock();
  } else {
    lastTickMs = null;
    lastPhysicsTickMs = null;
    lastVideoArrivalMs = null;
    processor.resetTemporalStack();
    hysteresis.reset();
    if (inputMode === "camera" || inputMode === "video") {
      invalidateSessionMetrics();
      startVideoFrameTracking();
    }
    if (nightHudOpen && isCockpitFullscreen()) {
      requestWakeLockIfEligible();
    }
    scheduleNextTick(0);
  }
});

scheduleNextTick(0);

// TAB 2: Odisha Sanjaya Map + Airplane-Mode Offline SVG Corridor Fallback
function formatProvenanceBadge(c) {
  switch (c.record_type) {
    case "seeded_illustrative":
      return { text: "SEEDED DEMO", cls: "warn" };
    case "session_logged_simulation":
      return { text: "SIM LOG", cls: "muted" };
    case "session_logged_video":
      return { text: "VIDEO LOG", cls: "muted" };
    case "session_logged_live_camera":
      return { text: "CAMERA LOG (UNVERIFIED)", cls: "warn" };
    case "session_logged_unspecified":
      return { text: "SESSION LOG", cls: "muted" };
    default:
      return c.is_seeded ? { text: "SEEDED DEMO", cls: "warn" } : { text: "SESSION LOG", cls: "muted" };
  }
}

function formatCoordProvenance(c) {
  switch (c.coordinate_source) {
    case "demo_fallback_khurda":
      return "Demo fallback coordinates";
    case "device_gps_unverified":
      return "Client GPS (unverified, ~110 m)";
    case "client_supplied_unverified":
      return "Client coordinates (unverified)";
    case "corridor_reference_coords":
      return "Corridor reference coordinates";
    default:
      return "Unspecified coordinates";
  }
}

function formatMetric(value, unit = "") {
  return Number.isFinite(value) ? `${value}${unit}` : "N/A";
}

function buildPopupNode(c) {
  const badge = formatProvenanceBadge(c);
  const coordNote = formatCoordProvenance(c);
  const box = makeEl("div");

  box.appendChild(makeEl("strong", c.name ?? "Unnamed corridor"));
  box.appendChild(document.createTextNode(" "));
  box.appendChild(makeEl("span", badge.text, `pill ${badge.cls}`));
  box.appendChild(makeEl("br"));

  box.appendChild(makeEl("b", "Peak OHI: "));
  box.appendChild(document.createTextNode(`${formatMetric(c.peak_ohi, "x")} | `));
  box.appendChild(makeEl("b", "Est. D_vis: "));
  box.appendChild(
    document.createTextNode(`${formatMetric(c.measured_d_vis_m, "m")} @ ${formatMetric(c.avg_night_speed_kmh, " km/h")}`)
  );
  box.appendChild(makeEl("br"));

  box.appendChild(makeEl("b", "Coords: "));
  box.appendChild(document.createTextNode(coordNote));
  box.appendChild(makeEl("br"));

  box.appendChild(makeEl("b", "Hazard: "));
  box.appendChild(document.createTextNode(String(c.dominant_hazard ?? "N/A")));
  box.appendChild(makeEl("br"));

  box.appendChild(makeEl("b", "Fix: "));
  box.appendChild(document.createTextNode(`${c.recommended_fix ?? "N/A"} (${formatCostInr(c.est_fix_cost_inr)})`));
  return box;
}

function applyMapVisibility(useOffline) {
  const mapDiv = document.getElementById("sanjayaMap");
  const offWrap = document.getElementById("offlineMapWrap");
  if (mapDiv) mapDiv.style.display = useOffline ? "none" : "block";
  if (offWrap) offWrap.style.display = useOffline ? "block" : "none";
}

function syncOfflineMapUi({ useOffline, tileFailed = false, apiError = false } = {}) {
  const offline = Boolean(useOffline);
  effectiveOfflineMap = offline;
  applyMapVisibility(offline);
  const toggleBtn = document.getElementById("btnToggleOfflineMap");
  if (toggleBtn) {
    toggleBtn.classList.toggle("is-on", offline);
    toggleBtn.setAttribute("aria-checked", offline ? "true" : "false");
  }
  const statusEl = document.getElementById("mapStatusIndicator");
  const statusText = document.getElementById("mapStatusText");
  if (statusEl) {
    statusEl.classList.toggle("is-online", !offline && !tileFailed && !apiError);
    statusEl.classList.toggle("is-error", Boolean(apiError));
  }
  if (statusText) {
    if (apiError) {
      statusText.textContent = "Offline · Corridor API unreachable";
    } else if (tileFailed) {
      statusText.textContent = "Offline · Tiles unavailable (SVG fallback)";
    } else if (offline) {
      statusText.textContent = "Offline · SVG fallback";
    } else {
      statusText.textContent = "Online · Leaflet map";
    }
  }
}

function renderOfflineCorridorSvg(corridors) {
  const svg = document.getElementById("offlineCorridorSvg");
  const infoEl = document.getElementById("offlineSelectedInfo");
  if (!svg) return;
  // Map real Odisha lat/lon bounding box (lat 19.35..20.75, lon 84.95..86.15) into 820x340 SVG
  const minLat = 19.35, maxLat = 20.75, minLon = 84.95, maxLon = 86.15;
  const proj = (lat, lon) => ({
    x: Math.round(70 + ((lon - minLon) / (maxLon - minLon)) * 680),
    y: Math.round(300 - ((lat - minLat) / (maxLat - minLat)) * 260),
  });

  const nodes = [];
  const defs = makeSvgEl("defs");
  const pattern = makeSvgEl("pattern", { id: "grid", width: 41, height: 40, patternUnits: "userSpaceOnUse" });
  pattern.appendChild(makeSvgEl("path", { d: "M 41 0 L 0 0 0 40", fill: "none", class: "svg-grid-line" }));
  defs.appendChild(pattern);
  nodes.push(defs);

  nodes.push(makeSvgEl("rect", { width: 820, height: 340, fill: "url(#grid)" }));

  // Subtle illustrative contour curves (background texture only, not geographic topography)
  for (let i = 0; i < 8; i++) {
    const startY = 340 - i * 16;
    const ctrlX = 165 + i * 20;
    const flatY = 128 - i * 6;
    const endX = 635 + i * 20;
    nodes.push(
      makeSvgEl("path", {
        d: `M 0 ${startY} C ${ctrlX} ${startY - 40}, 150 ${flatY}, 420 ${flatY} S ${endX} ${flatY}, 820 ${Math.max(0, flatY - 120)}`,
        class: "svg-contour",
      })
    );
  }

  if (!Array.isArray(corridors) || corridors.length === 0) {
    nodes.push(
      makeSvgEl("polyline", {
        points: "0,268 140,238 245,256 385,182 465,198 615,108 705,126 820,58",
        class: "svg-empty-route",
      })
    );
    svg.replaceChildren(...nodes);
    return;
  }

  const headerText = makeSvgEl("text", { x: 16, y: 22, class: "svg-meta" });
  headerText.textContent = "ODISHA CORRIDOR PROJECTION (19.35N-20.75N, 84.95E-86.15E) | OFFLINE VECTOR LAYER";
  nodes.push(headerText);

  // NH-16 corridor polyline connecting real Odisha markers south -> north
  const nh16Ids = ["OD-NH16-RMB-03", "OD-NH16-BLG-02", "OD-NH16-KHD-01", "OD-NH16-MNG-06"];
  const nh16Pts = nh16Ids
    .map((id) => corridors.find((c) => c.id === id))
    .filter((c) => c && Number.isFinite(c.lat) && Number.isFinite(c.lon))
    .map((c) => {
      const p = proj(c.lat, c.lon);
      return `${p.x},${p.y}`;
    })
    .join(" ");
  if (nh16Pts) {
    nodes.push(
      makeSvgEl("polyline", {
        points: nh16Pts,
        fill: "none",
        stroke: "#84B89B",
        "stroke-width": 3,
        "stroke-dasharray": "8 4",
        opacity: 0.85,
      })
    );
  }

  // Connect SH-13 and MDR branches from Khurda/Manguli
  const khd = corridors.find((c) => c.id === "OD-NH16-KHD-01");
  const prk = corridors.find((c) => c.id === "OD-SH13-PRK-04");
  const atg = corridors.find((c) => c.id === "OD-MDR-ATG-05");
  if (khd && prk && Number.isFinite(khd.lat) && Number.isFinite(khd.lon) && Number.isFinite(prk.lat) && Number.isFinite(prk.lon)) {
    const a = proj(khd.lat, khd.lon), b = proj(prk.lat, prk.lon);
    nodes.push(makeSvgEl("line", { x1: a.x, y1: a.y, x2: b.x, y2: b.y, stroke: "#C17B55", "stroke-width": 2, "stroke-dasharray": "4 4", opacity: 0.85 }));
  }
  if (khd && atg && Number.isFinite(khd.lat) && Number.isFinite(khd.lon) && Number.isFinite(atg.lat) && Number.isFinite(atg.lon)) {
    const a = proj(khd.lat, khd.lon), b = proj(atg.lat, atg.lon);
    nodes.push(makeSvgEl("line", { x1: a.x, y1: a.y, x2: b.x, y2: b.y, stroke: "#C17B55", "stroke-width": 2, "stroke-dasharray": "4 4", opacity: 0.85 }));
  }

  const svgMinX = 10, svgMaxX = 810, svgMinY = 34, svgMaxY = 312;
  const labelH = 14, labelPadX = 4, labelPadY = 2;
  const boxesOverlap = (a, b) => a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  let outOfBoundsCount = 0;
  const inBounds = [];
  corridors.forEach((c) => {
    if (!Number.isFinite(c.lat) || !Number.isFinite(c.lon)) return;
    if (c.lat < minLat || c.lat > maxLat || c.lon < minLon || c.lon > maxLon) {
      outOfBoundsCount++;
      return;
    }
    const p = proj(c.lat, c.lon);
    const col = c.severity === "CRITICAL" ? "#E05246" : c.severity === "HIGH" ? "#D2C77A" : "#84B89B";
    const ohiTxt = Number.isFinite(c.peak_ohi) ? `${c.peak_ohi}x` : "N/A";
    const text = `${c.id ?? "LOG"} (OHI ${ohiTxt})`;
    const labelW = Math.ceil(text.length * 6.9) + 6;
    inBounds.push({ c, p, col, text, labelW });
  });

  // Deterministic placement order independent of live-log arrival order
  const sorted = [...inBounds].sort(
    (a, b) => a.p.y - b.p.y || a.p.x - b.p.x || String(a.c.id ?? "").localeCompare(String(b.c.id ?? ""))
  );
  const markerBoxes = inBounds.map(({ p }) => ({ x0: p.x - 11, y0: p.y - 11, x1: p.x + 11, y1: p.y + 11 }));
  const placedLabels = [];
  const placements = new Map();

  sorted.forEach((item) => {
    const { p, labelW } = item;
    const preferRight = p.x < 440;
    const makeCandidate = (anchorX, baselineY, anchor) => {
      const rawX0 = anchor === "end" ? anchorX - labelW : anchor === "middle" ? anchorX - labelW / 2 : anchorX;
      const x0 = clamp(rawX0, svgMinX, svgMaxX - labelW);
      const y0 = clamp(baselineY - 10, svgMinY, svgMaxY - labelH);
      const rect = { x0, y0, x1: x0 + labelW, y1: y0 + labelH };
      const padRect = { x0: x0 - labelPadX, y0: y0 - labelPadY, x1: x0 + labelW + labelPadX, y1: y0 + labelH + labelPadY };
      const textX = anchor === "end" ? x0 + labelW : anchor === "middle" ? x0 + labelW / 2 : x0;
      const textY = y0 + 10;
      const hitsLabel = placedLabels.some((b) => boxesOverlap(padRect, b));
      const hitsMarker = markerBoxes.some((b) => boxesOverlap(rect, b));
      const dist = Math.hypot((x0 + labelW / 2) - p.x, (y0 + labelH / 2) - p.y);
      return { x0, y0, textX, textY, anchor, rect, padRect, hitsLabel, hitsMarker, dist };
    };

    const sides = preferRight ? ["start", "end"] : ["end", "start"];
    const fanOffsets = [0, -18, 18, -36, 36, -54, 54, -72, 72, -90, 90, -108, 108, -126, 126];
    let chosen = null;
    let fallbackNoLabelHit = null;

    // 1. Direct orthogonal & fan slots around the marker
    for (const dy of fanOffsets) {
      for (const anchor of sides) {
        const ax = anchor === "end" ? p.x - 16 : p.x + 15;
        const cand = makeCandidate(ax, p.y + 4 + dy, anchor);
        if (!cand.hitsLabel && !cand.hitsMarker) {
          chosen = cand;
          break;
        }
        if (!cand.hitsLabel && !fallbackNoLabelHit) {
          fallbackNoLabelHit = cand;
        }
      }
      if (chosen) break;
    }

    // 2. Centered above/below marker if tight horizontally
    if (!chosen) {
      for (const dy of [-18, 22, -36, 40]) {
        const cand = makeCandidate(p.x, p.y + dy, "middle");
        if (!cand.hitsLabel && !cand.hitsMarker) {
          chosen = cand;
          break;
        }
        if (!cand.hitsLabel && !fallbackNoLabelHit) {
          fallbackNoLabelHit = cand;
        }
      }
    }

    // 3. Deterministic grid fallback for dense co-located stacks (e.g. many Khurda fallback logs)
    if (!chosen && !fallbackNoLabelHit) {
      for (let gy = svgMinY + 10; gy <= svgMaxY - 4; gy += 18) {
        for (let gx = svgMinX; gx <= svgMaxX - labelW; gx += 40) {
          const cand = makeCandidate(gx, gy, "start");
          if (!cand.hitsLabel) {
            fallbackNoLabelHit = cand;
            if (!cand.hitsMarker) {
              chosen = cand;
              break;
            }
          }
        }
        if (chosen) break;
      }
    }

    const finalPos = chosen || fallbackNoLabelHit || makeCandidate(p.x + 15, p.y + 4, "start");
    placedLabels.push(finalPos.rect);
    placements.set(item, finalPos);
  });

  // Render leader lines & marker circles at truthful geographic coordinates first
  const leaderLayer = [];
  const markerLayer = [];
  const labelLayer = [];

  sorted.forEach((item) => {
    const { c, p, col, text } = item;
    const pos = placements.get(item);
    const displaced = Math.abs(pos.y0 + labelH / 2 - p.y) > 10 || (pos.x0 - p.x > 18) || (p.x - (pos.x0 + item.labelW) > 18);
    const onSelect = () => {
      const badge = formatProvenanceBadge(c);
      const coordLabel = formatCoordProvenance(c);
      infoEl.textContent = `[${badge.text} | ${coordLabel}] ${c.name ?? "Unnamed"} | Peak OHI ${formatMetric(c.peak_ohi, "x")} (Est. D_vis ${formatMetric(c.measured_d_vis_m, "m")} @ ${formatMetric(c.avg_night_speed_kmh, " km/h")}) | Fix: ${c.recommended_fix ?? "N/A"} (${formatCostInr(c.est_fix_cost_inr)})`;
    };

    if (displaced) {
      const attachX = clamp(p.x, pos.rect.x0, pos.rect.x1);
      const attachY = clamp(p.y, pos.rect.y0, pos.rect.y1);
      leaderLayer.push(
        makeSvgEl("line", {
          x1: p.x,
          y1: p.y,
          x2: attachX,
          y2: attachY,
          stroke: "#85928C",
          "stroke-width": 1,
          "stroke-dasharray": "2 2",
          opacity: 0.9,
        })
      );
    }

    const mg = makeSvgEl("g", { class: "offline-pt", style: "cursor:pointer;" });
    mg.appendChild(makeSvgEl("circle", { cx: p.x, cy: p.y, r: 9, fill: col, stroke: "#E7E3D7", "stroke-width": 1.8 }));
    mg.addEventListener("click", onSelect);
    markerLayer.push(mg);

    const lg = makeSvgEl("g", { class: "offline-label", style: "cursor:pointer;" });
    lg.appendChild(
      makeSvgEl("rect", {
        x: pos.rect.x0 - 2,
        y: pos.rect.y0 - 1,
        width: item.labelW + 4,
        height: labelH + 2,
        rx: 2,
        class: "svg-label-bg",
        stroke: displaced ? "var(--border-strong)" : "none",
        "stroke-width": displaced ? 0.75 : 0,
      })
    );
    const label = makeSvgEl("text", {
      x: pos.textX,
      y: pos.textY,
      "text-anchor": pos.anchor,
      class: "svg-label-text",
    });
    label.textContent = text;
    lg.appendChild(label);
    lg.addEventListener("click", onSelect);
    labelLayer.push(lg);
  });

  nodes.push(...leaderLayer, ...markerLayer, ...labelLayer);

  if (outOfBoundsCount > 0) {
    const oobNote = makeSvgEl("text", { x: 16, y: 328, fill: "#fbbf24", "font-size": 11, "font-family": "monospace" });
    oobNote.textContent = `${outOfBoundsCount} log(s) outside Odisha map bounds (see table below)`;
    nodes.push(oobNote);
  }

  svg.replaceChildren(...nodes);
}

let cachedCorridors = [];

function renderCorridorTable(corridors, queryText = "") {
  const tbody = document.querySelector("#corridorTable tbody");
  if (!tbody) return;
  const q = String(queryText || "").trim().toLowerCase();
  const filtered = q
    ? corridors.filter((c) => {
        const hay = `${c.name ?? ""} ${c.district ?? ""} ${c.road_type ?? ""} ${c.severity ?? ""} ${c.recommended_fix ?? ""}`.toLowerCase();
        return hay.includes(q);
      })
    : corridors;

  if (filtered.length === 0) {
    if (q) {
      renderTableEmptyState(
        tbody,
        6,
        `No corridors match "${queryText.trim()}".`,
        "Clear Filter",
        () => {
          const inp = document.getElementById("corridorSearchInput");
          if (inp) inp.value = "";
          renderCorridorTable(cachedCorridors, "");
        },
      );
    } else {
      renderTableEmptyState(tbody, 6, "No corridor audit records available yet.");
    }
    return;
  }

  const rows = filtered.map((c) => {
    const tr = makeEl("tr");
    const badge = formatProvenanceBadge(c);
    const coordLabel = formatCoordProvenance(c);
    const ohiCls = Number.isFinite(c.peak_ohi) ? (c.peak_ohi >= 2.0 ? "danger" : "warn") : "muted";

    const tdName = makeEl("td");
    tdName.appendChild(makeEl("strong", c.name ?? "Unnamed corridor"));
    tdName.appendChild(document.createTextNode(" "));
    tdName.appendChild(makeEl("span", badge.text, `pill ${badge.cls}`));
    tdName.appendChild(makeEl("br"));
    const metaSpan = makeEl("span", `${c.district ?? "Unknown district"} · ${coordLabel}`);
    metaSpan.style.cssText = "color:var(--muted);font-size:11px;";
    tdName.appendChild(metaSpan);

    const tdRoad = makeEl("td", c.road_type ?? "N/A");

    const tdSpeed = makeEl("td");
    tdSpeed.appendChild(document.createTextNode(`${formatMetric(c.avg_night_speed_kmh, " km/h")} / `));
    tdSpeed.appendChild(makeEl("strong", formatMetric(c.measured_d_vis_m, " m")));

    const tdOhi = makeEl("td");
    tdOhi.appendChild(makeEl("span", formatMetric(c.peak_ohi, "x"), `pill ${ohiCls}`));

    const tdFix = makeEl("td", c.recommended_fix ?? "N/A");

    const tdCost = makeEl("td");
    tdCost.appendChild(makeEl("strong", formatCostInr(c.est_fix_cost_inr)));

    tr.append(tdName, tdRoad, tdSpeed, tdOhi, tdFix, tdCost);
    return tr;
  });
  tbody.replaceChildren(...rows);
}

const corridorSearchInput = document.getElementById("corridorSearchInput");
if (corridorSearchInput) {
  corridorSearchInput.addEventListener(
    "input",
    debounce(() => {
      renderCorridorTable(cachedCorridors, corridorSearchInput.value);
    }, 200),
  );
}

let leafletLoadPromise = null;

function ensureLeafletLoaded() {
  if (typeof window !== "undefined" && window.L) return Promise.resolve(true);
  if (typeof navigator !== "undefined" && !navigator.onLine) return Promise.resolve(false);
  if (typeof document === "undefined" || !document.head || typeof document.createElement !== "function") {
    return Promise.resolve(false);
  }
  if (leafletLoadPromise) return leafletLoadPromise;
  leafletLoadPromise = new Promise((resolve) => {
    let settled = false;
    const done = (ok) => {
      if (settled) return;
      settled = true;
      if (!ok) leafletLoadPromise = null;
      resolve(ok);
    };
    const timer = setTimeout(() => done(Boolean(window.L)), 4500);
    let cssReady = Boolean(document.getElementById("nivisLeafletCss"));
    let jsReady = false;
    const maybeDone = () => {
      if (cssReady && jsReady) {
        clearTimeout(timer);
        done(Boolean(window.L));
      }
    };
    if (!cssReady) {
      const link = document.createElement("link");
      link.id = "nivisLeafletCss";
      link.rel = "stylesheet";
      link.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
      link.onload = () => { cssReady = true; maybeDone(); };
      link.onerror = () => { cssReady = true; maybeDone(); };
      document.head.appendChild(link);
    }
    const script = document.createElement("script");
    script.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
    script.async = true;
    script.onload = () => {
      jsReady = true;
      maybeDone();
    };
    script.onerror = () => {
      clearTimeout(timer);
      done(false);
    };
    document.head.appendChild(script);
  });
  return leafletLoadPromise;
}

async function initOrRefreshMap() {
  const reqId = ++mapRefreshSeq;
  const tbody = document.querySelector("#corridorTable tbody");
  const provPill = document.getElementById("mapProvenancePill");
  const emptyOverlay = document.getElementById("mapEmptyOverlay");
  const emptyTitle = document.getElementById("mapEmptyTitle");
  const emptyDesc = document.getElementById("mapEmptyDesc");
  const infoEl = document.getElementById("offlineSelectedInfo");
  const provNote = document.getElementById("mapProvenanceNote");
  const prioSub = document.getElementById("corridorPrioritySubtitle");

  if (cachedCorridors.length === 0) {
    renderTableSkeleton(tbody, 6, 4);
  }
  const [result] = await Promise.all([
    dedupedGetJson("/api/corridors", { timeoutMs: 8000, maxRetries: 2 }),
    !forceOfflineMap && typeof navigator !== "undefined" && navigator.onLine
      ? ensureLeafletLoaded()
      : Promise.resolve(false),
  ]);
  if (reqId !== mapRefreshSeq) return;
  if (!result.ok || !Array.isArray(result.data?.corridors)) {
    const msg = result.status
      ? `Corridor data unavailable (HTTP ${result.status}).`
      : !result.ok
        ? "Offline: corridor audit API unreachable."
        : "Corridor data unavailable (invalid response).";
    if (cachedCorridors.length === 0 && !hasAuthoritativeCorridors) {
      const restored = loadOfflineGeofenceCorridors({ allowEmbeddedFallback: false });
      if (restored.length > 0) {
        cachedCorridors = restored;
      }
    }
    syncOfflineMapUi({ useOffline: true, apiError: true });
    renderOfflineCorridorSvg(cachedCorridors);
    if (cachedCorridors.length > 0) {
      if (emptyOverlay) emptyOverlay.hidden = true;
      if (provPill) {
        provPill.textContent = `OFFLINE CACHE · ${cachedCorridors.length} CORRIDOR(S)`;
        provPill.className = "pill warn";
      }
      if (infoEl) {
        infoEl.textContent = `${msg} Showing ${cachedCorridors.length} cached corridor(s) · Click a marker to inspect details`;
      }
      if (provNote) {
        provNote.textContent = "Offline cached records · API unavailable";
      }
      if (prioSub) {
        prioSub.textContent = "Showing locally cached corridor records while the API is unavailable.";
      }
      renderCorridorTable(cachedCorridors, corridorSearchInput ? corridorSearchInput.value : "");
    } else {
      if (provPill) {
        provPill.textContent = "API UNAVAILABLE";
        provPill.className = "pill danger";
      }
      renderTableEmptyState(tbody, 6, msg, "Retry", () => initOrRefreshMap());
      if (emptyTitle) emptyTitle.textContent = "Corridor audit API unavailable";
      if (emptyDesc) emptyDesc.textContent = msg;
      if (emptyOverlay) emptyOverlay.hidden = false;
      if (infoEl) infoEl.textContent = `${msg} Cached offline records unavailable.`;
      if (provNote) provNote.textContent = "API unavailable · No cached records";
      if (prioSub) prioSub.textContent = "Could not load corridor evidence from the local API.";
    }
    return;
  }

  const corridors = result.data.corridors;
  hasAuthoritativeCorridors = true;
  cachedCorridors = corridors;
  saveOfflineGeofenceCorridors(corridors);

  const seededCount = corridors.filter((c) => c.record_type === "seeded_illustrative" || c.is_seeded).length;
  const sessionCount = Math.max(0, corridors.length - seededCount);

  if (provPill) {
    if (corridors.length === 0) {
      provPill.textContent = "0 CORRIDORS";
      provPill.className = "pill muted";
    } else if (seededCount > 0) {
      provPill.textContent = sessionCount > 0
        ? `SEEDED DEMO (${seededCount}) + ${sessionCount} LOG(S)`
        : `SEEDED DEMO · ${seededCount} CORRIDORS`;
      provPill.className = "pill warn";
    } else {
      provPill.textContent = `${sessionCount} UNVERIFIED LOG(S)`;
      provPill.className = "pill warn";
    }
  }

  if (corridors.length === 0) {
    if (emptyTitle) emptyTitle.textContent = "No mapped corridor observations";
    if (emptyDesc) emptyDesc.textContent = "India · rural roads and highways. The background is illustrative, not a geographic basemap.";
    if (emptyOverlay) emptyOverlay.hidden = false;
    if (infoEl) infoEl.textContent = "0 session notes · No verified coordinates · Export includes unlocated notes only";
    if (provNote) provNote.textContent = "No corridor records loaded";
    if (prioSub) prioSub.textContent = "Priorities require verified corridor evidence; no locations have been ranked.";
  } else {
    if (emptyOverlay) emptyOverlay.hidden = true;
    if (infoEl) {
      infoEl.textContent = `${seededCount} seeded illustrative · ${sessionCount} session log(s) · Click a marker to inspect details`;
    }
    if (provNote) {
      provNote.textContent = seededCount > 0
        ? "Seeded illustrative data · Not field-measured"
        : "Unverified session logs · Not field-measured";
    }
    if (prioSub) {
      prioSub.textContent = "Seeded illustrative corridors demonstrate CoERS Sanjaya GeoJSON aggregation. Live session logs are tagged separately as unverified.";
    }
  }

  const useOffline = forceOfflineMap || !navigator.onLine || !window.L;

  renderOfflineCorridorSvg(corridors);
  syncOfflineMapUi({ useOffline });

  if (!useOffline) {
    sanjayaTileErrs = 0;
    if (!sanjayaMap && window.L) {
      sanjayaMap = L.map("sanjayaMap").setView([20.08, 85.55], 8);
      const tiles = L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        {
          attribution: "Tiles &copy; Esri | NIVIS Sanjaya Layer",
          maxZoom: 16,
        },
      ).addTo(sanjayaMap);
      L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
        {
          maxZoom: 16,
          opacity: 0.85,
        },
      ).addTo(sanjayaMap);
      tiles.on("tileload", () => {
        sanjayaTileErrs = 0;
      });
      tiles.on("tileerror", () => {
        if (effectiveOfflineMap) return;
        sanjayaTileErrs++;
        if (sanjayaTileErrs >= 3) {
          syncOfflineMapUi({ useOffline: true, tileFailed: true });
        }
      });
    }
    if (provNote) {
      provNote.textContent = "Esri Dark Gray basemap (no API key required) · Offline SVG fallback available";
    }
    if (sanjayaMap) {
      sanjayaMarkers.forEach((m) => sanjayaMap.removeLayer(m));
      sanjayaMarkers = [];
      const markerBounds = [];
      corridors.forEach((c) => {
        if (!Number.isFinite(c.lat) || !Number.isFinite(c.lon)) return;
        const col = c.severity === "CRITICAL" ? "#ef4444" : c.severity === "HIGH" ? "#f59e0b" : "#38bdf8";
        const marker = L.circleMarker([c.lat, c.lon], {
          radius: 9, fillColor: col, color: "#fff", weight: 2, fillOpacity: 0.92,
        })
          .addTo(sanjayaMap)
          .bindPopup(buildPopupNode(c));
        sanjayaMarkers.push(marker);
        markerBounds.push([c.lat, c.lon]);
      });
      setTimeout(() => {
        if (!effectiveOfflineMap && sanjayaMap) {
          sanjayaMap.invalidateSize();
          if (markerBounds.length >= 2 && typeof sanjayaMap.fitBounds === "function") {
            sanjayaMap.fitBounds(markerBounds, { padding: [26, 26], maxZoom: 10 });
          }
        }
      }, 160);
    }
  }

  renderCorridorTable(corridors, corridorSearchInput ? corridorSearchInput.value : "");
  loadDdhiOptimizer();
}

let ddhiLoadSeq = 0;

async function loadDdhiOptimizer(overrideBudget = null) {
  const tbody = document.querySelector("#ddhiTable tbody");
  const pill = document.getElementById("ddhiSummaryPill");
  const input = document.getElementById("ddhiBudgetInput");
  if (!tbody || !pill) return;

  const rawBudget = overrideBudget !== null ? overrideBudget : Number(input ? input.value : 500000);
  const budgetInr = Number.isFinite(rawBudget) ? Math.max(50000, Math.min(50000000, Math.round(rawBudget))) : 500000;
  if (input) input.value = String(budgetInr);

  const reqId = ++ddhiLoadSeq;
  renderTableSkeleton(tbody, 6, 3);
  pill.textContent = "Optimizing...";

  const res = await dedupedGetJson(`/api/ddhi/optimize?budget_inr=${budgetInr}`, { timeoutMs: 8000, maxRetries: 2 });
  if (reqId !== ddhiLoadSeq) return;
  if (!res.ok || !res.data || !Array.isArray(res.data.selected_corridors)) {
    pill.textContent = res.status ? `Optimizer unavailable (HTTP ${res.status})` : "Optimizer offline";
    renderTableEmptyState(
      tbody,
      6,
      res.status ? `DDHI optimizer unavailable (HTTP ${res.status}).` : "Offline: DDHI budget optimizer requires local API.",
      "Retry",
      () => loadDdhiOptimizer(budgetInr),
    );
    return;
  }

  const d = res.data;
  const allocL = (d.allocated_inr / 100000).toFixed(2);
  const budL = (d.budget_inr / 100000).toFixed(2);
  pill.textContent = `${d.summary.selected_count}/${d.summary.total_candidates} funded · INR ${allocL}L / ${budL}L · avg -${d.summary.avg_fatal_risk_drop_pct}% fatal risk`;

  const disc = document.getElementById("ddhiDisclaimer");
  if (disc && d.methodology_disclaimer) disc.textContent = d.methodology_disclaimer;

  const combined = [
    ...d.selected_corridors.map((c) => ({ ...c, _funded: true })),
    ...(Array.isArray(d.deferred_corridors) ? d.deferred_corridors.map((c) => ({ ...c, _funded: false })) : []),
  ];

  if (combined.length === 0) {
    renderTableEmptyState(tbody, 6, "No corridors available for budget optimization.");
    return;
  }

  const rows = combined.map((c) => {
    const tr = makeEl("tr");
    const tdStatus = makeEl("td");
    tdStatus.appendChild(makeEl("span", c._funded ? "FUND NOW" : "DEFERRED", c._funded ? "pill safe" : "pill muted"));
    if (c.proactive_near_miss) {
      tdStatus.appendChild(makeEl("br"));
      tdStatus.appendChild(makeEl("span", "NEAR-MISS", "pill danger"));
    }

    const tdName = makeEl("td");
    tdName.appendChild(makeEl("strong", c.name));
    tdName.appendChild(makeEl("br"));
    const sub = makeEl("span", `${c.district} · ${c.recommended_fix}`);
    sub.style.cssText = "color:var(--ink-muted);font-size:11px;";
    tdName.appendChild(sub);

    const tdSpd = makeEl("td", `${c.v_driven_kmh !== null ? c.v_driven_kmh : "--"} -> ${c.v_safe_target_kmh} km/h`);

    const tdRisk = makeEl("td");
    tdRisk.appendChild(makeEl("strong", `-${c.indicative_fatal_risk_drop_pct}% fatal`));
    tdRisk.appendChild(document.createTextNode(` (-${c.kinetic_energy_drop_pct}% KE)`));

    const tdVru = makeEl(
      "td",
      c.vru_fatality_before_pct !== null && c.vru_fatality_after_pct !== null
        ? `${c.vru_fatality_before_pct}% -> ${c.vru_fatality_after_pct}%`
        : "N/A",
    );

    const tdCost = makeEl("td");
    tdCost.appendChild(makeEl("strong", formatCostInr(c.est_fix_cost_inr)));

    tr.append(tdStatus, tdName, tdSpd, tdRisk, tdVru, tdCost);
    return tr;
  });
  tbody.replaceChildren(...rows);
}

const btnOptimizeDdhi = document.getElementById("btnOptimizeDdhi");
if (btnOptimizeDdhi) {
  btnOptimizeDdhi.addEventListener("click", () => loadDdhiOptimizer());
}
document.querySelectorAll(".ddhi-preset").forEach((btn) => {
  btn.addEventListener("click", () => {
    const bVal = Number(btn.dataset.budget);
    if (Number.isFinite(bVal)) loadDdhiOptimizer(bVal);
  });
});

let benchLoadSeq = 0;

// TAB 3: Parallel Controlled Synthetic & Real Indian Road Benchmark Loader
async function loadBenchmarks() {
  const reqId = ++benchLoadSeq;
  const synthTbody = document.querySelector("#benchTable tbody");
  const realTbody = document.querySelector("#realBenchTable tbody");
  const realPill = document.getElementById("realBenchPill");
  renderTableSkeleton(synthTbody, 7, 4);
  if (realTbody) renderTableSkeleton(realTbody, 6, 4);

  // Fire both requests in parallel and render each section independently as soon as it resolves
  const synthTask = dedupedGetJson("/api/benchmark", { timeoutMs: 8000, maxRetries: 2 }).then((synthRes) => {
    if (reqId !== benchLoadSeq) return;
    if (!synthRes.ok) {
      document.getElementById("benchCpuPill").textContent = synthRes.status
        ? `Benchmark unavailable (HTTP ${synthRes.status})`
        : "Benchmark unavailable (offline)";
      renderTableEmptyState(
        synthTbody,
        7,
        synthRes.status
          ? `Synthetic benchmark unavailable (HTTP ${synthRes.status}).`
          : "Offline: run `python scripts/benchmark_failures.py` locally to inspect CLI output.",
        "Retry",
        () => loadBenchmarks(),
      );
      return;
    }
    const data = synthRes.data;
    if (
      !data ||
      !data.summary ||
      typeof data.summary !== "object" ||
      !Array.isArray(data.scenarios) ||
      !Array.isArray(data.summary.honest_limitations)
    ) {
      document.getElementById("benchCpuPill").textContent = "Benchmark unavailable (invalid data)";
      renderTableEmptyState(synthTbody, 7, "Benchmark response could not be validated.", "Retry", () => loadBenchmarks());
      return;
    }
    document.getElementById("benchCpuPill").textContent =
      `Python CPU: median ${data.summary.median_cpu_ms_per_frame} ms (p95 ${data.summary.p95_cpu_ms_per_frame} ms)`;
    document.getElementById("benchCpuPill").className = "pill muted";

    const medianOf = (arr) => {
      const nums = arr.filter((v) => Number.isFinite(v)).sort((a, b) => a - b);
      if (nums.length === 0) return null;
      const mid = Math.floor(nums.length / 2);
      return nums.length % 2 ? nums[mid] : (nums[mid - 1] + nums[mid]) / 2;
    };
    const t1VisMed = medianOf(data.scenarios.map((r) => r.tier1_first_detect_m));
    const t2VisMed = medianOf(data.scenarios.map((r) => r.tier2_nir_first_detect_m));
    const t1RecMed = medianOf(data.scenarios.map((r) => r.tier1_recall_pct));
    const t2RecMed = medianOf(data.scenarios.map((r) => r.tier2_recall_pct));
    const setElText = (id, txt) => {
      const el = document.getElementById(id);
      if (el) el.textContent = txt;
    };
    setElText("sumT1Vis", t1VisMed !== null ? `${t1VisMed.toFixed(1)} m median` : "No data");
    setElText("sumT2Vis", t2VisMed !== null ? `${t2VisMed.toFixed(1)} m est.` : "No data");
    setElText("sumT1Rec", t1RecMed !== null ? `${t1RecMed.toFixed(1)}%` : "No data");
    setElText("sumT2Rec", t2RecMed !== null ? `${t2RecMed.toFixed(1)}%` : "No data");
    setElText("sumT1Cpu", `${data.summary.median_cpu_ms_per_frame} / ${data.summary.p95_cpu_ms_per_frame} ms`);
    const cmpSub = document.getElementById("benchComparisonSub");
    if (cmpSub) {
      cmpSub.textContent = `Synthetic Python medians across ${data.scenarios.length} scenarios. Tier-2 is unvalidated roadmap.`;
    }

    const rows = data.scenarios.map((r) => {
      const tr = makeEl("tr");

      const tdLabel = makeEl("td");
      tdLabel.appendChild(makeEl("strong", r.label));

      const tdBase = makeEl("td", `${r.baseline_first_detect_m} m`);

      const tdT1 = makeEl("td");
      tdT1.appendChild(makeEl("strong", `${r.tier1_first_detect_m} m`));
      tdT1.appendChild(document.createTextNode(" "));
      const t1Gain = makeEl("span", `(${r.tier1_gain_m >= 0 ? "+" : ""}${r.tier1_gain_m}m)`);
      t1Gain.style.cssText = "color:var(--warn-text);font-size:11px;";
      tdT1.appendChild(t1Gain);

      const tdT2 = makeEl("td");
      const t2Val = makeEl("strong", `${r.tier2_nir_first_detect_m} m`);
      t2Val.style.color = "var(--safe-text)";
      tdT2.appendChild(t2Val);
      tdT2.appendChild(document.createTextNode(" "));
      const t2Gain = makeEl("span", `(${r.tier2_gain_m >= 0 ? "+" : ""}${r.tier2_gain_m}m)`);
      t2Gain.style.cssText = "color:var(--safe-text);font-size:11px;";
      tdT2.appendChild(t2Gain);

      const tdRecall = makeEl("td", `${r.baseline_recall_pct}% / ${r.tier1_recall_pct}% / ${r.tier2_recall_pct}%`);
      const tdFp = makeEl("td", `${r.baseline_fp_frames} / ${r.tier1_fp_frames} / ${r.tier2_fp_frames}`);

      const tdOhi = makeEl("td");
      tdOhi.appendChild(document.createTextNode("OHI "));
      tdOhi.appendChild(makeEl("strong", `${r.tier1_median_ohi}x`));
      tdOhi.appendChild(document.createTextNode(" -> "));
      tdOhi.appendChild(makeEl("strong", `${r.tier1_safe_speed_kmh}`));
      tdOhi.appendChild(document.createTextNode(` (HUD ${r.tier1_hud_advisory_kmh} km/h)${r.tier1_clamped_by_posted ? " [CLAMPED]" : ""}`));

      tr.append(tdLabel, tdBase, tdT1, tdT2, tdRecall, tdFp, tdOhi);
      return tr;
    });
    synthTbody.replaceChildren(...rows);

    if (data.failsafe_checks) {
      const fc = data.failsafe_checks;
      const checks = [
        fc.occluded_lens_unassessable,
        fc.severe_blur_unassessable,
        fc.stale_gps_unassessable,
        fc.poor_gps_accuracy_unassessable,
        fc.hysteresis_pass,
      ];
      const passedCount = checks.filter(Boolean).length;
      const summaryEl = document.getElementById("failsafeSummaryText");
      if (summaryEl) {
        summaryEl.textContent = `${passedCount}/${checks.length} fixture checks passed · glare decay ${fc.glare_fast_attack_val} -> ${fc.glare_slow_decay_after_1s}`;
      }
      document.getElementById("failsafeDetails").textContent =
        `Occluded Lens -> UNASSESSABLE: ${fc.occluded_lens_unassessable} | ` +
        `Severe Blur -> UNASSESSABLE: ${fc.severe_blur_unassessable} | ` +
        `Stale GPS (>3s) -> UNASSESSABLE: ${fc.stale_gps_unassessable} | ` +
        `Poor GPS (>25m) -> UNASSESSABLE: ${fc.poor_gps_accuracy_unassessable} | ` +
        `Glare Attack/1s-Decay: ${fc.glare_fast_attack_val} -> ${fc.glare_slow_decay_after_1s} | ` +
        `OHI Hysteresis & 8s Cooldown: ${fc.hysteresis_pass}`;
    }

    const limitsList = document.getElementById("honestLimitsList");
    if (limitsList) {
      const inferLimitTitle = (text, idx) => {
        const t = String(text);
        const colon = t.split(":")[0].trim();
        if (colon.length > 0 && colon.length <= 58) return colon;
        const lower = t.toLowerCase();
        if (lower.includes("dashcam") || lower.includes("real highway")) return "Real highway & dashcam challenges";
        if (lower.includes("matte-black") || lower.includes("photon wall")) return "Tier-1 matte-black photon wall";
        if (lower.includes("850 nm") || lower.includes("tier-2")) return "Tier-2 850 nm NIR scope & limits";
        if (lower.includes("unassessable")) return "UNASSESSABLE fail-safe suppression";
        return `Limitation ${idx + 1}`;
      };
      limitsList.replaceChildren(
        ...data.summary.honest_limitations.map((x, idx) => {
          const d = makeEl("details", null, "disclosure-item");
          const sum = makeEl("summary", null, "disclosure-summary");
          sum.appendChild(makeEl("span", inferLimitTitle(x, idx)));
          const chev = makeSvgEl("svg", {
            class: "disclosure-chevron",
            width: 15,
            height: 15,
            viewBox: "0 0 24 24",
            fill: "none",
            stroke: "currentColor",
            "stroke-width": 1.8,
            "stroke-linecap": "round",
            "stroke-linejoin": "round",
            "aria-hidden": "true",
          });
          chev.appendChild(makeSvgEl("path", { d: "M6 9l6 6 6-6" }));
          sum.appendChild(chev);
          const body = makeEl("div", null, "disclosure-body");
          body.appendChild(makeEl("p", String(x)));
          d.appendChild(sum);
          d.appendChild(body);
          return d;
        })
      );
    }
  });

  const realTask = (realPill && realTbody)
    ? dedupedGetJson("/api/benchmark/real", { timeoutMs: 8000, maxRetries: 2 }).then((realRes) => {
        if (reqId !== benchLoadSeq) return;
        if (!realRes.ok) {
          realPill.textContent = realRes.status ? `IDD-AW unavailable (HTTP ${realRes.status})` : "IDD-AW offline";
          renderTableEmptyState(
            realTbody,
            6,
            realRes.status
              ? `Real IDD-AW benchmark unavailable (HTTP ${realRes.status}).`
              : "Offline: real IDD-AW metrics live in results/real_indian_benchmark.json.",
            "Retry",
            () => loadBenchmarks(),
          );
        } else {
          const rData = realRes.data;
          const ov = rData && rData.overall_summary;
          const byCond = rData && rData.by_condition;
          if (ov && byCond && typeof byCond === "object") {
            realPill.textContent = `${ov.total_frames_evaluated} frames | median ${ov.latency_median_ms} ms`;
            const rf = document.getElementById("sumRealFrames");
            if (rf) rf.textContent = `${ov.total_frames_evaluated} frames · ${ov.latency_median_ms} ms`;
            const order = ["night", "dusk", "rain", "daytime"];
            const rRows = order.filter((k) => byCond[k]).map((k) => {
              const c = byCond[k];
              const tr = makeEl("tr");
              tr.append(
                makeEl("td", k.charAt(0).toUpperCase() + k.slice(1)),
                makeEl("td", String(c.frames_evaluated)),
                makeEl("td", `${c.latency_median_ms} / ${c.latency_p95_ms} ms`),
                makeEl("td", `${c.glare_activation_rate_pct}%`),
                makeEl("td", `${c.d_vis_median_m} m / ${c.ohi_median}x`),
                makeEl("td", `${c.hud_advisory_median_kmh} km/h (${c.assumed_speed_kmh} / ${c.assumed_posted_limit_kmh} km/h)`),
              );
              return tr;
            });
            realTbody.replaceChildren(...rRows);
          } else {
            renderTableEmptyState(realTbody, 6, "Real IDD-AW benchmark data invalid.", "Retry", () => loadBenchmarks());
          }
        }
      })
    : Promise.resolve();

  await Promise.all([synthTask, realTask]);
}

// Phase 3B: Scenario quick-launch rows + Refresh benchmark checks button
document.querySelectorAll(".scenario-row[data-scenario]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const val = btn.dataset.scenario;
    const sel = document.getElementById("scenarioSelect");
    if (sel && val) {
      sel.value = val;
      sel.dispatchEvent(new Event("change"));
    }
    const simBtn = document.getElementById("btnSim");
    if (simBtn && inputMode !== "sim") simBtn.click();
    document.querySelectorAll(".scenario-row").forEach((b) => b.classList.toggle("is-active", b === btn));
    const liveTabBtn = document.getElementById("tabBtnLive");
    if (liveTabBtn && typeof activateTab === "function") activateTab(liveTabBtn);
  });
});

const btnRunChecks = document.getElementById("btnRunChecks");
if (btnRunChecks) {
  btnRunChecks.addEventListener("click", () => {
    const fsStatus = document.getElementById("failsafeSummaryText");
    if (fsStatus) fsStatus.textContent = "Refreshing benchmark checks...";
    loadBenchmarks();
  });
}
