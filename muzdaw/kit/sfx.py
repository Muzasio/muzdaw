"""Sound-effect recipes built from muzdaw instruments (built-in synths, General MIDI, drum kit, effects).

Every recipe makes a normal muzdaw song (.muz.json) + its WAV: open the song in muzdaw-ui to change it by hand.
3 versions per sound (v1, v2, v3: other instruments / shapes), plus:
  pitch  semitones up (+) or down (-)      speed  0.5 = twice as fast/short, 2 = twice as slow/long
Groups (tags): cartoon, impact, cinematic, ui, game, cyber, machine, foley.

    from muzdaw.kit import sfx
    sfx.names("cyber")                                   # recipe names with this tag
    info = sfx.make("bonk", "out/", v=2, pitch=-2)       # -> {"file": ..., "seconds": ..., "problems": [...]}

Command line: muzdaw sfx list | make NAME.. | all | from-list FILE   (muzdaw sfx -h)
"""
from __future__ import annotations

import os
import random
import zlib
from dataclasses import dataclass, field

from ..model import ProjectError
from . import check as chk
from .song import Song, _read_json, _write_json, export, pitch as to_pitch

RECIPES: dict[str, "Recipe"] = {}
# sounds the user never wants again (build() refuses them, so no video can use them)
BANNED = {("creak", 1): "user 2026-12-14: 'worst, never use again' (synth creak = stretching rubber band); use flop / creep",
          ("creak", 2): "user 2026-12-14: 'worst, never use again' (synth creak = stretching rubber band); use flop / creep"}
TIME_PARAMS = ("attack", "decay", "release", "glide")


@dataclass
class Recipe:
    name: str
    tags: tuple[str, ...]
    about: str
    versions: tuple[str, ...]          # one short line per version
    fn: object = field(repr=False)


def recipe(name: str, tags: str, about: str, versions=("", "", "")):
    def deco(fn):
        RECIPES[name] = Recipe(name, tuple(tags.split()), about, tuple(versions), fn)
        return fn
    return deco


class K:
    """What a recipe gets: one song (1 beat = 1 second), its version, and helpers that apply pitch/speed."""

    def __init__(self, song: Song, v: int, shift: int, speed: float, seed: int):
        self.s, self.v, self.shift, self.speed = song, v, shift, speed
        self.rng = random.Random(seed)
        self._drums: set[str] = set()

    def pick(self, *opts):
        """the option for this version (v1 -> first ...); fewer options = the last one repeats."""
        return opts[min(self.v, len(opts)) - 1]

    def _scale(self, params: dict) -> dict:
        out = dict(params)
        for k in TIME_PARAMS:
            if k in out:
                out[k] = max(0.001, min(10.0 if k != "attack" else 5.0, out[k] * self.speed))
        if "rate" in out:
            out["rate"] = max(0.1, min(40.0, out["rate"] / self.speed))
        return out

    def syn(self, name, kind, vol=0.8, pan=0.0, **params):
        return self.s.synth(name, kind, vol=vol, pan=pan, **self._scale(params))

    def gm(self, name, program, vol=0.8, pan=0.0):
        return self.s.gm(name, program, vol=vol, pan=pan)

    def drums(self, name, vol=0.8, pan=0.0):
        self._drums.add(name)
        return self.s.drums(name, vol=vol, pan=pan)

    def fx(self, target, kind, **params):
        self.s.fx(target, kind, **params)

    def room(self, wet=0.2, size=0.4):
        self.s.room(wet, size)

    def n(self, ch, p, t, length=0.2, vel=100):
        """pitch p (drum note on a drum channel) at t seconds for length seconds, speed/pitch applied."""
        q = to_pitch(p)
        if ch not in self._drums:
            q = max(0, min(127, q + self.shift))
        self.s.note(ch, q, t * self.speed, max(0.005, length * self.speed), vel)

    def jit(self, amount):
        """small random amount in -amount..amount (humanize: the same seed gives the same sound)."""
        return self.rng.uniform(-amount, amount)


def names(tag: str | None = None) -> list[str]:
    return sorted(n for n, r in RECIPES.items() if tag is None or tag in r.tags)


def tags() -> list[str]:
    return sorted({t for r in RECIPES.values() for t in r.tags})


def build(name: str, v: int = 1, pitch: int = 0, speed: float = 1.0, seed: int = 0, song_name: str | None = None
          ) -> Song:
    if name not in RECIPES:
        close = [n for n in RECIPES if n.startswith(name[:3])]
        raise ProjectError(f"no sound recipe {name!r}" + (f" (did you mean {', '.join(close)}?)" if close else
                                                            " (muzdaw sfx list)"))
    if v not in (1, 2, 3):
        raise ProjectError("version must be 1, 2 or 3")
    if (name, v) in BANNED:
        raise ProjectError(f"sound {name} v{v} is BANNED: {BANNED[(name, v)]}")
    if not -36 <= pitch <= 36:
        raise ProjectError("pitch must be -36..36 semitones")
    if not 0.25 <= speed <= 4:
        raise ProjectError("speed must be 0.25..4")
    song = Song(song_name or f"{name}_v{v}", tempo=60.0)
    k = K(song, v, pitch, speed, zlib.crc32(f"{name}|{v}|{seed}".encode()))
    RECIPES[name].fn(k)
    if not song.pat.notes:
        raise ProjectError(f"recipe {name} made no notes")
    first = min(n.start for notes in song.pat.notes.values() for n in notes)
    if first > 0:                      # a sound starts on its frame: no silence before the first note
        for notes in song.pat.notes.values():
            for n in notes:
                n.start = round(n.start - first, 5)
    return song


def make(name: str, out_dir: str, v: int = 1, pitch: int = 0, speed: float = 1.0, seed: int = 0,
         peak_db: float | None = -1.0, fmt: str = "wav", file_name: str | None = None, force: bool = False) -> dict:
    """render one recipe -> out_dir/<file_name or name_vN>.wav (+ .muz.json, + ogg/mp3), checked, in the manifest."""
    song = build(name, v, pitch, speed, seed, file_name)
    wav = song.render(out_dir, trim=True, peak_db=peak_db, force=force)
    r = chk.check_file(wav)
    out = export(wav, fmt)
    entry = {"file": os.path.basename(out), "recipe": name, "v": v, "pitch": pitch, "speed": speed, "seed": seed,
             "seconds": r["seconds"], "tags": list(RECIPES[name].tags), "about": RECIPES[name].about,
             "problems": r["problems"]}
    man_path = os.path.join(out_dir, "sfx_manifest.json")
    man = _read_json(man_path)
    man[song.name] = entry
    _write_json(man_path, man)
    return {**entry, "path": out, "peak_db": r["peak_db"], "rms_db": r["rms_db"], "start_ms": r["start_ms"]}


def parse_list(path: str) -> list[dict]:
    """sound list file: one sound per line, '#' = comment.
         NAME [v=1] [pitch=0] [speed=1] [seed=0] [as=FILE_NAME]
       e.g.  bonk v=2 pitch=-3 as=head_hit"""
    jobs = []
    with open(path, encoding="utf-8") as fh:
        for i, line in enumerate(fh, 1):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            word, *rest = line.split()
            job = {"name": word}
            for kv in rest:
                if "=" not in kv:
                    raise ProjectError(f"{path}:{i}: '{kv}' should be key=value")
                k, val = kv.split("=", 1)
                try:
                    if k in ("v", "pitch", "seed"):
                        job[k] = int(val)
                    elif k == "speed":
                        job[k] = float(val)
                    elif k == "as":
                        job["file_name"] = val
                    else:
                        raise ProjectError(f"{path}:{i}: unknown key {k!r} (v pitch speed seed as)")
                except ValueError:
                    raise ProjectError(f"{path}:{i}: {k}={val} is not a number") from None
            jobs.append(job)
    return jobs


# ============================================================================ CARTOON
@recipe("bonk", "cartoon impact", "Hollow cartoon head hit",
        ("tom + wood block + timpani", "deep thump + clang bell", "coconut: two wood blocks"))
def _bonk(k):
    if k.v == 1:
        k.drums("kit", 1.0); k.gm("timp", 47, 0.8)
        k.n("kit", 41, 0, 0.4, 127); k.n("kit", 77, 0, 0.2, 120); k.n("timp", "G2", 0, 0.6, 110)
    elif k.v == 2:
        k.syn("body", "thump", 1.0, decay=0.35); k.syn("ring", "bell", 0.35, ratio=1.41, index=3, decay=0.4, sustain=0)
        k.n("body", "D3", 0, 0.4, 127); k.n("ring", "A5", 0, 0.4, 90)
    else:
        k.drums("kit", 1.0)
        k.n("kit", 77, 0, 0.15, 127); k.n("kit", 76, 0.09, 0.15, 110)
    k.room(0.12, 0.3)


@recipe("boing", "cartoon", "Spring boing: wobbling tone that fades",
        ("sine spring", "8-bit spring", "jaw harp buzz"))
def _boing(k):
    kind = k.pick("sweep", "chip", "zap")
    k.syn("spring", kind, 0.9, bend=5, glide=0.06, wobble=k.pick(3, 2, 2.5), rate=k.pick(13, 16, 10),
          attack=0.003, decay=0.7, sustain=0, release=0.2, cutoff=2500)
    k.n("spring", k.pick("A3", "A4", "E3"), 0, 0.8, 115)


@recipe("slip", "cartoon", "Slide whistle (banana-peel slip)",
        ("whistle shoots up", "whistle falls down", "breathy whistle up"))
def _slip(k):
    if k.v == 3:
        k.syn("w", "airy", 0.9, q=40, bend=24, glide=0.35, attack=0.02, release=0.08)
    else:
        k.syn("w", "sweep", 0.9, bend=24 if k.v == 1 else -24, glide=0.35, attack=0.02, release=0.08, wobble=0.2,
              rate=6)
    k.n("w", "C5" if k.v != 2 else "C7", 0, 0.42, 110)


@recipe("squeak", "cartoon foley", "Tiny rubber squeak", ("one squeak", "8-bit squeak", "two squeaks"))
def _squeak(k):
    kind = "chip" if k.v == 2 else "sweep"
    k.syn("sq", kind, 0.8, bend=5, glide=0.05, wobble=1, rate=30, attack=0.004, release=0.03, cutoff=4000)
    k.n("sq", "E7", 0, 0.09, 110)
    if k.v == 3:
        k.n("sq", "F#7", 0.13, 0.08, 100)


@recipe("pop", "cartoon ui", "Pop: bubble / cork / plop", ("thump pop", "bubble bloop", "cork"))
def _pop(k):
    if k.v == 1:
        k.syn("p", "thump", 1.0, decay=0.06); k.syn("air", "noise", 0.4, cutoff=6000, decay=0.02, sustain=0)
        k.n("p", "C6", 0, 0.08); k.n("air", "C5", 0, 0.03)
    elif k.v == 2:
        k.syn("p", "sweep", 0.9, bend=14, glide=0.04, decay=0.08, sustain=0, release=0.02); k.n("p", "G4", 0, 0.1)
    else:
        k.syn("p", "airy", 1.0, q=18, bend=12, glide=0.04, decay=0.07, sustain=0); k.n("p", "C6", 0, 0.08)


@recipe("gulp", "cartoon foley", "Cartoon swallow", ("low gulp", "two gulps", "wet gulp"))
def _gulp(k):
    k.syn("g", "sweep", 0.9, bend=-7, glide=0.12, attack=0.01, decay=0.15, sustain=0.3, release=0.05)
    k.syn("click", "thump", 0.5, decay=0.03)
    k.n("g", "A3", 0, 0.16); k.n("click", "C5", 0.12, 0.05)
    if k.v == 2:
        k.n("g", "G3", 0.3, 0.16); k.n("click", "C5", 0.42, 0.05)
    if k.v == 3:
        k.syn("wet", "airy", 0.5, q=10, bend=12, glide=0.03, decay=0.05, sustain=0); k.n("wet", "E5", 0.13, 0.06)


@recipe("scramble", "cartoon", "Legs running in the air 'brrrr'", ("8-bit motor legs", "tom roll", "wood block roll"))
def _scramble(k):
    if k.v == 1:
        k.syn("leg", "chip", 0.6, cutoff=1800, decay=0.03, sustain=0)
        for i in range(24):
            k.n("leg", "C4" if i % 2 else "G3", i * 0.033, 0.03, 100 - i)
    else:
        k.drums("kit", 0.9)
        for i in range(22):
            k.n("kit", (45 if i % 2 else 43) if k.v == 2 else (76 if i % 2 else 77), i * 0.036, 0.04, 110 - i)


@recipe("jump", "cartoon game", "Jump 'bwoop' (rising)", ("8-bit jump", "soft rising sine", "3-note hop"))
def _jump(k):
    if k.v == 3:
        k.syn("j", "chip", 0.6, cutoff=3500, decay=0.06, sustain=0.2)
        for i, p in enumerate(("C5", "E5", "G5")):
            k.n("j", p, i * 0.045, 0.05)
    else:
        k.syn("j", "chip" if k.v == 1 else "sweep", 0.7, bend=12, glide=0.13, cutoff=3000, decay=0.2, sustain=0.2,
              release=0.03)
        k.n("j", "E4", 0, 0.18)


@recipe("fall", "cartoon", "Falling whistle (long drop)", ("whistle down", "whistle + thud at the end", "8-bit drop"))
def _fall(k):
    k.syn("w", "chip" if k.v == 3 else "sweep", 0.8, bend=-24, glide=1.0, attack=0.05, release=0.05, cutoff=3000)
    k.n("w", "E7" if k.v != 3 else "E6", 0, 1.05)
    if k.v == 2:
        k.syn("thud", "thump", 1.0, decay=0.4); k.n("thud", "C2", 1.08, 0.4, 127); k.room(0.1)


@recipe("dizzy", "cartoon", "Dizzy stars circling (tinkly loop, 1.5 s)", ("tinkle bells", "celesta", "music box"))
def _dizzy(k):
    k.gm("bells", k.pick(112, 8, 10), 0.7)
    seq = ("C6", "E6", "G6", "C7", "G6", "E6")
    for i in range(12):
        k.n("bells", seq[i % 6], i * 0.12, 0.2, 90 - i * 3)
    k.room(0.25, 0.5)


@recipe("sparkle", "cartoon ui", "Sparkle / 'ting' (shine, magic)", ("glockenspiel ting", "celesta run", "FM bell ting"))
def _sparkle(k):
    if k.v == 3:
        k.syn("b", "bell", 0.7, ratio=3.5, index=3, decay=0.8, sustain=0); k.n("b", "E7", 0, 0.8)
        k.n("b", "B7", 0.07, 0.7, 80)
    else:
        k.gm("g", 9 if k.v == 1 else 8, 0.8)
        for i, p in enumerate(("E6", "G#6", "B6", "E7") if k.v == 2 else ("B6", "E7")):
            k.n("g", p, i * 0.05, 0.5, 100 - i * 6)
    k.room(0.2, 0.5)


@recipe("splat", "cartoon foley", "Wet splat", ("splat", "big splat", "small splot"))
def _splat(k):
    big = {1: 1.0, 2: 1.6, 3: 0.6}[k.v]
    k.syn("wet", "noise", 0.9, cutoff=1800 / big, decay=0.12 * big, sustain=0, release=0.05)
    k.syn("body", "thump", 0.8, decay=0.12 * big)
    k.syn("drip", "airy", 0.5, q=8, bend=-12, glide=0.1, decay=0.1, sustain=0)
    k.n("wet", "C4", 0, 0.15 * big); k.n("body", "G2", 0, 0.15 * big); k.n("drip", "C6", 0.02, 0.1)


@recipe("tiptoe", "cartoon", "Sneaky tiptoe steps (4 steps)", ("pizzicato", "marimba", "wood block"))
def _tiptoe(k):
    if k.v == 3:
        k.drums("kit", 0.7)
        for i in range(4):
            k.n("kit", 76 if i % 2 else 77, i * 0.32, 0.1, 80)
    else:
        k.gm("pz", 45 if k.v == 1 else 12, 0.8)
        for i, p in enumerate(("E4", "G4", "E4", "B4")):
            k.n("pz", p, i * 0.32, 0.15, 85)


@recipe("wobble", "cartoon", "Jelly wobble", ("sine wobble", "low wobble", "fast wobble"))
def _wobble(k):
    k.syn("w", "sweep", 0.8, wobble=k.pick(4, 6, 3), rate=k.pick(7, 5, 14), attack=0.01, decay=0.6, sustain=0)
    k.n("w", k.pick("C4", "G3", "C5"), 0, 0.7)


@recipe("zip", "cartoon", "Zip away (fast exit)", ("airy zip", "8-bit zip", "zip + pop"))
def _zip(k):
    k.syn("z", "chip" if k.v == 2 else "airy", 0.8, q=6, bend=24, glide=0.15, attack=0.01, decay=0.2, sustain=0,
          cutoff=4000)
    k.n("z", "C5", 0, 0.2)
    if k.v == 3:
        k.syn("p", "thump", 0.8, decay=0.05); k.n("p", "C6", 0.2, 0.06)


@recipe("honk", "cartoon", "Clown horn honk", ("one honk", "two honks", "low honk"))
def _honk(k):
    k.syn("h", "square", 0.5, cutoff=1500, attack=0.01, release=0.05, bend=1, glide=0.1)
    p = "F3" if k.v == 3 else "C4"
    k.n("h", p, 0, 0.18)
    if k.v == 2:
        k.n("h", p, 0.26, 0.2)


@recipe("record_scratch", "cartoon", "Record scratch (everything stops)", ("scratch", "short scratch", "double scratch"))
def _scratch(k):
    k.syn("s", "airy", 1.0, q=3, bend=-19, glide=0.12, attack=0.005, decay=0.15, sustain=0)
    k.syn("buzz", "zap", 0.3, bend=-19, glide=0.12, cutoff=2500, decay=0.15, sustain=0)
    k.n("s", "C6", 0, 0.16); k.n("buzz", "C5", 0, 0.16)
    if k.v != 2:
        k.n("s", "C5", 0.17 if k.v == 3 else 0.15, 0.15); k.n("buzz", "C4", 0.17 if k.v == 3 else 0.15, 0.15)


# ============================================================================ IMPACT / CINEMATIC
@recipe("boom", "impact cinematic", "Big boom (sub + noise)", ("sub boom", "boom + orchestra hit", "sub drop"))
def _boom(k):
    k.syn("sub", "thump", 1.0, decay=1.2); k.syn("air", "noise", 0.8, cutoff=350, decay=0.9, sustain=0, release=0.3)
    k.n("sub", "C1", 0, 1.2, 127); k.n("air", "C3", 0, 1.0, 120)
    if k.v == 2:
        k.gm("hit", 55, 0.8); k.n("hit", "C3", 0, 0.6, 120)
    if k.v == 3:
        k.syn("drop", "sweep", 0.8, bend=-12, glide=0.8, decay=1.0, sustain=0); k.n("drop", "C2", 0, 1.0)
    k.room(0.2, 0.7)


@recipe("hit", "impact game", "Punch / hit", ("punch", "heavy hit", "light slap"))
def _hit(k):
    k.drums("kit", 1.0); k.syn("body", "thump", 0.9, decay=k.pick(0.15, 0.3, 0.06))
    k.syn("snap", "noise", 0.7, cutoff=k.pick(5000, 2500, 9000), decay=0.05, sustain=0)
    k.n("kit", 36 if k.v != 3 else 39, 0, 0.2, 127); k.n("body", k.pick("G2", "C2", "C4"), 0, 0.2, 127)
    k.n("snap", "C5", 0, 0.05)


@recipe("slam", "impact foley", "Door slam / heavy slam", ("door slam", "metal slam", "big slam + room"))
def _slam(k):
    k.syn("body", "thump", 1.0, decay=0.35); k.syn("crack", "noise", 0.8, cutoff=2500, decay=0.08, sustain=0)
    k.n("body", "A1", 0, 0.4, 127); k.n("crack", "C4", 0, 0.08, 120)
    if k.v == 2:
        k.syn("metal", "bell", 0.4, ratio=1.41, index=6, decay=0.6, sustain=0); k.n("metal", "D4", 0, 0.6)
    k.room(k.pick(0.18, 0.2, 0.4), k.pick(0.4, 0.5, 0.8))


@recipe("sting", "cinematic", "Dramatic 'DUN!' (shock, reveal)", ("brass + timpani + hit", "string stab", "synth stab"))
def _sting(k):
    if k.v == 1:
        k.gm("brass", 61, 0.8); k.gm("timp", 47, 0.9); k.gm("hit", 55, 0.6)
        for p in ("C3", "G3", "C4", "Eb4"):
            k.n("brass", p, 0, 1.0, 115)
        k.n("timp", "C2", 0, 1.2, 127); k.n("hit", "C4", 0, 0.5, 110)
    elif k.v == 2:
        k.gm("str", 48, 0.9)
        for p in ("C3", "G3", "C4", "Eb4", "G4"):
            k.n("str", p, 0, 0.8, 120)
        k.syn("sub", "thump", 0.8, decay=0.8); k.n("sub", "C1", 0, 0.8, 127)
    else:
        k.syn("stab", "saw", 0.5, cutoff=2500, decay=0.8, sustain=0.2, release=0.4)
        for p in ("C3", "G3", "C4", "Eb4"):
            k.n("stab", p, 0, 0.9, 120)
        k.syn("sub", "thump", 0.9, decay=0.9); k.n("sub", "C1", 0, 0.9, 127)
    k.room(0.3, 0.8)


@recipe("riser", "cinematic", "Suspense riser (2 s swell up)", ("air riser", "string tremolo climb", "synth riser"))
def _riser(k):
    if k.v == 1:
        k.syn("air", "airy", 0.9, q=4, bend=24, glide=2.0, attack=1.8, release=0.1)
        k.syn("tone", "sweep", 0.4, bend=12, glide=2.0, attack=1.8, release=0.1)
        k.n("air", "C5", 0, 2.0); k.n("tone", "C4", 0, 2.0)
    elif k.v == 2:
        k.gm("trem", 44, 0.8); k.gm("timp", 47, 0.6)
        for i in range(8):
            k.n("trem", 55 + i, i * 0.25, 0.27, 60 + i * 8); k.n("trem", 62 + i, i * 0.25, 0.27, 55 + i * 8)
        for i in range(20):
            k.n("timp", "C2", i * 0.1, 0.1, 40 + i * 4)
    else:
        k.syn("saw", "zap", 0.6, bend=24, glide=2.0, attack=1.8, release=0.1, cutoff=3000)
        k.n("saw", "C3", 0, 2.0); k.n("saw", "G3", 0, 2.0)
    k.room(0.25, 0.7)


@recipe("downer", "cinematic", "Down-lifter (2 s fall, after a hit)", ("air fall", "synth fall", "sub fall"))
def _downer(k):
    kind = k.pick("airy", "zap", "sweep")
    k.syn("d", kind, 0.8, q=4, bend=-24, glide=1.8, attack=0.01, decay=2.0, sustain=0, cutoff=3000)
    k.n("d", k.pick("C6", "C4", "C3"), 0, 2.0)
    k.room(0.25, 0.7)


@recipe("whoosh", "cinematic cartoon impact", "Air whoosh (something flies past)",
        ("rising whoosh", "falling whoosh", "short swish"))
def _whoosh(k):
    ln = 0.18 if k.v == 3 else 0.45
    k.syn("air", "airy", 0.9, q=k.pick(3, 3, 2), bend=k.pick(9, -12, 7), glide=ln * 0.8, attack=ln * 0.45,
          release=ln * 0.5)
    k.n("air", k.pick("C5", "C6", "E5"), 0, ln * 0.55)


@recipe("heartbeat", "cinematic", "One heartbeat 'lub-dub'", ("sub thumps", "kick drum", "timpani"))
def _heartbeat(k):
    if k.v == 1:
        k.syn("h", "thump", 1.0, decay=0.18); k.n("h", "C2", 0, 0.15, 127); k.n("h", "C2", 0.2, 0.12, 95)
    elif k.v == 2:
        k.drums("kit", 1.0); k.n("kit", 36, 0, 0.2, 127); k.n("kit", 35, 0.2, 0.2, 95)
    else:
        k.gm("t", 47, 1.0); k.n("t", "C2", 0, 0.3, 120); k.n("t", "C2", 0.2, 0.3, 90)
    k.fx(k.s.p.channels[0].name, "lowpass", cutoff_frequency_hz=900)       # chest-deep, no click on top


@recipe("ring", "cinematic", "Ear ringing after a shock (3 s)", ("pure ring", "wavering ring", "low ring"))
def _ring(k):
    k.syn("r", "sweep", 0.35, attack=0.3, decay=3.0, sustain=0, release=0.5, wobble=0.15 if k.v == 2 else 0, rate=4)
    k.n("r", k.pick("B7", "A7", "E7"), 0, 3.0)


@recipe("braam", "cinematic", "Deep trailer 'BRAAM' (2 s)", ("brass braam", "distorted synth", "both"))
def _braam(k):
    if k.v in (1, 3):
        k.gm("brass", 61, 0.9)
        for p in ("C2", "G2", "C3"):
            k.n("brass", p, 0, 2.0, 120)
    if k.v in (2, 3):
        k.syn("syn", "bass", 0.8, cutoff=1200, attack=0.05, release=0.5); k.fx("syn", "distortion", drive_db=18)
        k.n("syn", "C2", 0, 2.0, 120); k.n("syn", "C3", 0, 2.0, 100)
    k.syn("sub", "thump", 0.8, decay=1.5); k.n("sub", "C1", 0, 1.5, 127)
    k.room(0.3, 0.9)


@recipe("drone", "cinematic", "Tension drone (4 s, loopable bed)", ("dark pad", "low strings", "airy drone"))
def _drone(k):
    if k.v == 1:
        k.syn("pad", "pad", 0.7, cutoff=900); k.n("pad", "C2", 0, 4.0); k.n("pad", "Db3", 0, 4.0, 70)
    elif k.v == 2:
        k.gm("str", 48, 0.8); k.n("str", "C2", 0, 4.0, 90); k.n("str", "G2", 0, 4.0, 70)
    else:
        k.syn("air", "airy", 0.8, q=12, attack=1.0, release=1.0, wobble=0.1, rate=0.3); k.n("air", "C4", 0, 4.0)
        k.syn("sub", "sine", 0.5, attack=1.0, release=1.0); k.n("sub", "C2", 0, 4.0)
    k.room(0.3, 0.8)


@recipe("reverse_cymbal", "cinematic", "Reverse cymbal swell (into a hit)", ("1 s", "2 s", "0.5 s"))
def _revcym(k):
    k.gm("rc", 119, 0.9)
    k.n("rc", "C4", 0, k.pick(1.0, 2.0, 0.5))


@recipe("shatter", "impact foley", "Glass shatter", ("glass", "small glass", "big glass + thump"))
def _shatter(k):
    k.syn("glass", "bell", 0.35, ratio=3.7, index=5, decay=0.5, sustain=0)
    k.syn("crash", "noise", 0.6, cutoff=9000, decay=0.25, sustain=0)
    k.fx("crash", "highpass", cutoff_frequency_hz=2500)
    count = k.pick(14, 7, 22)
    for i in range(count):
        k.n("glass", 84 + k.rng.randint(0, 20), abs(k.jit(0.25)) + i * 0.01, 0.18, 60 + k.rng.randint(0, 50))
    k.n("crash", "C5", 0, 0.3, 120)
    if k.v == 3:
        k.syn("b", "thump", 0.8, decay=0.3); k.n("b", "C2", 0, 0.3)
    k.room(0.2, 0.5)


# ============================================================================ UI / GAME
@recipe("click", "ui foley", "UI click / small button", ("soft tick", "wood click", "rim click"))
def _click(k):
    if k.v == 1:
        k.syn("c", "thump", 0.9, decay=0.015); k.n("c", "C7", 0, 0.02)
        k.syn("t", "noise", 0.3, cutoff=8000, decay=0.008, sustain=0); k.n("t", "C5", 0, 0.01)
    else:
        k.drums("kit", 0.9); k.n("kit", 76 if k.v == 2 else 37, 0, 0.05, 110)


@recipe("beep", "ui cyber", "Short beep", ("mid beep", "low beep", "high beep"))
def _beep(k):
    k.syn("b", "square", 0.4, cutoff=6000, attack=0.003, release=0.02)
    k.n("b", k.pick("A5", "E5", "C6"), 0, 0.12)


@recipe("boop", "ui cartoon", "Friendly 'boop' (bends down)", ("sine", "8-bit", "soft bell"))
def _boop(k):
    kind = k.pick("sweep", "chip", "bell")
    k.syn("b", kind, 0.7, bend=-5, glide=0.1, decay=0.2, sustain=0.2, release=0.05, ratio=2, index=1, cutoff=2500)
    k.n("b", "E5", 0, 0.18)


@recipe("select", "ui game", "Menu select (two quick notes up)", ("8-bit", "sine", "bell"))
def _select(k):
    k.syn("s", k.pick("chip", "sweep", "bell"), 0.6, cutoff=4000, decay=0.08, sustain=0.3, ratio=2, index=1)
    k.n("s", "E6", 0, 0.05); k.n("s", "B6", 0.055, 0.08)


@recipe("hover", "ui", "Menu hover / move (tiny blip)", ("sine blip", "8-bit blip", "tick"))
def _hover(k):
    k.syn("h", k.pick("sweep", "chip", "thump"), 0.5, decay=0.03, sustain=0, cutoff=3000)
    k.n("h", "A6", 0, 0.035)


@recipe("confirm", "ui game", "Confirm / OK (3 notes up)", ("bells", "8-bit", "soft sine"))
def _confirm(k):
    k.syn("c", k.pick("bell", "chip", "sweep"), 0.6, ratio=2, index=1.5, decay=0.25, sustain=0.2, cutoff=4000)
    for i, p in enumerate(("C6", "E6", "G6")):
        k.n("c", p, i * 0.07, 0.18 if i == 2 else 0.08)
    k.room(0.15)


@recipe("error", "ui game cyber", "Error / wrong (buzzy 'nuh-uh')", ("two low beeps", "buzzer", "falling 8-bit"))
def _error(k):
    if k.v == 2:
        k.syn("e", "zap", 0.6, cutoff=1800, wobble=0.3, rate=30); k.n("e", "A2", 0, 0.45)
    elif k.v == 3:
        k.syn("e", "chip", 0.6, bend=-7, glide=0.25, cutoff=2500); k.n("e", "E4", 0, 0.3)
    else:
        k.syn("e", "square", 0.5, cutoff=2000, release=0.02); k.n("e", "D4", 0, 0.12); k.n("e", "A3", 0.15, 0.2)


@recipe("coin", "game", "Coin / point pickup", ("8-bit two-note", "bell two-note", "sparkly"))
def _coin(k):
    k.syn("c", k.pick("chip", "bell", "chip"), 0.55, cutoff=5000, decay=0.4, sustain=0.1, ratio=3, index=1.5)
    k.n("c", "G5", 0, 0.06); k.n("c", "D6", 0.065, 0.35)
    if k.v == 3:
        k.gm("g", 9, 0.4); k.n("g", "D7", 0.07, 0.3)


@recipe("pickup", "game", "Item pickup (quick arpeggio up)", ("8-bit", "bells", "pluck"))
def _pickup(k):
    k.syn("p", k.pick("chip", "bell", "pluck"), 0.6, cutoff=4500, decay=0.08, sustain=0.3, ratio=2, index=1)
    for i, p in enumerate(("C5", "E5", "G5", "C6")):
        k.n("p", p, i * 0.04, 0.06 if i < 3 else 0.15)


@recipe("powerup", "game", "Power-up (rising 0.8 s)", ("8-bit arpeggio climb", "wobbly rise", "bell climb"))
def _powerup(k):
    if k.v == 2:
        k.syn("p", "sweep", 0.7, bend=24, glide=0.8, wobble=1.5, rate=18); k.n("p", "C4", 0, 0.85)
    else:
        k.syn("p", "chip" if k.v == 1 else "bell", 0.55, cutoff=4500, decay=0.06, sustain=0.4, ratio=2, index=1)
        for i in range(12):
            k.n("p", 60 + (i // 3) * 5 + (0, 4, 7)[i % 3], i * 0.06, 0.06)


@recipe("powerdown", "game", "Power-down / shrink (falling)", ("8-bit fall", "wobbly fall", "sad bell fall"))
def _powerdown(k):
    if k.v == 2:
        k.syn("p", "sweep", 0.7, bend=-24, glide=0.8, wobble=1.5, rate=14); k.n("p", "C6", 0, 0.85)
    else:
        k.syn("p", "chip" if k.v == 1 else "bell", 0.55, cutoff=4000, decay=0.06, sustain=0.4, ratio=2, index=1)
        for i in range(10):
            k.n("p", 84 - i * 3, i * 0.07, 0.07)


@recipe("laser", "game cyber", "Laser shot 'pew'", ("saw pew", "sine pew", "8-bit pew"))
def _laser(k):
    k.syn("l", k.pick("zap", "sweep", "chip"), 0.7, bend=-30, glide=0.18, decay=0.2, sustain=0, cutoff=7000)
    k.n("l", "C7", 0, 0.2)


@recipe("explosion", "game impact", "Explosion", ("big noise + sub", "8-bit (bit-crushed)", "far explosion"))
def _explosion(k):
    k.syn("n", "noise", 1.0, cutoff=k.pick(1500, 3000, 600), decay=1.0, sustain=0, release=0.3)
    k.syn("sub", "thump", 1.0, decay=0.9)
    k.n("n", "C3", 0, 1.0, 127); k.n("sub", "C1", 0, 0.9, 127)
    if k.v == 2:
        k.fx("n", "bitcrush", bit_depth=5)
    k.room(k.pick(0.2, 0.1, 0.45), 0.8)


@recipe("hurt", "game", "Player hurt / damage", ("8-bit ouch", "wobbly drop", "hit + buzz"))
def _hurt(k):
    if k.v == 3:
        k.syn("b", "thump", 0.8, decay=0.1); k.n("b", "G3", 0, 0.1)
        k.syn("z", "zap", 0.5, bend=-5, glide=0.15, cutoff=2000, wobble=1, rate=25); k.n("z", "C4", 0, 0.2)
    else:
        k.syn("h", "chip" if k.v == 1 else "sweep", 0.6, bend=-9, glide=0.2, wobble=1.5, rate=20, cutoff=3000)
        k.n("h", "A5", 0, 0.22)


@recipe("level_up", "game", "Level up fanfare (1.2 s)", ("8-bit fanfare", "bells + strings", "brass fanfare"))
def _levelup(k):
    if k.v == 1:
        k.syn("a", "chip", 0.5, cutoff=4500, decay=0.1, sustain=0.5)
        for i, p in enumerate(("C5", "E5", "G5", "C6")):
            k.n("a", p, i * 0.09, 0.08)
        for p in ("C5", "E5", "G5", "C6"):
            k.n("a", p, 0.4, 0.7, 90)
    else:
        k.gm("lead", 9 if k.v == 2 else 61, 0.8); k.gm("pad", 48 if k.v == 2 else 60, 0.6)
        for i, p in enumerate(("C5", "E5", "G5", "C6")):
            k.n("lead", p, i * 0.1, 0.12)
        for p in ("C4", "E4", "G4", "C5"):
            k.n("pad", p, 0.4, 0.8, 90)
    k.room(0.2, 0.5)


@recipe("win", "game ui cartoon", "Cheerful win jingle (4 notes up + sparkle)", ("glockenspiel", "xylophone", "music box"))
def _win(k):
    k.gm("m", k.pick(9, 13, 10), 0.8)
    for i, p in enumerate(("C6", "E6", "G6", "C7")):
        k.n("m", p, i * 0.11, 0.3 if i < 3 else 0.7, 100)
    k.gm("sp", 112, 0.4); k.n("sp", "E7", 0.45, 0.4, 70)
    k.room(0.2, 0.5)


@recipe("lose", "game cartoon", "Sad 'wah-wah-wah-waaah' (fail)", ("trombone", "8-bit", "tuba-ish brass"))
def _lose(k):
    if k.v == 2:
        k.syn("t", "chip", 0.5, cutoff=2000, wobble=0, attack=0.02)
        for i, p in enumerate(("G4", "F#4", "F4")):
            k.n("t", p, i * 0.35, 0.3)
        k.syn("t2", "chip", 0.5, cutoff=2000, wobble=0.6, rate=7); k.n("t2", "E4", 1.05, 1.0)
    else:
        k.gm("t", 57 if k.v == 1 else 58, 0.9)
        for i, p in enumerate(("G3", "F#3", "F3", "E3")):
            k.n("t", p, i * 0.38, 0.34 if i < 3 else 1.0, 100)


@recipe("notify", "ui cyber", "Notification (two soft notes)", ("bell", "marimba", "sine"))
def _notify(k):
    if k.v == 2:
        k.gm("m", 12, 0.8)
    else:
        k.syn("m", "bell" if k.v == 1 else "sweep", 0.6, ratio=2, index=1.2, decay=0.4, sustain=0)
    k.n("m", "E6", 0, 0.2); k.n("m", "B6", 0.12, 0.35)
    k.room(0.15)


@recipe("tick", "ui cartoon", "Clock / timer tick", ("wood block", "claves", "rim"))
def _tick(k):
    k.drums("kit", 0.9)
    k.n("kit", k.pick(76, 75, 37), 0, 0.05, 110)


@recipe("ding", "ui game cartoon", "'Correct!' DING (two bell notes up)", ("tubular bells + glock", "vibraphone", "celesta"))
def _ding(k):
    k.gm("b", k.pick(14, 11, 8), 0.9)
    k.n("b", "E5", 0, 0.6); k.n("b", "B5", 0.18, 1.2)
    if k.v == 1:
        k.gm("g", 9, 0.5); k.n("g", "B6", 0.18, 0.8, 80)
    k.room(0.25, 0.6)


@recipe("blips", "cyber cartoon game", "Robot 'talk' (quick tones, no words, 1 s)", ("square", "saw", "low + slow"))
def _blips(k):
    k.syn("r", k.pick("chip", "zap", "chip"), 0.5, cutoff=3500, attack=0.003, release=0.02)
    step = 0.07 if k.v != 3 else 0.11
    base = 72 if k.v != 3 else 60
    for i in range(int(1.0 / step)):
        if k.rng.random() < 0.82:
            k.n("r", base + k.rng.choice((0, 2, 3, 5, 7, 10, 12)), i * step, step * 0.8)


# ============================================================================ CYBER
@recipe("glitch", "cyber", "Digital glitch burst", ("bit-crushed burst", "stutter", "data tear"))
def _glitch(k):
    k.syn("g", "chip", 0.6, cutoff=8000); k.syn("n", "noise", 0.5, cutoff=12000, decay=0.03, sustain=0)
    k.fx("g", "bitcrush", bit_depth=k.pick(4, 6, 3))
    t = 0.0
    while t < k.pick(0.5, 0.6, 0.4):
        ln = k.rng.choice((0.015, 0.03, 0.045)) if k.v != 2 else 0.04
        k.n("g", k.rng.randint(60, 100) if k.v != 2 else 84, t, ln)
        if k.rng.random() < 0.5:
            k.n("n", "C5", t, ln * 0.7)
        t += ln + (k.rng.choice((0.0, 0.02, 0.05)) if k.v != 2 else 0.02)


@recipe("data_burst", "cyber", "Computer processing (fast data chirps, 0.8 s)", ("high chirps", "low chirps", "bell chirps"))
def _data(k):
    k.syn("d", "bell" if k.v == 3 else "chip", 0.4, cutoff=6000, decay=0.03, sustain=0.2, ratio=3, index=1)
    base = (84, 64, 84)[k.v - 1]
    for i in range(32):
        k.n("d", base + k.rng.randint(0, 14), i * 0.025, 0.02, 70 + k.rng.randint(0, 40))


@recipe("typing", "cyber foley", "Keyboard typing (2 s)", ("clicky keys", "soft keys", "fast hacker typing"))
def _typing(k):
    k.syn("key", "thump", 0.8, decay=0.012); k.syn("clk", "noise", 0.4, cutoff=7000, decay=0.006, sustain=0)
    t, end = 0.0, 2.0
    gap = (0.11, 0.14, 0.07)[k.v - 1]
    while t < end:
        k.n("key", k.rng.choice(("G6", "A6", "C7", "D7")), t, 0.015, 80 + k.rng.randint(0, 40))
        if k.v != 2:
            k.n("clk", "C5", t, 0.008, 90)
        t += gap * k.rng.uniform(0.5, 1.6) + (0.25 if k.rng.random() < 0.08 else 0)
    if k.v == 2:
        k.fx("key", "lowpass", cutoff_frequency_hz=3000)


@recipe("scan", "cyber", "Scanner sweep (1.5 s)", ("sine sweep + beeps", "airy scan", "radar ping"))
def _scan(k):
    if k.v == 3:
        k.syn("p", "bell", 0.6, ratio=1, index=0.5, decay=1.2, sustain=0); k.n("p", "A6", 0, 1.2)
        k.fx("p", "delay", delay_seconds=0.3, feedback=0.4, mix=0.35)
        return
    k.syn("s", "sweep" if k.v == 1 else "airy", 0.5, q=20, bend=12, glide=1.2, attack=0.1, release=0.2)
    k.n("s", "C5", 0, 1.3)
    if k.v == 1:
        k.syn("b", "square", 0.25, cutoff=5000); [k.n("b", "C7", i * 0.3, 0.04) for i in range(5)]


@recipe("alarm", "cyber cinematic", "Alarm / siren (2 s)", ("two-tone alarm", "siren sweep", "fast warning beeps"))
def _alarm(k):
    if k.v == 2:
        k.syn("s", "zap", 0.5, wobble=5, rate=1.5, cutoff=2500, attack=0.05, release=0.1); k.n("s", "A4", 0, 2.0)
    elif k.v == 3:
        k.syn("s", "square", 0.4, cutoff=4000)
        for i in range(10):
            k.n("s", "A5", i * 0.2, 0.1)
    else:
        k.syn("s", "square", 0.4, cutoff=3000)
        for i in range(4):
            k.n("s", "E5", i * 0.5, 0.25); k.n("s", "B4", i * 0.5 + 0.25, 0.25)


@recipe("access_granted", "cyber ui", "Access granted (bright 3 notes + shimmer)", ("bells", "synth", "soft sine"))
def _granted(k):
    k.syn("a", k.pick("bell", "chip", "sweep"), 0.6, ratio=2, index=1.5, decay=0.4, sustain=0.3, cutoff=4500)
    for i, p in enumerate(("G5", "C6", "E6")):
        k.n("a", p, i * 0.08, 0.12 if i < 2 else 0.5)
    k.syn("pad", "pad", 0.3, cutoff=3000); k.n("pad", "C5", 0.16, 0.6, 70); k.n("pad", "G5", 0.16, 0.6, 60)
    k.room(0.2, 0.5)


@recipe("access_denied", "cyber ui", "Access denied (low double buzz)", ("buzzer", "square", "distorted"))
def _denied(k):
    k.syn("d", k.pick("zap", "square", "zap"), 0.55, cutoff=1500, release=0.02)
    if k.v == 3:
        k.fx("d", "distortion", drive_db=15)
    k.n("d", "D3", 0, 0.16); k.n("d", "D3", 0.22, 0.3)


@recipe("power_on", "cyber machine", "Power on (hum rises + click)", ("sine rise", "synth rise", "old CRT"))
def _poweron(k):
    k.syn("c", "thump", 0.8, decay=0.03); k.n("c", "C6", 0, 0.03)
    k.syn("r", k.pick("sweep", "zap", "sweep"), 0.5, bend=24, glide=0.9, attack=0.2, release=0.2, cutoff=2500)
    k.n("r", "C3", 0.03, 1.0)
    if k.v == 3:
        k.syn("w", "sweep", 0.12, attack=0.3); k.n("w", "C#8", 0.05, 1.0)


@recipe("power_off", "cyber machine", "Power off (falls away)", ("sine fall", "synth fall", "CRT off + pop"))
def _poweroff(k):
    k.syn("r", k.pick("sweep", "zap", "sweep"), 0.5, bend=-24, glide=0.8, decay=0.9, sustain=0, cutoff=2500)
    k.n("r", "C5", 0, 0.9)
    if k.v == 3:
        k.syn("p", "thump", 0.7, decay=0.04); k.n("p", "C6", 0, 0.04)


@recipe("bzzt", "cyber machine", "Broken light / electric 'bzzt'", ("buzz + crackle", "short zap", "long flicker"))
def _bzzt(k):
    k.syn("b", "zap", 0.6, cutoff=3500, wobble=0.5, rate=40); k.fx("b", "distortion", drive_db=12)
    k.syn("c", "noise", 0.4, cutoff=9000, decay=0.01, sustain=0)
    total = k.pick(0.5, 0.2, 1.2)
    t = 0.0
    while t < total:
        ln = k.rng.uniform(0.03, 0.12)
        k.n("b", "A1", t, ln, 90 + k.rng.randint(0, 30))
        k.n("c", "C5", t, 0.01)
        t += ln + k.rng.uniform(0.0, 0.1)


@recipe("hum", "cyber machine", "Room / machine hum (6 s bed)", ("server room", "fridge", "electrical 60 Hz"))
def _hum(k):
    k.syn("h", "sine", 0.6, attack=0.5, release=0.5); k.n("h", k.pick("B1", "E2", "B1"), 0, 6.0, 80)
    k.syn("air", "noise", 0.3, cutoff=k.pick(600, 300, 400), attack=0.5, release=0.5); k.n("air", "C4", 0, 6.0, 70)
    if k.v == 3:
        k.syn("buzz", "zap", 0.12, cutoff=800, attack=0.5, release=0.5); k.n("buzz", "B2", 0, 6.0, 70)


# ============================================================================ NATURE (night / morning ambience)
@recipe("cricket", "nature ambience", "Night crickets (chirp trains, 4 s, loops)", ("one cricket", "two crickets", "far field"))
def _cricket(k):
    # one chirp = 3-4 very short high pulses; trains every ~0.5-0.7 s (2026-12-12, Just One More night room)
    k.syn("c", "bell", 0.35 if k.v != 3 else 0.18, ratio=1.0, index=0.3, attack=0.001, decay=0.012, sustain=0, release=0.01)
    voices = [(0.0, "C8" if k.v != 3 else "A7")] + ([(0.27, "A#7")] if k.v == 2 else [])
    for off, note in voices:
        t = off
        while t < 3.8:
            for i in range(k.rng.choice((3, 4))):
                k.n("c", note, t + i * 0.022, 0.012, 70 + k.rng.randint(-10, 10))
            t += 0.55 + k.jit(0.08)
    k.room(0.35 if k.v == 3 else 0.15, 0.7)


@recipe("birds", "nature ambience", "Morning birds (tweets, 4 s)", ("GM bird tweet", "robin whistles", "many far birds"))
def _birds(k):
    if k.v == 1:
        k.gm("b", 123, 0.6)                                     # General MIDI 124 = Bird Tweet
        t = 0.1
        while t < 3.6:
            k.n("b", k.rng.choice(("C6", "E6", "G6")), t, 0.3, 80); t += 0.5 + k.jit(0.2)
        k.room(0.25, 0.6)
        return
    k.syn("w", "bell", 0.4 if k.v == 2 else 0.22, ratio=1.0, index=0.6, attack=0.006, decay=0.09, sustain=0, release=0.06)   # sweep synth clicked on fast notes
    t = 0.05
    while t < 3.7:
        base = k.rng.choice((84, 86, 88, 91))
        for i in range(k.rng.choice((2, 3, 5))):                 # a phrase of quick whistles
            k.n("w", base + k.rng.choice((0, 3, 5, 7, -2)), t, 0.06, 75 + k.rng.randint(-15, 10)); t += 0.08
        t += (0.45 if k.v == 2 else 0.18) + k.jit(0.15)
    k.room(0.2 if k.v == 2 else 0.4, 0.6 if k.v == 2 else 0.8)


# ============================================================================ MACHINES / FOLEY
@recipe("motor", "machine", "Small motor whirr (2 s)", ("buzzy motor", "smooth motor", "motor + gear ticks"))
def _motor(k):
    k.syn("m", "zap" if k.v != 2 else "sweep", 0.5, cutoff=1200, wobble=0.4, rate=30, attack=0.15, release=0.2,
          bend=3, glide=0.3)
    k.n("m", "E2" if k.v != 2 else "E3", 0, 2.0)
    if k.v == 3:
        k.drums("kit", 0.4)
        for i in range(12):
            k.n("kit", 75, 0.1 + i * 0.15, 0.03, 60)


@recipe("door_hiss", "machine cyber", "Sci-fi sliding door 'pssshh-tunk'", ("hiss + stop", "fast hiss", "heavy door"))
def _doorhiss(k):
    ln = k.pick(0.7, 0.4, 1.0)
    k.syn("air", "airy", 0.9, q=1.5, bend=-12, glide=ln, attack=0.02, decay=ln, sustain=0)
    k.syn("stop", "thump", 0.8, decay=0.12)
    k.n("air", "C7", 0, ln); k.n("stop", "A2" if k.v != 3 else "E2", ln * 0.9, 0.15)
    k.room(0.15, 0.4)


@recipe("clunk", "machine foley", "Heavy mechanical clunk (latch, lock)", ("metal clunk", "lock click", "big latch"))
def _clunk(k):
    k.syn("b", "thump", 1.0, decay=k.pick(0.2, 0.08, 0.35)); k.n("b", k.pick("E2", "C4", "C2"), 0, 0.3)
    k.syn("m", "bell", 0.4, ratio=1.41, index=6, decay=0.25, sustain=0); k.n("m", k.pick("D4", "A5", "A3"), 0, 0.3)
    k.room(0.12, 0.4)


@recipe("creak", "machine foley", "Creak (door, floor, heavy thing leaning)", ("door creak", "floor creak", "long metal groan"))
def _creak(k):
    ln = k.pick(1.0, 0.5, 1.8)
    k.syn("c", "zap", 0.5, cutoff=1800, wobble=k.pick(0.8, 0.5, 0.4), rate=k.pick(25, 35, 18), bend=k.pick(5, 3, 7),
          glide=ln, attack=0.08, release=0.1)
    k.fx("c", "eq-peak", cutoff_frequency_hz=900, gain_db=8, q=2)
    k.n("c", k.pick("C3", "G3", "A2"), 0, ln)


@recipe("knock", "foley", "Knock on a door (knock-knock)", ("wood door x2", "glass tap x1", "loud x3"))
def _knock(k):
    if k.v == 2:
        k.syn("g", "bell", 0.5, ratio=2.7, index=1, decay=0.15, sustain=0); k.syn("t", "thump", 0.8, decay=0.03)
        k.n("g", "E6", 0, 0.15); k.n("t", "C5", 0, 0.04)
        return
    k.syn("w", "thump", 1.0, decay=0.07); k.drums("kit", 0.6)
    for i in range(2 if k.v == 1 else 3):
        k.n("w", "A3", i * 0.18, 0.08, 120); k.n("kit", 77, i * 0.18, 0.05, 90)
    k.room(0.15, 0.4)


@recipe("click_big", "foley cartoon", "Big button CLICK ('kla-CHUNK')", ("plastic", "metal", "soft"))
def _clickbig(k):
    k.syn("snap", "thump", 0.9, decay=0.02); k.n("snap", "C6", 0, 0.03)
    k.syn("body", "thump", 1.0, decay=0.12); k.n("body", k.pick("C3", "G2", "E3"), 0.03, 0.12)
    if k.v == 2:
        k.syn("m", "bell", 0.3, ratio=1.41, index=4, decay=0.2, sustain=0); k.n("m", "A5", 0.03, 0.2)


@recipe("step", "foley game", "Footstep", ("hard floor", "soft / carpet", "heel-toe"))
def _step(k):
    cut = k.pick(2500, 700, 2500)
    k.syn("b", "thump", 0.9, decay=0.06); k.syn("s", "noise", 0.5, cutoff=cut, decay=0.04, sustain=0)
    k.n("b", "A2", 0, 0.06, 110 + int(k.jit(10))); k.n("s", "C5", 0, 0.05)
    if k.v == 3:
        k.n("b", "D3", 0.06, 0.04, 80); k.n("s", "C5", 0.06, 0.03, 80)


@recipe("water_drop", "foley cartoon", "Water drop 'bloop'", ("one drop", "low drop", "three drops"))
def _drop(k):
    k.syn("d", "sweep", 0.7, bend=12, glide=0.03, decay=0.08, sustain=0)
    for i in range(3 if k.v == 3 else 1):
        k.n("d", k.pick("C6", "G5", "C6") if i == 0 else ("A5", "E6")[i - 1], i * 0.22, 0.09)
    k.room(0.25, 0.5)


@recipe("bubbles", "foley cartoon", "Bubbles (1 s)", ("many small", "few big", "fizzy"))
def _bubbles(k):
    k.syn("d", "sweep", 0.5, bend=12, glide=0.03, decay=0.06, sustain=0)
    count = k.pick(14, 6, 24)
    for i in range(count):
        k.n("d", (76, 64, 84)[k.v - 1] + k.rng.randint(0, 10), k.rng.uniform(0, 1.0), 0.06, 60 + k.rng.randint(0, 50))


@recipe("cloth", "foley", "Cloth rustle / quick move", ("rustle", "fast swish", "long rustle"))
def _cloth(k):
    ln = k.pick(0.3, 0.15, 0.7)
    k.syn("c", "noise", 0.6, cutoff=k.pick(4000, 6000, 3000), attack=ln * 0.3, release=ln * 0.5)
    k.fx("c", "highpass", cutoff_frequency_hz=600)
    k.n("c", "C5", 0, ln * 0.5)

# ---------------------------------------------------------------- orchestral cartoon (2026-12-14)
# User: "professional cartoon style" (classic orchestral cartoon scoring: every move gets real instruments -
# pizzicato strings, bassoon, harp, timpani, xylophone, slide whistle). Own sounds, nothing copied from any show.
GM_PIZZ, GM_HARP, GM_TIMP, GM_BASSOON, GM_TUBA, GM_XYLO, GM_CLARINET, GM_FLUTE = 45, 46, 47, 70, 58, 13, 71, 73


@recipe("flop", "cartoon foley", "Cartoon flop into bed / lie back (orchestral)",
        ("bassoon run down + soft timpani", "harp glissando down + pillow puff", "tuba 'bwomp' + timpani"))
def _flop(k):
    if k.v == 2:
        k.gm("hp", GM_HARP, 0.8)
        for i, p in enumerate(("C6", "A5", "F5", "D5", "C5", "A4", "F4", "D4", "C4", "A3")):
            k.n("hp", p, i * 0.035, 0.5, 92 - i * 3)
        k.syn("puff", "noise", 0.35, cutoff=900, attack=0.01, decay=0.18, sustain=0, release=0.05)
        k.n("puff", "C4", 0.36, 0.2)
    elif k.v == 1:
        k.gm("bn", GM_BASSOON, 0.9)
        for i, p in enumerate(("G3", "E3", "C3", "G2")):
            k.n("bn", p, i * 0.07, 0.09 if i < 3 else 0.35, 100)
        k.gm("tp", GM_TIMP, 0.6); k.n("tp", "C2", 0.3, 0.5, 70)
    else:
        k.gm("tu", GM_TUBA, 0.9); k.n("tu", "F2", 0, 0.12, 105); k.n("tu", "C2", 0.12, 0.4, 110)
        k.gm("tp", GM_TIMP, 0.6); k.n("tp", "C2", 0.12, 0.5, 80)
    k.room(0.18, 0.35)


@recipe("creep", "cartoon", "Sneaky slow creep / reach (orchestral pizzicato)",
        ("pizzicato creeping up (chromatic)", "pizz + low bassoon", "xylophone tiptoe up"))
def _creep(k):
    notes = ("E3", "F3", "F#3", "G3", "G#3", "A3")
    if k.v == 3:
        k.gm("x", GM_XYLO, 0.6)
        for i, p in enumerate(notes):
            k.n("x", to_pitch(p) + 12, i * 0.28, 0.12, 70 + i * 4)
    else:
        k.gm("pz", GM_PIZZ, 0.85)
        for i, p in enumerate(notes):
            k.n("pz", p, i * 0.28, 0.16, 72 + i * 5)
        if k.v == 2:
            k.gm("bn", GM_BASSOON, 0.5)
            for i, p in enumerate(("E2", "E2", "F2")):
                k.n("bn", p, i * 0.56, 0.25, 70)
    k.room(0.15, 0.3)

