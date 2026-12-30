"""Same sound, never the same recording: turn every knob of a layered sound a little (like knocking on a door twice).

    from muzdaw.kit import vary
    audio, knobs = vary.hit(project, seed="land-mid|3", amount=1.0)     # float32 (2, n) + what was turned

Command line (writes NEW files only, plays nothing):
    python -m muzdaw.kit.vary SOUND.muz.json OUT_DIR -n 8 [--amount 1.0] [--seed 0]

How it works
- One hidden value per hit, "force" (-1 soft .. +1 hard), moves the knobs together, as in a real hit:
  harder = brighter, sharper start, a bit longer. Each layer also gets its own small random change.
- Knobs per layer: volume, filters, synth params, velocity, fine pitch (cents), start sharpness, tail level,
  reverb send, and 0-3 ms between the layers. The first layer never moves, so the hit stays on its frame.
- Noise layers get another piece of noise (the built-in noise is the same on every render otherwise).
- Musical sounds (bell or General MIDI layers) stay in tune: +-6 cents, the same for all pitched layers.
- Same project + seed + amount = the same result, so an approved sound can be made again.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import random
import sys
import tempfile
import zlib
from pathlib import Path

import numpy as np

from ..events import song_events
from ..instruments import PARAMS
from ..model import Channel, Project, ProjectError, load
from ..render import TAIL_SEC, mix, render_channel

NOISE = {"airy", "noise", "hat"}
MUSICAL = {"bell", "gm"}
# how far each knob may go at amount 1: (part that follows the force, part that is random per layer)
VOLUME_DB = (0.0, 1.5)
CUTOFF = (0.14, 0.08)          # share of an octave-like log step
BRIGHT_PARAMS = {"index": (0.12, 0.06), "cutoff": (0.14, 0.08)}
TIME_PARAMS = {"decay": (0.10, 0.08), "release": (0.06, 0.08), "attack": (-0.06, 0.08), "glide": (0.0, 0.08)}
SHAPE_PARAMS = {"q": (0.0, 0.12), "bend": (0.0, 0.08), "wobble": (0.0, 0.10), "rate": (0.0, 0.06)}
SEND = (0.0, 0.18)
CENTS, CENTS_MUSICAL = (8.0, 28.0), 6.0
START_DB = (1.6, 0.8)          # level of the first ~12 ms
TAIL_DB = (0.6, 1.4)           # level after ~80 ms
LAYER_MS = 3.0
VELOCITY = 8
NOISE_SEC = 3.0                # where in the noise the hit may start


def _rng(seed: str) -> random.Random:
    return random.Random(zlib.crc32(str(seed).encode()))


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def is_musical(p: Project) -> bool:
    return any(c.instrument in MUSICAL and c.bank != 128 for c in p.channels)


def turn(project: Project, seed: str, amount: float = 1.0) -> tuple[Project, dict]:
    """-> (a changed copy of the project, the knob list). The given project is not touched."""
    if not 0.0 <= amount <= 2.0:
        raise ProjectError(f"amount must be 0-2, got {amount}")
    p, r = copy.deepcopy(project), _rng(seed)
    force = r.uniform(-1, 1)
    musical = is_musical(p)
    tune = r.uniform(-CENTS_MUSICAL, CENTS_MUSICAL) * amount

    def step(rule):                      # follows the force + own random part
        return (rule[0] * force + r.uniform(-rule[1], rule[1])) * amount

    def scale(value, rule):
        return value * math.exp(step(rule))

    first = min((n.start for pat in p.patterns for ns in pat.notes.values() for n in ns), default=0.0)
    anchored = False
    knobs = {"seed": str(seed), "amount": amount, "force": round(force, 3), "musical": musical, "layers": {}}
    for ch in p.channels:
        k = {}
        ch.volume = _clamp(ch.volume * 10 ** (step(VOLUME_DB) / 20), 0.0, 2.0)
        for bus in ch.sends:
            ch.sends[bus] = _clamp(scale(ch.sends[bus], SEND), 0.0, 2.0)
        if ch.instrument in ("plugin", "gm", "sample"):
            pass                         # plugin params have no known safe range: left alone
        else:
            for name, value in list(ch.params.items()):
                rule = {**BRIGHT_PARAMS, **TIME_PARAMS, **SHAPE_PARAMS}.get(name)
                if rule and value and not (name == "bend" and musical):
                    _, lo, hi = PARAMS[name]
                    ch.params[name] = _clamp(scale(value, rule), lo, hi)
        for fx in ch.fx:
            hz = fx.get("params", {}).get("cutoff_frequency_hz")
            if fx.get("type") in ("highpass", "lowpass") and isinstance(hz, (int, float)):
                fx["params"]["cutoff_frequency_hz"] = _clamp(scale(hz, CUTOFF), 20.0, 20000.0)
        notes = [n for pat in p.patterns for n in pat.notes.get(ch.name, [])]
        late = 0.0
        if notes:
            starts_first = min(n.start for n in notes) <= first + 1e-9
            if starts_first and not anchored:
                anchored = True          # this layer carries the hit: it stays exactly on time
            else:
                late = r.uniform(0, LAYER_MS) * amount
        for n in notes:
            n.start += late / 1000 * p.tempo / 60
            n.velocity = int(_clamp(round(n.velocity + r.uniform(-VELOCITY, VELOCITY) * amount), 1, 127))
        k["cents"] = 0.0 if ch.bank == 128 else tune if musical else step(CENTS)
        k["start_db"], k["tail_db"] = step(START_DB), step(TAIL_DB)
        k["late_ms"] = late
        k["noise_at"] = r.uniform(0, NOISE_SEC) if ch.instrument in NOISE and amount > 0 else 0.0
        k["volume"], k["params"], k["sends"] = ch.volume, dict(ch.params), dict(ch.sends)
        k["filters"] = [fx["params"]["cutoff_frequency_hz"] for fx in ch.fx if "cutoff_frequency_hz" in fx.get("params", {})]
        knobs["layers"][ch.name] = k
    p.validate()
    return p, knobs


def _shape(x: np.ndarray, at: int, sr: int, k: dict) -> np.ndarray:
    """fine pitch + start sharpness + tail level, all counted from the layer's first note."""
    head, y = x[:, :at], x[:, at:]
    n = y.shape[1]
    if not n:
        return x
    if abs(k["cents"]) > 1e-6:
        pos = np.arange(n) * 2 ** (k["cents"] / 1200)
        y = np.stack([np.interp(pos, np.arange(n), c, right=0.0) for c in y])
    t = np.arange(n) / sr
    db = k["start_db"] * np.exp(-t / 0.012) + k["tail_db"] * (1 - np.exp(-t / 0.08))
    return np.concatenate([head, y * 10 ** (db / 20)], axis=1).astype(np.float32)


def _layer(p: Project, ch: Channel, events: list, seconds: float, k: dict, tmp: Path) -> np.ndarray:
    sr, skip = p.sample_rate, 0.0
    if k["noise_at"]:                    # play the same note later, then cut: another piece of noise
        skip = k["noise_at"]
        beats = skip * p.tempo / 60
        moved = []
        for e in events:
            e = copy.copy(e)
            object.__setattr__(e, "start", e.start + beats)
            moved.append(e)
        events = moved
    x = render_channel(p, ch, events, seconds + skip, tmp)[:, round(skip * sr):]
    n = round(seconds * sr)
    x = x[:, :n] if x.shape[1] >= n else np.pad(x, ((0, 0), (0, n - x.shape[1])))
    at = round((p.beats_to_sec(min(e.start for e in events)) - skip) * sr)
    return _shape(x, max(0, at), sr, k)


def hit(project: Project, seed: str, amount: float = 1.0) -> tuple[np.ndarray, dict]:
    """one new hit of the sound -> (float32 (2, n), knobs). amount 0 = the normal render."""
    if project.audio_clips:
        raise ProjectError("vary works on layered sounds (channels with notes), not on projects with audio clips")
    p, knobs = turn(project, seed, amount)
    events = song_events(p)
    seconds = p.beats_to_sec(p.song_length()) + TAIL_SEC
    with tempfile.TemporaryDirectory(prefix="muzvary-") as td:
        dry = {c.name: _layer(p, c, events[c.name], seconds, knobs["layers"][c.name], Path(td))
               for c in p.channels if not c.mute and events[c.name]}
    if not dry:
        raise ProjectError("all channels are muted or have no notes")
    return mix(p, dry, round(seconds * p.sample_rate)).astype(np.float32), knobs


# ---------------------------------------------------------------- how different are two sounds?
def fingerprint(x: np.ndarray, sr: int, seconds: float = 0.6) -> np.ndarray:
    """level-matched picture of a sound: 24 bands x 10 ms steps, in dB (floor -45). Mono or stereo in."""
    from scipy import signal
    m = np.asarray(x, np.float64)
    m = m.mean(0) if m.ndim == 2 else m
    n = int(seconds * sr)
    m = np.pad(m[:n], (0, max(0, n - len(m))))
    hop = sr // 100
    _, _, z = signal.stft(m, sr, nperseg=2048, noverlap=2048 - hop, boundary="zeros")
    power = np.abs(z) ** 2
    f = np.fft.rfftfreq(2048, 1 / sr)
    edges = np.geomspace(60, 14000, 25)
    bands = np.stack([power[(f >= a) & (f < b)].sum(0) if ((f >= a) & (f < b)).any()
                      else power[np.argmin(abs(f - (a + b) / 2))] for a, b in zip(edges, edges[1:])])
    db = 10 * np.log10(bands / (bands.max() + 1e-20) + 1e-12)
    return np.maximum(db, -45)


def distance(a: np.ndarray, b: np.ndarray) -> float:
    """average dB difference of two fingerprints, only where at least one of them can be heard."""
    heard = (a > -40) | (b > -40)
    return float(np.sqrt(np.mean((a[heard] - b[heard]) ** 2))) if heard.any() else 0.0


def sameness(x: np.ndarray, y: np.ndarray, sr: int, ms: float = 5.0) -> float:
    """1.0 = an exact copy (even if louder or shifted by up to `ms`), lower = another recording."""
    from scipy import signal
    n = max(len(x), len(y))
    a, b = np.pad(x, (0, n - len(x))), np.pad(y, (0, n - len(y)))
    c = signal.correlate(a, b, method="fft")
    mid, w = n - 1, int(ms / 1000 * sr)
    return float(np.abs(c[max(0, mid - w):mid + w + 1]).max() / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


def main(argv=None) -> int:
    from .song import write_wav
    ap = argparse.ArgumentParser(prog="python -m muzdaw.kit.vary", description="Make N slightly different hits of one layered sound.")
    ap.add_argument("song", help="a .muz.json made by muzdaw")
    ap.add_argument("out", help="folder for the new files")
    ap.add_argument("-n", type=int, default=8, help="how many (1-200)")
    ap.add_argument("--amount", type=float, default=1.0, help="0 = no change, 1 = normal, 2 = strong")
    ap.add_argument("--seed", default="0", help="another seed = another set")
    a = ap.parse_args(argv)
    try:
        if not 1 <= a.n <= 200:
            raise ProjectError("-n must be 1-200")
        p = load(a.song)
        stem = Path(a.song).name.removesuffix(".muz.json")
        jobs = [(i, Path(a.out) / f"{stem}.{i:02d}.wav") for i in range(1, a.n + 1)]
        report = Path(a.out) / f"{stem}.knobs.json"
        there = [str(f) for f in [report, *(f for _, f in jobs)] if f.exists()]
        if there:
            raise ProjectError(f"already there, not overwritten: {there[0]} (choose another folder)")
        Path(a.out).mkdir(parents=True, exist_ok=True)
        rows = []
        for i, f in jobs:
            x, knobs = hit(p, f"{stem}|{a.seed}|{i}", a.amount)
            loud = np.nonzero(np.abs(x).max(0) > 1e-3 * np.abs(x).max())[0]
            x = x[:, :int(loud[-1]) + p.sample_rate // 50].copy()
            fade = min(x.shape[1], p.sample_rate // 100)
            x[:, -fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
            write_wav(str(f), x * min(1.0, 0.98 / float(np.abs(x).max())), p.sample_rate)
            rows.append(knobs)
            print(f"{f.name}  force {knobs['force']:+.2f}")
        report.write_text(json.dumps(rows, indent=1) + "\n")
    except (ProjectError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
