# Attribution and Third-Party Credits

VIRAM builds on open standards, public road-safety reports, research datasets, and open-source software. Every external dataset, standard, and library used by this repository is credited below.

## 1. Real-World Road Footage Evaluation Dataset

* **IDD-AW (India Driving Dataset - Adverse Weather)**
  * **Citation:** Shaik et al., *"IDD-AW: A Benchmark for Safe Semantic Segmentation in Adverse Weather"*, WACV 2024.
  * **Project Page:** <https://iddaw.github.io/>
  * **License:** `idd-aw-research-license` (please review the original IDD-AW terms before any redistribution or commercial use).
  * **Mirror Used for Evaluation:** `https://huggingface.co/datasets/Furqan7007/IDDAW_OFFICIAL` (`val` split, 157 frames across drives `val/91`, `val/105`, `val/106`, `val/22`, `val/149`, `val/80`, `val/41`, `val/26`).
  * **Repository Redistribution Note:** Full raw dataset PNG frames are **not** stored in this repository. Only aggregate benchmark metrics ([results/real_indian_benchmark.json](results/real_indian_benchmark.json)) and four small (<300 KB) annotated proof PNGs ([results/real_proof_frames/](results/real_proof_frames/)) are included for verification.

## 2. Government Data and Engineering Standards

* **MoRTH *Road Accidents in India 2024* and *2025* Reports (Government of India):** Rural fatality share (70.8%), over-speeding crash share (~70%), National Highway fatality share (36.6%), national severity (36.3), and Odisha severity (50.7 deaths/100 accidents; 6,483 deaths in 2025).
* **Indian Roads Congress (`IRC:73` and `IRC:SP:84`):** Dry/wet rural bituminous asphalt friction values (`mu_dry=0.36`, `mu_wet=0.22`), perception-reaction times, horizontal curve speed limits, and stopping sight distance formulas.
* **Optical and Retinal Safety Standards:** Holladay-Stiles veiling luminance model; GaN+YAG:Ce 6000K White LED spectral cutoff (<3% at 850 nm); dyed cotton 850 nm NIR reflectance literature; **IEC 62471 Class 1** retinal safety standard for 850 nm emitters.

## 3. Mapping and Geospatial Credits

* **Odisha Corridor Reference Coordinates:** NH-16 (Khurda, Balugaon, Rambha, Manguli), SH-13 (Puri-Konark), and Cuttack-Athagarh MDR reference coordinates. Illustrative seeded visibility/OHI metrics in `engine/sanjaya_audit.py` and `sample_data/viram_odisha_sanjaya.geojson` are explicitly labeled `SEEDED_ILLUSTRATIVE_DEMO (not field-measured)`.
* **Leaflet.js** (BSD-2-Clause) and **OpenStreetMap / CARTO Dark** map tiles (used only when online; an inline offline SVG map fallback is built in).

## 4. Open-Source Libraries

* **NumPy** (BSD-3-Clause)
* **SciPy** (BSD-3-Clause)
* **Pillow** (MIT-CMU / HPND)
* **Matplotlib** (PSF-based)
* **Python Standard Library** (`http.server`, `concurrent.futures`, `threading`, `unittest`, `wave`)

## 5. Audio Cues

* All four offline WAV alert cues in `static/audio/` (`caution.wav`, `slow_50.wav`, `slow_30.wav`, `glare_unassessable.wav`) are procedurally synthesized in-repo by [scripts/generate_audio_cues.py](scripts/generate_audio_cues.py) with no external audio samples.

## 6. Project Naming Note

* VIRAM was previously named **NIVIS** (*Night Infrared Visibility & IRC Speed*). Pre-existing generated benchmark artifacts from earlier runs (`results/benchmark_report.json`, `results/synthetic_stress_test.json`, `results/real_indian_benchmark.json`, `results/benchmark_charts.png`, and `results/real_proof_frames/*.png`) are preserved unmodified for reproducibility and integrity.
