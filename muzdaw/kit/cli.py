"""Command line for the kit: muzdaw sfx | score | check  (offline, no AI).

  muzdaw sfx list [--tag cyber]                     every sound recipe (name, tags, 3 versions)
  muzdaw sfx make bonk whoosh --v 2 --out DIR       render sounds (--v all = v1 v2 v3; --pitch -3 --speed 1.5)
  muzdaw sfx all --out DIR [--tag game]             the whole library (or one group) in one go
  muzdaw sfx from-list sounds.txt --out DIR         a list file: NAME [v=2] [pitch=-3] [speed=1] [as=FILE]
  muzdaw sfx page DIR                               offline listening page DIR/index.html (play every WAV)
  muzdaw score cue.json --out DIR                   music from a cue sheet (moods, hits, stops)
  muzdaw score --length 20 --mood sneak@0 --mood comedy@12.5 --hit 17.2 --stop 9-12 --out DIR --name x
  muzdaw score --moods                              the moods with tempo and instruments
  muzdaw check FILE.wav [FILE ...]                  health check (peak, clipping, clicks, late start)
  muzdaw voice list                                 voice presets (narration, ghost, robot...)
  muzdaw voice clean rec.m4a [more...] --out DIR    narration: noise cut, EQ, compressor, -16 LUFS
  muzdaw voice fx rec.m4a --preset ghost            a character voice (--pitch -3, --denoise 0.6, --lufs -14)
  muzdaw voice show ghost > my.json                 print a preset as a chain file; edit it, then --chain my.json
Formats: --format wav (default) | ogg | mp3 | flac (ffmpeg).  Exit code 1 = a problem (for scripts).
"""
from __future__ import annotations

import argparse
import glob
import html
import json
import os

from ..model import ProjectError


def _sfx_parser(sub):
    s = sub.add_parser("sfx", help="sound effects from recipes (muzdaw sfx -h)")
    ss = s.add_subparsers(dest="sfx_cmd", required=True)
    p = ss.add_parser("list", help="list recipes")
    p.add_argument("--tag")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", default="sfx", help="output folder (default ./sfx)")
    common.add_argument("--format", default="wav", choices=("wav", "ogg", "mp3", "flac"))
    common.add_argument("--peak", type=float, default=-1.0, help="peak level dB (default -1)")
    common.add_argument("--force", action="store_true", help="render again even if unchanged")
    p = ss.add_parser("make", parents=[common], help="render named sounds")
    p.add_argument("names", nargs="+")
    p.add_argument("--v", default="1", help="1, 2, 3 or all")
    p.add_argument("--pitch", type=int, default=0, help="semitones up/down")
    p.add_argument("--speed", type=float, default=1.0, help="0.5 = faster/shorter, 2 = slower/longer")
    p.add_argument("--seed", type=int, default=0, help="other number = other random details")
    p.add_argument("--as", dest="file_name", help="file name (one sound, one version)")
    p = ss.add_parser("all", parents=[common], help="render the whole library (v1-v3)")
    p.add_argument("--tag")
    p = ss.add_parser("from-list", parents=[common], help="render sounds from a list file")
    p.add_argument("file")
    p = ss.add_parser("page", help="offline listening page for a folder of sounds")
    p.add_argument("folder")


def _score_parser(sub):
    s = sub.add_parser("score", help="music from a cue sheet (muzdaw score -h)")
    s.add_argument("cue", nargs="?", help="cue sheet .json (or use the flags below)")
    s.add_argument("--out", default="music")
    s.add_argument("--name", default="score")
    s.add_argument("--length", help="seconds, or f480 with --fps")
    s.add_argument("--fps", type=float)
    s.add_argument("--mood", action="append", default=[], help="MOOD@TIME, e.g. sneak@0 comedy@f300")
    s.add_argument("--hit", action="append", default=[], help="TIME of an accent (crash + boom)")
    s.add_argument("--stop", action="append", default=[], help="FROM-TO silence, e.g. 9-12 or f214-f300")
    s.add_argument("--key", help="e.g. 'D minor'")
    s.add_argument("--tempo", type=float, default=0)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--humanize", type=float, default=1.0, help="0 = exact grid (robotic), 1 = played by people")
    s.add_argument("--end", default="ring", choices=("ring", "cut", "button"))
    s.add_argument("--loop", action="store_true", help="game loop: exact length, tail wraps to the start")
    s.add_argument("--format", default="wav", choices=("wav", "ogg", "mp3", "flac"))
    s.add_argument("--moods", action="store_true", help="list moods and exit")


def _voice_parser(sub):
    s = sub.add_parser("voice", help="clean a voice recording or make a character voice (muzdaw voice -h)")
    ss = s.add_subparsers(dest="voice_cmd", required=True)
    ss.add_parser("list", help="list voice presets")
    ss.add_parser("show", help="print a preset as an editable chain file (JSON)").add_argument("preset")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("files", nargs="+", help="recordings (wav, m4a, mp3, aac, 3gp, ogg, flac...)")
    common.add_argument("--out", default="voice", help="output folder (default ./voice)")
    common.add_argument("--format", default="wav", choices=("wav", "ogg", "mp3", "flac"))
    common.add_argument("--lufs", type=float, help="loudness target (default from the preset, -16)")
    common.add_argument("--denoise", type=float, help="noise cut 0-1 (0 = off; default from the preset)")
    common.add_argument("--pitch", type=float, default=0.0, help="extra semitones up/down")
    ss.add_parser("clean", parents=[common], help="narration preset (clear voice for videos)")
    p = ss.add_parser("fx", parents=[common], help="a voice preset or your own chain file")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--preset")
    g.add_argument("--chain", help="chain file from `muzdaw voice show` (edited)")


def add_parsers(sub) -> None:
    _sfx_parser(sub)
    _score_parser(sub)
    _voice_parser(sub)
    c = sub.add_parser("check", help="health check of sound files")
    c.add_argument("files", nargs="+")
    c.add_argument("--max-clicks", type=int, default=3)


def _versions(v: str) -> list[int]:
    if v == "all":
        return [1, 2, 3]
    try:
        out = [int(x) for x in v.split(",")]
    except ValueError:
        raise ProjectError("--v: 1, 2, 3, all or a list like 1,3") from None
    if any(x not in (1, 2, 3) for x in out):
        raise ProjectError("--v: versions are 1, 2, 3")
    return out


def _row(r: dict) -> str:
    verdict = "OK" if not r["problems"] else "PROBLEM: " + "; ".join(r["problems"])
    return f"{r['file']:<30} {r['seconds']:>6.2f} s  peak {r['peak_db']:>5} dB  {verdict}"


def _run_jobs(jobs, a) -> int:
    from . import sfx
    bad = 0
    for j in jobs:
        r = sfx.make(j["name"], a.out, v=j.get("v", 1), pitch=j.get("pitch", 0), speed=j.get("speed", 1.0),
                     seed=j.get("seed", 0), peak_db=a.peak, fmt=a.format, file_name=j.get("file_name"),
                     force=a.force)
        print(_row(r))
        bad += bool(r["problems"])
    print(f"{len(jobs)} sound(s) in {os.path.abspath(a.out)}" + (f", {bad} with a problem" if bad else ", all OK"))
    return 1 if bad else 0


def run_sfx(a) -> int:
    from . import sfx
    if a.sfx_cmd == "list":
        names = sfx.names(a.tag)
        if not names:
            raise ProjectError(f"no recipes with tag {a.tag!r}; tags: {', '.join(sfx.tags())}")
        for n in names:
            r = sfx.RECIPES[n]
            print(f"{n:<16} {' '.join(r.tags):<24} {r.about}")
            print(f"{'':<16} {'':<24} v1 {r.versions[0]} | v2 {r.versions[1]} | v3 {r.versions[2]}")
        print(f"\n{len(names)} recipes. Tags: {', '.join(sfx.tags())}")
        return 0
    if a.sfx_cmd == "page":
        path = write_page(a.folder)
        print(f"wrote {path} (open it in a browser, works offline)")
        return 0
    if a.sfx_cmd == "make":
        vs = _versions(a.v)
        if a.file_name and (len(a.names) > 1 or len(vs) > 1):
            raise ProjectError("--as works with one sound and one version")
        jobs = [{"name": n, "v": v, "pitch": a.pitch, "speed": a.speed, "seed": a.seed, "file_name": a.file_name}
                for n in a.names for v in vs]
        return _run_jobs(jobs, a)
    if a.sfx_cmd == "all":
        names = sfx.names(a.tag)
        if not names:
            raise ProjectError(f"no recipes with tag {a.tag!r}")
        return _run_jobs([{"name": n, "v": v} for n in names for v in (1, 2, 3)], a)
    if a.sfx_cmd == "from-list":
        return _run_jobs(sfx.parse_list(a.file), a)
    return 2


def _split_time(text: str):
    return text if text.lower().startswith(("f", "b")) else float(text)


def run_score(a) -> int:
    from . import score
    if a.moods:
        print(score.moods_text())
        return 0
    if a.cue:
        cue = score.load_cue(a.cue)
    else:
        if not a.length or not a.mood:
            raise ProjectError("give a cue sheet, or --length and at least one --mood MOOD@TIME")
        secs = []
        for m in a.mood:
            mood, _, at = m.partition("@")
            secs.append({"mood": mood, "at": _split_time(at or "0")})
        stops = []
        for st in a.stop:
            if "-" not in st:
                raise ProjectError(f"--stop {st}: use FROM-TO, e.g. 9-12")
            f, t = st.split("-", 1)
            stops.append({"at": _split_time(f), "to": _split_time(t)})
        cue = {"name": a.name, "length": _split_time(a.length), "fps": a.fps, "sections": secs,
               "hits": [_split_time(h) for h in a.hit], "stops": stops, "key": a.key, "tempo": a.tempo,
               "seed": a.seed, "end": a.end, "loop": a.loop, "humanize": a.humanize}
    r = score.make(cue, a.out, fmt=a.format)
    print(score.cue_text(r))
    print(f"wrote {r['file']}  peak {r['peak_db']} dB  rms {r['rms_db']} dB  "
          + ("OK" if not r["problems"] else "PROBLEM: " + "; ".join(r["problems"])))
    return 1 if r["problems"] else 0


def run_check(a) -> int:
    from . import check
    files = [f for pat in a.files for f in (sorted(glob.glob(pat)) or [pat])]
    rs = []
    for f in files:
        if not os.path.isfile(f):
            raise ProjectError(f"not found: {f}")
        rs.append(check.check_file(f, max_clicks=a.max_clicks))
    print(check.table(rs))
    bad = sum(bool(r["problems"]) for r in rs)
    print(f"{len(rs)} file(s): " + (f"{bad} with a problem" if bad else "all OK"))
    return 1 if bad else 0


def write_page(folder: str) -> str:
    """index.html listing every sound in the folder with a player, tags and its check result. No internet."""
    folder = os.path.abspath(folder)
    files = sorted(f for f in os.listdir(folder) if f.lower().endswith((".wav", ".ogg", ".mp3", ".flac")))
    if not files:
        raise ProjectError(f"no sound files in {folder}")
    man = {}
    try:
        with open(os.path.join(folder, "sfx_manifest.json"), encoding="utf-8") as fh:
            man = {v["file"]: v for v in json.load(fh).values()}
    except (OSError, ValueError, KeyError, AttributeError):
        man = {}
    rows = []
    for f in files:
        m = man.get(f, {})
        tags = " ".join(m.get("tags", []))
        prob = "; ".join(m.get("problems", []))
        rows.append(f'<tr data-t="{html.escape(f + " " + tags + " " + m.get("about", ""))}">'
                    f'<td><b>{html.escape(f)}</b><br><small>{html.escape(m.get("about", ""))}</small></td>'
                    f'<td><small>{html.escape(tags)}</small></td><td>{m.get("seconds", "")}</td>'
                    f'<td><audio controls preload="none" src="{html.escape(f)}"></audio></td>'
                    f'<td class="{"bad" if prob else "ok"}">{html.escape(prob) or "OK"}</td></tr>')
    page = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Sounds</title><style>
:root{{--bg:#fff;--fg:#111;--mute:#666;--line:#ddd;--ok:#1a7f37;--bad:#b42318}}
@media (prefers-color-scheme:dark){{:root{{--bg:#16181c;--fg:#e8e8e8;--mute:#9aa0a6;--line:#30343a;--ok:#5fd17a;--bad:#ff8a80}}}}
body{{background:var(--bg);color:var(--fg);font:15px system-ui,sans-serif;margin:16px}}
input{{width:100%;max-width:420px;padding:8px;font-size:15px;margin:8px 0 12px}}
table{{border-collapse:collapse;width:100%}}td{{border-bottom:1px solid var(--line);padding:6px;vertical-align:middle}}
small{{color:var(--mute)}}.ok{{color:var(--ok)}}.bad{{color:var(--bad)}}audio{{height:32px;max-width:260px}}
</style></head><body><h1>Sounds ({len(files)})</h1>
<input id="q" placeholder="filter: name or tag (cyber, game, whoosh...)" autofocus>
<table>{''.join(rows)}</table>
<script>q.oninput=()=>{{const v=q.value.toLowerCase();for(const r of document.querySelectorAll('tr'))r.hidden=!r.dataset.t.toLowerCase().includes(v)}};
document.addEventListener('play',e=>{{for(const a of document.querySelectorAll('audio'))if(a!==e.target)a.pause()}},true);</script>
</body></html>"""
    path = os.path.join(folder, "index.html")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page)
    return path


def run_voice(a) -> int:
    from . import voice
    if a.voice_cmd == "list":
        print(voice.presets_text())
        return 0
    if a.voice_cmd == "show":
        print(voice.show(a.preset))
        return 0
    if a.voice_cmd == "clean":
        steps, target, tag = *voice.preset("narration"), "narration"
    elif a.chain:
        steps, target, tag = *voice.load_chain(a.chain), os.path.splitext(os.path.basename(a.chain))[0]
    else:
        steps, target, tag = *voice.preset(a.preset), a.preset
    if a.denoise is not None and not 0 <= a.denoise <= 1:
        raise ProjectError("--denoise: a number from 0 to 1")
    if a.lufs is not None and not -40 <= a.lufs <= -6:
        raise ProjectError("--lufs: from -40 to -6 (videos: -16 to -14)")
    files = [f for pat in a.files for f in (sorted(glob.glob(pat)) or [pat])]
    bad = 0
    for f in files:
        r = voice.make(f, a.out, steps, a.lufs if a.lufs is not None else target, tag, fmt=a.format,
                       pitch=a.pitch, amount=a.denoise)
        print(_row(r) + f"  {r['lufs']} LUFS  clicks {r['clicks_in']}->{r['clicks']}")
        bad += bool(r["problems"])
    print(f"{len(files)} file(s) in {os.path.abspath(a.out)}" + (f", {bad} with a problem" if bad else ", all OK"))
    return 1 if bad else 0


def main(a) -> int:
    if a.cmd == "voice":
        return run_voice(a)
    if a.cmd == "sfx":
        return run_sfx(a)
    if a.cmd == "score":
        return run_score(a)
    return run_check(a)
