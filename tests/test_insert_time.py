"""insert-time: make room in a song (music synced to a video whose middle got longer)."""
import json

from muzdaw.cli import main


def _song(tmp_path):
    f = tmp_path / "s.muz.json"
    assert main(["new", str(f), "--tempo", "60"]) == 0          # 60 BPM: 1 beat = 1 s
    assert main(["add-channel", str(f), "lead"]) == 0
    assert main(["add-pattern", str(f), "A", "--length", "8"]) == 0
    for start in ("0", "2", "5"):
        assert main(["add-note", str(f), "A", "lead", "60", start, "1"]) == 0
    assert main(["place", str(f), "A", "0"]) == 0
    return f


def _starts(f):
    d = json.loads(f.read_text())
    return [n["start"] for n in d["patterns"][0]["notes"]["lead"]], d["patterns"][0]["length"]


def test_insert_seconds(tmp_path):
    f = _song(tmp_path)
    assert main(["insert-time", str(f), "3", "0.5"]) == 0
    starts, length = _starts(f)
    assert starts == [0, 2, 5.5] and length == 8.5


def test_insert_beats_and_undo(tmp_path):
    f = _song(tmp_path)
    assert main(["insert-time", str(f), "2", "1", "--beats"]) == 0
    assert _starts(f)[0] == [0, 3, 6]
    assert main(["undo", str(f)]) == 0
    assert _starts(f)[0] == [0, 2, 5]


def test_bad_amount(tmp_path):
    f = _song(tmp_path)
    assert main(["insert-time", str(f), "2", "0"]) == 1
