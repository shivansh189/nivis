"""Focused automated tests for NIVIS backend hardening milestone.

Covers:
  1. HTTP security headers (X-Content-Type-Options, X-Frame-Options, CSP)
  2. Per-client sliding-window rate limiting on POST /api/sanjaya/log
  3. Spatial-temporal deduplication (200 m radius, 60 s window) alongside idempotency keys
  4. Two-pass consensus tagging (Single-Pass vs Confirmed Blackspot) + revoke demotion
  5. Preservation of PR #1, PR #2, PR #3, and 14788d1 validations
"""

from __future__ import annotations

import gzip
import http.client
import json
import os
import socket
import sys
import threading
import unittest
from unittest import mock

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import app
from engine.sanjaya_audit import (
    CONSENSUS_CONFIRMED,
    CONSENSUS_SEEDED,
    CONSENSUS_SINGLE_PASS,
    DEMO_FALLBACK_COORDS,
    SPATIAL_DEDUP_RADIUS_M,
    TEMPORAL_DEDUP_WINDOW_S,
    build_sanjaya_geojson,
    evaluate_consensus_status,
    haversine_distance_m,
)


def _reset_app_state() -> None:
    with app.STATE_LOCK:
        app.LIVE_LOGGED_EVENTS.clear()
        app.LOG_IDEMPOTENCY_INDEX.clear()
        app.EVENT_ID_TO_IDEM_KEYS.clear()
        app.EVENT_PASSES.clear()
        app.EVENT_META.clear()
        app.REVOKED_IDEMPOTENCY_KEYS.clear()
        app.LIVE_EVENT_SEQ = 0
    app.LOG_RATE_LIMITER.reset()


def _live_gps_payload(
    key: str,
    lat: float = 20.2004,
    lon: float = 85.7004,
    ohi: float = 1.9,
    d_vis_m: float = 32.0,
    speed_kmh: float = 74.0,
    gps_accuracy_m: float = 8.0,
) -> dict:
    return {
        "name": f"Live Pass {key}",
        "lat": lat,
        "lon": lon,
        "speed_kmh": speed_kmh,
        "d_vis_m": d_vis_m,
        "ohi": ohi,
        "hazard": "White LED glare",
        "input_mode": "camera",
        "coordinate_source": "device_gps_unverified",
        "gps_consent": True,
        "gps_accuracy_m": gps_accuracy_m,
        "idempotency_key": key,
    }


def _sim_payload(key: str, lat: float = DEMO_FALLBACK_COORDS[0], lon: float = DEMO_FALLBACK_COORDS[1]) -> dict:
    return {
        "name": f"Sim Pass {key}",
        "lat": lat,
        "lon": lon,
        "speed_kmh": 78.0,
        "d_vis_m": 34.0,
        "ohi": 1.97,
        "hazard": "Simulation glare",
        "input_mode": "sim",
        "coordinate_source": "demo_fallback_khurda",
        "gps_consent": False,
        "idempotency_key": key,
    }


class TestUnitHelpers(unittest.TestCase):
    def test_haversine_distance_accuracy(self):
        self.assertEqual(haversine_distance_m(20.182, 85.616, 20.182, 85.616), 0.0)
        # ~0.001 deg latitude is ~111 m (inside 200 m radius)
        d_111 = haversine_distance_m(20.182, 85.616, 20.183, 85.616)
        self.assertGreater(d_111, 100.0)
        self.assertLess(d_111, SPATIAL_DEDUP_RADIUS_M)
        # ~0.003 deg latitude is ~333 m (outside 200 m radius)
        d_333 = haversine_distance_m(20.182, 85.616, 20.185, 85.616)
        self.assertGreater(d_333, SPATIAL_DEDUP_RADIUS_M)

    def test_consensus_status_helper(self):
        self.assertEqual(evaluate_consensus_status(0), (CONSENSUS_SINGLE_PASS, "single_observation"))
        self.assertEqual(evaluate_consensus_status(1), (CONSENSUS_SINGLE_PASS, "single_observation"))
        self.assertEqual(
            evaluate_consensus_status(2),
            (CONSENSUS_CONFIRMED, "two_or_more_separated_live_gps_passes"),
        )

    def test_seeded_geojson_never_marked_confirmed(self):
        fc = build_sanjaya_geojson()
        self.assertGreater(len(fc["features"]), 0)
        for feat in fc["features"]:
            props = feat["properties"]
            self.assertEqual(props["consensus_status"], CONSENSUS_SEEDED)
            self.assertEqual(props["pass_count"], 0)
            self.assertEqual(props["confirmation_basis"], "illustrative_seed")
            self.assertTrue(props["is_seeded"])

    def test_rate_limiter_sliding_window_and_lru_bound(self):
        rl = app.SlidingWindowRateLimiter(max_requests=2, window_s=60.0, max_clients=2)
        self.assertTrue(rl.allow("ip-1", now=0.0)[0])
        self.assertTrue(rl.allow("ip-1", now=10.0)[0])
        allowed, retry = rl.allow("ip-1", now=20.0)
        self.assertFalse(allowed)
        self.assertAlmostEqual(retry, 40.0, places=3)
        # Once the oldest hit expires at t=60.0, request is allowed again
        self.assertTrue(rl.allow("ip-1", now=60.0)[0])
        # Separate client bucket is independent
        self.assertTrue(rl.allow("ip-2", now=60.0)[0])
        # Adding a 3rd client evicts LRU (ip-1), keeping memory bounded to max_clients=2
        self.assertTrue(rl.allow("ip-3", now=60.0)[0])
        self.assertEqual(len(rl._hits), 2)

    def test_eviction_cleans_all_multi_pass_indices(self):
        _reset_app_state()
        with mock.patch.object(app, "MAX_LIVE_EVENTS", 2):
            with app.STATE_LOCK:
                ev1 = {"id": "LIVE-LOG-01", "lat": 20.1, "lon": 85.1}
                p1a = {
                    "lat": 20.1, "lon": 85.1,
                    "idempotency_key": "k1a", "mono_s": 0.0, "utc": "2026-12-25T00:00:00+00:00",
                    "name": "e1", "district": "d", "hazard": "h", "speed_kmh": 60.0,
                    "d_vis_m": 30.0, "ohi": 1.8, "gps_accuracy_m": 5.0,
                    "input_mode": "camera", "is_qualifying_live_gps": True,
                }
                p1b = {**p1a, "idempotency_key": "k1b", "mono_s": 90.0}
                app._record_live_event_locked(ev1, p1a)
                app._append_pass_to_event_locked(ev1, p1b)

                for i, key in ((2, "k2"), (3, "k3")):
                    ev = {"id": f"LIVE-LOG-0{i}", "lat": 20.1 + i * 0.1, "lon": 85.1}
                    app._record_live_event_locked(ev, {**p1a, "idempotency_key": key, "lat": ev["lat"]})

                self.assertEqual(len(app.LIVE_LOGGED_EVENTS), 2)
                self.assertNotIn("k1a", app.LOG_IDEMPOTENCY_INDEX)
                self.assertNotIn("k1b", app.LOG_IDEMPOTENCY_INDEX)
                self.assertNotIn("LIVE-LOG-01", app.EVENT_PASSES)
                self.assertNotIn("LIVE-LOG-01", app.EVENT_META)
                self.assertNotIn("LIVE-LOG-01", app.EVENT_ID_TO_IDEM_KEYS)


class TestBackendHardeningHTTP(unittest.TestCase):
    def setUp(self):
        _reset_app_state()
        self.limiter = app.SlidingWindowRateLimiter(max_requests=10, window_s=60.0)
        self.server = app.BoundedThreadingHTTPServer(
            ("127.0.0.1", 0),
            app.NivisHandler,
            max_workers=4,
            max_pending=4,
            allowed_hosts=None,
            log_rate_limiter=self.limiter,
        )
        self.port = self.server.server_address[1]
        self.host_hdr = f"127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)
        _reset_app_state()

    def _request(
        self,
        method: str,
        path: str,
        body: dict | bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[http.client.HTTPResponse, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        hdrs = {"Host": self.host_hdr}
        payload_bytes = None
        if isinstance(body, dict):
            payload_bytes = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        elif isinstance(body, (bytes, bytearray)):
            payload_bytes = bytes(body)
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=payload_bytes, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp, raw

    def _assert_security_headers(self, resp_headers):
        self.assertEqual(resp_headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp_headers.get("X-Frame-Options"), "DENY")
        csp = resp_headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self' https://unpkg.com", csp)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", csp)
        self.assertIn("style-src 'self' 'unsafe-inline' https://unpkg.com", csp)
        self.assertIn("img-src 'self' data: blob: https://server.arcgisonline.com https://services.arcgisonline.com", csp)
        self.assertIn("media-src 'self' blob:", csp)
        self.assertIn("worker-src 'self'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)

    def test_security_headers_on_static_api_and_errors(self):
        for path in ("/", "/index.html", "/api/corridors", "/api/sanjaya/geojson", "/api/sanjaya/download", "/assets/nir_pod_schematic.svg"):
            resp, _ = self._request("GET", path)
            self.assertEqual(resp.status, 200, f"Unexpected status for {path}")
            self._assert_security_headers(resp.headers)

        resp_404, _ = self._request("GET", "/does-not-exist")
        self.assertEqual(resp_404.status, 404)
        self._assert_security_headers(resp_404.headers)

        resp_post, _ = self._request("POST", "/api/sanjaya/log", _sim_payload("hdr-1"))
        self.assertEqual(resp_post.status, 200)
        self._assert_security_headers(resp_post.headers)

        resp_phys, _ = self._request("POST", "/api/physics", {"speed_kmh": 70.0, "glare_index": 0.5})
        self.assertEqual(resp_phys.status, 200)
        self._assert_security_headers(resp_phys.headers)

    def test_security_headers_on_503_overload(self):
        busy_server = app.BoundedThreadingHTTPServer(
            ("127.0.0.1", 0),
            app.NivisHandler,
            max_workers=1,
            max_pending=0,
        )
        try:
            # Exhaust admission semaphore directly to verify raw 503 response deterministically
            self.assertTrue(busy_server._admission_sem.acquire(blocking=False))
            c_sock, s_sock = socket.socketpair()
            try:
                busy_server.process_request(s_sock, ("127.0.0.1", 55555))
                raw = c_sock.recv(4096).decode("ascii")
            finally:
                c_sock.close()
            self.assertTrue(raw.startswith("HTTP/1.1 503 Service Unavailable"))
            self.assertIn("X-Content-Type-Options: nosniff", raw)
            self.assertIn("X-Frame-Options: DENY", raw)
            self.assertIn("Content-Security-Policy:", raw)
        finally:
            busy_server._admission_sem.release()
            busy_server.server_close()

    def test_rate_limiting_applies_only_to_sanjaya_log(self):
        tight_limiter = app.SlidingWindowRateLimiter(max_requests=2, window_s=60.0)
        self.server.log_rate_limiter = tight_limiter

        r1, _ = self._request("POST", "/api/sanjaya/log", _sim_payload("rl-1"))
        r2, _ = self._request("POST", "/api/sanjaya/log", _sim_payload("rl-2"))
        r3, raw3 = self._request("POST", "/api/sanjaya/log", _sim_payload("rl-3"))
        self.assertEqual(r1.status, 200)
        self.assertEqual(r2.status, 200)
        self.assertEqual(r3.status, 429)
        self._assert_security_headers(r3.headers)
        self.assertIsNotNone(r3.headers.get("Retry-After"))
        data3 = json.loads(raw3)
        self.assertIn("retry_after_s", data3)

        # /api/physics and /api/sanjaya/revoke remain accessible while log is rate-limited
        rp, _ = self._request("POST", "/api/physics", {"speed_kmh": 60.0})
        rr, _ = self._request("POST", "/api/sanjaya/revoke", {"idempotency_key": "rl-1"})
        self.assertEqual(rp.status, 200)
        self.assertEqual(rr.status, 200)

    def test_spoofed_x_forwarded_for_ignored_without_trust_proxy(self):
        tight_limiter = app.SlidingWindowRateLimiter(max_requests=1, window_s=60.0)
        self.server.log_rate_limiter = tight_limiter

        with mock.patch.object(os, "environ", {**os.environ, "NIVIS_TRUST_PROXY": "0"}):
            r1, _ = self._request("POST", "/api/sanjaya/log", _sim_payload("xff-1"), {"X-Forwarded-For": "1.2.3.4"})
            r2, _ = self._request("POST", "/api/sanjaya/log", _sim_payload("xff-2"), {"X-Forwarded-For": "5.6.7.8"})
        self.assertEqual(r1.status, 200)
        self.assertEqual(r2.status, 429)

    def test_spatial_temporal_dedup_and_idempotency_coexist(self):
        clock = [1000.0]
        with mock.patch.object(app.time, "monotonic", side_effect=lambda: clock[0]):
            # First live GPS observation -> Single-Pass
            r1, b1 = self._request("POST", "/api/sanjaya/log", _live_gps_payload("st-1", lat=20.2001, lon=85.7001))
            d1 = json.loads(b1)
            self.assertEqual(r1.status, 200)
            self.assertEqual(d1["status"], "logged")
            self.assertEqual(d1["event"]["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(d1["event"]["pass_count"], 1)
            self.assertEqual(d1["total_live_logs"], 1)

            # Different key, within 200 m (~111 m) and within 60 s (30 s later) -> spatial_temporal duplicate
            clock[0] = 1030.0
            r2, b2 = self._request("POST", "/api/sanjaya/log", _live_gps_payload("st-2", lat=20.2011, lon=85.7001))
            d2 = json.loads(b2)
            self.assertEqual(r2.status, 200)
            self.assertEqual(d2["status"], "duplicate")
            self.assertTrue(d2["duplicate"])
            self.assertEqual(d2["dedup_reason"], "spatial_temporal")
            self.assertEqual(d2["event"]["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(d2["event"]["pass_count"], 1)
            self.assertEqual(d2["total_live_logs"], 1)

            # Different key, > 200 m (~333 m) away within 60 s -> stored as distinct Single-Pass event
            clock[0] = 1040.0
            r3, b3 = self._request("POST", "/api/sanjaya/log", _live_gps_payload("st-3", lat=20.2031, lon=85.7001))
            d3 = json.loads(b3)
            self.assertEqual(r3.status, 200)
            self.assertEqual(d3["status"], "logged")
            self.assertEqual(d3["event"]["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(d3["total_live_logs"], 2)

            # Same idempotency key after > 60 s still hits idempotency_key dedup (does NOT confirm!)
            clock[0] = 1000.0 + TEMPORAL_DEDUP_WINDOW_S + 25.0
            r4, b4 = self._request("POST", "/api/sanjaya/log", _live_gps_payload("st-1", lat=20.2001, lon=85.7001))
            d4 = json.loads(b4)
            self.assertEqual(r4.status, 200)
            self.assertEqual(d4["status"], "duplicate")
            self.assertTrue(d4["duplicate"])
            self.assertEqual(d4["dedup_reason"], "idempotency_key")
            self.assertEqual(d4["event"]["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(d4["event"]["pass_count"], 1)

    def test_advisory_respects_small_limits_curves_and_visibility(self):
        def physics(**params):
            body = {"speed_kmh": 45, "lighting_regime": "daytime", **params}
            response, raw = self._request("POST", "/api/physics", body)
            self.assertEqual(response.status, 200)
            return json.loads(raw)

        self.assertEqual(physics(posted_speed_limit_kmh=10)["hud_advisory_speed_kmh"], 10)
        self.assertEqual(physics(live_gps_mode=True)["risk_level"], "UNASSESSABLE")
        for radius in (10, 11):
            state = physics(curve_radius_m=radius)
            self.assertEqual(state["risk_level"], "CAUTION")
            self.assertEqual(state["hud_advisory_speed_kmh"], 15)
        adverse = dict(vehicle_class="heavy_truck_bus", lighting_regime="night_glare",
                       glare_index=1, weather="heavy_rain", road_roughness_index=1)
        state = physics(**adverse)
        at_limit = physics(speed_kmh=state["hud_advisory_speed_kmh"], **adverse)
        self.assertLessEqual(at_limit["stopping_distance_m"], state["effective_visibility_m"])

    def test_revoking_first_pass_removes_location_and_near_miss(self):
        first = _live_gps_payload("first", lat=20.200, ohi=1.6)
        first.update(road_roughness_index=0.6, harsh_brake_g=0.5)
        second = _live_gps_payload("second", lat=20.201, ohi=0.2, speed_kmh=10)
        with mock.patch.object(app.time, "monotonic", return_value=1000) as clock:
            _, raw = self._request("POST", "/api/sanjaya/log", first)
            self.assertEqual(json.loads(raw)["event"]["severity"], "CRITICAL")
            clock.return_value += 61
            _, raw = self._request("POST", "/api/sanjaya/log", second)
            event = json.loads(raw)["event"]
            self.assertEqual(event["pass_count"], 2)
            self.assertEqual(event["consensus_status"], CONSENSUS_SINGLE_PASS)
            self._request("POST", "/api/sanjaya/revoke", {"idempotency_key": "first"})
            _, raw = self._request("GET", "/api/sanjaya/geojson")
            feature, = [f for f in json.loads(raw)["features"] if not f["properties"]["is_seeded"]]
            self.assertEqual(feature["geometry"]["coordinates"], [85.7, 20.201])
            props = feature["properties"]
            self.assertFalse(props["proactive_near_miss"])
            self.assertIsNone(props["harsh_brake_g"])
            self.assertIsNone(props["near_miss_type"])
            self.assertEqual(props["estimated_fix_cost_inr"], 85000)
            self.assertNotIn("resurface", props["recommended_low_cost_fix"])

    def test_unqualified_live_gps_near_miss_cannot_trigger_geofence(self):
        # Stationary (speed=0) or coarse GPS (accuracy > 25 m) near-miss must NOT trigger geofence alerts
        far_lat, far_lon = 21.100, 86.100
        stationary = _live_gps_payload("unq-stationary", lat=far_lat, lon=far_lon, ohi=1.9, speed_kmh=0.0, gps_accuracy_m=6.0)
        stationary.update(road_roughness_index=0.6, harsh_brake_g=0.5)
        r1, b1 = self._request("POST", "/api/sanjaya/log", stationary)
        self.assertEqual(r1.status, 200)
        ev1 = json.loads(b1)["event"]
        self.assertFalse(ev1["proactive_near_miss"])
        self.assertFalse(ev1["geofence_qualified"])

        coarse = _live_gps_payload("unq-coarse", lat=21.200, lon=86.200, ohi=1.9, speed_kmh=65.0, gps_accuracy_m=45.0)
        coarse.update(road_roughness_index=0.6, harsh_brake_g=0.5)
        r2, b2 = self._request("POST", "/api/sanjaya/log", coarse)
        self.assertEqual(r2.status, 200)
        ev2 = json.loads(b2)["event"]
        self.assertFalse(ev2["proactive_near_miss"])
        self.assertFalse(ev2["geofence_qualified"])

        # Neither unqualified observation produces a geofence alert
        rg1, bg1 = self._request("GET", f"/api/sanjaya/geofence?lat={far_lat}&lon={far_lon}&radius_m=500")
        rg2, bg2 = self._request("GET", "/api/sanjaya/geofence?lat=21.200&lon=86.200&radius_m=500")
        self.assertEqual((rg1.status, rg2.status), (200, 200))
        self.assertFalse(json.loads(bg1)["active"])
        self.assertFalse(json.loads(bg2)["active"])

        # A qualified live-GPS near-miss (speed > 0, acc <= 25 m, ohi > 1.15) DOES trigger geofence
        qual = _live_gps_payload("qual-nm", lat=21.300, lon=86.300, ohi=1.9, speed_kmh=70.0, gps_accuracy_m=8.0)
        qual.update(road_roughness_index=0.6, harsh_brake_g=0.5)
        r3, b3 = self._request("POST", "/api/sanjaya/log", qual)
        self.assertEqual(r3.status, 200)
        ev3 = json.loads(b3)["event"]
        self.assertTrue(ev3["proactive_near_miss"])
        self.assertTrue(ev3["geofence_qualified"])
        rg3, bg3 = self._request("GET", "/api/sanjaya/geofence?lat=21.300&lon=86.300&radius_m=500")
        self.assertEqual(rg3.status, 200)
        self.assertTrue(json.loads(bg3)["active"])

    def test_out_of_order_passes_sorted_chronologically(self):
        # Simulate later observation acquiring STATE_LOCK before earlier observation (>= 60 s apart)
        from datetime import datetime, timezone
        late = _live_gps_payload("late-pass", lat=20.201, lon=85.701, ohi=1.7)
        early = _live_gps_payload("early-pass", lat=20.200, lon=85.700, ohi=1.9)
        t_late = datetime(2026, 12, 26, 10, 1, 10, tzinfo=timezone.utc)
        t_early = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
        clock = [2070.0]
        now_dt = [t_late]

        class _FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now_dt[0]

        with mock.patch.object(app.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(app, "datetime", _FakeDatetime):
            r1, _ = self._request("POST", "/api/sanjaya/log", late)
            self.assertEqual(r1.status, 200)
            clock[0] = 2000.0
            now_dt[0] = t_early
            r2, b2 = self._request("POST", "/api/sanjaya/log", early)
            self.assertEqual(r2.status, 200)
            ev = json.loads(b2)["event"]
            # Primary coordinates and chronology must follow observation timestamp, not lock order
            self.assertEqual((ev["lat"], ev["lon"]), (20.2, 85.7))
            self.assertEqual(ev["name"], "Live Pass early-pass")
            self.assertEqual(ev["first_observed_utc"], t_early.isoformat())
            self.assertEqual(ev["last_observed_utc"], t_late.isoformat())
            self.assertEqual(ev["pass_count"], 2)
            self.assertEqual(ev["consensus_status"], CONSENSUS_CONFIRMED)

    def test_two_pass_consensus_promotion_and_revoke_demotion(self):
        clock = [2000.0]
        with mock.patch.object(app.time, "monotonic", side_effect=lambda: clock[0]):
            r1, b1 = self._request(
                "POST", "/api/sanjaya/log",
                _live_gps_payload("c-1", lat=20.2001, lon=85.7001, ohi=1.6, d_vis_m=38.0),
            )
            d1 = json.loads(b1)
            self.assertEqual(r1.status, 200)
            self.assertEqual(d1["event"]["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(d1["event"]["severity"], "HIGH")

            # Second distinct live GPS pass >= 60 s later and within 200 m -> Confirmed Blackspot
            clock[0] = 2000.0 + TEMPORAL_DEDUP_WINDOW_S
            r2, b2 = self._request(
                "POST", "/api/sanjaya/log",
                _live_gps_payload("c-2", lat=20.2011, lon=85.7001, ohi=2.1, d_vis_m=28.0),
            )
            d2 = json.loads(b2)
            self.assertEqual(r2.status, 200)
            self.assertEqual(d2["status"], "confirmed")
            self.assertFalse(d2["duplicate"])
            self.assertEqual(d2["total_live_logs"], 1)
            ev = d2["event"]
            self.assertEqual(ev["consensus_status"], CONSENSUS_CONFIRMED)
            self.assertEqual(ev["pass_count"], 2)
            self.assertEqual(ev["confirmation_basis"], "two_or_more_separated_live_gps_passes")
            self.assertEqual(ev["peak_ohi"], 2.1)
            self.assertEqual(ev["measured_d_vis_m"], 28.0)
            self.assertEqual(ev["severity"], "CRITICAL")

            # GeoJSON exposes consensus metadata cleanly
            _, geo_raw = self._request("GET", "/api/sanjaya/geojson")
            geo = json.loads(geo_raw)
            live_feats = [f for f in geo["features"] if not f["properties"]["is_seeded"]]
            self.assertEqual(len(live_feats), 1)
            self.assertEqual(live_feats[0]["properties"]["consensus_status"], CONSENSUS_CONFIRMED)
            self.assertEqual(live_feats[0]["properties"]["pass_count"], 2)
            self.assertIsNotNone(live_feats[0]["properties"]["first_observed_utc"])
            self.assertIsNotNone(live_feats[0]["properties"]["last_observed_utc"])

            # Revoking second pass demotes back to Single-Pass and purges second pass metrics
            rr, br = self._request("POST", "/api/sanjaya/revoke", {"idempotency_key": "c-2"})
            self.assertEqual(rr.status, 200)
            self.assertTrue(json.loads(br)["purged"])
            self.assertEqual(len(app.LIVE_LOGGED_EVENTS), 1)
            rem = app.LIVE_LOGGED_EVENTS[0]
            self.assertEqual(rem["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(rem["pass_count"], 1)
            self.assertEqual(rem["peak_ohi"], 1.6)
            self.assertEqual(rem["measured_d_vis_m"], 38.0)
            self.assertEqual(rem["severity"], "HIGH")

            # Re-submitting revoked key returns 409
            r_rev, _ = self._request(
                "POST", "/api/sanjaya/log",
                _live_gps_payload("c-2", lat=20.2011, lon=85.7001),
            )
            self.assertEqual(r_rev.status, 409)

            # Revoking first pass removes the event completely
            rr2, br2 = self._request("POST", "/api/sanjaya/revoke", {"idempotency_key": "c-1"})
            self.assertEqual(rr2.status, 200)
            self.assertTrue(json.loads(br2)["purged"])
            self.assertEqual(json.loads(br2)["total_live_logs"], 0)

    def test_simulation_logs_never_promote_or_suppress_live_camera(self):
        clock = [3000.0]
        with mock.patch.object(app.time, "monotonic", side_effect=lambda: clock[0]):
            # Two simulation logs > 60 s apart at identical demo fallback coords stay Single-Pass
            r1, b1 = self._request("POST", "/api/sanjaya/log", _sim_payload("s-1"))
            clock[0] = 3090.0
            r2, b2 = self._request("POST", "/api/sanjaya/log", _sim_payload("s-2"))
            self.assertEqual(r1.status, 200)
            self.assertEqual(r2.status, 200)
            self.assertEqual(json.loads(b1)["event"]["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(json.loads(b2)["event"]["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(json.loads(b2)["status"], "logged")

            # Live camera GPS at Khurda within 60 s of sim log is NOT suppressed
            clock[0] = 3100.0
            rlive, blive = self._request(
                "POST", "/api/sanjaya/log",
                _live_gps_payload("live-khd", lat=DEMO_FALLBACK_COORDS[0], lon=DEMO_FALLBACK_COORDS[1]),
            )
            dlive = json.loads(blive)
            self.assertEqual(rlive.status, 200)
            self.assertFalse(dlive["duplicate"])
            self.assertEqual(dlive["event"]["consensus_status"], CONSENSUS_SINGLE_PASS)
            self.assertEqual(dlive["event"]["coordinate_source"], "device_gps_unverified")

    def test_pr1_pr2_pr3_and_14788d1_validations_preserved(self):
        # GPS consent required for non-fallback coordinates (PR #2)
        no_consent = _live_gps_payload("no-c", lat=20.25, lon=85.75)
        no_consent["gps_consent"] = False
        r_nc, _ = self._request("POST", "/api/sanjaya/log", no_consent)
        self.assertEqual(r_nc.status, 400)

        # Device GPS claim downgraded outside camera mode (PR #1)
        spoof_vid = {
            "name": "Video spoof",
            "lat": 20.25,
            "lon": 85.75,
            "speed_kmh": 60,
            "d_vis_m": 40,
            "ohi": 1.5,
            "input_mode": "video",
            "coordinate_source": "device_gps_unverified",
            "gps_consent": True,
            "gps_accuracy_m": 5.0,
            "idempotency_key": "vid-1",
        }
        r_vid, b_vid = self._request("POST", "/api/sanjaya/log", spoof_vid)
        ev_vid = json.loads(b_vid)["event"]
        self.assertEqual(r_vid.status, 200)
        self.assertEqual(ev_vid["coordinate_source"], "client_supplied_unverified")
        self.assertIsNone(ev_vid["gps_accuracy_m"])
        self.assertEqual(ev_vid["coordinate_precision"], "coarsened_3dp_min_reduction")
        self.assertEqual(ev_vid["consensus_status"], CONSENSUS_SINGLE_PASS)

        # Host & Origin checks (PR #2 / PR #3)
        r_host, _ = self._request("POST", "/api/physics", {"speed_kmh": 60}, {"Host": "evil.example.com"})
        r_orig, _ = self._request("POST", "/api/physics", {"speed_kmh": 60}, {"Origin": "http://evil.example.com"})
        self.assertEqual(r_host.status, 403)
        self.assertEqual(r_orig.status, 403)

        # Strict POST framing (PR #3 / 14788d1)
        r_ct, _ = self._request("POST", "/api/physics", b'{"speed_kmh":60}', {"Content-Type": "text/plain"})
        r_te, _ = self._request("POST", "/api/physics", {"speed_kmh": 60}, {"Transfer-Encoding": "chunked"})
        r_big, _ = self._request("POST", "/api/physics", b"{" + b" " * app.MAX_BODY_BYTES + b"}", {"Content-Type": "application/json"})
        self.assertEqual(r_ct.status, 415)
        self.assertEqual(r_te.status, 501)
        self.assertEqual(r_big.status, 413)

        # /api/physics domain validation (14788d1)
        r_neg, _ = self._request("POST", "/api/physics", {"speed_kmh": -5})
        r_glare, _ = self._request("POST", "/api/physics", {"speed_kmh": 60, "glare_index": 1.5})
        r_bool, _ = self._request("POST", "/api/physics", {"speed_kmh": 60, "live_gps_mode": "yes"})
        r_miss, _ = self._request("POST", "/api/physics", {"glare_index": 0.4})
        self.assertEqual((r_neg.status, r_glare.status, r_bool.status, r_miss.status), (400, 400, 400, 400))

    def test_health_p95_metrics_and_request_correlation(self):
        # Issue a request with a valid custom correlation ID
        r1, _ = self._request("GET", "/api/corridors", headers={"X-Request-Id": "req-nivis-42"})
        self.assertEqual(r1.status, 200)
        self.assertEqual(r1.getheader("X-Request-Id"), "req-nivis-42")
        self.assertIsNotNone(r1.getheader("X-Response-Time-Ms"))

        # Unsafe correlation ID must be replaced with a generated hex token
        r2, _ = self._request("GET", "/api/corridors", headers={"X-Request-Id": "bad/id with spaces"})
        self.assertEqual(r2.status, 200)
        self.assertNotEqual(r2.getheader("X-Request-Id"), "bad/id with spaces")

        r_health, body_h = self._request("GET", "/api/health")
        self.assertEqual(r_health.status, 200)
        self._assert_security_headers(r_health.headers)
        h = json.loads(body_h)
        self.assertEqual(h["status"], "ok")
        self.assertEqual(h["service"], "NIVIS")
        self.assertIn("gzip", h["compression_supported"])
        self.assertGreaterEqual(h["metrics"]["total_requests"], 2)
        self.assertGreaterEqual(h["metrics"]["p95_ms"], 0.0)
        self.assertIn("/api/corridors", h["metrics"]["routes"])

    def test_corridors_pagination_and_validation(self):
        r_all, b_all = self._request("GET", "/api/corridors")
        self.assertEqual(r_all.status, 200)
        d_all = json.loads(b_all)
        total = len(d_all["corridors"])
        self.assertEqual(d_all["pagination"]["total"], total)
        self.assertEqual(d_all["pagination"]["offset"], 0)
        self.assertFalse(d_all["pagination"]["has_more"])

        r_page, b_page = self._request("GET", "/api/corridors?limit=2&offset=1")
        self.assertEqual(r_page.status, 200)
        d_page = json.loads(b_page)
        self.assertEqual(len(d_page["corridors"]), 2)
        self.assertEqual(d_page["corridors"], d_all["corridors"][1:3])
        self.assertEqual(d_page["pagination"], {"total": total, "limit": 2, "offset": 1, "has_more": total > 3})

        r_bad_lim, _ = self._request("GET", "/api/corridors?limit=0")
        r_bad_big, _ = self._request("GET", "/api/corridors?limit=999")
        r_bad_off, _ = self._request("GET", "/api/corridors?offset=-1")
        self.assertEqual((r_bad_lim.status, r_bad_big.status, r_bad_off.status), (400, 400, 400))

    def test_gzip_compression_and_etag_304(self):
        r_gz, raw_gz = self._request("GET", "/api/benchmark", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r_gz.status, 200)
        self.assertEqual(r_gz.getheader("Content-Encoding"), "gzip")
        self.assertEqual(r_gz.getheader("Vary"), "Accept-Encoding")
        etag = r_gz.getheader("ETag")
        self.assertTrue(etag and etag.startswith('"'))
        decompressed = json.loads(gzip.decompress(raw_gz).decode("utf-8"))
        self.assertIn("scenarios", decompressed)

        # Conditional GET with matching ETag returns 304 Not Modified with security headers
        r_304, body_304 = self._request("GET", "/api/benchmark", headers={"If-None-Match": etag})
        self.assertEqual(r_304.status, 304)
        self.assertEqual(body_304, b"")
        self._assert_security_headers(r_304.headers)

    def test_csrf_sec_fetch_site_hsts_and_static_cache_control(self):
        # Sec-Fetch-Site: cross-site on POST must be blocked with 403
        r_csrf, _ = self._request(
            "POST",
            "/api/physics",
            {"speed_kmh": 60},
            {"Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(r_csrf.status, 403)

        # Referrer-Policy and Permissions-Policy present alongside static Cache-Control
        r_js, _ = self._request("GET", "/js/nivis_engine.js")
        self.assertEqual(r_js.status, 200)
        self.assertEqual(r_js.getheader("Referrer-Policy"), "no-referrer")
        self.assertIn("camera=(self)", r_js.getheader("Permissions-Policy") or "")
        self.assertEqual(r_js.getheader("Cache-Control"), "public, max-age=300")
        self.assertIsNone(r_js.getheader("Strict-Transport-Security"))

        r_sw, _ = self._request("GET", "/sw.js")
        self.assertEqual(r_sw.status, 200)
        self.assertEqual(r_sw.getheader("Cache-Control"), "no-cache")

        # When served over HTTPS (NIVIS_EXTERNAL_SCHEME=https), HSTS header is emitted
        with mock.patch.object(os, "environ", {**os.environ, "NIVIS_EXTERNAL_SCHEME": "https"}):
            r_https, _ = self._request("GET", "/api/health")
            self.assertEqual(r_https.status, 200)
            self.assertIn("max-age=31536000", r_https.getheader("Strict-Transport-Security") or "")

    def test_log_rejects_invalid_coords_and_metrics(self):
        bad_cases = [
            {"name": "BadLat", "lat": 95.0, "lon": 85.6, "gps_consent": True, "idempotency_key": "bad-lat"},
            {"name": "BadLon", "lat": 20.1, "lon": -200.0, "gps_consent": True, "idempotency_key": "bad-lon"},
            {"name": "BadSpeed", "lat": 20.182, "lon": 85.621, "speed_kmh": -5, "idempotency_key": "bad-spd"},
            {"name": "BadDvis", "lat": 20.182, "lon": 85.621, "d_vis_m": -10, "idempotency_key": "bad-dvis"},
            {"name": "BadOhi", "lat": 20.182, "lon": 85.621, "ohi": -1.0, "idempotency_key": "bad-ohi"},
        ]
        for payload in bad_cases:
            r, _ = self._request("POST", "/api/sanjaya/log", payload)
            self.assertEqual(r.status, 400, f"Expected 400 for {payload['name']}, got {r.status}")

    def test_engine_fuzz_nan_inf_and_rgb_safety(self):
        from dataclasses import asdict
        import numpy as np
        from engine.speed_physics import evaluate_speed_safety
        from engine.vision_physics import NivisVisionEngine, standard_baseline_detect

        # Non-finite / missing speed, glare, or GPS must never raise or emit NaN
        for kw in (
            {"speed_kmh": float("nan"), "glare_index": 0.4, "road_contrast": 0.4},
            {"speed_kmh": float("inf"), "glare_index": 0.4, "road_contrast": 0.4},
            {"speed_kmh": 60.0, "glare_index": float("nan"), "road_contrast": 0.4},
            {"speed_kmh": None, "glare_index": 0.3, "road_contrast": 0.4, "live_gps_mode": False},
            {"speed_kmh": 60.0, "glare_index": 0.3, "road_contrast": 0.4, "live_gps_mode": True, "gps_age_s": float("nan")},
        ):
            st = asdict(evaluate_speed_safety(**kw))
            json.dumps(st, allow_nan=False)
            self.assertEqual(st["risk_level"], "UNASSESSABLE")

        # Baseline and NIVIS detectors must handle 3-channel RGB, 4-channel RGBA, and tiny 1x1 frames cleanly
        eng = NivisVisionEngine(fps=0.0, horizon_frac=99.0)
        for arr in (
            np.zeros((270, 480, 3), dtype=np.uint8),
            np.zeros((270, 480, 4), dtype=np.uint8),
            np.zeros((1, 1, 3), dtype=np.uint8),
        ):
            d1 = standard_baseline_detect(arr, horizon_frac=0.43)
            d2 = eng.process_frame(arr)
            self.assertTrue(d1.unassessable)
            self.assertTrue(d2.unassessable)

    def test_feature_flags_healthz_and_error_telemetry(self):
        # /healthz alias matches /api/health and exposes feature flags
        r_hz, b_hz = self._request("GET", "/healthz")
        self.assertEqual(r_hz.status, 200)
        hz = json.loads(b_hz)
        self.assertEqual(hz["status"], "ok")
        self.assertTrue(hz["features"]["sanjaya_logging"])
        self.assertTrue(hz["features"]["brotli_or_gzip"])

        # Disabling sanjaya_logging via env flag returns 503 cleanly
        with mock.patch.object(os, "environ", {**os.environ, "NIVIS_FF_SANJAYA_LOGGING": "0"}):
            r_off, _ = self._request("POST", "/api/sanjaya/log", _sim_payload("ff-off-1"))
            self.assertEqual(r_off.status, 503)

        # Disabling compression via env flag omits Content-Encoding even when client accepts gzip
        with mock.patch.object(os, "environ", {**os.environ, "NIVIS_FF_COMPRESSION": "0"}):
            r_nc, _ = self._request("GET", "/api/benchmark", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(r_nc.status, 200)
            self.assertIsNone(r_nc.getheader("Content-Encoding"))

        # Client error telemetry records sanitized counter without PII
        r_tel, b_tel = self._request(
            "POST",
            "/api/telemetry/error",
            {"kind": "ui_error", "message": "Simulated render glitch"},
        )
        self.assertEqual(r_tel.status, 202)
        tel_out = json.loads(b_tel)
        self.assertEqual(tel_out["status"], "recorded")
        self.assertGreaterEqual(tel_out["client_errors"], 1)

    def test_imu_roughness_friction_and_proactive_near_miss(self):
        # 1. /api/physics friction derating on rough rural pavement
        r_smooth, b_smooth = self._request(
            "POST",
            "/api/physics",
            {"speed_kmh": 78, "glare_index": 0.5, "weather": "dry", "road_roughness_index": 0.0},
        )
        r_rough, b_rough = self._request(
            "POST",
            "/api/physics",
            {"speed_kmh": 78, "glare_index": 0.5, "weather": "dry", "road_roughness_index": 0.85},
        )
        self.assertEqual((r_smooth.status, r_rough.status), (200, 200))
        d_s, d_r = json.loads(b_smooth), json.loads(b_rough)
        self.assertEqual(d_s["pavement_condition"], "SMOOTH")
        self.assertEqual(d_r["pavement_condition"], "SEVERE_ROUGH")
        self.assertLess(d_r["effective_mu"], d_s["effective_mu"])
        self.assertGreater(d_r["stopping_distance_m"], d_s["stopping_distance_m"] + 15.0)
        self.assertLess(d_r["safe_speed_kmh"], d_s["safe_speed_kmh"])

        # Invalid roughness rejected with 400
        r_bad, _ = self._request("POST", "/api/physics", {"speed_kmh": 60, "road_roughness_index": 1.5})
        self.assertEqual(r_bad.status, 400)

        # 2. Compound Near-Miss (OHI > 1.15 + harsh brake >= 0.40g + rough road >= 0.45) exported in Sanjaya GeoJSON
        nm_payload = _sim_payload("nm-compound-1")
        nm_payload.update({"ohi": 2.15, "road_roughness_index": 0.75, "harsh_brake_g": 0.48})
        r_log, b_log = self._request("POST", "/api/sanjaya/log", nm_payload)
        self.assertEqual(r_log.status, 200)
        ev = json.loads(b_log)["event"]
        self.assertTrue(ev["proactive_near_miss"])
        self.assertEqual(ev["near_miss_type"], "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE")
        self.assertEqual(ev["severity"], "CRITICAL")
        self.assertIn("resurface", ev["recommended_fix"].lower())

        r_geo, b_geo = self._request("GET", "/api/sanjaya/geojson")
        self.assertEqual(r_geo.status, 200)
        feats = json.loads(b_geo)["features"]
        nm_feats = [f for f in feats if f["properties"].get("near_miss_type") == "COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE"]
        self.assertEqual(len(nm_feats), 1)
        self.assertEqual(nm_feats[0]["properties"]["harsh_brake_g"], 0.48)
        self.assertTrue(nm_feats[0]["properties"]["proactive_near_miss"])

    def test_ddhi_nilsson_elvik_budget_optimizer(self):
        # 1. Exact Nilsson-Elvik math check (78 -> 50 km/h: ~58.9% KE drop, ~83.8% fatal drop)
        from engine.sanjaya_audit import compute_nilsson_elvik_risk
        risk = compute_nilsson_elvik_risk(78.0, 50.0)
        self.assertAlmostEqual(risk["kinetic_energy_drop_pct"], 58.9, delta=0.2)
        self.assertAlmostEqual(risk["indicative_fatal_risk_drop_pct"], 83.8, delta=0.4)
        self.assertGreater(risk["vru_fatality_before_pct"], 95.0)
        self.assertLess(risk["vru_fatality_after_pct"], 70.0)

        # 2. HTTP /api/ddhi/optimize strictly respects budget cap and ranks candidates
        r_3l, b_3l = self._request("GET", "/api/ddhi/optimize?budget_inr=300000")
        r_10l, b_10l = self._request("GET", "/api/ddhi/optimize?budget_inr=1000000")
        self.assertEqual((r_3l.status, r_10l.status), (200, 200))
        d3, d10 = json.loads(b_3l), json.loads(b_10l)
        self.assertLessEqual(d3["allocated_inr"], 300000)
        self.assertGreater(d3["summary"]["selected_count"], 0)
        self.assertGreaterEqual(d10["summary"]["selected_count"], d3["summary"]["selected_count"])
        self.assertEqual(d3["model"]["fatal_exponent"], 4.1)
        self.assertIn("indicative", d3["methodology_disclaimer"].lower())

        # 3. Invalid budgets rejected cleanly with 400
        r_low, _ = self._request("GET", "/api/ddhi/optimize?budget_inr=1000")
        r_str, _ = self._request("GET", "/api/ddhi/optimize?budget_inr=abc")
        self.assertEqual((r_low.status, r_str.status), (400, 400))

    def test_circadian_envelope_and_geofence_api(self):
        # 1. Circadian reaction-time envelope: 03:00 AM (+0.50s) stretches d_stop by ~10.8 m at 78 km/h
        r_std, b_std = self._request(
            "POST",
            "/api/physics",
            {"speed_kmh": 78, "glare_index": 0.5, "weather": "dry", "circadian_fatigue_mode": False},
        )
        r_3am, b_3am = self._request(
            "POST",
            "/api/physics",
            {
                "speed_kmh": 78,
                "glare_index": 0.5,
                "weather": "dry",
                "circadian_fatigue_mode": True,
                "local_hour": 3,
                "session_drive_minutes": 0,
            },
        )
        r_fat, b_fat = self._request(
            "POST",
            "/api/physics",
            {
                "speed_kmh": 78,
                "glare_index": 0.5,
                "weather": "dry",
                "circadian_fatigue_mode": True,
                "local_hour": 3,
                "session_drive_minutes": 200,
            },
        )
        self.assertEqual((r_std.status, r_3am.status, r_fat.status), (200, 200, 200))
        d_std, d_3am, d_fat = json.loads(b_std), json.loads(b_3am), json.loads(b_fat)
        self.assertEqual(d_std["circadian_delta_s"], 0.0)
        self.assertEqual(d_std["circadian_status"], "NOMINAL")
        self.assertEqual(d_3am["circadian_delta_s"], 0.5)
        self.assertEqual(d_3am["circadian_status"], "CIRCADIAN_TROUGH_01_05")
        self.assertAlmostEqual(d_3am["stopping_distance_m"] - d_std["stopping_distance_m"], 78 / 3.6 * 0.5, delta=0.3)
        self.assertLess(d_3am["safe_speed_kmh"], d_std["safe_speed_kmh"])
        self.assertEqual(d_fat["circadian_delta_s"], 0.7)
        self.assertGreater(d_fat["stopping_distance_m"], d_3am["stopping_distance_m"])

        # Invalid circadian inputs rejected cleanly with 400
        r_bad_h, _ = self._request("POST", "/api/physics", {"speed_kmh": 60, "circadian_fatigue_mode": True, "local_hour": 25})
        r_bad_b, _ = self._request("POST", "/api/physics", {"speed_kmh": 60, "circadian_fatigue_mode": True, "local_hour": True})
        r_bad_m, _ = self._request("POST", "/api/physics", {"speed_kmh": 60, "session_drive_minutes": -5})
        self.assertEqual((r_bad_h.status, r_bad_b.status, r_bad_m.status), (400, 400, 400))

        # 2. Closed-loop 500 m Offline Blackspot Geofence API
        # 322.5 m south of OD-NH16-KHD-01 (20.1825, 85.6168)
        r_hit, b_hit = self._request("GET", "/api/sanjaya/geofence?lat=20.1796&lon=85.6168&radius_m=500")
        r_miss, b_miss = self._request("GET", "/api/sanjaya/geofence?lat=28.6139&lon=77.2090&radius_m=500")
        self.assertEqual((r_hit.status, r_miss.status), (200, 200))
        d_hit, d_miss = json.loads(b_hit), json.loads(b_miss)
        self.assertTrue(d_hit["active"])
        self.assertEqual(d_hit["corridor_id"], "OD-NH16-KHD-01")
        self.assertAlmostEqual(d_hit["distance_m"], 322.5, delta=5.0)
        self.assertIn("PRE-GLARE SHIELD", d_hit["message"])
        self.assertFalse(d_miss["active"])
        self.assertIsNone(d_miss["corridor_id"])

        # Invalid geofence params rejected cleanly with 400
        r_no_lat, _ = self._request("GET", "/api/sanjaya/geofence?lon=85.6168")
        r_bad_lat, _ = self._request("GET", "/api/sanjaya/geofence?lat=99&lon=85.6")
        r_bad_rad, _ = self._request("GET", "/api/sanjaya/geofence?lat=20.18&lon=85.61&radius_m=10")
        self.assertEqual((r_no_lat.status, r_bad_lat.status, r_bad_rad.status), (400, 400, 400))

    def test_oncoming_headlight_optical_looming_future_scope(self):
        import numpy as np
        from engine.vision_physics import OncomingHeadlightLoomingEstimator

        est = OncomingHeadlightLoomingEstimator()
        h, w = 270, 480

        def make_frame(blobs):
            img = np.full((h, w), 12.0, dtype=np.float32)
            for cx, cy, rw, rh in blobs:
                img[max(0, cy - rh) : min(h, cy + rh + 1), max(0, cx - rw) : min(w, cx + rw + 1)] = 252.0
            return img

        # 1. Clear dark frame
        r0 = est.update(make_frame([]), horizon_frac=0.43, fps=15.0, is_daytime=False)
        self.assertEqual((r0["lamp_topology"], r0["status"], r0["tau_s"]), ("NONE", "CLEAR", None))
        self.assertTrue(r0["experimental"])

        # 2. Single lamp -> SINGLE_LAMP_AMBIGUOUS (two-wheeler vs one-eyed truck)
        r_single = est.update(make_frame([(160, 128, 3, 3)]), horizon_frac=0.43, fps=15.0, is_daytime=False)
        self.assertEqual(r_single["lamp_topology"], "SINGLE_LAMP_AMBIGUOUS")
        self.assertEqual(r_single["status"], "SINGLE_LAMP_AMBIGUOUS")
        self.assertIsNone(r_single["tau_s"])

        # 3. Wide bloom-merged core -> UNRELIABLE_BLOOM
        r_bloom = est.update(make_frame([(160, 128, 22, 6)]), horizon_frac=0.43, fps=15.0, is_daytime=False)
        self.assertEqual(r_bloom["lamp_topology"], "BLOOM_MERGED")
        self.assertEqual(r_bloom["status"], "UNRELIABLE_BLOOM")
        self.assertIsNone(r_bloom["tau_s"])

        # 4. Paired approaching headlights (separation 30 -> 32 -> 34 px at 15 FPS: ds/dt = 30 px/s, tau ~ 1.07s)
        est.reset()
        r_p1 = est.update(make_frame([(145, 128, 2, 2), (175, 128, 2, 2)]), horizon_frac=0.43, fps=15.0)
        self.assertEqual(r_p1["status"], "PAIRED_ACQUIRING")
        self.assertAlmostEqual(r_p1["separation_px"], 30.0, delta=0.5)

        r_p2 = est.update(make_frame([(144, 128, 2, 2), (176, 128, 2, 2)]), horizon_frac=0.43, fps=15.0)
        self.assertEqual(r_p2["status"], "TRACKING_EXPERIMENTAL")
        self.assertAlmostEqual(r_p2["separation_px"], 32.0, delta=0.5)
        self.assertAlmostEqual(r_p2["tau_s"], 32.0 / 30.0, delta=0.05)

        # 5. Sudden shake / separation jump (>35%) cleanly suppressed
        r_shake = est.update(make_frame([(120, 128, 2, 2), (190, 128, 2, 2)]), horizon_frac=0.43, fps=15.0)
        self.assertEqual(r_shake["status"], "UNRELIABLE_SHAKE")
        self.assertIsNone(r_shake["tau_s"])


if __name__ == "__main__":
    unittest.main()
