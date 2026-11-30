"""Hand-authored pixel art for the December holiday theme (original work, CC0 / ours).

Renders a 320x180 cozy study-room scene plus its animation layers into web/public/holiday/:
  room.png    static background (wall, window, desk, fireplace, mantel, tree, presents)
  fire.png    8-frame fire sprite sheet
  glow.png    warm firelight overlay, pulsed at runtime
  scene.json  positions for the runtime layers (fire, window snow, string and tree lights)

Run from the repo root:  python web/design/holiday/generate.py
Deterministic (fixed seed), so the committed PNGs can always be reproduced.
"""

import json
import math
import random
from pathlib import Path

from PIL import Image

W, H = 320, 180
OUT = Path(__file__).resolve().parents[2] / "public" / "holiday"
rnd = random.Random(1225)


def hexc(s):
    s = s.lstrip("#")
    return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4))


P = {k: hexc(v) for k, v in {
    "ceil": "120a12", "mold": "2e1a26", "mold_hi": "4a2c36",
    "wall0": "2f1724", "wall1": "3a1d2c", "wall2": "47243a", "wall3": "5a2e3e", "wall4": "6e3a40",
    "wain0": "2c180f", "wain1": "3e2416", "wain2": "52301c", "wain3": "6a3e22",
    "floor0": "2a170d", "floor1": "432612", "floor2": "573218", "floor3": "6e4020", "floor4": "84502a",
    "rug0": "4e1520", "rug1": "6e1e2a", "rug2": "8c2a34", "rugg": "c08a34", "rugc": "e0c690",
    "frame0": "3a2414", "frame1": "5e3c22", "frame2": "7e5432", "frame3": "9c6c40",
    "sky0": "070a1e", "sky1": "0d1534", "sky2": "16214a", "sky3": "22305e",
    "snow0": "6c7ca8", "snow1": "9eb0d4", "snow2": "cfdaee", "snow3": "f2f6fc",
    "pine0": "0a1226", "pine1": "142040",
    "moon0": "e8e2c4", "moon1": "fffbe6",
    "cur0": "102a20", "cur1": "1a4232", "cur2": "265a44", "cur3": "347256",
    "brick0": "4a1c14", "brick1": "6e2a1c", "brick2": "8a3a26", "brick3": "a44c30", "mortar": "2a1812",
    "stone0": "3a3236", "stone1": "54484a", "stone2": "6e6062",
    "man0": "3a2012", "man1": "5a321a", "man2": "7a4824", "man3": "9a6232",
    "hole": "0c0505", "hole1": "1c0c08",
    "log0": "2a160c", "log1": "4a2a16", "log2": "6a3e20", "ember": "e0602a",
    "red0": "6e141e", "red1": "a4222e", "red2": "d03a3e", "red3": "f07060",
    "grn0": "0c2a1a", "grn1": "164428", "grn2": "226036", "grn3": "347c44", "grn4": "5aa04e",
    "cuff0": "b8b0a4", "cuff1": "eae4da",
    "gold0": "8a5a1a", "gold1": "c8902c", "gold2": "f0c850", "gold3": "fff0a0",
    "blue0": "1c2c6a", "blue1": "2e4aa4", "blue2": "5a7ee0",
    "silv0": "707a8a", "silv1": "b4bcc8", "silv2": "eef2f6",
    "trunk0": "2a160c", "trunk1": "4a2a16",
    "paper0": "b8ac90", "paper1": "e4dac2", "paper2": "f6efdc", "ink": "4a5a80",
    "lamp0": "8a5a1a", "lamp1": "d8a040", "lamp2": "f6d070", "lamp3": "fff2c0",
    "book_b": "2a4e7e", "book_r": "8a2a36", "book_g": "2e6a44", "book_y": "b08a30",
    "mug0": "7a8494", "mug1": "c8d0dc",
}.items()}

img = Image.new("RGB", (W, H), P["ceil"])
px = img.load()

BAYER = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]


def put(x, y, c):
    if 0 <= x < W and 0 <= y < H:
        px[x, y] = c


def rect(x0, y0, x1, y1, c):
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            put(x, y, c)


def dither(x, y, t):
    """True on a fraction t (0..1) of pixels, ordered 4x4 Bayer pattern."""
    return BAYER[y % 4][x % 4] < t * 16


def ramp(x, y, t, cols):
    """Pick from a colour ramp for t in 0..1 with ordered dithering between steps."""
    t = max(0.0, min(0.999, t)) * (len(cols) - 1)
    i = int(t)
    return cols[min(i + 1, len(cols) - 1)] if dither(x, y, t - i) else cols[i]


FIRE_X, FIRE_Y = 174, 118  # firelight centre (scene px)


def firelight(x, y):
    d = math.hypot((x - FIRE_X) * 0.8, (y - FIRE_Y) * 1.1)
    return max(0.0, 1 - d / 170)


# ---- ceiling, wall, wainscot ------------------------------------------------------------
rect(0, 0, W - 1, 9, P["ceil"])
rect(0, 10, W - 1, 11, P["mold"])
rect(0, 12, W - 1, 12, P["mold_hi"])
for y in range(13, 112):
    for x in range(W):
        t = 0.15 + firelight(x, y) * 0.75
        c = ramp(x, y, t, [P["wall0"], P["wall1"], P["wall2"], P["wall3"]])
        # damask stripes: thin lighter stripe with a small diamond motif every 12px
        sx = x % 16
        if sx == 0:
            c = ramp(x, y, t + 0.12, [P["wall0"], P["wall1"], P["wall2"], P["wall3"], P["wall4"]])
        if sx in (7, 8, 9) and (y % 12) in (5, 6, 7):
            if abs(sx - 8) + abs((y % 12) - 6) <= 1:
                c = ramp(x, y, t + 0.1, [P["wall0"], P["wall1"], P["wall2"], P["wall3"], P["wall4"]])
        px[x, y] = c
# chair rail + wainscot panels
rect(0, 112, W - 1, 112, P["wain3"])
rect(0, 113, W - 1, 114, P["wain1"])
for y in range(115, 134):
    for x in range(W):
        t = 0.2 + firelight(x, y) * 0.7
        c = ramp(x, y, t, [P["wain0"], P["wain1"], P["wain2"]])
        bx = x % 28
        if bx == 0 or y in (115, 133):
            c = P["wain0"]
        elif bx in (3, 25) and 118 <= y <= 130 or y in (118, 130) and 3 <= bx <= 25:
            c = P["wain0"] if (bx == 3 or y == 118) else ramp(x, y, t + 0.3, [P["wain1"], P["wain2"], P["wain3"]])
        px[x, y] = c

# ---- floor --------------------------------------------------------------------------------
for y in range(134, H):
    row = y - 134
    plank_h = 3 + row // 9  # planks get taller toward the viewer
    band = 0
    acc = 0
    while acc + plank_h <= row:
        acc += plank_h
        band += 1
    for x in range(W):
        t = 0.25 + firelight(x, y) * 0.65 + (rnd.random() - 0.5) * 0.08
        c = ramp(x, y, t, [P["floor1"], P["floor2"], P["floor3"], P["floor4"]])
        seam = (x + band * 37) % 46 == 0
        if row == acc or seam:
            c = P["floor0"]
        px[x, y] = c

# rug in front of the hearth (ellipse with border + motif)
RX, RY, RA, RB = 176, 160, 78, 15
for y in range(RY - RB, RY + RB + 1):
    for x in range(RX - RA, RX + RA + 1):
        e = ((x - RX) / RA) ** 2 + ((y - RY) / RB) ** 2
        if e > 1:
            continue
        t = firelight(x, y)
        if e > 0.86:
            c = P["rug0"]
        elif e > 0.74:
            c = P["rugg"] if (x + y) % 3 else P["rug1"]
        elif e > 0.66:
            c = P["rug1"]
        else:
            c = ramp(x, y, 0.3 + t * 0.6, [P["rug0"], P["rug1"], P["rug2"]])
            if 0.3 < e < 0.36 and (x // 2) % 3 == 0:
                c = P["rugc"]
            if e < 0.06:
                c = P["rugg"]
        px[x, y] = c

# ---- window with snowy night ---------------------------------------------------------------
WX0, WY0, WX1, WY1 = 36, 26, 94, 92
for y in range(WY0, WY1 + 1):
    for x in range(WX0, WX1 + 1):
        t = (y - WY0) / (WY1 - WY0)
        px[x, y] = ramp(x, y, t * 0.95, [P["sky0"], P["sky1"], P["sky2"], P["sky3"]])
for _ in range(26):  # stars
    put(rnd.randint(WX0 + 1, WX1 - 1), rnd.randint(WY0 + 1, WY0 + 36), P["snow2"] if rnd.random() < 0.7 else P["moon1"])
# moon (crescent) top right
MX, MY = WX1 - 12, WY0 + 10
for y in range(MY - 5, MY + 6):
    for x in range(MX - 5, MX + 6):
        if (x - MX) ** 2 + (y - MY) ** 2 <= 25 and (x - MX + 2) ** 2 + (y - MY + 1) ** 2 > 16:
            put(x, y, P["moon1"] if x > MX else P["moon0"])
# distant hills + pines
for x in range(WX0, WX1 + 1):
    hy = int(WY1 - 16 + 4 * math.sin(x * 0.11) + 2 * math.sin(x * 0.31))
    for y in range(hy, WY1 + 1):
        put(x, y, ramp(x, y, (y - hy) / 14, [P["snow3"], P["snow2"], P["snow1"]]))
for cx, base, hgt in [(44, 80, 14), (52, 78, 18), (60, 81, 11), (77, 79, 16), (86, 80, 12), (69, 82, 9)]:
    for i in range(hgt):
        half = 1 + i * 4 // hgt + (1 if i % 3 == 2 else 0)
        for dx in range(-half, half + 1):
            put(cx + dx, base - hgt + i, P["pine1"] if dx < 0 else P["pine0"])
            if i % 3 == 0 and abs(dx) == half and i > 2:
                put(cx + dx, base - hgt + i, P["snow2"])
    put(cx, base - hgt - 1, P["pine0"])
# cottage glow far away
rect(56, 84, 61, 88, P["pine0"])
put(58, 86, P["lamp2"]); put(59, 86, P["lamp2"])
for x in range(55, 63):
    put(x, 83, P["snow3"])
# frame, mullions, sill with snow
for t in range(3):
    c = [P["frame1"], P["frame2"], P["frame0"]][t]
    rect(WX0 - 3 + t, WY0 - 3 + t, WX1 + 3 - t, WY0 - 3 + t, c)
    rect(WX0 - 3 + t, WY1 + 1 + t, WX1 + 3 - t, WY1 + 1 + t, c)
    rect(WX0 - 3 + t, WY0 - 3 + t, WX0 - 3 + t, WY1 + 3 - t, c)
    rect(WX1 + 3 - t, WY0 - 3 + t, WX1 + 3 - t, WY1 + 3 - t, c)
MXC = (WX0 + WX1) // 2
rect(MXC - 1, WY0, MXC + 1, WY1, P["frame1"]); rect(MXC, WY0, MXC, WY1, P["frame2"])
MYC = WY0 + 30
rect(WX0, MYC - 1, WX1, MYC + 1, P["frame1"]); rect(WX0, MYC, WX1, MYC, P["frame2"])
for x in range(WX0, WX1 + 1):  # snow drifts in the pane corners
    d = min(x - WX0, WX1 - x)
    for k in range(max(0, 3 - d // 3)):
        put(x, WY1 - k, P["snow3"])
        put(x, MYC - 2 - k, P["snow2"]) if k < 2 and d < 4 else None
rect(WX0 - 6, WY1 + 4, WX1 + 6, WY1 + 6, P["frame2"])
rect(WX0 - 6, WY1 + 4, WX1 + 6, WY1 + 4, P["frame3"])
rect(WX0 - 5, WY1 + 7, WX1 + 5, WY1 + 7, P["frame0"])
# curtains
for side in (0, 1):
    for y in range(WY0 - 8, WY1 + 14):
        sway = int(2 * math.sin((y - WY0) * 0.08)) if y > WY0 + 20 else 0
        width = 9 + (max(0, y - (WY1 - 10)) // 3)
        for i in range(width):
            x = (WX0 - 10 + i + sway) if side == 0 else (WX1 + 10 - i - sway)
            fold = (i + (y // 7)) % 5
            cols = [P["cur0"], P["cur1"], P["cur2"], P["cur3"], P["cur2"]]
            c = cols[fold]
            if i == width - 1:
                c = P["cur0"]
            put(x, y, c)
    # tie-back
    tx = WX0 - 7 if side == 0 else WX1 + 7
    rect(tx - 4, WY1 - 2, tx + 4, WY1, P["gold1"]); rect(tx - 4, WY1 - 2, tx + 4, WY1 - 2, P["gold2"])
rect(WX0 - 14, WY0 - 10, WX1 + 14, WY0 - 9, P["frame0"])  # curtain rod
put(WX0 - 15, WY0 - 10, P["gold2"]); put(WX1 + 15, WY0 - 10, P["gold2"])

# ---- study desk with lamp, books and an open notebook ---------------------------------------
DX0, DX1, DY = 8, 104, 118
rect(DX0, DY, DX1, DY + 3, P["man2"]); rect(DX0, DY, DX1, DY, P["man3"]); rect(DX0, DY + 3, DX1, DY + 3, P["man0"])
rect(DX0 + 2, DY + 4, DX1 - 2, DY + 13, P["man1"])  # apron + drawers
rect(DX0 + 2, DY + 13, DX1 - 2, DY + 13, P["man0"])
for dx in (DX0 + 6, DX1 - 30):
    rect(dx, DY + 6, dx + 24, DY + 11, P["man0"]); rect(dx + 1, DY + 7, dx + 23, DY + 10, P["man2"])
    rect(dx + 11, DY + 8, dx + 13, DY + 8, P["gold2"])
for lx in (DX0 + 2, DX1 - 5):
    rect(lx, DY + 14, lx + 3, 160, P["man1"]); rect(lx, DY + 14, lx, 160, P["man2"]); rect(lx + 3, DY + 14, lx + 3, 160, P["man0"])
# chair back peeking in front
rect(40, 128, 74, 131, P["man1"]); rect(40, 128, 74, 128, P["man3"])
for cx in (42, 49, 56, 63, 70):
    rect(cx, 132, cx + 2, 150, P["man1"]); rect(cx, 132, cx, 150, P["man2"])
rect(40, 150, 74, 153, P["man0"])
rect(40, 153, 42, 168, P["man1"]); rect(72, 153, 74, 168, P["man0"])
# lamp (brass base, warm shade)
LX = 22
rect(LX - 4, DY - 2, LX + 4, DY - 1, P["gold0"]); rect(LX - 3, DY - 2, LX + 3, DY - 2, P["gold1"])
rect(LX, DY - 16, LX, DY - 3, P["gold1"]); put(LX + 1, DY - 10, P["gold0"])
for i, y in enumerate(range(DY - 26, DY - 15)):
    half = 4 + i // 2
    for dx in range(-half, half + 1):
        put(LX + dx, y, ramp(LX + dx, y, 0.85 - (dx + half) / (2 * half) * 0.5 + i * 0.02, [P["lamp0"], P["lamp1"], P["lamp2"], P["lamp3"]]))
rect(LX - 9, DY - 15, LX + 9, DY - 15, P["lamp0"])
# book stack
bx, by = 32, DY - 1
for i, (col, wdt) in enumerate([("book_b", 22), ("book_r", 19), ("book_g", 21), ("book_y", 17)]):
    y0 = by - 4 * (i + 1) + 1
    x0 = bx + (i % 2) * 2
    rect(x0, y0, x0 + wdt, y0 + 3, P[col])
    rect(x0 + 1, y0 + 1, x0 + wdt - 1, y0 + 2, P["paper1"]) if i == 1 else None
    rect(x0, y0, x0 + wdt, y0, tuple(min(255, v + 40) for v in P[col]))
    rect(x0 + wdt - 3, y0, x0 + wdt - 3, y0 + 3, P["gold2"])
# upright books on the right of the desk
for i, col in enumerate(["book_r", "book_b", "book_g", "book_y", "book_b"]):
    x0 = 88 + i * 3
    hgt = 13 + (i * 7) % 5
    rect(x0, DY - hgt, x0 + 2, DY - 1, P[col]); rect(x0, DY - hgt, x0, DY - 1, tuple(min(255, v + 40) for v in P[col]))
    put(x0 + 1, DY - hgt + 3, P["gold2"])
# open notebook with pencil
NX, NY = 58, DY - 5
for y in range(NY, NY + 5):
    for x in range(NX, NX + 26):
        c = P["paper2"] if x < NX + 13 else P["paper1"]
        if x == NX + 13:
            c = P["paper0"]
        if (y - NY) % 2 == 1 and x not in (NX, NX + 25, NX + 13):
            c = P["paper0"] if x not in (NX + 1, NX + 12, NX + 14, NX + 24) else c
        put(x, y, c)
rect(NX - 1, NY + 5, NX + 26, NY + 5, P["paper0"])
for x in range(NX + 16, NX + 27):
    put(x, NY - 1 + (x - NX - 16) // 4, P["gold2"])
put(NX + 27, NY + 2, P["red2"])
# mug
rect(80, DY - 7, 85, DY - 1, P["mug1"]); rect(85, DY - 7, 85, DY - 1, P["mug0"]); put(86, DY - 5, P["mug1"]); put(87, DY - 4, P["mug1"]); put(86, DY - 3, P["mug1"])
rect(81, DY - 7, 84, DY - 7, P["log1"])

# ---- fireplace ---------------------------------------------------------------------------
FX0, FX1, FY0, FY1 = 136, 214, 66, 134
for y in range(FY0, FY1 + 1):
    row = (y - FY0) // 4
    for x in range(FX0, FX1 + 1):
        off = 4 if row % 2 else 0
        if (y - FY0) % 4 == 3 or (x - FX0 + off) % 9 == 8:
            px[x, y] = P["mortar"]
        else:
            t = 0.35 + firelight(x, y) * 0.6 + ((x * 7 + row * 13) % 5 - 2) * 0.05
            px[x, y] = ramp(x, y, t, [P["brick0"], P["brick1"], P["brick2"], P["brick3"]])
# firebox opening with arch and inner shading
HX0, HX1, HY0 = 154, 196, 90
for y in range(HY0 - 6, FY1 + 1):
    for x in range(HX0, HX1 + 1):
        cx = (HX0 + HX1) / 2
        arch = HY0 - 6 + ((x - cx) / ((HX1 - HX0) / 2)) ** 2 * 6
        if y >= arch:
            depth = min(1, (y - arch) / 30)
            px[x, y] = P["hole"] if dither(x, y, 0.7 - depth * 0.6) else P["hole1"]
# soot-darkened edge + keystone arch bricks
for x in range(HX0 - 2, HX1 + 3):
    cx = (HX0 + HX1) / 2
    arch = int(HY0 - 6 + ((x - cx) / ((HX1 - HX0) / 2)) ** 2 * 6)
    for k in (1, 2, 3):
        put(x, arch - k, P["stone1"] if (x // 4) % 2 else P["stone2"])
    put(x, arch - 4, P["mortar"])
rect(173, HY0 - 13, 177, HY0 - 9, P["stone2"]); rect(174, HY0 - 12, 176, HY0 - 10, P["stone1"])
# andirons + logs
for ax in (162, 188):
    rect(ax, 126, ax + 1, 133, P["stone0"]); rect(ax - 1, 125, ax + 2, 125, P["gold1"])
for (x0, x1, y) in [(160, 190, 129), (163, 187, 126)]:
    rect(x0, y, x1, y + 2, P["log1"]); rect(x0, y, x1, y, P["log2"]); rect(x0, y + 2, x1, y + 2, P["log0"])
    rect(x0, y, x0 + 1, y + 2, P["wain3"]); put(x0, y + 1, P["log0"])
for x in range(161, 190, 3):
    put(x, 132, P["ember"])
# hearth
rect(FX0 - 6, FY1 + 1, FX1 + 6, FY1 + 5, P["stone1"])
rect(FX0 - 6, FY1 + 1, FX1 + 6, FY1 + 1, P["stone2"])
rect(FX0 - 6, FY1 + 5, FX1 + 6, FY1 + 5, P["stone0"])
for x in range(FX0 - 6, FX1 + 7, 11):
    rect(x, FY1 + 2, x, FY1 + 4, P["stone0"])
# mantel shelf with corbels
MY0 = FY0 - 6
rect(FX0 - 8, MY0, FX1 + 8, MY0 + 5, P["man2"])
rect(FX0 - 8, MY0, FX1 + 8, MY0, P["man3"])
rect(FX0 - 8, MY0 + 5, FX1 + 8, MY0 + 5, P["man0"])
rect(FX0 - 6, MY0 + 2, FX1 + 6, MY0 + 2, P["man1"])
for cx in (FX0 - 2, FX1 - 2):
    for i in range(6):
        rect(cx, MY0 + 6 + i, cx + 5 - i, MY0 + 6 + i, P["man1"])
        put(cx, MY0 + 6 + i, P["man2"])

# garland along the mantel edge with a few berries
for x in range(FX0 - 8, FX1 + 9):
    sag = int(2.5 * (1 - math.cos((x - FX0 + 8) / 26 * 2 * math.pi)) / 2)
    for k in range(3):
        put(x, MY0 + 3 + sag + k, ramp(x, MY0 + k, 0.2 + 0.25 * k + 0.2 * dither(x, k, 0.5), [P["grn0"], P["grn1"], P["grn2"], P["grn3"]]))
    if x % 9 == 4:
        put(x, MY0 + 5 + sag, P["red2"])
# candles + clock on the mantel
for cx, hgt in [(FX0 + 2, 9), (FX0 + 7, 6), (FX1 - 6, 8)]:
    rect(cx, MY0 - hgt, cx + 2, MY0 - 1, P["cuff1"]); rect(cx + 2, MY0 - hgt, cx + 2, MY0 - 1, P["cuff0"])
    put(cx + 1, MY0 - hgt - 1, P["log0"])
rect(FX1 - 24, MY0 - 12, FX1 - 14, MY0 - 1, P["man1"]); rect(FX1 - 23, MY0 - 11, FX1 - 15, MY0 - 3, P["paper1"])
put(FX1 - 19, MY0 - 9, P["ink"]); put(FX1 - 19, MY0 - 8, P["ink"]); put(FX1 - 18, MY0 - 7, P["ink"]); put(FX1 - 17, MY0 - 7, P["ink"])
# little framed picture (a snowy hill) next to the clock
rect(FX0 + 14, MY0 - 14, FX0 + 28, MY0 - 1, P["gold1"])
rect(FX0 + 15, MY0 - 13, FX0 + 27, MY0 - 2, P["sky2"])
for x in range(FX0 + 15, FX0 + 28):
    for y in range(MY0 - 6 + int(2 * math.sin(x)), MY0 - 1):
        put(x, y, P["snow2"])
# stockings
for i, (sx, main, cuff) in enumerate([(146, "red", "cuff"), (169, "grn", "cuff"), (192, "red", "gold")]):
    top = MY0 + 6
    rect(sx + 3, top - 1, sx + 3, top, P["gold1"])  # hook
    for y in range(top + 1, top + 20):
        k = y - top
        x0 = sx + (1 if k > 13 else 0)
        x1 = sx + 6 + (min(5, k - 12) if k > 12 else 0)
        for x in range(x0, x1 + 1):
            if k < 5:
                c = P[cuff + "1"] if dither(x, y, 0.8) else P[cuff + "0"]
            else:
                stripe = (k // 3) % 2 == 0 and main == "grn"
                base = [P[main + "1"], P[main + "2"]]
                c = base[1] if x <= x0 + 1 else base[0]
                if stripe:
                    c = P["cuff1"] if dither(x, y, 0.5) else P["cuff0"]
                if main == "red" and k in (9, 10) and (x + k) % 3 == 0:
                    c = P["cuff1"]
            if x == x1 or y == top + 19:
                c = P[main + "0"] if k >= 5 else P[cuff + "0"]
            put(x, y, c)

# wreath above the mantel
WCX, WCY = 175, 34
for y in range(WCY - 14, WCY + 15):
    for x in range(WCX - 14, WCX + 15):
        d = math.hypot(x - WCX, y - WCY)
        if 7.5 <= d <= 13.5:
            ang = math.atan2(y - WCY, x - WCX)
            tuft = (math.sin(ang * 10) + 1) / 2
            t = 0.25 + 0.4 * tuft + (0.25 if y < WCY else 0) - (0.2 if d > 12.5 or d < 8.5 else 0)
            put(x, y, ramp(x, y, t, [P["grn0"], P["grn1"], P["grn2"], P["grn3"], P["grn4"]]))
for a in range(0, 360, 33):
    r = 10.5 + (a % 2)
    bxp, byp = int(WCX + r * math.cos(math.radians(a))), int(WCY + r * math.sin(math.radians(a)))
    put(bxp, byp, P["red2"]); put(bxp + 1, byp, P["red1"]); put(bxp, byp - 1, P["red3"])
# bow
for (dx, dy) in [(-5, -1), (-4, -2), (-4, -1), (-4, 0), (-3, -1), (-2, -1), (-3, 0), (-1, 0), (0, 0), (1, 0), (2, -1), (3, -1), (3, 0), (4, -2), (4, -1), (4, 0), (5, -1)]:
    put(WCX + dx, WCY + 12 + dy, P["red2"])
put(WCX, WCY + 12, P["red3"]); put(WCX, WCY + 11, P["red1"])
for k in range(5):
    put(WCX - 2 - k // 2, WCY + 13 + k, P["red1"]); put(WCX + 2 + k // 2, WCY + 13 + k, P["red1"])

# ---- Christmas tree -----------------------------------------------------------------------
TCX, TTOP, TBASE = 266, 26, 146
tree_mask = {}
tiers = [(TTOP + 4, 52, 13), (TTOP + 16, 82, 23), (TTOP + 40, 112, 32), (TTOP + 66, TBASE - 6, 40)]
for (y0, y1, half) in tiers:
    for y in range(y0, y1 + 1):
        f = (y - y0) / (y1 - y0)
        w = 2 + f * half
        edge_jag = (math.sin(y * 1.7) + math.sin(y * 0.9 + 1)) * 1.3
        for x in range(int(TCX - w - edge_jag), int(TCX + w + edge_jag) + 1):
            tree_mask[(x, y)] = (y - y0) / (y1 - y0)
# trunk
rect(TCX - 4, TBASE - 8, TCX + 4, TBASE + 2, P["trunk1"]); rect(TCX + 1, TBASE - 8, TCX + 4, TBASE + 2, P["trunk0"])
# pot / tree skirt
for y in range(TBASE + 1, TBASE + 7):
    for x in range(TCX - 30 - (y - TBASE), TCX + 31 + (y - TBASE)):
        put(x, y, P["red1"] if (x // 3 + y) % 6 else P["cuff1"])
    put(TCX - 30 - (y - TBASE), y, P["red0"])
for (x, y), f in tree_mask.items():
    rel = (x - TCX) / 40  # -1 left (fire side, lit) .. 1 right
    t = 0.65 - rel * 0.35 - f * 0.35 + (rnd.random() - 0.5) * 0.25
    # needle clumps: diagonal strokes
    if (x + 2 * y) % 5 == 0:
        t += 0.18
    if (x - 2 * y) % 7 == 0:
        t -= 0.15
    put(x, y, ramp(x, y, t, [P["grn0"], P["grn1"], P["grn2"], P["grn3"], P["grn4"]]))
# shadow cast by each tier on the one below
for (y0, y1, half), nxt in zip(tiers, tiers[1:]):
    for (x, y) in tree_mask:
        if y1 < y <= y1 + 3 and abs(x - TCX) < 2 + half + 2:
            put(x, y, P["grn0"] if y <= y1 + 1 or dither(x, y, 0.5) else P["grn1"])
# outline + drooping shadow under each tier
for (x, y) in list(tree_mask):
    for (nx, ny) in ((x + 1, y), (x - 1, y), (x, y + 1)):
        if (nx, ny) not in tree_mask and 0 <= nx < W and 0 <= ny < H:
            if ny > y:
                put(nx, ny, P["grn0"])
# garland swags across the tree
for k, (yy, amp) in enumerate([(52, 3), (78, 4), (104, 5), (128, 6)]):
    for x in range(TCX - 36, TCX + 37):
        y = int(yy + amp * math.sin((x - TCX) / 12 + k) + (x - TCX) * 0.25)
        if (x, y) in tree_mask:
            put(x, y, P["gold2"] if (x % 2) else P["gold1"])
# ornaments
orn_cols = ["red", "gold", "blue", "silv"]
orn = []
for i in range(18):
    for _ in range(40):
        x, y = rnd.randint(TCX - 36, TCX + 36), rnd.randint(TTOP + 14, TBASE - 10)
        if (x, y) in tree_mask and (x - 2, y) in tree_mask and (x + 2, y + 2) in tree_mask and all(abs(x - a) + abs(y - b) > 8 for a, b in orn):
            orn.append((x, y))
            col = orn_cols[i % 4]
            ramp_c = [P[col + "0"], P[col + "1"], P[col + "2"]]
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    put(x + dx, y + dy, ramp_c[1])
            put(x - 1, y - 1, ramp_c[2]); put(x + 1, y + 1, ramp_c[0]); put(x, y + 1, ramp_c[0]); put(x, y - 2, P["gold1"])
            break
# star
for (dx, dy) in [(0, -4), (0, -3), (-1, -2), (0, -2), (1, -2), (-4, -1), (-3, -1), (-2, -1), (-1, -1), (0, -1), (1, -1), (2, -1), (3, -1), (4, -1),
                 (-2, 0), (-1, 0), (0, 0), (1, 0), (2, 0), (-2, 1), (-1, 1), (1, 1), (2, 1), (-3, 2), (-2, 2), (2, 2), (3, 2)]:
    put(TCX + dx, TTOP + 2 + dy, P["gold2"] if dx <= 0 else P["gold1"])
put(TCX, TTOP + 1, P["gold3"]); put(TCX - 1, TTOP + 2, P["gold3"])

# presents under the tree
def present(x0, y0, w, h, box, ribbon):
    rect(x0, y0, x0 + w, y0 + h, P[box + "1"])
    rect(x0, y0, x0 + w, y0, P[box + "2"])
    rect(x0, y0, x0, y0 + h, P[box + "2"])
    rect(x0 + w, y0, x0 + w, y0 + h, P[box + "0"])
    rect(x0, y0 + h, x0 + w, y0 + h, P[box + "0"])
    mx = x0 + w // 2
    rect(mx, y0, mx, y0 + h, P[ribbon + "2"]); rect(x0, y0 + h // 2, x0 + w, y0 + h // 2, P[ribbon + "2"])
    put(mx - 2, y0 - 1, P[ribbon + "2"]); put(mx - 1, y0 - 2, P[ribbon + "2"]); put(mx + 1, y0 - 2, P[ribbon + "2"]); put(mx + 2, y0 - 1, P[ribbon + "2"]); put(mx, y0 - 1, P[ribbon + "1"])

present(236, 140, 16, 12, "red", "gold")
present(286, 138, 18, 14, "blue", "silv")
present(252, 146, 13, 9, "grn", "red")
present(272, 147, 12, 8, "gold", "red")
present(298, 150, 11, 8, "red", "silv")
present(226, 152, 12, 9, "silv", "red")

# ---- string lights (positions only; bulbs are drawn at runtime) --------------------------------
string_lights = []
wire = set()
anchors = [0, 64, 128, 192, 256, 320]
for a, b in zip(anchors, anchors[1:]):
    for x in range(a, b):
        u = (x - a) / (b - a)
        y = int(15 + 9 * math.sin(u * math.pi))
        wire.add((x, y))
        put(x, y, P["pine0"])
        if (x - a) % 8 == 4:
            string_lights.append([x, y + 2])
for a in anchors:
    put(a, 14, P["gold1"]); put(a, 15, P["gold0"])
for x, y in string_lights:
    put(x, y - 1, P["pine0"])

tree_lights = []
for (x, y) in sorted(tree_mask):
    pass
cands = [(x, y) for (x, y) in tree_mask if (x, y + 1) in tree_mask and (x + 1, y) in tree_mask]
rnd.shuffle(cands)
for (x, y) in cands:
    if len(tree_lights) >= 34:
        break
    if all(abs(x - a) + abs(y - b) > 7 for a, b in tree_lights + [list(o) for o in orn]):
        tree_lights.append([x, y])

OUT.mkdir(parents=True, exist_ok=True)
img.save(OUT / "room.png", optimize=True)

# ---- fire sprite sheet (8 frames, 34x34) ----------------------------------------------------
FW, FH, FRAMES = 34, 34, 8
fire_pal = [None, hexc("5a140c"), hexc("a02a10"), hexc("e05a18"), hexc("f49a2a"), hexc("ffd25a"), hexc("fff4c0")]
sheet = Image.new("RGBA", (FW * FRAMES, FH), (0, 0, 0, 0))
sp = sheet.load()
for f in range(FRAMES):
    ph = f / FRAMES * 2 * math.pi
    for y in range(FH):
        v = 1 - y / (FH - 1)  # 0 bottom .. 1 top
        for x in range(FW):
            u = (x - FW / 2 + 0.5) / (FW / 2)
            # three tongues that sway out of phase; loops every 8 frames
            heat = 0.0
            for k, (cx, amp, hgt) in enumerate([(-0.45, 0.10, 0.70), (0.05, 0.14, 1.0), (0.5, 0.10, 0.62)]):
                sway = amp * math.sin(ph + k * 2.1 + v * 3.2) * v
                h = hgt * (0.86 + 0.14 * math.sin(ph * (1 if k % 2 else 2) + k))
                width = 0.42 * (1 - v / h) ** 0.7 if v < h else 0
                d = abs(u - cx - sway)
                if width > 0 and d < width:
                    heat = max(heat, (1 - d / width) * (1 - v / h) ** 0.5)
            heat += 0.12 * math.sin(x * 1.3 + ph * 2) * math.sin(y * 0.9 - ph * 3) * heat
            lvl = int(heat * 7.2)
            if heat > 0.05:
                lvl = max(1, min(6, lvl))
                if 0 < lvl < 6 and dither(x, y + f, heat * 7.2 - int(heat * 7.2)):
                    lvl = min(6, lvl + 1)
                sp[f * FW + x, y] = fire_pal[lvl] + (255,)
    # a couple of sparks drifting up
    for s in range(3):
        sy = int((FH - 1) - ((f * 4 + s * 11) % FH))
        sx = int(FW / 2 + 9 * math.sin(s * 2.3 + f * 0.8))
        if 0 <= sx < FW and 0 <= sy < FH // 2 and sp[f * FW + sx, sy][3] == 0:
            sp[f * FW + sx, sy] = fire_pal[5] + (255,)
sheet.save(OUT / "fire.png", optimize=True)

# ---- warm glow overlay (banded, dithered, alpha) ---------------------------------------------
glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
gp = glow.load()
for y in range(H):
    for x in range(W):
        d = math.hypot((x - FIRE_X) * 0.75, (y - FIRE_Y) * 1.0)
        t = max(0.0, 1 - d / 120)
        band = int(t * 5 + (BAYER[y % 4][x % 4] / 16 - 0.5) * 0.9)
        if band > 0:
            gp[x, y] = (255, 150, 60, min(255, band * 22))
        # lamp pool on the desk
        dl = math.hypot((x - 22) * 0.9, (y - 112) * 1.6)
        tl = max(0.0, 1 - dl / 40)
        bl = int(tl * 4 + (BAYER[y % 4][x % 4] / 16 - 0.5) * 0.9)
        if bl > 0 and band <= 0:
            gp[x, y] = (255, 200, 110, bl * 18)
glow.save(OUT / "glow.png", optimize=True)

scene = {
    "width": W,
    "height": H,
    "focusX": 222,
    "fire": {"x": 158, "y": 96, "w": FW, "h": FH, "frames": FRAMES},
    "window": {"x0": WX0, "y0": WY0, "x1": WX1, "y1": WY1 - 3},
    "stringLights": string_lights,
    "treeLights": tree_lights,
}
(OUT / "scene.json").write_text(json.dumps(scene, separators=(",", ":")), encoding="utf-8")
print("ok", len(string_lights), len(tree_lights))
