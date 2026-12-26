/**
 * NIVIS - On-Device Real-Time Pixel Physics & IRC Speed Engine (480x270)
 * Strict algorithm parity with engine/vision_physics.py and engine/speed_physics.py:
 *   1. IRC:73 / SP:84 Braking Physics + V_advisory = min(V_vis, V_curve, V_posted)
 *      (exact 1-decimal floats internally; conservative floor to nearest 5 km/h on HUD/audio)
 *   2. Fail-Safe UNASSESSABLE gate (occluded lens, severe blur/defocus, stale/inaccurate GPS)
 *   3. Asymmetric Human Glare Recovery (fast attack alpha=0.65, slow decay tau=2.5s)
 *   4. OHI Hysteresis (enter >1.15 sustained 1.0s; clear <0.95) & 8s audio cooldown
 *   5. Vectorized O(W*H) 1D Horizontal Moving-Average Local-Beam Normalization (~71 px at 480w)
 *   6. Configurable Horizon Y-Offset (35% to 65%) for real phone/dashcam alignment
 */

const GRAVITY = 9.81;

const VEHICLE_PROFILES = {
  car: { label: "Car / Cab", tr: 2.0, brakeEff: 1.0, lowBeamM: 58.0 },
  heavy_truck_bus: { label: "Heavy Truck / Bus", tr: 2.4, brakeEff: 0.76, lowBeamM: 65.0 },
  two_wheeler: { label: "Two-Wheeler", tr: 1.8, brakeEff: 0.85, lowBeamM: 42.0 },
};

const WEATHER_FRICTION = {
  dry: 0.36,
  light_rain: 0.27,
  heavy_rain: 0.22,
  dense_fog: 0.28,
};

const WEATHER_VIS_ATTEN = {
  dry: 1.0,
  light_rain: 0.80,
  heavy_rain: 0.52,
  dense_fog: 0.38,
};

export function floorTo5Kmh(v) {
  return Math.max(0, Math.floor(v / 5.0) * 5);
}

export function sanitizeRoughnessIndex(r) {
  if (typeof r !== "number" || !Number.isFinite(r)) return 0.0;
  return Math.max(0.0, Math.min(1.0, r));
}

export function computeEffectiveMu(vehicleClass = "car", weather = "dry", roadRoughnessIndex = 0.0) {
  const r = sanitizeRoughnessIndex(roadRoughnessIndex);
  const prof = VEHICLE_PROFILES[vehicleClass] || VEHICLE_PROFILES.car;
  const muBase = WEATHER_FRICTION[weather] || 0.36;
  const roughFactor = Math.max(0.72, 1.0 - 0.28 * r);
  const muEff = +Math.max(0.12, muBase * prof.brakeEff * roughFactor).toFixed(3);
  const iriProxy = +(1.5 + 7.5 * r).toFixed(1);
  const pavementCondition = r >= 0.55 ? "SEVERE_ROUGH" : r >= 0.25 ? "PATCHED_RURAL" : "SMOOTH";
  return { muEff, iriProxy, pavementCondition, roughnessIndex: +r.toFixed(3) };
}

export function classifyCompoundNearMiss(ohi, harshBrakeG, roadRoughnessIndex = 0.0) {
  if (typeof ohi !== "number" || !Number.isFinite(ohi)) return null;
  if (typeof harshBrakeG !== "number" || !Number.isFinite(harshBrakeG)) return null;
  if (ohi > 1.15 && harshBrakeG >= 0.40) {
    const r = sanitizeRoughnessIndex(roadRoughnessIndex);
    return r >= 0.45 ? "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE" : "NEAR_MISS_GLARE_HARSH_BRAKE";
  }
  return null;
}

export function computeCircadianReactionDelta({
  circadianFatigueMode = false,
  localHour = null,
  sessionDriveMinutes = 0.0,
} = {}) {
  if (!circadianFatigueMode) {
    return { circadianDeltaS: 0.0, circadianStatus: "NOMINAL" };
  }
  let hourDelta = 0.0;
  let status = "NOMINAL";
  if (Number.isInteger(localHour) && localHour >= 0 && localHour <= 23) {
    if (localHour >= 1 && localHour <= 4) {
      hourDelta = 0.50;
      status = "CIRCADIAN_TROUGH_01_05";
    } else if (localHour === 0 || localHour === 5) {
      hourDelta = 0.25;
      status = "CIRCADIAN_TROUGH_01_05";
    } else if (localHour === 22 || localHour === 23) {
      hourDelta = 0.15;
      status = "LATE_NIGHT";
    }
  }
  const mins = typeof sessionDriveMinutes === "number" && Number.isFinite(sessionDriveMinutes) ? Math.max(0.0, sessionDriveMinutes) : 0.0;
  const sessionDelta = mins > 120.0 ? Math.min(0.30, Math.max(0.0, (mins - 120.0) / 400.0)) : 0.0;
  if (sessionDelta > 0.0 && status === "NOMINAL") status = "LATE_NIGHT";
  return {
    circadianDeltaS: +Math.min(0.80, hourDelta + sessionDelta).toFixed(2),
    circadianStatus: status,
  };
}

// Built-in Airplane-Mode offline fallback Odisha corridors (synced with engine/sanjaya_audit.py)
export const OFFLINE_SANJAYA_BLACKSPOTS = [
  { id: "OD-NH16-KHD-01", name: "NH-16 Khurda-Jatni Undivided Transition", district: "Khurda, Odisha", lat: 20.1825, lon: 85.6168, peak_ohi: 2.48, measured_d_vis_m: 34.0, is_seeded: true },
  { id: "OD-NH16-BLG-02", name: "NH-16 Tangi-Balugaon Rural Market Stretch", district: "Khurda, Odisha", lat: 19.7542, lon: 85.2064, peak_ohi: 2.31, measured_d_vis_m: 39.0, is_seeded: true },
  { id: "OD-NH16-RMB-03", name: "NH-16 Barkul-Rambha Curve Corridor", district: "Ganjam, Odisha", lat: 19.5174, lon: 85.0956, peak_ohi: 2.18, measured_d_vis_m: 31.0, is_seeded: true },
  { id: "OD-SH13-PRK-04", name: "SH-13 Puri-Konark Unlit Rural Coastal Road", district: "Puri, Odisha", lat: 19.8620, lon: 85.9815, peak_ohi: 1.89, measured_d_vis_m: 36.0, is_seeded: true },
  { id: "OD-MDR-ATG-05", name: "Cuttack-Athagarh Rural 2-Lane Undivided Road", district: "Cuttack, Odisha", lat: 20.5284, lon: 85.6231, peak_ohi: 1.96, measured_d_vis_m: 28.0, is_seeded: true },
  { id: "OD-NH16-MNG-06", name: "NH-16 Manguli-Chhatia Freight Corridor", district: "Cuttack, Odisha", lat: 20.5812, lon: 85.9862, peak_ohi: 1.62, measured_d_vis_m: 44.0, is_seeded: true },
];

export function haversineDistanceM(lat1, lon1, lat2, lon2) {
  const R = 6371000.0;
  const toRad = (deg) => (deg * Math.PI) / 180.0;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

export function findNearestBlackspotAlert({ lat, lon, corridors = OFFLINE_SANJAYA_BLACKSPOTS, radiusM = 500.0, maxSpeedKmh = 80 }) {
  if (!Number.isFinite(lat) || !Number.isFinite(lon) || !Array.isArray(corridors)) {
    return { active: false, distanceM: null, corridorId: null, corridorName: null, message: null };
  }
  const rad = Math.max(50.0, Math.min(5000.0, Number.isFinite(radiusM) ? radiusM : 500.0));
  let best = null;
  let bestDist = Infinity;
  for (const pt of corridors) {
    if (!pt || !Number.isFinite(pt.lat) || !Number.isFinite(pt.lon)) continue;
    if (pt.geofence_qualified === false) continue;
    const isHighRisk = Boolean(
      pt.proactive_near_miss ||
      pt.consensus_status === "Confirmed Blackspot" ||
      (Number.isFinite(pt.peak_ohi) && pt.peak_ohi >= 1.5)
    );
    if (!isHighRisk) continue;
    const d = haversineDistanceM(lat, lon, pt.lat, pt.lon);
    if (d <= rad && d < bestDist) {
      bestDist = d;
      const dVis = Number.isFinite(pt.measured_d_vis_m) && pt.measured_d_vis_m > 0 ? pt.measured_d_vis_m : 35.0;
      const mu = 0.36;
      const a = GRAVITY * mu;
      const tr = 2.0;
      const vSafe = Math.min(maxSpeedKmh, 80, a * (-tr + Math.sqrt(tr * tr + (2 * dVis) / a)) * 3.6);
      const hudV = floorTo5Kmh(vSafe);
      best = {
        active: true,
        distanceM: +d.toFixed(1),
        radiusM: rad,
        corridorId: pt.id || "UNKNOWN",
        corridorName: pt.name || "Dark Glare Zone",
        district: pt.district || "Odisha",
        peakOhi: Number.isFinite(pt.peak_ohi) ? +pt.peak_ohi.toFixed(2) : null,
        advisorySpeedKmh: hudV,
        proactiveNearMiss: Boolean(pt.proactive_near_miss),
        isSeeded: Boolean(pt.is_seeded),
        message: `PRE-GLARE SHIELD (${Math.round(d)} m ahead): ${pt.name || "Dark Zone"} - ease to ${hudV} km/h.`,
      };
    }
  }
  return best || { active: false, distanceM: null, corridorId: null, corridorName: null, message: null };
}

export class ImuRoughnessAndBrakeTracker {
  /**
   * Zero-dependency smartphone accelerometer tracker (World Bank IRI / Sayers proxy):
   * - High-pass gravity filter (alpha=0.90) extracts dynamic vertical Z vibration -> rolling 2s RMS -> roughness index [0..1]
   * - Longitudinal braking impulse (>= 4.0 m/s^2, ~0.41g) holds harshBrakeG for 5 seconds for compound near-miss tagging
   */
  constructor() {
    this.gravZ = 9.81;
    this.gravLong = 0.0;
    this.initialized = false;
    this.zSamples = []; // [{ tMs, az2 }]
    this.roughnessIndex = 0.0;
    this.peakBrakeG = 0.0;
    this.peakBrakeAtMs = -99999;
    this.sampleCount = 0;
  }

  reset() {
    this.gravZ = 9.81;
    this.gravLong = 0.0;
    this.initialized = false;
    this.zSamples.length = 0;
    this.roughnessIndex = 0.0;
    this.peakBrakeG = 0.0;
    this.peakBrakeAtMs = -99999;
    this.sampleCount = 0;
  }

  ingestMotion({ az, ax = 0, ay = 0, hasLinear = false, speedKmh = 60, nowMs = Date.now() }) {
    if (!Number.isFinite(az)) return this.getState(nowMs);
    let dynZ = az;
    let dynLong = Math.hypot(Number.isFinite(ax) ? ax : 0, Number.isFinite(ay) ? ay : 0);
    if (!hasLinear) {
      if (!this.initialized) {
        this.gravZ = az;
        this.gravLong = dynLong;
        this.initialized = true;
      } else {
        this.gravZ = 0.90 * this.gravZ + 0.10 * az;
        this.gravLong = 0.90 * this.gravLong + 0.10 * dynLong;
      }
      dynZ = az - this.gravZ;
      dynLong = Math.abs(dynLong - this.gravLong);
    }

    this.sampleCount++;
    this.zSamples.push({ tMs: nowMs, az2: dynZ * dynZ });
    const cutoff = nowMs - 2000;
    while (this.zSamples.length > 0 && (this.zSamples[0].tMs < cutoff || this.zSamples.length > 160)) {
      this.zSamples.shift();
    }

    if (speedKmh < 10.0) {
      this.roughnessIndex = 0.0;
    } else if (this.zSamples.length >= 4) {
      let sumSq = 0;
      for (let i = 0; i < this.zSamples.length; i++) sumSq += this.zSamples[i].az2;
      const rmsZ = Math.sqrt(sumSq / this.zSamples.length);
      const speedNorm = Math.max(0.5, Math.sqrt(speedKmh / 50.0));
      const rawR = Math.max(0.0, Math.min(1.0, rmsZ / (2.8 * speedNorm)));
      this.roughnessIndex = +(0.35 * rawR + 0.65 * this.roughnessIndex).toFixed(3);
    }

    // Emergency braking threshold: >= 4.0 m/s^2 (~0.41g)
    const brakeG = dynLong / GRAVITY;
    if (speedKmh >= 15.0 && brakeG >= 0.40) {
      if (nowMs - this.peakBrakeAtMs > 5000 || brakeG > this.peakBrakeG) {
        this.peakBrakeG = +Math.min(2.5, brakeG).toFixed(2);
      }
      this.peakBrakeAtMs = nowMs;
    }
    return this.getState(nowMs);
  }

  triggerSimulatedBrake(brakeG = 0.48, nowMs = Date.now()) {
    this.peakBrakeG = +Math.max(0.40, Math.min(2.0, brakeG)).toFixed(2);
    this.peakBrakeAtMs = nowMs;
    return this.getState(nowMs);
  }

  getState(nowMs = Date.now()) {
    const harshBrakeActive = nowMs - this.peakBrakeAtMs <= 5000 && this.peakBrakeG >= 0.40;
    return {
      roughnessIndex: this.roughnessIndex,
      harshBrakeActive,
      harshBrakeG: harshBrakeActive ? this.peakBrakeG : 0.0,
      sampleCount: this.sampleCount,
    };
  }
}

export function evaluateSpeedPhysics({
  speedKmh,
  glareIndex,
  roadContrast,
  vehicleClass = "car",
  weather = "dry",
  sensorTier = "tier1_phone_rgb",
  lightingRegime = "night_glare",
  oncomingLamp = "white_led",
  curveRadiusM = null,
  postedSpeedLimitKmh = null,
  cameraUnassessableReason = null,
  liveGpsMode = false,
  gpsAgeS = null,
  gpsAccuracyM = null,
  roadRoughnessIndex = 0.0,
  circadianFatigueMode = false,
  localHour = null,
  sessionDriveMinutes = 0.0,
}) {
  const { muEff, iriProxy, pavementCondition, roughnessIndex } = computeEffectiveMu(
    vehicleClass,
    weather,
    roadRoughnessIndex,
  );
  const { circadianDeltaS, circadianStatus } = computeCircadianReactionDelta({
    circadianFatigueMode,
    localHour,
    sessionDriveMinutes,
  });
  const prof = VEHICLE_PROFILES[vehicleClass] || VEHICLE_PROFILES.car;
  const effTr = +(prof.tr + circadianDeltaS).toFixed(2);
  // 1. Fail-Safe UNASSESSABLE Gate
  let unassessableReason = cameraUnassessableReason || null;
  if (!unassessableReason && liveGpsMode) {
    if (!Number.isFinite(speedKmh) || speedKmh < 0) {
      unassessableReason = "GPS speed signal missing";
    } else if (!Number.isFinite(gpsAgeS) || gpsAgeS < 0 || !Number.isFinite(gpsAccuracyM) || gpsAccuracyM < 0) {
      unassessableReason = "GPS timing or accuracy unavailable";
    } else if (gpsAgeS > 3.0) {
      unassessableReason = `GPS speed stale (${gpsAgeS.toFixed(1)}s > 3.0s)`;
    } else if (gpsAccuracyM !== null && gpsAccuracyM > 25.0) {
      unassessableReason = `GPS accuracy poor (${gpsAccuracyM.toFixed(0)}m > 25m)`;
    }
  }

  if (unassessableReason) {
    return {
      dVis: null,
      dStop: null,
      ohi: null,
      vVisKmh: null,
      vCurveKmh: null,
      postedLimitKmh: postedSpeedLimitKmh,
      vSafeKmh: null,
      hudAdvisoryKmh: null,
      clampedByPosted: false,
      blindGapM: null,
      veilingLv: 0,
      visionStatus: "UNASSESSABLE",
      riskLevel: "UNASSESSABLE",
      unassessableReason,
      roadRoughnessIndex: roughnessIndex,
      effectiveMu: muEff,
      iriProxyMPerKm: iriProxy,
      pavementCondition,
      reactionTimeS: effTr,
      circadianDeltaS,
      circadianStatus,
      advisory: `UNASSESSABLE: ${unassessableReason}. Obey posted limits and drive cautiously.`,
    };
  }

  const wAtten = WEATHER_VIS_ATTEN[weather] || 1.0;
  const g = Math.max(0, Math.min(1, glareIndex));

  let dVis, effGlare;
  const dVisVisible = prof.lowBeamM * wAtten * (1.0 - 0.64 * g);
  if (lightingRegime === "daytime") {
    dVis = 140.0 * wAtten;
    effGlare = 0.02;
  } else if (sensorTier === "tier2_nir_850nm") {
    // Low-cost external IP65 12W 850nm pod realistic envelope: 35 to 55 m
    // Combined with existing legal low beams: D_vis = max(visible, NIR pod)
    const nirReach = 55.0;
    effGlare = oncomingLamp === "white_led" ? g * 0.06 : oncomingLamp === "halogen" ? g * 0.48 : g * 0.05;
    const nirWeather = Math.min(1.0, wAtten * 1.06);
    const dVisNir = nirReach * nirWeather * (1.0 - 0.56 * effGlare);
    dVis = Math.max(dVisVisible, dVisNir);
  } else {
    effGlare = g;
    dVis = dVisVisible;
  }
  dVis = Math.max(14.0, Math.min(140.0, dVis));

  const vMs = Math.max(0, speedKmh) / 3.6;
  const dStop = vMs * effTr + (vMs * vMs) / (2.0 * GRAVITY * muEff);
  const a = GRAVITY * muEff;
  const vVisMs = a * (-effTr + Math.sqrt(effTr * effTr + (2.0 * dVis) / a));
  const vVisKmh = Math.floor(Math.min(100, vVisMs * 3.6) * 10) / 10;

  let vCurveKmh = null;
  if (Number.isFinite(curveRadiusM) && curveRadiusM > 0) {
    const fLat = (weather === "dry" ? 0.15 : 0.11) * Math.max(0.75, 1.0 - 0.25 * roughnessIndex);
    vCurveKmh = Math.floor(Math.min(100, Math.sqrt(127 * curveRadiusM * (0.05 + fLat))) * 10) / 10;
  }

  // P0.1: V_advisory = min(V_visibility, V_curve, V_posted)
  const candidates = [vVisKmh];
  if (vCurveKmh !== null) candidates.push(vCurveKmh);
  if (postedSpeedLimitKmh !== null && postedSpeedLimitKmh > 0) candidates.push(postedSpeedLimitKmh);
  const vSafeKmh = Math.floor(Math.min(...candidates) * 10) / 10;
  const hudAdvisoryKmh = floorTo5Kmh(vSafeKmh);
  const clampedByPosted = Boolean(
    postedSpeedLimitKmh !== null &&
    postedSpeedLimitKmh > 0 &&
    (vCurveKmh === null || postedSpeedLimitKmh <= vCurveKmh) &&
    vVisKmh > postedSpeedLimitKmh
  );

  const ohi = +(dStop / Math.max(1.0, dVis)).toFixed(2);
  const blindGapM = +Math.max(0, dStop - dVis).toFixed(1);
  const veilingLv = +(10.0 * Math.pow(effGlare, 1.6) * 4.5).toFixed(1);
  const exceedsPosted = postedSpeedLimitKmh !== null && speedKmh > postedSpeedLimitKmh;

  let visionStatus = "NOMINAL";
  if (dVis < 24.0 || effGlare > 0.78) visionStatus = "DEGRADED_BLACKOUT";
  else if (effGlare > 0.30) visionStatus = "ASSISTED_GLARE";

  let riskLevel = "SAFE";
  let advisory = `Safe margin: stop ${dStop.toFixed(0)} m within ${dVis.toFixed(0)} m view. Advisory: ${hudAdvisoryKmh} km/h.`;
  if (visionStatus === "DEGRADED_BLACKOUT" && ohi > 1.0) {
    riskLevel = "GLARE_BLACKOUT";
    advisory = `VISION BLOCKED (${dVis.toFixed(0)} m): slow below ${hudAdvisoryKmh} km/h now.`;
  } else if (ohi > 1.15) {
    riskLevel = "BLIND_OVERSPEED";
    advisory = `OUTDRIVING VISIBILITY BY ${blindGapM.toFixed(0)} m: slow to ${hudAdvisoryKmh} km/h.`;
  } else if (vCurveKmh !== null && speedKmh > vCurveKmh && vCurveKmh === vSafeKmh) {
    riskLevel = "CAUTION";
    advisory = `Curve speed exceeded. Advisory ${hudAdvisoryKmh} km/h.`;
  } else if (exceedsPosted) {
    riskLevel = "CAUTION";
    advisory = `Posted limit exceeded. Advisory ${hudAdvisoryKmh} km/h.`;
  } else if (ohi > 0.95) {
    riskLevel = "CAUTION";
    advisory = `Tight stopping margin: ease to ${hudAdvisoryKmh} km/h.`;
  } else if (clampedByPosted) {
    advisory = `Visibility unobstructed (OHI ${ohi.toFixed(2)}x), clamped to posted limit ${hudAdvisoryKmh} km/h.`;
  }

  return {
    dVis: +dVis.toFixed(1),
    dStop: +dStop.toFixed(1),
    ohi,
    vVisKmh,
    vCurveKmh,
    postedLimitKmh: postedSpeedLimitKmh,
    vSafeKmh,
    hudAdvisoryKmh,
    clampedByPosted,
    blindGapM,
    veilingLv,
    visionStatus,
    riskLevel,
    unassessableReason: null,
    roadRoughnessIndex: roughnessIndex,
    effectiveMu: muEff,
    iriProxyMPerKm: iriProxy,
    pavementCondition,
    reactionTimeS: effTr,
    circadianDeltaS,
    circadianStatus,
    advisory,
  };
}

export class AlertHysteresisController {
  constructor() {
    this.warningActive = false;
    this.highOhiElapsedS = 0;
    this.lastAudioMs = -99999;
    this.lastAudioOhi = 0;
  }

  reset() {
    this.warningActive = false;
    this.highOhiElapsedS = 0;
    this.lastAudioMs = -99999;
    this.lastAudioOhi = 0;
  }

  /**
   * Enter warning when OHI > 1.15 sustained >= 1.0 s; clear below OHI < 0.95.
   * Audio cooldown: 8.0 s minimum unless OHI jumps by > 0.4.
   */
  update({ ohi, riskLevel, dtS, nowMs, urgentHazard = false }) {
    if (riskLevel === "UNASSESSABLE") {
      this.highOhiElapsedS = 0;
      const fire = nowMs - this.lastAudioMs >= 8000;
      if (fire) this.lastAudioMs = nowMs;
      return { warningActive: true, triggerCue: fire ? "glare_unassessable" : null };
    }

    if (ohi > 1.15) {
      this.highOhiElapsedS += dtS;
      if (this.highOhiElapsedS >= 1.0) this.warningActive = true;
    } else if (ohi < 0.95) {
      this.highOhiElapsedS = 0;
      this.warningActive = false;
    }

    let triggerCue = null;
    const elapsedMs = nowMs - this.lastAudioMs;
    const ohiJump = ohi - this.lastAudioOhi;

    if (urgentHazard && (elapsedMs >= 8000 || ohiJump > 0.4)) {
      triggerCue = "slow_30";
      this.lastAudioMs = nowMs;
      this.lastAudioOhi = ohi;
    } else if (this.warningActive && (elapsedMs >= 8000 || ohiJump > 0.4)) {
      if (riskLevel === "GLARE_BLACKOUT" || ohi >= 2.6) triggerCue = "slow_30";
      else if (ohi >= 1.45) triggerCue = "slow_50";
      else triggerCue = "caution";
      this.lastAudioMs = nowMs;
      this.lastAudioOhi = ohi;
    }
    return { warningActive: this.warningActive, triggerCue };
  }
}

export class OncomingHeadlightLoomingEstimator {
  /**
   * Experimental / Future-Scope Diagnostic (Lee 1976 Optical Looming, tau = s / s_dot):
   * - Exact 1D horizontal peak-projection parity with engine/vision_physics.py.
   * - Classifies PAIRED_ONCOMING vs SINGLE_LAMP_AMBIGUOUS vs BLOOM_MERGED.
   * - Strictly diagnostic: never alters V_advisory or emits overtaking advice.
   */
  constructor() {
    this.prevSepPx = null;
    this.smoothedTau = null;
  }

  reset() {
    this.prevSepPx = null;
    this.smoothedTau = null;
  }

  _result(lampTopology, status, tauS = null, separationPx = null, expansionPxS = null, note = null) {
    return {
      experimental: true,
      lampTopology,
      status,
      tauS,
      separationPx,
      expansionPxS,
      note: note || "Future-scope diagnostic only (requires 30 FPS night highway calibration; does not alter V_advisory)",
    };
  }

  update(luma, w, h, { horizonFrac = 0.43, fps = 15, isDaytime = false } = {}) {
    const hf = Math.max(0.35, Math.min(0.65, horizonFrac));
    const scale = w / 320.0;
    const x0 = Math.floor(w * 0.05);
    const x1 = Math.floor(w * 0.72);
    const y0 = Math.floor(h * Math.max(0.18, hf - 0.14));
    const y1 = Math.floor(h * Math.min(0.76, hf + 0.24));

    if (isDaytime || x1 <= x0 + 4 || y1 <= y0 + 2) {
      this.reset();
      return this._result("NONE", "CLEAR");
    }

    const nCols = x1 - x0;
    const colMax = new Float32Array(nCols);
    const colY = new Int32Array(nCols);
    for (let xi = 0; xi < nCols; xi++) {
      const x = x0 + xi;
      let mx = -1;
      let my = y0;
      for (let y = y0; y < y1; y++) {
        const v = luma[y * w + x];
        if (v > mx) {
          mx = v;
          my = y;
        }
      }
      colMax[xi] = mx;
      colY[xi] = my;
    }

    const minRun = Math.max(2, Math.round(2.0 * scale));
    const runs = [];
    let i = 0;
    while (i < nCols) {
      if (colMax[i] >= 242.0) {
        const start = i;
        let peakV = colMax[i];
        let peakI = i;
        while (i < nCols && colMax[i] >= 242.0) {
          if (colMax[i] > peakV) {
            peakV = colMax[i];
            peakI = i;
          }
          i++;
        }
        const width = i - start;
        if (width >= minRun) {
          runs.push({
            cx: x0 + 0.5 * (start + (i - 1)),
            cy: colY[peakI],
            width,
            peak: peakV,
          });
        }
      } else {
        i++;
      }
    }

    if (runs.length === 0) {
      this.reset();
      return this._result("NONE", "CLEAR");
    }

    if (runs.length === 1) {
      this.reset();
      if (runs[0].width >= Math.max(18, Math.round(24.0 * scale))) {
        return this._result(
          "BLOOM_MERGED",
          "UNRELIABLE_BLOOM",
          null,
          null,
          null,
          "LED/glare bloom merged oncoming lamp cores (future scope: 30 FPS calibration)",
        );
      }
      return this._result(
        "SINGLE_LAMP_AMBIGUOUS",
        "SINGLE_LAMP_AMBIGUOUS",
        null,
        null,
        null,
        "Single oncoming lamp: two-wheeler vs one-eyed truck ambiguity (pair tau unavailable)",
      );
    }

    const maxDy = Math.max(10.0, Math.round(12.0 * scale));
    const minSep = Math.max(5.0, Math.round(5.0 * scale));
    const maxSep = w * 0.55;
    let bestPair = null;
    let bestPeakSum = -1;
    let bestDy = Infinity;
    for (let aI = 0; aI < runs.length; aI++) {
      for (let bI = aI + 1; bI < runs.length; bI++) {
        const a = runs[aI], b = runs[bI];
        const dy = Math.abs(a.cy - b.cy);
        const sep = Math.abs(b.cx - a.cx);
        if (dy <= maxDy && sep >= minSep && sep <= maxSep) {
          const pSum = a.peak + b.peak;
          if (pSum > bestPeakSum || (pSum === bestPeakSum && dy < bestDy)) {
            bestPeakSum = pSum;
            bestDy = dy;
            bestPair = sep;
          }
        }
      }
    }

    if (bestPair === null) {
      this.reset();
      return this._result(
        "SINGLE_LAMP_AMBIGUOUS",
        "SINGLE_LAMP_AMBIGUOUS",
        null,
        null,
        null,
        "Unaligned oncoming light sources: pair tau unavailable",
      );
    }

    const sepPx = +bestPair.toFixed(2);
    if (this.prevSepPx === null) {
      this.prevSepPx = sepPx;
      this.smoothedTau = null;
      return this._result("PAIRED_ONCOMING", "PAIRED_ACQUIRING", null, sepPx, 0.0);
    }

    const delta = sepPx - this.prevSepPx;
    if (Math.abs(delta) > 0.35 * Math.max(sepPx, this.prevSepPx)) {
      this.prevSepPx = sepPx;
      this.smoothedTau = null;
      return this._result(
        "PAIRED_ONCOMING",
        "UNRELIABLE_SHAKE",
        null,
        sepPx,
        null,
        "Sudden lamp separation jump (bump/shake or new vehicle) - tau suppressed",
      );
    }

    const dtS = 1.0 / Math.max(1.0, fps);
    const dsDt = delta / dtS;
    this.prevSepPx = sepPx;
    if (dsDt > 0.5 * scale) {
      const rawTau = Math.max(0.3, Math.min(25.0, sepPx / dsDt));
      this.smoothedTau = this.smoothedTau === null ? rawTau : 0.45 * rawTau + 0.55 * this.smoothedTau;
      return this._result(
        "PAIRED_ONCOMING",
        "TRACKING_EXPERIMENTAL",
        +this.smoothedTau.toFixed(2),
        sepPx,
        +dsDt.toFixed(2),
      );
    }

    this.smoothedTau = null;
    return this._result("PAIRED_ONCOMING", "PAIRED_STEADY", null, sepPx, +dsDt.toFixed(2));
  }
}

export class OnDeviceNivisProcessor {
  constructor(width = 480, height = 270) {
    this.w = 0;
    this.h = 0;
    this.size = 0;
    this.scale = 1.0;
    this.gxN = 12;
    this.gyN = 7;
    this.gridLen = this.gxN * this.gyN;
    this.cellScore = new Float32Array(this.gridLen);
    this.cellCount = new Int32Array(this.gridLen);
    this.cellMinX = new Int32Array(this.gridLen);
    this.cellMinY = new Int32Array(this.gridLen);
    this.cellMaxX = new Int32Array(this.gridLen);
    this.cellMaxY = new Int32Array(this.gridLen);
    this.pitchCurr = new Float32Array(0);
    this.pitchPrev = new Float32Array(0);
    this._ensureBuffers(width, height);
    this.ringCount = 0;
    this.ringIdx = 0;
    this.hasPrev = false;
    this.smoothedGlare = 0.0;
    this.prevWidthPx = null;
    this.persistCount = 0;
    this.loomingEstimator = new OncomingHeadlightLoomingEstimator();
  }

  _ensureBuffers(width, height) {
    if (this.w === width && this.h === height && this.curr && this.curr.length === width * height) {
      return;
    }
    this.w = width;
    this.h = height;
    this.size = width * height;
    this.scale = width / 320.0;
    this.curr = new Float32Array(this.size);
    this.ring = [new Float32Array(this.size), new Float32Array(this.size), new Float32Array(this.size)];
    this.prevLuma = new Float32Array(this.size);
    this.stacked = new Float32Array(this.size);
    this.deglared = new Float32Array(this.size);
    this.rowPrefix = new Float32Array(width + 1);
    this.expX = new Float32Array(width);
    const pitchLen = Math.max(0, Math.floor(height * 0.56) - Math.floor(height * 0.28));
    this.pitchCurr = new Float32Array(pitchLen);
    this.pitchPrev = new Float32Array(pitchLen);
    this.ringCount = 0;
    this.ringIdx = 0;
    this.hasPrev = false;
    this.smoothedGlare = 0.0;
    this.prevWidthPx = null;
    this.persistCount = 0;
  }

  resetTemporalStack() {
    // Discard stale frame-stack/motion history after long gaps while preserving smoothedGlare conservatively
    this.ringCount = 0;
    this.ringIdx = 0;
    this.hasPrev = false;
    this.prevWidthPx = null;
    this.persistCount = 0;
    if (this.loomingEstimator) this.loomingEstimator.reset();
  }

  reset() {
    this.ringCount = 0;
    this.ringIdx = 0;
    this.hasPrev = false;
    this.smoothedGlare = 0.0;
    this.prevWidthPx = null;
    this.persistCount = 0;
    if (this.loomingEstimator) this.loomingEstimator.reset();
  }

  _updateAsymmetricGlare(rawGlare, fps) {
    const dtS = 1.0 / Math.max(1.0, fps);
    if (rawGlare > this.smoothedGlare) {
      this.smoothedGlare = 0.65 * rawGlare + 0.35 * this.smoothedGlare;
    } else {
      const decay = Math.exp(-dtS / 2.5);
      this.smoothedGlare = this.smoothedGlare * decay + rawGlare * (1.0 - decay);
    }
    return +this.smoothedGlare.toFixed(3);
  }

  _checkAssessability(luma, horizonFrac) {
    const w = this.w, h = this.h;
    // Fast strided global std (step 4)
    let sum = 0, sum2 = 0, cnt = 0;
    for (let y = 0; y < h; y += 4) {
      const off = y * w;
      for (let x = 0; x < w; x += 4) {
        const v = luma[off + x];
        sum += v;
        sum2 += v * v;
        cnt++;
      }
    }
    const mean = sum / Math.max(1, cnt);
    const frameStd = Math.sqrt(Math.max(0, sum2 / Math.max(1, cnt) - mean * mean));

    // Fast strided 2D Laplacian variance inside road ROI
    const y0 = Math.floor(h * horizonFrac);
    const y1 = Math.floor(h * 0.92);
    const x0 = Math.floor(w * 0.18);
    const x1 = Math.floor(w * 0.82);
    let lSum = 0, lSum2 = 0, lCnt = 0;
    for (let y = y0 + 2; y < y1 - 2; y += 3) {
      const off = y * w;
      for (let x = x0 + 2; x < x1 - 2; x += 3) {
        const lap = luma[off - 2 * w + x] + luma[off + 2 * w + x] + luma[off + x - 2] + luma[off + x + 2] - 4 * luma[off + x];
        lSum += lap;
        lSum2 += lap * lap;
        lCnt++;
      }
    }
    const lMean = lSum / Math.max(1, lCnt);
    const lapVar = Math.max(0, lSum2 / Math.max(1, lCnt) - lMean * lMean);

    if (frameStd < 3.0) {
      return { unassessable: true, reason: `Camera lens occluded or saturated (std=${frameStd.toFixed(1)} < 3.0)`, frameStd, lapVar };
    }
    if (lapVar < 6.0) {
      return { unassessable: true, reason: `Severe motion blur or defocus (Laplacian var=${lapVar.toFixed(1)} < 6.0)`, frameStd, lapVar };
    }
    return { unassessable: false, reason: null, frameStd: +frameStd.toFixed(1), lapVar: +lapVar.toFixed(1) };
  }

  processFrame(rgbaData, { sensorTier = "tier1_phone_rgb", weather = "dry", fps = 15, horizonFrac = 0.43, width = this.w, height = this.h } = {}) {
    const t0 = performance.now();
    this._ensureBuffers(width, height);
    const w = this.w, h = this.h;
    if (!rgbaData || rgbaData.length < this.size * 4) {
      throw new RangeError(`Expected RGBA buffer of at least ${this.size * 4} bytes for ${w}x${h}`);
    }
    const hf = Math.max(0.35, Math.min(0.65, horizonFrac));
    const curr = this.curr;

    for (let i = 0, p = 0; i < this.size; i++, p += 4) {
      curr[i] = 0.299 * rgbaData[p] + 0.587 * rgbaData[p + 1] + 0.114 * rgbaData[p + 2];
    }

    // 0. Fail-Safe UNASSESSABLE Gate
    const assess = this._checkAssessability(curr, hf);
    if (assess.unassessable) {
      this.prevLuma.set(curr);
      this.hasPrev = true;
      return {
        glareIndex: +this.smoothedGlare.toFixed(3),
        rawGlareIndex: 0,
        roadContrast: 0,
        pitchShift: 0,
        wiperRejected: false,
        unassessable: true,
        unassessableReason: assess.reason,
        laplacianVar: assess.lapVar,
        frameStd: assess.frameStd,
        processingMs: +(performance.now() - t0).toFixed(2),
        baseline: { detected: false, bbox: null, confidence: 0, distanceM: null },
        nivis: { detected: false, bbox: null, confidence: 0, distanceM: null, ttcSec: null, modeUsed: "UNASSESSABLE", wiperRejected: false },
        oncomingLooming: { experimental: true, lampTopology: "NONE", status: "UNASSESSABLE", tauS: null, separationPx: null, expansionPxS: null },
        enhancedLuma: curr,
      };
    }

    // 1. Wiper sweep detection (strided)
    let wiperRejected = false;
    if (this.hasPrev) {
      let colsHit = 0, areaHit = 0;
      const step = 3;
      const nCols = Math.floor(w / step);
      const nRows = Math.floor((h - 24) / step);
      for (let x = 0; x < w; x += step) {
        let colDropped = false;
        for (let y = 12; y < h - 12; y += step) {
          if (curr[y * w + x] - this.prevLuma[y * w + x] < -26) {
            areaHit++;
            colDropped = true;
          }
        }
        if (colDropped) colsHit++;
      }
      if (colsHit / nCols > 0.45 && areaHit / (nCols * nRows) > 0.025 && areaHit / (nCols * nRows) < 0.45) {
        wiperRejected = true;
      }
    }

    // 2. Horizon-locked vertical pitch stabilization
    let pitchShift = 0;
    const maxShift = Math.max(6, Math.round(7 * this.scale));
    if (this.hasPrev && !wiperRejected) {
      const y0 = Math.floor(h * 0.28), y1 = Math.floor(h * 0.56);
      const n = y1 - y0;
      if (this.pitchCurr.length !== n) {
        this.pitchCurr = new Float32Array(n);
        this.pitchPrev = new Float32Array(n);
      }
      const pc = this.pitchCurr, pp = this.pitchPrev;
      let mc = 0, mp = 0;
      for (let r = 0; r < n; r++) {
        let sc = 0, sp = 0;
        const off = (y0 + r) * w;
        for (let x = Math.floor(w * 0.2); x < Math.floor(w * 0.8); x += 6) {
          sc += curr[off + x];
          sp += this.prevLuma[off + x];
        }
        pc[r] = sc; pp[r] = sp; mc += sc; mp += sp;
      }
      mc /= n; mp /= n;
      let bestScore = -1e18;
      for (let s = -maxShift; s <= maxShift; s++) {
        let dot = 0, cnt = 0;
        for (let r = 0; r < n; r++) {
          const rp = r - s;
          if (rp >= 0 && rp < n) {
            dot += (pc[r] - mc) * (pp[rp] - mp);
            cnt++;
          }
        }
        const sc = dot / Math.max(1, cnt);
        if (sc > bestScore) { bestScore = sc; pitchShift = s; }
      }
    }

    // 3. 3-Frame Temporal Night-Sight Stacking
    const slot = this.ring[this.ringIdx];
    for (let y = 0; y < h; y++) {
      const srcY = Math.max(0, Math.min(h - 1, y + pitchShift));
      slot.set(curr.subarray(srcY * w, (srcY + 1) * w), y * w);
    }
    if (!wiperRejected) {
      this.ringIdx = (this.ringIdx + 1) % 3;
      this.ringCount = Math.min(3, this.ringCount + 1);
    }

    const stacked = this.stacked;
    const denom = Math.max(1, this.ringCount);
    if (denom === 1) {
      stacked.set(this.ring[0]);
    } else if (denom === 2) {
      const r0 = this.ring[0], r1 = this.ring[1];
      for (let i = 0; i < this.size; i++) stacked[i] = 0.5 * (r0[i] + r1[i]);
    } else {
      const r0 = this.ring[0], r1 = this.ring[1], r2 = this.ring[2];
      for (let i = 0; i < this.size; i++) stacked[i] = (r0[i] + r1[i] + r2[i]) * 0.3333333;
    }

    this.prevLuma.set(curr);
    this.hasPrev = true;

    // 4. Glare Index + Asymmetric Human Recovery + Radial Veiling-Glare Subtraction
    let satCount = 0, brightCount = 0, bandTotal = 0;
    let glareSumX = 0, glareSumY = 0, glareW = 0;
    const gy0 = Math.floor(h * 0.25), gy1 = Math.floor(h * 0.72);
    for (let y = gy0; y < gy1; y += 3) {
      const off = y * w;
      for (let x = 0; x < w; x += 3) {
        const v = stacked[off + x];
        bandTotal++;
        if (v > 224) {
          satCount++;
          glareSumX += x * v;
          glareSumY += y * v;
          glareW += v;
        }
        if (v > 170) brightCount++;
      }
    }

    // Road median & daytime check
    let roadSum = 0, roadCnt = 0, minV = 255, maxV = 0;
    const ry0 = Math.floor(h * hf), ry1 = Math.floor(h * 0.94);
    for (let y = Math.floor(h * 0.55); y < Math.floor(h * 0.90); y += 4) {
      const off = y * w;
      for (let x = Math.floor(w * 0.35); x < Math.floor(w * 0.72); x += 4) {
        const v = stacked[off + x];
        roadSum += v;
        roadCnt++;
        if (v < minV) minV = v;
        if (v > maxV) maxV = v;
      }
    }
    const roadMean = roadSum / Math.max(1, roadCnt);
    const satFrac = satCount / Math.max(1, bandTotal);
    const isDay = roadMean > 78.0 && satFrac < 0.005;
    const rawGlare = isDay ? 0.0 : Math.min(1.0, satFrac * 9.5 + (brightCount / Math.max(1, bandTotal)) * 1.45);
    const glareIndex = this._updateAsymmetricGlare(rawGlare, fps);

    const hlX = glareW > 0 ? glareSumX / glareW : w * 0.36;
    const hlY = glareW > 0 ? glareSumY / glareW : h * (hf + 0.05);
    const veilStrength = sensorTier === "tier1_phone_rgb" ? rawGlare * 108.0 : rawGlare * 38.0;
    const invTwoSig2 = 1.0 / (2.0 * Math.pow(h * 0.24, 2));

    if (veilStrength > 4.0) {
      // Fast separable Gaussian veil subtraction (expX * expY) -> <1.5ms at 480x270!
      const expX = this.expX;
      for (let x = 0; x < w; x++) expX[x] = Math.exp(-((x - hlX) * (x - hlX)) * invTwoSig2);
      for (let y = 0; y < h; y++) {
        const off = y * w;
        const yGain = 0.85 * veilStrength * Math.exp(-((y - hlY) * (y - hlY)) * invTwoSig2);
        for (let x = 0; x < w; x++) {
          const v = stacked[off + x] - yGain * expX[x];
          this.deglared[off + x] = v > 0 ? v : 0;
        }
      }
    } else {
      this.deglared.set(stacked);
    }

    const roadContrast = Math.min(1.0, Math.max(0.0, (maxV - minV) / 140.0));

    // 5A. Standard Raw RGB Baseline
    const baseline = this._detectBaseline(curr, rawGlare, isDay, hf);

    // 5B. NIVIS Detector with exact 1D Horizontal Moving-Average Local-Beam Parity!
    let nivis;
    if (wiperRejected) {
      nivis = { detected: false, bbox: null, confidence: 0, distanceM: null, ttcSec: null, modeUsed: "WIPER_MASKED", wiperRejected: true };
    } else {
      nivis = this._detectNivis1DParity(this.deglared, stacked, glareIndex, isDay, sensorTier, weather, fps, hf);
    }

    const oncomingLooming = this.loomingEstimator.update(curr, w, h, {
      horizonFrac: hf,
      fps,
      isDaytime: isDay,
    });

    return {
      glareIndex,
      rawGlareIndex: +rawGlare.toFixed(3),
      roadContrast: +roadContrast.toFixed(3),
      pitchShift,
      wiperRejected,
      unassessable: false,
      unassessableReason: null,
      laplacianVar: assess.lapVar,
      frameStd: assess.frameStd,
      processingMs: +(performance.now() - t0).toFixed(2),
      baseline,
      nivis,
      oncomingLooming,
      enhancedLuma: this.deglared,
    };
  }

  _detectBaseline(luma, glareIndex, isDay, horizonFrac) {
    const w = this.w, h = this.h, sc = this.scale;
    const hy = h * horizonFrac;
    const vx = w * 0.50;
    const y0 = Math.floor(hy), y1 = Math.floor(h * 0.94);
    const thresh = isDay ? 20.0 : (24.0 + 36.0 * glareIndex);
    const minBright = isDay ? 10.0 : (26.0 + 24.0 * glareIndex);

    let count = 0, minX = w, maxX = 0, minY = h, maxY = 0, sumGrad = 0;
    for (let y = y0 + 1; y < y1 - 1; y += 2) {
      const prog = Math.max(0, Math.min(1, (y - hy) / Math.max(1, h - hy)));
      const lx = Math.max(1, Math.floor(vx - w * (0.04 + 0.12 * prog)));
      const rx = Math.min(w - 2, Math.floor(vx + w * (0.09 + 0.30 * prog)));
      const off = y * w;
      for (let x = lx; x <= rx; x += 2) {
        const v = luma[off + x];
        if (v >= 195 || v <= minBright) continue;
        const g = Math.abs(v - luma[off + x - 1]) + Math.abs(v - luma[off - w + x]);
        if (g > thresh) {
          count++;
          sumGrad += g;
          if (x < minX) minX = x;
          if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          if (y > maxY) maxY = y;
        }
      }
    }
    const bw = maxX - minX + 2;
    const bh = maxY - minY + 2;
    const score = count > 8 ? (sumGrad / count) * Math.sqrt((count * 4) / (sc * sc)) : 0;
    const minSc = isDay ? 135 : 185;
    if (score >= minSc && bw >= 5 * sc && bh >= 6 * sc && bw < w * 0.42) {
      const distM = +Math.max(6, Math.min(90, (920 * sc) / Math.max(7 * sc, bh))).toFixed(1);
      return { detected: true, bbox: { x: minX, y: minY, w: bw, h: bh }, confidence: +Math.min(0.95, score / 360).toFixed(2), distanceM: distM };
    }
    return { detected: false, bbox: null, confidence: 0, distanceM: null };
  }

  /**
   * Exact O(W*H) 1D Horizontal Moving-Average Local-Beam Normalization (width = ~47 px * scale).
   * Eliminates own-headlight-cone false positives on empty pitch-black rural roads!
   */
  _detectNivis1DParity(deglared, stacked, glareIndex, isDay, sensorTier, weather, fps, horizonFrac) {
    const w = this.w, h = this.h, sc = this.scale;
    const hy = h * horizonFrac;
    const vx = w * 0.50;
    const y0 = Math.floor(hy), y1 = Math.floor(h * 0.94);
    const halfWin = Math.max(15, Math.round(23 * sc)); // Total 1D window ~47 px at 320w, ~71 px at 480w

    let modeUsed = "NIGHT_STACK_FREESPACE";
    let thresh = weather === "heavy_rain" ? 16.0 : 10.5;
    if (isDay) {
      modeUsed = "DAYTIME_CORRIDOR";
      thresh = 16.0;
    } else if (sensorTier === "tier2_nir_850nm") {
      modeUsed = "NIR_850NM_SPECTRAL";
      thresh = weather === "heavy_rain" ? 17.0 : 11.5;
    } else if (weather === "heavy_rain" && glareIndex > 0.72) {
      modeUsed = "DEGRADED_RAIN_GLARE";
      thresh = 17.5;
    } else if (glareIndex > 0.18) {
      modeUsed = "GLARE_VEIL_ECLIPSE";
      thresh = 11.0;
    }

    const gxN = this.gxN, gyN = this.gyN;
    const rxMin = Math.floor(vx - w * 0.16), rxMax = Math.floor(vx + w * 0.39);
    const rw = Math.max(1, rxMax - rxMin), rh = Math.max(1, y1 - y0);
    const cellW = rw / gxN, cellH = rh / gyN;
    const cellScore = this.cellScore;
    const cellCount = this.cellCount;
    const cellMinX = this.cellMinX;
    const cellMinY = this.cellMinY;
    const cellMaxX = this.cellMaxX;
    const cellMaxY = this.cellMaxY;
    cellScore.fill(0);
    cellCount.fill(0);
    cellMinX.fill(9999);
    cellMinY.fill(9999);
    cellMaxX.fill(0);
    cellMaxY.fill(0);
    const prefix = this.rowPrefix;

    for (let y = y0; y < y1; y += 2) {
      const off = y * w;
      const prog = Math.max(0, Math.min(1, (y - hy) / Math.max(1, h - hy)));
      const lx = Math.max(0, Math.floor(vx - w * (0.04 + 0.12 * prog)));
      const rx = Math.min(w - 1, Math.floor(vx + w * (0.09 + 0.30 * prog)));
      const pStart = Math.max(0, lx - halfWin);
      const pEnd = Math.min(w - 1, rx + halfWin);

      // Build 1D row prefix sum strictly over needed band -> O(lane width)
      prefix[pStart] = 0;
      for (let x = pStart; x <= pEnd; x++) {
        prefix[x + 1] = prefix[x] + deglared[off + x];
      }

      const gy = Math.min(gyN - 1, Math.floor((y - y0) / cellH));
      for (let x = lx; x <= rx; x += 2) {
        if (stacked[off + x] >= 195) continue;
        const wL = Math.max(pStart, x - halfWin);
        const wR = Math.min(pEnd, x + halfWin);
        const localBg = (prefix[wR + 1] - prefix[wL]) / (wR - wL + 1);
        const v = deglared[off + x];

        let anom = 0;
        if (isDay) {
          anom = Math.abs(v - localBg);
        } else if (sensorTier === "tier2_nir_850nm") {
          anom = Math.max(0, v - localBg);
        } else if (glareIndex > 0.18) {
          anom = Math.max(Math.max(0, localBg - v) * 1.35, Math.max(0, v - localBg) * 0.85);
        } else {
          anom = Math.abs(v - localBg);
        }

        if (anom > thresh) {
          const gx = Math.max(0, Math.min(gxN - 1, Math.floor((x - rxMin) / cellW)));
          const ci = gy * gxN + gx;
          cellScore[ci] += anom;
          cellCount[ci]++;
          if (x < cellMinX[ci]) cellMinX[ci] = x;
          if (y < cellMinY[ci]) cellMinY[ci] = y;
          if (x > cellMaxX[ci]) cellMaxX[ci] = x;
          if (y > cellMaxY[ci]) cellMaxY[ci] = y;
        }
      }
    }

    let bestCi = -1, bestVal = 0;
    for (let i = 0; i < gxN * gyN; i++) {
      if (cellCount[i] >= 3 && cellScore[i] > bestVal) {
        bestVal = cellScore[i];
        bestCi = i;
      }
    }

    if (bestCi >= 0) {
      const peakGy = Math.floor(bestCi / gxN);
      const peakGx = bestCi % gxN;
      let bx0 = 9999, by0 = 9999, bx1 = 0, by1 = 0, totalCnt = 0, totalScore = 0;
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          const nx = peakGx + dx, ny = peakGy + dy;
          if (nx < 0 || nx >= gxN || ny < 0 || ny >= gyN) continue;
          const ni = ny * gxN + nx;
          if (cellCount[ni] >= 2) {
            totalCnt += cellCount[ni];
            totalScore += cellScore[ni];
            if (cellMinX[ni] < bx0) bx0 = cellMinX[ni];
            if (cellMinY[ni] < by0) by0 = cellMinY[ni];
            if (cellMaxX[ni] > bx1) bx1 = cellMaxX[ni];
            if (cellMaxY[ni] > by1) by1 = cellMaxY[ni];
          }
        }
      }

      const bw = bx1 - bx0 + 3;
      const bh = by1 - by0 + 3;
      const strength = (totalScore / Math.max(1, totalCnt)) * Math.sqrt((totalCnt * 4) / (sc * sc));
      const minStrength = weather === "heavy_rain" ? 132 : 90;

      if (strength >= minStrength && bw >= 5 * sc && bh >= 6 * sc && bw < w * 0.38) {
        this.persistCount++;
        const distM = +Math.max(6, Math.min(95, (920 * sc) / Math.max(7 * sc, bh))).toFixed(1);
        let ttcSec = null;
        if (this.prevWidthPx !== null && bw > this.prevWidthPx + 0.25 * sc) {
          const dwDt = (bw - this.prevWidthPx) * fps;
          ttcSec = +Math.max(0.4, Math.min(12.0, bw / dwDt)).toFixed(1);
        }
        this.prevWidthPx = 0.65 * bw + 0.35 * (this.prevWidthPx || bw);

        const needed = weather === "heavy_rain" ? 2 : 1;
        if (this.persistCount >= needed) {
          return {
            detected: true,
            bbox: { x: bx0, y: by0, w: bw, h: bh },
            confidence: +Math.min(0.97, strength / 260).toFixed(2),
            distanceM: distM,
            ttcSec,
            modeUsed,
            wiperRejected: false,
          };
        }
        return { detected: false, bbox: null, confidence: 0, distanceM: null, ttcSec: null, modeUsed, wiperRejected: false };
      }
    }

    this.persistCount = Math.max(0, this.persistCount - 1);
    if (this.persistCount === 0) this.prevWidthPx = null;
    return { detected: false, bbox: null, confidence: 0, distanceM: null, ttcSec: null, modeUsed, wiperRejected: false };
  }
}

/**
 * Controlled Synthetic Physics Scene Renderer (480x270) for deterministic browser testing.
 */
export function drawSimulatedRuralFrame(ctx, w, h, { scenario, distanceM, frameIdx, sensorTier, horizonFrac = 0.42 }) {
  const isNir = sensorTier === "tier2_nir_850nm";
  const isDay = scenario === "daytime_rural_village";
  const isRain = scenario === "heavy_rain_wipers_glare";
  const hasLedGlare = scenario === "led_glare_backlit_cattle" || isRain;
  const hasHalogen = scenario === "halogen_glare_bumpy_road";
  const sc = w / 320.0;

  const pitch = hasHalogen ? Math.round(5 * sc * Math.sin(frameIdx * 0.45)) : 0;
  const horizonY = Math.round(h * horizonFrac) + pitch;
  const vanishX = w * 0.50;

  ctx.fillStyle = isDay ? "#8fa8c2" : (isNir ? "#091010" : "#05070b");
  ctx.fillRect(0, 0, w, h);

  // Road trapezoid
  ctx.beginPath();
  ctx.moveTo(vanishX - w * 0.045, horizonY);
  ctx.lineTo(vanishX + w * 0.045, horizonY);
  ctx.lineTo(w * 0.96, h);
  ctx.lineTo(w * 0.04, h);
  ctx.closePath();

  const roadGrad = ctx.createLinearGradient(0, horizonY, 0, h);
  if (isDay) {
    roadGrad.addColorStop(0, "#646d78");
    roadGrad.addColorStop(1, "#79838f");
  } else if (isNir) {
    roadGrad.addColorStop(0, "#080f0d");
    roadGrad.addColorStop(0.55, "#15241f");
    roadGrad.addColorStop(1, "#2d433c");
  } else {
    roadGrad.addColorStop(0, "#06080c");
    roadGrad.addColorStop(0.55, "#141820");
    roadGrad.addColorStop(1, "#2b323e");
  }
  ctx.fillStyle = roadGrad;
  ctx.fill();

  ctx.strokeStyle = isDay ? "rgba(255,255,255,0.55)" : (isNir ? "rgba(180,230,210,0.25)" : "rgba(210,215,220,0.20)");
  ctx.lineWidth = Math.max(1.5, 2 * sc);
  ctx.setLineDash([10 * sc, 14 * sc]);
  ctx.lineDashOffset = -(frameIdx * 5 * sc) % (24 * sc);
  ctx.beginPath();
  ctx.moveTo(vanishX, horizonY + 4);
  ctx.lineTo(vanishX, h);
  ctx.stroke();
  ctx.setLineDash([]);

  let glareStr = 0;
  if (hasLedGlare) glareStr = isNir ? 0.04 : 0.94;
  else if (hasHalogen) glareStr = isNir ? 0.46 : 0.88;

  const hlX = vanishX - w * 0.14;
  const hlY = horizonY + h * 0.05;

  if (glareStr > 0.02) {
    if (!isNir && glareStr > 0.65) {
      ctx.fillStyle = "rgba(0,0,0,0.34)";
      ctx.fillRect(0, 0, w, h);
    }
    const refl = ctx.createRadialGradient(vanishX + w * 0.02, horizonY + h * 0.22, 4, vanishX + w * 0.02, horizonY + h * 0.22, w * 0.26);
    const tint = hasHalogen ? "255,222,165" : "220,238,255";
    refl.addColorStop(0, `rgba(${tint},${(0.42 * glareStr).toFixed(2)})`);
    refl.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = refl;
    ctx.fillRect(0, horizonY, w, h - horizonY);

    const bloom = ctx.createRadialGradient(hlX, hlY, 3, hlX, hlY, h * (isRain ? 0.54 : 0.42));
    bloom.addColorStop(0, `rgba(255,255,255,${Math.min(1, glareStr).toFixed(2)})`);
    bloom.addColorStop(0.25, `rgba(${tint},${(0.66 * glareStr).toFixed(2)})`);
    bloom.addColorStop(0.65, `rgba(${tint},${(0.20 * glareStr).toFixed(2)})`);
    bloom.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = bloom;
    ctx.fillRect(0, 0, w, h);

    ctx.fillStyle = `rgba(255,255,255,${Math.min(1, glareStr * 1.1).toFixed(2)})`;
    ctx.beginPath();
    ctx.arc(hlX - 6 * sc, hlY, 4.2 * sc, 0, Math.PI * 2);
    ctx.arc(hlX + 6 * sc, hlY, 4.2 * sc, 0, Math.PI * 2);
    ctx.fill();
  }

  // Unlit obstacle at exact pinhole scale
  const objH = Math.max(6, Math.round((920 * sc) / Math.max(10, distanceM)));
  const objW =
    scenario === "pitch_black_parked_tractor"
      ? Math.round(objH * 1.25)
      : scenario === "led_glare_backlit_cattle"
        ? Math.round(objH * 1.15)
        : Math.max(6, Math.round(objH * 0.60));

  const progObj = Math.min(0.94, Math.pow(10.0 / Math.max(10.0, distanceM), 1.0 / 1.15));
  const yBottom = Math.round(horizonY + (h - horizonY) * progObj);
  const yTop = yBottom - objH;
  const cx = Math.round(vanishX + w * 0.055);

  let rho = 0.05;
  if (scenario === "pitch_black_black_clothes") rho = isNir ? 0.58 : 0.035;
  else if (scenario === "led_glare_backlit_cattle") rho = isNir ? 0.55 : 0.045;
  else if (scenario === "pitch_black_parked_tractor") rho = isNir ? 0.44 : 0.22;
  else if (isDay) rho = 0.25;
  else rho = isNir ? 0.50 : 0.08;

  const reach = isNir ? 48.0 : 27.0;
  const ownIllum = (isNir ? 220 : 170) * Math.min(1, Math.pow(reach / Math.max(12, distanceM), 1.75)) * (isRain ? 0.56 : 1.0);
  const shade = isDay ? 44 : Math.min(220, Math.round(5 + ownIllum * rho + (glareStr > 0.1 ? 26 * glareStr : 0)));
  ctx.fillStyle = isNir ? `rgb(${Math.round(shade * 0.85)},${shade},${Math.round(shade * 0.92)})` : `rgb(${shade},${shade},${shade})`;

  if (scenario === "led_glare_backlit_cattle") {
    ctx.fillRect(cx - objW / 2, yTop + objH * 0.18, objW, objH * 0.58);
    ctx.fillRect(cx - objW * 0.42, yTop + objH * 0.72, objW * 0.16, objH * 0.28);
    ctx.fillRect(cx + objW * 0.24, yTop + objH * 0.72, objW * 0.16, objH * 0.28);
    ctx.beginPath();
    ctx.arc(cx - objW * 0.46, yTop + objH * 0.34, objH * 0.22, 0, Math.PI * 2);
    ctx.fill();
  } else if (scenario === "pitch_black_parked_tractor") {
    ctx.fillRect(cx - objW / 2, yTop, objW, objH * 0.78);
    ctx.fillRect(cx - objW * 0.46, yTop + objH * 0.74, objW * 0.24, objH * 0.26);
    ctx.fillRect(cx + objW * 0.22, yTop + objH * 0.74, objW * 0.24, objH * 0.26);
  } else {
    ctx.beginPath();
    ctx.arc(cx, yTop + objH * 0.14, objH * 0.13, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillRect(cx - objW * 0.42, yTop + objH * 0.26, objW * 0.84, objH * 0.44);
    ctx.fillRect(cx - objW * 0.38, yTop + objH * 0.68, objW * 0.30, objH * 0.32);
    ctx.fillRect(cx + objW * 0.08, yTop + objH * 0.68, objW * 0.30, objH * 0.32);
  }

  if (isRain) {
    ctx.strokeStyle = `rgba(210,225,255,${(0.24 + 0.16 * glareStr).toFixed(2)})`;
    ctx.lineWidth = 1;
    for (let i = 0; i < 80; i++) {
      const rx = ((i * 67 + frameIdx * 23) % w);
      const ry = ((i * 41 + frameIdx * 31) % h);
      ctx.beginPath();
      ctx.moveTo(rx, ry);
      ctx.lineTo(rx + 4, ry + 13);
      ctx.stroke();
    }
    if (frameIdx % 22 === 11) {
      ctx.strokeStyle = "#06080c";
      ctx.lineWidth = 14;
      ctx.beginPath();
      ctx.moveTo(w * 0.12, h * 0.82);
      ctx.lineTo(w * 0.88, h * 0.30);
      ctx.stroke();
    }
  }
}
