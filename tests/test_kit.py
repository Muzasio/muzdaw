"""muzdaw kit: sound-design synths, Song builder, sfx recipes, score, check, CLI. Silent (offline render only)."""
import json

import numpy as np
import pytest

from muzdaw.cli import main
from muzdaw.kit import check, score, sfx
from muzdaw.kit.song import Song, pitch
from muzdaw.model import Channel, Clip, Note, Pattern, Project, ProjectError, load
from muzdaw.render import render_audio


def one_note(inst, params, note=69, beats=1.0):
    p = Project(name="t", tempo=60)
    p.channels.append(Channel(name="a", instrument=inst, params=params))
    pat = Pattern(name="p", length=2)
    pat.notes["a"] = [Note(note, 0.0, beats, 100)]
    p.patterns.append(pat)
    p.playlist.append(Clip(pattern="p", start=0))
    return render_audio(p)[0]


def hz(x, sr=44100):
    z = np.where(np.diff(np.signbit(x).astype(int)) < 0)[0]
    return sr / np.median(np.diff(z))


# ------------------------------------------------------------ new built-in synths
@pytest.mark.parametrize("inst", ["sweep", "chip", "zap", "noise", "airy", "bell", "thump"])
def test_new_synths_make_sound(inst):
    a = one_note(inst, {})
    assert np.abs(a).max() > 0.02


def test_bend_glide_slides_the_pitch():
    a = one_note("sweep", {"bend": -12, "glide": 0.4})
    start, end = hz(a[1000:3000]), hz(a[30000:34000])
    assert start > 380 and end == pytest.approx(220, rel=0.03)      # A4 -> A3


def test_old_presets_unchanged_by_new_params():
    a = one_note("saw", {})
    assert hz(a[5000:15000]) == pytest.approx(440, rel=0.01)


def test_bad_param_is_refused():
    with pytest.raises(ProjectError):
        one_note("sweep", {"bend": 99})


# ------------------------------------------------------------ Song
def test_pitch_names():
    assert pitch("C4") == 60 and pitch("F#3") == 54 and pitch("Bb2") == 46 and pitch(61) == 61
    for bad in ("H4", "C", "C11"):
        with pytest.raises(ProjectError):
            pitch(bad)


def test_song_times_in_seconds_frames_beats(tmp_path):
    s = Song("t", tempo=120, fps=24)
    s.synth("a", "sine")
    s.note("a", "C4", 1.0, 0.5)               # 1 s = beat 2
    s.note("a", "C4", frame=48, frames=12)    # frame 48 = 2 s = beat 4, 12 frames = 1 beat
    s.note("a", "C4", beat=6, beats=1)
    starts = [n.start for n in s.pat.notes["a"]]
    lens = [n.length for n in s.pat.notes["a"]]
    assert starts == [2.0, 4.0, 6.0] and lens == [1.0, 1.0, 1.0]
    with pytest.raises(ProjectError):
        Song("t2").note("a", 60, frame=5)       # no such channel
    s2 = Song("t3")
    s2.synth("a", "sine")
    with pytest.raises(ProjectError):
        s2.note("a", 60, frame=5)               # frames need fps
    with pytest.raises(ProjectError):
        Song("bad name")


def test_render_trims_fades_and_caches(tmp_path):
    s = Song("c")
    s.synth("a", "sine", release=0.05)
    s.note("a", "A4", 0, 0.3)
    w = s.render(str(tmp_path))
    a, sr = check.load(w)
    assert a.shape[1] / sr < 0.5                # 2 s render tail trimmed
    assert np.abs(a[:, -10:]).max() < 0.01      # faded end
    assert load(str(tmp_path / "c.muz.json")).tempo == 120
    m = (tmp_path / "c.wav").stat().st_mtime_ns
    s.render(str(tmp_path))                     # unchanged: cached, not rewritten
    assert (tmp_path / "c.wav").stat().st_mtime_ns == m


def test_room_bus_and_fx(tmp_path):
    s = Song("r")
    s.synth("a", "pluck")
    s.room(0.3, 0.5)
    s.fx("a", "lowpass", cutoff_frequency_hz=2000)
    s.note("a", "C5", 0, 0.2)
    assert s.p.channel("a").sends == {"room": 0.3}
    assert s.render(str(tmp_path)).endswith("r.wav")
    with pytest.raises(ProjectError):
        s.fx("a", "nosuchfx")


# ------------------------------------------------------------ check
def test_check_finds_real_clicks_not_buzzy_tones():
    sr = 48000
    t = np.arange(sr * 2) / sr
    x = 0.5 * np.sin(2 * np.pi * 220 * t)
    for k in (0.3, 0.7, 1.1, 1.5, 1.8):
        i = int(k * sr)
        x[i:i + 400] = 0
    assert check.count_clicks(x.astype(np.float32), sr) == 5
    saw = one_note("saw", {}, note=36)          # low buzzy saw: sharp edges every cycle, no clicks
    assert check.count_clicks(saw, 44100) <= 3


def test_check_flags_problems():
    sr = 48000
    r = check.check(np.zeros((2, sr), np.float32), sr)
    assert any("silent" in p for p in r["problems"])
    loud = np.ones((2, sr), np.float32)
    assert any("clipping" in p for p in check.check(loud, sr)["problems"])
    late = np.zeros((2, sr), np.float32)
    late[:, sr // 2:sr // 2 + 1000] = 0.3 * np.sin(np.arange(1000) / 5)
    assert any("late" in p for p in check.check(late, sr)["problems"])


def test_check_fade_in_is_not_late_and_loops_have_no_end_click():
    sr = 48000
    t = np.arange(sr) / sr
    swell = (np.linspace(0, 0.5, sr) * np.sin(2 * np.pi * 300 * t)).astype(np.float32)   # 1 s linear swell (synth attack)
    assert check.check(np.stack([swell, swell]), sr)["start_ms"] < 30
    loop = np.stack([0.5 * np.sin(2 * np.pi * 440 * t)] * 2).astype(np.float32)               # whole cycles
    r = check.check(loop, sr)
    assert not r["end_click"] and r["loop"]
    cut = np.stack([0.5 * np.sin(2 * np.pi * 437.3 * t)] * 2).astype(np.float32)              # ends mid-wave
    assert check.check(cut, sr)["end_click"]


# ------------------------------------------------------------ sfx
def test_every_recipe_every_version_renders_clean(tmp_path):
    bad = []
    for name in sfx.names():
        for v in (1, 2, 3):
            r = sfx.make(name, str(tmp_path), v=v)
            if r["problems"] or r["start_ms"] > 30 or r["peak_db"] > -0.9:
                bad.append((name, v, r["problems"], r["start_ms"]))
    assert not bad, bad
    man = json.loads((tmp_path / "sfx_manifest.json").read_text())
    assert len(man) == 3 * len(sfx.RECIPES) and len(sfx.RECIPES) >= 60


def test_sfx_pitch_speed_and_seed(tmp_path):
    base = sfx.make("whoosh", str(tmp_path), v=1)
    slow = sfx.make("whoosh", str(tmp_path), v=1, speed=2.0, file_name="slow")
    assert slow["seconds"] > base["seconds"] * 1.6
    a = sfx.build("glitch", 1, seed=1).project()
    b = sfx.build("glitch", 1, seed=2).project()
    assert a.patterns[0].notes != b.patterns[0].notes            # seed = other random details
    assert sfx.build("glitch", 1, seed=1).project().patterns[0].notes == a.patterns[0].notes   # repeatable
    with pytest.raises(ProjectError):
        sfx.build("bonk", 4)
    with pytest.raises(ProjectError):
        sfx.build("nope")


def test_sfx_list_file(tmp_path):
    f = tmp_path / "l.txt"
    f.write_text("bonk v=2 as=hit\n# x\nding pitch=-2\n")
    assert sfx.parse_list(str(f)) == [{"name": "bonk", "v": 2, "file_name": "hit"}, {"name": "ding", "pitch": -2}]
    f.write_text("bonk v=two\n")
    with pytest.raises(ProjectError):
        sfx.parse_list(str(f))


# ------------------------------------------------------------ score
CUE = {"name": "cue_t", "fps": 24, "length": "f480", "end": "cut",
       "sections": [{"at": 0, "mood": "sneak"}, {"at": "f214", "mood": "silence"}, {"at": "f300", "mood": "comedy"}],
       "hits": [{"at": "f412", "gap": 0.4}]}


def test_score_lands_silence_and_hit_on_frames(tmp_path):
    r = score.make(CUE, str(tmp_path))
    a, sr = check.load(r["file"])
    db = lambda x: 20 * np.log10(np.abs(x).max() + 1e-9)          # noqa: E731
    assert a.shape[1] == 20 * sr                                    # end=cut: exact length
    assert db(a[:, int(8.95 * sr):int(12.45 * sr)]) < -90           # silence section is true silence
    assert db(a[:, int(12.6 * sr):int(14 * sr)]) > -30              # music comes back
    assert db(a[:, int(16.8 * sr):int(17.16 * sr)]) < -90           # gap before the hit
    assert db(a[:, int(17.17 * sr):int(17.4 * sr)]) > -3            # the hit on frame 412
    assert not r["problems"] and (tmp_path / "cue_t_cues.txt").exists()


def test_hit_inside_a_silence_section_is_heard(tmp_path):
    cue = {"name": "hs", "fps": 24, "length": "f480", "sections": [{"at": 0, "mood": "sneak"},
           {"at": "f408", "mood": "silence"}], "hits": ["f421"]}
    r = score.make(cue, str(tmp_path))
    a, sr = check.load(r["file"])
    db = lambda x: 20 * np.log10(np.abs(x).max() + 1e-9)          # noqa: E731
    assert db(a[:, int(17.05 * sr):int(17.5 * sr)]) < -90           # music silent before the hit
    assert db(a[:, int(421 / 24 * sr):int(18.0 * sr)]) > -6         # the hit itself
    assert db(a[:, int(18.0 * sr):int(18.6 * sr)]) > -40            # and it rings out (not cut)


def test_score_every_mood_and_loop(tmp_path):
    for m in score.MOODS:
        if m == "silence":
            continue
        r = score.make({"name": f"m_{m}", "length": 6, "sections": [{"at": 0, "mood": m}]}, str(tmp_path))
        assert not r["problems"], (m, r["problems"])
    r = score.make({"name": "lp", "length": 16, "sections": [{"at": 0, "mood": "cyber"}], "loop": True},
                   str(tmp_path))
    a, sr = check.load(r["file"])
    assert a.shape[1] == 16 * sr and r["seconds"] == 16.0


def test_tempo_choice_puts_times_on_the_grid():
    tempo, worst = score.choose_tempo([2.0, 4.0, 6.0], 100, 140)
    assert tempo == 120.0 and worst == 0.0


def _notes(cue):
    song, _ = score.build(cue)
    return [(ch, n.pitch, n.start, n.velocity) for pat in song.p.patterns for ch, ns in sorted(pat.notes.items())
            for n in ns]


def test_score_humanize_keeps_the_melody_and_moves_off_the_grid():
    cue = {"name": "hum", "length": 8, "tempo": 120, "sections": [{"at": 0, "mood": "groove"}]}
    exact = _notes({**cue, "humanize": 0})
    human = _notes(cue)                                             # default = 1.0
    assert [(c, p) for c, p, _, _ in exact] == [(c, p) for c, p, _, _ in human]   # same notes, same order
    assert all(abs(s * 8 - round(s * 8)) < 1e-6 for _, _, s, _ in exact)             # machine: on 32nd grid
    moved = [abs(a[2] - b[2]) for a, b in zip(exact, human)]
    assert any(m > 1e-3 for m in moved)                             # people: not on the grid
    assert max(moved) <= 12.0 / 1000 * 120 / 60 + 1e-6             # never more than 12 ms
    assert len({v for *_, v in human}) > len({v for *_, v in exact})   # more velocity shades
    assert human == _notes(cue)                                     # same cue = same take


def test_score_errors():
    for bad in ({"length": 5, "sections": [{"at": 0, "mood": "happy"}]}, {"sections": [{"mood": "calm"}]},
                {"length": "f100", "sections": [{"mood": "calm"}]}, {"length": 5, "end": "fade"},
                {"length": 5, "humanize": "lots"}, {"length": 5, "humanize": 9}):
        with pytest.raises(ProjectError):
            score.build(bad)


# ------------------------------------------------------------ CLI
def test_cli_sfx_score_check(tmp_path, capsys):
    out = str(tmp_path / "s")
    assert main(["sfx", "make", "beep", "--v", "all", "--out", out]) == 0
    assert main(["sfx", "page", out]) == 0 and (tmp_path / "s" / "index.html").exists()
    assert main(["check", out + "/beep_v1.wav"]) == 0
    assert main(["score", "--length", "4", "--mood", "calm@0", "--out", str(tmp_path / "m"), "--name", "x"]) == 0
    assert main(["sfx", "make", "nope", "--out", out]) == 1
    assert main(["check", str(tmp_path / "missing.wav")]) == 1
    assert "beep" in capsys.readouterr().out
