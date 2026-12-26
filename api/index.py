"""
NIVIS Vercel Serverless WSGI Adapter (100% pure Python stdlib).

Reuses the exact domain engines, validation rules, provenance/consensus logic,
rate limiter, and security headers from app.py, engine/speed_physics.py, and
engine/sanjaya_audit.py while serving static/ assets with CDN Cache-Control.
"""

from __future__ import annotations
import gzip
import hashlib
import io
import json
import math
import mimetypes
import os
import secrets
import sys
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import app as nivis_app
from engine.speed_physics import (
    classify_compound_near_miss,
    evaluate_speed_safety,
    VEHICLE_PROFILES,
    WEATHER_FRICTION,
)
from engine.sanjaya_audit import (
    build_sanjaya_geojson,
    build_session_provenance,
    CONSENSUS_CONFIRMED,
    CONSENSUS_SINGLE_PASS,
    DEMO_FALLBACK_COORDS,
    find_nearest_blackspot,
    is_exact_fallback_coords,
    is_qualifying_live_gps_observation,
    ODISHA_NIGHT_CORRIDORS,
    optimize_ddhi_budget,
    PUBLIC_COORD_DECIMALS,
    TEMPORAL_DEDUP_WINDOW_S,
)

STATIC_DIR = os.path.join(ROOT_DIR, "static")
RESULTS_DIR = os.path.join(ROOT_DIR, "results")
HARDWARE_DIR = os.path.join(ROOT_DIR, "hardware")
ALLOWED_PROOF_FRAMES = {"proof_daytime.png", "proof_dusk.png", "proof_night.png", "proof_rain.png"}

STATUS_TEXT = {
    200: "200 OK",
    202: "202 Accepted",
    304: "304 Not Modified",
    400: "400 Bad Request",
    403: "403 Forbidden",
    404: "404 Not Found",
    405: "405 Method Not Allowed",
    409: "409 Conflict",
    413: "413 Payload Too Large",
    415: "415 Unsupported Media Type",
    429: "429 Too Many Requests",
    503: "503 Service Unavailable",
}


def _header(environ: dict, name: str) -> str:
    key = "HTTP_" + name.upper().replace("-", "_")
    if key in environ:
        return str(environ[key])
    if name.lower() == "content-type":
        return str(environ.get("CONTENT_TYPE", ""))
    if name.lower() == "content-length":
        return str(environ.get("CONTENT_LENGTH", ""))
    return ""


def _allowed_vercel_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return False
    host_only = h.split(":", 1)[0]
    if host_only in ("localhost", "127.0.0.1", "::1"):
        return True
    if host_only.endswith(".vercel.app"):
        return True
    for env_key in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
        val = (os.environ.get(env_key) or "").strip().lower()
        if val and h in (val, val.split(":", 1)[0]):
            return True
    extra = os.environ.get("NIVIS_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        cleaned = item.strip().lower()
        if cleaned and h == cleaned:
            return True
    return False


def _validate_post_origin(environ: dict) -> tuple[bool, str | None]:
    host = _header(environ, "Host").strip().lower()
    if not _allowed_vercel_host(host):
        return False, "Disallowed Host header (DNS rebinding protection)"
    fetch_site = _header(environ, "Sec-Fetch-Site").strip().lower()
    if fetch_site == "cross-site":
        return False, "Cross-site POST rejected (CSRF protection)"
    origin = _header(environ, "Origin").strip()
    if origin:
        parsed = urlparse(origin)
        proto = (_header(environ, "X-Forwarded-Proto").split(",", 1)[0].strip().lower()
                 or environ.get("wsgi.url_scheme", "https").lower())
        expected = "https" if (os.environ.get("VERCEL") == "1" or proto == "https") else "http"
        if (
            origin.lower() == "null"
            or parsed.scheme.lower() != expected
            or not parsed.netloc
            or parsed.netloc.lower() != host
        ):
            return False, "Cross-origin or cross-scheme POST rejected"
    return True, None


def _maybe_gzip(raw: bytes, content_type: str, accept_encoding: str) -> tuple[bytes, str | None]:
    if len(raw) < nivis_app.MIN_COMPRESS_BYTES:
        return raw, None
    ctype_base = content_type.split(";", 1)[0].strip().lower()
    if not any(ctype_base.startswith(p) for p in nivis_app._COMPRESSIBLE_PREFIXES):
        return raw, None
    encs = {p.split(";", 1)[0].strip() for p in (accept_encoding or "").lower().split(",") if p.strip()}
    if "gzip" in encs:
        return gzip.compress(raw, compresslevel=6), "gzip"
    return raw, None


def _etag(raw: bytes) -> str:
    return f'"{hashlib.sha256(raw).hexdigest()[:24]}"'


def _matches_inm(environ: dict, tag: str) -> bool:
    inm = _header(environ, "If-None-Match").strip()
    if not inm:
        return False
    if inm == "*":
        return True
    cands = [c.strip() for c in inm.split(",")]
    return tag in cands or f"W/{tag}" in cands


def _respond(
    environ: dict,
    start_response,
    req_id: str,
    t0: float,
    status: int,
    body: bytes,
    content_type: str,
    extra_headers: dict[str, str] | None = None,
    cache_control: str | None = None,
    use_etag: bool = False,
):
    lat_ms = round((time.monotonic() - t0) * 1000.0, 2)
    path = environ.get("PATH_INFO", "/")
    headers: list[tuple[str, str]] = []
    for hk, hv in nivis_app.SECURITY_HEADERS.items():
        headers.append((hk, hv))
    proto = _header(environ, "X-Forwarded-Proto").split(",", 1)[0].strip().lower()
    if os.environ.get("VERCEL") == "1" or proto == "https":
        headers.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains"))
    headers.append(("X-Request-Id", req_id))
    headers.append(("X-Response-Time-Ms", f"{lat_ms:.2f}"))

    if use_etag and status == 200:
        tag = _etag(body)
        headers.append(("ETag", tag))
        if _matches_inm(environ, tag):
            if cache_control:
                headers.append(("Cache-Control", cache_control))
            headers.append(("Vary", "Accept-Encoding"))
            headers.append(("Content-Length", "0"))
            nivis_app.SERVER_METRICS.record(path, 304, lat_ms)
            start_response(STATUS_TEXT[304], headers)
            return [b""]

    out_body, enc = _maybe_gzip(body, content_type, _header(environ, "Accept-Encoding"))
    headers.append(("Content-Type", content_type))
    if enc:
        headers.append(("Content-Encoding", enc))
        headers.append(("Vary", "Accept-Encoding"))
    if cache_control:
        headers.append(("Cache-Control", cache_control))
    if extra_headers:
        for hk, hv in extra_headers.items():
            headers.append((hk, hv))
    headers.append(("Content-Length", str(len(out_body))))
    nivis_app.SERVER_METRICS.record(path, status, lat_ms)
    start_response(STATUS_TEXT.get(status, f"{status} Status"), headers)
    return [out_body]


def _json_resp(environ, start_response, req_id, t0, payload, status=200, extra_headers=None, cache_control=None, use_etag=False):
    raw = json.dumps(payload, indent=2).encode("utf-8")
    return _respond(
        environ,
        start_response,
        req_id,
        t0,
        status,
        raw,
        "application/json; charset=utf-8",
        extra_headers=extra_headers,
        cache_control=cache_control,
        use_etag=use_etag,
    )


def _file_resp(environ, start_response, req_id, t0, abs_path: str, cache_control: str = "public, max-age=300", download_name: str | None = None):
    if not os.path.isfile(abs_path):
        return _json_resp(environ, start_response, req_id, t0, {"error": "File not found"}, status=404, cache_control="no-store")
    ctype, _ = mimetypes.guess_type(abs_path)
    if abs_path.endswith(".js"):
        ctype = "application/javascript; charset=utf-8"
    elif abs_path.endswith(".css"):
        ctype = "text/css; charset=utf-8"
    elif abs_path.endswith(".html"):
        ctype = "text/html; charset=utf-8"
    elif abs_path.endswith(".json"):
        ctype = "application/json; charset=utf-8"
    elif abs_path.endswith(".svg"):
        ctype = "image/svg+xml"
    else:
        ctype = ctype or "application/octet-stream"
    with open(abs_path, "rb") as f:
        raw = f.read()
    extra = {"Content-Disposition": f'attachment; filename="{download_name}"'} if download_name else None
    return _respond(
        environ,
        start_response,
        req_id,
        t0,
        200,
        raw,
        ctype,
        extra_headers=extra,
        cache_control=cache_control,
        use_etag=not bool(download_name),
    )


def _client_ip(environ: dict) -> str:
    xff = _header(environ, "X-Forwarded-For").split(",", 1)[0].strip()
    if xff:
        return xff
    return str(environ.get("REMOTE_ADDR", "unknown"))


def _handle_get(environ, start_response, req_id, t0, path: str, qs: dict):
    if path in ("/api/health", "/healthz"):
        with nivis_app.STATE_LOCK:
            live_count = len(nivis_app.LIVE_LOGGED_EVENTS)
        return _json_resp(
            environ,
            start_response,
            req_id,
            t0,
            {
                "status": "ok",
                "service": "NIVIS",
                "runtime": "vercel-serverless" if os.environ.get("VERCEL") == "1" else "wsgi",
                "uptime_s": round(time.monotonic() - nivis_app.SERVER_START_MONO, 2),
                "live_logged_events": live_count,
                "compression_supported": ["gzip"],
                "features": nivis_app.get_feature_flags(),
                "metrics": nivis_app.SERVER_METRICS.snapshot(),
            },
            cache_control="no-store",
        )

    if path == "/api/benchmark":
        fp = os.path.join(RESULTS_DIR, "synthetic_stress_test.json")
        if not os.path.isfile(fp):
            return _json_resp(environ, start_response, req_id, t0, {"error": "Synthetic benchmark not found"}, status=404)
        with open(fp, "r", encoding="utf-8") as f:
            data = json.load(f)
        return _json_resp(environ, start_response, req_id, t0, data, cache_control="public, max-age=300", use_etag=True)

    if path == "/api/benchmark/real":
        fp = os.path.join(RESULTS_DIR, "real_indian_benchmark.json")
        if not os.path.isfile(fp):
            return _json_resp(environ, start_response, req_id, t0, {"error": "Real Indian benchmark not found"}, status=404)
        with open(fp, "r", encoding="utf-8") as f:
            data = json.load(f)
        return _json_resp(environ, start_response, req_id, t0, data, cache_control="public, max-age=300", use_etag=True)

    if path == "/api/sanjaya/geojson":
        with nivis_app.STATE_LOCK:
            snapshot = list(nivis_app.LIVE_LOGGED_EVENTS)
        return _json_resp(environ, start_response, req_id, t0, build_sanjaya_geojson(snapshot), cache_control="no-store")

    if path == "/api/sanjaya/download":
        with nivis_app.STATE_LOCK:
            snapshot = list(nivis_app.LIVE_LOGGED_EVENTS)
        raw = json.dumps(build_sanjaya_geojson(snapshot), indent=2).encode("utf-8")
        return _respond(
            environ,
            start_response,
            req_id,
            t0,
            200,
            raw,
            "application/geo+json",
            extra_headers={"Content-Disposition": 'attachment; filename="nivis_odisha_sanjaya.geojson"'},
            cache_control="no-store",
        )

    if path == "/api/corridors":
        offset = 0
        limit = None
        if "offset" in qs:
            raw_off = qs["offset"][0].strip()
            if not raw_off.isascii() or not raw_off.isdigit():
                return _json_resp(environ, start_response, req_id, t0, {"error": "offset must be a non-negative integer"}, status=400)
            offset = int(raw_off)
        if "limit" in qs:
            raw_lim = qs["limit"][0].strip()
            if not raw_lim.isascii() or not raw_lim.isdigit():
                return _json_resp(environ, start_response, req_id, t0, {"error": "limit must be a positive integer"}, status=400)
            limit = int(raw_lim)
            if limit < 1 or limit > nivis_app.MAX_PAGE_LIMIT:
                return _json_resp(environ, start_response, req_id, t0, {"error": f"limit must be between 1 and {nivis_app.MAX_PAGE_LIMIT}"}, status=400)
        with nivis_app.STATE_LOCK:
            snapshot = list(nivis_app.LIVE_LOGGED_EVENTS)
        all_c = ODISHA_NIGHT_CORRIDORS + snapshot
        total = len(all_c)
        sliced = all_c[offset:] if limit is None else all_c[offset : offset + limit]
        return _json_resp(
            environ,
            start_response,
            req_id,
            t0,
            {
                "corridors": sliced,
                "pagination": {
                    "total": total,
                    "limit": len(sliced) if limit is None else limit,
                    "offset": offset,
                    "has_more": False if limit is None else (offset + limit) < total,
                },
            },
            cache_control="no-store",
        )

    if path == "/api/sanjaya/geofence":
        lat_q = nivis_app._parse_optional_float(qs["lat"][0].strip()) if "lat" in qs else None
        lon_q = nivis_app._parse_optional_float(qs["lon"][0].strip()) if "lon" in qs else None
        if lat_q is None or lon_q is None or not (-90.0 <= lat_q <= 90.0) or not (-180.0 <= lon_q <= 180.0):
            return _json_resp(environ, start_response, req_id, t0, {"error": "Valid lat ([-90, 90]) and lon ([-180, 180]) query parameters are required"}, status=400)
        radius_m = 500.0
        if "radius_m" in qs:
            rad_q = nivis_app._parse_optional_float(qs["radius_m"][0].strip())
            if rad_q is None or not (50.0 <= rad_q <= 5000.0):
                return _json_resp(environ, start_response, req_id, t0, {"error": "radius_m must be a finite number between 50 and 5000 meters"}, status=400)
            radius_m = rad_q
        with nivis_app.STATE_LOCK:
            snapshot = list(nivis_app.LIVE_LOGGED_EVENTS)
        alert = find_nearest_blackspot(lat_q, lon_q, ODISHA_NIGHT_CORRIDORS + snapshot, radius_m=radius_m)
        return _json_resp(environ, start_response, req_id, t0, alert, cache_control="no-store")

    if path == "/api/ddhi/optimize":
        budget_inr = 500000
        if "budget_inr" in qs:
            raw_b = qs["budget_inr"][0].strip()
            if not raw_b.isascii() or not raw_b.isdigit():
                return _json_resp(environ, start_response, req_id, t0, {"error": "budget_inr must be a positive integer in INR"}, status=400)
            budget_inr = int(raw_b)
            if budget_inr < 50000 or budget_inr > 50000000:
                return _json_resp(environ, start_response, req_id, t0, {"error": "budget_inr must be between 50000 and 50000000 INR"}, status=400)
        with nivis_app.STATE_LOCK:
            snapshot = list(nivis_app.LIVE_LOGGED_EVENTS)
        return _json_resp(environ, start_response, req_id, t0, optimize_ddhi_budget(ODISHA_NIGHT_CORRIDORS + snapshot, budget_inr=budget_inr), cache_control="no-store")

    if path == "/assets/benchmark_charts.png":
        return _file_resp(environ, start_response, req_id, t0, os.path.join(RESULTS_DIR, "benchmark_charts.png"), cache_control="public, max-age=3600")

    if path == "/assets/nir_pod_schematic.svg":
        return _file_resp(environ, start_response, req_id, t0, os.path.join(HARDWARE_DIR, "nir_pod_schematic.svg"), cache_control="public, max-age=3600")

    if path.startswith("/assets/real_proof_frames/"):
        fname = path.rsplit("/", 1)[-1]
        if fname in ALLOWED_PROOF_FRAMES:
            return _file_resp(environ, start_response, req_id, t0, os.path.join(RESULTS_DIR, "real_proof_frames", fname), cache_control="public, max-age=3600")
        return _json_resp(environ, start_response, req_id, t0, {"error": "File not found"}, status=404)

    # Static PWA files under static/ (strict path containment)
    rel = "index.html" if path in ("", "/") else path.lstrip("/")
    norm_static = os.path.realpath(STATIC_DIR)
    candidate = os.path.realpath(os.path.join(norm_static, rel))
    try:
        inside = os.path.commonpath([norm_static, candidate]) == norm_static
    except ValueError:
        inside = False
    if not inside or not os.path.isfile(candidate):
        return _json_resp(environ, start_response, req_id, t0, {"error": "Not found"}, status=404)
    cc = "no-cache" if rel in ("index.html", "sw.js") else "public, max-age=300"
    return _file_resp(environ, start_response, req_id, t0, candidate, cache_control=cc)


def _handle_post(environ, start_response, req_id, t0, path: str):
    ok_origin, origin_err = _validate_post_origin(environ)
    if not ok_origin:
        return _json_resp(environ, start_response, req_id, t0, {"error": origin_err}, status=403)

    ctype = _header(environ, "Content-Type").split(";", 1)[0].strip().lower()
    if ctype != "application/json":
        return _json_resp(environ, start_response, req_id, t0, {"error": "Content-Type must be application/json"}, status=415)

    raw_len = _header(environ, "Content-Length").strip()
    if raw_len and (not raw_len.isascii() or not raw_len.isdigit()):
        return _json_resp(environ, start_response, req_id, t0, {"error": "Invalid Content-Length header"}, status=400)
    cl = int(raw_len) if raw_len else 0
    if cl > nivis_app.MAX_BODY_BYTES:
        return _json_resp(environ, start_response, req_id, t0, {"error": f"Request body too large (max {nivis_app.MAX_BODY_BYTES} bytes)"}, status=413)

    wsgi_in = environ.get("wsgi.input")
    body = wsgi_in.read(min(cl, nivis_app.MAX_BODY_BYTES) if cl else nivis_app.MAX_BODY_BYTES + 1) if wsgi_in else b""
    if len(body) > nivis_app.MAX_BODY_BYTES:
        return _json_resp(environ, start_response, req_id, t0, {"error": f"Request body too large (max {nivis_app.MAX_BODY_BYTES} bytes)"}, status=413)
    if not body:
        return _json_resp(environ, start_response, req_id, t0, {"error": "Request body is required"}, status=400)

    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        return _json_resp(environ, start_response, req_id, t0, {"error": "Invalid JSON body"}, status=400)
    if not isinstance(data, dict):
        return _json_resp(environ, start_response, req_id, t0, {"error": "JSON body must be an object"}, status=400)

    if path == "/api/physics":
        def _num(key: str, default):
            val = data.get(key)
            if val is None:
                return default, True
            p = nivis_app._parse_optional_float(val)
            return p, p is not None

        def _str(key: str, default, allowed=None):
            if key not in data or data[key] is None:
                return default, True
            val = data[key]
            if not isinstance(val, str) or (allowed is not None and val not in allowed):
                return None, False
            return val, True

        speed_kmh, ok_s = _num("speed_kmh", None)
        glare_index, ok_g = _num("glare_index", 0.6)
        road_contrast, ok_rc = _num("road_contrast", 0.5)
        grade_fraction, ok_gr = _num("grade_fraction", 0.0)
        curve_radius_m, ok_cr = _num("curve_radius_m", None)
        posted_limit, ok_pl = _num("posted_speed_limit_kmh", None)
        gps_age_s, ok_ga = _num("gps_age_s", None)
        gps_accuracy_m, ok_acc = _num("gps_accuracy_m", None)
        road_roughness_index, ok_ri = _num("road_roughness_index", 0.0)
        session_drive_minutes, ok_sdm = _num("session_drive_minutes", 0.0)
        if not all((ok_s, ok_g, ok_rc, ok_gr, ok_cr, ok_pl, ok_ga, ok_acc, ok_ri, ok_sdm)):
            return _json_resp(environ, start_response, req_id, t0, {"error": "Invalid numeric parameter in /api/physics request"}, status=400)

        raw_circ = data.get("circadian_fatigue_mode")
        if raw_circ is not None and not isinstance(raw_circ, bool):
            return _json_resp(environ, start_response, req_id, t0, {"error": "circadian_fatigue_mode must be a boolean"}, status=400)
        circadian_fatigue_mode = bool(raw_circ) if raw_circ is not None else False

        raw_hour = data.get("local_hour")
        local_hour = None
        if raw_hour is not None:
            if isinstance(raw_hour, bool) or not isinstance(raw_hour, int) or not (0 <= raw_hour <= 23):
                return _json_resp(environ, start_response, req_id, t0, {"error": "local_hour must be an integer between 0 and 23"}, status=400)
            local_hour = raw_hour

        if (
            (speed_kmh is not None and not (0.0 <= speed_kmh <= 250.0))
            or not (0.0 <= glare_index <= 1.0)
            or not (0.0 <= road_contrast <= 1.0)
            or not (-0.30 <= grade_fraction <= 0.30)
            or not (0.0 <= road_roughness_index <= 1.0)
            or not (0.0 <= session_drive_minutes <= 1440.0)
            or (curve_radius_m is not None and not (0.0 < curve_radius_m <= 100000.0))
            or (posted_limit is not None and not (5.0 <= posted_limit <= 200.0))
            or (gps_age_s is not None and not (0.0 <= gps_age_s <= 86400.0))
            or (gps_accuracy_m is not None and not (0.0 <= gps_accuracy_m <= 100000.0))
        ):
            return _json_resp(environ, start_response, req_id, t0, {"error": "Numeric parameter out of allowed domain range"}, status=400)

        vehicle_class, ok_vc = _str("vehicle_class", "car", set(VEHICLE_PROFILES.keys()))
        weather, ok_w = _str("weather", "dry", set(WEATHER_FRICTION.keys()))
        sensor_tier, ok_st = _str("sensor_tier", "tier1_phone_rgb", nivis_app.ALLOWED_SENSOR_TIERS)
        lighting_regime, ok_lr = _str("lighting_regime", "night_glare", nivis_app.ALLOWED_LIGHTING_REGIMES)
        oncoming_lamp_type, ok_lt = _str("oncoming_lamp_type", "white_led", nivis_app.ALLOWED_ONCOMING_LAMP_TYPES)
        camera_unass_reason, ok_ur = _str("camera_unassessable_reason", None)
        raw_live_gps = data.get("live_gps_mode")
        if raw_live_gps is not None and not isinstance(raw_live_gps, bool):
            return _json_resp(environ, start_response, req_id, t0, {"error": "live_gps_mode must be a boolean"}, status=400)
        live_gps_mode = bool(raw_live_gps) if raw_live_gps is not None else False
        if not all((ok_vc, ok_w, ok_st, ok_lr, ok_lt, ok_ur)):
            return _json_resp(environ, start_response, req_id, t0, {"error": "Invalid string/enum parameter in /api/physics request"}, status=400)
        if speed_kmh is None and not live_gps_mode and camera_unass_reason is None:
            return _json_resp(environ, start_response, req_id, t0, {"error": "speed_kmh is required unless live_gps_mode or camera_unassessable_reason is set"}, status=400)

        res = evaluate_speed_safety(
            speed_kmh=speed_kmh,
            glare_index=glare_index,
            road_contrast=road_contrast,
            vehicle_class=vehicle_class,
            weather=weather,
            sensor_tier=sensor_tier,
            lighting_regime=lighting_regime,
            oncoming_lamp_type=oncoming_lamp_type,
            grade_fraction=grade_fraction,
            curve_radius_m=curve_radius_m,
            posted_speed_limit_kmh=posted_limit,
            camera_unassessable_reason=camera_unass_reason,
            live_gps_mode=live_gps_mode,
            gps_age_s=gps_age_s,
            gps_accuracy_m=gps_accuracy_m,
            road_roughness_index=road_roughness_index,
            circadian_fatigue_mode=circadian_fatigue_mode,
            local_hour=local_hour,
            session_drive_minutes=session_drive_minutes,
        )
        return _json_resp(environ, start_response, req_id, t0, res.to_dict(), cache_control="no-store")

    if path == "/api/sanjaya/revoke":
        raw_key = data.get("idempotency_key")
        if not isinstance(raw_key, str) or not raw_key.strip() or len(raw_key.strip()) > nivis_app.MAX_IDEMPOTENCY_KEY_LEN:
            return _json_resp(environ, start_response, req_id, t0, {"error": "A non-empty string idempotency_key (max 128 chars) is required"}, status=400)
        with nivis_app.STATE_LOCK:
            purged = nivis_app._revoke_live_event_locked(raw_key.strip())
            total = len(nivis_app.LIVE_LOGGED_EVENTS)
        return _json_resp(environ, start_response, req_id, t0, {"status": "revoked", "purged": purged, "total_live_logs": total}, cache_control="no-store")

    if path == "/api/sanjaya/log":
        if not nivis_app.get_feature_flags()["sanjaya_logging"]:
            return _json_resp(environ, start_response, req_id, t0, {"error": "Sanjaya logging is disabled by feature flag"}, status=503)
        allowed, retry_after_s = nivis_app.LOG_RATE_LIMITER.allow(_client_ip(environ))
        if not allowed:
            return _json_resp(
                environ,
                start_response,
                req_id,
                t0,
                {"error": "Rate limit exceeded for /api/sanjaya/log", "retry_after_s": round(retry_after_s, 1)},
                status=429,
                extra_headers={"Retry-After": str(max(1, math.ceil(retry_after_s)))},
            )
        raw_key = data.get("idempotency_key")
        if not isinstance(raw_key, str) or not raw_key.strip() or len(raw_key.strip()) > nivis_app.MAX_IDEMPOTENCY_KEY_LEN:
            return _json_resp(environ, start_response, req_id, t0, {"error": "A non-empty string idempotency_key (max 128 chars) is required"}, status=400)
        idem = raw_key.strip()

        raw_lat_in, raw_lon_in = data.get("lat"), data.get("lon")
        raw_lat = nivis_app._parse_optional_float(raw_lat_in)
        raw_lon = nivis_app._parse_optional_float(raw_lon_in)
        if (raw_lat_in is not None and (raw_lat is None or not (-90.0 <= raw_lat <= 90.0))) or (
            raw_lon_in is not None and (raw_lon is None or not (-180.0 <= raw_lon <= 180.0))
        ):
            return _json_resp(environ, start_response, req_id, t0, {"error": "Invalid lat/lon coordinates"}, status=400)
        has_coords = raw_lat is not None and raw_lon is not None
        fallback_match = is_exact_fallback_coords(raw_lat, raw_lon) if has_coords else False
        gps_consent = data.get("gps_consent") is True
        if has_coords and not fallback_match and not gps_consent:
            return _json_resp(environ, start_response, req_id, t0, {"error": "Affirmative gps_consent=true is required to store non-fallback coordinates"}, status=400)

        speed_val = nivis_app._parse_optional_float(data.get("speed_kmh"))
        d_vis_val = nivis_app._parse_optional_float(data.get("d_vis_m"))
        ohi_val = nivis_app._parse_optional_float(data.get("ohi"))
        rough_val = nivis_app._parse_optional_float(data.get("road_roughness_index"))
        brake_val = nivis_app._parse_optional_float(data.get("harsh_brake_g"))
        if (
            (data.get("speed_kmh") is not None and (speed_val is None or not (0.0 <= speed_val <= 250.0)))
            or (data.get("d_vis_m") is not None and (d_vis_val is None or not (0.0 < d_vis_val <= 500.0)))
            or (data.get("ohi") is not None and (ohi_val is None or not (0.0 <= ohi_val <= 100.0)))
            or (data.get("road_roughness_index") is not None and (rough_val is None or not (0.0 <= rough_val <= 1.0)))
            or (data.get("harsh_brake_g") is not None and (brake_val is None or not (0.0 <= brake_val <= 3.0)))
        ):
            return _json_resp(environ, start_response, req_id, t0, {"error": "Telemetry value out of allowed range"}, status=400)

        near_miss_type = classify_compound_near_miss(ohi_val, brake_val, rough_val or 0.0)
        proactive_nm = near_miss_type is not None
        iri_proxy = round(1.5 + 7.5 * rough_val, 1) if rough_val is not None else None
        gps_acc = nivis_app._parse_optional_float(data.get("gps_accuracy_m"))
        if gps_acc is not None and gps_acc < 0:
            gps_acc = None

        prov = build_session_provenance(
            raw_input_mode=data.get("input_mode"),
            raw_coordinate_source=data.get("coordinate_source"),
            has_valid_coords=has_coords,
            has_visibility=d_vis_val is not None,
            is_exact_fallback_coords=fallback_match,
        )
        if prov["coordinate_source"] != "device_gps_unverified":
            gps_acc = None
        if not has_coords or prov["coordinate_source"] == "demo_fallback_khurda":
            lat, lon, prec = DEMO_FALLBACK_COORDS[0], DEMO_FALLBACK_COORDS[1], "demo_fallback"
        else:
            lat, lon, prec = round(raw_lat, PUBLIC_COORD_DECIMALS), round(raw_lon, PUBLIC_COORD_DECIMALS), "coarsened_3dp_min_reduction"

        is_live = is_qualifying_live_gps_observation(prov["record_type"], prov["coordinate_source"], gps_consent)
        now_mono, now_utc = time.monotonic(), datetime.now(timezone.utc).isoformat()
        pass_rec = {
            "idempotency_key": idem,
            "mono_s": now_mono,
            "utc": now_utc,
            "name": nivis_app._clean_text(data.get("name"), "Session Night-Glare Event"),
            "district": nivis_app._clean_text(data.get("district"), "Khurda, Odisha (Demo Fallback Coords)" if prec == "demo_fallback" else "Odisha Corridor (Session Log)"),
            "hazard": nivis_app._clean_text(data.get("hazard"), "High OHI / glare session event (unverified)"),
            "speed_kmh": round(speed_val, 1) if speed_val is not None else None,
            "d_vis_m": round(d_vis_val, 1) if d_vis_val is not None else None,
            "ohi": round(ohi_val, 2) if ohi_val is not None else None,
            "gps_accuracy_m": round(gps_acc, 1) if gps_acc is not None else None,
            "pavement_roughness_index": round(rough_val, 3) if rough_val is not None else None,
            "iri_proxy_m_per_km": iri_proxy,
            "harsh_brake_g": round(brake_val, 2) if brake_val is not None else None,
            "near_miss_type": near_miss_type,
            "proactive_near_miss": proactive_nm,
            "input_mode": prov["input_mode"],
            "is_qualifying_live_gps": is_live,
        }

        with nivis_app.STATE_LOCK:
            if idem in nivis_app.REVOKED_IDEMPOTENCY_KEYS:
                return _json_resp(environ, start_response, req_id, t0, {"error": "Log consent revoked for this idempotency_key", "revoked": True}, status=409)
            if idem in nivis_app.LOG_IDEMPOTENCY_INDEX:
                return _json_resp(environ, start_response, req_id, t0, {
                    "status": "duplicate", "duplicate": True, "dedup_reason": "idempotency_key",
                    "event": dict(nivis_app.LOG_IDEMPOTENCY_INDEX[idem]), "total_live_logs": len(nivis_app.LIVE_LOGGED_EVENTS),
                })
            nearby = nivis_app._find_nearby_event_locked(lat, lon, is_live, prov["input_mode"])
            if nearby is not None:
                ex_ev, _ = nearby
                ex_meta = nivis_app.EVENT_META[ex_ev["id"]]
                if now_mono - ex_meta["last_observed_mono_s"] < TEMPORAL_DEDUP_WINDOW_S:
                    return _json_resp(environ, start_response, req_id, t0, {
                        "status": "duplicate", "duplicate": True, "dedup_reason": "spatial_temporal",
                        "event": dict(ex_ev), "total_live_logs": len(nivis_app.LIVE_LOGGED_EVENTS),
                    })
                if is_live and ex_meta["is_live_gps"]:
                    nivis_app._append_pass_to_event_locked(ex_ev, pass_rec)
                    st = "confirmed" if ex_ev["consensus_status"] == CONSENSUS_CONFIRMED else "logged"
                    return _json_resp(environ, start_response, req_id, t0, {"status": st, "duplicate": False, "event": dict(ex_ev), "total_live_logs": len(nivis_app.LIVE_LOGGED_EVENTS)})

            nivis_app.LIVE_EVENT_SEQ += 1
            rec_fix = (
                "Proactive Near-Miss: resurface rough patch + anti-glare screen + solar studs"
                if near_miss_type == "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE"
                else ("Proactive Near-Miss: anti-glare screen + rumble strips + reflective chevrons" if proactive_nm else "Audit for anti-glare screen / retroreflective studs / night speed limit")
            )
            ev = {
                "id": f"LIVE-LOG-{nivis_app.LIVE_EVENT_SEQ:02d}",
                "name": pass_rec["name"],
                "road_type": prov["road_type"],
                "district": pass_rec["district"],
                "lat": lat, "lon": lon,
                "avg_night_speed_kmh": pass_rec["speed_kmh"],
                "measured_d_vis_m": pass_rec["d_vis_m"],
                "peak_ohi": pass_rec["ohi"],
                "glare_events_per_night": 1,
                "dominant_hazard": pass_rec["hazard"],
                "recommended_fix": rec_fix,
                "est_fix_cost_inr": 115000 if near_miss_type == "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE" else 85000,
                "severity": "CRITICAL" if (proactive_nm and ohi_val is not None and ohi_val >= 1.5) else nivis_app._severity_from_ohi(ohi_val),
                "record_type": prov["record_type"],
                "is_seeded": prov["is_seeded"],
                "input_mode": prov["input_mode"],
                "coordinate_source": prov["coordinate_source"],
                "coordinate_precision": prec,
                "visibility_basis": prov["visibility_basis"],
                "gps_accuracy_m": pass_rec["gps_accuracy_m"],
                "pavement_roughness_index": pass_rec["pavement_roughness_index"],
                "iri_proxy_m_per_km": pass_rec["iri_proxy_m_per_km"],
                "harsh_brake_g": pass_rec["harsh_brake_g"],
                "near_miss_type": pass_rec["near_miss_type"],
                "proactive_near_miss": pass_rec["proactive_near_miss"],
                "consensus_status": CONSENSUS_SINGLE_PASS,
                "pass_count": 1,
                "confirmation_basis": "single_observation",
                "first_observed_utc": now_utc,
                "last_observed_utc": now_utc,
                "data_source": prov["data_source"],
            }
            nivis_app._record_live_event_locked(ev, pass_rec)
            return _json_resp(environ, start_response, req_id, t0, {"status": "logged", "duplicate": False, "event": dict(ev), "total_live_logs": len(nivis_app.LIVE_LOGGED_EVENTS)})

    if path == "/api/telemetry/error":
        allowed, retry_after_s = nivis_app.TELEMETRY_RATE_LIMITER.allow(_client_ip(environ))
        if not allowed:
            return _json_resp(environ, start_response, req_id, t0, {"error": "Rate limit exceeded"}, status=429, extra_headers={"Retry-After": str(max(1, math.ceil(retry_after_s)))})
        total = nivis_app.SERVER_METRICS.record_client_error()
        return _json_resp(environ, start_response, req_id, t0, {"status": "recorded", "client_errors": total}, status=202)

    return _json_resp(environ, start_response, req_id, t0, {"error": "Endpoint not found"}, status=404)


def app(environ, start_response):
    t0 = time.monotonic()
    inbound_id = _header(environ, "X-Request-Id").strip()
    req_id = inbound_id if nivis_app._SAFE_REQUEST_ID_RE.match(inbound_id) else secrets.token_hex(8)
    method = str(environ.get("REQUEST_METHOD", "GET")).upper()
    qs = parse_qs(str(environ.get("QUERY_STRING", "")), keep_blank_values=True)
    raw_path = str(environ.get("PATH_INFO", "/") or "/")
    if "__vpath" in qs:
        vp = qs.pop("__vpath")[0] or "/"
        path = vp if vp.startswith("/") else "/" + vp
    else:
        path = raw_path

    if method in ("GET", "HEAD"):
        body_iter = _handle_get(environ, start_response, req_id, t0, path, qs)
        return [b""] if method == "HEAD" else body_iter
    if method == "POST":
        return _handle_post(environ, start_response, req_id, t0, path)
    return _json_resp(environ, start_response, req_id, t0, {"error": "Method not allowed"}, status=405)
