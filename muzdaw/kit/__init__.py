"""muzdaw kit: sound design + music tools built on muzdaw (offline, no AI).

- song   : build a muzdaw song from Python in seconds, video frames or beats; fast in-process render
- check  : health check of a sound (peak, clipping, clicks, silence, level)
- sfx    : library of named sound-effect recipes (cartoon, UI/game, cyber, cinematic, machines)
- score  : music that follows a cue sheet (moods, hits and stops on exact times / frames)

Command line: `muzdaw sfx ...`, `muzdaw score ...`, `muzdaw check ...` (see `muzdaw sfx -h`).
Every result is a normal .muz.json project next to its WAV: open it in muzdaw-ui to change it by hand.
"""
