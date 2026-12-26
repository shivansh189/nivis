# Changelog

All notable releases of **NIVIS** (*Night Infrared Visibility & IRC Speed*) are documented here.

## [v1.4.0] - 2026-12-26

### Added
- **Closed-Loop 500 m Offline Blackspot Geofence ("Pre-Glare Advance Shield", #3):** Links Tab 2's CoERS *Sanjaya* corridors (cached offline in `localStorage` with embedded Odisha fallbacks) directly into Tab 1's live instrument and fullscreen OLED Night Cockpit HUD via `findNearestBlackspotAlert` (JS) and `GET /api/sanjaya/geofence` (Python). Warns drivers 500 m ahead of documented high-OHI dark glare zones or proactive near-miss blackspots with a 30-second per-corridor cooldown, offline audio cue, and a built-in `Test Geofence (320 m)` calibration toggle.
- **Human-Factors Circadian Night Reaction-Time Envelope (#4):** Zero-camera, zero-PII circadian alertness model (`compute_circadian_reaction_delta` / `computeCircadianReactionDelta`) scaling effective IRC reaction time $t_{r,\text{eff}}$ during the 00:00-05:59 AM biological trough (`+0.50 s` peak at 01:00-04:59 AM, `+0.25 s` at 00:00/05:00 AM, `+0.15 s` at 22:00-23:59) plus continuous-drive fatigue ramp after 120 minutes (capped at `+0.80 s`). Defaults to `Off` to preserve deterministic benchmark baselines, with `Auto (Device Local Clock)` and `Simulate 03:00 AM Trough (+0.50s)` modes in Tab 1 and optional `circadian_fatigue_mode` / `local_hour` / `session_drive_minutes` fields on `POST /api/physics`.

## [v1.3.0] - 2026-12-26

### Added
- **Proactive Near-Miss & Smartphone IMU Roughness Friction Engine (#1):** Zero-dependency `DeviceMotionEvent` accelerometer tracker (`ImuRoughnessAndBrakeTracker`) deriving indicative World Bank IRI pavement roughness and dynamic IRC friction derating (up to 28% friction loss on severe rural potholes/gravel), paired with longitudinal harsh-brake detection (`>= 0.40g`) to auto-tag `COMPOUND_NEAR_MISS_GLARE_ROUGH_BRAKE` blackspots in CoERS *Sanjaya* GeoJSON before fatal crashes occur.
- **Nilsson-Elvik Speed-Risk Engine & CoERS DDHI District Budget Optimizer (#2):** Exact 0/1 knapsack budget allocator (`GET /api/ddhi/optimize?budget_inr=`) combining the Nilsson-Elvik rural highway fatal power model ($n = 4.1$), Wramborg/Rosen-Sander VRU impact fatality curve, OHI severity, glare frequency, and proactive near-miss priority directly inside Tab 2 (`Map`) with `INR 3L` / `5L` / `10L` presets and honest epidemiological disclaimers.
- **UX, Operations & Governance Polish:** Daylight/Dark field theme toggle (OLED Night HUD always remains true black), non-blocking toast stack with 7-second `Undo` (wired directly to `POST /api/sanjaya/revoke`), inline field errors replacing blocking `alert()` dialogs, runtime feature flags (`NIVIS_FF_*`), `/healthz` alias, and rate-limited zero-PII client error telemetry (`POST /api/telemetry/error`).

## [v1.2.0] - 2026-12-26

### Fixed & Hardened (Red-Team Chaos & Fuzz Pass)
- **Physics Engine (`engine/speed_physics.py`):** Guarded `evaluate_speed_safety` against `NaN`/`Inf`, missing `speed_kmh` (eliminating `AssertionError`), non-finite `glare_index`, and non-finite `gps_age_s`/`gps_accuracy_m`, cleanly failing closed to JSON-safe `UNASSESSABLE` with zero non-finite leaks.
- **Vision Engine (`engine/vision_physics.py`):** Hardened `standard_baseline_detect` to auto-convert 3-channel RGB / 4-channel RGBA frames via `to_luminance`, clamped `horizon_frac`/`fps` bounds in `NivisVisionEngine`, and added graceful `UNASSESSABLE` handling for sub-4px degenerate frames.
- **Backend Input & Cache Integrity (`app.py`):** Enforced strict `400` rejection on out-of-range `lat`/`lon`, negative `speed_kmh`, negative `d_vis_m`, and negative `ohi` in `POST /api/sanjaya/log`; switched `/api/benchmark` and `/api/benchmark/real` to `Cache-Control: no-cache` + `ETag` for always-fresh `304` revalidation.
- **Live UI Loop & Parallel Resilience (`static/js/app_ui.js`):** Isolated transient single-frame errors inside `tick()` so the live safety loop can never stall permanently; preserved final HTTP status (`503`) across exponential-backoff retries in `dedupedGetJson`; decoupled Tab 3's parallel benchmark renders with a `benchLoadSeq` race guard so one slow/failed endpoint never blocks the other.
- **Permanent Regression Tests (`tests/test_backend_hardening.py`):** Added fuzz/domain regression tests (`23/23` Python tests OK, `ALL_SLICE_CHECKS_PASSED` in JS, `0` findings across desktop `1440x900` + mobile `390x844` Playwright chaos testing).

## [v1.1.0] - 2026-12-26

### Added
- **Faster Client & Caching:** Parallel benchmark fetching (`Promise.all`), in-flight GET request deduplication, exponential-backoff retries (`dedupedGetJson`), and browser `Cache-Control` headers (`no-cache` for HTML/SW, `max-age=300` for static assets).
- **Accessibility & UX Resilience:** ARIA `tablist`/`tab`/`tabpanel` keyboard navigation (`ArrowLeft`, `ArrowRight`, `Home`, `End`), `Escape` to exit Night Cockpit HUD, `:focus-visible` copper outlines, per-tab scroll position restoration, tactile button press feedback, error states with `Retry` buttons, and a global vanilla-JS UI error boundary (`#uiErrorBoundary`).
- **Security & Privacy Hardening:** `Sec-Fetch-Site: cross-site` CSRF defense on `POST`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, conditional HSTS (`Strict-Transport-Security`) when served over HTTPS, client-side video upload MIME/extension and 250 MB size validation, and a consent-aware client failed-log dead-letter queue.
- **Reliability & Load Testing:** Graceful `SIGTERM`/`SIGINT` server shutdown draining active worker threads, structured JSON access logs enabled cleanly, and a zero-dependency local load test (`scripts/load_test.py`: 200 concurrent mixed requests at 188.6 req/s, p50 20.6 ms, p95 40.8 ms, 0 errors).

## [v1.0.0] - 2026-12-26

### Added
- **Offline Mobile PWA (Tier-1 Working PoC):** 480x270 on-device JavaScript pixel-physics engine (`static/js/nivis_engine.js`) with 1D horizontal local-beam normalization parity, Horizon Y-offset slider (`35-65%`), adaptive 2/5/15 FPS cadence, 4 procedurally synthesized offline WAV alert cues, Field Instrument responsive UI, and true-black OLED Night Cockpit HUD with Screen Wake Lock.
- **IRC:73 / IRC:SP:84 Braking & Visibility Physics:** Real-time `OHI = d_stop / D_vis`, wet/dry friction, heavy-vehicle air-brake lag, strict posted-limit clamping `V_advisory = min(V_vis, V_curve, V_posted)` (floored to nearest 5 km/h on HUD), asymmetric human dark-adaptation recovery, OHI hysteresis, and `UNASSESSABLE` fail-safe gating.
- **CoERS *Sanjaya* Night-Audit Layer:** Odisha corridor map (`NH-16`, `SH-13`, `Cuttack-Athagarh MDR`) with automatic Airplane-Mode SVG fallback, debounced corridor filter, consent-gated 3-decimal coarsened GPS logging, `200 m / 60 s` spatial-temporal deduplication, two-pass consensus tagging, revocation tombstones, and RFC 7946 GeoJSON export.
- **Real Indian Road & Synthetic Verification:** 157-frame real Indian **IDD-AW** (WACV 2024) evaluation (`results/real_indian_benchmark.json` + 4 proof PNGs rendered live in Tab 3) separated strictly from the 6-scenario controlled synthetic physics stress-test (`results/synthetic_stress_test.json`).
- **Backend Hardening & Observability:** HTTP security headers (CSP, `X-Frame-Options`, `nosniff`), `BoundedThreadingHTTPServer` (`503` overload protection), per-client sliding-window rate limiting (`429`), `Accept-Encoding` (`br`/`gzip`) compression, SHA-256 `ETag`/`304`, `?limit=&offset=` corridor pagination, `GET /api/health` with per-route `p50`/`p95` latency, `X-Request-Id` correlation, and zero-PII JSON-lines structured logging.
- **Tier-2 Optical Hardware Roadmap:** External IP65 bumper/grille `850 nm` NIR pod specification (+INR 1,500, 35-55 m realistic reach, IEC 62471 Class 1 eye safety, Android UVC notes).
- **Packaging, CI & Automated Tests:** `pyproject.toml`, `Dockerfile` (GHCR package publishing), GitHub Actions CI + Release workflows, 20 Python security/integration tests, and a zero-dependency JS UI lifecycle regression suite.
