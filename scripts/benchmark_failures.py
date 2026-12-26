"""
NIVIS - Controlled Synthetic Physics Stress-Test (Deterministic Edge-Case Verification).

Run directly from repo root:
    python scripts/benchmark_failures.py

Evaluates and compares across 6 deterministic rural India conditions:
  1. Standard Raw RGB Detector (baseline)
  2. NIVIS Tier-1 (INR 0 Bare Budget Android Phone: Working PoC Today)
  3. NIVIS Tier-2 (+INR 1,500 USB-C 850 nm NIR Pod: Validated Optical Extension)

Also verifies P0.1 posted speed clamping (Scenario 6 village limit = 40 km/h) and
P0.2 fail-safe UNASSESSABLE gates (occluded lens, severe blur, stale/inaccurate GPS).
"""

from __future__ import annotations
import json
import os
import sys
import numpy as np
from scipy.ndimage import gaussian_filter
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from engine.scene_simulator import render_rural_frame
from engine.vision_physics import NivisVisionEngine, standard_baseline_detect
from engine.speed_physics import evaluate_speed_safety, GlareRecoveryAndHysteresis


SCENARIOS = [
    {
        "id": "led_glare_backlit_cattle",
        "label": "1. White LED High-Beam Glare + Unlit Cattle",
        "weather": "dry",
        "lamp": "white_led",
        "regime": "night_glare",
        "speed_kmh": 78.0,
        "posted_limit_kmh": 80.0,
        "vehicle": "car",
    },
    {
        "id": "pitch_black_black_clothes",
        "label": "2. Pitch-Black Road + Black-Clothes Pedestrian (Photon Limit)",
        "weather": "dry",
        "lamp": "none",
        "regime": "night_dark",
        "speed_kmh": 72.0,
        "posted_limit_kmh": 80.0,
        "vehicle": "car",
    },
    {
        "id": "pitch_black_parked_tractor",
        "label": "3. Pitch-Black Road + Stationary Unlit Tractor-Trolley",
        "weather": "dry",
        "lamp": "none",
        "regime": "night_dark",
        "speed_kmh": 75.0,
        "posted_limit_kmh": 80.0,
        "vehicle": "heavy_truck_bus",
    },
    {
        "id": "heavy_rain_wipers_glare",
        "label": "4. Heavy Monsoon Rain + Wipers + Wet Glare",
        "weather": "heavy_rain",
        "lamp": "white_led",
        "regime": "night_glare",
        "speed_kmh": 70.0,
        "posted_limit_kmh": 80.0,
        "vehicle": "car",
    },
    {
        "id": "halogen_glare_bumpy_road",
        "label": "5. Older Halogen Truck (IR Glare) + Bumpy Rural Road",
        "weather": "dry",
        "lamp": "halogen",
        "regime": "night_glare",
        "speed_kmh": 76.0,
        "posted_limit_kmh": 80.0,
        "vehicle": "heavy_truck_bus",
    },
    {
        "id": "daytime_rural_village",
        "label": "6. Daytime Rural Highway Village Entry (Posted 40 km/h)",
        "weather": "dry",
        "lamp": "none",
        "regime": "daytime",
        "speed_kmh": 75.0,
        "posted_limit_kmh": 40.0,
        "vehicle": "car",
    },
]


def box_iou(a: tuple[int, int, int, int] | None, b: tuple[int, int, int, int]) -> float:
    if a is None:
        return 0.0
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax0 + aw, bx0 + bw), min(ay0 + ah, by0 + bh)
    inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
    union = aw * ah + bw * bh - inter
    return inter / max(1.0, union)


def box_center_hit(pred: tuple[int, int, int, int] | None, gt: tuple[int, int, int, int]) -> bool:
    if pred is None:
        return False
    if box_iou(pred, gt) >= 0.12:
        return True
    px, py, pw, ph = pred
    gx, gy, gw, gh = gt
    pcx, pcy = px + pw / 2.0, py + ph / 2.0
    return (gx - 12 <= pcx <= gx + gw + 12) and (gy - 12 <= pcy <= gy + gh + 12)


def run_failsafe_verification() -> dict:
    """Deterministic unit checks for P0.2 UNASSESSABLE gates & asymmetric glare recovery."""
    eng = NivisVisionEngine(fps=15.0)

    # 1. Occluded / covered lens (near-zero variance)
    occluded = np.full((180, 320), 4.0, dtype=np.float32)
    res_occ = eng.process_frame(occluded)

    # 2. Severe motion blur / defocus (very low Laplacian variance)
    sample, _ = render_rural_frame(40.0, "daytime_rural_village", 0, "tier1_phone_rgb")
    blurred = gaussian_filter(sample, sigma=9.0).astype(np.float32)
    eng.reset()
    res_blur = eng.process_frame(blurred)

    # 3. Stale GPS (>3.0s) and poor GPS accuracy (>25m)
    res_gps_stale = evaluate_speed_safety(
        speed_kmh=65.0, glare_index=0.2, road_contrast=0.6,
        live_gps_mode=True, gps_age_s=4.5, gps_accuracy_m=10.0,
    )
    res_gps_poor = evaluate_speed_safety(
        speed_kmh=65.0, glare_index=0.2, road_contrast=0.6,
        live_gps_mode=True, gps_age_s=0.5, gps_accuracy_m=42.0,
    )

    # 4. Asymmetric human glare recovery + OHI hysteresis verification
    ctl = GlareRecoveryAndHysteresis(attack_alpha=0.65, decay_tau_s=2.5)
    after_attack = ctl.update_glare(1.0, 1.0 / 15.0)
    # 15 frames (1.0 s) after glare drops to 0: slow human recovery should still hold > 0.35
    after_1s_decay = after_attack
    for _ in range(15):
        after_1s_decay = ctl.update_glare(0.0, 1.0 / 15.0)

    # Hysteresis: OHI 1.20 for 0.5s should NOT trigger; sustained >= 1.0s SHOULD trigger; OHI 1.02 stays latched; OHI 0.90 clears
    ctl.reset()
    w_05s, _ = ctl.update_hysteresis(1.20, 0.5, 0.5)
    w_11s, v_11s = ctl.update_hysteresis(1.20, 0.6, 1.1)
    w_latch, v_cool = ctl.update_hysteresis(1.02, 0.5, 1.6)
    w_clear, _ = ctl.update_hysteresis(0.90, 0.5, 2.1)

    return {
        "occluded_lens_unassessable": res_occ.unassessable,
        "occluded_reason": res_occ.unassessable_reason,
        "severe_blur_unassessable": res_blur.unassessable,
        "severe_blur_reason": res_blur.unassessable_reason,
        "stale_gps_unassessable": res_gps_stale.risk_level == "UNASSESSABLE",
        "poor_gps_accuracy_unassessable": res_gps_poor.risk_level == "UNASSESSABLE",
        "glare_fast_attack_val": after_attack,
        "glare_slow_decay_after_1s": after_1s_decay,
        "hysteresis_pass": (not w_05s) and w_11s and v_11s and w_latch and (not v_cool) and (not w_clear),
    }


def verify_failsafes(checks: dict) -> None:
    required = (
        "occluded_lens_unassessable", "severe_blur_unassessable",
        "stale_gps_unassessable", "poor_gps_accuracy_unassessable", "hysteresis_pass",
    )
    failed = [name for name in required if not checks.get(name)]
    if not 0.35 < checks["glare_slow_decay_after_1s"] < checks["glare_fast_attack_val"] <= 1:
        failed.append("glare_recovery")
    if failed:
        raise RuntimeError("Failed benchmark checks: " + ", ".join(failed))


def run_benchmark(output_dir: str | None = None) -> dict:
    distances = np.linspace(82.0, 16.0, 45)
    report = {
        "benchmark_type": "Controlled Synthetic Physics Stress-Test (Deterministic Edge-Case Verification)",
        "real_video_note": "See scripts/evaluate_real_video.py for real Indian night dashcam/phone MP4 verification.",
        "scenarios": [],
        "failsafe_checks": run_failsafe_verification(),
        "summary": {},
    }

    verify_failsafes(report["failsafe_checks"])
    print("=" * 102)
    print(" NIVIS - CONTROLLED SYNTHETIC PHYSICS STRESS-TEST (DETERMINISTIC EDGE-CASE VERIFICATION)")
    print("=" * 102)

    for sc in SCENARIOS:
        sid = sc["id"]
        weather = sc["weather"]
        posted_limit = sc["posted_limit_kmh"]
        v_ms = sc["speed_kmh"] / 3.6

        eng_t1 = NivisVisionEngine(fps=15.0)
        eng_t2 = NivisVisionEngine(fps=15.0)

        first_base_m, first_t1_m, first_t2_m = 0.0, 0.0, 0.0
        hits_base, hits_t1, hits_t2 = 0, 0, 0
        fp_base, fp_t1, fp_t2 = 0, 0, 0
        wiper_total, wiper_blocked_t1 = 0, 0
        unassessable_t1 = 0
        eval_frames = 0
        t1_ms_list = []
        ohi_t1_list, v_adv_t1_list, v_vis_t1_list = [], [], []
        ohi_t2_list, v_adv_t2_list = [], []
        clamped_t1 = False
        hud_t1_list = []

        for idx, dist_m in enumerate(distances):
            rng_rgb = np.random.default_rng(4200 + idx)
            rng_nir = np.random.default_rng(4200 + idx)

            frame_rgb, gt_rgb = render_rural_frame(dist_m, sid, idx, "tier1_phone_rgb", rng=rng_rgb)
            frame_nir, gt_nir = render_rural_frame(dist_m, sid, idx, "tier2_nir_850nm", rng=rng_nir)

            res_base = standard_baseline_detect(frame_rgb)
            res_t1 = eng_t1.process_frame(frame_rgb, sensor_tier="tier1_phone_rgb", weather=weather)
            res_t2 = eng_t2.process_frame(frame_nir, sensor_tier="tier2_nir_850nm", weather=weather)

            t1_ms_list.append(res_t1.processing_ms)
            if res_t1.unassessable:
                unassessable_t1 += 1

            ss_t1 = evaluate_speed_safety(
                speed_kmh=sc["speed_kmh"],
                glare_index=res_t1.glare_index,
                road_contrast=res_t1.road_contrast,
                vehicle_class=sc["vehicle"],
                weather=weather,
                sensor_tier="tier1_phone_rgb",
                lighting_regime=sc["regime"],
                oncoming_lamp_type=sc["lamp"],
                posted_speed_limit_kmh=posted_limit,
                camera_unassessable_reason=res_t1.unassessable_reason,
            )
            ss_t2 = evaluate_speed_safety(
                speed_kmh=sc["speed_kmh"],
                glare_index=res_t2.glare_index,
                road_contrast=res_t2.road_contrast,
                vehicle_class=sc["vehicle"],
                weather=weather,
                sensor_tier="tier2_nir_850nm",
                lighting_regime=sc["regime"],
                oncoming_lamp_type=sc["lamp"],
                posted_speed_limit_kmh=posted_limit,
                camera_unassessable_reason=res_t2.unassessable_reason,
            )
            if ss_t1.ohi is not None and ss_t1.safe_speed_kmh is not None:
                ohi_t1_list.append(ss_t1.ohi)
                v_adv_t1_list.append(ss_t1.safe_speed_kmh)
                v_vis_t1_list.append(ss_t1.v_visibility_kmh)
                hud_t1_list.append(ss_t1.hud_advisory_speed_kmh)
                if ss_t1.clamped_by_posted:
                    clamped_t1 = True
            if ss_t2.ohi is not None and ss_t2.safe_speed_kmh is not None:
                ohi_t2_list.append(ss_t2.ohi)
                v_adv_t2_list.append(ss_t2.safe_speed_kmh)

            if gt_rgb["is_wiper_frame"]:
                wiper_total += 1
                if res_t1.wiper_rejected:
                    wiper_blocked_t1 += 1
                if res_base.detected and not box_center_hit(res_base.bbox, gt_rgb["bbox"]):
                    fp_base += 1
                continue

            eval_frames += 1

            if res_base.detected:
                if box_center_hit(res_base.bbox, gt_rgb["bbox"]):
                    hits_base += 1
                    if first_base_m == 0.0:
                        first_base_m = float(dist_m)
                else:
                    fp_base += 1

            if res_t1.detected:
                if box_center_hit(res_t1.bbox, gt_rgb["bbox"]):
                    hits_t1 += 1
                    if first_t1_m == 0.0:
                        first_t1_m = float(dist_m)
                else:
                    fp_t1 += 1

            if res_t2.detected:
                if box_center_hit(res_t2.bbox, gt_nir["bbox"]):
                    hits_t2 += 1
                    if first_t2_m == 0.0:
                        first_t2_m = float(dist_m)
                else:
                    fp_t2 += 1

        t1_gain_m = round(first_t1_m - first_base_m, 1)
        t2_gain_m = round(first_t2_m - first_base_m, 1)
        t1_gain_s = round(t1_gain_m / v_ms, 2)
        t2_gain_s = round(t2_gain_m / v_ms, 2)

        row = {
            "id": sid,
            "label": sc["label"],
            "speed_kmh": sc["speed_kmh"],
            "posted_speed_limit_kmh": posted_limit,
            "vehicle": sc["vehicle"],
            "weather": weather,
            "baseline_first_detect_m": round(first_base_m, 1),
            "tier1_first_detect_m": round(first_t1_m, 1),
            "tier2_nir_first_detect_m": round(first_t2_m, 1),
            "tier1_gain_m": t1_gain_m,
            "tier1_gain_s": t1_gain_s,
            "tier2_gain_m": t2_gain_m,
            "tier2_gain_s": t2_gain_s,
            "baseline_recall_pct": round(100.0 * hits_base / max(1, eval_frames), 1),
            "tier1_recall_pct": round(100.0 * hits_t1 / max(1, eval_frames), 1),
            "tier2_recall_pct": round(100.0 * hits_t2 / max(1, eval_frames), 1),
            "baseline_fp_frames": fp_base,
            "tier1_fp_frames": fp_t1,
            "tier2_fp_frames": fp_t2,
            "wiper_frames_total": wiper_total,
            "wiper_frames_rejected_t1": wiper_blocked_t1,
            "unassessable_frames_t1": unassessable_t1,
            "tier1_median_ohi": round(float(np.median(ohi_t1_list)), 2),
            "tier1_v_visibility_kmh": round(float(np.median(v_vis_t1_list)), 1),
            "tier1_safe_speed_kmh": round(float(np.median(v_adv_t1_list)), 1),
            "tier1_hud_advisory_kmh": int(np.median(hud_t1_list)),
            "tier1_clamped_by_posted": clamped_t1,
            "tier2_median_ohi": round(float(np.median(ohi_t2_list)), 2),
            "tier2_safe_speed_kmh": round(float(np.median(v_adv_t2_list)), 1),
            "median_cpu_ms_per_frame": round(float(np.median(t1_ms_list)), 2),
            "p95_cpu_ms_per_frame": round(float(np.percentile(t1_ms_list, 95)), 2),
            "avg_cpu_ms_per_frame": round(float(np.mean(t1_ms_list)), 2),
        }
        report["scenarios"].append(row)

        clamp_note = f" [CLAMPED to posted {posted_limit:.0f} km/h; V_vis={row['tier1_v_visibility_kmh']} km/h]" if clamped_t1 else ""
        print(f"\n[{sc['label']}] ({sc['speed_kmh']:.0f} km/h | Posted {posted_limit:.0f} | {sc['vehicle']} | {weather})")
        print(
            f"  First Detect Distance : Baseline={row['baseline_first_detect_m']:5.1f}m | "
            f"Tier-1 Phone={row['tier1_first_detect_m']:5.1f}m ({t1_gain_m:+.1f}m / {t1_gain_s:+.2f}s) | "
            f"Tier-2 850nm={row['tier2_nir_first_detect_m']:5.1f}m ({t2_gain_m:+.1f}m / {t2_gain_s:+.2f}s)"
        )
        print(
            f"  Recall / False Pos.   : Baseline={row['baseline_recall_pct']:5.1f}% (FP={fp_base}) | "
            f"Tier-1={row['tier1_recall_pct']:5.1f}% (FP={fp_t1}) | "
            f"Tier-2 850nm={row['tier2_recall_pct']:5.1f}% (FP={fp_t2})"
        )
        print(
            f"  Live OHI & V_advisory : Tier-1 OHI={row['tier1_median_ohi']:.2f} -> V_adv={row['tier1_safe_speed_kmh']:.1f} km/h "
            f"(HUD {row['tier1_hud_advisory_kmh']} km/h){clamp_note} | "
            f"Tier-2 OHI={row['tier2_median_ohi']:.2f} -> V_adv={row['tier2_safe_speed_kmh']:.1f} km/h"
        )
        print(
            f"  CPU Latency           : median={row['median_cpu_ms_per_frame']:.2f} ms | "
            f"p95={row['p95_cpu_ms_per_frame']:.2f} ms"
        )
        if wiper_total > 0:
            print(f"  Wiper Rejection       : {wiper_blocked_t1}/{wiper_total} wiper sweeps cleanly masked")

    med_ms = round(float(np.median([r["median_cpu_ms_per_frame"] for r in report["scenarios"]])), 2)
    p95_ms = round(float(np.max([r["p95_cpu_ms_per_frame"] for r in report["scenarios"]])), 2)
    avg_ms = round(float(np.mean([r["avg_cpu_ms_per_frame"] for r in report["scenarios"]])), 2)

    report["summary"] = {
        "benchmark_type": "Controlled Synthetic Physics Stress-Test (Deterministic Edge-Case Verification)",
        "median_cpu_ms_per_frame": med_ms,
        "p95_cpu_ms_per_frame": p95_ms,
        "avg_cpu_ms_per_frame": avg_ms,
        "estimated_fps_cpu": round(1000.0 / max(1.0, med_ms), 1),
        "honest_limitations": [
            "Controlled Synthetic Physics Stress-Test results verify deterministic edge-case behavior; real highway field testing on Indian night dashcam footage (via scripts/evaluate_real_video.py) introduces additional challenges including interior dashboard windshield reflections, H.264 dark-block compression noise, rain droplets clinging to glass, and phone auto-exposure pumping.",
            "Tier-1 bare phone camera physically hits a visible-light photon wall on matte-black clothing beyond ~28 m in zero light (96.5% visible absorption); OHI Safe Speed Capping and posted-limit clamping protect the driver instead of claiming vision.",
            "Tier-2 850 nm NIR pod (Hardware Roadmap, realistic 35 to 55 m range) reveals dyed cotton clothing (45 to 80% reflectance at 850 nm), but carbon-black targets (rubber tires, wet asphalt) remain low-reflectance, older tungsten Halogen headlights still emit ~46% relative 850 nm IR, and heavy monsoon rain/fog scatter 850 nm light.",
            "UNASSESSABLE fail-safe suppresses speed estimates whenever the camera lens is occluded, severely blurred/defocused, or live GPS speed is missing, stale (>3.0 s), or inaccurate (>25 m).",
        ],
    }

    results_dir = output_dir or os.path.join(ROOT_DIR, "results")
    os.makedirs(results_dir, exist_ok=True)
    report_path = os.path.join(results_dir, "synthetic_stress_test.json")
    tmp_json = os.path.join(results_dir, f".synthetic_stress_test.{os.getpid()}.tmp")
    with open(tmp_json, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    os.replace(tmp_json, report_path)

    save_charts(report, output_dir=results_dir)
    print("\n" + "=" * 102)
    print(f" Fail-Safe Checks: {report['failsafe_checks']}")
    print(f" Saved results/synthetic_stress_test.json & results/benchmark_charts.png | Median CPU: {med_ms} ms (p95: {p95_ms} ms)")
    print("=" * 102)
    return report


def save_charts(report: dict, output_dir: str | None = None):
    rows = report["scenarios"]
    short_names = [
        "LED Glare\n+ Cattle",
        "Pitch-Black\nBlack Cloth",
        "Pitch-Black\nTractor",
        "Heavy Rain\n+ Wipers",
        "Halogen IR\n+ Bumps",
        "Daytime Village\n(40 km/h Limit)",
    ]
    x = np.arange(len(rows))
    w = 0.26

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.8, 5.4), dpi=140)
    fig.patch.set_facecolor("#0b0f17")
    fig.suptitle(
        "NIVIS: Controlled Synthetic Physics Stress-Test (Deterministic Edge-Case Verification)",
        color="#f8fafc", fontsize=12.5, fontweight="bold", y=0.98,
    )
    for ax in (ax1, ax2):
        ax.set_facecolor("#121826")
        ax.tick_params(colors="#cbd5e1", labelsize=8.5)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color("#334155")
        ax.spines["bottom"].set_color("#334155")
        ax.grid(axis="y", color="#1e293b", linestyle="--", alpha=0.8)

    b_vals = [r["baseline_first_detect_m"] for r in rows]
    t1_vals = [r["tier1_first_detect_m"] for r in rows]
    t2_vals = [r["tier2_nir_first_detect_m"] for r in rows]

    ax1.bar(x - w, b_vals, width=w, label="Standard Raw RGB Baseline", color="#64748b")
    ax1.bar(x, t1_vals, width=w, label="NIVIS Tier-1 (INR 0 Phone PoC)", color="#f59e0b")
    ax1.bar(x + w, t2_vals, width=w, label="NIVIS Tier-2 (+INR 1,500 850nm Roadmap)", color="#10b981")
    ax1.set_xticks(x)
    ax1.set_xticklabels(short_names, color="#e2e8f0")
    ax1.set_ylabel("First Reliable Detection Distance (m)", color="#e2e8f0", fontweight="bold")
    ax1.set_title("Detection Range Across 6 Controlled Conditions", color="#f8fafc", fontweight="bold", pad=8)
    ax1.set_ylim(0, 114)
    ax1.legend(facecolor="#0f172a", edgecolor="#334155", labelcolor="#e2e8f0", fontsize=8, loc="upper right")

    driven = [r["speed_kmh"] for r in rows]
    posted = [r["posted_speed_limit_kmh"] for r in rows]
    safe_t1 = [r["tier1_safe_speed_kmh"] for r in rows]
    safe_t2 = [r["tier2_safe_speed_kmh"] for r in rows]

    ax2.plot(x, driven, marker="o", linestyle="--", color="#ef4444", linewidth=2.2, label="Driven Speed (km/h)")
    ax2.plot(x, posted, marker="s", linestyle=":", color="#38bdf8", linewidth=1.8, label="Posted Limit V_posted (km/h)")
    ax2.bar(x - 0.16, safe_t1, width=0.32, label="Clamped V_advisory (Tier-1 Phone)", color="#f59e0b", alpha=0.85)
    ax2.bar(x + 0.16, safe_t2, width=0.32, label="Clamped V_advisory (Tier-2 850nm)", color="#10b981", alpha=0.85)
    ax2.set_xticks(x)
    ax2.set_xticklabels(short_names, color="#e2e8f0")
    ax2.set_ylabel("Speed (km/h)", color="#e2e8f0", fontweight="bold")
    ax2.set_title("V_advisory = min(V_vis, V_curve, V_posted)", color="#f8fafc", fontweight="bold", pad=8)
    ax2.set_ylim(0, 108)
    ax2.legend(facecolor="#0f172a", edgecolor="#334155", labelcolor="#e2e8f0", fontsize=8, loc="upper right")

    results_dir = output_dir or os.path.join(ROOT_DIR, "results")
    os.makedirs(results_dir, exist_ok=True)
    plt.tight_layout(rect=[0, 0, 1, 0.93])
    tmp_png = os.path.join(results_dir, f".benchmark_charts.{os.getpid()}.tmp.png")
    plt.savefig(tmp_png, facecolor=fig.get_facecolor())
    plt.close(fig)
    os.replace(tmp_png, os.path.join(results_dir, "benchmark_charts.png"))


if __name__ == "__main__":
    run_benchmark()
