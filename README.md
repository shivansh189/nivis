<div align="center">

# VIRAM: Night Infrared Visibility & IRC Speed

**Offline Mobile Visibility-Bounded Safe Speed (`OHI`), Clamped Village/Highway Advisory, and CoERS Sanjaya Rural Night-Audit Platform**

[![Track](https://img.shields.io/badge/Track%201-Safer%20Speeds%20on%20Rural%20Roads%20%26%20Highways-f59e0b?style=flat-square)](https://unstop.com/hackathons/road-safety-innovation-challenge-and-hackathon-2027-iit-madras-1849206)
[![Event](https://img.shields.io/badge/IIT%20Madras%20CoERS-PanIIT%20Odisha%20Summit%202027-10b981?style=flat-square)](#)
[![Tier 1](https://img.shields.io/badge/Tier--1%20PoC-INR%200%20Offline%20PWA%20(Working%20Today)-38bdf8?style=flat-square)](#)
[![Tier 2](https://img.shields.io/badge/Tier--2%20Roadmap-INR%201%2C500%20External%20850nm%20NIR%20Pod-6366f1?style=flat-square)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-slate?style=flat-square)](LICENSE)

*Built for the **Road Safety Innovation Challenge & Hackathon 2027** (CoERS & RBG Labs, IIT Madras | PanIIT Odisha Summit 2027)*

</div>

---

## 1. Overview and Problem

* **Theme:** **Safer Speeds on Rural Roads and Highways**
* **Road Users & Place:** Night-time vehicle occupants (passenger cars, overnight sleeper buses, heavy trucks, two-wheelers) and unlit vulnerable road users (pedestrians in dark clothing, stray cattle resting on warm asphalt, unlit agricultural tractor-trolleys) on **National Highways cutting through rural India (e.g., NH-16 Khurda-Balugaon-Rambha, Odisha)** and **untolled 2-lane rural State/District Highways (e.g., SH-13 Puri-Konark, Cuttack-Athagarh MDR)**.
* **The Problem:** In India, **70.8% of road deaths occur in rural areas**, **~70% of crashes involve over-speeding**, and **National Highways carry 36.6% of fatalities** (MoRTH 2024; Odisha crash severity reached **50.7 deaths/100 accidents** in 2025). At night, oncoming **6000K White LED high beams**, zero street lighting, and monsoon rain collapse real visibility to **20-45 meters** while vehicles continue at **75-90 km/h**, requiring **85-135 meters** to stop (*"overdriving your headlights"*). Fixed speed cameras cost INR 10-15 Lakh, struggle in night glare/rain, and do not exist on untolled rural roads; OEM ADAS costs INR 2.5L+; and bare visible-light smartphone cameras physically hit a photon wall on matte-black clothing in pitch darkness.

**VIRAM** separates **what runs today at zero hardware cost** from its **validated optical hardware roadmap**:

| Tier | Status & Cost | What It Does | Who Uses It |
| :--- | :---: | :--- | :--- |
| **Tier-1: Offline Mobile PWA** | **Working PoC Today** *(INR 0; existing phone + INR 150 clip)* | Computes live **Overdriving-Your-Headlights Index (`OHI = d_stop / D_vis`)** under glare, darkness & wet friction, clamped strictly by `V_advisory = min(V_vis, V_curve, V_posted)` (floored to nearest 5 km/h on HUD). Runs 100% in Airplane Mode with precached Web Audio WAV alerts, `UNASSESSABLE` fail-safe gating, asymmetric human glare recovery, OHI hysteresis, and an offline Odisha corridor map. | Rural commuters, highway cabs, overnight buses & patrol vehicles |
| **Tier-2: External-Emitter `850 nm` NIR Pod** | **Validated Optical Extension / Hardware Roadmap** *(+INR 1,500)* | Addresses the physical visible-light photon wall: dyed black cotton reflects **45-80% at 850 nm** while 6000K White LEDs emit **<3% at 850 nm**. Uses an **exterior IP65 bumper/grille emitter** (IEC 62471 Class 1 capped, **35 to 55 m** realistic range) to eliminate interior windshield backscatter. Works via browser `getUserMedia` on desktop/Android 14+ Camera2-UVC devices; older Android Go phones use a lightweight native `libuvc` bridge. | Overnight State Transport buses (**OSRTC**), private sleeper buses, freight fleets |
| **Government Audit Layer (CoERS *Sanjaya*)** | **Working PoC Today** *(INR 0 / km; 2 KB Wi-Fi sync)* | Aggregates consented rural night-glare and high-OHI session logs with **spatial-temporal deduplication (200 m / 60 s)** and **two-pass consensus tagging (`Single-Pass` vs `Confirmed Blackspot`)** into a **CoERS *Sanjaya*-compatible GeoJSON**. | **NHAI**, **State PWD**, **Odisha Transport Dept**, **CoERS IIT Madras** |

---

## 2. Architecture

```mermaid
flowchart LR
    A["Phone Rear Cam / USB-C Cam + GPS"] --> B["Fail-Safe UNASSESSABLE Gate\n(Occlusion, Blur, Stale/Poor GPS)"]
    B --> C["Wiper Mask + Horizon Pitch Lock\n+ 3-Frame Temporal Stack"]
    C --> D["Fast Veiling-Glare Subtraction\n+ 1D Local-Beam Normalization (480x270)"]
    C --> E["Asymmetric Glare Recovery (alpha=0.65, tau=2.5s)\n+ IRC:73/SP:84 Braking Physics\nV_adv = min(V_vis, V_curve, V_posted)"]
    D --> F["OHI Hysteresis (>1.15x/1s, <0.95x)\n+ Offline WAV Audio + Red Night HUD"]
    E --> F
    E --> G["Hardened API (CSP, Rate Limit, Consent)\n200m/60s Dedup + Two-Pass Consensus\nCoERS Sanjaya GeoJSON + Offline SVG Map"]
```

### Tier-2 Optical Roadmap Schematic
<p align="center">
  <img src="hardware/nir_pod_schematic.svg" alt="VIRAM Tier-2 850nm NIR Optical Roadmap Schematic" width="900"/>
</p>

### Repository Layout
```text
.
├── app.py                              # Hardened stdlib HTTP server (PWA host + REST APIs)
├── requirements.txt                    # Pinned minimal runtime deps: numpy, scipy, pillow, matplotlib
├── requirements-dev.txt                # Dev/test & optional MP4 decoding notes
├── LICENSE                             # MIT License
├── ATTRIBUTION.md                      # Datasets (IDD-AW), standards, libraries & migration note
├── CONTRIBUTING.md                     # Fork/branch workflow, tests & security invariants
├── scripts/
│   ├── benchmark_failures.py           # Controlled Synthetic Physics Stress-Test CLI + Fail-Safe checks
│   ├── evaluate_real_video.py          # Real Indian dashcam/phone .MP4 & frame-dir evaluation CLI
│   └── generate_audio_cues.py          # Generates 4 offline Airplane-Mode WAV alert cues
├── engine/
│   ├── speed_physics.py                # IRC:73/SP:84 braking, posted clamping, UNASSESSABLE, hysteresis
│   ├── vision_physics.py               # Vectorized 1D local-beam parity, blur/occlusion gate, glare filter
│   ├── scene_simulator.py              # Controlled synthetic rural optical/spectral stress-test generator
│   └── sanjaya_audit.py                # Odisha corridors, Haversine dedup, consensus & Sanjaya GeoJSON
├── static/                             # 100% Airplane-Mode Offline Mobile PWA (480x270 ROI)
│   ├── index.html / manifest.json / sw.js / icon.svg
│   ├── audio/                          # 4 precached offline WAV cues
│   ├── css/styles.css                  # Responsive desktop + 390x844 mobile HUD styling
│   └── js/
│       ├── viram_engine.js             # 480x270 on-device JS engine (1D local-beam parity)
│       └── app_ui.js                   # Horizon slider, Web Audio WAV player, offline SVG map fallback
├── tests/
│   └── test_backend_hardening.py       # Unit + HTTP tests (security headers, rate limit, dedup, consensus)
├── hardware/
│   ├── NIR_850nm_Pod_Spec.md           # External IP65 emitter spec, IEC 62471 Class 1, UVC/libuvc note
│   └── nir_pod_schematic.svg
├── results/
│   ├── synthetic_stress_test.json      # Latest deterministic synthetic stress-test report
│   ├── benchmark_report.json           # Preserved earlier synthetic benchmark report
│   ├── benchmark_charts.png            # Synthetic stress-test charts
│   ├── real_indian_benchmark.json      # Real IDD-AW (WACV 2024) 157-frame evaluation report
│   └── real_proof_frames/              # 4 annotated real-world proof PNGs (<300 KB each)
├── sample_data/
│   └── viram_odisha_sanjaya.geojson    # Pre-exported CoERS Sanjaya-compatible Odisha GeoJSON
└── submission_cards/                   # Unstop Card 01 (Idea), Card 03 (2-Min Script), Card 04 (9-Slide Deck)
```

---

## 3. Setup, Run, and Tests

### Prerequisites
* **Python 3.11+** (tested on Python 3.13.7; required by `pillow==13.0.0`)
* Zero GPU, zero PyTorch/CUDA, zero Docker required.
* Optional for direct `.mp4` decoding in `scripts/evaluate_real_video.py`: `opencv-python` or `ffmpeg` on `PATH` (directories of extracted PNG/JPG frames work with Pillow only).

### Quick Start
```bash
# 1. Install pinned runtime dependencies
python -m pip install -r requirements.txt

# 2. Run automated backend-hardening tests (stdlib unittest, zero extra deps)
python -m unittest discover -s tests -v

# 3. Run the controlled synthetic physics stress-test
python scripts/benchmark_failures.py

# 4. Start the Offline Mobile PWA & Odisha Audit Server
python app.py
```

### Real Footage Evaluation CLI
```bash
python scripts/evaluate_real_video.py --input path/to/frames_or_clip.mp4 --speed 72 --posted-limit 80
```
Outputs latency p50/p95 (ms), `OHI`, `D_vis`, `V_advisory`, glare score, `UNASSESSABLE` count, `results/real_indian_benchmark.json`, and annotated side-by-side proof PNGs.

### Android Phone Live Camera Testing (No Self-Signed HTTPS)
```bash
adb reverse tcp:8000 tcp:8000
```
Open `http://localhost:8000` in Android Chrome (`localhost` is a secure context for `getUserMedia` + GPS) and tap **Add to Home Screen** for Airplane-Mode operation.

### Backend Security & Configuration
`app.py` enforces `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, a tight `Content-Security-Policy`, DNS rebinding / same-origin CSRF checks, bounded concurrency (`503`), request deadlines (`408`), strict `POST` framing (`400`/`413`/`415`/`501`), per-client rate limiting on `POST /api/sanjaya/log` (`429` + `Retry-After`), affirmative `gps_consent=true` for non-fallback coordinates, 3-decimal coarsening, `idempotency_key` deduplication, server-side revocation tombstones (`409`), `200 m / 60 s` spatial-temporal deduplication, and conservative two-pass consensus (`Single-Pass` -> `Confirmed Blackspot` only after >=2 separated live-GPS passes).

Environment variables (renamed from legacy `NIVIS_*`; see [CONTRIBUTING.md](CONTRIBUTING.md)):
* `PORT` (default `8000`)
* `VIRAM_ALLOWED_HOSTS` (comma-separated extra host authorities)
* `VIRAM_EXTERNAL_SCHEME` (`http` or `https`)
* `VIRAM_TRUST_PROXY` (`1` to honor `X-Forwarded-Proto` and `X-Forwarded-For`)

---

## 4. Benchmark Results

> **Strict Separation:** Synthetic stress-test numbers verify deterministic physics and fail-safe logic. Real-world Indian road results below evaluate the **unmodified** engine on **IDD-AW** (*Shaik et al., WACV 2024*) frames and transparently report real failure cases.

### A. Controlled Synthetic Physics Stress-Test (`results/synthetic_stress_test.json`)
Generated reproducibly by `python scripts/benchmark_failures.py` across 6 deterministic rural conditions (270 evaluated frames; **Python CPU median latency: `14.39 ms`, p95: `69.69 ms`, avg: `20.82 ms`, est. `69.5 FPS`**):

<p align="center">
  <img src="results/benchmark_charts.png" alt="VIRAM Controlled Synthetic Physics Stress-Test Charts" width="900"/>
</p>

| Controlled Condition (Driven Speed / Posted Limit) | Raw RGB Baseline First Detect (Recall / FP) | Tier-1 INR 0 Phone (Recall / FP) | Tier-2 850 nm Roadmap (Recall / FP) | Tier-1 OHI -> Clamped `V_advisory` (HUD 5 km/h Floor) |
| :--- | :---: | :---: | :---: | :---: |
| **1. 6000K White LED Glare + Unlit Cattle** *(78 / 80 km/h, Car)* | 41.5 m *(11.1% / 0 FP)* | **82.0 m** *(100.0% / 0 FP)* | **82.0 m** *(100.0% / 0 FP)* | **1.97x -> 50.4 km/h (HUD 50)** |
| **2. Pitch-Black + Matte-Black Clothes** *(72 / 80 km/h, Photon Limit)* | **0.0 m** *(0.0% / 0 FP)* | **28.0 m** *(20.0% / 0 FP, Photon Wall)* | **82.0 m** *(100.0% / 0 FP)* | **1.67x -> 51.7 km/h (HUD 50)** |
| **3. Pitch-Black + Parked Unlit Tractor** *(75 / 80 km/h, Heavy Bus)* | **0.0 m** *(0.0% / 0 FP)* | **28.0 m** *(20.0% / 0 FP)* | **82.0 m** *(100.0% / 0 FP)* | **2.01x -> 47.9 km/h (HUD 45)** |
| **4. Heavy Monsoon Rain + Wipers + Wet Glare** *(70 / 80 km/h, Rain)* | 82.0 m *(81.0% / **10 FP**)* | **73.0 m** *(85.7% / **0 FP**, 3/3 wipers)* | **80.5 m** *(97.6% / **0 FP**)* | **4.19x -> 28.4 km/h (HUD 25)** |
| **5. Older Halogen Truck (IR) + Bumps** *(76 / 80 km/h, Heavy Bus)* | 64.0 m *(2.2% / 0 FP)* | **80.5 m** *(97.8% / 0 FP)* | **82.0 m** *(100.0% / 0 FP)* | **2.12x -> 47.0 km/h (HUD 45)** |
| **6. Daytime Rural Village Entry** *(75 / **40 km/h Posted**)* | 47.5 m *(2.2% / 0 FP)* | **40.0 m** *(37.8% / 0 FP)* | **40.0 m** *(37.8% / 0 FP)* | **0.74x -> 40.0 km/h (HUD 40, CLAMPED; V_vis 90.6)** |

* **Fail-Safe & Dynamics Unit Checks (All PASS):**
  * Occluded lens (`std=0.00 < 3.0`) -> `UNASSESSABLE: True`
  * Severe blur/defocus (`Laplacian var=0.14 < 6.0`) -> `UNASSESSABLE: True`
  * Stale GPS (`>3.0 s`) & poor GPS accuracy (`>25 m`) -> `UNASSESSABLE: True`
  * Asymmetric glare recovery: attack `0.65` -> slow decay `0.436` after 1.0 s
  * OHI hysteresis (`>1.15x` >=1.0 s / clears `<0.95x`) & 8 s audio cooldown: `True`

### B. Real-World Indian Road Benchmark (`IDD-AW`, `results/real_indian_benchmark.json`)
Evaluated **157 genuine Indian road frames** from **IDD-AW** (*Shaik et al., WACV 2024*, `val` split, `idd-aw-research-license`) at `480x270` using the **unmodified** `tier1_phone_rgb` pipeline. Because IDD-AW does not provide GPS speed or posted speed signs, assumed benchmark speeds/limits are explicitly labeled in the JSON.

| Evaluation Mode | Frames | Latency p50 / p95 (avg) | Glare Active (`>0.18`) | Speed Clamped | `UNASSESSABLE` | `WIPER_MASKED` | Median `D_vis` / `OHI` / `V_adv` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`single_frame_mode` (Primary)** | 157 | `62.84 ms` / `115.07 ms` (`63.47 ms`) | `102` (`65.0%`) | `5` (`3.2%`) | `0` (`0.0%`) | `0` (`0.0%`) | `33.9 m` / `2.43x` / `35.8 km/h` |
| **`sequential_drive_diagnostic`** | 157 | `4.81 ms` / `166.89 ms` (`30.11 ms`) | `104` (`66.2%`) | `1` (`0.6%`) | `0` (`0.0%`) | `116` (`73.9%`)* | `22.9 m` / `3.62x` / `26.9 km/h` |

*\*High `WIPER_MASKED` rate in sequential mode occurs because IDD-AW groups sparse, non-video-rate snapshots across changing scenes rather than 15 FPS continuous video.*

**Per-Condition Breakdown (`single_frame_mode`):**

| Condition | Drives (Frames) | Latency p50 / p95 | Glare Active | Clamped | `UNASSESSABLE` | Median `D_vis` | Median `OHI` | Median `V_adv` (HUD) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Daytime** *(assumed 65 / 40 limit)* | `val/105`, `val/91` (37) | `71.81` / `147.72 ms` | **94.6%** *(35 glare, 2 night)* | 13.5% | 0.0% | 33.9 m | 2.43x | 35.8 km/h (35) |
| **Night** *(assumed 72 / 80, 65 / 60)* | `val/106`, `val/22` (40) | `41.05` / `97.10 ms` | 35.0% | 0.0% | 0.0% | 57.5 m | 1.67x | 51.4 km/h (50) |
| **Dusk** *(assumed 75 / 80, 70 / 60)* | `val/149`, `val/80` (40) | `37.77` / `65.60 ms` | 32.5% | 0.0% | 0.0% | 58.0 m | 1.78x | 51.7 km/h (50) |
| **Rain** *(assumed 65 / 60, `heavy_rain`)* | `val/41`, `val/26` (40) | `78.09` / `111.35 ms` | 100.0% | 0.0% | 0.0% | 17.6 m | 6.34x | 19.5 km/h (15) |

#### Four Real-World Annotated Proof PNGs (IDD-AW `val`, `<300 KB` each)

| Daytime (`val/91/00000000`, 233.7 KB) | Night (`val/106/00000000`, 188.7 KB) |
| :---: | :---: |
| ![IDD-AW Daytime Proof](results/real_proof_frames/proof_daytime.png) | ![IDD-AW Night Proof](results/real_proof_frames/proof_night.png) |
| **Dusk (`val/149/00000000`, 145.9 KB)** | **Rain (`val/41/00000000`, 272.6 KB)** |
| ![IDD-AW Dusk Proof](results/real_proof_frames/proof_dusk.png) | ![IDD-AW Rain Proof](results/real_proof_frames/proof_rain.png) |

---

## 5. Honest Limitations and Observed Failure Cases

1. **Daytime Sky/Shade Misclassified as Night Glare (Observed on `37/37` IDD-AW daytime frames in single-frame mode):** `estimate_glare_and_veil_fast()` requires `road_median > 78.0 AND sat_frac < 0.005`; bright overcast skies and shaded asphalt frequently violate this threshold, resulting in `35` `GLARE_VEIL_ECLIPSE` frames and `2` `NIGHT_STACK_FREESPACE` frames (`0` `DAYTIME_CORRIDOR`; `proof_daytime.png`).
2. **Night Headlight Glare Underestimation (Observed on `proof_night.png`, `val/106/00000000`):** Localized oncoming headlights across a wide horizontal band produced `raw_glare_index=0.036` (`g=0.023`, `D_vis=57.1 m`), showing that a global saturation-fraction metric under-reacts to compact point-source high beams on dark highways.
3. **False Wiper Masking on Sparse Frame Jumps (`116/157`, `73.9%` in sequential mode):** `detect_wiper_sweep()` assumes continuous video-rate frame cadence; sparse snapshots or sudden lighting/tunnel transitions trigger false wiper masking and 3-frame stacking ghosting.
4. **Upper-Trapezoid ROI Edge False Positives (`proof_dusk.png`, `proof_daytime.png`):** Roadside trees, poles, and horizon silhouettes inside the fixed `horizon_frac=0.43` trapezoid can trigger anomaly boxes; dashcam pitch alignment via the Horizon Y-slider helps mitigate this.
5. **Mixed Lighting Within Single IDD-AW Sessions:** `val/106` (night), `val/149` (dusk), and `val/91` (daytime) were lighting-consistent, while `val/22` spanned dark night to bright daylight and `val/41` contained daytime rain with windshield droplets.
6. **Python vs. On-Device JS Latency:** On real `480x270` frames, Python single-frame CPU median latency was `62.84 ms` (~15.9 FPS) versus `14.39 ms` on the smaller synthetic `320x180` stress test.
7. **Optical & Material Physics Limits:** Tier-1 bare phones hit a visible-light photon wall on matte-black clothing beyond ~28 m in zero light. Tier-2 `850 nm` NIR (35-55 m realistic range) reveals dyed cotton (45-80%), but carbon-black targets (rubber tires, wet asphalt) remain low-reflectance, older tungsten Halogen trucks emit ~46% relative 850 nm IR, and heavy rain/fog scatter NIR light.
8. **No Ground-Truth Speed/Obstacle Recall in IDD-AW Run:** `hazard_detected_frames` counts ROI anomaly detections only; IDD-AW lacks GPS speed logs and posted speed-limit signage.

---

## 6. Data, Components, and Attribution

See [ATTRIBUTION.md](ATTRIBUTION.md) for full dataset, standard, GIS, and library credits (including **IDD-AW WACV 2024**, MoRTH 2024/2025, `IRC:73`/`IRC:SP:84`, IEC 62471 Class 1, OSM/CARTO/Leaflet, NumPy, SciPy, Pillow, and Matplotlib).

### Tier-2 Hardware Components List (Roadmap: INR 1,500)
*Tier-1 Working PoC requires **INR 0** hardware (existing Android phone + INR 150 clip). See [hardware/NIR_850nm_Pod_Spec.md](hardware/NIR_850nm_Pod_Spec.md).*

| Component | Specification & Mounting | Est. Cost (INR) |
| :--- | :--- | :---: |
| USB-C UVC NoIR Camera Module | 720p/1080p OV2710 / IMX291 without IR-cut (clean wiper zone or exterior) | 600 |
| `850 nm` Narrow Bandpass Filter | 850 nm +/- 25 nm OD3 visible-blocking glass | 150 |
| External IP65 12V `850 nm` IR Emitter | IEC 62471 Class-1 capped emitter on **exterior front bumper/grille** (35-55 m reach) | 650 |
| Anti-Reflection Shroud + Bracket | Matte-black lens hood / IP65 mount | 100 |
| **Total Tier-2 Add-On** | *Desktop/Android 14+ Camera2-UVC via browser; older Android Go via `libuvc` bridge* | **INR 1,500** |

---

## 7. Demo and Pitch Links

*Replace these placeholders with public Google Drive URLs prior to creating the final submission package:*

* **Demo Video (<=2 min, Google Drive):** `https://drive.google.com/ (add public link before packaging)`
* **Pitch Deck (<=10 slides PDF, Google Drive):** `https://drive.google.com/ (add public link before packaging)`
* **Idea Submission PDF (Google Drive):** `https://drive.google.com/ (add public link before packaging)`

---

## 8. Team and Contributors

| Contributor | Verified Contributions |
| :--- | :--- |
| **Shivansh Sahni** | Project Lead, architecture, IRC braking & visibility physics (`engine/speed_physics.py`), vision pipeline (`engine/vision_physics.py`), offline Mobile PWA (`static/`), Odisha *Sanjaya* audit & Tier-2 spec (`engine/sanjaya_audit.py`, `hardware/`), and PR #3 security/concurrency follow-up fixes (`14788d1`). |
| **Vaishnavi Mishra** | Data provenance hardening & PWA lifecycle cleanup (PR #1, `33aa71d`), logging security, GPS consent, coordinate coarsening, idempotency & revocation hardening (PR #2, `9b7310a`), and security review hardening (PR #3, `249aa10`). |
| **`namrathagowda0405`** | Backend hardening milestone (HTTP security headers, rate limiting, `200 m / 60 s` spatial-temporal dedup, two-pass consensus tagging, automated `unittest` suite), script reorganization & real-world IDD-AW benchmarking, VIRAM rebrand, cleanup, and open-source documentation (`feature/viram-backend-validation`). |

---

## 9. License

Released under the [MIT License](LICENSE). Third-party dataset and library terms are documented in [ATTRIBUTION.md](ATTRIBUTION.md).
