"""
NIVIS - Real Night Dashcam / Phone Video Verification CLI (P0.3).

Evaluates any real .mp4 dashcam/phone night clip (or extracted frame folder) using the
exact engine/vision_physics.py and engine/speed_physics.py pipeline.

Usage examples:
    python scripts/evaluate_real_video.py --input sample_data/night_highway.mp4 --speed 72 --posted-limit 80
    python scripts/evaluate_real_video.py --input sample_data/night_highway.mp4 --speed-csv sample_data/speeds.csv --posted-limit 40
    python scripts/evaluate_real_video.py --input sample_data/frames_dir --speed 65 --fps 15 --weather heavy_rain

Outputs:
  - Per-frame latency (median and p95 ms)
  - OHI, D_vis, V_advisory (exact & HUD 5 km/h floor), glare veil score, and UNASSESSABLE frame count
  - Machine-readable JSON report at results/real_indian_benchmark.json (configurable via --out-report)
  - Side-by-side annotated proof frames in results/real_clip_frames/ (configurable via --out-dir)
    (LEFT: Raw frame | RIGHT: Veil-subtracted ROI + ego lane + live HUD telemetry)
"""

from __future__ import annotations
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
from typing import Iterator
import numpy as np
from PIL import Image, ImageDraw

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from engine.vision_physics import NivisVisionEngine
from engine.speed_physics import evaluate_speed_safety, GlareRecoveryAndHysteresis


def load_speed_trace(csv_path: str | None) -> list[float]:
    if not csv_path:
        return []
    speeds: list[float] = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames and "speed_kmh" in reader.fieldnames:
            for row in reader:
                try:
                    speeds.append(float(row["speed_kmh"]))
                except (TypeError, ValueError):
                    pass
        else:
            f.seek(0)
            for row in csv.reader(f):
                if not row:
                    continue
                try:
                    speeds.append(float(row[-1]))
                except ValueError:
                    continue
    return speeds


def iter_video_frames(input_path: str, target_w: int = 480, target_h: int = 270, max_frames: int = 300) -> tuple[Iterator[np.ndarray], float, str]:
    """
    Yields RGB uint8 frames (target_h, target_w, 3) from:
      1) Directory of PNG/JPG frames (zero external codecs, PIL only)
      2) OpenCV cv2.VideoCapture (if opencv-python is installed)
      3) ffmpeg rawvideo pipe (if ffmpeg is on PATH)
      4) imageio.v3 (if imageio is installed)
    """
    if os.path.isdir(input_path):
        files = sorted(
            os.path.join(input_path, fn)
            for fn in os.listdir(input_path)
            if fn.lower().endswith((".png", ".jpg", ".jpeg", ".bmp"))
        )[:max_frames]
        if not files:
            raise RuntimeError(f"No image frames found in directory: {input_path}")

        def _gen_dir():
            for fp in files:
                im = Image.open(fp).convert("RGB").resize((target_w, target_h), Image.Resampling.BILINEAR)
                yield np.asarray(im, dtype=np.uint8)

        return _gen_dir(), 15.0, "pil_frame_dir"

    if not os.path.isfile(input_path):
        raise FileNotFoundError(f"Input video not found: {input_path}")

    # Backend 1: OpenCV
    try:
        import cv2
        cap = cv2.VideoCapture(input_path)
        if cap.isOpened():
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 15.0)

            def _gen_cv2():
                n = 0
                try:
                    while n < max_frames:
                        ok, bgr = cap.read()
                        if not ok:
                            break
                        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                        rgb = cv2.resize(rgb, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
                        yield rgb
                        n += 1
                finally:
                    cap.release()

            return _gen_cv2(), fps, "opencv"
    except ImportError:
        pass

    # Backend 2: ffmpeg CLI
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        cmd = [
            ffmpeg_bin, "-v", "error", "-i", input_path,
            "-vf", f"scale={target_w}:{target_h}",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        frame_bytes = target_w * target_h * 3

        def _gen_ffmpeg():
            n = 0
            try:
                assert proc.stdout is not None
                while n < max_frames:
                    raw = proc.stdout.read(frame_bytes)
                    if len(raw) < frame_bytes:
                        break
                    yield np.frombuffer(raw, dtype=np.uint8).reshape((target_h, target_w, 3))
                    n += 1
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()

        return _gen_ffmpeg(), 15.0, "ffmpeg"

    # Backend 3: imageio
    try:
        import imageio.v3 as iio

        def _gen_iio():
            for idx, frame in enumerate(iio.imiter(input_path)):
                if idx >= max_frames:
                    break
                im = Image.fromarray(frame).convert("RGB").resize((target_w, target_h), Image.Resampling.BILINEAR)
                yield np.asarray(im, dtype=np.uint8)

        return _gen_iio(), 15.0, "imageio"
    except ImportError:
        pass

    raise RuntimeError(
        "No MP4 video decoder found (cv2, ffmpeg, or imageio). "
        "Install opencv-python (`pip install opencv-python`) or ffmpeg, OR pass a directory of extracted JPG/PNG frames."
    )


def save_side_by_side_proof(
    raw_rgb: np.ndarray,
    deglared_luma: np.ndarray,
    det,
    safety,
    horizon_frac: float,
    out_path: str,
    frame_idx: int,
):
    h, w, _ = raw_rgb.shape
    left = Image.fromarray(raw_rgb, mode="RGB")

    # Contrast-boosted deglared visualization for right panel
    vis = np.clip(deglared_luma * 1.45, 0, 255).astype(np.uint8)
    right_rgb = np.stack([vis, vis, np.clip(vis.astype(np.int32) + 8, 0, 255).astype(np.uint8)], axis=-1)
    right = Image.fromarray(right_rgb, mode="RGB")

    canvas = Image.new("RGB", (w * 2 + 12, h + 64), (10, 14, 24))
    canvas.paste(left, (0, 24))
    canvas.paste(right, (w + 12, 24))
    draw = ImageDraw.Draw(canvas)

    # Panel headers
    draw.text((8, 6), f"RAW FRAME #{frame_idx} ({w}x{h})", fill=(226, 232, 240))
    draw.text((w + 20, 6), f"NIVIS VEIL-SUBTRACTED ROI | MODE: {det.mode_used}", fill=(52, 211, 153))

    # Draw ego-lane trapezoid on right panel
    hy = int(h * horizon_frac)
    ox = w + 12
    poly = [
        (ox + int(w * 0.46), 24 + hy),
        (ox + int(w * 0.59), 24 + hy),
        (ox + int(w * 0.89), 24 + int(h * 0.94)),
        (ox + int(w * 0.34), 24 + int(h * 0.94)),
    ]
    draw.polygon(poly, outline=(56, 189, 248))

    if det.detected and det.bbox is not None:
        bx, by, bw, bh = det.bbox
        draw.rectangle([ox + bx, 24 + by, ox + bx + bw, 24 + by + bh], outline=(16, 185, 129), width=2)
        draw.text((ox + bx, max(26, 24 + by - 12)), f"HAZARD ~{det.estimated_distance_m}m", fill=(16, 185, 129))

    # Bottom HUD telemetry bar
    bar_y = h + 30
    status_color = (239, 68, 68) if safety.risk_level in ("BLIND_OVERSPEED", "GLARE_BLACKOUT", "UNASSESSABLE") else (52, 211, 153)
    if safety.risk_level == "UNASSESSABLE":
        hud_line = f"RISK: UNASSESSABLE ({safety.unassessable_reason}) | Lat: {det.processing_ms:.2f} ms"
    else:
        hud_line = (
            f"RISK: {safety.risk_level} | Speed: {safety.speed_kmh:.0f} km/h | "
            f"OHI: {safety.ohi:.2f}x | D_vis: {safety.effective_visibility_m:.1f}m | "
            f"V_adv: {safety.safe_speed_kmh:.1f} (HUD {safety.hud_advisory_speed_kmh} km/h) | "
            f"Glare: {det.glare_index:.2f} | Lat: {det.processing_ms:.2f} ms"
        )
    draw.text((10, bar_y), hud_line, fill=status_color)
    canvas.save(out_path)


def evaluate_clip(
    input_path: str,
    speed_kmh: float = 70.0,
    speed_csv: str | None = None,
    posted_limit_kmh: float | None = 80.0,
    vehicle_class: str = "car",
    weather: str = "dry",
    sensor_tier: str = "tier1_phone_rgb",
    horizon_frac: float = 0.43,
    fps_override: float | None = None,
    max_frames: int = 300,
    save_every: int = 15,
    out_dir: str | None = None,
    out_report: str | None = None,
) -> dict:
    frames_iter, detected_fps, backend = iter_video_frames(input_path, 480, 270, max_frames=max_frames)
    fps = fps_override or detected_fps
    speeds = load_speed_trace(speed_csv)

    resolved_out_dir = out_dir or os.path.join(ROOT_DIR, "results", "real_clip_frames")
    resolved_out_report = out_report or os.path.join(ROOT_DIR, "results", "real_indian_benchmark.json")
    eng = NivisVisionEngine(fps=fps, horizon_frac=horizon_frac)
    hyst = GlareRecoveryAndHysteresis()
    os.makedirs(resolved_out_dir, exist_ok=True)

    latencies = []
    ohi_vals, dvis_vals, vadv_vals, glare_vals = [], [], [], []
    unassessable_count = 0
    wiper_count = 0
    hazard_count = 0
    saved_frames = []
    total_frames = 0

    for idx, rgb in enumerate(frames_iter):
        total_frames += 1
        cur_speed = speeds[idx] if idx < len(speeds) else speed_kmh
        det, deglared = eng.process_frame(
            rgb,
            sensor_tier=sensor_tier,
            weather=weather,
            horizon_frac=horizon_frac,
            return_deglared=True,
        )
        latencies.append(det.processing_ms)
        if det.unassessable:
            unassessable_count += 1
        if det.wiper_rejected:
            wiper_count += 1
        if det.detected:
            hazard_count += 1

        lighting_regime = "daytime" if det.mode_used == "DAYTIME_CORRIDOR" else ("night_glare" if det.glare_index > 0.15 else "night_dark")
        safety = evaluate_speed_safety(
            speed_kmh=cur_speed,
            glare_index=det.glare_index,
            road_contrast=det.road_contrast,
            vehicle_class=vehicle_class,
            weather=weather,
            sensor_tier=sensor_tier,
            lighting_regime=lighting_regime,
            posted_speed_limit_kmh=posted_limit_kmh,
            camera_unassessable_reason=det.unassessable_reason,
        )
        hyst.update_hysteresis(safety.ohi, 1.0 / max(1.0, fps), idx / max(1.0, fps))

        glare_vals.append(det.glare_index)
        if safety.ohi is not None:
            ohi_vals.append(safety.ohi)
            dvis_vals.append(safety.effective_visibility_m)
            vadv_vals.append(safety.safe_speed_kmh)

        if idx % max(1, save_every) == 0 or det.detected or det.unassessable:
            if len(saved_frames) < 24:
                out_fp = os.path.join(resolved_out_dir, f"frame_{idx:04d}.png")
                save_side_by_side_proof(rgb, deglared, det, safety, horizon_frac, out_fp, idx)
                saved_frames.append(out_fp)

    report = {
        "input_path": input_path,
        "decoder_backend": backend,
        "resolution": "480x270",
        "fps": round(fps, 2),
        "total_frames_evaluated": total_frames,
        "latency_median_ms": round(float(np.median(latencies)), 2) if latencies else 0.0,
        "latency_p95_ms": round(float(np.percentile(latencies, 95)), 2) if latencies else 0.0,
        "ohi_median": round(float(np.median(ohi_vals)), 2) if ohi_vals else None,
        "ohi_max": round(float(np.max(ohi_vals)), 2) if ohi_vals else None,
        "d_vis_median_m": round(float(np.median(dvis_vals)), 1) if dvis_vals else None,
        "v_advisory_median_kmh": round(float(np.median(vadv_vals)), 1) if vadv_vals else None,
        "glare_veil_median": round(float(np.median(glare_vals)), 3) if glare_vals else 0.0,
        "glare_veil_max": round(float(np.max(glare_vals)), 3) if glare_vals else 0.0,
        "unassessable_frame_count": unassessable_count,
        "wiper_masked_frames": wiper_count,
        "hazard_detected_frames": hazard_count,
        "proof_frames_saved": saved_frames,
    }

    report_dir = os.path.dirname(os.path.abspath(resolved_out_report))
    os.makedirs(report_dir, exist_ok=True)
    with open(resolved_out_report, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print("=" * 84)
    print(f" NIVIS Real-Video Evaluation Complete ({backend} | {total_frames} frames @ 480x270)")
    print("=" * 84)
    print(f"  Latency (CPU)     : median = {report['latency_median_ms']} ms | p95 = {report['latency_p95_ms']} ms")
    print(f"  Visibility / OHI  : D_vis median = {report['d_vis_median_m']} m | OHI median = {report['ohi_median']}x (max {report['ohi_max']}x)")
    print(f"  Advisory Speed    : V_advisory median = {report['v_advisory_median_kmh']} km/h (posted cap = {posted_limit_kmh})")
    print(f"  Glare Veil Score  : median = {report['glare_veil_median']} | max = {report['glare_veil_max']}")
    print(f"  Fail-Safe Counts  : UNASSESSABLE = {unassessable_count} | Wiper Masked = {wiper_count} | Hazard Frames = {hazard_count}")
    print(f"  Proof Frames      : {len(saved_frames)} images saved in {resolved_out_dir}/")
    print("=" * 84)
    return report


def main():
    p = argparse.ArgumentParser(description="Evaluate real Indian night dashcam/phone video with NIVIS.")
    p.add_argument("--input", required=True, help="Path to real .mp4 clip or directory of PNG/JPG frames.")
    p.add_argument("--speed", type=float, default=70.0, help="Constant vehicle speed in km/h (if no CSV).")
    p.add_argument("--speed-csv", default=None, help="Optional CSV with speed_kmh column.")
    p.add_argument("--posted-limit", type=float, default=80.0, help="Posted statutory speed limit (km/h).")
    p.add_argument("--vehicle", default="car", choices=["car", "heavy_truck_bus", "two_wheeler"])
    p.add_argument("--weather", default="dry", choices=["dry", "light_rain", "heavy_rain", "dense_fog"])
    p.add_argument("--tier", default="tier1_phone_rgb", choices=["tier1_phone_rgb", "tier2_nir_850nm"])
    p.add_argument("--horizon", type=float, default=0.43, help="Horizon Y-offset fraction (0.35 to 0.65).")
    p.add_argument("--fps", type=float, default=None, help="Optional FPS override.")
    p.add_argument("--max-frames", type=int, default=300, help="Maximum frames to evaluate.")
    p.add_argument("--save-every", type=int, default=15, help="Save side-by-side proof frame every N frames.")
    p.add_argument("--out-dir", default=None, help="Optional directory for proof PNGs (default: results/real_clip_frames).")
    p.add_argument("--out-report", default=None, help="Optional JSON report path (default: results/real_indian_benchmark.json).")
    args = p.parse_args()

    evaluate_clip(
        input_path=args.input,
        speed_kmh=args.speed,
        speed_csv=args.speed_csv,
        posted_limit_kmh=args.posted_limit,
        vehicle_class=args.vehicle,
        weather=args.weather,
        sensor_tier=args.tier,
        horizon_frac=args.horizon,
        fps_override=args.fps,
        max_frames=args.max_frames,
        save_every=args.save_every,
        out_dir=args.out_dir,
        out_report=args.out_report,
    )


if __name__ == "__main__":
    main()
