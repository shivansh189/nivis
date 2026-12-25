# Card 03: 2-Minute Demo Video Recording Script (Zero Slides: Live Product Only)

> **Official Guideline Check (Page 3):**
> - **Maximum length:** 2 minutes (aim for **1:50-1:55**)
> - **Rule:** *"Show the product working, **not slides**."*
> - **Exact Pacing:** First 20s (Problem) -> Next 70s (Working Software Live From Repo) -> Last 30s (Safety Impact & Next Steps)
> - **Before Recording:** Run `python app.py`, open `http://localhost:8000` in Chrome (1280x720 or 1920x1080), enable **Offline Audio Cues: ON** if you want the precached WAV chimes captured live.

---

### [0:00 - 0:20] THE PROBLEM ON A REAL INDIAN RURAL HIGHWAY *(20 Seconds)*
* **What's on Screen:** Open `http://localhost:8000` on **Tab 1** with Condition **1 (NH-16 Night: 6000K White LED Glare + Unlit Cattle)** running at **78 km/h**, cursor hovering over the **LEFT (Standard Raw RGB Baseline)** panel showing `BLIND IN GLARE`.
* **Spoken Voiceover (~48 words):**
  > *"70.8% of India's road deaths happen on rural roads, and Odisha crash severity reached 50.7 deaths per 100 accidents. At night, blinding White LED high beams cut real visibility below 40 meters while vehicles keep driving 80 km/h, outdriving their headlights toward unlit cattle, pedestrians, and stalled tractors."*

---

### [0:20 - 1:30] THE WORKING PRODUCT LIVE FROM OUR REPO *(70 Seconds)*

* **[0:20 - 0:42] Live 480x270 Split-Screen, OHI Safe Speed & Village Clamping:**
  * **Action on Screen:** Point to the **RIGHT (`VIRAM Tier-1`)** 480x270 panel locking onto the unlit hazard after glare-veil subtraction + 1D local-beam normalization, and point to **OHI (`1.97x`)** and **HUD Safe Advisory (`50 km/h`)**. Quickly switch to **Condition 6 (Daytime Rural Village Entry, 40 km/h Posted Limit)** to show `OHI = 0.74x` (visibility unobstructed) while VIRAM strictly **clamps advisory speed to `40 km/h`** (never recommending above posted limits!).
  * **Voiceover:**
    > *"VIRAM runs 100% offline in Airplane Mode on any budget Android phone at 480 by 270 resolution. On the left, a raw detector goes blind in glare. On the right, VIRAM subtracts veiling glare and computes live IRC braking physics: OHI, stopping distance over real visibility, recommending 50 km/h. And in a 40 km/h rural village, even with clear visibility, VIRAM strictly clamps advice to the posted 40 km/h limit."*

* **[0:42 - 1:02] Honest Photon Limit, Fail-Safe `UNASSESSABLE`, Rain Wipers & Horizon Alignment:**
  * **Action on Screen:** Switch to **Condition 2 (Pitch-Black Black-Clothes Pedestrian)** under Tier-1 (show the honest 28 m visible photon wall) -> toggle **Tier-2 850 nm Optical Roadmap** to show the spectral split. Switch to **Condition 4 (Heavy Monsoon Rain + Wipers)** to show `WIPER SWEEP MASKED` and wet-friction HUD advice dropping to **25 km/h**. Click **Test Occluded Lens** for 3 seconds to prove **`FAIL-SAFE: UNASSESSABLE`** suppresses false speed estimates, then drag the **Horizon Y-Offset** slider briefly.
  * **Voiceover:**
    > *"We never fake physics. On a pitch-black road, matte-black cotton absorbs 96% of visible light, so Tier-1 caps safe speed while our INR 1,500 external-emitter 850-nanometer NIR roadmap solves black clothes and White LED glare physically. In heavy rain, wipers are masked and wet friction drops safe speed to 25. If the lens is blocked or blurred, VIRAM enters UNASSESSABLE fail-safe instead of guessing."*

* **[1:02 - 1:15] Night Cockpit HUD & Airplane-Mode Offline Map:**
  * **Action on Screen:** Click **Night Cockpit HUD** (show the pitch-black/red scotopic-safe screen for 4 seconds) -> exit HUD -> click **Log Glare Spot -> Sanjaya** -> switch to **Tab 2 (Odisha Sanjaya Audit Map)**.
  * **Voiceover:**
    > *"Night Cockpit mode uses a pitch-black red HUD and precached offline WAV audio cues so the phone never blinds the driver and needs zero internet."*

* **[1:15 - 1:30] Crowdsourced CoERS *Sanjaya* GeoJSON + Offline SVG Fallback:**
  * **Action on Screen:** On Tab 2, click a red NH-16 Khurda/Balugaon marker showing `Peak OHI 2.48x`, click **Toggle Offline SVG Map** for 3 seconds to prove Airplane-Mode resilience, and hover over **Download CoERS Sanjaya GeoJSON**.
  * **Voiceover:**
    > *"Two-kilobyte offline phone logs from overnight OSRTC buses and patrol cars map dark glare blackspots across NH-16 and untolled rural roads, exporting directly to CoERS Sanjaya GeoJSON, even with an offline SVG fallback."*

---

### [1:30 - 1:55] HONEST VERIFICATION, LIMITS & PILOT ROADMAP *(25 Seconds)*
* **Action on Screen:** Click **Tab 3 (Synthetic Stress-Test & Limits)** showing the charts and `Fail-Safe Checks` strip, then briefly open **Tab 4 (Tier-2 850 nm Optical Roadmap)** showing the exterior IP65 bumper emitter schematic.
* **Voiceover (~55 words):**
  > *"Every synthetic edge-case number reproduces via `scripts/benchmark_failures.py`, and real Indian night dashcam clips run through `scripts/evaluate_real_video.py` with honest failure reporting for dashboard glare, H.264 noise, Halogen IR, and rain. Next, we will field-test Tier-1 offline PWAs on OSRTC buses along NH-16 and assemble IEC Class-1 exterior 850-nanometer pods for Phase-2 validation."*

---

### Recording Checklist Before Uploading to Google Drive
- [ ] Total duration is **under 2:00** (check exact video length).
- [ ] Zero PowerPoint slides shown: 100% live screen recording of `VIRAM`.
- [ ] Upload MP4 to Google Drive -> Share as **"Anyone with the link -> Viewer"**.
- [ ] Paste the Drive link into **`README.md` Section 7** BEFORE creating `VIRAM_PoC.zip`.
- [ ] Test every link in an **Incognito browser window**.
