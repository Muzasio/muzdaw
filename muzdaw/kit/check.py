"""Sound health check: is a rendered sound safe to use? Offline, numpy only (ffmpeg only for non-WAV files).

Numbers:
  peak_db     highest sample (dBFS). Safe: -1 dB or lower.
  clipped     samples at full scale (want 0).
  rms_db      average level (dBFS). Very quiet (< -45 dB) usually means a broken or empty sound.
  start_ms    true silence (< -65 dB) before the sound starts (> 30 ms = it lands late on its frame;
              a slow fade-in is sound, not silence).
  clicks      isolated sharp spikes above 6 kHz (crackle). Wanted hits (knocks, ticks) count too: judge by ear.
  end_click   the file ends on a loud sample (no fade) = a click when it stops. Not counted when the end flows
              into the start like a normal step (a seamless loop, e.g. game music): then "loop" is True.
  seconds     length.
check() returns a dict with "problems" (list of plain-English lines); empty list = OK.
"""
from __future__ import annotations

import os
import subprocess
import tempfile

import numpy as np


def _db(x: float) -> float:
    return float(20 * np.log10(max(x, 1e-9)))


def load(path: str) -> tuple[np.ndarray, int]:
    """-> (audio float32 shape (2, n), sample rate). WAV read directly; other formats through ffmpeg."""
    from scipy.io import wavfile
    if not path.lower().endswith(".wav"):
        with tempfile.TemporaryDirectory(prefix="muzkit-") as td:
            w = os.path.join(td, "a.wav")
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-ac", "2", "-ar", "48000", w],
                               capture_output=True, text=True)
            if r.returncode:
                raise ValueError(f"ffmpeg could not read {path}: {r.stderr.strip()[-300:]}")
            return load(w)
    sr, data = wavfile.read(path)
    if data.dtype == np.int16:
        data = data.astype(np.float32) / 32768
    elif data.dtype == np.int32:
        data = data.astype(np.float32) / 2147483648
    elif data.dtype == np.uint8:
        data = (data.astype(np.float32) - 128) / 128
    data = np.asarray(data, np.float32)
    if data.ndim == 1:
        data = np.stack([data, data], 1)
    return data.T[:2].copy(), int(sr)


def count_clicks(mono: np.ndarray, sr: int) -> int:
    """Isolated spikes in the band above 6 kHz that jump over 8x their local level (one click = one group)."""
    if len(mono) < sr // 20:
        return 0
    spec = np.fft.rfft(mono)
    spec[np.fft.rfftfreq(len(mono), 1 / sr) < 6000] = 0
    hi = np.fft.irfft(spec, len(mono))
    win = max(1, sr // 100)
    rms = np.sqrt(np.convolve(hi ** 2, np.ones(win) / win, "same")) + 1e-6
    loud = np.abs(hi) > max(8 * 1e-3, 0)        # ignore spikes in near-silence below -60 dB
    def centres(idx):
        if not len(idx):
            return np.zeros(0, int)
        return np.array([g[len(g) // 2] for g in np.split(idx, np.where(np.diff(idx) > sr // 200)[0] + 1)])

    strong = centres(np.where((np.abs(hi) > 8 * rms) & loud)[0])
    if not len(strong):
        return 0
    # a click stands ALONE; spikes that repeat every few ms (even weaker ones) are the edges of a buzzy tone
    weak = centres(np.where((np.abs(hi) > 4 * rms) & loud)[0])
    clicks = 0
    for c in strong:
        d = np.abs(weak - c)
        if not ((d > sr // 200) & (d < 0.03 * sr)).any():
            clicks += 1
    return clicks


def check(audio: np.ndarray, sr: int, max_clicks: int = 3, max_start_ms: float = 30.0) -> dict:
    """audio shape (2, n) or (n,). -> dict of numbers + 'problems' list."""
    a = np.atleast_2d(np.asarray(audio, np.float32))
    mono = a.mean(0)
    n = a.shape[1]
    peak = float(np.abs(a).max()) if n else 0.0
    absm = np.abs(mono)
    above = np.where(absm > 10 ** (-50 / 20))[0]           # anything louder than -50 dB at all?
    sound = np.where(absm > 10 ** (-65 / 20))[0]           # first sample that is not silence (a slow fade-in counts)
    start_ms = 1000 * sound[0] / sr if len(sound) else float("nan")
    tail = absm[-max(1, sr // 1000):] if n else np.zeros(1)
    # seamless loop: the last sample flows into the first like any normal step -> no click at the end
    steps = np.abs(np.diff(a, axis=1)).max(0) if n > 1 else np.zeros(1)
    loops = bool(n > sr // 10 and float(np.abs(a[:, -1] - a[:, 0]).max()) <= 2 * float(np.percentile(steps, 99)))
    r = {
        "seconds": round(n / sr, 3),
        "peak_db": round(_db(peak), 1),
        "clipped": int((np.abs(a) >= 0.999).sum()),
        "rms_db": round(_db(float(np.sqrt(np.mean(mono ** 2))) if n else 0.0), 1),
        "start_ms": round(start_ms, 1),
        "clicks": count_clicks(mono, sr),
        "end_click": bool(n and float(tail.max()) > 0.02 and not loops),
        "loop": loops and bool(n and float(tail.max()) > 0.02),
    }
    p = []
    if not len(above):
        p.append("silent: nothing above -50 dB")
    if r["clipped"]:
        p.append(f"clipping: {r['clipped']} samples at full scale (lower the volume)")
    elif r["peak_db"] > -0.5:
        p.append(f"peak {r['peak_db']} dB: too hot, keep it at -1 dB or lower")
    if len(above) and r["rms_db"] < -45:
        p.append(f"very quiet: average {r['rms_db']} dB")
    if len(above) and start_ms > max_start_ms:
        p.append(f"starts late: {start_ms:.0f} ms of silence at the start")
    if r["clicks"] > max_clicks:
        p.append(f"crackle: {r['clicks']} clicks (a note stops without a fade?)")
    if r["end_click"]:
        p.append("ends on a loud sample: a click when it stops (add a fade)")
    r["problems"] = p
    return r


def check_file(path: str, **kw) -> dict:
    audio, sr = load(path)
    r = check(audio, sr, **kw)
    r["file"] = path
    return r


def table(results: list[dict]) -> str:
    """Plain text table, one row per file, OK or the problems."""
    rows = [f"{'file':<34} {'sec':>6} {'peak':>6} {'rms':>6} {'start':>6} {'clk':>4}  verdict"]
    for r in results:
        name = os.path.basename(r.get("file", "?"))[:34]
        verdict = "OK" if not r["problems"] else "PROBLEM: " + "; ".join(r["problems"])
        rows.append(f"{name:<34} {r['seconds']:>6} {r['peak_db']:>6} {r['rms_db']:>6} {r['start_ms']:>6} "
                    f"{r['clicks']:>4}  {verdict}")
    return "\n".join(rows)
