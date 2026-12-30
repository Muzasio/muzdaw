"""muzdaw kit vary: same sound, small knob changes. Silent (offline render only)."""
import copy

import numpy as np
import pytest

from muzdaw.kit import vary
from muzdaw.kit.song import Song
from muzdaw.model import ProjectError
from muzdaw.render import render_audio


def knock():
    s = Song("knock", tempo=60)
    s.synth("body", "thump", vol=0.9, decay=0.12)
    s.synth("air", "airy", vol=0.4, q=3, decay=0.1, sustain=0)
    s.fx("air", "lowpass", cutoff_frequency_hz=5000)
    s.note("body", "G2", 0.0, 0.2, 110)
    s.note("air", "C5", 0.0, 0.1, 110)
    s.room(0.1)
    return s.project()


def test_amount_0_is_the_normal_render():
    assert np.array_equal(vary.hit(knock(), "x", 0)[0], render_audio(knock()))


def test_same_seed_same_hit_other_seed_other_hit_and_project_untouched():
    p = knock()
    before = copy.deepcopy(p)
    a, b, c = vary.hit(p, "1")[0], vary.hit(p, "1")[0], vary.hit(p, "2")[0]
    assert np.array_equal(a, b) and not np.array_equal(a, c)
    assert p == before
    fa, fc = vary.fingerprint(a, 48000), vary.fingerprint(c, 48000)
    assert 0.3 < vary.distance(fa, fc) < 8


def test_first_layer_stays_on_time_others_at_most_3_ms_late():
    for i in range(30):
        p, k = vary.turn(knock(), str(i))
        assert p.patterns[0].notes["body"][0].start == 0
        assert 0 <= p.patterns[0].notes["air"][0].start <= 0.003
        assert k["layers"]["body"]["late_ms"] == 0


def test_noise_is_a_new_piece_each_time():
    s = Song("n", tempo=60)
    s.synth("a", "noise", decay=0.2, sustain=0)
    s.note("a", 60, 0.0, 0.2)
    a, b = (vary.hit(s.project(), i)[0].mean(0) for i in "12")
    assert vary.sameness(a, b, 48000) < 0.5


def test_musical_sound_keeps_its_tune():
    s = Song("m", tempo=60)
    s.synth("a", "bell", decay=0.3); s.synth("b", "thump", decay=0.1)
    s.note("a", "D5", 0, 0.3); s.note("b", "D3", 0, 0.1)
    for i in range(30):
        cents = [x["cents"] for x in vary.turn(s.project(), str(i))[1]["layers"].values()]
        assert cents[0] == cents[1] and abs(cents[0]) <= vary.CENTS_MUSICAL


def test_strongest_amount_is_still_a_valid_project():
    for i in range(30):
        vary.turn(knock(), str(i), 2.0)[0].validate()


@pytest.mark.parametrize("amount", [-0.1, 2.1, float("nan")])
def test_bad_amount(amount):
    with pytest.raises(ProjectError):
        vary.turn(knock(), "x", amount)


def test_sameness_finds_a_copy_even_if_quieter_and_shifted():
    x = np.random.default_rng(1).standard_normal(4800)
    assert vary.sameness(x, np.roll(np.pad(x, (0, 100)), 50) * 0.3, 48000) > 0.99


def test_command_line_never_overwrites(tmp_path):
    song, out = knock_file(tmp_path), tmp_path / "out"
    assert vary.main([song, str(out), "-n", "2"]) == 0
    assert sorted(f.name for f in out.iterdir()) == ["knock.01.wav", "knock.02.wav", "knock.knobs.json"]
    assert vary.main([song, str(out), "-n", "2"]) == 2
    assert vary.main([song, str(tmp_path / "o2"), "-n", "0"]) == 2


def knock_file(tmp_path):
    from muzdaw.model import save
    f = tmp_path / "knock.muz.json"
    save(knock(), str(f))
    return str(f)
