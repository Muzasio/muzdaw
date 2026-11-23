"""muzdaw voice: denoise, loudness, presets, chain files, CLI. Silent (offline only)."""
import json
import shutil
import subprocess

import numpy as np
import pytest

from muzdaw.cli import main
from muzdaw.kit import check, voice
from muzdaw.kit.song import write_wav

SR = 48000


def fake_voice(seconds=6.0, noise=0.01, seed=1):
    """'Words' (vowel-like tones, 0.6 s on / 0.4 s pause) over steady hiss."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    words = sum(np.sin(2 * np.pi * f * t) / k for k, f in enumerate((180, 360, 720, 1440), 1)) * 0.2
    words = words * ((t % 1.0) < 0.6)
    return (words + rng.normal(0, noise, len(t))).astype(np.float32)


def levels(x):
    b = int(0.05 * SR)
    n = len(x) // b
    d = 20 * np.log10(np.sqrt((x[: n * b].reshape(n, b) ** 2).mean(1)) + 1e-12)
    return np.percentile(d, 90), np.percentile(d, 10)   # speech, noise floor


def test_denoise_cuts_hiss_keeps_words():
    x = fake_voice()
    s0, n0 = levels(x)
    s1, n1 = levels(voice.denoise(x, SR, 0.8))
    assert n0 - n1 > 10          # hiss at least 10 dB lower
    assert s0 - s1 < 2           # words almost untouched


def test_denoise_off_and_long_file_chunks():
    x = fake_voice(70)           # > 2 chunks of 30 s
    assert voice.denoise(x, SR, 0) is x
    y = voice.denoise(x, SR, 0.8)
    assert len(y) == len(x)
    for edge in (30 * SR, 60 * SR):   # no jump at a chunk join
        assert np.abs(np.diff(y[edge - 50: edge + 50])).max() < 0.1


def test_lufs_matches_bs1770_reference():
    t = np.arange(SR * 3) / SR
    sine = (10 ** (-20 / 20) * np.sin(2 * np.pi * 997 * t)).astype(np.float32)
    assert voice.lufs(sine, SR, channels=1) == pytest.approx(-23.01, abs=0.1)
    assert voice.lufs(sine, SR, channels=2) == pytest.approx(-20.0, abs=0.1)
    assert voice.lufs(np.zeros(SR, np.float32), SR) == float("-inf")


@pytest.mark.parametrize("name", list(voice.PRESETS))
def test_every_preset(name):
    steps, target = voice.preset(name)
    y = voice.process(fake_voice(), SR, steps, target)
    assert len(y) == 6 * SR and np.isfinite(y).all()
    assert np.abs(y).max() <= 10 ** (-1 / 20) + 1e-4                 # peak -1 dB
    assert voice.lufs(y, SR) == pytest.approx(target, abs=1.5)


def test_show_is_a_valid_chain_file(tmp_path):
    p = tmp_path / "g.json"
    p.write_text(voice.show("ghost"))
    steps, target = voice.load_chain(str(p))
    assert target == -18 and steps == voice.PRESETS["ghost"][1]


@pytest.mark.parametrize("bad", ['{"steps": 1}', '[]', '{"steps": [{"type": "nope"}]}',
                                 '{"steps": [{"type": "reverb", "params": {"size": 1}}]}',
                                 '{"steps": [], "lufs": "loud"}', 'not json'])
def test_bad_chain_files(tmp_path, bad):
    p = tmp_path / "bad.json"
    p.write_text(bad)
    with pytest.raises(Exception) as e:
        voice.load_chain(str(p))
    assert "chain file" in str(e.value) or "step 1" in str(e.value)


def test_cli_clean_fx_chain(tmp_path, capsys):
    src = tmp_path / "rec.wav"
    x = fake_voice()
    write_wav(str(src), np.stack([x, x]), SR)
    out = tmp_path / "out"
    assert main(["voice", "clean", str(src), "--out", str(out)]) == 0
    r = check.check_file(str(out / "rec_narration.wav"))
    assert r["peak_db"] <= -1.0 and r["seconds"] == pytest.approx(6.0, abs=0.01)
    assert main(["voice", "fx", str(src), "--preset", "robot", "--pitch", "-3", "--lufs", "-14",
                 "--out", str(out)]) == 0
    assert "-14." in capsys.readouterr().out
    chain = tmp_path / "mine.json"
    d = json.loads(voice.show("radio"))
    d["lufs"] = -18
    chain.write_text(json.dumps(d))
    assert main(["voice", "fx", str(src), "--chain", str(chain), "--out", str(out)]) == 0
    assert (out / "rec_mine.wav").exists()


@pytest.mark.parametrize("args", [["voice", "fx", "x.wav", "--preset", "nope"],
                                  ["voice", "clean", "missing.wav"],
                                  ["voice", "clean", "x.wav", "--denoise", "2"],
                                  ["voice", "clean", "x.wav", "--lufs", "0"]])
def test_cli_errors(tmp_path, monkeypatch, args):
    monkeypatch.chdir(tmp_path)
    x = fake_voice(1)
    write_wav("x.wav", np.stack([x, x]), SR)
    assert main(args) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_phone_recording_m4a(tmp_path):
    wav, m4a = tmp_path / "a.wav", tmp_path / "phone.m4a"
    x = fake_voice(3)
    write_wav(str(wav), np.stack([x, x]), SR)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-c:a", "aac", str(m4a)], check=True)
    r = voice.make(str(m4a), str(tmp_path / "o"), *voice.preset("clean"), "clean", fmt="ogg")
    assert r["file"] == "phone_clean.ogg" and not r["problems"]
