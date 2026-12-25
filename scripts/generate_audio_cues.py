"""
Generate 4 tiny offline automotive-grade WAV alert cues for NIVIS PWA Airplane Mode.
Precached in static/sw.js and played via Web Audio API with zero network dependency.
"""

from __future__ import annotations
import os
import wave
import numpy as np

SR = 16000


def synth_tone(freq_hz: float, dur_s: float, amp: float = 0.55) -> np.ndarray:
    t = np.linspace(0, dur_s, int(SR * dur_s), endpoint=False, dtype=np.float32)
    # Warm dual-harmonic chime with smooth attack/release envelope
    sig = 0.78 * np.sin(2 * np.pi * freq_hz * t) + 0.22 * np.sin(2 * np.pi * (freq_hz * 2.0) * t)
    env = np.ones_like(t)
    atk = min(len(t) // 4, int(0.012 * SR))
    rel = min(len(t) // 2, int(0.045 * SR))
    if atk > 0:
        env[:atk] = np.linspace(0.0, 1.0, atk)
    if rel > 0:
        env[-rel:] = np.linspace(1.0, 0.0, rel)
    return sig * env * amp


def silence(dur_s: float) -> np.ndarray:
    return np.zeros(int(SR * dur_s), dtype=np.float32)


def save_wav(path: str, samples: np.ndarray):
    pcm = np.clip(samples, -1.0, 1.0)
    data = (pcm * 32767.0).astype("<i2")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(data.tobytes())


def main():
    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "audio")
    os.makedirs(out_dir, exist_ok=True)

    # 1. caution.wav: Gentle 2-tone advisory chime (660 Hz -> 587 Hz)
    caution = np.concatenate([synth_tone(660, 0.14, 0.45), silence(0.05), synth_tone(587, 0.18, 0.42)])
    save_wav(os.path.join(out_dir, "caution.wav"), caution)

    # 2. slow_50.wav: Firm 2-pulse amber speed-drop alert (880 Hz -> 660 Hz)
    slow_50 = np.concatenate([
        synth_tone(880, 0.12, 0.55), silence(0.05),
        synth_tone(660, 0.14, 0.55), silence(0.06),
        synth_tone(660, 0.16, 0.50),
    ])
    save_wav(os.path.join(out_dir, "slow_50.wav"), slow_50)

    # 3. slow_30.wav: Urgent 3-pulse high-contrast red alert (1180 Hz -> 880 Hz x3)
    slow_30 = np.concatenate([
        synth_tone(1180, 0.09, 0.65), silence(0.035),
        synth_tone(880, 0.09, 0.65), silence(0.035),
        synth_tone(1180, 0.09, 0.65), silence(0.035),
        synth_tone(880, 0.15, 0.65),
    ])
    save_wav(os.path.join(out_dir, "slow_30.wav"), slow_30)

    # 4. glare_unassessable.wav: Descending fail-safe warning (784 Hz -> 523 Hz -> 392 Hz)
    unass = np.concatenate([
        synth_tone(784, 0.13, 0.55), silence(0.04),
        synth_tone(523, 0.13, 0.55), silence(0.04),
        synth_tone(392, 0.24, 0.55),
    ])
    save_wav(os.path.join(out_dir, "glare_unassessable.wav"), unass)

    for fn in sorted(os.listdir(out_dir)):
        fp = os.path.join(out_dir, fn)
        print(f"Generated {fn}: {os.path.getsize(fp)} bytes")


if __name__ == "__main__":
    main()
