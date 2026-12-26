"""
NIVIS - Local Zero-Dependency Server & Offline Mobile PWA Host.

Run with a single command:
    python app.py

Opens on http://localhost:8000 (and binds 0.0.0.0:8000 so you can open it
directly on any Android phone over local Wi-Fi!).
"""

from __future__ import annotations
import gzip
import hashlib
import json
import os
import re
import secrets
import signal
import sys
import math
import socket
import mimetypes
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import HTTPServer, SimpleHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

try:
    import brotli as _BROTLI
except ImportError:
    _BROTLI = None

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT_DIR)
if os.path.isdir(os.path.join(ROOT_DIR, "nivis_assets")):
    ROOT_DIR = os.path.join(ROOT_DIR, "nivis_assets")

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
    DEMO_FALLBACK_COORDS,
    evaluate_consensus_status,
    find_nearest_blackspot,
    haversine_distance_m,
    is_exact_fallback_coords,
    is_qualifying_live_gps_observation,
    ODISHA_NIGHT_CORRIDORS,
    optimize_ddhi_budget,
    PUBLIC_COORD_DECIMALS,
    SPATIAL_DEDUP_RADIUS_M,
    TEMPORAL_DEDUP_WINDOW_S,
)

MAX_BODY_BYTES = 65536
MAX_DRAIN_BYTES = 131072
MAX_CONTENT_LENGTH_DIGITS = 10
MAX_IDEMPOTENCY_KEY_LEN = 128
MAX_LIVE_EVENTS = 500
MAX_REVOKED_KEYS = 1000
REQUEST_TIMEOUT_S = 5.0
MAX_CONCURRENT_WORKERS = 128
MAX_PENDING_CONNECTIONS = 128
LOG_RATE_LIMIT_MAX_REQUESTS = 10
LOG_RATE_LIMIT_WINDOW_S = 60.0
MAX_RATE_LIMIT_CLIENTS = 1024
MAX_METRICS_ROUTES = 32
MAX_METRICS_SAMPLES_PER_ROUTE = 256
MIN_COMPRESS_BYTES = 512
MAX_PAGE_LIMIT = 200
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_COMPRESSIBLE_PREFIXES = (
    "application/json",
    "application/geo+json",
    "application/javascript",
    "text/",
    "image/svg+xml",
)
SERVER_START_MONO = time.monotonic()

CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://unpkg.com",
    "style-src 'self' 'unsafe-inline' https://unpkg.com",
    "img-src 'self' data: blob: https://server.arcgisonline.com https://services.arcgisonline.com",
    "media-src 'self' blob:",
    "connect-src 'self' https://server.arcgisonline.com https://services.arcgisonline.com https://unpkg.com",
    "worker-src 'self'",
    "manifest-src 'self'",
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
    "form-action 'self'",
])

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(self), geolocation=(self), microphone=(), payment=()",
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
}

ALLOWED_SENSOR_TIERS = {"tier1_phone_rgb", "tier2_nir_850nm"}
ALLOWED_LIGHTING_REGIMES = {"night_glare", "night_dark", "daytime"}
ALLOWED_ONCOMING_LAMP_TYPES = {"white_led", "halogen", "none"}

# Ephemeral in-memory storage (bounded to the newest MAX_LIVE_EVENTS records).
# Synchronized with STATE_LOCK; network I/O is never performed while holding STATE_LOCK.
STATE_LOCK = threading.Lock()
BENCHMARK_LOCK = threading.Lock()
_STATIC_CACHE_LOCK = threading.Lock()
_STATIC_FILE_CACHE: dict[str, tuple[float, int, bytes, str, bytes | None, bytes | None]] = {}
LIVE_LOGGED_EVENTS: list[dict] = []
LOG_IDEMPOTENCY_INDEX: OrderedDict[str, dict] = OrderedDict()
EVENT_ID_TO_IDEM_KEYS: dict[str, set[str]] = {}
EVENT_PASSES: dict[str, list[dict]] = {}
EVENT_META: dict[str, dict] = {}
REVOKED_IDEMPOTENCY_KEYS: OrderedDict[str, None] = OrderedDict()
LIVE_EVENT_SEQ: int = 0


class RequestMetricsTracker:
    """Thread-safe, bounded sliding-window API latency (p50/p95) and error tracker."""

    def __init__(
        self,
        max_routes: int = MAX_METRICS_ROUTES,
        samples_per_route: int = MAX_METRICS_SAMPLES_PER_ROUTE,
    ):
        self._max_routes = max(1, int(max_routes))
        self._samples_per_route = max(16, int(samples_per_route))
        self._lock = threading.Lock()
        self._routes: OrderedDict[str, dict] = OrderedDict()
        self._all_latencies: deque[float] = deque(maxlen=self._samples_per_route * 2)
        self._total_requests = 0
        self._total_errors = 0
        self._client_errors = 0

    def record_client_error(self) -> int:
        with self._lock:
            self._client_errors += 1
            return self._client_errors

    @staticmethod
    def _normalize_route(path: str) -> str:
        clean = (path or "/").split("?", 1)[0]
        if clean.startswith("/assets/real_proof_frames/"):
            return "/assets/real_proof_frames/*"
        if clean.startswith("/js/") or clean.startswith("/css/") or clean.startswith("/audio/"):
            return f"/{clean.split('/', 2)[1]}/*"
        return clean[:64]

    @staticmethod
    def _percentile(values: list[float], pct: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
        return round(ordered[idx], 2)

    def record(self, path: str, status: int, latency_ms: float) -> None:
        route = self._normalize_route(path)
        lat = max(0.0, float(latency_ms))
        is_err = int(status) >= 400
        with self._lock:
            self._total_requests += 1
            if is_err:
                self._total_errors += 1
            self._all_latencies.append(lat)
            entry = self._routes.get(route)
            if entry is None:
                while len(self._routes) >= self._max_routes:
                    self._routes.popitem(last=False)
                entry = {"count": 0, "errors": 0, "latencies": deque(maxlen=self._samples_per_route)}
                self._routes[route] = entry
            else:
                self._routes.move_to_end(route)
            entry["count"] += 1
            if is_err:
                entry["errors"] += 1
            entry["latencies"].append(lat)

    def snapshot(self) -> dict:
        with self._lock:
            all_vals = list(self._all_latencies)
            routes_out = {}
            for route, entry in self._routes.items():
                vals = list(entry["latencies"])
                routes_out[route] = {
                    "count": entry["count"],
                    "errors": entry["errors"],
                    "p50_ms": self._percentile(vals, 50.0),
                    "p95_ms": self._percentile(vals, 95.0),
                }
            return {
                "total_requests": self._total_requests,
                "total_errors": self._total_errors,
                "client_errors": self._client_errors,
                "p50_ms": self._percentile(all_vals, 50.0),
                "p95_ms": self._percentile(all_vals, 95.0),
                "routes": routes_out,
            }


SERVER_METRICS = RequestMetricsTracker()


def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def get_feature_flags() -> dict[str, bool]:
    """Environment-overridable runtime feature flags for fleet pilots and read-only kiosks."""
    return {
        "sanjaya_logging": _env_flag("NIVIS_FF_SANJAYA_LOGGING", True),
        "brotli_or_gzip": _env_flag("NIVIS_FF_COMPRESSION", True),
        "tier2_nir_preview": _env_flag("NIVIS_FF_TIER2_PREVIEW", True),
        "offline_svg_fallback": True,
        "daylight_theme_toggle": True,
    }


class SlidingWindowRateLimiter:
    """Thread-safe, LRU-bounded per-client sliding-window rate limiter."""

    def __init__(
        self,
        max_requests: int = LOG_RATE_LIMIT_MAX_REQUESTS,
        window_s: float = LOG_RATE_LIMIT_WINDOW_S,
        max_clients: int = MAX_RATE_LIMIT_CLIENTS,
    ):
        self.max_requests = max(1, int(max_requests))
        self.window_s = max(0.1, float(window_s))
        self.max_clients = max(1, int(max_clients))
        self._lock = threading.Lock()
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, client_key: str, now: float | None = None) -> tuple[bool, float]:
        ts = time.monotonic() if now is None else float(now)
        cutoff = ts - self.window_s
        with self._lock:
            bucket = self._hits.get(client_key)
            if bucket is None:
                while len(self._hits) >= self.max_clients:
                    self._hits.popitem(last=False)
                bucket = deque()
                self._hits[client_key] = bucket
            else:
                self._hits.move_to_end(client_key)

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_requests:
                retry_after = max(0.0, self.window_s - (ts - bucket[0]))
                return False, retry_after

            bucket.append(ts)
            return True, 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


LOG_RATE_LIMITER = SlidingWindowRateLimiter()
TELEMETRY_RATE_LIMITER = SlidingWindowRateLimiter(max_requests=20, window_s=60.0)


def _discover_local_hosts() -> set[str]:
    hosts = {"localhost", "127.0.0.1", "[::1]", "::1"}
    try:
        hostname = socket.gethostname()
        if hostname:
            hosts.add(hostname.lower())
            for info in socket.getaddrinfo(hostname, None):
                ip = info[4][0]
                if ":" in ip:
                    hosts.add(f"[{ip.lower()}]")
                else:
                    hosts.add(ip.lower())
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            local_ip = s.getsockname()[0]
            if local_ip:
                hosts.add(local_ip.lower())
    except OSError:
        pass
    return hosts


def build_allowed_host_authorities(port: int) -> set[str]:
    """
    Explicit allowlist of valid Host authorities (defends against DNS rebinding).
    Operators deploying behind a reverse proxy can add hosts via NIVIS_ALLOWED_HOSTS
    (comma-separated, e.g. 'nivis.example.com,nivis.example.com:443').
    """
    allowed: set[str] = set()
    for h in _discover_local_hosts():
        allowed.add(h)
        if not (h.startswith("[") and "]:" in h) and (":" not in h or h.startswith("[")):
            allowed.add(f"{h}:{port}")
    extra = os.environ.get("NIVIS_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        cleaned = item.strip().lower()
        if cleaned:
            allowed.add(cleaned)
    return allowed


def _severity_from_ohi(ohi_val: float | None) -> str:
    if ohi_val is None:
        return "UNKNOWN"
    if ohi_val >= 1.8:
        return "CRITICAL"
    return "HIGH" if ohi_val > 1.15 else "LOW"


def _is_qualifying_live_gps_pass(p: dict) -> bool:
    return (
        bool(p.get("is_qualifying_live_gps"))
        and (p.get("ohi") or 0) > 1.15
        and (p.get("speed_kmh") or 0) > 0
        and (p.get("d_vis_m") or 0) > 0
        and p.get("gps_accuracy_m") is not None
        and 0 <= p["gps_accuracy_m"] <= 25
    )


def _pass_qualifies_for_near_miss(p: dict) -> bool:
    if not p.get("near_miss_type"):
        return False
    if p.get("is_qualifying_live_gps"):
        return _is_qualifying_live_gps_pass(p)
    return True


def _recompute_event_from_passes_locked(event: dict, passes: list[dict]) -> None:
    """Recompute aggregate event fields and two-pass consensus tag from active non-revoked passes."""
    passes.sort(key=lambda p: (p["mono_s"], p["utc"]))
    primary = passes[0]
    ohi_vals = [p["ohi"] for p in passes if p["ohi"] is not None]
    dvis_vals = [p["d_vis_m"] for p in passes if p["d_vis_m"] is not None]
    speed_vals = [p["speed_kmh"] for p in passes if p["speed_kmh"] is not None]
    acc_vals = [p["gps_accuracy_m"] for p in passes if p["gps_accuracy_m"] is not None]

    peak_ohi = round(max(ohi_vals), 2) if ohi_vals else None
    min_dvis = round(min(dvis_vals), 1) if dvis_vals else None
    avg_speed = round(sum(speed_vals) / len(speed_vals), 1) if speed_vals else None
    # A camera fix alone is not evidence of a hazard.
    qualifying_count = sum(1 for p in passes if _is_qualifying_live_gps_pass(p))
    consensus_status, confirmation_basis = evaluate_consensus_status(qualifying_count)

    event["name"] = primary["name"]
    event["district"] = primary["district"]
    event["lat"], event["lon"] = primary["lat"], primary["lon"]
    # Keep related measurements from one surviving pass, prioritizing qualified compound near-misses.
    strongest = max(passes, key=lambda p: (
        _pass_qualifies_for_near_miss(p) and p.get("near_miss_type") == "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE",
        _pass_qualifies_for_near_miss(p),
        _is_qualifying_live_gps_pass(p),
        p["ohi"] or 0,
    ))
    strongest_nm_ok = _pass_qualifies_for_near_miss(strongest)
    event["dominant_hazard"] = strongest["hazard"]
    event["near_miss_type"] = strongest.get("near_miss_type") if strongest_nm_ok else None
    for field in ("harsh_brake_g", "pavement_roughness_index", "iri_proxy_m_per_km"):
        event[field] = strongest.get(field)
    event["proactive_near_miss"] = bool(event["near_miss_type"])
    event["geofence_qualified"] = (qualifying_count > 0) if primary["is_qualifying_live_gps"] else False
    compound = event["near_miss_type"] == "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE"
    event["est_fix_cost_inr"] = 115000 if compound else 85000
    if compound:
        event["recommended_fix"] = "Proactive Near-Miss: resurface rough patch + anti-glare screen + solar studs"
    elif event["proactive_near_miss"]:
        event["recommended_fix"] = "Proactive Near-Miss: anti-glare screen + rumble strips + reflective chevrons"
    else:
        event["recommended_fix"] = "Audit for anti-glare screen / retroreflective studs / night speed limit"
    event["avg_night_speed_kmh"] = avg_speed
    event["measured_d_vis_m"] = min_dvis
    event["peak_ohi"] = peak_ohi
    event["severity"] = (
        "CRITICAL" if any(_pass_qualifies_for_near_miss(p) and (p["ohi"] or 0) >= 1.5 for p in passes)
        else _severity_from_ohi(peak_ohi)
    )
    event["gps_accuracy_m"] = round(min(acc_vals), 1) if acc_vals else None
    event["visibility_basis"] = "modelled_estimate" if min_dvis is not None else "unassessable"
    event["pass_count"] = len(passes)
    event["glare_events_per_night"] = len(passes)
    event["consensus_status"] = consensus_status
    event["confirmation_basis"] = confirmation_basis
    event["first_observed_utc"] = passes[0]["utc"]
    event["last_observed_utc"] = passes[-1]["utc"]

    EVENT_META[event["id"]] = {
        "last_observed_mono_s": max(p["mono_s"] for p in passes),
        "is_live_gps": primary["is_qualifying_live_gps"],
        "input_mode": primary["input_mode"],
    }


def _find_nearby_event_locked(
    lat: float,
    lon: float,
    is_live_gps: bool,
    input_mode: str,
) -> tuple[dict, float] | None:
    """
    Find the closest compatible live event within SPATIAL_DEDUP_RADIUS_M.
    Live GPS observations only match other live GPS observations so simulated/demo
    logs can never suppress or falsely confirm real camera observations.
    """
    best_event = None
    best_dist = SPATIAL_DEDUP_RADIUS_M + 1.0
    for ev in LIVE_LOGGED_EVENTS:
        meta = EVENT_META.get(ev["id"])
        if meta is None:
            continue
        if is_live_gps:
            if not meta["is_live_gps"]:
                continue
        else:
            if meta["is_live_gps"] or meta["input_mode"] != input_mode:
                continue
        dist_m = haversine_distance_m(lat, lon, ev["lat"], ev["lon"])
        if dist_m <= SPATIAL_DEDUP_RADIUS_M and dist_m < best_dist:
            best_dist = dist_m
            best_event = ev
    if best_event is None:
        return None
    return best_event, best_dist


def _record_live_event_locked(event: dict, pass_record: dict) -> None:
    while len(LIVE_LOGGED_EVENTS) >= MAX_LIVE_EVENTS:
        evicted = LIVE_LOGGED_EVENTS.pop(0)
        evicted_id = evicted["id"]
        evicted_keys = EVENT_ID_TO_IDEM_KEYS.pop(evicted_id, set())
        for key in evicted_keys:
            LOG_IDEMPOTENCY_INDEX.pop(key, None)
        EVENT_PASSES.pop(evicted_id, None)
        EVENT_META.pop(evicted_id, None)

    idem_key = pass_record["idempotency_key"]
    ev_id = event["id"]
    EVENT_PASSES[ev_id] = [pass_record]
    _recompute_event_from_passes_locked(event, EVENT_PASSES[ev_id])
    LIVE_LOGGED_EVENTS.append(event)
    LOG_IDEMPOTENCY_INDEX[idem_key] = event
    LOG_IDEMPOTENCY_INDEX.move_to_end(idem_key)
    EVENT_ID_TO_IDEM_KEYS[ev_id] = {idem_key}


def _append_pass_to_event_locked(event: dict, pass_record: dict) -> None:
    ev_id = event["id"]
    idem_key = pass_record["idempotency_key"]
    passes = EVENT_PASSES.setdefault(ev_id, [])
    passes.append(pass_record)
    _recompute_event_from_passes_locked(event, passes)
    LOG_IDEMPOTENCY_INDEX[idem_key] = event
    LOG_IDEMPOTENCY_INDEX.move_to_end(idem_key)
    EVENT_ID_TO_IDEM_KEYS.setdefault(ev_id, set()).add(idem_key)


def _revoke_live_event_locked(idempotency_key: str) -> bool:
    """Tombstone idempotency_key and purge its observation pass (demoting or removing event as needed)."""
    while len(REVOKED_IDEMPOTENCY_KEYS) >= MAX_REVOKED_KEYS:
        REVOKED_IDEMPOTENCY_KEYS.popitem(last=False)
    REVOKED_IDEMPOTENCY_KEYS[idempotency_key] = None
    REVOKED_IDEMPOTENCY_KEYS.move_to_end(idempotency_key)

    existing = LOG_IDEMPOTENCY_INDEX.pop(idempotency_key, None)
    if existing is None:
        return False
    ev_id = existing.get("id")
    if ev_id is None:
        return False

    keys = EVENT_ID_TO_IDEM_KEYS.get(ev_id)
    if keys is not None:
        keys.discard(idempotency_key)

    passes = EVENT_PASSES.get(ev_id)
    if passes is not None:
        EVENT_PASSES[ev_id] = [p for p in passes if p["idempotency_key"] != idempotency_key]
        remaining = EVENT_PASSES[ev_id]
    else:
        remaining = []

    if not remaining:
        EVENT_PASSES.pop(ev_id, None)
        EVENT_META.pop(ev_id, None)
        EVENT_ID_TO_IDEM_KEYS.pop(ev_id, None)
        for idx, ev in enumerate(LIVE_LOGGED_EVENTS):
            if ev.get("id") == ev_id:
                LIVE_LOGGED_EVENTS.pop(idx)
                break
    else:
        _recompute_event_from_passes_locked(existing, remaining)
    return True


def _parse_optional_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def _clean_text(value, default: str) -> str:
    if not isinstance(value, str):
        return default
    text = value.strip()
    return text if text else default


class _DeadlineReader:
    """Wraps socket rfile to enforce a total wall-clock deadline across request-line, headers, body, and draining."""

    def __init__(self, raw_rfile, sock, deadline: float):
        self._raw = raw_rfile
        self._sock = sock
        self._deadline = deadline
        self._buf = bytearray()

    def set_deadline(self, deadline: float) -> None:
        self._deadline = deadline

    def _fill(self, max_bytes: int = 4096) -> int:
        rem = self._deadline - time.monotonic()
        if rem <= 0:
            raise TimeoutError("Request deadline exceeded")
        self._sock.settimeout(rem)
        chunk = self._raw.read1(max_bytes)
        if chunk:
            self._buf.extend(chunk)
        return len(chunk)

    def readline(self, limit: int = -1) -> bytes:
        while True:
            nl = self._buf.find(b"\n")
            if nl != -1:
                end = nl + 1
                if limit >= 0 and end > limit:
                    end = limit
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            if limit >= 0 and len(self._buf) >= limit:
                out = bytes(self._buf[:limit])
                del self._buf[:limit]
                return out
            if self._fill() == 0:
                out = bytes(self._buf)
                self._buf.clear()
                return out

    def read1(self, limit: int = 4096) -> bytes:
        if self._buf:
            n = len(self._buf) if limit < 0 else min(len(self._buf), limit)
            out = bytes(self._buf[:n])
            del self._buf[:n]
            return out
        rem = self._deadline - time.monotonic()
        if rem <= 0:
            raise TimeoutError("Request deadline exceeded")
        self._sock.settimeout(rem)
        return self._raw.read1(4096 if limit < 0 else limit)

    def read(self, limit: int = -1) -> bytes:
        out = bytearray()
        while limit < 0 or len(out) < limit:
            want = 4096 if limit < 0 else min(limit - len(out), 4096)
            chunk = self.read1(want)
            if not chunk:
                break
            out.extend(chunk)
        return bytes(out)

    def close(self) -> None:
        self._raw.close()


class BoundedThreadingHTTPServer(HTTPServer):
    """
    Bounded worker-pool HTTP server preventing thread-exhaustion DoS under
    concurrent slow or heavy clients. Rejects excess admissions with HTTP 503.
    """

    allow_reuse_address = True
    request_queue_size = 256

    def __init__(
        self,
        server_address,
        RequestHandlerClass,
        max_workers: int = MAX_CONCURRENT_WORKERS,
        max_pending: int = MAX_PENDING_CONNECTIONS,
        allowed_hosts: set[str] | None = None,
        log_rate_limiter: SlidingWindowRateLimiter | None = None,
    ):
        self._max_workers = max(1, int(max_workers))
        self._max_pending = max(0, int(max_pending))
        self._admission_sem = threading.BoundedSemaphore(self._max_workers + self._max_pending)
        self._executor = ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="nivis-http")
        self.log_rate_limiter = log_rate_limiter if log_rate_limiter is not None else LOG_RATE_LIMITER
        super().__init__(server_address, RequestHandlerClass)
        bound_port = self.server_address[1]
        self.allowed_hosts = allowed_hosts if allowed_hosts is not None else build_allowed_host_authorities(bound_port)

    def _run_request(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)
            self._admission_sem.release()

    def process_request(self, request, client_address):
        if not self._admission_sem.acquire(blocking=False):
            try:
                request.settimeout(0.5)
                body = b'{"error": "Server busy, too many concurrent connections"}'
                sec_hdrs = "".join(f"{k}: {v}\r\n" for k, v in SECURITY_HEADERS.items()).encode("ascii")
                resp = (
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: application/json; charset=utf-8\r\n"
                    b"Retry-After: 2\r\n"
                    + sec_hdrs
                    + b"Connection: close\r\n"
                    + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
                    + body
                )
                request.sendall(resp)
                try:
                    request.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
            except OSError:
                pass
            finally:
                self.close_request(request)
            return
        try:
            self._executor.submit(self._run_request, request, client_address)
        except RuntimeError:
            self._admission_sem.release()
            self.shutdown_request(request)

    def server_close(self):
        try:
            super().server_close()
        finally:
            self._executor.shutdown(wait=False, cancel_futures=True)


class NivisHandler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = REQUEST_TIMEOUT_S

    def __init__(self, *args, **kwargs):
        self._req_deadline = 0.0
        self._response_started = False
        self._req_start_mono = 0.0
        self._request_id = ""
        self._last_status = 0
        self._last_latency_ms = 0.0
        self._requests_handled = 0
        super().__init__(*args, directory=os.path.join(ROOT_DIR, "static"), **kwargs)

    def setup(self):
        super().setup()
        self._req_deadline = time.monotonic() + REQUEST_TIMEOUT_S
        self.rfile = _DeadlineReader(self.rfile, self.connection, self._req_deadline)

    def send_response(self, code, message=None):
        self._response_started = True
        self._last_status = int(code)
        if self._req_start_mono > 0.0:
            self._last_latency_ms = round((time.monotonic() - self._req_start_mono) * 1000.0, 2)
        super().send_response(code, message)

    def log_message(self, format, *args):
        if os.environ.get("NIVIS_QUIET_LOGS", "").strip() == "1":
            return
        if os.environ.get("NIVIS_LOG_FORMAT", "json").strip().lower() == "text":
            return super().log_message(format, *args)
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": "warn" if self._last_status >= 400 else "info",
            "request_id": self._request_id or "-",
            "method": getattr(self, "command", "-") or "-",
            "path": (getattr(self, "path", "/") or "/").split("?", 1)[0],
            "status": self._last_status,
            "latency_ms": self._last_latency_ms,
            "client": self.address_string(),
        }
        try:
            sys.stderr.write(json.dumps(record, separators=(",", ":")) + "\n")
        except OSError:
            pass

    def parse_request(self):
        try:
            ok = super().parse_request()
            if ok:
                inbound_id = (self.headers.get("X-Request-Id") or "").strip()
                self._request_id = inbound_id if _SAFE_REQUEST_ID_RE.match(inbound_id) else secrets.token_hex(8)
            return ok
        except TimeoutError:
            self.close_connection = True
            if not self._response_started:
                if not getattr(self, "request_version", None) or self.request_version == "HTTP/0.9":
                    self.request_version = self.protocol_version
                try:
                    self._send_json({"error": "Request read timed out"}, status=408)
                except OSError:
                    pass
            return False

    def handle_one_request(self):
        self._req_start_mono = time.monotonic()
        self._req_deadline = self._req_start_mono + REQUEST_TIMEOUT_S
        self._response_started = False
        self._request_id = secrets.token_hex(8)
        self._last_status = 0
        self._last_latency_ms = 0.0
        if isinstance(self.rfile, _DeadlineReader):
            self.rfile.set_deadline(self._req_deadline)
        try:
            res = super().handle_one_request()
            if self._response_started:
                self._requests_handled += 1
            return res
        except TimeoutError:
            self.close_connection = True
            if not self._response_started and self._requests_handled == 0:
                try:
                    self._send_json({"error": "Request read timed out"}, status=408)
                except OSError:
                    pass
        except OSError:
            self.close_connection = True
        finally:
            if self._response_started and self._req_start_mono > 0.0:
                lat_ms = round((time.monotonic() - self._req_start_mono) * 1000.0, 2)
                SERVER_METRICS.record(getattr(self, "path", "/"), self._last_status, lat_ms)

    def _allowed_hosts(self) -> set[str]:
        hosts = getattr(self.server, "allowed_hosts", None)
        if hosts is not None:
            return hosts
        port = self.server.server_address[1]
        return build_allowed_host_authorities(port)

    def _expected_scheme(self) -> str:
        """
        Determines the externally visible request scheme for strict same-origin checking.
        Defaults to 'http'. Supports explicit NIVIS_EXTERNAL_SCHEME ('http'|'https') or
        X-Forwarded-Proto ONLY when NIVIS_TRUST_PROXY=1 is configured.
        """
        configured = os.environ.get("NIVIS_EXTERNAL_SCHEME", "").strip().lower()
        if configured in ("http", "https"):
            return configured
        if os.environ.get("NIVIS_TRUST_PROXY", "").strip() == "1":
            xfp = (self.headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
            if xfp in ("http", "https"):
                return xfp
        return "http"

    def _validate_host_and_origin(self) -> tuple[bool, str | None]:
        host_header = (self.headers.get("Host") or "").strip().lower()
        if not host_header or host_header not in self._allowed_hosts():
            return False, "Disallowed Host header (DNS rebinding protection)"

        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site == "cross-site":
            return False, "Cross-site POST rejected (CSRF protection)"

        origin = self.headers.get("Origin")
        if origin is not None:
            origin_clean = origin.strip()
            parsed_origin = urlparse(origin_clean)
            expected_scheme = self._expected_scheme()
            if (
                not origin_clean
                or origin_clean.lower() == "null"
                or parsed_origin.scheme.lower() != expected_scheme
                or not parsed_origin.netloc
                or parsed_origin.netloc.lower() != host_header
            ):
                return False, "Cross-origin or cross-scheme POST rejected"
        return True, None

    def _read_exact_with_deadline(self, length: int) -> bytes:
        buf = bytearray()
        while len(buf) < length:
            chunk = self.rfile.read1(min(length - len(buf), 4096))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    def _drain_with_deadline(self, length: int) -> None:
        remaining = min(length, MAX_DRAIN_BYTES)
        while remaining > 0:
            chunk = self.rfile.read1(min(remaining, 16384))
            if not chunk:
                break
            remaining -= len(chunk)

    def _drain_small_body_if_present(self) -> None:
        raw_cl = (self.headers.get("Content-Length") or "").strip()
        if raw_cl.isascii() and raw_cl.isdigit() and len(raw_cl) <= MAX_CONTENT_LENGTH_DIGITS:
            cl = int(raw_cl)
            if 0 < cl <= MAX_DRAIN_BYTES:
                try:
                    self._drain_with_deadline(cl)
                except (TimeoutError, OSError):
                    pass
        elif self.headers.get("Transfer-Encoding") is not None:
            # Best-effort short non-blocking drain for small chunked bodies so Windows loopback reads 501 cleanly
            try:
                old_timeout = self.connection.gettimeout()
                self.connection.settimeout(0.05)
                try:
                    self.rfile.read1(4096)
                except (TimeoutError, OSError):
                    pass
                finally:
                    self.connection.settimeout(old_timeout)
            except OSError:
                pass

    def _maybe_compress(self, raw: bytes, content_type: str) -> tuple[bytes, str | None]:
        if not get_feature_flags()["brotli_or_gzip"]:
            return raw, None
        if len(raw) < MIN_COMPRESS_BYTES:
            return raw, None
        ctype_base = content_type.split(";", 1)[0].strip().lower()
        if not any(ctype_base.startswith(p) for p in _COMPRESSIBLE_PREFIXES):
            return raw, None
        accept = (self.headers.get("Accept-Encoding") or "").lower()
        if not accept:
            return raw, None
        encodings = {part.split(";", 1)[0].strip() for part in accept.split(",")}
        if _BROTLI is not None and "br" in encodings:
            return _BROTLI.compress(raw, quality=4), "br"
        if "gzip" in encodings:
            return gzip.compress(raw, compresslevel=6), "gzip"
        return raw, None

    @staticmethod
    def _compute_etag(raw: bytes) -> str:
        return f'"{hashlib.sha256(raw).hexdigest()[:24]}"'

    def _matches_if_none_match(self, etag: str) -> bool:
        inm = (self.headers.get("If-None-Match") or "").strip()
        if not inm:
            return False
        if inm == "*":
            return True
        candidates = [c.strip() for c in inm.split(",")]
        return etag in candidates or f"W/{etag}" in candidates

    def _send_json(
        self,
        payload: dict | list,
        status: int = 200,
        extra_headers: dict[str, str] | None = None,
        cache_control: str | None = None,
        use_etag: bool = False,
    ):
        raw = json.dumps(payload, indent=2).encode("utf-8")
        etag = self._compute_etag(raw) if (use_etag and status == 200) else None
        if etag and self._matches_if_none_match(etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            if cache_control:
                self.send_header("Cache-Control", cache_control)
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", "0")
            self.end_headers()
            self.wfile.flush()
            return

        body, encoding = self._maybe_compress(raw, "application/json")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if encoding:
            self.send_header("Content-Encoding", encoding)
            self.send_header("Vary", "Accept-Encoding")
        if etag:
            self.send_header("ETag", etag)
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        if extra_headers:
            for hk, hv in extra_headers.items():
                self.send_header(hk, hv)
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        if self.close_connection:
            try:
                self.connection.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def _static_cache_control(self) -> str | None:
        raw_path = (getattr(self, "path", "") or "").split("?", 1)[0]
        if raw_path in ("", "/", "/index.html", "/sw.js"):
            return "no-cache"
        if raw_path.startswith(("/css/", "/js/", "/audio/")) or raw_path in ("/icon.svg", "/manifest.json"):
            return "public, max-age=300"
        return None

    def end_headers(self):
        for hk, hv in SECURITY_HEADERS.items():
            self.send_header(hk, hv)
        if self._expected_scheme() == "https" or os.environ.get("NIVIS_FORCE_HTTPS", "").strip() == "1":
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if self._request_id:
            self.send_header("X-Request-Id", self._request_id)
        if self._response_started:
            self.send_header("X-Response-Time-Ms", f"{self._last_latency_ms:.2f}")
        existing_hdrs = {
            line.split(b":", 1)[0].strip().lower()
            for line in getattr(self, "_headers_buffer", [])
            if b":" in line
        }
        if b"cache-control" not in existing_hdrs:
            cc = self._static_cache_control()
            if cc:
                self.send_header("Cache-Control", cc)
        super().end_headers()

    def _client_rate_limit_key(self) -> str:
        if os.environ.get("NIVIS_TRUST_PROXY", "").strip() == "1":
            xff = (self.headers.get("X-Forwarded-For") or "").split(",", 1)[0].strip()
            if xff:
                return xff
        return str(self.client_address[0]) if self.client_address else "unknown"

    def _send_file(
        self,
        abs_path: str,
        download_name: str | None = None,
        cache_control: str = "public, max-age=300",
    ):
        try:
            st = os.stat(abs_path)
        except OSError:
            self.send_error(404, "File not found")
            return
        if not os.path.isfile(abs_path):
            self.send_error(404, "File not found")
            return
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

        mtime, fsize = st.st_mtime, st.st_size
        with _STATIC_CACHE_LOCK:
            cached = _STATIC_FILE_CACHE.get(abs_path)
        if cached is not None and cached[0] == mtime and cached[1] == fsize:
            raw, etag, gz_bytes, br_bytes = cached[2], cached[3], cached[4], cached[5]
        else:
            with open(abs_path, "rb") as f:
                raw = f.read()
            etag = self._compute_etag(raw)
            ctype_base = ctype.split(";", 1)[0].strip().lower()
            compressible = len(raw) >= MIN_COMPRESS_BYTES and any(ctype_base.startswith(p) for p in _COMPRESSIBLE_PREFIXES)
            gz_bytes = gzip.compress(raw, compresslevel=6) if compressible else None
            br_bytes = _BROTLI.compress(raw, quality=4) if (compressible and _BROTLI is not None) else None
            if len(raw) <= 2 * 1024 * 1024:
                with _STATIC_CACHE_LOCK:
                    if len(_STATIC_FILE_CACHE) > 64:
                        _STATIC_FILE_CACHE.clear()
                    _STATIC_FILE_CACHE[abs_path] = (mtime, fsize, raw, etag, gz_bytes, br_bytes)

        if not download_name and self._matches_if_none_match(etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", "0")
            self.end_headers()
            self.wfile.flush()
            return

        body, encoding = raw, None
        if get_feature_flags()["brotli_or_gzip"] and (gz_bytes is not None or br_bytes is not None):
            accept = (self.headers.get("Accept-Encoding") or "").lower()
            if accept:
                encs = {part.split(";", 1)[0].strip() for part in accept.split(",")}
                if br_bytes is not None and "br" in encs:
                    body, encoding = br_bytes, "br"
                elif gz_bytes is not None and "gzip" in encs:
                    body, encoding = gz_bytes, "gzip"

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if encoding:
            self.send_header("Content-Encoding", encoding)
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(body)))
        if download_name:
            self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        if self.close_connection:
            try:
                self.connection.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/api/health", "/healthz"):
            with STATE_LOCK:
                live_count = len(LIVE_LOGGED_EVENTS)
            max_w = getattr(self.server, "_max_workers", MAX_CONCURRENT_WORKERS)
            flags = get_feature_flags()
            comp = (["br", "gzip"] if _BROTLI is not None else ["gzip"]) if flags["brotli_or_gzip"] else []
            return self._send_json(
                {
                    "status": "ok",
                    "service": "NIVIS",
                    "uptime_s": round(time.monotonic() - SERVER_START_MONO, 2),
                    "max_workers": max_w,
                    "live_logged_events": live_count,
                    "compression_supported": comp,
                    "features": flags,
                    "metrics": SERVER_METRICS.snapshot(),
                },
                cache_control="no-store",
            )

        if path == "/api/benchmark":
            report_path = os.path.join(ROOT_DIR, "results", "synthetic_stress_test.json")
            # Synchronize benchmark generation & reads so concurrent requests never corrupt shared files
            with BENCHMARK_LOCK:
                if not os.path.isfile(report_path):
                    from scripts.benchmark_failures import run_benchmark
                    data = run_benchmark(output_dir=os.path.join(ROOT_DIR, "results"))
                else:
                    with open(report_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
            return self._send_json(data, cache_control="no-cache", use_etag=True)

        if path == "/api/benchmark/real":
            real_path = os.path.join(ROOT_DIR, "results", "real_indian_benchmark.json")
            if not os.path.isfile(real_path):
                return self._send_json({"error": "Real Indian benchmark report not found"}, status=404)
            with open(real_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return self._send_json(data, cache_control="no-cache", use_etag=True)

        if path == "/api/sanjaya/geojson":
            with STATE_LOCK:
                snapshot = [dict(event) for event in LIVE_LOGGED_EVENTS]
            return self._send_json(build_sanjaya_geojson(snapshot), cache_control="no-store")

        if path == "/api/sanjaya/download":
            with STATE_LOCK:
                snapshot = [dict(event) for event in LIVE_LOGGED_EVENTS]
            payload = build_sanjaya_geojson(snapshot)
            raw = json.dumps(payload, indent=2).encode("utf-8")
            body, encoding = self._maybe_compress(raw, "application/geo+json")
            self.send_response(200)
            self.send_header("Content-Type", "application/geo+json")
            if encoding:
                self.send_header("Content-Encoding", encoding)
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Disposition", 'attachment; filename="nivis_odisha_sanjaya.geojson"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            return

        if path == "/api/corridors":
            qs = parse_qs(parsed.query, keep_blank_values=True)
            offset = 0
            limit = None
            if "offset" in qs:
                raw_off = qs["offset"][0].strip()
                if not raw_off.isascii() or not raw_off.isdigit():
                    return self._send_json({"error": "offset must be a non-negative integer"}, status=400)
                offset = int(raw_off)
            if "limit" in qs:
                raw_lim = qs["limit"][0].strip()
                if not raw_lim.isascii() or not raw_lim.isdigit():
                    return self._send_json({"error": "limit must be a positive integer"}, status=400)
                limit = int(raw_lim)
                if limit < 1 or limit > MAX_PAGE_LIMIT:
                    return self._send_json({"error": f"limit must be between 1 and {MAX_PAGE_LIMIT}"}, status=400)

            with STATE_LOCK:
                snapshot = [dict(event) for event in LIVE_LOGGED_EVENTS]
            all_corridors = ODISHA_NIGHT_CORRIDORS + snapshot
            total = len(all_corridors)
            if limit is None:
                sliced = all_corridors[offset:]
                eff_limit = len(sliced)
                has_more = False
            else:
                sliced = all_corridors[offset : offset + limit]
                eff_limit = limit
                has_more = (offset + limit) < total
            return self._send_json(
                {
                    "corridors": sliced,
                    "pagination": {
                        "total": total,
                        "limit": eff_limit,
                        "offset": offset,
                        "has_more": has_more,
                    },
                },
                cache_control="no-store",
            )

        if path == "/api/sanjaya/geofence":
            qs = parse_qs(parsed.query, keep_blank_values=True)
            lat_q = _parse_optional_float(qs["lat"][0].strip()) if "lat" in qs else None
            lon_q = _parse_optional_float(qs["lon"][0].strip()) if "lon" in qs else None
            if lat_q is None or lon_q is None or not (-90.0 <= lat_q <= 90.0) or not (-180.0 <= lon_q <= 180.0):
                return self._send_json(
                    {"error": "Valid lat ([-90, 90]) and lon ([-180, 180]) query parameters are required"},
                    status=400,
                )
            radius_m = 500.0
            if "radius_m" in qs:
                rad_q = _parse_optional_float(qs["radius_m"][0].strip())
                if rad_q is None or not (50.0 <= rad_q <= 5000.0):
                    return self._send_json(
                        {"error": "radius_m must be a finite number between 50 and 5000 meters"},
                        status=400,
                    )
                radius_m = rad_q
            with STATE_LOCK:
                snapshot = [dict(event) for event in LIVE_LOGGED_EVENTS]
            alert = find_nearest_blackspot(lat_q, lon_q, ODISHA_NIGHT_CORRIDORS + snapshot, radius_m=radius_m)
            return self._send_json(alert, cache_control="no-store")

        if path == "/api/ddhi/optimize":
            qs = parse_qs(parsed.query, keep_blank_values=True)
            budget_inr = 500000
            if "budget_inr" in qs:
                raw_b = qs["budget_inr"][0].strip()
                if not raw_b.isascii() or not raw_b.isdigit():
                    return self._send_json({"error": "budget_inr must be a positive integer in INR"}, status=400)
                budget_inr = int(raw_b)
                if budget_inr < 50000 or budget_inr > 50000000:
                    return self._send_json(
                        {"error": "budget_inr must be between 50000 and 50000000 INR"},
                        status=400,
                    )
            with STATE_LOCK:
                snapshot = [dict(event) for event in LIVE_LOGGED_EVENTS]
            result = optimize_ddhi_budget(ODISHA_NIGHT_CORRIDORS + snapshot, budget_inr=budget_inr)
            return self._send_json(result, cache_control="no-store")

        if path == "/assets/benchmark_charts.png":
            chart_path = os.path.join(ROOT_DIR, "results", "benchmark_charts.png")
            with BENCHMARK_LOCK:
                if not os.path.isfile(chart_path):
                    self.send_error(404, "File not found")
                    return
                with open(chart_path, "rb") as f:
                    chart_bytes = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(chart_bytes)))
            self.end_headers()
            self.wfile.write(chart_bytes)
            return

        if path == "/assets/nir_pod_schematic.svg":
            return self._send_file(os.path.join(ROOT_DIR, "hardware", "nir_pod_schematic.svg"))

        if path.startswith("/assets/real_proof_frames/"):
            fname = path.rsplit("/", 1)[-1]
            if fname in {"proof_daytime.png", "proof_dusk.png", "proof_night.png", "proof_rain.png"}:
                return self._send_file(os.path.join(ROOT_DIR, "results", "real_proof_frames", fname))
            self.send_error(404, "File not found")
            return

        # Serve static PWA files via cached, compressed _send_file with strict path containment
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        static_root = os.path.realpath(os.path.join(ROOT_DIR, "static"))
        candidate = os.path.realpath(os.path.join(static_root, rel))
        try:
            inside = os.path.commonpath([static_root, candidate]) == static_root
        except ValueError:
            inside = False
        if inside and os.path.isfile(candidate):
            cc = self._static_cache_control() or "public, max-age=300"
            return self._send_file(candidate, cache_control=cc)

        return super().do_GET()

    def do_POST(self):
        global LIVE_EVENT_SEQ
        parsed = urlparse(self.path)

        if self._req_deadline and time.monotonic() >= self._req_deadline:
            self.close_connection = True
            return self._send_json({"error": "Request read timed out"}, status=408)

        # Host allowlist (DNS rebinding defense) + strict scheme & authority Origin validation
        ok_origin, origin_err = self._validate_host_and_origin()
        if not ok_origin:
            self.close_connection = True
            self._drain_small_body_if_present()
            return self._send_json({"error": origin_err}, status=403)

        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self.close_connection = True
            self._drain_small_body_if_present()
            return self._send_json({"error": "Content-Type must be application/json"}, status=415)

        if self.headers.get("Transfer-Encoding") is not None:
            self.close_connection = True
            self._drain_small_body_if_present()
            return self._send_json({"error": "Transfer-Encoding is not supported"}, status=501)

        cl_headers = self.headers.get_all("Content-Length") or []
        if len(cl_headers) > 1:
            self.close_connection = True
            return self._send_json({"error": "Duplicate Content-Length headers"}, status=400)
        if len(cl_headers) == 0:
            length = 0
        else:
            raw_len = cl_headers[0].strip()
            if (
                not raw_len
                or len(raw_len) > MAX_CONTENT_LENGTH_DIGITS
                or not raw_len.isascii()
                or not raw_len.isdigit()
            ):
                self.close_connection = True
                return self._send_json({"error": "Invalid Content-Length header"}, status=400)
            length = int(raw_len)

        if length == 0:
            self.close_connection = True
            return self._send_json({"error": "Request body is required"}, status=400)

        if length > MAX_BODY_BYTES:
            self.close_connection = True
            try:
                self._drain_with_deadline(length)
            except (TimeoutError, OSError):
                pass
            return self._send_json({"error": f"Request body too large (max {MAX_BODY_BYTES} bytes)"}, status=413)

        try:
            body = self._read_exact_with_deadline(length)
        except (TimeoutError, OSError):
            self.close_connection = True
            return self._send_json({"error": "Request body read timed out"}, status=408)

        if len(body) != length:
            self.close_connection = True
            return self._send_json({"error": "Incomplete request body"}, status=400)

        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
            return self._send_json({"error": "Invalid JSON body"}, status=400)
        if not isinstance(data, dict):
            return self._send_json({"error": "JSON body must be an object"}, status=400)

        if parsed.path == "/api/physics":
            def _num_or_default(key: str, default: float | None):
                val = data.get(key)
                if val is None:
                    return default, True
                parsed_num = _parse_optional_float(val)
                return parsed_num, parsed_num is not None

            def _str_or_default(key: str, default: str | None, allowed: set[str] | None = None):
                if key not in data or data[key] is None:
                    return default, True
                val = data[key]
                if not isinstance(val, str):
                    return None, False
                if allowed is not None and val not in allowed:
                    return None, False
                return val, True

            speed_kmh, ok_s = _num_or_default("speed_kmh", None)
            glare_index, ok_g = _num_or_default("glare_index", 0.6)
            road_contrast, ok_rc = _num_or_default("road_contrast", 0.5)
            grade_fraction, ok_gr = _num_or_default("grade_fraction", 0.0)
            curve_radius_m, ok_cr = _num_or_default("curve_radius_m", None)
            posted_limit, ok_pl = _num_or_default("posted_speed_limit_kmh", None)
            gps_age_s, ok_ga = _num_or_default("gps_age_s", None)
            gps_accuracy_m, ok_acc = _num_or_default("gps_accuracy_m", None)
            road_roughness_index, ok_ri = _num_or_default("road_roughness_index", 0.0)
            session_drive_minutes, ok_sdm = _num_or_default("session_drive_minutes", 0.0)
            if not all((ok_s, ok_g, ok_rc, ok_gr, ok_cr, ok_pl, ok_ga, ok_acc, ok_ri, ok_sdm)):
                return self._send_json({"error": "Invalid numeric parameter in /api/physics request"}, status=400)

            raw_circ = data.get("circadian_fatigue_mode")
            if raw_circ is not None and not isinstance(raw_circ, bool):
                return self._send_json({"error": "circadian_fatigue_mode must be a boolean"}, status=400)
            circadian_fatigue_mode = bool(raw_circ) if raw_circ is not None else False

            raw_hour = data.get("local_hour")
            local_hour = None
            if raw_hour is not None:
                if isinstance(raw_hour, bool) or not isinstance(raw_hour, int) or not (0 <= raw_hour <= 23):
                    return self._send_json({"error": "local_hour must be an integer between 0 and 23"}, status=400)
                local_hour = raw_hour

            # Domain range validation (reject negative speeds, negative GPS age/accuracy, out-of-range ratios)
            if speed_kmh is not None and not (0.0 <= speed_kmh <= 250.0):
                return self._send_json({"error": "speed_kmh must be between 0 and 250 km/h"}, status=400)
            if not (0.0 <= glare_index <= 1.0):
                return self._send_json({"error": "glare_index must be between 0.0 and 1.0"}, status=400)
            if not (0.0 <= road_contrast <= 1.0):
                return self._send_json({"error": "road_contrast must be between 0.0 and 1.0"}, status=400)
            if not (-0.30 <= grade_fraction <= 0.30):
                return self._send_json({"error": "grade_fraction must be between -0.30 and 0.30"}, status=400)
            if not (0.0 <= road_roughness_index <= 1.0):
                return self._send_json({"error": "road_roughness_index must be between 0.0 and 1.0"}, status=400)
            if not (0.0 <= session_drive_minutes <= 1440.0):
                return self._send_json({"error": "session_drive_minutes must be between 0 and 1440 minutes"}, status=400)
            if curve_radius_m is not None and not (0.0 < curve_radius_m <= 100000.0):
                return self._send_json({"error": "curve_radius_m must be > 0 and <= 100000 m"}, status=400)
            if posted_limit is not None and not (5.0 <= posted_limit <= 200.0):
                return self._send_json({"error": "posted_speed_limit_kmh must be between 5 and 200 km/h"}, status=400)
            if gps_age_s is not None and not (0.0 <= gps_age_s <= 86400.0):
                return self._send_json({"error": "gps_age_s must be between 0 and 86400 seconds"}, status=400)
            if gps_accuracy_m is not None and not (0.0 <= gps_accuracy_m <= 100000.0):
                return self._send_json({"error": "gps_accuracy_m must be between 0 and 100000 meters"}, status=400)

            vehicle_class, ok_vc = _str_or_default("vehicle_class", "car", set(VEHICLE_PROFILES.keys()))
            weather, ok_w = _str_or_default("weather", "dry", set(WEATHER_FRICTION.keys()))
            sensor_tier, ok_st = _str_or_default("sensor_tier", "tier1_phone_rgb", ALLOWED_SENSOR_TIERS)
            lighting_regime, ok_lr = _str_or_default("lighting_regime", "night_glare", ALLOWED_LIGHTING_REGIMES)
            oncoming_lamp_type, ok_lt = _str_or_default("oncoming_lamp_type", "white_led", ALLOWED_ONCOMING_LAMP_TYPES)
            camera_unass_reason, ok_ur = _str_or_default("camera_unassessable_reason", None)
            raw_live_gps = data.get("live_gps_mode")
            if raw_live_gps is not None and not isinstance(raw_live_gps, bool):
                return self._send_json({"error": "live_gps_mode must be a boolean"}, status=400)
            live_gps_mode = bool(raw_live_gps) if raw_live_gps is not None else False
            if not all((ok_vc, ok_w, ok_st, ok_lr, ok_lt, ok_ur)):
                return self._send_json({"error": "Invalid string/enum parameter in /api/physics request"}, status=400)
            if speed_kmh is None and not live_gps_mode and camera_unass_reason is None:
                return self._send_json(
                    {"error": "speed_kmh is required unless live_gps_mode or camera_unassessable_reason is set"},
                    status=400,
                )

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
            return self._send_json(res.to_dict())

        if parsed.path == "/api/sanjaya/revoke":
            raw_key = data.get("idempotency_key")
            if not isinstance(raw_key, str):
                return self._send_json(
                    {"error": "A non-empty string idempotency_key (max 128 chars) is required"},
                    status=400,
                )
            idempotency_key = raw_key.strip()
            if not idempotency_key or len(idempotency_key) > MAX_IDEMPOTENCY_KEY_LEN:
                return self._send_json(
                    {"error": "A non-empty string idempotency_key (max 128 chars) is required"},
                    status=400,
                )
            with STATE_LOCK:
                purged = _revoke_live_event_locked(idempotency_key)
                total_logs = len(LIVE_LOGGED_EVENTS)
            return self._send_json({"status": "revoked", "purged": purged, "total_live_logs": total_logs})

        if parsed.path == "/api/sanjaya/log":
            if not get_feature_flags()["sanjaya_logging"]:
                return self._send_json(
                    {"error": "Sanjaya logging is disabled by feature flag (NIVIS_FF_SANJAYA_LOGGING=0)"},
                    status=503,
                )
            limiter = getattr(self.server, "log_rate_limiter", LOG_RATE_LIMITER)
            allowed, retry_after_s = limiter.allow(self._client_rate_limit_key())
            if not allowed:
                retry_hdr = str(max(1, math.ceil(retry_after_s)))
                return self._send_json(
                    {
                        "error": "Rate limit exceeded for /api/sanjaya/log",
                        "retry_after_s": round(retry_after_s, 1),
                    },
                    status=429,
                    extra_headers={"Retry-After": retry_hdr},
                )

            raw_key = data.get("idempotency_key")
            if not isinstance(raw_key, str):
                return self._send_json(
                    {"error": "A non-empty string idempotency_key (max 128 chars) is required"},
                    status=400,
                )
            idempotency_key = raw_key.strip()
            if not idempotency_key or len(idempotency_key) > MAX_IDEMPOTENCY_KEY_LEN:
                return self._send_json(
                    {"error": "A non-empty string idempotency_key (max 128 chars) is required"},
                    status=400,
                )

            dup_resp = None
            was_revoked = False
            with STATE_LOCK:
                if idempotency_key in REVOKED_IDEMPOTENCY_KEYS:
                    was_revoked = True
                elif idempotency_key in LOG_IDEMPOTENCY_INDEX:
                    dup_resp = {
                        "status": "duplicate",
                        "duplicate": True,
                        "dedup_reason": "idempotency_key",
                        "event": dict(LOG_IDEMPOTENCY_INDEX[idempotency_key]),
                        "total_live_logs": len(LIVE_LOGGED_EVENTS),
                    }
            if was_revoked:
                return self._send_json({"error": "Log consent revoked for this idempotency_key", "revoked": True}, status=409)
            if dup_resp is not None:
                return self._send_json(dup_resp)

            raw_lat_in = data.get("lat")
            raw_lon_in = data.get("lon")
            raw_lat = _parse_optional_float(raw_lat_in)
            raw_lon = _parse_optional_float(raw_lon_in)
            if (raw_lat_in is not None and (raw_lat is None or not (-90.0 <= raw_lat <= 90.0))) or (
                raw_lon_in is not None and (raw_lon is None or not (-180.0 <= raw_lon <= 180.0))
            ):
                return self._send_json(
                    {"error": "Invalid lat/lon coordinates (lat must be in [-90, 90], lon in [-180, 180])"},
                    status=400,
                )
            has_valid_coords = raw_lat is not None and raw_lon is not None
            raw_mode = data.get("input_mode")
            raw_coord_src = data.get("coordinate_source")
            raw_gps_consent = data.get("gps_consent")
            gps_consent_granted = raw_gps_consent is True
            fallback_match = is_exact_fallback_coords(raw_lat, raw_lon) if has_valid_coords else False

            if has_valid_coords and not fallback_match and not gps_consent_granted:
                return self._send_json(
                    {"error": "Affirmative gps_consent=true is required to store non-fallback coordinates"},
                    status=400,
                )

            raw_speed_in = data.get("speed_kmh")
            speed_val = _parse_optional_float(raw_speed_in)
            if raw_speed_in is not None and (speed_val is None or not (0.0 <= speed_val <= 250.0)):
                return self._send_json({"error": "speed_kmh must be a finite number in [0, 250]"}, status=400)

            raw_dvis_in = data.get("d_vis_m")
            d_vis_val = _parse_optional_float(raw_dvis_in)
            if raw_dvis_in is not None and (d_vis_val is None or not (0.0 < d_vis_val <= 500.0)):
                return self._send_json({"error": "d_vis_m must be a finite number in (0, 500]"}, status=400)

            raw_ohi_in = data.get("ohi")
            ohi_val = _parse_optional_float(raw_ohi_in)
            if raw_ohi_in is not None and (ohi_val is None or not (0.0 <= ohi_val <= 100.0)):
                return self._send_json({"error": "ohi must be a finite number in [0, 100]"}, status=400)

            raw_rough_in = data.get("road_roughness_index")
            rough_val = _parse_optional_float(raw_rough_in)
            if raw_rough_in is not None and (rough_val is None or not (0.0 <= rough_val <= 1.0)):
                return self._send_json({"error": "road_roughness_index must be a finite number in [0.0, 1.0]"}, status=400)

            raw_brake_in = data.get("harsh_brake_g")
            brake_val = _parse_optional_float(raw_brake_in)
            if raw_brake_in is not None and (brake_val is None or not (0.0 <= brake_val <= 3.0)):
                return self._send_json({"error": "harsh_brake_g must be a finite number in [0.0, 3.0]"}, status=400)

            near_miss_type = classify_compound_near_miss(ohi_val, brake_val, rough_val or 0.0)
            proactive_near_miss = near_miss_type is not None
            iri_proxy_val = round(1.5 + 7.5 * rough_val, 1) if rough_val is not None else None

            gps_acc_val = _parse_optional_float(data.get("gps_accuracy_m"))
            if gps_acc_val is not None and gps_acc_val < 0:
                gps_acc_val = None

            provenance = build_session_provenance(
                raw_input_mode=raw_mode,
                raw_coordinate_source=raw_coord_src,
                has_valid_coords=has_valid_coords,
                has_visibility=d_vis_val is not None,
                is_exact_fallback_coords=fallback_match,
            )
            if provenance["coordinate_source"] != "device_gps_unverified":
                gps_acc_val = None

            if not has_valid_coords or provenance["coordinate_source"] == "demo_fallback_khurda":
                lat = DEMO_FALLBACK_COORDS[0]
                lon = DEMO_FALLBACK_COORDS[1]
                coord_precision = "demo_fallback"
            else:
                lat = round(raw_lat, PUBLIC_COORD_DECIMALS)
                lon = round(raw_lon, PUBLIC_COORD_DECIMALS)
                coord_precision = "coarsened_3dp_min_reduction"

            default_district = (
                "Khurda, Odisha (Demo Fallback Coords)"
                if provenance["coordinate_source"] == "demo_fallback_khurda"
                else "Odisha Corridor (Session Log)"
            )
            is_qualifying_live_gps = is_qualifying_live_gps_observation(
                record_type=provenance["record_type"],
                coordinate_source=provenance["coordinate_source"],
                gps_consent=gps_consent_granted,
            )
            now_mono = time.monotonic()
            now_utc = datetime.now(timezone.utc).isoformat()
            pass_record = {
                "lat": lat, "lon": lon,
                "idempotency_key": idempotency_key,
                "mono_s": now_mono,
                "utc": now_utc,
                "name": _clean_text(data.get("name"), "Session Night-Glare Event"),
                "district": _clean_text(data.get("district"), default_district),
                "hazard": _clean_text(data.get("hazard"), "High OHI / glare session event (unverified)"),
                "speed_kmh": round(speed_val, 1) if speed_val is not None else None,
                "d_vis_m": round(d_vis_val, 1) if d_vis_val is not None else None,
                "ohi": round(ohi_val, 2) if ohi_val is not None else None,
                "gps_accuracy_m": round(gps_acc_val, 1) if gps_acc_val is not None else None,
                "pavement_roughness_index": round(rough_val, 3) if rough_val is not None else None,
                "iri_proxy_m_per_km": iri_proxy_val,
                "harsh_brake_g": round(brake_val, 2) if brake_val is not None else None,
                "near_miss_type": near_miss_type,
                "proactive_near_miss": proactive_near_miss,
                "input_mode": provenance["input_mode"],
                "is_qualifying_live_gps": is_qualifying_live_gps,
            }

            dup_resp = None
            was_revoked = False
            event_copy = None
            resp_status = "logged"
            total_logs = 0
            with STATE_LOCK:
                if idempotency_key in REVOKED_IDEMPOTENCY_KEYS:
                    was_revoked = True
                elif idempotency_key in LOG_IDEMPOTENCY_INDEX:
                    dup_resp = {
                        "status": "duplicate",
                        "duplicate": True,
                        "dedup_reason": "idempotency_key",
                        "event": dict(LOG_IDEMPOTENCY_INDEX[idempotency_key]),
                        "total_live_logs": len(LIVE_LOGGED_EVENTS),
                    }
                else:
                    nearby = _find_nearby_event_locked(
                        lat=lat,
                        lon=lon,
                        is_live_gps=is_qualifying_live_gps,
                        input_mode=provenance["input_mode"],
                    )
                    if nearby is not None:
                        existing_ev, _dist_m = nearby
                        existing_meta = EVENT_META[existing_ev["id"]]
                        existing_passes = EVENT_PASSES.get(existing_ev["id"], [])
                        min_gap_s = (
                            min(abs(now_mono - p["mono_s"]) for p in existing_passes)
                            if existing_passes
                            else abs(now_mono - existing_meta["last_observed_mono_s"])
                        )
                        if min_gap_s < TEMPORAL_DEDUP_WINDOW_S:
                            dup_resp = {
                                "status": "duplicate",
                                "duplicate": True,
                                "dedup_reason": "spatial_temporal",
                                "event": dict(existing_ev),
                                "total_live_logs": len(LIVE_LOGGED_EVENTS),
                            }
                        elif is_qualifying_live_gps and existing_meta["is_live_gps"]:
                            _append_pass_to_event_locked(existing_ev, pass_record)
                            event_copy = dict(existing_ev)
                            total_logs = len(LIVE_LOGGED_EVENTS)
                            resp_status = (
                                "confirmed"
                                if existing_ev["consensus_status"] == CONSENSUS_CONFIRMED
                                else "logged"
                            )

                    if dup_resp is None and event_copy is None:
                        LIVE_EVENT_SEQ += 1
                        event = {
                            "id": f"LIVE-LOG-{LIVE_EVENT_SEQ:02d}",
                            "road_type": provenance["road_type"],
                            "record_type": provenance["record_type"],
                            "is_seeded": provenance["is_seeded"],
                            "input_mode": provenance["input_mode"],
                            "coordinate_source": provenance["coordinate_source"],
                            "coordinate_precision": coord_precision,
                            "data_source": provenance["data_source"],
                        }
                        _record_live_event_locked(event, pass_record)
                        event_copy = dict(event)
                        total_logs = len(LIVE_LOGGED_EVENTS)

            if was_revoked:
                return self._send_json({"error": "Log consent revoked for this idempotency_key", "revoked": True}, status=409)
            if dup_resp is not None:
                return self._send_json(dup_resp)
            return self._send_json({"status": resp_status, "duplicate": False, "event": event_copy, "total_live_logs": total_logs})

        if parsed.path == "/api/telemetry/error":
            allowed, retry_after_s = TELEMETRY_RATE_LIMITER.allow(self._client_rate_limit_key())
            if not allowed:
                return self._send_json(
                    {"error": "Rate limit exceeded for /api/telemetry/error"},
                    status=429,
                    extra_headers={"Retry-After": str(max(1, math.ceil(retry_after_s)))},
                )
            kind = _clean_text(data.get("kind"), "client_error")[:48]
            msg = _clean_text(data.get("message"), "unspecified")[:160]
            total_client_errs = SERVER_METRICS.record_client_error()
            if os.environ.get("NIVIS_QUIET_LOGS", "").strip() != "1":
                err_rec = {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "level": "error",
                    "request_id": self._request_id or "-",
                    "event": "client_error",
                    "kind": kind,
                    "message": msg,
                    "total_client_errors": total_client_errs,
                }
                try:
                    sys.stderr.write(json.dumps(err_rec, separators=(",", ":")) + "\n")
                except OSError:
                    pass
            return self._send_json({"status": "recorded", "client_errors": total_client_errs}, status=202)

        self.send_error(404, "Endpoint not found")


def main():
    port = int(os.environ.get("PORT", "8000"))
    server = BoundedThreadingHTTPServer(("0.0.0.0", port), NivisHandler)
    shutdown_started = threading.Event()

    def _graceful_stop(signum=None, _frame=None):
        if shutdown_started.is_set():
            return
        shutdown_started.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _graceful_stop)
            except (OSError, ValueError):
                pass

    print("=" * 72)
    print(f" NIVIS Offline Mobile PWA & Audit Server running! (workers={MAX_CONCURRENT_WORKERS})")
    print(f"   -> Open on this PC : http://localhost:{port}")
    print(f"   -> Open on Phone   : http://<your-local-wifi-ip>:{port}")
    print(f"   -> Health & p95    : http://localhost:{port}/api/health")
    print(f"   -> Press Ctrl+C to stop gracefully")
    print("=" * 72)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        print("\nGracefully shutting down NIVIS server (draining in-flight requests)...")
        try:
            server._executor.shutdown(wait=True)
        except Exception:
            pass
        server.server_close()


if __name__ == "__main__":
    main()
