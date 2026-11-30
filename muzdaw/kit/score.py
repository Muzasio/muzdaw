"""Music that follows a story: moods per section, hits and stops on exact times or video frames. Offline, no AI.

Cue sheet (JSON). Times: a number = seconds, "f240" = frame 240 (needs fps), "b16" = beat 16.
    {
      "name": "my_short_music",
      "fps": 24,
      "length": "f480",                         # how long the music is (or seconds)
      "key": "D minor",                         # optional (default: from the first mood)
      "tempo": 0,                               # 0 = choose the tempo so the hits land on the beat
      "seed": 1,                                # other number = other melody, same plan
      "humanize": 1.0,                          # 0 = exact grid (robotic); 1 = small timing/velocity changes + accents
      "sections": [ {"at": 0, "mood": "sneak"},
                    {"at": "f214", "mood": "silence"},
                    {"at": "f300", "mood": "comedy"} ],
      "hits":  [ "f412", {"at": 17.5, "gap": 0.5} ],   # accent (crash + boom); gap = silence just before it
      "stops": [ {"at": "f214", "to": "f240"} ],      # music cut to silence between these times
      "end": "ring",                            # ring (last chord rings out) | cut | button (short final hit)
      "loop": false                             # true = game loop: exact length, the tail wraps to the start
    }
Moods: see MOODS (muzdaw score --moods). Every mood is real instruments from muzdaw (GM soundfont + built-in synths).

    from muzdaw.kit import score
    info = score.make(cue_dict_or_path, "out/")     # -> out/<name>.wav + .muz.json + <name>_cues.txt
"""
from __future__ import annotations

import json
import os
import random
import zlib

import numpy as np

from ..model import ProjectError
from . import check as chk
from .song import Song, export, render_project, write_wav

SCALES = {"major": [0, 2, 4, 5, 7, 9, 11], "minor": [0, 2, 3, 5, 7, 8, 10], "dorian": [0, 2, 3, 5, 7, 9, 10],
          "phrygian": [0, 1, 3, 5, 7, 8, 10]}
ROOTS = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8,
         "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}

# instrument specs: ("gm", program) | ("drums",) | ("synth", kind, params)
MOODS = {
    "calm": dict(about="soft, warm, everyday (e-piano, soft bass, marimba)", mode="major", tempo=(72, 90),
                 prog=[0, 4, 5, 3], parts=[("pad", ("gm", 4), 0.55, {}), ("bass", ("gm", 32), 0.6, {"style": "half"}),
                                           ("arp", ("gm", 12), 0.35, {"step": 1.0})]),
    "sneak": dict(about="tiptoe, sneaky, cheeky (pizzicato, bassoon, claves)", mode="minor", tempo=(92, 116),
                  prog=[0, 0, 3, 4], parts=[("ostinato", ("gm", 45), 0.75, {"step": 0.5}),
                                            ("bass", ("gm", 70), 0.55, {"style": "stalk"}),
                                            ("drums", ("drums",), 0.5, {"style": "claves"})]),
    "tension": dict(about="suspense, danger coming (tremolo strings, pulse, timpani)", mode="phrygian",
                    tempo=(84, 108), prog=[0, 1, 0, 1],
                    parts=[("pad", ("gm", 44), 0.6, {"low": True}), ("pulse", ("synth", "bass", {"cutoff": 900}), 0.5, {}),
                           ("ticks", ("synth", "sine", {"decay": 0.05, "sustain": 0}), 0.12, {}),
                           ("timp", ("gm", 47), 0.6, {})]),
    "action": dict(about="chase, fight, fast (driving bass, drums, strings, brass stabs)", mode="minor",
                   tempo=(132, 160), prog=[0, 5, 2, 6],
                   parts=[("pulse", ("synth", "bass", {"cutoff": 1400}), 0.55, {}),
                          ("ostinato", ("gm", 48), 0.5, {"step": 0.25}), ("stabs", ("gm", 61), 0.55, {}),
                          ("drums", ("drums",), 0.7, {"style": "rock"})]),
    "comedy": dict(about="bouncy, silly, oom-pah (tuba, clarinet, xylophone)", mode="major", tempo=(112, 138),
                   prog=[0, 3, 4, 0], parts=[("bass", ("gm", 58), 0.7, {"style": "oompah"}),
                                             ("chords_off", ("gm", 0), 0.4, {}),
                                             ("melody", ("gm", 71), 0.6, {"rhythm": "bouncy"}),
                                             ("drums", ("drums",), 0.45, {"style": "light"})]),
    "victory": dict(about="win, proud, happy end (brass, timpani, glockenspiel)", mode="major", tempo=(108, 128),
                    prog=[0, 3, 4, 0], parts=[("pad", ("gm", 61), 0.6, {}), ("bass", ("gm", 32), 0.6, {"style": "half"}),
                                              ("melody", ("gm", 9), 0.55, {"rhythm": "fanfare"}),
                                              ("timp", ("gm", 47), 0.6, {"roll": True}),
                                              ("drums", ("drums",), 0.5, {"style": "march"})]),
    "sad": dict(about="lonely, sorry, quiet (piano, strings)", mode="minor", tempo=(60, 76), prog=[0, 5, 2, 6],
                parts=[("arp", ("gm", 0), 0.55, {"step": 0.5}), ("pad", ("gm", 48), 0.4, {}),
                       ("melody", ("gm", 73), 0.4, {"rhythm": "slow"})]),
    "cyber": dict(about="tech, hacker, screens; no drums (synth pad, pluck arp, sub)", mode="minor", tempo=(100, 124),
                  prog=[0, 5, 6, 0], parts=[("pad", ("synth", "pad", {"cutoff": 1800}), 0.4, {}),
                                            ("arp", ("synth", "pluck", {}), 0.45, {"step": 0.25}),
                                            ("bass", ("synth", "sine", {"release": 0.1}), 0.6, {"style": "eighth"}),
                                            ("air", ("synth", "airy", {"q": 10, "attack": 1.5, "release": 1.5}), 0.25, {})]),
    "mystery": dict(about="curious, strange, what is it? (celesta, low strings, air)", mode="minor", tempo=(70, 90),
                    prog=[0, 3, 5, 4], parts=[("pad", ("gm", 48), 0.45, {"low": True}),
                                              ("melody", ("gm", 8), 0.5, {"rhythm": "slow"}),
                                              ("air", ("synth", "airy", {"q": 14, "attack": 1.0, "release": 1.0}), 0.2, {})]),
    "groove": dict(about="cool strut, swagger (clavinet, slap bass, boom-bap)", mode="dorian", tempo=(88, 104),
                   prog=[0, 3, 0, 3], parts=[("stabs", ("gm", 7), 0.5, {"offbeat": True}),
                                             ("bass", ("gm", 36), 0.7, {"style": "funk"}),
                                             ("drums", ("drums",), 0.6, {"style": "boombap"})]),
    "epic": dict(about="big, heroic, trailer (strings, choir, brass, taiko)", mode="minor", tempo=(80, 100),
                 prog=[0, 5, 2, 6], parts=[("pad", ("gm", 52), 0.5, {}), ("ostinato", ("gm", 48), 0.55, {"step": 0.5}),
                                           ("stabs", ("gm", 61), 0.5, {}), ("drums", ("drums",), 0.7, {"style": "taiko"})]),
    "chill": dict(about="lo-fi, relaxed (e-piano 7th chords, soft drums)", mode="dorian", tempo=(72, 86),
                  prog=[0, 3, 6, 4], parts=[("pad", ("gm", 4), 0.5, {"seventh": True}),
                                            ("bass", ("gm", 33), 0.55, {"style": "half"}),
                                            ("drums", ("drums",), 0.4, {"style": "lofi"})]),
    "chiptune": dict(about="8-bit game (square lead, chip bass, noise drums)", mode="major", tempo=(124, 150),
                     prog=[0, 5, 3, 4], parts=[("melody", ("synth", "chip", {"cutoff": 4000, "release": 0.03}), 0.4,
                                                {"rhythm": "bouncy"}),
                                               ("bass", ("synth", "chip", {"cutoff": 1200}), 0.45, {"style": "eighth"}),
                                               ("arp", ("synth", "chip", {"cutoff": 2500, "decay": 0.05, "sustain": 0.3}),
                                                0.2, {"step": 0.25}),
                                               ("drums", ("drums",), 0.45, {"style": "chip"})]),
    "silence": dict(about="no music", mode="minor", tempo=(90, 120), prog=[0], parts=[]),
}
RHYTHMS = {"bouncy": [[0, 0.5, 1, 2, 2.5, 3], [0, 1, 1.5, 2, 3], [0, 0.5, 1.5, 2, 3, 3.5]],
           "fanfare": [[0, 0.75, 1, 2], [0, 1, 1.5, 2, 3], [0, 0.5, 1, 1.5, 2]],
           "slow": [[0, 2], [0, 1.5, 3], [0, 3]]}
HIT_KIT = {"default": [("drums", 49, 110), ("timp", 38, 120), ("hit", 48, 100)],
           "cyber": [("boom", 24, 127), ("bell", 84, 90)], "chiptune": [("boom", 36, 127), ("drums", 49, 90)]}


# ---------------------------------------------------------------- time parsing
def parse_time(v, fps):
    """number = seconds, 'f240' = frame, 'b16' = beat (returned as ('b', 16)), '12.5' = seconds."""
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().lower()
    try:
        if s.startswith("f"):
            if not fps:
                raise ProjectError(f"time {v!r} is a frame: give \"fps\" in the cue sheet")
            return float(s[1:]) / float(fps)
        if s.startswith("b"):
            return ("b", float(s[1:]))
        return float(s.rstrip("s"))
    except ValueError:
        raise ProjectError(f"bad time {v!r}: use seconds (12.5), a frame (\"f300\") or a beat (\"b16\")") from None


def load_cue(cue) -> dict:
    if isinstance(cue, str):
        with open(cue, encoding="utf-8") as fh:
            cue = json.load(fh)
    if not isinstance(cue, dict):
        raise ProjectError("cue sheet must be a JSON object")
    c = dict(cue)
    c.setdefault("name", "score")
    c.setdefault("sections", [{"at": 0, "mood": c.get("mood", "calm")}])
    for s in c["sections"]:
        if s.get("mood") not in MOODS:
            raise ProjectError(f"unknown mood {s.get('mood')!r}; choose from {', '.join(MOODS)}")
    if "length" not in c:
        raise ProjectError("cue sheet needs \"length\" (seconds or \"f480\")")
    if c.get("end", "ring") not in ("ring", "cut", "button"):
        raise ProjectError("end must be ring, cut or button")
    try:
        h = float(c.get("humanize", 1.0))
    except (TypeError, ValueError):
        raise ProjectError("humanize must be a number (0 = exact grid, 1 = normal)") from None
    if not 0.0 <= h <= 3.0:
        raise ProjectError("humanize must be 0..3")
    return c


# ---------------------------------------------------------------- tempo
def choose_tempo(times: list[float], lo: float, hi: float, accents: list[float] = ()) -> tuple[float, float]:
    """tempo in lo..hi (0.1 BPM steps) where the cue times land closest to an 8th note.
    -> (tempo, worst error in ms)."""
    best = None
    mid = (lo + hi) / 2
    for bpm in np.arange(lo, hi + 0.001, 0.1):
        half = 30.0 / bpm                                  # sections + accents may land on any 8th note
        errs = [abs(t - round(t / half) * half) for t in list(times) + list(accents)]
        worst = max(errs, default=0.0)
        cost = worst + 0.0004 * abs(bpm - mid)          # small pull to the mood's middle tempo
        if best is None or cost < best[0]:
            best = (cost, round(float(bpm), 1), worst)
    return best[1], round(best[2] * 1000, 1)


# ---------------------------------------------------------------- harmony
def key_of(text: str | None, mode: str) -> tuple[int, list[int], str]:
    if not text:
        return (2 if mode in ("minor", "phrygian", "dorian") else 0), SCALES[mode], mode
    parts = text.replace("-", " ").split()
    root = parts[0][0].upper() + parts[0][1:]
    if root not in ROOTS:
        raise ProjectError(f"bad key {text!r}: like 'D minor', 'C major', 'E dorian'")
    m = parts[1].lower() if len(parts) > 1 else mode
    m = {"min": "minor", "maj": "major", "m": "minor"}.get(m, m)
    if m not in SCALES:
        raise ProjectError(f"bad mode in key {text!r}: {', '.join(SCALES)}")
    return ROOTS[root], SCALES[m], m


def chord(root: int, scale: list[int], deg: int, octave: int = 4, seventh: bool = False) -> list[int]:
    out = []
    for step in ((0, 2, 4, 6) if seventh else (0, 2, 4)):
        i = deg + step
        out.append(12 * (octave + 1) + root + scale[i % 7] + 12 * (i // 7))
    return out


# ---------------------------------------------------------------- parts (each writes notes in beats a..b)
HUMAN_MS = (12.0, 6.0)     # humanize 1.0: timing +-ms (instruments, drums); drums stay tighter
HUMAN_VEL = 7              # +- velocity; plus accents: bar start +6, beat +2, off-beat -3


class Ctx:
    def __init__(self, song: Song, rng: random.Random, root: int, scale: list[int], human: float = 0.0,
                 hrng: random.Random | None = None):
        self.s, self.rng, self.root, self.scale = song, rng, root, scale
        self.human = max(0.0, float(human))                   # 0 = exact grid (machine), 1 = played by people
        self.hrng = hrng or random.Random(0)                  # own stream: humanize never changes the melody

    def _is_drum(self, ch) -> bool:
        return any(c.name == ch and c.bank == 128 for c in self.s.p.channels) or ch.endswith("_taiko")

    def n(self, ch, p, b, ln, vel=90):
        if ln > 0.01 and 0 <= p <= 127:
            if self.human > 0:
                drum = self._is_drum(ch)
                ms = HUMAN_MS[1 if drum else 0] * self.human
                shift = self.hrng.uniform(-ms, ms) / 1000.0 * self.s.tempo / 60.0     # ms -> beats
                pos = b % 4.0
                accent = 6 if pos < 1e-3 else 2 if abs(pos - round(pos)) < 1e-3 else -3
                vel = vel + accent * min(1.0, self.human) + self.hrng.uniform(-HUMAN_VEL, HUMAN_VEL) * self.human
                if not drum:                     # a bit shorter, and never into the next note on the grid:
                    gap = 2 * ms / 1000.0 * self.s.tempo / 60.0                          # (overlap = cut = click)
                    ln = ln * (1 - self.hrng.uniform(0.0, 0.06) * self.human) - (gap if ln > 2 * gap else 0.0)
                b = max(0.0, b + shift) if b > 1e-6 else b                              # beat 0 stays on 0
            self.s.note(ch, int(p), beat=round(b, 4), beats=round(max(0.02, ln), 4), vel=int(max(1, min(127, vel))))


def _bars(a, b, bar=4.0):
    t = a
    while t < b - 1e-6:
        yield t, min(bar, b - t)
        t += bar


def part_pad(c, ch, a, b, prog, kw):
    for i, (t, ln) in enumerate(_bars(a, b)):
        for p in chord(c.root, c.scale, prog[i % len(prog)], 3 if kw.get("low") else 4, kw.get("seventh", False)):
            c.n(ch, p, t, ln, 70)


def part_chords_off(c, ch, a, b, prog, kw):
    for i, (t, ln) in enumerate(_bars(a, b)):
        for off in (1, 3):
            if off < ln:
                for p in chord(c.root, c.scale, prog[i % len(prog)], 4):
                    c.n(ch, p, t + off, 0.4, 65)


def part_bass(c, ch, a, b, prog, kw):
    style = kw.get("style", "half")
    for i, (t, ln) in enumerate(_bars(a, b)):
        ch_notes = chord(c.root, c.scale, prog[i % len(prog)], 2)
        r, fifth = ch_notes[0], ch_notes[2]
        if style == "half":
            seq = [(0, r, 1.9), (2, r if i % 2 else fifth, 1.9)]
        elif style == "oompah":
            seq = [(0, r, 0.5), (2, fifth - 12 if fifth - 12 >= 28 else fifth, 0.5)]
        elif style == "eighth":
            seq = [(x * 0.5, r, 0.45) for x in range(8)]
        elif style == "stalk":
            seq = [(0, r, 0.4), (1, r + 3, 0.4), (2, fifth, 0.4), (3, r + 6, 0.4)]
        elif style == "funk":
            seq = [(0, r, 0.3), (0.75, r, 0.2), (1.5, r + 12, 0.2), (2, r, 0.3), (2.75, fifth, 0.2), (3.5, r + 10, 0.3)]
        else:
            seq = [(0, r, ln)]
        for off, p, d in seq:
            if off < ln:
                c.n(ch, p, t + off, min(d, ln - off), 95 if off == 0 else 80)


def part_arp(c, ch, a, b, prog, kw):
    step = kw.get("step", 0.5)
    for i, (t, ln) in enumerate(_bars(a, b)):
        notes = chord(c.root, c.scale, prog[i % len(prog)], 4)
        notes = notes + [notes[0] + 12, notes[1] + 12] + [notes[2], notes[1]]
        k = 0
        while k * step < ln - 1e-6:
            c.n(ch, notes[k % len(notes)], t + k * step, step * 0.9, 75 if k % 4 else 90)
            k += 1


def part_ostinato(c, ch, a, b, prog, kw):
    step = kw.get("step", 0.5)
    for i, (t, ln) in enumerate(_bars(a, b)):
        r, third, fifth = chord(c.root, c.scale, prog[i % len(prog)], 3)
        pat = [r, fifth, r + 12, fifth] if step >= 0.5 else [r, r, fifth, r, r + 12, r, fifth, r]
        k = 0
        while k * step < ln - 1e-6:
            c.n(ch, pat[k % len(pat)], t + k * step, step * 0.45, 92 if k % 2 == 0 else 72)
            k += 1


def part_pulse(c, ch, a, b, prog, kw):
    for i, (t, ln) in enumerate(_bars(a, b)):
        r = chord(c.root, c.scale, prog[i % len(prog)], 1)[0]
        k = 0
        while k * 0.5 < ln - 1e-6:
            c.n(ch, r, t + k * 0.5, 0.4, 100 if k % 2 == 0 else 80)
            k += 1


def part_ticks(c, ch, a, b, prog, kw):
    k = 0
    top = 12 * 7 + c.root
    while a + k * 0.25 < b - 1e-6:
        c.n(ch, top, a + k * 0.25, 0.08, 60 if k % 4 else 85)
        k += 1


def part_timp(c, ch, a, b, prog, kw):
    for i, (t, ln) in enumerate(_bars(a, b)):
        r = chord(c.root, c.scale, prog[i % len(prog)], 2)[0]
        c.n(ch, r, t, 1.5, 100)
        if kw.get("roll") and i == 0:                       # roll INTO the section (only if there is room)
            for k in range(8):
                if t - 1 + k * 0.125 >= 0:
                    c.n(ch, r, t - 1 + k * 0.125, 0.12, 50 + k * 8)


def part_stabs(c, ch, a, b, prog, kw):
    offs = (0.5, 1.5, 2.5, 3.5) if kw.get("offbeat") else (0, 1.5, 3)
    for i, (t, ln) in enumerate(_bars(a, b)):
        for off in offs:
            if off < ln:
                for p in chord(c.root, c.scale, prog[i % len(prog)], 4):
                    c.n(ch, p, t + off, 0.25, 95)


def part_air(c, ch, a, b, prog, kw):
    for i, (t, ln) in enumerate(_bars(a, b, 8.0)):
        c.n(ch, 12 * 6 + c.root, t, ln, 60)


def part_melody(c, ch, a, b, prog, kw):
    rhythms = RHYTHMS[kw.get("rhythm", "bouncy")]
    motif_r = c.rng.choice(rhythms)
    contour = [c.rng.choice((-1, 0, 1, 2, -2)) for _ in motif_r]
    for i, (t, ln) in enumerate(_bars(a, b)):
        tones = chord(c.root, c.scale, prog[i % len(prog)], 5)
        idx = 0 if i % 2 == 0 else 1
        r = motif_r if i % 4 != 3 else c.rng.choice(rhythms)          # vary every 4th bar
        for k, off in enumerate(r):
            if off >= ln:
                break
            idx = max(0, min(len(tones) - 1, idx + (contour[k % len(contour)] if i % 4 != 3 else c.rng.choice((-1, 1)))))
            nxt = r[k + 1] if k + 1 < len(r) else 4.0
            c.n(ch, tones[idx], t + off, max(0.2, min(nxt - off, ln - off) * 0.85), 92 if off == 0 else 80)


DRUMS = {   # style: list of (beat offset, drum note, velocity) per bar
    "claves": [(1, 75, 70), (3, 75, 70), (3.5, 75, 50)],
    "rock": [(0, 36, 120), (1, 38, 110), (2, 36, 115), (2.5, 36, 100), (3, 38, 110)] + [(x * 0.5, 42, 70) for x in range(8)],
    "light": [(0, 36, 80), (1, 75, 60), (2, 36, 75), (3, 75, 60)],
    "march": [(0, 36, 100), (1, 38, 80), (2, 36, 95), (3, 38, 85), (3.5, 38, 60)],
    "boombap": [(0, 36, 115), (0.75, 36, 80), (1, 38, 110), (2.5, 36, 100), (3, 38, 110)] +
               [(x * 0.5, 42, 65 if x % 2 else 80) for x in range(8)],
    "taiko": [(0, 116, 120), (1.5, 116, 90), (2, 116, 110), (3, 116, 100), (3.5, 116, 80)],
    "lofi": [(0, 36, 80), (1, 37, 70), (2.5, 36, 75), (3, 37, 70)] + [(x * 0.5, 42, 45) for x in range(8)],
    "chip": [(0, 36, 100), (1, 38, 90), (2, 36, 95), (2.5, 36, 80), (3, 38, 90)] + [(x * 0.5, 42, 60) for x in range(8)],
}


def part_drums(c, ch, a, b, prog, kw):
    pat = DRUMS[kw.get("style", "light")]
    for t, ln in _bars(a, b):
        for off, note, vel in pat:
            if off < ln:
                if note == 116:                             # taiko = GM program, played on its own channel
                    continue
                c.n(ch, note, t + off, 0.2, vel)


PARTS = {"pad": part_pad, "chords_off": part_chords_off, "bass": part_bass, "arp": part_arp,
         "ostinato": part_ostinato, "pulse": part_pulse, "ticks": part_ticks, "timp": part_timp,
         "stabs": part_stabs, "air": part_air, "melody": part_melody, "drums": part_drums}


def _channel(song: Song, name: str, spec, vol: float):
    if any(ch.name == name for ch in song.p.channels):
        return
    if spec[0] == "gm":
        song.gm(name, spec[1], vol=vol)
    elif spec[0] == "drums":
        song.drums(name, vol=vol)
    else:
        song.synth(name, spec[1], vol=vol, **spec[2])


# ---------------------------------------------------------------- main
def build(cue) -> tuple[Song, dict]:
    c = load_cue(cue)
    fps = c.get("fps")
    length = parse_time(c["length"], fps)
    secs = []
    for s in c["sections"]:
        secs.append((parse_time(s.get("at", 0), fps), s["mood"]))
    hits = [h if isinstance(h, dict) else {"at": h} for h in c.get("hits", [])]
    hit_t = [(parse_time(h["at"], fps), float(h.get("gap", 0))) for h in hits]
    stops = [(parse_time(s["at"], fps), parse_time(s["to"], fps)) for s in c.get("stops", [])]
    if any(isinstance(x, tuple) for x in [length] + [t for t, _ in secs] + [t for t, _ in hit_t] +
           [t for st in stops for t in st]):
        if not c.get("tempo"):
            raise ProjectError("beat times (\"b16\") need a fixed \"tempo\"")
    first = MOODS[next((m for _, m in secs if m != "silence"), "calm")]
    tempo = float(c.get("tempo") or 0)
    worst = 0.0
    if not tempo and c.get("loop") and not isinstance(length, tuple):
        lo, hi = first["tempo"]                           # loop: whole bars fill the length exactly
        bars = [n for n in range(1, 200) if lo <= n * 240.0 / length <= hi * 1.15]
        if not bars:
            raise ProjectError(f"loop length {length} s can't hold whole bars at {lo}-{hi} BPM")
        n = min(bars, key=lambda n: abs(n * 240.0 / length - (lo + hi) / 2))
        tempo = n * 240.0 / length
    if not tempo:
        key_times = [t for t, _ in secs if t > 0] + [a for a, _ in stops]
        tempo, worst = choose_tempo(key_times, *first["tempo"], accents=[t for t, _ in hit_t])
    song = Song(c["name"], tempo=tempo, fps=fps)

    def to_b(t):
        return t[1] if isinstance(t, tuple) else song.beats(t)

    length_b = to_b(length)
    if c.get("loop"):
        length_b = max(4.0, round(length_b / 4) * 4)               # whole bars, so the loop is in time
    root, scale, mode = key_of(c.get("key"), first["mode"])
    rng = random.Random(zlib.crc32(f"{c['name']}|{c.get('seed', 1)}".encode()))
    hrng = random.Random(zlib.crc32(f"{c['name']}|{c.get('seed', 1)}|human".encode()))
    ctx = Ctx(song, rng, root, scale, human=float(c.get("humanize", 1.0)), hrng=hrng)
    bounds = sorted((to_b(t), m) for t, m in secs)
    for i, (a, mood) in enumerate(bounds):
        b = bounds[i + 1][0] if i + 1 < len(bounds) else length_b
        if b <= a or mood == "silence":
            continue
        spec = MOODS[mood]
        m_scale = SCALES[spec["mode"]] if not c.get("key") else scale
        ctx.scale = m_scale
        for pname, inst, vol, kw in spec["parts"]:
            ch = f"{mood}_{pname}"
            _channel(song, ch, inst, vol)
            PARTS[pname](ctx, ch, a, b, spec["prog"], kw)
            if pname == "drums" and kw.get("style") == "taiko":
                _channel(song, f"{mood}_taiko", ("gm", 116), vol)
                for t, ln in _bars(a, b):
                    for off, note, vel in DRUMS["taiko"]:
                        if off < ln:
                            ctx.n(f"{mood}_taiko", 36 + root, t + off, 0.4, vel)
    for i, (a, mood) in enumerate(bounds):                 # a "silence" section = a stop window
        if mood == "silence":
            z = bounds[i + 1][0] if i + 1 < len(bounds) else length_b
            if z > a:
                stops.append((song.seconds(a), song.seconds(z)))
    # end
    end = c.get("end", "ring")
    last_mood = next((m for _, m in reversed(bounds) if m != "silence"), None)
    if end == "button" and last_mood and not c.get("loop"):
        _channel(song, "end_hit", ("gm", 61), 0.7)
        for p in chord(root, ctx.scale, 0, 4):
            ctx.n("end_hit", p, max(0, length_b - 1.0), 0.6, 115)
    # hits
    kit = HIT_KIT.get(last_mood if last_mood in HIT_KIT else "default", HIT_KIT["default"])
    for t, gap in hit_t:
        hb = song.beats(t)
        if gap > 0:
            stops.append((max(0.0, t - gap), t))
        for nm, p, vel in kit:
            ch = f"hit_{nm}"
            if nm == "drums":
                _channel(song, ch, ("drums",), 0.8)
            elif nm == "timp":
                _channel(song, ch, ("gm", 47), 0.9)
            elif nm == "hit":
                _channel(song, ch, ("gm", 55), 0.6)
            elif nm == "boom":
                _channel(song, ch, ("synth", "thump", {"decay": 0.9}), 1.0)
            else:
                _channel(song, ch, ("synth", "bell", {"ratio": 3.5, "index": 3, "decay": 1.0, "sustain": 0}), 0.5)
            ctx.n(ch, p if nm != "timp" else 36 + root, hb, 1.0, vel)
    # stops: cut every note that sounds inside a stop window (hit accents placed AT the stop end stay)
    win = [(song.beats(a), song.beats(z)) for a, z in stops]
    for ch, notes in song.pat.notes.items():
        if ch.startswith("hit_"):                              # hits always play, even inside a silence
            continue
        keep = []
        for n in notes:
            s0, s1 = n.start, n.start + n.length
            cut = False
            for a, z in win:
                if a - 1e-6 <= s0 < z - 1e-6:
                    cut = True
                    break
                if s0 < a < s1:
                    n.length = round(max(0.02, a - s0), 4)
            if not cut and n.start < length_b:
                n.length = round(min(n.length, length_b - n.start + (8 if end == "ring" else 0)), 4)
                if n.length > 0:
                    keep.append(n)
        song.pat.notes[ch] = keep
    song.end_at(song.seconds(length_b))
    song.fx("master", "compressor", threshold_db=-14, ratio=2.5, attack_ms=10, release_ms=150)
    song.fx("master", "limiter", threshold_db=-1.5, release_ms=100)
    report = {"name": c["name"], "tempo": tempo, "worst_ms": worst, "key": f"{list(ROOTS)[list(ROOTS.values()).index(root)]} {mode}",
              "seconds": round(song.seconds(length_b), 3), "fps": fps, "loop": bool(c.get("loop")), "end": end,
              "sections": [(round(song.seconds(a), 3), m) for a, m in bounds],
              "hits": [round(t, 3) for t, _ in hit_t], "stops": [(round(a, 3), round(z, 3)) for a, z in stops]}
    return song, report


def make(cue, out_dir: str, fmt: str = "wav") -> dict:
    song, rep = build(cue)
    out_dir = os.path.abspath(out_dir)
    song.save(out_dir)
    sr = song.p.sample_rate
    proj = song.project()
    # two layers: the music (silence windows applied) and the hits (always heard, they ring out)
    music = _render_layer(proj, rep, lambda ch: not ch.startswith("hit_"))
    hits = _render_layer(proj, rep, lambda ch: ch.startswith("hit_"))
    if music is not None:
        music = gate_windows(music, sr, rep["stops"])
    layers = [x for x in (music, hits) if x is not None]
    if not layers:
        raise ProjectError("nothing to play: every section is silence and there are no hits")
    n = max(x.shape[1] for x in layers)
    a = np.zeros((2, n), np.float32)
    for x in layers:
        a[:, :x.shape[1]] += x
    pk = float(np.abs(a).max())
    if pk > 0:
        a = a * (10 ** (-1.0 / 20) / pk)                         # peak -1 dB
    wav = os.path.join(out_dir, f"{song.name}.wav")
    write_wav(wav, a, sr)
    r = chk.check_file(wav)
    if rep["loop"]:                     # a loop flows back into its start: a loud last sample is right
        r["problems"] = [x for x in r["problems"] if not x.startswith("ends on a loud")]
    out = export(wav, fmt)
    rep.update(file=out, problems=r["problems"], peak_db=r["peak_db"], rms_db=r["rms_db"])
    with open(os.path.join(out_dir, f"{song.name}_cues.txt"), "w", encoding="utf-8") as fh:
        fh.write(cue_text(rep))
    return rep


def _render_layer(proj, rep: dict, keep) -> np.ndarray | None:
    """render only the channels where keep(name) is true; loop / ring / cut shaping. None = no notes."""
    import copy
    p = copy.deepcopy(proj)
    any_notes = False
    for ch in p.channels:
        ch.mute = ch.mute or not keep(ch.name)
        any_notes = any_notes or (not ch.mute and any(pat.notes.get(ch.name) for pat in p.patterns))
    if not any_notes:
        return None
    sr = p.sample_rate
    n = round(rep["seconds"] * sr)
    if rep["loop"]:
        a = render_project(p, trim=False)
        body = a[:, :n].copy() if a.shape[1] >= n else np.pad(a, ((0, 0), (0, n - a.shape[1])))
        tail = a[:, n:]
        m = min(tail.shape[1], n)
        body[:, :m] += tail[:, :m]                               # the tail wraps to the start: seamless loop
        return body
    if rep["end"] == "ring":
        return render_project(p, trim=True)
    a = render_project(p, exact_seconds=rep["seconds"])
    fade = min(a.shape[1], sr // 50)                             # cut / button: 20 ms fade on the last frame
    a[:, -fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    return a


def gate_windows(a: np.ndarray, sr: int, windows) -> np.ndarray:
    """true silence inside each (start, end) second window: 20 ms fade out before it, 5 ms fade in at its end
    (so ringing notes and reverb really stop, like a record scratch; a hit AT the end still lands on time)."""
    n = a.shape[1]
    g = np.ones(n, np.float32)

    def ramp(lo, hi, v0, v1):                     # fade from v0 to v1 over lo..hi, clipped to the audio
        lo_c, hi_c = max(0, lo), min(n, hi)
        if hi_c > lo_c:
            full = np.linspace(v0, v1, hi - lo, dtype=np.float32)
            g[lo_c:hi_c] = np.minimum(g[lo_c:hi_c], full[lo_c - lo:hi_c - lo])

    for t0, t1 in windows:
        i0, i1 = round(t0 * sr), round(t1 * sr)
        if i1 <= i0 or i0 >= n:
            continue
        ramp(i0 - sr // 50, i0, 1.0, 0.0)          # 20 ms fade out just before the window
        b0 = max(i0, i1 - sr // 200)
        g[max(0, i0):min(n, b0)] = 0               # silence
        ramp(b0, i1, 0.0, 1.0)                     # 5 ms fade back in, ending exactly at the window end
    return a * g


def cue_text(rep: dict) -> str:
    fps = rep.get("fps")

    def when(t):
        return f"{t:7.2f} s" + (f"  frame {round(t * fps):5d}" if fps else "")

    lines = [f"# {rep['name']}: {rep['tempo']} BPM, {rep['key']}, {rep['seconds']} s"
             + (" (game loop)" if rep["loop"] else ""),
             f"hits land within {rep['worst_ms']} ms of the beat grid" if rep["worst_ms"] else "fixed tempo",
             "", "sections:"]
    lines += [f"  {when(t)}  {m}" for t, m in rep["sections"]]
    if rep["hits"]:
        lines += ["hits:"] + [f"  {when(t)}" for t in rep["hits"]]
    if rep["stops"]:
        lines += ["silence:"] + [f"  {when(a)} -> {when(z)}" for a, z in rep["stops"]]
    lines += ["", "Open the .muz.json in muzdaw-ui to change notes, instruments or levels by hand.", ""]
    return "\n".join(lines)


def moods_text() -> str:
    return "\n".join(f"{k:<9} {v['tempo'][0]:>3}-{v['tempo'][1]:<3} BPM  {v['mode']:<8} {v['about']}" for k, v in MOODS.items())
