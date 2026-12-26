<div align="center">

# NIVIS: Night Infrared Visibility & IRC Speed

**Offline Mobile Visibility-Bounded Safe Speed (`OHI`), Clamped Village/Highway Advisory, and CoERS *Sanjaya* Rural Night-Audit Platform**

[![Live Demo](https://img.shields.io/badge/Live%20HTTPS%20PWA-nivis--chi.vercel.app-10b981?style=flat-square)](https://nivis-chi.vercel.app)
[![Track](https://img.shields.io/badge/Track%201-Safer%20Speeds%20on%20Rural%20Roads%20%26%20Highways-f59e0b?style=flat-square)](https://unstop.com/hackathons/road-safety-innovation-challenge-and-hackathon-2027-iit-madras-1849206)
[![Event](https://img.shields.io/badge/IIT%20Madras%20CoERS-PanIIT%20Odisha%20Summit%202027-10b981?style=flat-square)](#)
[![Tier 1](https://img.shields.io/badge/Tier--1%20PoC-INR%200%20Offline%20PWA%20(Working%20Today)-38bdf8?style=flat-square)](#)
[![Tier 2](https://img.shields.io/badge/Tier--2%20Roadmap-INR%201%2C500%20External%20850nm%20NIR%20Pod-6366f1?style=flat-square)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-slate?style=flat-square)](LICENSE)

*Built for the **Road Safety Innovation Challenge & Hackathon 2027** (CoERS & RBG Labs, IIT Madras | PanIIT Odisha Summit 2027)*

[Overview](#overview-and-problem) · [Features](#key-features-and-how-it-works) · [Architecture](#architecture-and-workflow) · [Tech Stack](#technology-stack) · [Setup](#installation-and-setup) · [Usage](#usage) · [Testing](#testing) · [Benchmarks](#benchmark-results) · [Limitations](#honest-limitations-and-observed-failure-cases)

</div>

---

## Overview and Problem

**NIVIS** pairs an offline, zero-GPU Progressive Web App (PWA) with a hardened Python backend. The on-device PWA supports offline operation (including Airplane Mode) using its precached assets and local processing. Server-side logging, synchronisation, and online map tiles require network connectivity.

* **The Problem:** In India, **70.8% of road deaths occur in rural areas**, **~70% of crashes involve over-speeding**, and **National Highways carry 36.6% of fatalities** (MoRTH 2024; Odisha severity reached **50.7 deaths/100 accidents** and **6,483 deaths** in 2025). On unlit corridors such as NH-16 (Khurda-Balugaon-Rambha), SH-13 (Puri-Konark), and Cuttack-Athagarh MDR, oncoming **6000K White LED high beams**, darkness, and monsoon rain cut practical visibility to **20-45 m** while vehicles travel at **75-90 km/h** (per `engine/speed_physics.py`, stopping requires approximately **103-139 m** dry or **142-195 m** in heavy rain for cars, and approximately **131-251 m** for heavy trucks/buses under the corresponding conditions).
* **Existing Gaps:** Fixed speed cameras cost INR 10-15 Lakh, struggle in night glare/rain, and are absent on untolled rural roads. OEM ADAS costs INR 2.5L+. Bare visible-light smartphone cameras physically hit a photon wall on matte-black clothing in pitch darkness.
* **Road Users:** Night-time vehicle occupants (cars, overnight sleeper buses, trucks, two-wheelers) and unlit vulnerable road users (pedestrians in dark clothing, stray cattle, unlit tractor-trolleys).

NIVIS clearly separates **what runs today at zero hardware cost** from its **optical hardware roadmap**:

| Tier | Status & Cost | Summary | Primary Users |
| :--- | :---: | :--- | :--- |
| **Tier-1: Offline Mobile PWA** | **Working PoC Today** *(INR 0; +INR 150 clip)* | Computes live `OHI = d_stop / D_vis`, clamps `V_advisory = min(V_vis, V_curve, V_posted)` (floored to 5 km/h steps on HUD), and runs offline with precached WAV cues. | Rural commuters, cabs, buses, patrol vehicles |
| **Tier-2: External `850 nm` NIR Pod** | **Hardware Roadmap** *(+INR 1,500)* | Exterior IP65 bumper/grille emitter (IEC 62471 Class 1 capped, **35-55 m** realistic range) exploiting black cotton reflectance (**45-80%**) vs. 6000K LED emission (**<3%**) at 850 nm. | Overnight buses (**OSRTC**), sleeper/freight fleets |
| **CoERS *Sanjaya* Audit Layer** | **Working PoC Today** *(INR 0/km; lightweight JSON event sync)* | Collects consented, coarsened night-glare logs over the network with dedup and two-pass consensus, exporting **Sanjaya-compatible GeoJSON**. | **NHAI**, **State PWD**, **Odisha Transport**, **CoERS** |

---

## Key Features and How It Works

* **Visibility-Bounded Safe Speed (`engine/speed_physics.py`):** Applies `IRC:73` / `IRC:SP:84` dry/wet stopping sight distance across `car`, `heavy_truck_bus`, and `two_wheeler` profiles; never recommends above posted statutory limits.
* **Self-Aware Fail-Safe (`engine/vision_physics.py`, `speed_physics.py`):** Triggers `UNASSESSABLE` instead of guessing when the lens is occluded, severely blurred, or live GPS is missing, stale, or inaccurate; pairs asymmetric glare recovery (`alpha=0.65`, `tau=2.5 s`) with OHI hysteresis and an 8 s audio cooldown.
* **Offline Mobile PWA (`static/`):** `480x270` on-device JS engine (`nivis_engine.js`) with 1D local-beam parity, Horizon Y-offset slider (`35-65%`), live camera or `.mp4` upload, 4 procedurally synthesized WAV cues, pitch-black red Night Cockpit HUD, and Leaflet online map with an inline SVG offline fallback.
* **Hardened Audit Backend (`app.py`, `engine/sanjaya_audit.py`):** Enforces security headers (`nosniff`, `DENY`, tuned CSP), DNS-rebinding/Origin checks, bounded concurrency (`503`), request deadlines (`408`), strict `POST` framing, per-IP rate limiting on `POST /api/sanjaya/log` (`429`), affirmative `gps_consent=true` with 3-decimal coarsening, `idempotency_key` dedup + revoke tombstones (`409`), `200 m / 60 s` spatial-temporal dedup, and conservative two-pass consensus (`Single-Pass` vs. `Confirmed Blackspot`).
* **Tier-2 Optical Extension (`hardware/`):** Browser `getUserMedia` supports desktop and Android 14+ Camera2-UVC devices; older Android Go phones require a lightweight native `libuvc` bridge. See [hardware/NIR_850nm_Pod_Spec.md](hardware/NIR_850nm_Pod_Spec.md) for specs, BOM, and IEC 62471 safety notes.

---

## Architecture and Workflow

```mermaid
flowchart LR
    subgraph Device["On-Device Offline PWA (480x270)"]
        A["Rear Cam / USB-C Cam + GPS"] --> B["UNASSESSABLE Gate\n(Occlusion, Blur, GPS)"]
        B --> C["Wiper Mask + Pitch Lock\n+ 3-Frame Stack"]
        C --> D["Veil Subtraction\n+ 1D Local-Beam Parity"]
        C --> E["Asymmetric Glare Recovery\n+ IRC Braking Physics"]
        D --> F["OHI Hysteresis + WAV Cues\n+ Red Night Cockpit HUD"]
        E --> F
    end
    subgraph Backend["Hardened Python Server & Audit"]
        G["Hardened REST API\n(CSP, Rate Limit, Consent)"] --> H["200m / 60s Dedup\n+ Two-Pass Consensus"]
        H --> I["CoERS Sanjaya GeoJSON\n+ Offline SVG Map"]
    end
    E -.->|"lightweight JSON event sync (online)"| G
```

<p align="center">
  <img src="hardware/nir_pod_schematic.svg" alt="NIVIS Tier-2 850nm NIR Optical Roadmap Schematic" width="900"/>
</p>

---

## Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend & API** | Python 3.11+ stdlib (`http.server`, `concurrent.futures`, `threading`, `unittest`, `wave`) |
| **Physics, CV & Plotting** | `numpy==2.3.2`, `scipy==1.18.1`, `pillow==13.0.0`, `matplotlib==3.10.6` |
| **Frontend / PWA** | Vanilla ES Modules, HTML5 Canvas, Web Audio API, Service Worker (`sw.js`), Leaflet.js + inline SVG fallback |
| **Dev, Testing & Packaging** | `pytest>=8.0.0`, `python-docx>=1.2.0`, `python-pptx>=1.0.2` (`requirements-dev.txt`); optional `opencv-python` or `ffmpeg` for `.mp4` decoding |

---

## Installation and Setup

### Prerequisites
* **Python 3.11+** (tested on Python 3.13.7; required by `pillow==13.0.0`). Zero GPU or Docker required.
* Optional for direct `.mp4` decoding in `scripts/evaluate_real_video.py`: `opencv-python` or `ffmpeg` on `PATH` (directories of PNG/JPG frames work with Pillow only).

### Install
Using a virtual environment is recommended to avoid conflicts with unrelated global packages (for example, packages pinning `pillow<13`):

```bash
python -m venv .venv
# Activate: .venv\Scripts\activate (Windows) or source .venv/bin/activate (Linux/macOS)

python -m pip install -r requirements.txt
# Optional testing, packaging, and dev tools:
python -m pip install -r requirements-dev.txt
```

### Environment Variables

| Variable | Default | Purpose |
| :--- | :---: | :--- |
| `PORT` | `8000` | Server bind port |
| `NIVIS_ALLOWED_HOSTS` | local hosts | Comma-separated extra allowed `Host` authorities |
| `NIVIS_EXTERNAL_SCHEME` | `http` | Explicit scheme (`http` or `https`) for Origin checks |
| `NIVIS_TRUST_PROXY` | unset | Set `1` to honor `X-Forwarded-Proto` and `X-Forwarded-For` |

---

## Usage

### Run the Offline PWA & Audit Server
```bash
python app.py
```
Live camera mode uses Tier 1 and requires a GPS speed with a fix at most 3 seconds old and accuracy within 25 m. Choose the posted limit manually in camera mode. The scenario default does not identify the actual road limit. Only live GPS observations with a positive speed, visibility, adequate accuracy and OHI above 1.15 count toward blackspot confirmation. Records and revocations are held in process memory and are not shared between server instances.

Open `http://localhost:8000`. For live camera testing on Android without self-signed HTTPS:
```bash
adb reverse tcp:8000 tcp:8000
```
Open `http://localhost:8000` in Android Chrome and tap **Add to Home Screen** for Airplane-Mode operation.

### REST API Endpoints

| Method | Path | Purpose |
| :---: | :--- | :--- |
| `GET` | `/api/health`, `/healthz` | Returns server uptime, feature flags, compression support, and per-route `p50`/`p95` latency |
| `GET` | `/api/benchmark` | Returns `results/synthetic_stress_test.json` with `ETag`/`304` and `gzip`/`br` compression |
| `GET` | `/api/benchmark/real` | Returns `results/real_indian_benchmark.json` (157 IDD-AW Indian road frames) |
| `GET` | `/api/corridors` | Returns seeded Odisha corridors plus live session logs (supports optional `?limit=&offset=`) |
| `GET` | `/api/sanjaya/geofence` | Closed-loop 500 m offline/API Pre-Glare Advance Shield lookup (`?lat=&lon=&radius_m=`) |
| `GET` | `/api/ddhi/optimize` | Nilsson-Elvik (n=4.1) + Wramborg VRU CoERS DDHI district budget knapsack optimizer (`?budget_inr=`) |
| `GET` | `/api/sanjaya/geojson` | Returns CoERS *Sanjaya*-compatible GeoJSON `FeatureCollection` (including IMU roughness & near-miss tags) |
| `GET` | `/api/sanjaya/download` | Downloads `nivis_odisha_sanjaya.geojson` |
| `GET` | `/assets/benchmark_charts.png`, `/assets/nir_pod_schematic.svg`, `/assets/real_proof_frames/*` | Serves charts, schematic, and real IDD-AW proof PNGs with `ETag` caching |
| `POST` | `/api/physics` | Computes IRC stopping distance (IMU roughness derating + optional circadian reaction envelope), `OHI`, and clamped `V_advisory` |
| `POST` | `/api/sanjaya/log` | Logs consented event (rate-limited, deduplicated, consensus-tagged, proactive near-miss classified) |
| `POST` | `/api/sanjaya/revoke` | Tombstones an `idempotency_key` (`409`) and purges/demotes its pass |
| `POST` | `/api/telemetry/error` | Rate-limited, zero-PII client error counter & structured error logging (`202`) |

### CLI Scripts
```bash
# Controlled synthetic physics stress-test + fail-safe checks
python scripts/benchmark_failures.py

# Single-clip results go to results/real_clip_report.json. The IDD-AW benchmark stays intact.
# Real footage or frame-directory evaluation (also supports --speed-csv, --vehicle, --weather, --tier, --horizon, --out-dir, --out-report)
python scripts/evaluate_real_video.py --input path/to/frames_or_clip.mp4 --speed 72 --posted-limit 80

# Regenerate the 4 offline WAV alert cues in static/audio/
python scripts/generate_audio_cues.py

# Build submission bundle & export Desktop submission folder (supports --demo-url, --code-drive-url, --export-desktop)
python scripts/package_submission.py --demo-video submission_bundle/NIVIS_Demo_2027.mp4 --export-desktop
```

---

## Project Structure

```text
.
├── app.py                              # Hardened stdlib HTTP server (PWA host + REST APIs)
├── requirements.txt                    # Pinned runtime deps (numpy, scipy, pillow==13.0.0, matplotlib)
├── requirements-dev.txt                # Dev/test/packaging deps (pytest, python-docx, python-pptx)
├── LICENSE                             # MIT License
├── ATTRIBUTION.md                      # Datasets (IDD-AW), standards, libraries & migration note
├── CONTRIBUTING.md                     # Fork/branch workflow, tests & security invariants
├── engine/
│   ├── speed_physics.py                # IRC:73/SP:84 braking, clamping, UNASSESSABLE, hysteresis
│   ├── vision_physics.py               # 1D local-beam parity, blur/occlusion gate, glare filter
│   ├── scene_simulator.py              # Synthetic rural optical/spectral stress-test generator
│   └── sanjaya_audit.py                # Odisha corridors, Haversine dedup, consensus & GeoJSON
├── scripts/
│   ├── benchmark_failures.py           # Controlled synthetic stress-test CLI
│   ├── evaluate_real_video.py          # Real .mp4 / frame-dir evaluation CLI
│   ├── generate_audio_cues.py          # Offline WAV cue synthesizer
│   └── package_submission.py           # Submission bundle packager (DOCX, PPTX, ZIP, MP4 check)
├── static/                             # Airplane-Mode Offline Mobile PWA (480x270 ROI)
│   ├── index.html / manifest.json / sw.js / icon.svg
│   ├── audio/                          # 4 precached offline WAV cues
│   ├── css/styles.css                  # Responsive desktop + mobile HUD styles
│   └── js/
│       ├── nivis_engine.js             # On-device JS engine (1D local-beam parity)
│       └── app_ui.js                   # Horizon slider, audio player, Leaflet/SVG map UI
├── tests/
│   ├── test_backend_hardening.py       # Unit + HTTP tests (headers, rate limit, dedup, consensus, PR #1-#3)
│   ├── test_package_security.py        # ZIP path/symlink/untracked guards, MP4 box & static ffprobe checks
│   └── test_ui_lifecycle.js            # Zero-dependency JS regression suite (UI lifecycle, Night HUD, SW)
├── hardware/
│   ├── NIR_850nm_Pod_Spec.md           # Tier-2 external IP65 emitter spec & IEC 62471 safety note
│   └── nir_pod_schematic.svg
├── results/
│   ├── synthetic_stress_test.json      # Deterministic synthetic physics stress-test report
│   ├── benchmark_charts.png            # Synthetic stress-test charts
│   ├── real_indian_benchmark.json      # Real IDD-AW (WACV 2024) 157-frame evaluation report
│   └── real_proof_frames/              # 4 annotated real-world proof PNGs (<300 KB each)
├── sample_data/
│   └── nivis_odisha_sanjaya.geojson    # Pre-exported CoERS Sanjaya-compatible Odisha GeoJSON
└── submission_cards/                   # Unstop Card 01 (Idea), Card 03 (Script), Card 04 (Pitch Deck)
```

---

## Testing

Run the full automated backend and frontend suites:

```bash
python -m unittest discover -s tests -v
node tests/test_ui_lifecycle.js
```

* Current suite: **32 tests** across `tests/test_backend_hardening.py` (28) and `tests/test_package_security.py` (4) covering security headers, rate limiting, `200 m / 60 s` spatial-temporal dedup, two-pass consensus/revocation demotion, live-GPS geofence qualification, chronological pass ordering, IMU roughness & compound near-miss tagging, Nilsson-Elvik DDHI budget optimization, circadian reaction-time scaling, 500 m blackspot geofencing, experimental optical-looming diagnostic guards, source ZIP path/symlink/untracked exclusions, and ISO BMFF MP4 + static `ffprobe` validation. *(On unprivileged Windows environments, 1 symlink test is skipped cleanly.)*
* Compatible with `pytest` when `requirements-dev.txt` is installed (`python -m pytest -v`).

---

## Benchmark Results

> **Strict Separation:** Synthetic stress-test numbers verify deterministic physics and fail-safe logic. Real-world Indian road results evaluate the **unmodified** engine on **IDD-AW** (*Shaik et al., WACV 2024*) frames and report real failure cases transparently.

### A. Controlled Synthetic Physics Stress-Test (`results/synthetic_stress_test.json`)
Generated via `python scripts/benchmark_failures.py` across 6 deterministic conditions (270 frames; **Python CPU median: `14.0 ms`, p95: `40.41 ms`, avg: `17.55 ms`, est. `71.4 FPS`**):

<p align="center">
  <img src="results/benchmark_charts.png" alt="NIVIS Controlled Synthetic Physics Stress-Test Charts" width="900"/>
</p>

| Controlled Condition (Driven / Posted) | Raw RGB Baseline (Recall / FP) | Tier-1 Phone (Recall / FP) | Tier-2 850 nm Roadmap (Recall / FP) | Tier-1 OHI -> Clamped `V_adv` (HUD) |
| :--- | :---: | :---: | :---: | :---: |
| **1. 6000K White LED Glare + Cattle** *(78 / 80, Car)* | 41.5 m *(11.1% / 0 FP)* | **82.0 m** *(100.0% / 0 FP)* | **82.0 m** *(100.0% / 0 FP)* | **1.97x -> 50.4 km/h (HUD 50)** |
| **2. Pitch-Black + Black Clothes** *(72 / 80, Photon Limit)* | **0.0 m** *(0.0% / 0 FP)* | **28.0 m** *(20.0% / 0 FP, Photon Wall)* | **82.0 m** *(100.0% / 0 FP)* | **1.67x -> 51.7 km/h (HUD 50)** |
| **3. Pitch-Black + Parked Tractor** *(75 / 80, Heavy Bus)* | **0.0 m** *(0.0% / 0 FP)* | **28.0 m** *(20.0% / 0 FP)* | **82.0 m** *(100.0% / 0 FP)* | **2.01x -> 47.9 km/h (HUD 45)** |
| **4. Heavy Rain + Wipers + Glare** *(70 / 80, Rain)* | 82.0 m *(81.0% / **10 FP**)* | **73.0 m** *(85.7% / **0 FP**, 3/3 wipers)* | **80.5 m** *(97.6% / **0 FP**)* | **4.19x -> 28.4 km/h (HUD 25)** |
| **5. Halogen Truck (IR) + Bumps** *(76 / 80, Heavy Bus)* | 64.0 m *(2.2% / 0 FP)* | **80.5 m** *(97.8% / 0 FP)* | **82.0 m** *(100.0% / 0 FP)* | **2.12x -> 47.0 km/h (HUD 45)** |
| **6. Daytime Rural Village** *(75 / **40 Posted**)* | 47.5 m *(2.2% / 0 FP)* | **40.0 m** *(37.8% / 0 FP)* | **40.0 m** *(37.8% / 0 FP)* | **0.74x -> 40.0 km/h (HUD 40, CLAMPED; V_vis 90.5)** |

* **Fail-Safe & Dynamics Checks (All PASS):** Occluded lens (`std=0.00 < 3.0`), severe blur (`Laplacian var=0.14 < 6.0`), stale GPS (`>3.0 s`), and poor GPS (`>25 m`) all trigger `UNASSESSABLE`; glare attack/1.0 s decay `0.65 -> 0.436`; OHI hysteresis & 8 s cooldown `True`.

### B. Real-World Indian Road Benchmark (`IDD-AW`, `results/real_indian_benchmark.json`)
Evaluated **157 genuine Indian road frames** from **IDD-AW** (*Shaik et al., WACV 2024*, `val` split, `idd-aw-research-license`) at `480x270` using the **unmodified** `tier1_phone_rgb` pipeline. Test speeds and posted limits are explicitly assumed inputs (IDD-AW has no GPS speed or posted-sign labels).

| Evaluation Mode | Frames | Latency p50 / p95 (avg) | Glare (`>0.18`) | Clamped | `UNASSESSABLE` | `WIPER_MASKED` | Median `D_vis` / `OHI` / `V_adv` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`single_frame_mode` (Primary)** | 157 | `62.84 ms` / `115.07 ms` (`63.47 ms`) | `102` (`65.0%`) | `5` (`3.2%`) | `0` (`0.0%`) | `0` (`0.0%`) | `33.9 m` / `2.43x` / `35.8 km/h` |
| **`sequential_drive_diagnostic`** | 157 | `4.81 ms` / `166.89 ms` (`30.11 ms`) | `104` (`66.2%`) | `1` (`0.6%`) | `0` (`0.0%`) | `116` (`73.9%`)* | `22.9 m` / `3.62x` / `26.9 km/h` |

*\*Triggered by sparse, non-video-rate scene jumps between IDD-AW snapshots.*

| Condition *(assumed speed / limit)* | Drives (Frames) | Latency p50 / p95 | Glare Active | Clamped | `UNASSESSABLE` | Median `D_vis` | Median `OHI` | Median `V_adv` (HUD) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Daytime** *(65 / 40)* | `val/105`, `val/91` (37) | `71.81` / `147.72 ms` | **94.6%** *(35 glare, 2 night)* | 13.5% | 0.0% | 33.9 m | 2.43x | 35.8 km/h (35) |
| **Night** *(72 / 80, 65 / 60)* | `val/106`, `val/22` (40) | `41.05` / `97.10 ms` | 35.0% | 0.0% | 0.0% | 57.5 m | 1.67x | 51.4 km/h (50) |
| **Dusk** *(75 / 80, 70 / 60)* | `val/149`, `val/80` (40) | `37.77` / `65.60 ms` | 32.5% | 0.0% | 0.0% | 58.0 m | 1.78x | 51.7 km/h (50) |
| **Rain** *(65 / 60, `heavy_rain`)* | `val/41`, `val/26` (40) | `78.09` / `111.35 ms` | 100.0% | 0.0% | 0.0% | 17.6 m | 6.34x | 19.5 km/h (15) |

| Daytime (`val/91/00000000`, 233.7 KB) | Night (`val/106/00000000`, 188.7 KB) |
| :---: | :---: |
| ![IDD-AW Daytime Proof](results/real_proof_frames/proof_daytime.png) | ![IDD-AW Night Proof](results/real_proof_frames/proof_night.png) |
| **Dusk (`val/149/00000000`, 145.9 KB)** | **Rain (`val/41/00000000`, 272.6 KB)** |
| ![IDD-AW Dusk Proof](results/real_proof_frames/proof_dusk.png) | ![IDD-AW Rain Proof](results/real_proof_frames/proof_rain.png) |

---

## Honest Limitations and Observed Failure Cases

1. **Daytime Sky/Shade Misclassified as Night Glare (`37/37` IDD-AW daytime frames):** `estimate_glare_and_veil_fast()` requires `road_median > 78.0 AND sat_frac < 0.005`; bright overcast skies and shaded asphalt produced `35` `GLARE_VEIL_ECLIPSE` and `2` `NIGHT_STACK_FREESPACE` frames (`0` `DAYTIME_CORRIDOR`; `proof_daytime.png`).
2. **Night Headlight Glare Underestimation (`proof_night.png`, `val/106/00000000`):** Compact oncoming headlights across a wide horizontal band yielded `raw_glare_index=0.036` (`g=0.023`, `D_vis=57.1 m` on that individual proof frame, compared with the `57.5 m` median across all 40 night frames).
3. **False Wiper Masking on Sparse Frame Jumps (`116/157`, `73.9%` sequential):** `detect_wiper_sweep()` assumes continuous video-rate cadence; sparse snapshots trigger false wiper masking and 3-frame ghosting.
4. **Upper-Trapezoid ROI Edge False Positives (`proof_dusk.png`, `proof_daytime.png`):** Roadside trees, poles, and horizon silhouettes inside the fixed `horizon_frac=0.43` trapezoid can trigger boxes; the Horizon Y-slider helps align pitch.
5. **Mixed Lighting Within Single IDD-AW Sessions:** `val/106` (night), `val/149` (dusk), and `val/91` (daytime) were consistent, whereas `val/22` spanned night to daylight and `val/41` contained daytime rain with windshield droplets.
6. **Python vs. Synthetic Latency:** Real `480x270` Python single-frame median latency was `62.84 ms` (~15.9 FPS) vs. `14.0 ms` on the synthetic `320x180` stress test.
7. **Optical & Material Limits:** Tier-1 hits a visible-light photon wall on matte-black clothing beyond ~28 m in zero light. Tier-2 `850 nm` NIR (35-55 m realistic reach) reveals dyed cotton (45-80%), but carbon-black targets (rubber tires, wet asphalt) stay low-reflectance, older Halogen trucks emit ~46% relative IR, and heavy rain/fog scatter NIR.
8. **No Ground-Truth Speed/Obstacle Recall in IDD-AW Run:** `hazard_detected_frames` counts ROI anomaly detections only; IDD-AW lacks GPS speed logs and posted speed-limit signage.

---

## Hardware BOM and Attribution

Tier-1 runs today at **INR 0** (+INR 150 windshield clip). Full Tier-2 specs, mounting, and IEC 62471 Class 1 safety notes are in [hardware/NIR_850nm_Pod_Spec.md](hardware/NIR_850nm_Pod_Spec.md); dataset and library credits (IDD-AW WACV 2024, MoRTH 2024/2025, `IRC:73`/`IRC:SP:84`, OSM/CARTO/Leaflet) are in [ATTRIBUTION.md](ATTRIBUTION.md).

| Tier-2 Component (Roadmap) | Est. Cost (INR) |
| :--- | :---: |
| USB-C UVC NoIR Camera (OV2710 / IMX291, no IR-cut) | 600 |
| `850 nm` +/- 25 nm OD3 Narrow Bandpass Filter | 150 |
| External IP65 12V `850 nm` IR Emitter (IEC 62471 Class 1, bumper/grille) | 650 |
| Anti-Reflection Shroud + Mount | 100 |
| **Total Tier-2 Add-On** | **INR 1,500** |

---

## Future Scope (Phase-2 Field Validation)

* **Oncoming Headlight Optical-Looming ($\tau = s / \dot{s}$) & Single-Lamp Ambiguity (Experimental Diagnostic Module):** Implemented strictly as a read-only, isolated Future-Scope diagnostic (`OncomingHeadlightLoomingEstimator` in `engine/vision_physics.py` and `static/js/nivis_engine.js`, surfaced in Tab 1's calibration strip). Using the oncoming headlamp horizon band, it classifies `PAIRED_ONCOMING`, `SINGLE_LAMP_AMBIGUOUS` (two-wheeler vs. one-eyed truck), `UNRELIABLE_BLOOM` (fused glare cores), and `UNRELIABLE_SHAKE`, computing projective time-to-pass $\tau = s / \dot{s}$ (Lee, 1976) without neural networks. **Strictly isolated as Future Scope (never alters `V_advisory` and never emits overtaking advice)** until calibrated on continuous 30 FPS Indian night highway video.
* **Tier-2 External `850 nm` NIR Pod + Android `libuvc` Bridge:** Field validation of bumper/grille-mounted IP65 illuminators under IEC 62471 Class 1 divergence limits across budget Android Go devices.

---

## Demo Video, Pitch Deck & Live Access

<!-- SUBMISSION_LINKS_START -->
* **Live HTTPS Mobile PWA (Try Instantly on Phone or Laptop):** https://nivis-chi.vercel.app *(Supports live camera, IMU roughness, OLED Night HUD, Airplane-Mode install, CoERS Sanjaya Map & DDHI Budget Optimizer)*
* **GitHub Repository:** https://github.com/shivansh189/nivis
* **GitHub Release `v2.0.0` (Wheel, Source ZIP, Idea DOCX, Pitch Deck PPTX, 114 s Demo Video):** https://github.com/shivansh189/nivis/releases/tag/v2.0.0
* **Pitch Deck (9 Slides, 16:9):** `NIVIS_Pitch_Deck.pptx` in Release `v2.0.0` + web copy in [submission_cards/Card04_Pitch_Deck.html](submission_cards/Card04_Pitch_Deck.html)
* **Demo Video (114.23 s, 1280x720 H.264/AAC):** `NIVIS_Demo_2027.mp4` in Release `v2.0.0` (demonstrates core Tier-1 offline PWA + Sanjaya workflow; stamp Google Drive URL via `--demo-url`)
* **Source Code Archive:** `NIVIS_Source_Code.zip` in Release `v2.0.0` (stamp Google Drive URL via `--code-drive-url`)
<!-- SUBMISSION_LINKS_END -->

---

## Team StellarieX and Contributors

| Contributor | Verified Contributions |
| :--- | :--- |
| **Shivansh Sahni** | Project Lead, architecture, IRC braking & visibility physics (`engine/speed_physics.py`), vision pipeline (`engine/vision_physics.py`), offline Mobile PWA (`static/`), Odisha *Sanjaya* audit & Tier-2 spec (`engine/sanjaya_audit.py`, `hardware/`), Vercel deployment, and PR #3 security/concurrency fixes (`14788d1`). |
| **Dhrrishit V Deka** | Live GPS fail-safes, advisory speed bounds, pass-rebuild revocation & PWA asset hardening (PR #17), plus research, validation support, and hackathon pitch & documentation review. |
| **Vaishnavi Mishra** | Data provenance hardening & PWA lifecycle cleanup (PR #1), logging security, GPS consent, coordinate coarsening, idempotency & revocation hardening (PR #2 & PR #3), Field Instrument UI/mobile UX redesign (PR #6 & PR #16), OLED Night HUD, adaptive FPS lifecycle & JS regression suite. |
| **Namratha A. S.** | Backend hardening milestone (HTTP security headers, rate limiting, `200 m / 60 s` spatial-temporal dedup, two-pass consensus tagging, automated `unittest` suite), script reorganization, real-world IDD-AW benchmarking, submission packager, and open-source documentation (PR #4 & PR #5). |

---

## License

Released under the [MIT License](LICENSE). Third-party dataset and library terms are documented in [ATTRIBUTION.md](ATTRIBUTION.md).
