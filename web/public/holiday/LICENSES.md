# Holiday theme art: sources and licences

Every file in this folder is original work made for StudyHelp. No third-party assets are used,
and nothing was traced or copied from other artwork.

| File         | What it is                                       | Source                                       | Licence                   |
| ------------ | ------------------------------------------------ | -------------------------------------------- | ------------------------- |
| `room.png`   | 320x180 pixel-art study room (static background) | Authored in `web/design/holiday/generate.py` | Ours; CC0, no attribution |
| `fire.png`   | 8-frame fire sprite sheet (34x34 per frame)      | Authored in `web/design/holiday/generate.py` | Ours; CC0, no attribution |
| `glow.png`   | Warm firelight / desk-lamp overlay               | Authored in `web/design/holiday/generate.py` | Ours; CC0, no attribution |
| `scene.json` | Positions of the fire, window snow and lights    | Written by `web/design/holiday/generate.py`  | Ours                      |

The generator is deterministic (fixed seed): `python web/design/holiday/generate.py` rebuilds
the exact files. String lights, tree lights, snow and the glow pulse are drawn at runtime by
`web/src/components/holiday.tsx` at the same pixel scale.
