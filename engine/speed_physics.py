"""
IRC:73 / IRC:SP:84 Braking Physics & Holladay-Stiles Visibility-Bounded Speed Engine.

Computes:
  1. Stopping Sight Distance d_stop(v, mu, grade, vehicle_class)
  2. Live Effective Visible Distance D_vis(glare_index, weather, tier, lamp)
  3. Overdriving-Your-Headlights Index: OHI = d_stop / D_vis
  4. Clamped Advisory Speed: V_advisory = min(V_visibility, V_curve, V_posted)
     - Exact 1-decimal floats kept for benchmark JSON logs
     - Conservative floor to nearest 5 km/h for driver HUD & audio cues
  5. Fail-safe UNASSESSABLE state (occluded/blurred camera or stale/low-accuracy live GPS)
  6. Asymmetric glare smoothing (fast attack alpha=0.65, slow decay tau=2.5s) & OHI hysteresis
"""

from __future__ import annotations
import math
from dataclasses import dataclass, asdict
from typing import Literal, Optional

VehicleClass = Literal["car", "heavy_truck_bus", "two_wheeler"]
WeatherMode = Literal["dry", "light_rain", "heavy_rain", "dense_fog"]
SensorTier = Literal["tier1_phone_rgb", "tier2_nir_850nm"]

GRAVITY = 9.81

VEHICLE_PROFILES = {
    "car": {
        "label": "Passenger Car / Cab",
        "reaction_time_s": 2.0,
        "brake_efficiency": 1.00,
        "low_beam_reach_m": 58.0,
        "eye_height_m": 1.20,
    },
    "heavy_truck_bus": {
        "label": "Heavy Truck / Overnight Bus",
        "reaction_time_s": 2.4,     # Includes pneumatic air-brake actuation lag (~0.4s)
        "brake_efficiency": 0.76,   # Loaded Indian HCV deceleration factor
        "low_beam_reach_m": 65.0,
        "eye_height_m": 2.10,
    },
    "two_wheeler": {
        "label": "Two-Wheeler",
        "reaction_time_s": 1.8,
        "brake_efficiency": 0.85,
        "low_beam_reach_m": 42.0,
        "eye_height_m": 1.35,
    },
}

WEATHER_FRICTION = {
    "dry": 0.36,
    "light_rain": 0.27,
    "heavy_rain": 0.22,
    "dense_fog": 0.28,
}

WEATHER_VIS_ATTEN = {
    "dry": 1.00,
    "light_rain": 0.80,
    "heavy_rain": 0.52,
    "dense_fog": 0.38,
}


@dataclass
class SpeedSafetyState:
    speed_kmh: Optional[float]
    vehicle_class: str
    weather: str
    sensor_tier: str
    glare_index: float
    veiling_luminance_cd_m2: float
    effective_visibility_m: Optional[float]
    stopping_distance_m: Optional[float]
    ohi: Optional[float]
    v_visibility_kmh: Optional[float]
    v_curve_kmh: Optional[float]
    posted_speed_limit_kmh: Optional[float]
    safe_speed_kmh: Optional[float]         # Exact 1-decimal V_advisory = min(V_vis, V_curve, V_posted)
    hud_advisory_speed_kmh: Optional[int]   # Floored to nearest 5 km/h for driver HUD & voice
    clamped_by_posted: bool
    blind_gap_m: Optional[float]
    risk_level: str                         # SAFE | CAUTION | BLIND_OVERSPEED | GLARE_BLACKOUT | UNASSESSABLE
    vision_status: str                      # NOMINAL | ASSISTED_GLARE | DEGRADED_BLACKOUT | UNASSESSABLE
    unassessable_reason: Optional[str]
    advisory_message: str
    road_roughness_index: float = 0.0       # 0.0 (smooth asphalt) .. 1.0 (severe potholes/gravel, IMU proxy)
    effective_mu: float = 0.36              # Dynamic tire-road friction after vehicle & roughness derating
    iri_proxy_m_per_km: float = 1.5         # Indicative IMU roughness proxy (not Class-1 laser profilometer)
    pavement_condition: str = "SMOOTH"      # SMOOTH | PATCHED_RURAL | SEVERE_ROUGH
    reaction_time_s: float = 2.0            # Effective perception-reaction time (IRC base + optional circadian envelope)
    circadian_delta_s: float = 0.0          # Added night circadian / long-drive fatigue margin (s)
    circadian_status: str = "NOMINAL"       # NOMINAL | LATE_NIGHT | CIRCADIAN_TROUGH_01_05

    def to_dict(self) -> dict:
        return asdict(self)


def compute_circadian_reaction_delta(
    circadian_fatigue_mode: bool = False,
    local_hour: Optional[int] = None,
    session_drive_minutes: float = 0.0,
) -> tuple[float, str]:
    """
    Human-factors circadian trough (00:00-05:59 AM) and continuous night-drive fatigue
    reaction-time envelope (Dinges; Dawson & Reid; NHTSA; RBG Labs driver-fatigue literature).
    Zero face camera / zero PII: uses only local clock hour and session duration when enabled.
    Returns: (delta_tr_seconds, circadian_status)
    """
    if not circadian_fatigue_mode:
        return 0.0, "NOMINAL"

    hour_delta = 0.0
    status = "NOMINAL"
    if isinstance(local_hour, int) and not isinstance(local_hour, bool) and 0 <= local_hour <= 23:
        if 1 <= local_hour <= 4:
            hour_delta = 0.50
            status = "CIRCADIAN_TROUGH_01_05"
        elif local_hour in (0, 5):
            hour_delta = 0.25
            status = "CIRCADIAN_TROUGH_01_05"
        elif local_hour in (22, 23):
            hour_delta = 0.15
            status = "LATE_NIGHT"

    mins = (
        max(0.0, float(session_drive_minutes))
        if isinstance(session_drive_minutes, (int, float))
        and not isinstance(session_drive_minutes, bool)
        and math.isfinite(session_drive_minutes)
        else 0.0
    )
    session_delta = min(0.30, max(0.0, (mins - 120.0) / 400.0)) if mins > 120.0 else 0.0
    if session_delta > 0.0 and status == "NOMINAL":
        status = "LATE_NIGHT"

    total_delta = round(min(0.80, hour_delta + session_delta), 2)
    return total_delta, status


def sanitize_roughness_index(road_roughness_index: Optional[float]) -> float:
    if (
        road_roughness_index is None
        or not isinstance(road_roughness_index, (int, float))
        or isinstance(road_roughness_index, bool)
        or not math.isfinite(road_roughness_index)
    ):
        return 0.0
    return max(0.0, min(1.0, float(road_roughness_index)))


def compute_effective_mu(
    vehicle_class: VehicleClass = "car",
    weather: WeatherMode = "dry",
    grade_fraction: float = 0.0,
    road_roughness_index: float = 0.0,
) -> tuple[float, float, str]:
    """
    Computes effective tire-road braking friction after vehicle brake efficiency,
    road grade, and IMU-derived pavement roughness derating (dynamic wheel-load loss
    over corrugated rural tarmac/potholes; up to 28% friction penalty at r=1.0).
    Returns: (mu_eff, iri_proxy_m_per_km, pavement_condition)
    """
    r = sanitize_roughness_index(road_roughness_index)
    profile = VEHICLE_PROFILES.get(vehicle_class, VEHICLE_PROFILES["car"])
    mu_base = WEATHER_FRICTION.get(weather, 0.36)
    roughness_factor = max(0.72, 1.0 - 0.28 * r)
    mu_eff = max(0.12, mu_base * profile["brake_efficiency"] * roughness_factor + grade_fraction)
    iri_proxy = round(1.5 + 7.5 * r, 1)
    if r >= 0.55:
        cond = "SEVERE_ROUGH"
    elif r >= 0.25:
        cond = "PATCHED_RURAL"
    else:
        cond = "SMOOTH"
    return round(mu_eff, 3), iri_proxy, cond


def classify_compound_near_miss(
    ohi: Optional[float],
    harsh_brake_g: Optional[float],
    road_roughness_index: float = 0.0,
) -> Optional[str]:
    """
    Proactive near-miss classifier combining visibility overdriving (OHI > 1.15),
    longitudinal emergency braking (>= 0.40g), and rough rural pavement (>= 0.45).
    """
    if (
        ohi is None
        or harsh_brake_g is None
        or not isinstance(ohi, (int, float))
        or not isinstance(harsh_brake_g, (int, float))
        or isinstance(ohi, bool)
        or isinstance(harsh_brake_g, bool)
        or not math.isfinite(ohi)
        or not math.isfinite(harsh_brake_g)
    ):
        return None
    if ohi > 1.15 and harsh_brake_g >= 0.40:
        r = sanitize_roughness_index(road_roughness_index)
        return "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE" if r >= 0.45 else "NEAR_MISS_GLARE_HARSH_BRAKE"
    return None


def floor_to_5_kmh(speed_kmh: float) -> int:
    """Round down without raising a low advisory to a minimum speed."""
    return max(0, math.floor(speed_kmh / 5.0) * 5)


def compute_stopping_distance_m(
    speed_kmh: float,
    vehicle_class: VehicleClass = "car",
    weather: WeatherMode = "dry",
    grade_fraction: float = 0.0,
    road_roughness_index: float = 0.0,
    reaction_time_delta_s: float = 0.0,
) -> float:
    """
    IRC stopping distance equation with dynamic pavement-roughness friction derating
    and optional circadian reaction-time envelope:
      d_stop = v * (t_r + delta_tr) + v^2 / (2 * g * mu_eff)
    """
    v_ms = max(0.0, speed_kmh) / 3.6
    profile = VEHICLE_PROFILES.get(vehicle_class, VEHICLE_PROFILES["car"])
    mu_eff, _, _ = compute_effective_mu(vehicle_class, weather, grade_fraction, road_roughness_index)
    t_r = profile["reaction_time_s"] + max(0.0, min(0.80, float(reaction_time_delta_s)))
    return v_ms * t_r + (v_ms * v_ms) / (2.0 * GRAVITY * mu_eff)


def compute_visibility_speed_kmh(
    visible_distance_m: float,
    vehicle_class: VehicleClass = "car",
    weather: WeatherMode = "dry",
    grade_fraction: float = 0.0,
    road_roughness_index: float = 0.0,
    reaction_time_delta_s: float = 0.0,
) -> float:
    """Analytically solves d_stop(v) = D_vis for v >= 0."""
    profile = VEHICLE_PROFILES.get(vehicle_class, VEHICLE_PROFILES["car"])
    mu_eff, _, _ = compute_effective_mu(vehicle_class, weather, grade_fraction, road_roughness_index)
    a = GRAVITY * mu_eff
    t_r = profile["reaction_time_s"] + max(0.0, min(0.80, float(reaction_time_delta_s)))
    d = max(0.0, visible_distance_m)

    v_ms = a * (-t_r + math.sqrt(t_r * t_r + (2.0 * d) / a))
    return math.floor(min(100.0, v_ms * 3.6) * 10) / 10


def compute_curve_speed_kmh(
    curve_radius_m: Optional[float],
    weather: WeatherMode = "dry",
    road_roughness_index: float = 0.0,
) -> Optional[float]:
    if curve_radius_m is None or curve_radius_m <= 0.0:
        return None
    r = sanitize_roughness_index(road_roughness_index)
    f_lat = (0.15 if weather == "dry" else 0.11) * max(0.75, 1.0 - 0.25 * r)
    limit = math.sqrt(127.0 * curve_radius_m * (0.05 + f_lat))
    return math.floor(min(100.0, limit) * 10) / 10


def compute_safe_speed_kmh(
    visible_distance_m: float,
    vehicle_class: VehicleClass = "car",
    weather: WeatherMode = "dry",
    grade_fraction: float = 0.0,
    curve_radius_m: Optional[float] = None,
    posted_speed_limit_kmh: Optional[float] = None,
    road_roughness_index: float = 0.0,
    reaction_time_delta_s: float = 0.0,
) -> tuple[float, float, Optional[float], bool]:
    """
    Computes V_advisory = min(V_visibility, V_curve, V_posted), ignoring None.
    NIVIS never recommends a speed above posted_speed_limit_kmh.
    Returns: (v_advisory, v_visibility, v_curve, clamped_by_posted)
    """
    v_vis = compute_visibility_speed_kmh(
        visible_distance_m, vehicle_class, weather, grade_fraction, road_roughness_index, reaction_time_delta_s
    )
    v_curve = compute_curve_speed_kmh(curve_radius_m, weather, road_roughness_index)
    candidates = [v_vis]
    if v_curve is not None:
        candidates.append(v_curve)
    if posted_speed_limit_kmh is not None and posted_speed_limit_kmh > 0:
        candidates.append(float(posted_speed_limit_kmh))

    v_advisory = math.floor(min(candidates) * 10) / 10
    clamped_by_posted = bool(
        posted_speed_limit_kmh is not None
        and posted_speed_limit_kmh > 0
        and (v_curve is None or posted_speed_limit_kmh <= v_curve)
        and v_vis > posted_speed_limit_kmh
    )
    return v_advisory, v_vis, v_curve, clamped_by_posted


def compute_effective_visibility_m(
    glare_index: float,
    road_contrast: float,
    vehicle_class: VehicleClass = "car",
    weather: WeatherMode = "dry",
    sensor_tier: SensorTier = "tier1_phone_rgb",
    lighting_regime: str = "night_glare",
    oncoming_lamp_type: str = "white_led",
) -> tuple[float, float, str]:
    profile = VEHICLE_PROFILES.get(vehicle_class, VEHICLE_PROFILES["car"])
    base_reach = profile["low_beam_reach_m"]
    weather_factor = WEATHER_VIS_ATTEN.get(weather, 1.0)

    if lighting_regime == "daytime":
        d_vis = 140.0 * weather_factor
        return round(d_vis, 1), 0.5, "NOMINAL"

    g = max(0.0, min(1.0, glare_index))
    d_vis_visible = base_reach * weather_factor * (1.0 - 0.64 * g)

    if sensor_tier == "tier2_nir_850nm":
        # Low-cost external IP65 12W 850nm pod realistic illumination envelope: 35 to 55 m
        # Vehicle still retains its legal low-beam headlights, so effective D_vis = max(visible, NIR pod)
        nir_reach = 55.0
        if oncoming_lamp_type == "white_led":
            effective_glare = g * 0.06
        elif oncoming_lamp_type == "halogen":
            effective_glare = g * 0.48
        else:
            effective_glare = g * 0.05
        nir_weather = min(1.0, weather_factor * 1.06)
        d_vis_nir = nir_reach * nir_weather * (1.0 - 0.56 * effective_glare)
        d_vis = max(d_vis_visible, d_vis_nir)
    else:
        effective_glare = g
        d_vis = d_vis_visible

    d_vis = max(14.0, min(140.0, d_vis))
    veiling_lv = round(10.0 * (effective_glare ** 1.6) * 4.5, 2)

    if d_vis < 24.0 or effective_glare > 0.78:
        vision_status = "DEGRADED_BLACKOUT"
    elif effective_glare > 0.30:
        vision_status = "ASSISTED_GLARE"
    else:
        vision_status = "NOMINAL"

    return round(d_vis, 1), veiling_lv, vision_status


def evaluate_speed_safety(
    speed_kmh: Optional[float],
    glare_index: float,
    road_contrast: float,
    vehicle_class: VehicleClass = "car",
    weather: WeatherMode = "dry",
    sensor_tier: SensorTier = "tier1_phone_rgb",
    lighting_regime: str = "night_glare",
    oncoming_lamp_type: str = "white_led",
    grade_fraction: float = 0.0,
    curve_radius_m: Optional[float] = None,
    posted_speed_limit_kmh: Optional[float] = None,
    camera_unassessable_reason: Optional[str] = None,
    live_gps_mode: bool = False,
    gps_age_s: Optional[float] = None,
    gps_accuracy_m: Optional[float] = None,
    road_roughness_index: float = 0.0,
    circadian_fatigue_mode: bool = False,
    local_hour: Optional[int] = None,
    session_drive_minutes: float = 0.0,
) -> SpeedSafetyState:
    r_idx = sanitize_roughness_index(road_roughness_index)
    mu_eff, iri_proxy, pavement_cond = compute_effective_mu(
        vehicle_class, weather,
        grade_fraction if isinstance(grade_fraction, (int, float)) and not isinstance(grade_fraction, bool) and math.isfinite(grade_fraction) else 0.0,
        r_idx,
    )
    circ_delta_s, circ_status = compute_circadian_reaction_delta(
        circadian_fatigue_mode=circadian_fatigue_mode,
        local_hour=local_hour,
        session_drive_minutes=session_drive_minutes,
    )
    base_tr = VEHICLE_PROFILES.get(vehicle_class, VEHICLE_PROFILES["car"])["reaction_time_s"]
    eff_tr = round(base_tr + circ_delta_s, 2)
    # Sanitize optional numeric bounds so non-finite or non-positive values never leak NaN/Inf
    if posted_speed_limit_kmh is not None and (
        not isinstance(posted_speed_limit_kmh, (int, float))
        or isinstance(posted_speed_limit_kmh, bool)
        or not math.isfinite(posted_speed_limit_kmh)
        or posted_speed_limit_kmh <= 0.0
    ):
        posted_speed_limit_kmh = None
    if curve_radius_m is not None and (
        not isinstance(curve_radius_m, (int, float))
        or isinstance(curve_radius_m, bool)
        or not math.isfinite(curve_radius_m)
        or curve_radius_m <= 0.0
    ):
        curve_radius_m = None
    if not isinstance(road_contrast, (int, float)) or isinstance(road_contrast, bool) or not math.isfinite(road_contrast):
        road_contrast = 0.0
    if not isinstance(grade_fraction, (int, float)) or isinstance(grade_fraction, bool) or not math.isfinite(grade_fraction):
        grade_fraction = 0.0

    # 1. Fail-Safe UNASSESSABLE Gate (camera occlusion/blur, missing/non-finite/negative speed or glare, or invalid/stale live GPS)
    unassessable_reason = camera_unassessable_reason
    glare_finite = isinstance(glare_index, (int, float)) and not isinstance(glare_index, bool) and math.isfinite(glare_index)
    safe_glare = round(max(0.0, min(1.0, float(glare_index))), 3) if glare_finite else 0.0
    speed_valid = isinstance(speed_kmh, (int, float)) and not isinstance(speed_kmh, bool) and math.isfinite(speed_kmh)

    if unassessable_reason is None and not glare_finite:
        unassessable_reason = "Glare telemetry non-finite"
    if unassessable_reason is None and speed_kmh is None:
        unassessable_reason = "GPS speed signal missing" if live_gps_mode else "Speed telemetry missing"
    elif unassessable_reason is None and not speed_valid:
        unassessable_reason = "Speed telemetry non-finite"
    elif unassessable_reason is None and float(speed_kmh) < 0.0:
        unassessable_reason = f"Invalid negative speed ({float(speed_kmh):.1f} km/h)"

    if unassessable_reason is None and live_gps_mode:
        if (
            not isinstance(gps_age_s, (int, float))
            or isinstance(gps_age_s, bool)
            or not math.isfinite(gps_age_s)
            or gps_age_s < 0.0
            or gps_age_s > 3.0
        ):
            unassessable_reason = "GPS speed age invalid/stale"
        elif (
            not isinstance(gps_accuracy_m, (int, float))
            or isinstance(gps_accuracy_m, bool)
            or not math.isfinite(gps_accuracy_m)
            or gps_accuracy_m < 0.0
            or gps_accuracy_m > 25.0
        ):
            unassessable_reason = "GPS accuracy invalid/poor"

    if unassessable_reason is not None:
        return SpeedSafetyState(
            speed_kmh=round(float(speed_kmh), 1) if speed_valid else None,
            vehicle_class=vehicle_class,
            weather=weather,
            sensor_tier=sensor_tier,
            glare_index=safe_glare,
            veiling_luminance_cd_m2=0.0,
            effective_visibility_m=None,
            stopping_distance_m=None,
            ohi=None,
            v_visibility_kmh=None,
            v_curve_kmh=compute_curve_speed_kmh(curve_radius_m, weather, r_idx),
            posted_speed_limit_kmh=posted_speed_limit_kmh,
            safe_speed_kmh=None,
            hud_advisory_speed_kmh=None,
            clamped_by_posted=False,
            blind_gap_m=None,
            risk_level="UNASSESSABLE",
            vision_status="UNASSESSABLE",
            unassessable_reason=unassessable_reason,
            advisory_message=f"UNASSESSABLE: {unassessable_reason}. Drive cautiously and obey posted limits.",
            road_roughness_index=round(r_idx, 3),
            effective_mu=mu_eff,
            iri_proxy_m_per_km=iri_proxy,
            pavement_condition=pavement_cond,
            reaction_time_s=eff_tr,
            circadian_delta_s=circ_delta_s,
            circadian_status=circ_status,
        )

    speed_kmh = float(speed_kmh)
    glare_index = float(glare_index)
    d_vis, lv, vision_status = compute_effective_visibility_m(
        glare_index=glare_index,
        road_contrast=road_contrast,
        vehicle_class=vehicle_class,
        weather=weather,
        sensor_tier=sensor_tier,
        lighting_regime=lighting_regime,
        oncoming_lamp_type=oncoming_lamp_type,
    )
    d_stop = compute_stopping_distance_m(speed_kmh, vehicle_class, weather, grade_fraction, r_idx, circ_delta_s)
    v_advisory, v_vis, v_curve, clamped_by_posted = compute_safe_speed_kmh(
        visible_distance_m=d_vis,
        vehicle_class=vehicle_class,
        weather=weather,
        grade_fraction=grade_fraction,
        curve_radius_m=curve_radius_m,
        posted_speed_limit_kmh=posted_speed_limit_kmh,
        road_roughness_index=r_idx,
        reaction_time_delta_s=circ_delta_s,
    )
    hud_speed = floor_to_5_kmh(v_advisory)
    ohi = round(d_stop / max(1.0, d_vis), 2)
    blind_gap = round(max(0.0, d_stop - d_vis), 1)
    exceeds_posted = posted_speed_limit_kmh is not None and speed_kmh > posted_speed_limit_kmh

    if vision_status == "DEGRADED_BLACKOUT" and ohi > 1.0:
        risk_level = "GLARE_BLACKOUT"
        msg = f"Vision blocked ({d_vis:.0f} m): slow below {hud_speed} km/h now."
    elif ohi > 1.15:
        risk_level = "BLIND_OVERSPEED"
        msg = f"Outdriving visibility by {blind_gap:.0f} m: slow to {hud_speed} km/h."
    elif v_curve is not None and speed_kmh > v_curve and v_curve == v_advisory:
        risk_level = "CAUTION"
        msg = f"Curve speed exceeded. Advisory {hud_speed} km/h."
    elif exceeds_posted:
        risk_level = "CAUTION"
        msg = f"Posted limit exceeded. Advisory {hud_speed} km/h."
    elif ohi > 0.95:
        risk_level = "CAUTION"
        msg = f"Tight stopping margin: ease to {hud_speed} km/h."
    else:
        risk_level = "SAFE"
        if clamped_by_posted:
            msg = f"Visibility unobstructed (OHI {ohi:.2f}x), advisory clamped to posted limit {hud_speed} km/h."
        else:
            msg = f"Stopping distance ({d_stop:.0f} m) within visible range ({d_vis:.0f} m). Advisory: {hud_speed} km/h."

    return SpeedSafetyState(
        speed_kmh=round(speed_kmh, 1),
        vehicle_class=vehicle_class,
        weather=weather,
        sensor_tier=sensor_tier,
        glare_index=round(glare_index, 3),
        veiling_luminance_cd_m2=lv,
        effective_visibility_m=d_vis,
        stopping_distance_m=round(d_stop, 1),
        ohi=ohi,
        v_visibility_kmh=v_vis,
        v_curve_kmh=v_curve,
        posted_speed_limit_kmh=posted_speed_limit_kmh,
        safe_speed_kmh=v_advisory,
        hud_advisory_speed_kmh=hud_speed,
        clamped_by_posted=clamped_by_posted,
        blind_gap_m=blind_gap,
        risk_level=risk_level,
        vision_status=vision_status,
        unassessable_reason=None,
        advisory_message=msg,
        road_roughness_index=round(r_idx, 3),
        effective_mu=mu_eff,
        iri_proxy_m_per_km=iri_proxy,
        pavement_condition=pavement_cond,
        reaction_time_s=eff_tr,
        circadian_delta_s=circ_delta_s,
        circadian_status=circ_status,
    )


class GlareRecoveryAndHysteresis:
    """
    Asymmetric human dark-adaptation glare filter + OHI warning hysteresis + voice cooldown.
      - Fast attack: alpha = 0.65 when glare rises
      - Slow decay : tau = 2.5 s exponential recovery after oncoming glare passes
      - Hysteresis : enter warning when OHI > 1.15 sustained >= 1.0 s; clear below OHI < 0.95
      - Voice gate : 8.0 s minimum cooldown unless OHI jumps by > 0.4
    """

    def __init__(self, attack_alpha: float = 0.65, decay_tau_s: float = 2.5):
        self.attack_alpha = attack_alpha
        self.decay_tau_s = decay_tau_s
        self.smoothed_glare = 0.0
        self.warning_active = False
        self.high_ohi_elapsed_s = 0.0
        self.last_voice_time_s = -999.0
        self.last_voice_ohi = 0.0

    def reset(self):
        self.smoothed_glare = 0.0
        self.warning_active = False
        self.high_ohi_elapsed_s = 0.0
        self.last_voice_time_s = -999.0
        self.last_voice_ohi = 0.0

    def update_glare(self, raw_glare: float, dt_s: float) -> float:
        g = max(0.0, min(1.0, raw_glare))
        if g > self.smoothed_glare:
            self.smoothed_glare = self.attack_alpha * g + (1.0 - self.attack_alpha) * self.smoothed_glare
        else:
            decay = math.exp(-max(0.001, dt_s) / self.decay_tau_s)
            self.smoothed_glare = self.smoothed_glare * decay + g * (1.0 - decay)
        return round(self.smoothed_glare, 3)

    def update_hysteresis(self, ohi: Optional[float], dt_s: float, now_s: float) -> tuple[bool, bool]:
        """Returns (warning_active, should_trigger_voice)."""
        if ohi is None:
            self.high_ohi_elapsed_s = 0.0
            should_voice = (now_s - self.last_voice_time_s) >= 8.0
            if should_voice:
                self.last_voice_time_s = now_s
            return True, should_voice

        if ohi > 1.15:
            self.high_ohi_elapsed_s += max(0.0, dt_s)
            if self.high_ohi_elapsed_s >= 1.0:
                self.warning_active = True
        elif ohi < 0.95:
            self.high_ohi_elapsed_s = 0.0
            self.warning_active = False

        should_voice = False
        if self.warning_active:
            elapsed_voice = now_s - self.last_voice_time_s
            ohi_jump = ohi - self.last_voice_ohi
            if elapsed_voice >= 8.0 or ohi_jump > 0.4:
                should_voice = True
                self.last_voice_time_s = now_s
                self.last_voice_ohi = ohi

        return self.warning_active, should_voice
