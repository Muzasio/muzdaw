"""Voice: clean a voice recording and give it a character. Offline, no AI, numpy/scipy + pedalboard.

A preset is a list of steps run in order, then a loudness step:
    {"type": "denoise", "amount": 0.8}            spectral noise gate (quiet parts of the file = noise print)
    {"type": "ringmod", "hz": 60, "mix": 0.7}     robot / alien metal tone
    {"type": "pitchshift", "params": {...}}       any muzdaw effect (muzdaw effects / fx-params)
Loudness: the result is set to `lufs` (BS.1770, stereo file), then a limiter keeps peaks under -1 dB.

Own chains: `muzdaw voice show ghost > my.json`, edit it, `muzdaw voice fx rec.m4a --chain my.json`.
Input: any file ffmpeg reads (wav, m4a, mp3, aac, 3gp, ogg, flac...). Output: stereo 16-bit WAV (or ogg/mp3/flac).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from ..model import ProjectError


def _fx(kind: str, **params) -> dict:
    return {"type": kind, "params": params}


VOICE_EQ = [_fx("highpass", cutoff_frequency_hz=80),
            _fx("eq-peak", cutoff_frequency_hz=300, gain_db=-3, q=1.0),     # less boxy / muddy
            _fx("eq-peak", cutoff_frequency_hz=3000, gain_db=3, q=1.0),     # clear words
            _fx("eq-high", cutoff_frequency_hz=10000, gain_db=2, q=0.7)]    # air
LEVEL = [_fx("compressor", threshold_db=-20, ratio=3, attack_ms=5, release_ms=80)]

# name: (what it is for, steps, target LUFS)
PRESETS: dict[str, tuple[str, list[dict], float]] = {
    "narration": ("clear voice for tutorials / cyber videos (noise cut, EQ, compressor)",
                  [{"type": "denoise", "amount": 0.8}, *VOICE_EQ, *LEVEL], -16.0),
    "clean": ("light touch: noise cut, low cut, gentle compressor (keeps the natural sound)",
              [{"type": "denoise", "amount": 0.6}, _fx("highpass", cutoff_frequency_hz=70),
               _fx("compressor", threshold_db=-24, ratio=2, attack_ms=10, release_ms=120)], -16.0),
    "radio": ("old radio / phone call / hacker on the line",
              [{"type": "denoise", "amount": 0.8}, _fx("distortion", drive_db=8),
               _fx("highpass", cutoff_frequency_hz=300), _fx("lowpass", cutoff_frequency_hz=3400), *LEVEL], -16.0),
    "ghost": ("airy, far away, echoing spirit",
              [{"type": "denoise", "amount": 0.8}, _fx("pitchshift", semitones=-2),
               _fx("chorus", rate_hz=0.8, depth=0.4, mix=0.5), _fx("lowpass", cutoff_frequency_hz=5000),
               _fx("delay", delay_seconds=0.32, feedback=0.35, mix=0.25),
               _fx("reverb", room_size=0.9, wet_level=0.45, dry_level=0.6, damping=0.3)], -18.0),
    "creepy": ("low, rough, whispering villain",
               [{"type": "denoise", "amount": 0.8}, _fx("pitchshift", semitones=-4),
                _fx("eq-low", cutoff_frequency_hz=200, gain_db=4, q=0.7), _fx("distortion", drive_db=6),
                _fx("reverb", room_size=0.4, wet_level=0.2, dry_level=0.9), *LEVEL], -16.0),
    "monster": ("big, deep, growling creature",
                [{"type": "denoise", "amount": 0.8}, _fx("pitchshift", semitones=-8),
                 _fx("eq-low", cutoff_frequency_hz=180, gain_db=6, q=0.7), _fx("distortion", drive_db=12),
                 _fx("reverb", room_size=0.3, wet_level=0.15, dry_level=0.9), *LEVEL], -16.0),
    "chipmunk": ("high, fast-sounding cartoon voice",
                 [{"type": "denoise", "amount": 0.8}, _fx("pitchshift", semitones=7),
                  _fx("highpass", cutoff_frequency_hz=150), *LEVEL], -16.0),
    "robot": ("metal robot / AI voice",
              [{"type": "denoise", "amount": 0.8}, {"type": "ringmod", "hz": 60, "mix": 0.7},
               _fx("bitcrush", bit_depth=10), _fx("chorus", rate_hz=6, depth=0.2, mix=0.3),
               _fx("highpass", cutoff_frequency_hz=120), *LEVEL], -16.0),
    "alien": ("strange, wobbly, sci-fi creature",
              [{"type": "denoise", "amount": 0.8}, _fx("pitchshift", semitones=4),
               {"type": "ringmod", "hz": 30, "mix": 0.4}, _fx("phaser", rate_hz=2, depth=0.8, mix=0.6),
               *LEVEL], -16.0),
    "cave": ("big room / cave / hall echo",
             [{"type": "denoise", "amount": 0.8}, *VOICE_EQ,
              _fx("delay", delay_seconds=0.25, feedback=0.35, mix=0.3),
              _fx("reverb", room_size=0.95, wet_level=0.4, dry_level=0.7)], -18.0),
}


# ------------------------------------------------------------------ steps
def denoise(x: np.ndarray, sr: int, amount: float = 0.8, n_std: float = 1.5) -> np.ndarray:
    """Spectral noise gate. Noise print = the quietest 10 % of the file (the pauses), max 20 s.

    amount 0..1 = how much of the noise is removed (1 = all, can sound watery). Works in 30 s chunks,
    so a long recording does not need much memory.
    """
    from scipy.ndimage import uniform_filter
    from scipy.signal import istft, stft
    amount = float(min(max(amount, 0.0), 1.0))
    if amount == 0 or len(x) < sr // 2:
        return x
    nper, hop = 2048, 512
    blk = int(0.05 * sr)
    n = len(x) // blk
    rms = np.sqrt(np.mean(x[: n * blk].reshape(n, blk) ** 2, axis=1) + 1e-12)
    quiet = np.argsort(rms)[: max(4, n // 10)][: int(20 / 0.05)]
    noise = np.concatenate([x[i * blk:(i + 1) * blk] for i in sorted(quiet)])
    _, _, zn = stft(noise, sr, nperseg=nper, noverlap=nper - hop)
    dbn = 20 * np.log10(np.abs(zn) + 1e-10)
    thresh = (dbn.mean(1) + n_std * dbn.std(1))[:, None]

    out = np.zeros_like(x)
    chunk, pad = 30 * sr, nper + 8 * hop
    for s in range(0, len(x), chunk):
        a, e = max(0, s - pad), min(len(x), s + chunk + pad)
        _, _, z = stft(x[a:e], sr, nperseg=nper, noverlap=nper - hop)
        mask = (20 * np.log10(np.abs(z) + 1e-10) > thresh).astype(np.float32)
        mask = uniform_filter(mask, size=(3, 5), mode="nearest")      # smooth = no "musical noise" chirps
        _, y = istft(z * (1 - amount * (1 - mask)), sr, nperseg=nper, noverlap=nper - hop)
        y = y[: e - a]
        out[s:min(len(x), s + chunk)] = y[s - a: s - a + min(chunk, len(x) - s)]
    return out.astype(np.float32)


def ringmod(x: np.ndarray, sr: int, hz: float = 60.0, mix: float = 0.7) -> np.ndarray:
    t = np.arange(len(x), dtype=np.float64) / sr
    return ((1 - mix) * x + mix * x * np.sin(2 * np.pi * hz * t)).astype(np.float32)


# ------------------------------------------------------------------ loudness (ITU-R BS.1770 / EBU R128)
_K48 = ([1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585],
        [1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621])


def lufs(x: np.ndarray, sr: int, channels: int = 2) -> float:
    """Integrated loudness of a mono signal played as `channels` identical channels (2 = dual-mono stereo file)."""
    from scipy.signal import lfilter, resample_poly
    if sr != 48000:
        x = resample_poly(x, 48000, sr)
    b1, a1, b2, a2 = _K48
    y = lfilter(b2, a2, lfilter(b1, a1, x))
    blk, step = 19200, 4800                                  # 400 ms blocks, 75 % overlap
    if len(y) < blk:
        return float("-inf")
    starts = range(0, len(y) - blk + 1, step)
    ms = np.array([np.mean(y[s:s + blk] ** 2) for s in starts]) * channels
    loud = -0.691 + 10 * np.log10(ms + 1e-20)
    ms = ms[loud > -70]
    if not len(ms):
        return float("-inf")
    rel = -0.691 + 10 * np.log10(ms.mean()) - 10
    ms = ms[-0.691 + 10 * np.log10(ms) > rel]
    return float(-0.691 + 10 * np.log10(ms.mean()))


# ------------------------------------------------------------------ chains
def preset(name: str) -> tuple[list[dict], float]:
    if name not in PRESETS:
        raise ProjectError(f"no voice preset {name!r}; presets: {', '.join(PRESETS)}")
    return PRESETS[name][1], PRESETS[name][2]


def load_chain(path: str) -> tuple[list[dict], float]:
    """A chain file: {"steps": [...], "lufs": -16}  (what `muzdaw voice show NAME` prints)."""
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError) as e:
        raise ProjectError(f"chain file {path}: {e}") from None
    if not isinstance(d, dict) or not isinstance(d.get("steps"), list):
        raise ProjectError(f"chain file {path}: needs {{\"steps\": [...], \"lufs\": -16}}")
    try:
        target = float(d.get("lufs", -16))
    except (TypeError, ValueError):
        raise ProjectError(f"chain file {path}: lufs must be a number") from None
    check_steps(d["steps"])
    return d["steps"], target


def check_steps(steps: list) -> None:
    from ..effects import make_effect
    for i, st in enumerate(steps, 1):
        if not isinstance(st, dict):
            raise ProjectError(f"step {i}: must be an object")
        if st.get("type") in ("denoise", "ringmod"):
            continue
        if st.get("type") == "plugin":
            raise ProjectError(f"step {i}: plugins are not used in voice chains (use built-in effects)")
        try:
            make_effect(st)
        except ValueError as e:
            raise ProjectError(f"step {i}: {e}") from None


def process(x: np.ndarray, sr: int, steps: list[dict], target_lufs: float | None = -16.0) -> np.ndarray:
    """Mono float32 in -> mono float32 out (same length; reverb/delay tails are cut at the end of the input)."""
    from ..effects import make_effect
    y = np.asarray(x, np.float32)
    for st in steps:
        kind = st.get("type")
        if kind == "denoise":
            y = denoise(y, sr, float(st.get("amount", 0.8)))
        elif kind == "ringmod":
            y = ringmod(y, sr, float(st.get("hz", 60)), float(st.get("mix", 0.7)))
        else:
            y = make_effect(st)(y[None, :], sr)[0]
    y = _level(y, sr, target_lufs)
    fade = min(len(y) // 2, sr // 100)                        # 10 ms in/out = no click at the cut
    if fade:
        y[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
        y[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    return y.astype(np.float32)


def _level(y: np.ndarray, sr: int, target_lufs: float | None, ceiling_db: float = -1.0) -> np.ndarray:
    """Gain to the loudness target, then a peak limiter so nothing goes over `ceiling_db`.

    Not pedalboard's Limiter: it adds its own make-up gain, so the level is not predictable.
    The limiter lowers peaks only, so loudness can drop a bit: measure, correct the gain, repeat
    (2-4 rounds land within 0.2 LU).
    """
    if not len(y) or not np.abs(y).max():
        return y
    ceil = float(10 ** (ceiling_db / 20))
    g = 1.0
    if target_lufs is not None and np.isfinite(now := lufs(y, sr)):
        g = 10 ** ((target_lufs - now) / 20)
    out = y
    for _ in range(6):
        out = peak_limit(y * np.float32(g), sr, ceil)
        if target_lufs is None:
            break
        now = lufs(out, sr)
        if not np.isfinite(now) or abs(now - target_lufs) < 0.2:
            break
        g *= 10 ** ((target_lufs - now) / 20)
    return out.astype(np.float32)


def peak_limit(x: np.ndarray, sr: int, ceil: float) -> np.ndarray:
    """Look-ahead peak limiter: gain = what the loudest sample within 25 ms needs, smoothed over 50 ms.

    Min-filter radius 25 ms >= smoothing radius 25 ms, so every sample ends at or under `ceil` (exact,
    no overshoot) and the gain moves smoothly (no clicks). Below the ceiling it does nothing.
    """
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    need = np.minimum(1.0, ceil / np.maximum(np.abs(x), 1e-9)).astype(np.float32)
    r = max(1, int(0.025 * sr))
    g = uniform_filter1d(minimum_filter1d(need, 2 * r + 1, mode="nearest"), 2 * r + 1, mode="nearest")
    return np.clip(x * g, -ceil, ceil)          # clip = float rounding guard only


def make(src: str, out_dir: str, steps: list[dict], target_lufs: float | None, tag: str,
         fmt: str = "wav", pitch: float = 0.0, amount: float | None = None) -> dict:
    """Process one file -> OUT/<name>_<tag>.wav. Returns a check row plus lufs."""
    from . import check
    from .song import export, write_wav
    if not os.path.isfile(src):
        raise ProjectError(f"not found: {src}")
    steps = [dict(s) for s in steps]
    if amount is not None:
        steps = [{**s, "amount": amount} if s.get("type") == "denoise" else s for s in steps]
    if pitch:
        steps.append({"type": "pitchshift", "params": {"semitones": pitch}})
    try:
        audio, sr = check.load(src)
    except ValueError as e:
        raise ProjectError(str(e)) from None
    y = process(audio.mean(0), sr, steps, target_lufs)
    os.makedirs(out_dir, exist_ok=True)
    wav = os.path.join(out_dir, f"{Path(src).stem}_{tag}.wav")
    st = np.stack([y, y])
    write_wav(wav, st, sr)
    out = export(wav, fmt)
    r = check.check(st, sr, max_start_ms=float("inf"))       # a pause before speaking is fine
    # the click counter is tuned for synth sounds: in speech, hard consonants and mouth sounds count too.
    # So for voice it is a number to compare (in -> out), not a fail.
    clicks_in = check.count_clicks(audio.mean(0), sr)
    r["problems"] = [x for x in r["problems"] if not x.startswith("crackle")]
    r.update(file=os.path.basename(out), path=out, lufs=round(lufs(y, sr), 1), clicks_in=clicks_in)
    return r


def presets_text() -> str:
    rows = [f"{n:<10} {PRESETS[n][2]:>5.0f} LUFS  {PRESETS[n][0]}" for n in PRESETS]
    return "\n".join(rows)


def show(name: str) -> str:
    steps, target = preset(name)
    return json.dumps({"steps": steps, "lufs": target}, indent=1)
