"""
NIVIS Lightweight Vision & Physics Engine (Vectorized NumPy + SciPy).

Designed for strict parity with static/js/nivis_engine.js:
  1. Fail-Safe UNASSESSABLE Gate (occluded/covered lens variance + Laplacian blur/defocus)
  2. Wiper-Sweep Rejection Filter (rejects fast full-width dark blade sweeps)
  3. Horizon-Locked Vertical Pitch Stabilization (cancels rural pothole shake)
  4. 3-Frame Temporal Night-Sight Stacking (reduces CMOS noise by ~sqrt(3))
  5. Asymmetric Human Glare Recovery Filter (fast attack alpha=0.65, slow decay tau=2.5s)
  6. 4x-Downsampled Radial Veiling-Glare Estimation & Subtraction
  7. Resolution-Scaled 1D Local-Beam Normalization (width ~47 px at 320w, 71 px at 480w)
  8. Configurable Horizon Y-Offset (35% to 65%) Ego-Lane Anomaly/Eclipse Detector + Looming TTC
"""

from __future__ import annotations
import math
import time
from dataclasses import dataclass, asdict
from typing import Optional
import numpy as np
from scipy.ndimage import uniform_filter, uniform_filter1d, label


@dataclass
class FrameDetection:
    detected: bool
    bbox: Optional[tuple[int, int, int, int]]
    confidence: float
    estimated_distance_m: Optional[float]
    ttc_seconds: Optional[float]
    mode_used: str
    wiper_rejected: bool
    glare_index: float
    raw_glare_index: float
    road_contrast: float
    pitch_shift_px: int
    unassessable: bool
    unassessable_reason: Optional[str]
    laplacian_var: float
    frame_std: float
    processing_ms: float
    oncoming_looming: Optional[dict] = None

    def to_dict(self) -> dict:
        return asdict(self)


class OncomingHeadlightLoomingEstimator:
    """
    Experimental / Future-Scope Diagnostic (Lee 1976 Optical Looming, tau = s / s_dot):
    - Segments saturated oncoming headlight cores in the upper horizon band.
    - Classifies PAIRED_ONCOMING vs SINGLE_LAMP_AMBIGUOUS (two-wheeler / one-eyed truck)
      vs BLOOM_MERGED (fused LED glare cores).
    - Computes projective closing time tau = s / s_dot when paired lamps expand smoothly,
      explicitly flagging shake/bloom uncertainty. Strictly diagnostic: never alters V_advisory.
    """

    NOTE = "Future-scope diagnostic only (requires 30 FPS night highway calibration; does not alter V_advisory)"

    def __init__(self):
        self.prev_sep_px: Optional[float] = None
        self.smoothed_tau: Optional[float] = None

    def reset(self) -> None:
        self.prev_sep_px = None
        self.smoothed_tau = None

    def _result(
        self,
        lamp_topology: str,
        status: str,
        tau_s: Optional[float] = None,
        separation_px: Optional[float] = None,
        expansion_px_s: Optional[float] = None,
        note: Optional[str] = None,
    ) -> dict:
        return {
            "experimental": True,
            "lamp_topology": lamp_topology,
            "status": status,
            "tau_s": tau_s,
            "separation_px": separation_px,
            "expansion_px_s": expansion_px_s,
            "note": note or self.NOTE,
        }

    def update(
        self,
        luma: np.ndarray,
        horizon_frac: float = 0.43,
        fps: float = 15.0,
        is_daytime: bool = False,
    ) -> dict:
        h, w = luma.shape
        hf = max(0.35, min(0.65, float(horizon_frac)))
        scale = w / 320.0
        x0 = int(w * 0.05)
        x1 = int(w * 0.72)
        y0 = int(h * max(0.18, hf - 0.14))
        y1 = int(h * min(0.76, hf + 0.24))

        if is_daytime or x1 <= x0 + 4 or y1 <= y0 + 2:
            self.reset()
            return self._result("NONE", "CLEAR")

        band = luma[y0:y1, x0:x1]
        col_idx = np.argmax(band, axis=0)
        col_max = band[col_idx, np.arange(band.shape[1])]
        col_y = col_idx + y0

        min_run = max(2, int(round(2.0 * scale)))
        runs: list[dict] = []
        n_cols = len(col_max)
        i = 0
        while i < n_cols:
            if col_max[i] >= 242.0:
                start = i
                peak_v = float(col_max[i])
                peak_i = i
                while i < n_cols and col_max[i] >= 242.0:
                    if col_max[i] > peak_v:
                        peak_v = float(col_max[i])
                        peak_i = i
                    i += 1
                width = i - start
                if width >= min_run:
                    runs.append(
                        {
                            "cx": x0 + 0.5 * (start + (i - 1)),
                            "cy": float(col_y[peak_i]),
                            "width": width,
                            "peak": peak_v,
                        }
                    )
            else:
                i += 1

        if len(runs) == 0:
            self.reset()
            return self._result("NONE", "CLEAR")

        if len(runs) == 1:
            self.reset()
            if runs[0]["width"] >= max(18, int(round(24.0 * scale))):
                return self._result(
                    "BLOOM_MERGED",
                    "UNRELIABLE_BLOOM",
                    note="LED/glare bloom merged oncoming lamp cores (future scope: 30 FPS calibration)",
                )
            return self._result(
                "SINGLE_LAMP_AMBIGUOUS",
                "SINGLE_LAMP_AMBIGUOUS",
                note="Single oncoming lamp: two-wheeler vs one-eyed truck ambiguity (pair tau unavailable)",
            )

        max_dy = max(10.0, round(12.0 * scale))
        min_sep = max(5.0, round(5.0 * scale))
        max_sep = w * 0.55
        best_pair = None
        best_rank = (-1.0, float("inf"))
        for a_i in range(len(runs)):
            for b_i in range(a_i + 1, len(runs)):
                a, b = runs[a_i], runs[b_i]
                dy = abs(a["cy"] - b["cy"])
                sep = abs(b["cx"] - a["cx"])
                if dy <= max_dy and min_sep <= sep <= max_sep:
                    rank = (a["peak"] + b["peak"], -dy)
                    if rank > best_rank:
                        best_rank = rank
                        best_pair = (a, b, sep)

        if best_pair is None:
            self.reset()
            return self._result(
                "SINGLE_LAMP_AMBIGUOUS",
                "SINGLE_LAMP_AMBIGUOUS",
                note="Unaligned oncoming light sources: pair tau unavailable",
            )

        sep_px = round(float(best_pair[2]), 2)
        if self.prev_sep_px is None:
            self.prev_sep_px = sep_px
            self.smoothed_tau = None
            return self._result("PAIRED_ONCOMING", "PAIRED_ACQUIRING", None, sep_px, 0.0)

        delta = sep_px - self.prev_sep_px
        if abs(delta) > 0.35 * max(sep_px, self.prev_sep_px):
            self.prev_sep_px = sep_px
            self.smoothed_tau = None
            return self._result(
                "PAIRED_ONCOMING",
                "UNRELIABLE_SHAKE",
                None,
                sep_px,
                None,
                note="Sudden lamp separation jump (bump/shake or new vehicle) - tau suppressed",
            )

        dt_s = 1.0 / max(1.0, float(fps))
        ds_dt = delta / dt_s
        self.prev_sep_px = sep_px
        if ds_dt > 0.5 * scale:
            raw_tau = max(0.3, min(25.0, sep_px / ds_dt))
            self.smoothed_tau = raw_tau if self.smoothed_tau is None else (0.45 * raw_tau + 0.55 * self.smoothed_tau)
            return self._result(
                "PAIRED_ONCOMING",
                "TRACKING_EXPERIMENTAL",
                round(self.smoothed_tau, 2),
                sep_px,
                round(ds_dt, 2),
            )

        self.smoothed_tau = None
        return self._result("PAIRED_ONCOMING", "PAIRED_STEADY", None, sep_px, round(ds_dt, 2))


def to_luminance(rgb: np.ndarray) -> np.ndarray:
    if rgb.ndim == 2:
        return rgb.astype(np.float32)
    return (
        0.299 * rgb[:, :, 0].astype(np.float32)
        + 0.587 * rgb[:, :, 1].astype(np.float32)
        + 0.114 * rgb[:, :, 2].astype(np.float32)
    )


def build_ego_lane_mask(h: int, w: int, horizon_frac: float = 0.43) -> np.ndarray:
    hy_f = max(0.35, min(0.65, horizon_frac))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    hy = h * hy_f
    vx = w * 0.50
    prog = np.clip((yy - hy) / max(1.0, h - hy), 0.0, 1.0)
    left_edge = vx - w * (0.04 + 0.12 * prog)
    right_edge = vx + w * (0.09 + 0.30 * prog)
    return (yy >= hy) & (yy <= h * 0.94) & (xx >= left_edge) & (xx <= right_edge)


def check_frame_assessability(luma: np.ndarray, horizon_frac: float = 0.43) -> tuple[bool, Optional[str], float, float]:
    """
    Fail-Safe UNASSESSABLE Gate:
      - Covered / occluded lens: global luma std < 3.0
      - Severe motion blur / defocus: 2D Laplacian variance in road ROI < 6.0
    Returns (is_unassessable, reason, frame_std, lap_var).
    """
    h, w = luma.shape
    frame_std = float(np.std(luma))
    y0 = int(h * max(0.35, min(0.65, horizon_frac)))
    roi = luma[y0:int(h * 0.92), int(w * 0.18):int(w * 0.82)]

    # Fast 4-neighbor discrete Laplacian on strided ROI (<0.3ms)
    r = roi[::2, ::2]
    if r.shape[0] >= 3 and r.shape[1] >= 3:
        lap = (
            r[:-2, 1:-1] + r[2:, 1:-1] + r[1:-1, :-2] + r[1:-1, 2:]
            - 4.0 * r[1:-1, 1:-1]
        )
        lap_var = float(np.var(lap))
    else:
        lap_var = 0.0

    if frame_std < 3.0:
        return True, f"Camera lens occluded or saturated (std={frame_std:.2f} < 3.0)", round(frame_std, 2), round(lap_var, 2)
    if lap_var < 6.0:
        return True, f"Severe motion blur or defocus (Laplacian var={lap_var:.2f} < 6.0)", round(frame_std, 2), round(lap_var, 2)
    return False, None, round(frame_std, 2), round(lap_var, 2)


def detect_wiper_sweep(curr_luma: np.ndarray, prev_luma: Optional[np.ndarray]) -> bool:
    if prev_luma is None:
        return False
    diff = curr_luma - prev_luma
    dark_drop = diff < -26.0
    cols_hit = float(np.mean(np.any(dark_drop, axis=0)))
    area_hit = float(np.mean(dark_drop))
    return bool(cols_hit > 0.45 and 0.025 < area_hit < 0.45)


def estimate_pitch_shift_px(curr_luma: np.ndarray, prev_luma: Optional[np.ndarray], max_shift: int = 7) -> int:
    if prev_luma is None:
        return 0
    h, w = curr_luma.shape
    y0, y1 = int(h * 0.28), int(h * 0.56)
    prof_c = np.mean(curr_luma[y0:y1, int(w * 0.20):int(w * 0.80)], axis=1)
    prof_p = np.mean(prev_luma[y0:y1, int(w * 0.20):int(w * 0.80)], axis=1)
    prof_c = prof_c - np.mean(prof_c)
    prof_p = prof_p - np.mean(prof_p)

    best_shift, best_score = 0, -1e18
    n = len(prof_c)
    for s in range(-max_shift, max_shift + 1):
        a, b = (prof_c[s:], prof_p[:n - s]) if s >= 0 else (prof_c[:n + s], prof_p[-s:])
        if len(a) < 8:
            continue
        score = float(np.dot(a, b)) / len(a)
        if score > best_score:
            best_score, best_shift = score, s
    return best_shift


def shift_vertical(img: np.ndarray, shift_px: int) -> np.ndarray:
    if shift_px == 0:
        return img
    out = np.empty_like(img)
    if shift_px > 0:
        out[:-shift_px] = img[shift_px:]
        out[-shift_px:] = img[-1:]
    else:
        k = -shift_px
        out[k:] = img[:-k]
        out[:k] = img[:1]
    return out


def estimate_glare_and_veil_fast(luma: np.ndarray) -> tuple[float, np.ndarray, float, bool]:
    """Fast (<0.8ms) box-filtered veiling luminance + raw glare index + daytime check."""
    h, w = luma.shape
    band = luma[int(h * 0.25):int(h * 0.72), :]
    sat_frac = float(np.mean(band > 224.0))
    bright_frac = float(np.mean(band > 170.0))

    road_patch = luma[int(h * 0.55):int(h * 0.90), int(w * 0.35):int(w * 0.72)]
    road_median = float(np.median(road_patch))
    is_daytime = road_median > 78.0 and sat_frac < 0.005
    glare_index = 0.0 if is_daytime else min(1.0, (sat_frac * 9.5) + (bright_frac * 1.45))

    excess = np.clip(luma - max(road_median + 32.0, 128.0), 0.0, 255.0)
    small = excess[::4, ::4]
    k_box = max(7, int(round(9 * (w / 320.0))) | 1)
    veil_small = uniform_filter(uniform_filter(small, size=k_box), size=k_box)
    veil = np.repeat(np.repeat(veil_small, 4, axis=0), 4, axis=1)[:h, :w]

    p10, p90 = np.percentile(road_patch, [10, 90])
    road_contrast = min(1.0, max(0.0, float(p90 - p10) / 110.0))
    return glare_index, veil.astype(np.float32), road_contrast, is_daytime


def standard_baseline_detect(luma: np.ndarray, horizon_frac: float = 0.43) -> FrameDetection:
    """
    Standard Raw Single-Frame Visible RGB Baseline (no glare subtraction,
    no temporal stacking, no wiper rejection).
    """
    t0 = time.perf_counter()
    luma = to_luminance(luma)
    h, w = luma.shape
    hf = max(0.35, min(0.65, float(horizon_frac)))
    if h < 4 or w < 4:
        return FrameDetection(
            detected=False, bbox=None, confidence=0.0,
            estimated_distance_m=None, ttc_seconds=None,
            mode_used="UNASSESSABLE", wiper_rejected=False,
            glare_index=0.0, raw_glare_index=0.0, road_contrast=0.0,
            pitch_shift_px=0, unassessable=True,
            unassessable_reason=f"Frame too small ({w}x{h})",
            laplacian_var=0.0, frame_std=0.0,
            processing_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
    scale = w / 320.0
    unass, reason, f_std, lap_v = check_frame_assessability(luma, hf)
    glare_idx, _, road_contrast, is_day = estimate_glare_and_veil_fast(luma)
    lane_mask = build_ego_lane_mask(h, w, hf)

    gx = np.abs(np.diff(luma, axis=1, prepend=luma[:, :1]))
    gy = np.abs(np.diff(luma, axis=0, prepend=luma[:1, :]))
    grad = gx + gy

    thresh = 20.0 if is_day else (24.0 + 36.0 * glare_idx)
    min_bright = 10.0 if is_day else (26.0 + 24.0 * glare_idx)
    mask = lane_mask & (grad > thresh) & (luma < 195.0) & (luma > min_bright)

    labeled, n_comp = label(mask)
    best_box, best_score = None, 0.0
    min_px = int(16 * scale * scale)
    for cid in range(1, n_comp + 1):
        ys, xs = np.where(labeled == cid)
        if len(ys) < min_px:
            continue
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if bw < int(5 * scale) or bh < int(6 * scale) or bw > w * 0.42:
            continue
        score = float(np.mean(grad[y0:y1 + 1, x0:x1 + 1])) * math.sqrt(len(ys) / (scale * scale))
        if score > best_score:
            best_score, best_box = score, (x0, y0, bw, bh)

    dt_ms = (time.perf_counter() - t0) * 1000.0
    min_sc = 135.0 if is_day else 185.0
    if not unass and best_box is not None and best_score >= min_sc:
        _, _, _, bh = best_box
        dist_m = round(max(6.0, min(90.0, (920.0 * scale) / max(7.0 * scale, bh))), 1)
        return FrameDetection(
            detected=True, bbox=best_box,
            confidence=round(min(0.95, best_score / 360.0), 2),
            estimated_distance_m=dist_m, ttc_seconds=None,
            mode_used="RAW_RGB_BASELINE", wiper_rejected=False,
            glare_index=round(glare_idx, 3), raw_glare_index=round(glare_idx, 3),
            road_contrast=round(road_contrast, 3), pitch_shift_px=0,
            unassessable=False, unassessable_reason=None,
            laplacian_var=lap_v, frame_std=f_std, processing_ms=round(dt_ms, 2),
        )
    return FrameDetection(
        detected=False, bbox=None, confidence=0.0, estimated_distance_m=None,
        ttc_seconds=None, mode_used="UNASSESSABLE" if unass else "RAW_RGB_BASELINE",
        wiper_rejected=False, glare_index=round(glare_idx, 3), raw_glare_index=round(glare_idx, 3),
        road_contrast=round(road_contrast, 3), pitch_shift_px=0,
        unassessable=unass, unassessable_reason=reason,
        laplacian_var=lap_v, frame_std=f_std, processing_ms=round(dt_ms, 2),
    )


class NivisVisionEngine:
    def __init__(self, fps: float = 15.0, horizon_frac: float = 0.43):
        self.fps = max(1.0, float(fps)) if isinstance(fps, (int, float)) and math.isfinite(fps) else 15.0
        self.horizon_frac = max(0.35, min(0.65, float(horizon_frac))) if isinstance(horizon_frac, (int, float)) and math.isfinite(horizon_frac) else 0.43
        self.frame_buffer: list[np.ndarray] = []
        self.prev_luma: Optional[np.ndarray] = None
        self.prev_width_px: Optional[float] = None
        self.persist_count: int = 0
        self.smoothed_glare: float = 0.0
        self.looming_estimator = OncomingHeadlightLoomingEstimator()
        self._cached_lane_mask: Optional[np.ndarray] = None
        self._cached_key: Optional[tuple[int, int, float]] = None

    def reset(self):
        self.frame_buffer.clear()
        self.prev_luma = None
        self.prev_width_px = None
        self.persist_count = 0
        self.smoothed_glare = 0.0
        self.looming_estimator.reset()

    def _lane_mask(self, h: int, w: int, horizon_frac: float) -> np.ndarray:
        key = (h, w, round(horizon_frac, 3))
        if self._cached_key != key:
            self._cached_lane_mask = build_ego_lane_mask(h, w, horizon_frac)
            self._cached_key = key
        return self._cached_lane_mask

    def _update_asymmetric_glare(self, raw_glare: float) -> float:
        dt_s = 1.0 / max(1.0, self.fps)
        if raw_glare > self.smoothed_glare:
            self.smoothed_glare = 0.65 * raw_glare + 0.35 * self.smoothed_glare
        else:
            decay = math.exp(-dt_s / 2.5)
            self.smoothed_glare = self.smoothed_glare * decay + raw_glare * (1.0 - decay)
        return round(self.smoothed_glare, 3)

    def process_frame(
        self,
        frame: np.ndarray,
        sensor_tier: str = "tier1_phone_rgb",
        weather: str = "dry",
        horizon_frac: Optional[float] = None,
        return_deglared: bool = False,
    ) -> FrameDetection | tuple[FrameDetection, np.ndarray]:
        t0 = time.perf_counter()
        luma = to_luminance(frame)
        h, w = luma.shape
        scale = w / 320.0
        hf = self.horizon_frac if horizon_frac is None else max(0.35, min(0.65, horizon_frac))
        lane_mask = self._lane_mask(h, w, hf)

        # 0. Fail-Safe UNASSESSABLE Gate (occluded lens or severe blur/defocus)
        unass, unass_reason, f_std, lap_v = check_frame_assessability(luma, hf)
        if unass:
            self.prev_luma = luma.copy()
            det = FrameDetection(
                detected=False, bbox=None, confidence=0.0, estimated_distance_m=None,
                ttc_seconds=None, mode_used="UNASSESSABLE", wiper_rejected=False,
                glare_index=round(self.smoothed_glare, 3), raw_glare_index=0.0,
                road_contrast=0.0, pitch_shift_px=0,
                unassessable=True, unassessable_reason=unass_reason,
                laplacian_var=lap_v, frame_std=f_std,
                processing_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
            return (det, luma) if return_deglared else det

        # 1. Wiper-sweep rejection
        if detect_wiper_sweep(luma, self.prev_luma):
            self.prev_luma = luma.copy()
            raw_g, _, contrast, _ = estimate_glare_and_veil_fast(luma)
            sm_g = self._update_asymmetric_glare(raw_g)
            det = FrameDetection(
                detected=False, bbox=None, confidence=0.0, estimated_distance_m=None,
                ttc_seconds=None, mode_used="WIPER_MASKED", wiper_rejected=True,
                glare_index=sm_g, raw_glare_index=round(raw_g, 3),
                road_contrast=round(contrast, 3), pitch_shift_px=0,
                unassessable=False, unassessable_reason=None,
                laplacian_var=lap_v, frame_std=f_std,
                processing_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
            return (det, luma) if return_deglared else det

        # 2. Horizon-locked vertical pitch stabilization
        pitch_shift = estimate_pitch_shift_px(luma, self.prev_luma, max_shift=max(6, int(7 * scale)))
        stab = shift_vertical(luma, pitch_shift)

        # 3. 3-Frame Temporal Night-Sight Stacking
        self.frame_buffer.append(stab)
        if len(self.frame_buffer) > 3:
            self.frame_buffer.pop(0)
        stacked = np.mean(self.frame_buffer, axis=0).astype(np.float32)
        self.prev_luma = luma.copy()

        # 4. Fast Glare Veil Subtraction + Asymmetric Human Glare Recovery
        raw_glare, veil, road_contrast, is_day = estimate_glare_and_veil_fast(stacked)
        glare_idx = self._update_asymmetric_glare(raw_glare)
        looming_diag = self.looming_estimator.update(luma, horizon_frac=hf, fps=self.fps, is_daytime=is_day)
        alpha = 0.85 if sensor_tier == "tier1_phone_rgb" else 0.45
        deglared = np.clip(stacked - alpha * veil, 0.0, 255.0)

        # 5. Resolution-Scaled 1D Horizontal Local-Beam Normalization (~47 px at 320w)
        bg_width = max(31, int(round(47 * scale)) | 1)
        local_bg = uniform_filter1d(deglared, size=bg_width, axis=1)

        if is_day:
            mode_used = "DAYTIME_CORRIDOR"
            anomaly = np.abs(deglared - local_bg)
            thresh = 16.0
        elif sensor_tier == "tier2_nir_850nm":
            mode_used = "NIR_850NM_SPECTRAL"
            anomaly = np.clip(deglared - local_bg, 0.0, 255.0)
            thresh = 11.5 if weather != "heavy_rain" else 17.0
        elif weather == "heavy_rain" and glare_idx > 0.72:
            mode_used = "DEGRADED_RAIN_GLARE"
            neg = np.clip(local_bg - deglared, 0.0, 255.0) * 1.25
            pos = np.clip(deglared - local_bg, 0.0, 255.0) * 0.75
            anomaly = np.maximum(neg, pos)
            thresh = 17.5
        elif glare_idx > 0.18:
            mode_used = "GLARE_VEIL_ECLIPSE"
            neg = np.clip(local_bg - deglared, 0.0, 255.0) * 1.35
            pos = np.clip(deglared - local_bg, 0.0, 255.0) * 0.85
            anomaly = np.maximum(neg, pos)
            thresh = 11.0
        else:
            mode_used = "NIGHT_STACK_FREESPACE"
            anomaly = np.abs(deglared - local_bg)
            thresh = 10.5 if weather != "heavy_rain" else 16.0

        mask = lane_mask & (anomaly > thresh) & (stacked < 195.0)
        labeled, n_comp = label(mask)

        best_box, best_score = None, 0.0
        min_px = int(16 * scale * scale)
        for cid in range(1, n_comp + 1):
            ys, xs = np.where(labeled == cid)
            if len(ys) < min_px:
                continue
            x0, x1 = int(xs.min()), int(xs.max())
            y0, y1 = int(ys.min()), int(ys.max())
            bw, bh = x1 - x0 + 1, y1 - y0 + 1
            if bw < int(5 * scale) or bh < int(6 * scale) or bw > w * 0.38:
                continue
            fill = len(ys) / max(1.0, bw * bh)
            if fill < 0.30:
                continue
            score = float(np.mean(anomaly[y0:y1 + 1, x0:x1 + 1])) * math.sqrt(len(ys) / (scale * scale))
            if score > best_score:
                best_score, best_box = score, (x0, y0, bw, bh)

        min_score = 90.0 if weather != "heavy_rain" else 132.0
        dt_ms = (time.perf_counter() - t0) * 1000.0

        if best_box is not None and best_score >= min_score:
            self.persist_count += 1
            _, _, bw, bh = best_box
            dist_m = round(max(6.0, min(95.0, (920.0 * scale) / max(7.0 * scale, bh))), 1)
            ttc = None
            if self.prev_width_px is not None and bw > self.prev_width_px + 0.25 * scale:
                dw_dt = (bw - self.prev_width_px) * self.fps
                ttc = round(max(0.4, min(12.0, bw / dw_dt)), 2)
            self.prev_width_px = 0.65 * bw + 0.35 * (self.prev_width_px or bw)

            needed = 2 if weather == "heavy_rain" else 1
            if self.persist_count >= needed:
                det = FrameDetection(
                    detected=True, bbox=best_box,
                    confidence=round(min(0.97, best_score / 260.0), 2),
                    estimated_distance_m=dist_m, ttc_seconds=ttc,
                    mode_used=mode_used, wiper_rejected=False,
                    glare_index=glare_idx, raw_glare_index=round(raw_glare, 3),
                    road_contrast=round(road_contrast, 3), pitch_shift_px=pitch_shift,
                    unassessable=False, unassessable_reason=None,
                    laplacian_var=lap_v, frame_std=f_std, processing_ms=round(dt_ms, 2),
                    oncoming_looming=looming_diag,
                )
                return (det, deglared) if return_deglared else det
        else:
            self.persist_count = max(0, self.persist_count - 1)
            if self.persist_count == 0:
                self.prev_width_px = None

        det = FrameDetection(
            detected=False, bbox=None, confidence=0.0, estimated_distance_m=None,
            ttc_seconds=None, mode_used=mode_used, wiper_rejected=False,
            glare_index=glare_idx, raw_glare_index=round(raw_glare, 3),
            road_contrast=round(road_contrast, 3), pitch_shift_px=pitch_shift,
            unassessable=False, unassessable_reason=None,
            laplacian_var=lap_v, frame_std=f_std, processing_ms=round(dt_ms, 2),
            oncoming_looming=looming_diag,
        )
        return (det, deglared) if return_deglared else det
