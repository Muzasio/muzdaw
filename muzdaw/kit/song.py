"""Build a muzdaw song from Python, in SECONDS, video FRAMES or BEATS, and render it fast (in this process).

    from muzdaw.kit.song import Song
    s = Song("door_open", tempo=120, fps=24)          # fps only needed for frame times
    s.synth("air", "airy", q=6, bend=7, glide=0.4)    # built-in synth + its params (see `muzdaw instruments`)
    s.inst("bell", "piano")                           # any preset name from `muzdaw instruments`
    s.gm("timp", 47); s.drums("kit")                  # General MIDI program 0-127 / drum kit
    s.sample("step", "steps/step_01.wav", root=60)    # a recording played as an instrument
    s.surge("pad", "Pads/Primes")                     # Surge XT patch (if installed)
    s.fx("air", "lowpass", cutoff_frequency_hz=3000)  # effect on a channel, a bus or "master"
    s.bus("room", fx=[("reverb", {"room_size": 0.6, "wet_level": 1, "dry_level": 0})]); s.send("air", "room", 0.3)
    s.note("air", "C5", 0.0, 0.5, vel=100)            # pitch, start SECONDS, length SECONDS
    s.note("bell", 72, frame=48, frames=6)            # or frames ...
    s.note("bell", 72, beat=8, beats=1)               # ... or beats
    s.audio("music.wav", at=2.0, gain=0.5)            # an audio file on the playlist
    wav = s.render("out/")                            # out/door_open.muz.json + out/door_open.wav

Render: in-process (no new program per sound: about 10x faster for many sounds), tail silence trimmed,
10 ms fade at the end (no click), optional peak normalise, 16-bit WAV (works in every editor/engine).
Unchanged songs are not rendered again (hash cache: .muzkit-cache.json in the output folder).
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

import numpy as np

from ..model import AudioClip, Bus, Channel, Clip, Note, Pattern, Project, ProjectError, save
from ..presets import PRESETS

KIT_VERSION = 1           # bump when rendering changes, so cached WAVs are rebuilt
_NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def pitch(p) -> int:
    """60, 'C4' (=60), 'F#3', 'Bb2', 'c#5' -> MIDI number, clamped to 0-127."""
    if isinstance(p, (int, np.integer)):
        n = int(p)
    else:
        s = str(p).strip()
        if s.lstrip("-").isdigit():
            n = int(s)
        else:
            if not s or s[0].upper() not in _NAMES:
                raise ProjectError(f"bad note {p!r}: use 0-127 or a name like C4, F#3, Bb2")
            n, i = _NAMES[s[0].upper()], 1
            while i < len(s) and s[i] in "#b":
                n += 1 if s[i] == "#" else -1
                i += 1
            try:
                n += 12 * (int(s[i:]) + 1)
            except ValueError:
                raise ProjectError(f"bad note {p!r}: missing octave (C4, not C)") from None
    if not 0 <= n <= 127:
        raise ProjectError(f"note {p!r} is outside 0-127")
    return n


def _safe_name(name: str) -> str:
    if not name or not all(c.isalnum() or c in "-_" for c in name):
        raise ProjectError(f"name {name!r}: letters, digits, - and _ only")
    return name


class Song:
    def __init__(self, name: str, tempo: float = 120.0, fps: float | None = None, sample_rate: int = 48000,
                 master: float = 0.8):
        self.name = _safe_name(name)
        self.fps = fps
        self.p = Project(name=name, tempo=float(tempo), sample_rate=sample_rate, master=master)
        self.pat = Pattern(name="main", length=1.0)
        self.p.patterns.append(self.pat)
        self.p.playlist.append(Clip(pattern="main", start=0.0))

    # ---------------------------------------------------------------- time
    @property
    def tempo(self) -> float:
        return self.p.tempo

    def beats(self, sec: float) -> float:
        return sec * self.p.tempo / 60.0

    def seconds(self, beats: float) -> float:
        return beats * 60.0 / self.p.tempo

    def _t(self, sec=None, frame=None, beat=None) -> float:
        """one of sec / frame / beat -> beats."""
        given = [x is not None for x in (sec, frame, beat)]
        if sum(given) != 1:
            raise ProjectError("give exactly one time: seconds, frame= or beat=")
        if beat is not None:
            return float(beat)
        if frame is not None:
            if not self.fps:
                raise ProjectError("frame times need fps: Song(name, fps=24)")
            return self.beats(frame / self.fps)
        return self.beats(float(sec))

    # ---------------------------------------------------------------- channels
    def _add(self, ch: Channel) -> str:
        _safe_name(ch.name)
        if any(c.name == ch.name for c in self.p.channels):
            raise ProjectError(f"channel {ch.name!r} already exists")
        ch.validate()
        self.p.channels.append(ch)
        return ch.name

    def inst(self, name: str, preset: str, vol: float = 0.8, pan: float = 0.0, out: str = "master", **params) -> str:
        """any preset from `muzdaw instruments` (built-in synth, GM name, Surge, plugin)."""
        if preset not in PRESETS:
            raise ProjectError(f"unknown preset {preset!r}; choose from {', '.join(sorted(PRESETS))}")
        spec = dict(PRESETS[preset])
        return self._add(Channel(name=name, volume=vol, pan=pan, output=out, params=dict(params), **spec))

    def synth(self, name: str, kind: str = "sine", vol: float = 0.8, pan: float = 0.0, out: str = "master",
              **params) -> str:
        """built-in synth (sine saw square bass pluck pad kick hat sweep chip zap noise airy bell thump) + params
        attack decay sustain release cutoff bend glide wobble rate ratio index q."""
        from ..instruments import PRESETS as FAUST
        if kind not in FAUST:
            raise ProjectError(f"unknown synth {kind!r}; choose from {', '.join(FAUST)}")
        return self._add(Channel(name=name, instrument=kind, params=dict(params), volume=vol, pan=pan, output=out))

    def gm(self, name: str, program: int, vol: float = 0.8, pan: float = 0.0, out: str = "master") -> str:
        return self._add(Channel(name=name, instrument="gm", program=int(program), volume=vol, pan=pan, output=out))

    def drums(self, name: str, vol: float = 0.8, pan: float = 0.0, out: str = "master") -> str:
        return self._add(Channel(name=name, instrument="gm", bank=128, volume=vol, pan=pan, output=out))

    def sample(self, name: str, path: str, root=60, vol: float = 0.8, pan: float = 0.0, out: str = "master") -> str:
        full = os.path.realpath(os.path.expanduser(path))
        if not os.path.isfile(full):
            raise ProjectError(f"sample not found: {path}")
        return self._add(Channel(name=name, instrument="sample", sample=full, root=pitch(root), volume=vol,
                                 pan=pan, output=out))

    def surge(self, name: str, patch: str, vol: float = 0.8, pan: float = 0.0, out: str = "master") -> str:
        spec = dict(PRESETS["surge-pad"])
        spec["patch"] = patch
        return self._add(Channel(name=name, volume=vol, pan=pan, output=out, **spec))

    # ---------------------------------------------------------------- mixer
    def fx(self, target: str, kind: str, **params) -> None:
        """effect on a channel name, a bus name or 'master' (see `muzdaw effects`, `muzdaw fx-params TYPE`)."""
        from ..effects import check_effect
        e = {"type": kind, "params": dict(params), "bypass": False}
        try:
            check_effect(e)
        except ValueError as err:
            raise ProjectError(f"fx on {target}: {err}") from err
        if target == "master":
            self.p.master_fx.append(e)
        elif any(b.name == target for b in self.p.buses):
            self.p.bus(target).fx.append(e)
        else:
            self.p.channel(target).fx.append(e)

    def bus(self, name: str, vol: float = 1.0, pan: float = 0.0, out: str = "master", fx=()) -> str:
        _safe_name(name)
        self.p.buses.append(Bus(name=name, volume=vol, pan=pan, output=out))
        for kind, params in fx:
            self.fx(name, kind, **params)
        return name

    def send(self, channel: str, bus: str, level: float = 0.3) -> None:
        self.p.channel(channel).sends[bus] = float(level)

    def room(self, wet: float = 0.25, size: float = 0.5, channels=None) -> None:
        """one shared reverb bus 'room'; sends every (or the listed) channel to it."""
        if not any(b.name == "room" for b in self.p.buses):
            self.bus("room", fx=[("reverb", {"room_size": size, "wet_level": 1.0, "dry_level": 0.0,
                                             "damping": 0.5, "width": 1.0})])
        for c in self.p.channels:
            if channels is None or c.name in channels:
                c.sends["room"] = float(wet)

    # ---------------------------------------------------------------- notes / audio
    def note(self, ch: str, p, sec=None, length=None, vel: int = 100, *, frame=None, beat=None,
             frames=None, beats=None) -> None:
        """pitch p at one time (sec / frame= / beat=), length in the same kind (length= s, frames=, beats=)."""
        self.p.channel(ch)
        start = self._t(sec, frame, beat)
        if beats is not None:
            ln = float(beats)
        elif frames is not None:
            ln = self._t(frame=frames)
        else:
            ln = self.beats(float(length if length is not None else 0.25))
        if ln <= 0:
            raise ProjectError(f"note length must be > 0 (channel {ch})")
        n = Note(pitch(p), round(max(0.0, start), 5), round(ln, 5), int(max(1, min(127, round(vel)))))
        n.validate()
        self.pat.notes.setdefault(ch, []).append(n)
        self.pat.length = max(self.pat.length, n.start + n.length)

    def audio(self, path: str, at: float = 0.0, gain: float = 1.0, track: int = 0, *, frame=None, beat=None) -> None:
        full = os.path.realpath(os.path.expanduser(path))
        if not os.path.isfile(full):
            raise ProjectError(f"audio file not found: {path}")
        start = self._t(None if (frame is not None or beat is not None) else at, frame, beat)
        self.p.audio_clips.append(AudioClip(path=full, start=start, track=track, gain=gain))

    def end_at(self, sec: float) -> None:
        """make the song at least this long (silence at the end), e.g. to match a video."""
        self.pat.length = max(self.pat.length, self.beats(sec))

    # ---------------------------------------------------------------- save / render
    def project(self) -> Project:
        for notes in self.pat.notes.values():
            notes.sort(key=lambda n: (n.start, n.pitch))
        self.p.validate()
        return self.p

    def save(self, out_dir: str) -> str:
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, f"{self.name}.muz.json")
        save(self.project(), path)
        return path

    def _hash(self, opts: dict) -> str:
        data = json.dumps({"p": asdict(self.project()), "o": opts, "v": KIT_VERSION}, sort_keys=True, default=str)
        for c in self.p.channels:                      # a changed sample file = a new sound
            if c.sample and os.path.isfile(c.sample):
                st = os.stat(c.sample)
                data += f"|{c.sample}:{st.st_size}:{int(st.st_mtime)}"
        for a in self.p.audio_clips:
            if os.path.isfile(a.path):
                st = os.stat(a.path)
                data += f"|{a.path}:{st.st_size}:{int(st.st_mtime)}"
        return hashlib.sha256(data.encode()).hexdigest()[:16]

    def render(self, out_dir: str, trim: bool = True, peak_db: float | None = None, keep_length: bool = False,
               force: bool = False) -> str:
        """-> path of out_dir/<name>.wav (+ <name>.muz.json).
        trim: cut silence after the sound (keeps reverb tails down to -60 dB).
        peak_db: normalise so the loudest sample is at this level (e.g. -1). None = as mixed.
        keep_length: exact song length (music for video / game loops), no trimming."""
        out_dir = os.path.abspath(out_dir)
        jpath = self.save(out_dir)
        wav = os.path.join(out_dir, f"{self.name}.wav")
        opts = {"trim": trim, "peak": peak_db, "keep": keep_length}
        h = self._hash(opts)
        cache_path = os.path.join(out_dir, ".muzkit-cache.json")
        cache = _read_json(cache_path)
        if not force and cache.get(self.name) == h and os.path.isfile(wav):
            return wav
        audio = render_project(self.p, trim=trim and not keep_length, peak_db=peak_db,
                               exact_seconds=self.seconds(self.pat.length) if keep_length else None)
        write_wav(wav, audio, self.p.sample_rate)
        cache[self.name] = h
        _write_json(cache_path, cache)
        del jpath
        return wav


# -------------------------------------------------------------------- render helpers
def render_project(p: Project, trim: bool = True, peak_db: float | None = None,
                   exact_seconds: float | None = None, floor_db: float = -60.0) -> np.ndarray:
    """muzdaw render in this process -> float32 (2, n), tail handled, 10 ms end fade."""
    from ..render import render_audio
    a = render_audio(p)
    sr = p.sample_rate
    if exact_seconds is not None:
        n = round(exact_seconds * sr)
        a = a[:, :n] if a.shape[1] >= n else np.pad(a, ((0, 0), (0, n - a.shape[1])))
    elif trim:
        level = np.abs(a).max(0)
        loud = np.where(level > 10 ** (floor_db / 20))[0]
        end = int(loud[-1]) + 1 if len(loud) else min(a.shape[1], sr // 10)
        a = a[:, :min(a.shape[1], end + sr // 50)]
    if peak_db is not None:
        pk = float(np.abs(a).max())
        if pk > 0:
            a = a * (10 ** (peak_db / 20) / pk)
    if exact_seconds is None:
        fade = min(a.shape[1], sr // 100)
        if fade:
            a[:, -fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    return np.clip(a, -1.0, 1.0).astype(np.float32)


def write_wav(path: str, audio: np.ndarray, sr: int) -> None:
    from scipy.io import wavfile
    pcm = (np.clip(audio, -1, 1) * 32767).round().astype(np.int16)
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        wavfile.write(fh, sr, pcm.T)
    os.replace(tmp, path)


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: str, data: dict) -> None:
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def export(wav: str, fmt: str) -> str:
    """wav -> ogg / mp3 / flac next to it (ffmpeg, offline). 'wav' = no change."""
    if fmt == "wav":
        return wav
    import subprocess
    codecs = {"ogg": ["-c:a", "libvorbis", "-q:a", "6"], "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
              "flac": ["-c:a", "flac"]}
    if fmt not in codecs:
        raise ProjectError(f"format {fmt!r}: wav, ogg, mp3 or flac")
    out = str(Path(wav).with_suffix("." + fmt))
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", wav, *codecs[fmt], out], capture_output=True, text=True)
    if r.returncode:
        raise ProjectError(f"ffmpeg could not write {fmt}: {r.stderr.strip()[-300:]}")
    return out
