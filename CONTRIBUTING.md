# Contributing to NIVIS

Thank you for contributing to **NIVIS** (Visibility-Bounded IRC Safe Speed, Offline Rural Night Shield, and CoERS *Sanjaya* Night-Audit Platform).

## 1. Fork and Branch Workflow

1. Fork the repository (`shivansh189/nivis`) to your GitHub account.
2. Create a focused feature or fix branch from `main` (never commit directly to `main`):
   ```bash
   git checkout -b feature/your-short-topic
   ```
3. Keep pull requests small and scoped to one logical change.

## 2. Local Setup

```bash
python -m pip install -r requirements.txt
# Optional testing and video decoding tools:
python -m pip install -r requirements-dev.txt
```

### Run the Application and Benchmarks

```bash
# Start local PWA and API server
python app.py

# Run controlled synthetic physics stress-test
python scripts/benchmark_failures.py

# Evaluate a real .mp4 clip or directory of PNG/JPG frames
python scripts/evaluate_real_video.py --input path/to/frames_dir --speed 70 --posted-limit 80
```

## 3. Running Automated Tests

All unit and HTTP security/integration tests use Python's built-in `unittest` (and also run under `pytest`):

```bash
python -m unittest discover -s tests -v
```

## 4. Security and Data-Integrity Invariants (Do Not Break)

Before submitting a PR, verify that your changes preserve:

- **HTTP security headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and the `Content-Security-Policy` matching existing Leaflet/media/service-worker requirements.
- **Request/DoS hardening:** `BoundedThreadingHTTPServer` (`503` overload rejection), `_DeadlineReader` (`408` timeouts), strict `POST` framing (`415`, `501`, `400`, `413`), and Host/Origin checks (`403`).
- **Rate limiting:** Per-client sliding-window rate limiter on `POST /api/sanjaya/log` (`429` + `Retry-After`) without blocking `/api/physics` or `/api/sanjaya/revoke`.
- **Provenance and consent:** Affirmative `gps_consent=true` for non-fallback coordinates, 3-decimal coordinate coarsening (`PUBLIC_COORD_DECIMALS = 3`), `device_gps_unverified` restricted to `input_mode == "camera"`, `idempotency_key` deduplication, and `POST /api/sanjaya/revoke` tombstones (`409`).
- **Deduplication and consensus:** `200 m` / `60 s` spatial-temporal deduplication alongside `idempotency_key`, with `"Single-Pass"` default labeling and `"Confirmed Blackspot"` promotion only after `>= 2` separated live-GPS passes (and demotion on revoke).

## 5. Benchmarking Honesty Policy

- Never fabricate footage, speed telemetry, or benchmark metrics.
- Always distinguish **synthetic stress-test results** (`results/synthetic_stress_test.json`) from **real-world road footage evaluations** (`results/real_indian_benchmark.json`).
- Document real failure cases transparently instead of tuning away honest limits.
- Do not commit large raw videos or restricted dataset dumps to git.

## 6. Server Configuration Environment Variables

- `NIVIS_ALLOWED_HOSTS` (comma-separated extra allowed `Host` authorities)
- `NIVIS_EXTERNAL_SCHEME` (`http` or `https` for strict Origin checks)
- `NIVIS_TRUST_PROXY` (set `1` to honor `X-Forwarded-Proto` and `X-Forwarded-For`)

## 7. Pull Request Checklist

- [ ] Focused diff with clear explanation of what changed and why.
- [ ] `python -m unittest discover -s tests -v` and `node tests/test_ui_lifecycle.js` pass.
- [ ] No secrets, large binaries, `__pycache__`, or temporary files committed.
- [ ] Docs updated if CLI flags, API routes, or env vars changed.
- [ ] Attribution preserved for any external data or references.
