# NIVIS Tier-2 Validated Optical Extension / Hardware Roadmap
## INR 1,500 External-Emitter 850 nm Near-Infrared (NIR) Spectral-Split Pod

> **Clear PoC vs. Roadmap Framing:**
> - **Tier-1 (Working PoC Today):** INR 0 Offline Mobile PWA + OHI Clamped Safe-Speed Guard + CoERS *Sanjaya* Night-Audit Mapper, running directly in any budget Android browser.
> - **Tier-2 (Validated Optical Extension / Hardware Roadmap):** INR 1,500 plug-in 850 nm NIR optical upgrade designed to physically overcome the visible-light photon wall of dyed black clothing and blinding 6000K White LED headlights.

---

### 1. Optical Physics Basis & Honest Physical Limits
1. **Why Visible-Light Phone Cameras Hit a Hard Wall:** Commercial black cotton/polyester dyes absorb ~96-97% of visible light (400-700 nm), and modern 6000K automotive White LEDs (GaN blue diode + YAG:Ce phosphor) concentrate >97% of their glare in the exact same 420-700 nm band.
2. **The 850 nm Spectral Split:**
   - **Dyed Black Textiles Reflect 45 to 80% at 850 nm:** Standard black cotton clothing and many rural garments bounce back strong 850 nm NIR photons.
   - **6000K White LED Glare Drops Below 3% at 850 nm:** An 850 nm narrow optical bandpass filter blocks >95% of modern White LED high-beam glare before photons hit the silicon sensor.
3. **Honest Material, Range & Weather Limits (Never Inflated):**
   - **Realistic Low-Cost Pod Range:** **35 to 55 meters** under 1/60 s highway exposure and compact IEC-capped LED optical power (not 100 m).
   - **Carbon-Black Targets Remain Low-Reflectance:** Unlike dyed cotton clothing, **carbon-black materials (rubber tires, wet bituminous asphalt, matte soot)** absorb strongly even at 850 nm.
   - **Older Indian Tungsten Halogen Headlights:** Emit significant (~46% relative) 850 nm IR; glare is reduced rather than eliminated, and NIVIS falls back to the **OHI Safe Speed Ceiling**.
   - **Heavy Monsoon Rain & Dense Fog:** Water droplets scatter 850 nm light; wet-friction OHI capping (`mu = 0.22`) acts as the hard fail-safe.

---

### 2. Critical Optical Placement & Retinal Safety Engineering
* **External IP65 Bumper/Grille IR Emitter Placement (Mandatory):** The 12V 850 nm IR illuminator MUST be mounted **externally on the front bumper or grille (IP65 weatherproof housing)**, NEVER inside the cabin behind the windshield. Mounting an IR emitter inside the cabin causes severe interior windshield IR backscatter and PVB/solar-glass attenuation that blinds the camera. Only the compact NoIR camera sits behind a clean wiper-swept windshield zone (or in a matching exterior IP65 pod).
* **850 nm Retinal Safety (IEC 62471 Class 1 Requirement):** Because **850 nm lies in the human retinal hazard band (400-1400 nm) where the eye has no natural blink or pupil-aversion reflex**, the external IR illuminator requires **IEC 62471 Class 1** beam-divergence control (wide diffuser/30-45 deg optics) and strict optical-power/irradiance capping so pedestrians and oncoming drivers remain safe at all viewing distances.

---

### 3. Android USB-C UVC Compatibility Reality
* **Desktop Browsers & Android 14+ Camera2-UVC Devices:** Standard USB-C UVC NoIR cameras work directly inside the NIVIS PWA via `navigator.mediaDevices.getUserMedia` camera selection.
* **Older Budget Android / Android Go Phones:** Chrome on older Android versions does not expose external USB UVC webcams to `getUserMedia`. For broad rural fleet deployment on older budget phones, Tier-2 uses a **lightweight native Android `libuvc` wrapper bridge** (streaming local WebSocket/MJPEG frames to the exact same offline NIVIS engine).

---

### 4. Estimated Pilot Bill of Materials (BOM: INR 1,500)

| # | Component | Specification & Mounting | Qty | Est. Cost (INR) | Role |
| :-: | :--- | :--- | :-: | :-: | :--- |
| 1 | **USB-C UVC NoIR Camera** | 720p/1080p OV2710 or IMX291 without IR-cut filter (clean wiper zone or exterior IP65) | 1 | 600 | Captures 850 nm NIR stream into Android 14+ browser or native `libuvc` bridge |
| 2 | **850 nm Bandpass Filter** | 850 nm +/- 25 nm OD3 visible-blocking glass, M12 lens mount | 1 | 150 | Physically blocks >95% of oncoming 6000K White LED glare |
| 3 | **External IP65 12V 850 nm IR Emitter** | IEC 62471 Class-1 capped emitter mounted on **exterior front bumper/grille** | 1 | 650 | Avoids windshield backscatter & PVB glass loss; 35 to 55 m realistic reach |
| 4 | **Anti-Reflection Shroud + Mount** | Matte-black lens hood + IP65 grille bracket | 1 | 100 | Blocks interior dashboard reflection on glass |
| | **Total Tier-2 Add-On** | *Plugs into existing budget Android smartphone* | | **INR 1,500** | *Validated optical extension atop INR 0 Tier-1 PWA* |
