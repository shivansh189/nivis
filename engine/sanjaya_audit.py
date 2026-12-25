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
