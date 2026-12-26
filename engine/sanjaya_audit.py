"""
NHAI / State PWD / CoERS Sanjaya Crowdsourced Night-Visibility & Glare Blackspot Mapper.

Uses real Odisha NH-16 & untolled rural State Highway coordinates (Khurda, Balugaon,
Banpur, Ganjam, Puri-Konark, Cuttack-Athagarh) to demonstrate how 2 KB offline phone
logs from overnight buses/cabs/patrols aggregate into an actionable Sanjaya GeoJSON
infrastructure audit map.
"""

from __future__ import annotations
import json
import math
from datetime import datetime, timezone
from typing import Optional

from engine.speed_physics import compute_safe_speed_kmh, floor_to_5_kmh

SEEDED_DATA_SOURCE = "SEEDED_ILLUSTRATIVE_DEMO (not field-measured)"
ALLOWED_INPUT_MODES = ("sim", "video", "camera")
ALLOWED_COORDINATE_SOURCES = ("device_gps_unverified", "device_gps", "demo_fallback_khurda")
DEMO_FALLBACK_COORDS = (20.1825, 85.6168)
FALLBACK_COORD_TOLERANCE = 1e-6
PUBLIC_COORD_DECIMALS = 3
SPATIAL_DEDUP_RADIUS_M = 200.0
TEMPORAL_DEDUP_WINDOW_S = 60.0
CONSENSUS_SINGLE_PASS = "Single-Pass"
CONSENSUS_CONFIRMED = "Confirmed Blackspot"
CONSENSUS_SEEDED = "Seeded Illustrative"
EARTH_RADIUS_M = 6371000.0

# Seeded illustrative Odisha corridors (real corridor coordinates; visibility/OHI values are demo seeds, not field measurements)
ODISHA_NIGHT_CORRIDORS = [
    {
        "id": "OD-NH16-KHD-01",
        "name": "NH-16 Khurda–Jatni Undivided Transition",
        "road_type": "National Highway (Rural Fringe)",
        "district": "Khurda, Odisha",
        "lat": 20.1825,
        "lon": 85.6168,
        "avg_night_speed_kmh": 84,
        "measured_d_vis_m": 34,
        "peak_ohi": 2.48,
        "glare_events_per_night": 41,
        "dominant_hazard": "Severe oncoming 6000K LED high-beam glare + unauthorized median opening",
        "recommended_fix": "Median anti-glare screen (400m) + solar cat's-eye studs + 50 km/h night zone",
        "est_fix_cost_inr": 145000,
        "severity": "CRITICAL",
        "record_type": "seeded_illustrative",
        "is_seeded": True,
        "input_mode": "seeded",
        "coordinate_source": "corridor_reference_coords",
        "visibility_basis": "illustrative_seed",
        "data_source": SEEDED_DATA_SOURCE,
    },
    {
        "id": "OD-NH16-BLG-02",
        "name": "NH-16 Tangi–Balugaon Rural Market Stretch",
        "road_type": "National Highway (Rural Village Crossing)",
        "district": "Khurda, Odisha",
        "lat": 19.7542,
        "lon": 85.2064,
        "avg_night_speed_kmh": 88,
        "measured_d_vis_m": 39,
        "peak_ohi": 2.31,
        "glare_events_per_night": 36,
        "dominant_hazard": "Stray cattle on warm asphalt + parked unlit trucks near dhabas",
        "recommended_fix": "Solar high-mast lighting at village entry + paved truck lay-by + rumble strips",
        "est_fix_cost_inr": 210000,
        "severity": "CRITICAL",
        "record_type": "seeded_illustrative",
        "is_seeded": True,
        "input_mode": "seeded",
        "coordinate_source": "corridor_reference_coords",
        "visibility_basis": "illustrative_seed",
        "data_source": SEEDED_DATA_SOURCE,
    },
    {
        "id": "OD-NH16-RMB-03",
        "name": "NH-16 Barkul–Rambha Curve Corridor",
        "road_type": "National Highway (Curved Rural Stretch)",
        "district": "Ganjam, Odisha",
        "lat": 19.5174,
        "lon": 85.0956,
        "avg_night_speed_kmh": 79,
        "measured_d_vis_m": 31,
        "peak_ohi": 2.18,
        "glare_events_per_night": 29,
        "dominant_hazard": "Blind horizontal curve + blinding truck glare + dead retroreflective chevrons",
        "recommended_fix": "Replace 18 Class-XI retroreflective chevron boards + curve solar blinkers",
        "est_fix_cost_inr": 68000,
        "severity": "HIGH",
        "record_type": "seeded_illustrative",
        "is_seeded": True,
        "input_mode": "seeded",
        "coordinate_source": "corridor_reference_coords",
        "visibility_basis": "illustrative_seed",
        "data_source": SEEDED_DATA_SOURCE,
    },
    {
        "id": "OD-SH13-PRK-04",
        "name": "SH-13 Puri–Konark Unlit Rural Coastal Road",
        "road_type": "Untolled Rural 2-Lane State Highway",
        "district": "Puri, Odisha",
        "lat": 19.8620,
        "lon": 85.9815,
        "avg_night_speed_kmh": 74,
        "measured_d_vis_m": 36,
        "peak_ohi": 1.89,
        "glare_events_per_night": 24,
        "dominant_hazard": "Pitch-black zero-streetlight 2-lane road + cyclists & pedestrians in dark clothing",
        "recommended_fix": "Retroreflective edge delineators + village gateway solar lights (300m)",
        "est_fix_cost_inr": 92000,
        "severity": "HIGH",
        "record_type": "seeded_illustrative",
        "is_seeded": True,
        "input_mode": "seeded",
        "coordinate_source": "corridor_reference_coords",
        "visibility_basis": "illustrative_seed",
        "data_source": SEEDED_DATA_SOURCE,
    },
    {
        "id": "OD-MDR-ATG-05",
        "name": "Cuttack–Athagarh Rural 2-Lane Undivided Road",
        "road_type": "Untolled Major District Road (Rural)",
        "district": "Cuttack, Odisha",
        "lat": 20.5284,
        "lon": 85.6231,
        "avg_night_speed_kmh": 68,
        "measured_d_vis_m": 28,
        "peak_ohi": 1.96,
        "glare_events_per_night": 19,
        "dominant_hazard": "Unlit agricultural tractor-trolleys + narrow shoulder + monsoon mist",
        "recommended_fix": "Mandatory retroreflective tape drive at mandis + 45 km/h rural curve advisory",
        "est_fix_cost_inr": 38000,
        "severity": "HIGH",
        "record_type": "seeded_illustrative",
        "is_seeded": True,
        "input_mode": "seeded",
        "coordinate_source": "corridor_reference_coords",
        "visibility_basis": "illustrative_seed",
        "data_source": SEEDED_DATA_SOURCE,
    },
    {
        "id": "OD-NH16-MNG-06",
        "name": "NH-16 Manguli–Chhatia Freight Corridor",
        "road_type": "National Highway (Overnight Freight Belt)",
        "district": "Cuttack, Odisha",
        "lat": 20.5812,
        "lon": 85.9862,
        "avg_night_speed_kmh": 82,
        "measured_d_vis_m": 44,
        "peak_ohi": 1.62,
        "glare_events_per_night": 27,
        "dominant_hazard": "High-speed overnight sleeper buses + halogen/LED mixed glare on wet tar",
        "recommended_fix": "Anti-glare median bushes/screens + overnight OSRTC/fleet OHI audit",
        "est_fix_cost_inr": 115000,
        "severity": "MODERATE",
        "record_type": "seeded_illustrative",
        "is_seeded": True,
        "input_mode": "seeded",
        "coordinate_source": "corridor_reference_coords",
        "visibility_basis": "illustrative_seed",
        "data_source": SEEDED_DATA_SOURCE,
    },
]


def build_session_provenance(
    raw_input_mode: object,
    raw_coordinate_source: object,
    has_valid_coords: bool,
    has_visibility: bool,
    is_exact_fallback_coords: bool = False,
) -> dict:
    """
    Validates client-supplied session provenance fields against allowed values
    and assigns explicit, conservative labels. Session logs are never labeled
    as validated field measurements.
    """
    mode = raw_input_mode if isinstance(raw_input_mode, str) and raw_input_mode in ALLOWED_INPUT_MODES else "unknown"
    claimed_coord_src = (
        raw_coordinate_source
        if isinstance(raw_coordinate_source, str) and raw_coordinate_source in ALLOWED_COORDINATE_SOURCES
        else None
    )

    if not has_valid_coords:
        coord_src = "demo_fallback_khurda"
    elif claimed_coord_src == "demo_fallback_khurda":
        coord_src = "demo_fallback_khurda" if is_exact_fallback_coords else "client_supplied_unverified"
    elif mode == "camera" and claimed_coord_src in ("device_gps_unverified", "device_gps"):
        coord_src = "device_gps_unverified"
    elif claimed_coord_src in ("device_gps_unverified", "device_gps"):
        # Reject device GPS claim outside live camera mode
        coord_src = "client_supplied_unverified"
    else:
        coord_src = "client_supplied_unverified" if mode in ("sim", "video", "camera") else "unspecified"

    visibility_basis = "modelled_estimate" if has_visibility else "unassessable"

    if mode == "sim":
        record_type = "session_logged_simulation"
        road_type = "Controlled Simulation Scenario (Session Log)"
        data_source = "SESSION_LOG_SIMULATION (synthetic scenario, modelled D_vis; not field-measured)"
    elif mode == "video":
        record_type = "session_logged_video"
        road_type = "Uploaded Video Session Log (Unverified)"
        data_source = "SESSION_LOG_UPLOADED_VIDEO (modelled D_vis; not field-measured)"
    elif mode == "camera":
        record_type = "session_logged_live_camera"
        road_type = "Live Camera Session Log (Unverified)"
        data_source = "SESSION_LOG_LIVE_CAMERA (unverified session log, modelled D_vis; not validated field measurement)"
    else:
        record_type = "session_logged_unspecified"
        road_type = "Session Log (Unspecified Source)"
        data_source = "SESSION_LOG_UNSPECIFIED (legacy/unclassified client payload; not field-measured)"

    return {
        "record_type": record_type,
        "is_seeded": False,
        "input_mode": mode,
        "coordinate_source": coord_src,
        "visibility_basis": visibility_basis,
        "road_type": road_type,
        "data_source": data_source,
    }


def _is_valid_lat_lon(lat: object, lon: object) -> bool:
    if isinstance(lat, bool) or isinstance(lon, bool):
        return False
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return False
    try:
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return False
        return math.isfinite(lat) and math.isfinite(lon)
    except (TypeError, ValueError, OverflowError):
        return False


def is_exact_fallback_coords(lat: object, lon: object, tolerance: float = FALLBACK_COORD_TOLERANCE) -> bool:
    if not _is_valid_lat_lon(lat, lon):
        return False
    return (
        abs(float(lat) - DEMO_FALLBACK_COORDS[0]) <= tolerance
        and abs(float(lon) - DEMO_FALLBACK_COORDS[1]) <= tolerance
    )


def haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two WGS-84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    sin_dphi = math.sin(dphi / 2.0)
    sin_dlambda = math.sin(dlambda / 2.0)
    a = sin_dphi * sin_dphi + math.cos(phi1) * math.cos(phi2) * sin_dlambda * sin_dlambda
    a = min(1.0, max(0.0, a))
    return 2.0 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def is_qualifying_live_gps_observation(
    record_type: object,
    coordinate_source: object,
    gps_consent: bool,
) -> bool:
    """Only consented, live-camera GPS observations can participate in two-pass confirmation."""
    return (
        record_type == "session_logged_live_camera"
        and coordinate_source == "device_gps_unverified"
        and gps_consent is True
    )


def evaluate_consensus_status(qualifying_pass_count: int) -> tuple[str, str]:
    """
    Conservative two-pass consensus labeling:
      - Fewer than 2 separated live-GPS passes -> Single-Pass
      - 2+ separated live-GPS passes within 200 m -> Confirmed Blackspot
    """
    if qualifying_pass_count >= 2:
        return CONSENSUS_CONFIRMED, "two_or_more_separated_live_gps_passes"
    return CONSENSUS_SINGLE_PASS, "single_observation"


def build_sanjaya_geojson(extra_events: list[dict] | None = None) -> dict:
    """
    Exports a CoERS Sanjaya / MoRTH GIS-compatible GeoJSON FeatureCollection
    combining seeded illustrative Odisha corridors with session-logged events.
    """
    features = []
    all_points = list(ODISHA_NIGHT_CORRIDORS)
    if extra_events:
        all_points.extend(extra_events)

    for pt in all_points:
        lat = pt.get("lat")
        lon = pt.get("lon")
        geometry = {"type": "Point", "coordinates": [lon, lat]} if _is_valid_lat_lon(lat, lon) else None

        is_seeded = bool(pt.get("is_seeded", False))
        record_type = pt.get("record_type") or (
            "seeded_illustrative" if is_seeded else "session_logged_unspecified"
        )
        visibility_basis = pt.get("visibility_basis") or (
            "illustrative_seed"
            if is_seeded
            else ("modelled_estimate" if pt.get("measured_d_vis_m") is not None else "unassessable")
        )
        data_source = pt.get("data_source") or (
            SEEDED_DATA_SOURCE
            if is_seeded
            else "SESSION_LOG_UNSPECIFIED (legacy/unclassified client payload; not field-measured)"
        )
        consensus_status = pt.get("consensus_status") or (
            CONSENSUS_SEEDED if is_seeded else CONSENSUS_SINGLE_PASS
        )
        pass_count = pt.get("pass_count", 0 if is_seeded else 1)
        confirmation_basis = pt.get("confirmation_basis") or (
            "illustrative_seed" if is_seeded else "single_observation"
        )

        features.append(
            {
                "type": "Feature",
                "geometry": geometry,
                "properties": {
                    "hotspot_id": pt["id"],
                    "corridor_name": pt["name"],
                    "road_type": pt["road_type"],
                    "district": pt["district"],
                    "avg_night_speed_kmh": pt["avg_night_speed_kmh"],
                    "measured_visibility_m": pt["measured_d_vis_m"],
                    "peak_ohi": pt["peak_ohi"],
                    "glare_events_per_night": pt["glare_events_per_night"],
                    "dominant_hazard": pt["dominant_hazard"],
                    "recommended_low_cost_fix": pt["recommended_fix"],
                    "estimated_fix_cost_inr": pt["est_fix_cost_inr"],
                    "severity": pt["severity"],
                    "record_type": record_type,
                    "is_seeded": is_seeded,
                    "input_mode": pt.get("input_mode", "seeded" if is_seeded else "unknown"),
                    "coordinate_source": pt.get("coordinate_source", "corridor_reference_coords" if is_seeded else "unspecified"),
                    "coordinate_precision": pt.get("coordinate_precision", "corridor_reference" if is_seeded else "unspecified"),
                    "visibility_basis": visibility_basis,
                    "gps_accuracy_m": pt.get("gps_accuracy_m"),
                    "consensus_status": consensus_status,
                    "pass_count": pass_count,
                    "confirmation_basis": confirmation_basis,
                    "first_observed_utc": pt.get("first_observed_utc"),
                    "last_observed_utc": pt.get("last_observed_utc"),
                    "pavement_roughness_index": pt.get("pavement_roughness_index"),
                    "iri_proxy_m_per_km": pt.get("iri_proxy_m_per_km"),
                    "harsh_brake_g": pt.get("harsh_brake_g"),
                    "near_miss_type": pt.get("near_miss_type"),
                    "proactive_near_miss": bool(pt.get("proactive_near_miss", False)),
                    "data_source": data_source,
                    "exported_at_utc": datetime.now(timezone.utc).isoformat(),
                },
            }
        )

    return {
        "type": "FeatureCollection",
        "name": "NIVIS_Odisha_Night_Glare_Audit_Sanjaya",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": features,
    }


def export_sanjaya_geojson(filepath: str, extra_events: list[dict] | None = None) -> str:
    payload = build_sanjaya_geojson(extra_events)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    return filepath


# ---------------------------------------------------------------------------
# Nilsson-Elvik Speed-Risk Model & CoERS DDHI District Budget Optimizer
# ---------------------------------------------------------------------------

NILSSON_FATAL_EXPONENT_RURAL = 4.1   # Elvik (2009/2013) rural highway fatal crash power exponent
NILSSON_SERIOUS_EXPONENT_RURAL = 2.6 # Elvik (2009/2013) serious injury crash power exponent
DDHI_METHODOLOGY_DISCLAIMER = (
    "Indicative epidemiological speed-risk reduction (Nilsson-Elvik rural power model n=4.1; "
    "Wramborg/Rosen-Sander VRU survival curve) assuming driver speed compliance; seeded Odisha "
    "corridors are illustrative planning figures until field-validated via CoERS Sanjaya."
)


def vru_fatality_prob_pct(speed_kmh: float) -> float:
    """Wramborg (2005) / Rosen & Sander (2009) pedestrian/VRU impact fatality probability (%)."""
    v = max(0.0, min(160.0, float(speed_kmh)))
    prob = 100.0 / (1.0 + math.exp(-0.12 * (v - 45.0)))
    return round(prob, 1)


def compute_nilsson_elvik_risk(v_driven_kmh: Optional[float], v_target_kmh: Optional[float]) -> dict:
    """
    Computes indicative kinetic impact energy drop, Nilsson-Elvik fatal/serious risk
    reductions, and Wramborg VRU fatality probability shift for speed reduction v_driven -> v_target.
    """
    if (
        v_driven_kmh is None
        or v_target_kmh is None
        or not math.isfinite(v_driven_kmh)
        or not math.isfinite(v_target_kmh)
        or v_driven_kmh <= 0.0
    ):
        return {
            "kinetic_energy_drop_pct": 0.0,
            "indicative_fatal_risk_drop_pct": 0.0,
            "indicative_serious_risk_drop_pct": 0.0,
            "vru_fatality_before_pct": None,
            "vru_fatality_after_pct": None,
        }
    v1 = float(v_driven_kmh)
    v2 = max(0.0, min(v1, float(v_target_kmh)))
    ratio = v2 / v1
    ke_drop = round(max(0.0, (1.0 - ratio ** 2) * 100.0), 1)
    fatal_drop = round(max(0.0, (1.0 - ratio ** NILSSON_FATAL_EXPONENT_RURAL) * 100.0), 1)
    serious_drop = round(max(0.0, (1.0 - ratio ** NILSSON_SERIOUS_EXPONENT_RURAL) * 100.0), 1)
    return {
        "kinetic_energy_drop_pct": ke_drop,
        "indicative_fatal_risk_drop_pct": fatal_drop,
        "indicative_serious_risk_drop_pct": serious_drop,
        "vru_fatality_before_pct": vru_fatality_prob_pct(v1),
        "vru_fatality_after_pct": vru_fatality_prob_pct(v2),
    }


def optimize_ddhi_budget(corridors: list[dict], budget_inr: int = 500000) -> dict:
    """
    Automated CoERS DDHI / DRSC District Budget Optimizer.

    Ranks rural corridors by indicative Nilsson-Elvik fatality-risk reduction weighted by
    OHI severity, night glare frequency, and proactive near-miss status, then solves an
    exact 0/1 knapsack (or greedy cost-effectiveness for >24 items) within `budget_inr`.
    """
    budget = max(0, int(budget_inr))
    scored: list[dict] = []

    for pt in corridors:
        cost = pt.get("est_fix_cost_inr")
        if not isinstance(cost, (int, float)) or isinstance(cost, bool) or not math.isfinite(cost) or cost <= 0:
            continue
        cost_int = int(round(cost))
        v_driven = pt.get("avg_night_speed_kmh")
        d_vis = pt.get("measured_d_vis_m")
        ohi = pt.get("peak_ohi")
        rough = pt.get("pavement_roughness_index") or 0.0
        glare_n = pt.get("glare_events_per_night") or 1
        proactive_nm = bool(pt.get("proactive_near_miss", False))

        if isinstance(d_vis, (int, float)) and math.isfinite(d_vis) and d_vis > 0:
            v_safe, _, _, _ = compute_safe_speed_kmh(
                visible_distance_m=float(d_vis),
                vehicle_class="car",
                weather="dry",
                posted_speed_limit_kmh=80.0,
                road_roughness_index=float(rough),
            )
        else:
            v_safe = 50.0

        risk = compute_nilsson_elvik_risk(
            float(v_driven) if isinstance(v_driven, (int, float)) and math.isfinite(v_driven) else None,
            v_safe,
        )
        ohi_val = float(ohi) if isinstance(ohi, (int, float)) and math.isfinite(ohi) and ohi > 0 else 1.2
        glare_weight = max(1.0, math.log1p(max(1.0, float(glare_n))))
        nm_bonus = 1.35 if proactive_nm else 1.0
        fatal_frac = max(0.05, risk["indicative_fatal_risk_drop_pct"] / 100.0)
        priority_score = round(ohi_val * fatal_frac * glare_weight * nm_bonus, 3)
        impact_per_lakh = round(priority_score / (cost_int / 100000.0), 3)

        scored.append(
            {
                "id": pt.get("id", "UNKNOWN"),
                "name": pt.get("name", "Unnamed corridor"),
                "district": pt.get("district", "Odisha"),
                "road_type": pt.get("road_type", "Rural Highway"),
                "is_seeded": bool(pt.get("is_seeded", False)),
                "proactive_near_miss": proactive_nm,
                "near_miss_type": pt.get("near_miss_type"),
                "est_fix_cost_inr": cost_int,
                "peak_ohi": round(ohi_val, 2),
                "v_driven_kmh": round(float(v_driven), 1) if isinstance(v_driven, (int, float)) and math.isfinite(v_driven) else None,
                "v_safe_target_kmh": v_safe,
                "kinetic_energy_drop_pct": risk["kinetic_energy_drop_pct"],
                "indicative_fatal_risk_drop_pct": risk["indicative_fatal_risk_drop_pct"],
                "indicative_serious_risk_drop_pct": risk["indicative_serious_risk_drop_pct"],
                "vru_fatality_before_pct": risk["vru_fatality_before_pct"],
                "vru_fatality_after_pct": risk["vru_fatality_after_pct"],
                "priority_score": priority_score,
                "impact_per_lakh": impact_per_lakh,
                "recommended_fix": pt.get("recommended_fix", "Low-cost night visibility fix"),
            }
        )

    # Exact 0/1 knapsack in units of INR 5,000 when <= 24 candidates, else greedy by impact_per_lakh
    selected_idx: set[int] = set()
    if len(scored) <= 24 and budget > 0:
        unit = 5000
        cap = budget // unit
        n = len(scored)
        if cap <= 10000:
            dp = [0.0] * (cap + 1)
            keep = [[False] * (cap + 1) for _ in range(n)]
            for i, item in enumerate(scored):
                w = max(1, (item["est_fix_cost_inr"] + unit - 1) // unit)
                val = item["priority_score"]
                if w > cap:
                    continue
                for c in range(cap, w - 1, -1):
                    cand = dp[c - w] + val
                    if cand > dp[c] + 1e-9:
                        dp[c] = cand
                        keep[i][c] = True
            rem_c = cap
            for i in range(n - 1, -1, -1):
                if keep[i][rem_c]:
                    selected_idx.add(i)
                    rem_c -= max(1, (scored[i]["est_fix_cost_inr"] + unit - 1) // unit)
        else:
            order = sorted(range(n), key=lambda i: scored[i]["impact_per_lakh"], reverse=True)
            spent = 0
            for i in order:
                if spent + scored[i]["est_fix_cost_inr"] <= budget:
                    selected_idx.add(i)
                    spent += scored[i]["est_fix_cost_inr"]
    else:
        order = sorted(range(len(scored)), key=lambda i: scored[i]["impact_per_lakh"], reverse=True)
        spent = 0
        for i in order:
            if spent + scored[i]["est_fix_cost_inr"] <= budget:
                selected_idx.add(i)
                spent += scored[i]["est_fix_cost_inr"]

    selected = sorted([scored[i] for i in selected_idx], key=lambda x: x["impact_per_lakh"], reverse=True)
    deferred = sorted([scored[i] for i in range(len(scored)) if i not in selected_idx], key=lambda x: x["impact_per_lakh"], reverse=True)
    allocated = sum(x["est_fix_cost_inr"] for x in selected)
    avg_fatal = round(sum(x["indicative_fatal_risk_drop_pct"] for x in selected) / len(selected), 1) if selected else 0.0
    avg_ke = round(sum(x["kinetic_energy_drop_pct"] for x in selected) / len(selected), 1) if selected else 0.0

    return {
        "budget_inr": budget,
        "allocated_inr": allocated,
        "remaining_inr": max(0, budget - allocated),
        "utilization_pct": round((allocated / budget) * 100.0, 1) if budget > 0 else 0.0,
        "selected_corridors": selected,
        "deferred_corridors": deferred,
        "summary": {
            "selected_count": len(selected),
            "deferred_count": len(deferred),
            "total_candidates": len(scored),
            "total_priority_score": round(sum(x["priority_score"] for x in selected), 3),
            "avg_fatal_risk_drop_pct": avg_fatal,
            "avg_kinetic_energy_drop_pct": avg_ke,
        },
        "model": {
            "name": "Nilsson-Elvik Rural Power Model + Wramborg/Rosen-Sander VRU Survival",
            "fatal_exponent": NILSSON_FATAL_EXPONENT_RURAL,
            "serious_exponent": NILSSON_SERIOUS_EXPONENT_RURAL,
        },
        "methodology_disclaimer": DDHI_METHODOLOGY_DISCLAIMER,
    }


def find_nearest_blackspot(
    lat: float,
    lon: float,
    corridors: list[dict],
    radius_m: float = 500.0,
) -> dict:
    """
    Closed-loop offline/API geofence check: finds the closest high-risk dark glare or
    proactive near-miss blackspot within `radius_m` (default 500 m) to trigger advance
    pre-glare speed easing before the driver enters the blind stretch.
    """
    best = None
    best_dist = float("inf")
    rad = max(50.0, min(5000.0, float(radius_m)))

    for pt in corridors:
        plat, plon = pt.get("lat"), pt.get("lon")
        if not (isinstance(plat, (int, float)) and isinstance(plon, (int, float)) and math.isfinite(plat) and math.isfinite(plon)):
            continue
        is_seeded = bool(pt.get("is_seeded", False)) or pt.get("record_type") == "seeded_illustrative"
        if not is_seeded:
            if pt.get("geofence_qualified") is False:
                continue
            rec_type = pt.get("record_type")
            coord_src = pt.get("coordinate_source")
            if coord_src == "demo_fallback_khurda":
                continue
            if isinstance(rec_type, str) and rec_type.startswith("session_logged_") and rec_type != "session_logged_live_camera":
                continue
            if rec_type == "session_logged_live_camera" or coord_src == "device_gps_unverified":
                if pt.get("geofence_qualified") is not True:
                    gps_acc = pt.get("gps_accuracy_m")
                    spd = pt.get("avg_night_speed_kmh")
                    dvis = pt.get("measured_d_vis_m")
                    if not (
                        isinstance(gps_acc, (int, float)) and math.isfinite(gps_acc) and 0 <= gps_acc <= 25
                        and isinstance(spd, (int, float)) and math.isfinite(spd) and spd > 0
                        and isinstance(dvis, (int, float)) and math.isfinite(dvis) and dvis > 0
                    ):
                        continue
        ohi = pt.get("peak_ohi")
        is_high_risk = bool(
            pt.get("proactive_near_miss")
            or pt.get("consensus_status") == CONSENSUS_CONFIRMED
            or (isinstance(ohi, (int, float)) and math.isfinite(ohi) and ohi >= 1.5)
        )
        if not is_high_risk:
            continue
        dist_m = haversine_distance_m(float(lat), float(lon), float(plat), float(plon))
        if dist_m <= rad and dist_m < best_dist:
            best_dist = dist_m
            d_vis = pt.get("measured_d_vis_m")
            if isinstance(d_vis, (int, float)) and math.isfinite(d_vis) and d_vis > 0:
                v_safe, _, _, _ = compute_safe_speed_kmh(float(d_vis), "car", "dry", posted_speed_limit_kmh=80.0)
                hud_v = floor_to_5_kmh(v_safe)
            else:
                hud_v = 50
            best = {
                "active": True,
                "distance_m": round(dist_m, 1),
                "radius_m": round(rad, 1),
                "corridor_id": pt.get("id", "UNKNOWN"),
                "corridor_name": pt.get("name", "Dark Glare Zone"),
                "district": pt.get("district", "Odisha"),
                "peak_ohi": round(float(ohi), 2) if isinstance(ohi, (int, float)) and math.isfinite(ohi) else None,
                "advisory_speed_kmh": hud_v,
                "proactive_near_miss": bool(pt.get("proactive_near_miss", False)),
                "is_seeded": bool(pt.get("is_seeded", False)),
                "message": f"PRE-GLARE SHIELD ({round(dist_m)} m ahead): {pt.get('name', 'Dark Zone')} - ease to {hud_v} km/h.",
            }

    if best is not None:
        return best
    return {
        "active": False,
        "distance_m": None,
        "radius_m": round(rad, 1),
        "corridor_id": None,
        "corridor_name": None,
        "message": None,
    }
