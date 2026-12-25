# NIVIS Design System & Primary Screen Specification

**Direction:** Field Instrument / Cartographic Precision  
**Product Name:** **NIVIS** *(Night Infrared Visibility & IRC Speed)*  
*Note: Upstream `main` (`453ab95`) temporarily contains `NIVIS` naming pending a teammate revert. All design specifications in this document target **NIVIS** without introducing new rebranding changes.*

---

## 1. Visual Identity & Product Personality

NIVIS is a **precision field instrument for night-time road visibility and stopping-distance decisions** on rural Indian roads and highways. Its aesthetic borrows from maritime rangefinders, survey instruments, and printed topographic/road-audit charts - quiet, matte, legible in low light, and strictly honest about uncertainty.

It must feel:
- **Calm and authoritative:** minimal chrome, disciplined ink hierarchy, zero visual noise.
- **Instrument-grade:** crisp `1 px` hairlines, tabular figures, physical scale bars, unambiguous units.
- **Conservatively honest:** modelled estimates, synthetic demos, unverified logs, and `UNASSESSABLE` states are visibly distinguished - never smoothed over or dressed up as validated measurements.

It must **not** feel like a racing game, cyberpunk HUD, generic SaaS dashboard, or template-generated admin panel.

---

## 2. Color System & Contrast Verification

All foreground/background pairings below were verified with WCAG 2.1 relative-luminance contrast ratios. Primary application chrome and the pitch-black Night HUD intentionally use **distinct** surface systems.

### 2.1 Primary Field-Instrument Palette

| Token | Hex | Role | Contrast Notes (WCAG 2.1) |
| :--- | :--- | :--- | :--- |
| `--bg` | `#101B1B` | Petrol ink - primary page canvas | - |
| `--surface` | `#1C2A28` | Deep moss - raised instrument panel & bar | Subtle step above `#101B1B`; no shadows |
| `--surface-deep` | `#0B1313` | Recessed canvas frame, input well, table header | Crisp contrast inside `#1C2A28` panels |
| `--border` | `#2C3E3B` | Standard `1 px` hairline rule & divider | Structural only |
| `--border-strong` | `#465B57` | Active control edge, focused frame | Structural only |
| `--ink` | `#E7E3D7` | Warm chalk - primary text & numerals | **13.70:1** on `#101B1B` (AAA), **11.60:1** on `#1C2A28` (AAA) |
| `--ink-muted` | `#B5B3A6` | Secondary labels & metadata | **8.34:1** on `#101B1B` (AAA), **7.06:1** on `#1C2A28` (AAA) |
| `--ink-faint` | `#85928C` | Tertiary captions, timestamps, footnotes | **5.43:1** on `#101B1B` (AA), **4.60:1** on `#1C2A28` (AA) |
| `--copper` | `#C17B55` | Oxidized copper - active focus, calibration mark, hairline indicator | **5.22:1** on `#101B1B` (AA); **4.42:1** on `#1C2A28` (AA-large) |
| `--copper-text` | `#DF966D` | Lit copper - small active text/icons on dark surfaces | **7.30:1** on `#101B1B` (AAA) |
| `--citron` | `#D2C77A` | Dry citron - `CAUTION`, `SIMULATED DEMO`, `MODELLED`, `SEEDED DEMO`, `UNVERIFIED` flags | **10.20:1** on `#101B1B` (AAA), **8.64:1** on `#1C2A28` (AAA) |

*Palette note:* `#C17B55` (oxidized copper) passes AA on `#101B1B` (`5.22:1`) but sits just under AA for small text on `#1C2A28` (`4.42:1`). Reserve `#C17B55` for borders, ticks, scale marks, and active underlines; use `#DF966D` whenever copper text appears on `#1C2A28`.

### 2.2 Semantic Safety & Provenance Status Mapping

Safety and warning states override brand accents so drivers never confuse calibration chrome with hazard alerts.

| State | Border / Bar | Ground | Text | Contrast | Usage |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`SAFE` / `ASSESSABLE`** | `#84B89B` (Field sage) | `#13251F` | `#CBE3D4` | **11.80:1** (AAA) | Stopping distance within modelled visibility; `#84B89B` on `#101B1B` is **7.79:1** (AAA) |
| **`CAUTION` / `CLAMPED`** | `#D2C77A` (Dry citron) | `#262312` | `#E8DF9B` | **11.61:1** (AAA) | `OHI` 0.95–1.15x, posted-limit clamp active, or reduced confidence |
| **`BLIND_OVERSPEED` / `GLARE_BLACKOUT` / `UNASSESSABLE`** | `#E05246` (Signal vermilion) | `#2E1412` | `#F5D5D0` | **12.50:1** (AAA) | Immediate slow-down warning or suppressed speed estimate; `#E05246` on `#101B1B` is **4.57:1** (AA) |
| **Provenance: `SIMULATED DEMO` / `SEEDED DEMO` / `UNVERIFIED`** | `#D2C77A` | `#262312` | `#E8DF9B` | **11.61:1** (AAA) | Always paired with explicit label text (never color alone) |
| **Provenance: `MODELLED`** | `#465B57` | `#101B1B` | `#B5B3A6` | **8.34:1** (AAA) | Attached to parametric `D_vis` and illustrative metrics |

### 2.3 Night Cockpit HUD Palette (Separate OLED Scotopic System)

When the driver opens the full-screen Night Cockpit HUD, the app switches from petrol ink to pure OLED black with red-spectrum ink only, minimizing dark-adaptation disruption.

| Token | Hex | Role | Contrast on `#000000` |
| :--- | :--- | :--- | :--- |
| `--hud-bg` | `#000000` | True black OLED background | - |
| `--hud-rule` | `#3A1512` | Hairline structural dividers only (non-text) | Decorative |
| `--hud-primary` | `#DC4A38` | Labels, secondary stats, active borders | **5.08:1** (AA) |
| `--hud-alert` | `#E55A49` | Driven speed numeral, alert border/text, hazard callout | **5.89:1** (AA) |
| `--hud-critical` | `#F2B8B0` | Advisory speed numeral (`V_adv`) & `UNASSESSABLE` message | **12.26:1** (AAA) |

*Contrast safeguard:* Darker ember reds such as `#9E3428` (`2.98:1`) and `#802A20` (`2.27:1`) **fail** WCAG AA on `#000000` and must never be used for text.

---

## 3. Typography (100% Local System Fonts, Zero Network Requests)

No Google Fonts, CDNs, or external font APIs are allowed. All faces resolve locally to preserve Airplane-Mode PWA operation.

| Role | Font Stack | Use | Weight / Features |
| :--- | :--- | :--- | :--- |
| **Instrument Display** | `"Bahnschrift", "DIN Condensed", "Arial Narrow", "Roboto Condensed", ui-sans-serif, system-ui, sans-serif` | Primary telemetry (`V_adv`, `D_vis`, Night HUD speed) | `700`, `font-variant-numeric: tabular-nums condensed`, tight line-height `1.0` |
| **Interface Sans** | `ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif` | Headings, control labels, advisories, body prose | `400` / `600` / `700`, line-height `1.35–1.45` |
| **Technical Mono** | `ui-monospace, "SFMono-Regular", Menlo, Consolas, "Liberation Mono", monospace` | Corridor IDs, units, coordinates, `OHI` ratios, latency, provenance tags, code | `500` / `700`, `font-variant-numeric: tabular-nums` |

### Type Scale

| Level | Size | Face | Usage |
| :--- | :--- | :--- | :--- |
| HUD Driven Speed | `clamp(64px, 19vw, 140px)` | Instrument Display | Night Cockpit HUD only |
| HUD Advisory Speed | `clamp(24px, 6vw, 42px)` | Instrument Display | Night Cockpit HUD only |
| Primary Telemetry | `36–40px` (`mobile: 34px`) | Instrument Display | Main screen `V_adv` and `D_vis` |
| Secondary Telemetry | `18–20px` | Technical Mono | `d_stop`, `OHI`, TTC, latency (inside disclosure/tabs) |
| Advisory Verdict | `13px` (bold) | Interface Sans | One-line driver action banner |
| Section Header | `11–12px` uppercase, `+0.06em` tracking | Technical Mono | Panel headers and table headers |
| Body / Control | `12–13px` | Interface Sans | Dropdowns, buttons, notes |
| Provenance / Unit | `10–10.5px` uppercase, `+0.05em` tracking | Technical Mono | Data-source tags, scale ticks, compact labels |

---

## 4. Spacing, Borders & Alignment

- **Base grid:** `4 px` unit (`4`, `8`, `12`, `16`, `24 px`).
- **Outer gutters:** `16 px` on mobile (`390 px`), `24 px` on desktop (`1440 px`).
- **Section rhythm:** `8–12 px` vertical gap between bands; avoid deep nested margins.
- **Borders:** `1 px solid var(--border)` hairline dividers. Prefer horizontal rules and surface shifts (`#101B1B` vs `#1C2A28`) over wrapping every metric inside its own boxed card.
- **Corner radius:** `2 px` on badges/inputs/buttons, `0–2 px` on main structural bands. Sharp cartographic corners reinforce the field-instrument identity.
- **Elevation:** surface tone only - zero drop shadows, zero blur/glassmorphism.
- **Alignment:** left-align text and labels; right-align numeric table columns; keep numeric readouts strictly `tabular-nums` so values never jitter horizontally at 15 FPS.

---

## 5. Information Hierarchy & Progressive Disclosure

The primary screen exists to answer **three questions in under two seconds**:

1. **Can the scene be assessed?** - explicit `ASSESSABLE` or `UNASSESSABLE` gate (lens occlusion, blur, stale/inaccurate GPS). Never show plausible speed estimates when unassessable.
2. **How far ahead can the road be assessed?** - modelled visibility distance `D_vis` in meters, paired directly against IRC stopping distance `d_stop` on a horizontal scale bar (visually exposing any blind gap).
3. **What speed is currently advisable?** - floored HUD advisory `V_advisory = min(V_vis, V_curve, V_posted)` in `km/h`, with a single imperative action line (`SLOW TO 45 KM/H`).

Everything else is **progressively disclosed** (expandable drawer or secondary tab) so the primary screen never turns into a spreadsheet.

---

## 6. Responsive, Touch-Target & Accessibility Rules

- **Touch targets:** minimum **`48 × 48 px`** for all important interactive controls on mobile (source mode buttons, Night HUD launch/exit, Audio toggle, Calibration drawer trigger, Log Spot, tab bar buttons). Secondary compact links inside tables/popups must remain `>= 40 px` vertically.
- **Viewport containment:** zero horizontal page scroll at `390 × 844 px` (`html, body { max-width: 100%; overflow-x: clip }`). Wide data tables scroll strictly inside `.table-wrap` on narrow viewports.
- **Breakpoints:**
  - `<= 480 px` (phone portrait, primary target `390 × 844`): single-column decision stack, single active canvas with `NIVIS | Raw | Split` selector, `>= 48 px` button rows, calibration inside expandable drawer.
  - `481–900 px` (landscape / small tablet): side-by-side canvases when height permits; 2-column secondary readouts.
  - `>= 901 px` (desktop, `1440 × 900`): max-width `1360 px`, side-by-side split-screen canvases, calibration drawer openable inline, 2-row compact instrument layout.
- **Interaction feedback:** instant crisp border/surface shift on press/hover (no bouncing, pulsing, or decorative transitions). Keyboard focus uses `2 px solid #DF966D` (`outline-offset: 2px`).
- **Non-color redundancy:** every safety status pairs color with text label + left accent bar (`SAFE`, `CAUTION`, `BLIND OVERSPEED`, `UNASSESSABLE`), so color-blind users and bright glare conditions never rely on hue alone.
- **Screen readers / semantics:** keep `title`, `aria-label`, and visible units (`m`, `km/h`, `x`, `s`). Live advisory text updates without stealing keyboard focus.

---

## 7. Data Provenance & Modelled-Value Honesty

Every number presented to a driver or judge must visibly declare its basis:

| Data Type | Required Label | Visual Treatment |
| :--- | :--- | :--- |
| Built-in procedural scenario | `SIMULATED DEMO` | Dry citron tag in header & preview caption |
| Parametric visibility estimate | `MODELLED D_VIS` | Monospace qualifier attached directly to `D_vis` label (never `"Measured Visibility"`) |
| Seeded Odisha corridor rows | `SEEDED DEMO` | Dry citron badge on every map popup, offline node caption, and table row |
| Client-submitted camera GPS | `CLIENT GPS · UNVERIFIED (~110 m)` | Muted/citron text; requires explicit unchecked-by-default consent |
| Missing / unreliable sensor input | `UNASSESSABLE` | Vermilion banner + suppressed `V_adv`, `D_vis`, `d_stop`, `OHI` (`--` / `N/A`) |

**Strict rule:** Never blend synthetic stress-test metrics with live browser readings in the same badge or chart without tagging the source of each number. Never show extra decimal places that imply field accuracy (e.g., show HUD `V_adv` as whole floored `5 km/h` steps; keep 1-decimal exact `V_adv` inside calibration/benchmark details only).

---

## 8. Night Cockpit HUD Rules (Separate Treatment)

The `#nightCockpit` overlay is for **mounted night driving**, not analytical inspection:
- True black `#000000` background, zero petrol/moss panels, zero canvas video preview.
- Red-spectrum text only (`#DC4A38`, `#E55A49`, `#F2B8B0`), hairline rules `#3A1512`.
- Shows only: header (`NIVIS NIGHT HUD` + `Exit HUD` `>= 48 px`), driven speed (`km/h`), advisory speed (`SAFE ADVISORY: XX KM/H` or `UNASSESSABLE`), one-line hazard/action alert, and 3-column bottom bar (`VISIBILITY`, `STOPPING`, `OHI`).
- All configuration controls (scenario, tier, vehicle, horizon slider, Sanjaya logging) stay **hidden** behind `Exit HUD`.
- Must support safe-area insets (`env(safe-area-inset-*)`), `100dvh`, and future opt-in Fullscreen / Screen Wake Lock without altering background logic.

---

## 9. Explicit Prohibitions

Do **not** introduce:
- Gradients on headers, panels, cards, or buttons.
- Neon glows, drop shadows, glassmorphism, or decorative scanline overlays.
- Excessive cards-inside-cards and nested rounded boxes.
- Emojis or decorative icon clutter next to labels.
- Decorative animations, pulsing alerts, or fake radar sweeps.
- Oversized marketing headings or hero banners that push telemetry below the fold.
- Squeezing every metric, slider, and legal disclaimer onto the primary `390 × 844` screen.
- Fake precision or styling modelled/seeded values as verified field measurements.

---

## 10. One-Screen Mobile Wireframe (`390 × 844 px` hardware; `~680–760 px` usable viewport)

Real mobile browsers consume **`~84–160 px`** for address bar chrome, navigation bar, and notch/home-indicator safe areas. The primary screen therefore targets a **compact `~640 px` above-the-fold decision core** rather than filling all `844 px` rigidly, allowing **natural vertical scrolling** for disclosure drawers, secondary controls, and provenance details - never compressing touch targets.

```text
+--------------------------------------+  y=0   (safe-area-inset-top)
|  NIVIS  [SIMULATED DEMO] [ASSESSABLE]|  44px  Band 1: Brand + source + Q1 gate
+--------------------------------------+  y=44
|  [ Live ] [ Map ] [ Tests ] [ Spec ] |  48px  Band 2: 4 concise tabs (48px min)
+--------------------------------------+  y=92  (8px gap)
|  ADVISORY SPEED   | VISIBILITY (MOD.)|
|    45  km/h       |   54.3  m        | 112px  Band 3a: Q3 & Q2 primary numerals
|  Driven: 78       | Stop: 109.8 m    |        (Bahnschrift tabular; 1px v-rule)
|  Posted: 80       | OHI:  2.02x      |
|--------------------------------------|
|! OUTDRIVING VISIBILITY BY 55 m       |  52px  Band 3b: Q1/Action bar (vermilion
|  Slow to 45 km/h  (blind gap active) |        left bar; flips to UNASSESSABLE)
+--------------------------------------+  y=264 (8px gap)
|  0m  [=== D_vis 54m ===][! gap 55m !]|  48px  Band 4: Cartographic scale ruler
|      Stop 109.8m  (modelled D_vis)   |        (visual insufficiency vs. d_stop)
+--------------------------------------+  y=320 (8px gap)
|  PREVIEW  [NIVIS | Raw | Split]      |  36px  Band 5a: Mode switcher
|                                      |
|       (single 16:9 canvas frame:     | 201px  Band 5b: Active ROI frame
|        horizon line & hazard box)    |        (desktop defaults to Split)
+--------------------------------------+  y=565 (10px gap)
|  [  Camera  ] [ Upload ] [  Demo  ]  |  48px  Band 6a: Primary input (48px min)
|  [  Night HUD  ]  [ Audio: OFF    ]  |  48px  Band 6b: Driver actions (48px min)
+--------------------------------------+  y=679  <-- typical mobile fold (~680px)
          ... natural scroll below ...
+--------------------------------------+
|  [ > Controls & Calibration         ]|  48px  Collapsible drawer (closed default)
|  [ > Log Spot -> Sanjaya (consent)  ]|  48px  Explicit consent + send summary
|  Modelled D_vis · Synthetic demo     |  36px  Compact provenance footnote
|  Not a calibrated field measurement  |
+--------------------------------------+        (safe-area-inset-bottom padding)
```

**Vertical Budget Summary:** Primary decision core (`Bands 1–5`) finishes at **`y ≈ 565 px`**, and core input + driver action buttons (`Band 6`) fit inside **`y ≈ 679 px`**, leaving **`~165 px`** for browser chrome, safe-area insets, and shorter phone viewports without clipping or shrinking any `48 px` touch target. Disclosure drawers (`Controls & Calibration` and `Log Spot`) sit immediately below with natural scrolling.

When `UNASSESSABLE` triggers (occluded lens, severe blur, or stale/poor GPS), Band 1 flips to `[UNASSESSABLE]`, Band 3a replaces numerals with `-- km/h` and `-- m`, Band 3b displays the exact reason (`Lens occluded · Obey posted limits`), Band 4 hides the gap bar and prints `Suppressed - UNASSESSABLE`, and the `Log Spot` action disables logging.

---

## 11. Mapping of Existing UI Elements

| Existing Element | Destination | Rationale |
| :--- | :--- | :--- |
| Brand wordmark + Track/PWA badge | **Primary (Band 1)** - concise `NIVIS` | Keeps header at `44 px`; Track 1 details live in Tab 4/docs |
| 4 Navigation tabs | **Primary (Band 2)** - `Live` / `Map` / `Tests` / `Spec` | Fits 1 row at `48 px` touch height on `390 px` |
| `HUD Safe Advisory` (`#kpiVsafe`) | **Primary (Band 3a)** | Answers Q3 (*What speed is advisable?*) |
| `Est. Visibility D_vis` (`#kpiDvis`) | **Primary (Band 3a)** | Answers Q2 (*How far ahead?*) - tagged `MOD.` |
| `Driven Speed` + `Posted Limit` summary | **Primary (Band 3a)** subline | Needed to interpret advisory speed immediately |
| `IRC Braking Distance` (`#kpiDstop`) + `Blind Gap` + `OHI` | **Primary (Band 3a/4)** compact subline + scale ruler | Explains *why* `V_adv` dropped without 3 extra boxes |
| Advisory Banner (`#advisoryBanner`) | **Primary (Band 3b)** | Answers Q1 + gives one imperative action |
| Split-screen canvases (`canvasBaseline`, `canvasNivis`) | **Primary (Band 5)** as single canvas with `NIVIS \| Raw \| Split` toggle on mobile | Saves `~210 px` vertically; desktop shows side-by-side `Split` by default |
| `Camera`, `Upload MP4`, `Demo` buttons | **Primary (Band 6a)** | Core input mode switching (`>= 48 px`) |
| `Night Cockpit HUD`, `Audio: OFF` | **Primary (Band 6b)** | Immediate driver-facing actions (`>= 48 px`) |
| `Test Condition` select (`#scenarioSelect`) | **Disclosure Drawer (`> Calibrate / Params`)** | Secondary pitch/testing switcher |
| `Sensor Tier` (`#tierSelect`) | **Disclosure Drawer** (Tier-2 clearly flagged `ROADMAP`) | Avoids implying physical 850 nm hardware is active |
| `Vehicle Profile` (`#vehicleSelect`) | **Disclosure Drawer** | Set once per trip |
| `Posted Limit` override (`#postedSelect`) | **Disclosure Drawer** | Auto by scenario unless overriding |
| `Driven Speed` slider (`#speedSlider`) | **Disclosure Drawer** | Simulation/desktop fallback; live GPS replaces it on road |
| `Horizon Y-Offset` slider (`#horizonSlider`) | **Disclosure Drawer** | One-time windshield mount calibration |
| `Test Occluded Lens` (`#btnOcclude`) | **Disclosure Drawer** | QA/pitch fail-safe demonstration button |
| `Camera Device` selector (`#cameraSelect`) | **Disclosure Drawer** (shown only when `cams.length > 1`) | Hardware-specific selection |
| `Hazard Assist / Looming TTC` (`#kpiObs`, `#kpiTtc`) | **Canvas overlay badge + Disclosure Drawer** | Keeps detection box readable without cluttering KPI band |
| `On-Device Latency` (`#kpiMs`, `#perfPill`) | **Disclosure Drawer** (and Tab 3 `Tests`) | Engineering telemetry, not driver decision data |
| `Log Glare Spot -> Sanjaya` + `#gpsConsentCheckbox` | **Band 7 trigger → inline confirmation sheet** | Keeps unchecked-by-default consent explicit right before logging without spending permanent above-the-fold lines |
| Odisha Leaflet Map, Offline SVG Map, GeoJSON Download, Fix Table | **Tab 2 (`Map`)** | Audit/infrastructure workflow (note `SEEDED DEMO` on all 6 seeds) |
| Benchmark Chart, 6-row table, Fail-Safe Strip, Honest Limits | **Tab 3 (`Tests`)** | Deterministic verification & limitation notes |
| Tier-2 850 nm Schematic, Physical Notes, INR 1,500 BOM | **Tab 4 (`Spec`)** | Roadmap/hardware specification |
| Pitch-black full-screen `#nightCockpit` | **Modal Overlay (via `Night HUD`)** | Separate OLED red-spectrum driving surface |

---

## 12. Selected Prefilled Demo Scenario (`SIMULATED DEMO`)

**Selected Scenario:** **`led_glare_backlit_cattle`** - *"1. NH-16 Night: 6000K White LED Glare + Unlit Cattle"*

- **Tag shown on screen:** `SIMULATED DEMO` *(never shown as live camera measurement)*
- **Why this scenario fits the live pitch:** It represents the core Indian rural NH-16 night crash mechanism (oncoming 6000K White LED glare + unlit stray cattle + overdriving headlights), immediately demonstrates all three primary questions, and contrasts baseline raw RGB failure against Tier-1 veil subtraction.

### Verified Input Conditions
- Vehicle profile: `car` (Passenger Car / Cab, `t_r = 2.0 s`, `brake_efficiency = 1.00`, `low_beam_reach = 58.0 m`)
- Weather / friction: `dry` (`mu = 0.36`, visibility attenuation `1.00`)
- Lighting regime / lamp: `night_glare` / `white_led` (6000K)
- Driven speed / posted limit: **`78.0 km/h`** / **`80.0 km/h`**
- Sensor tier: `tier1_phone_rgb` (INR 0 baseline PoC)

### Verified Numerical Outputs *(reported separately - never blended)*

| Source | Baseline Raw RGB | Tier-1 NIVIS | Advisory & Stopping Physics |
| :--- | :--- | :--- | :--- |
| **Python Deterministic Stress-Test** (`results/synthetic_stress_test.json`) | First detect: **`41.5 m`** (`11.1%` recall, `0` FP) | First detect: **`82.0 m`** (`+40.5 m` / `+1.87 s`, `100.0%` recall, `0` FP) | Median `OHI`: **`1.97x`**, `V_vis` / exact `V_adv`: **`50.4 km/h`**, HUD floor: **`50 km/h`**, clamped: `false` |
| **Live Browser Engine Check** (`evaluateSpeedPhysics` @ `glare_index = 0.10` observed in `app_ui.js`) | - | Live canvas rendered `~10%` glare (`NIGHT_STACK_FREESPACE`) | `d_stop`: **`109.8 m`**, modelled `D_vis`: **`54.3–54.4 m`**, `OHI`: **`2.02x`**, blind gap: **`55.4–55.5 m`**, exact `V_adv`: **`49.5–49.6 km/h`**, HUD floor: **`45 km/h`**, `risk_level`: **`BLIND_OVERSPEED`** |

### Verified Root Cause of the Python vs. Live JS Rounding Discrepancy
- **Physics & rounding parity is exact:** Both `engine/speed_physics.py` and `static/js/nivis_engine.js` compute identical `d_stop(78, car, dry) = 109.8 m`, `D_vis = 58 * (1 - 0.64 * glare_index)`, and conservative floor `floor(v / 5) * 5`.
- **Input glare differs across renderers:**
  - Python (`engine/scene_simulator.py` + `engine/vision_physics.py`, `320×180`, dense sampling) computes median `glare_index = 0.060` (`0.039–0.061`) → `D_vis = 55.8 m`, `OHI = 1.97x`, exact `V_adv = 50.4 km/h` → `floor(50.4/5)*5 =` **`50 km/h`**.
  - Live JS (`drawSimulatedRuralFrame` + `OnDeviceNivisProcessor`, `480×270`, strided step-3 sampling) computes `glare_index ≈ 0.098–0.100` → `D_vis = 54.3–54.4 m`, `OHI = 2.02x`, exact `V_adv = 49.5–49.6 km/h` → `floor(49.5/5)*5 =` **`45 km/h`**.
- A `~0.04` difference in computed glare crosses the `50.0 km/h` floor boundary. Neither engine was modified in this UI pass; **Tab 1 strictly shows live JS runtime values and Tab 3 strictly shows Python deterministic stress-test outputs**.

### Honest Presentation Notes (What the Audience Should Notice)
1. Even at `78 km/h` *under* the `80 km/h` posted limit, stopping distance (`109.8 m`) is roughly **double** modelled visibility (`~54 m`) - `OHI ≈ 2.0x`. Legal speed ≠ safe night speed.
2. In the Python stress test, NIVIS detects the unlit cattle **`+40.5 m` earlier** (`+1.87 s`) than the raw RGB baseline (`82.0 m` vs `41.5 m`) with `0` false-positive frames.
3. Explicitly note the **`SIMULATED DEMO`** provenance tag and the difference between the Python stress test (`50 km/h` HUD) and the live JS canvas (`45 km/h` HUD at `10%` computed glare). Do not claim either figure is a real-road field measurement.
4. Keep one click ready inside `> Calibrate / Params` to toggle **Occluded Lens** (`UNASSESSABLE`) so judges see fail-safe suppression live.

---

## 13. Why This Design Works

- **Distinctive without gimmickry:** Petrol ink `#101B1B`, deep moss `#1C2A28`, warm chalk `#E7E3D7`, oxidized copper `#C17B55`, and dry citron `#D2C77A` evoke printed cartography and calibrated survey optics - unmistakably different from generic neon-cyan/blue SaaS dashboards.
- **Built for real rural-night legibility:** AAA text contrast (`11.6–13.7:1` main, `12.26:1` critical Night HUD), condensed tabular numerals that hold steady at 15 FPS, and zero distraction from gradients or animations.
- **Truthful under scrutiny:** Modelled `D_vis`, `SIMULATED DEMO`, `SEEDED DEMO`, `UNVERIFIED`, and `UNASSESSABLE` are structural design primitives rather than fine-print disclaimers.
- **Zero extra runtime cost:** Pure system fonts, flat CSS hairlines, and one mobile canvas - fast on budget Android phones in Airplane Mode.
