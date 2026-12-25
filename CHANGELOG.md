# Changelog

All notable releases of **NIVIS** (*Night Infrared Visibility & IRC Speed*) are documented here.

## [v1.0.0] - 2026-12-26

### Added
- **Offline Mobile PWA (Tier-1 Working PoC):** 480x270 on-device JavaScript pixel-physics engine (`static/js/nivis_engine.js`) with 1D horizontal local-beam normalization parity, Horizon Y-offset slider (`35-65%`), adaptive 2/5/15 FPS cadence, 4 procedurally synthesized offline WAV alert cues, Field Instrument responsive UI, and true-black OLED Night Cockpit HUD with Screen Wake Lock.
- **IRC:73 / IRC:SP:84 Braking & Visibility Physics:** Real-time `OHI = d_stop / D_vis`, wet/dry friction, heavy-vehicle air-brake lag, strict posted-limit clamping `V_advisory = min(V_vis, V_curve, V_posted)` (floored to nearest 5 km/h on HUD), asymmetric human dark-adaptation recovery, OHI hysteresis, and `UNASSESSABLE` fail-safe gating.
- **CoERS *Sanjaya* Night-Audit Layer:** Odisha corridor map (`NH-16`, `SH-13`, `Cuttack-Athagarh MDR`) with automatic Airplane-Mode SVG fallback, debounced corridor filter, consent-gated 3-decimal coarsened GPS logging, `200 m / 60 s` spatial-temporal deduplication, two-pass consensus tagging, revocation tombstones, and RFC 7946 GeoJSON export.
- **Real Indian Road & Synthetic Verification:** 157-frame real Indian **IDD-AW** (WACV 2024) evaluation (`results/real_indian_benchmark.json` + 4 proof PNGs rendered live in Tab 3) separated strictly from the 6-scenario controlled synthetic physics stress-test (`results/synthetic_stress_test.json`).
- **Backend Hardening & Observability:** HTTP security headers (CSP, `X-Frame-Options`, `nosniff`), `BoundedThreadingHTTPServer` (`503` overload protection), per-client sliding-window rate limiting (`429`), `Accept-Encoding` (`br`/`gzip`) compression, SHA-256 `ETag`/`304`, `?limit=&offset=` corridor pagination, `GET /api/health` with per-route `p50`/`p95` latency, `X-Request-Id` correlation, and zero-PII JSON-lines structured logging.
- **Tier-2 Optical Hardware Roadmap:** External IP65 bumper/grille `850 nm` NIR pod specification (+INR 1,500, 35-55 m realistic reach, IEC 62471 Class 1 eye safety, Android UVC notes).
- **Packaging, CI & Automated Tests:** `pyproject.toml`, `Dockerfile` (GHCR package publishing), GitHub Actions CI + Release workflows, 20 Python security/integration tests, and a zero-dependency JS UI lifecycle regression suite.
