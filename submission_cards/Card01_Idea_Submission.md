# Card 01: Idea Submission - NIVIS (Night Infrared Visibility & IRC Speed)
**Team StellarieX** (Shivansh Sahni, Dhrrishit V Deka, Vaishnavi Mishra, Namratha A. S.)
**Road Safety Innovation Challenge & Hackathon 2027 (CoERS, IIT Madras | PanIIT Odisha Summit 2027)**
**Live HTTPS PWA:** https://nivis-chi.vercel.app | **Repository:** https://github.com/shivansh189/nivis

---

### 1. Theme
**Safer Speeds on Rural Roads and Highways** *(covering speed management, night visibility, low-cost commercial fleet auditing, and rural road design prioritization).*

---

### 2. Problem Definition
On dark rural Indian highways, drivers routinely travel at **75-90 km/h** even when oncoming **6000K White LED high beams**, zero street lighting, or monsoon rain collapse real visibility to **20-45 meters**, making it physically impossible to stop in time for unlit cattle, parked tractor-trolleys, or pedestrians in dark clothing. Fixed speed cameras cost INR 10-15 Lakh, fail in night glare/rain, and do not exist on untolled rural roads, while bare visible-light smartphone cameras physically hit a photon wall on matte-black clothing in pitch darkness.

---

### 3. Road Users and Place
* **Who Gets Hurt:** Night-time highway and rural vehicle occupants (passenger cars, overnight sleeper buses, heavy trucks, two-wheelers) and unlit vulnerable road users (rural pedestrians in dark clothing, cyclists, stray cattle on warm asphalt, and unlit agricultural tractor-trolleys).
* **Where & When:** **National Highways cutting through rural India** (e.g., **NH-16 Khurda-Balugaon-Rambha, Odisha**) and **untolled 2-lane undivided rural State/District Highways** (e.g., SH-13 Puri-Konark, Cuttack-Athagarh MDR), primarily between **7:00 PM and 5:00 AM** and during monsoon rain/winter mist.

---

### 4. Proposed Solution
**NIVIS** is a **100% Airplane-Mode offline Mobile Progressive Web App (PWA)** running today on any existing **INR 6,000 budget Android phone** clipped to an INR 150 windshield mount (**Tier-1 Working PoC Today**), paired with a **Validated Optical Extension / Hardware Roadmap (+INR 1,500 External-Emitter 850 nm NIR Pod)**:
1. **Clamped Visibility-Bounded Safe Speed (`V_advisory = min(V_vis, V_curve, V_posted)`):** Computes live IRC:73/SP:84 dry/wet braking distance (`d_stop`) vs. camera-measured visibility (`D_vis`), never recommending above posted statutory village/highway limits, floored conservatively to the nearest 5 km/h on a pitch-black/red Night Cockpit HUD with precached offline WAV audio cues.
2. **Fail-Safe Self-Aware Night Vision & Tier-2 850 nm Roadmap:** Runs 1D local-beam normalization, veiling-glare subtraction, 3-frame temporal stacking, wiper rejection, asymmetric human glare recovery (`tau = 2.5 s`), and an `UNASSESSABLE` fail-safe gate (lens occlusion, severe blur, or stale/inaccurate GPS). The Tier-2 external IP65 bumper/grille 850 nm NIR emitter (35-55 m realistic reach, IEC 62471 Class 1 capped) blocks >95% of 6000K White LED glare and illuminates dyed black cotton clothing.
3. **Crowdsourced NHAI / PWD / CoERS *Sanjaya* Night-Audit Layer:** Logs 2 KB offline GPS pings of severe glare and `OHI > 1.15` zones and syncs over Wi-Fi/4G to export a **Sanjaya-compatible GeoJSON** (with an inline offline SVG corridor fallback map).

---

### 5. Novelty
Unlike static daytime speed signboards, daytime ANPR speed cameras, or INR 2.5L OEM ADAS trained on Western lanes, **NIVIS introduces three interconnected innovations**:
1. **Physics-Coupled Clamped Safe Speed (`OHI`) + Explicit `UNASSESSABLE` Fail-Safe:** Replaces fixed daytime speed rules with live visibility-and-friction braking physics clamped to statutory village limits (`V_advisory = min(V_vis, V_curve, V_posted)`), explicitly suppressing speed advice when camera optics or GPS degrade instead of failing silently.
2. **External-Emitter `850 nm` Spectral-Split Optical Roadmap (INR 1,500):** Exploits the spectral separation between modern **6000K White LEDs (<3% emission at 850 nm)** and **dyed black cotton clothing (45-80% reflectance at 850 nm)** using an exterior IP65 bumper/grille emitter to eliminate windshield backscatter.
3. **Dual-Use Driver Shield + Free National Night-Audit Infrastructure:** Converts overnight State Transport buses (OSRTC), cabs, and highway patrols into zero-cost rural night-visibility auditors feeding directly into **CoERS IIT Madras's *Sanjaya* GIS workflow**.

---

### 6. Road Safety Impact
* **Target Outcome:** Reduce **"overdriving your headlights" (`OHI > 1.0`)** night crashes with unlit cattle, stalled tractor-trolleys, and pedestrians on untolled rural roads and NHs, while guiding targeted INR 38K-2.1L anti-glare and lighting upgrades.
* **How We Measure It:**
  1. **In-Vehicle Fleet KPI:** Percentage reduction in night kilometers driven with `OHI > 1.15` (sustained blind-overspeeding) logged automatically on pilot buses/fleets.
  2. **Deterministic & Real-Video Verification:** Controlled Synthetic Physics Stress-Test (`scripts/benchmark_failures.py`) verifies **100% wiper-sweep masking (3/3)**, **0 FP in heavy rain vs. 10 FP raw baseline**, **village limit clamping (`40.0 km/h` HUD `40` despite `V_vis = 90.6 km/h`)**, **100% pass across all `UNASSESSABLE` fail-safe checks**, and real night `.mp4` verification via `scripts/evaluate_real_video.py`.
  3. **Corridor KPI:** Post-fix drop in `peak_ohi` and night crash severity on NH-16 & rural Odisha corridors audited via the exported *Sanjaya* GeoJSON.

---

### 7. Evidence
* **National Data (MoRTH *Road Accidents in India 2024*):** Rural areas account for **70.8% of road deaths**; over-speeding is linked to **~70% of crashes**; National Highways carry **36.6% of deaths** on ~31% of accidents; national crash severity rose from 21.6 (2005) to **36.3 deaths/100 accidents (2024)**.
* **Odisha State Data (MoRTH 2025 & NH-16 Audits):** Odisha recorded **6,483 fatalities** in 2025 with **50.7 deaths/100 accidents** severity (4,266 deaths in rural pockets), with NH-16 audits in Khurda and Ganjam citing poor lighting, unauthorized median openings, parked unlit trucks, and stray cattle.
* **Braking & Optical Physics Evidence:** Per **IRC:73 / IRC:SP:84**, a heavy bus at 75 km/h on dry rural asphalt requires ~96 m to stop (and >135 m in heavy rain, `mu = 0.22`), whereas severe oncoming glare cuts real visible range to 24-38 m (`OHI = 2.0-4.2x`). Controlled synthetic tests also transparently confirm Tier-1's 28.0 m visible photon wall on black cotton, carbon-black low NIR reflectance, and Halogen IR residual glare.

---

### 8. Feasibility
* **Who Deploys It:**
  * **Phase-1 Pilot (90 Days, Odisha NH-16 & Rural SHs):** **OSRTC** overnight buses, highway freight/sleeper fleets, and **Odisha Police / NHAI Route Patrol Vehicles** running the INR 0 Tier-1 Offline PWA, exporting free night-glare GeoJSON to **State Transport / CoERS *Sanjaya***.
  * **Phase-2 Optical Upgrade:** 20 pilot vehicles equipped with the INR 1,500 external IP65 Tier-2 850 nm NIR pod (browser UVC on Android 14+ Camera2-UVC devices; lightweight native `libuvc` bridge on older Android Go phones).
* **Rough Cost & Post-Pilot Sustainability:** **INR 0 hardware** for Tier-1 (+INR 150 windshield clip; 0 KB mobile data while driving); **INR 1,500/vehicle** for Tier-2 optical roadmap (~INR 36,500 total for a 50-vehicle Odisha pilot). Post-pilot hosting is minimal (2 KB/event) and self-sustained via fleet crash-claim savings and state Road Safety Funds.
