"""Small textures for the rooftop map, drawn with numpy like those of the lighthouse map. Deterministic, 64 or 128 px, RGB565.

Shops, brands and names on the signs are made up for this game. `build()` returns {name: float array (h, w, 3), sRGB, row 0 at the bottom}.
"""
import math, random
import numpy as np
from arena_textures import BAYER, blocks, fractal, lattice, metal, neon, planks, lamp, ramp, rgb, stretch

FONT = {  # 5 x 7, top row first
    "A": "01110 10001 10001 11111 10001 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
    "D": "11110 10001 10001 10001 10001 10001 11110", "E": "11111 10000 10000 11110 10000 10000 11111",
    "F": "11111 10000 10000 11110 10000 10000 10000", "H": "10001 10001 10001 11111 10001 10001 10001",
    "I": "11111 00100 00100 00100 00100 00100 11111", "K": "10001 10010 10100 11000 10100 10010 10001",
    "L": "10000 10000 10000 10000 10000 10000 11111", "M": "10001 11011 10101 10101 10001 10001 10001",
    "N": "10001 11001 10101 10011 10001 10001 10001", "O": "01110 10001 10001 10001 10001 10001 01110",
    "P": "11110 10001 10001 11110 10000 10000 10000", "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110", "W": "10001 10001 10001 10101 10101 11011 10001",
    "Z": "11111 00001 00010 00100 01000 10000 11111", " ": "00000 00000 00000 00000 00000 00000 00000",
}


def write(img, text, cx, cy, scale, col, edge=None):
    """Text centred on (cx, cy), measured from the top left."""
    w = (len(text) * 6 - 1) * scale
    x0, y0, h = int(cx - w / 2), int(cy - 3.5 * scale), img.shape[0]
    for grow, c in ((1, edge), (0, col)):
        if c is None:
            continue
        for i, ch in enumerate(text):
            for r, row in enumerate(FONT[ch].split()):
                for k, bit in enumerate(row):
                    if bit == "1":
                        x, y = x0 + (i * 6 + k) * scale, y0 + r * scale
                        img[max(0, h - y - scale - grow):h - y + grow, max(0, x - grow):x + scale + grow] = c


def tar(n, rng):
    """Roofing felt: gravel grain, lapped sheets."""
    img = ramp(stretch(fractal(n, 4, rng, 5)), (84, 88, 104), (104, 108, 124), (124, 126, 140))
    img *= (0.90 + 0.2 * rng.random((n, n)))[..., None]
    for y in (0, n // 2):
        img[y] *= 0.62
        img[y + 1] *= 1.16
    img[:n // 2, n // 3] *= 0.72
    img[n // 2:, n * 5 // 6] *= 0.72
    return img


def pavers(n, rng):
    img = ramp(stretch(fractal(n, 5, rng, 4)), (128, 124, 128), (152, 148, 150), (172, 168, 166))
    r = random.Random(5)
    c = n // 4
    for j in range(4):
        for i in range(4):
            img[j * c:(j + 1) * c, i * c:(i + 1) * c] *= r.uniform(0.88, 1.08)
    yy, xx = np.mgrid[0:n, 0:n]
    img[(yy % c == 0) | (xx % c == 0)] *= 0.55
    img[(yy % c == c - 1) | (xx % c == 1)] *= 1.1
    return img


def slab(n, rng):
    """Raw concrete with the joints and holes of its formwork."""
    img = ramp(stretch(fractal(n, 4, rng, 5)), (132, 128, 124), (158, 152, 146), (178, 172, 164))
    img[0] *= 0.6
    img[:, 0] *= 0.6
    for y in (n // 4, n * 3 // 4):
        for x in (n // 4, n * 3 // 4):
            img[y - 1:y + 2, x - 1:x + 2] *= 0.55
    streak = np.clip(fractal(n, (2, 20), rng, 2) * 2 - 1.1, 0, 1)
    return img * (1 - 0.4 * streak)[..., None]


def unit(n, rng):
    """Painted sheet metal: a frame, louvres and a seam."""
    img = ramp(fractal(n, 5, rng, 3), (150, 158, 164), (184, 190, 194))
    yy, xx = np.mgrid[0:n, 0:n]
    e = np.minimum(np.minimum(xx, n - 1 - xx), np.minimum(yy, n - 1 - yy))
    img[e < 4] *= 0.9
    img[(e == 4) | (e == 0)] *= 0.5
    inside = (xx > 9) & (xx < n - 10) & (yy > 10) & (yy < n - 16)
    img[inside] *= np.where(yy[inside] % 6 < 3, 0.42, 0.95)[:, None]
    return img


def duct(n, rng):
    img = ramp(stretch(fractal(n, (3, 10), rng, 4)), (128, 138, 150), (166, 174, 184), (196, 202, 208))
    yy, xx = np.mgrid[0:n, 0:n]
    img[xx % (n // 2) < 2] *= 0.5
    img[(xx % (n // 2) >= 2) & (xx % (n // 2) < 4)] *= 1.15
    return img


def deck(n, rng):
    """Tread plate: worn grey steel with raised lozenges, and a seam."""
    img = ramp(fractal(n, 5, rng, 4), (112, 122, 146), (134, 144, 166), (152, 160, 180))
    yy, xx = np.mgrid[0:n, 0:n]
    cell = n // 8
    flip = (xx // cell + yy // cell) % 2 == 0
    u, v = xx % cell - cell / 2 + 0.5, yy % cell - cell / 2 + 0.5
    along, across = np.where(flip, u + v, u - v), np.where(flip, u - v, u + v)
    img[(np.abs(across) < 1.6) & (np.abs(along) < 5)] *= 1.22
    img[(np.abs(across + 2) < 1.1) & (np.abs(along) < 5)] *= 0.80
    img[yy < 2] *= 0.55
    return img


def fan(n, rng):
    img = unit(n, rng) * 0
    img[:] = rgb(160, 166, 172)
    yy, xx = np.mgrid[0:n, 0:n] - (n - 1) / 2
    r, a = np.hypot(xx, yy) / (n / 2), np.arctan2(yy, xx)
    img[r < 0.86] = rgb(34, 36, 46)
    img[(r < 0.8) & (np.sin(a * 5 + r * 2.2) > 0.1)] = rgb(96, 102, 114)
    img[(r < 0.86) & (np.abs((r * 9) % 1 - 0.5) < 0.09)] *= 1.5
    img[r < 0.16] = rgb(150, 154, 160)
    return img


def truss(n, rng, base):
    """Painted steel lattice, drawn as a picture on solid beams."""
    yy, xx = np.mgrid[0:n, 0:n]
    img = np.ones((n, n, 1)) * rgb(24, 24, 34)
    half = n // 2
    tri = np.abs((xx % n) - half)
    bar = np.abs(tri * (n - 16) / half + 8 - yy) < 5
    rail = (yy < 9) | (yy > n - 10)
    shade = (0.86 + 0.28 * fractal(n, 5, rng, 3))[..., None]
    img = np.where((bar | rail)[..., None], rgb(*base) * shade, img)
    img[(yy == 9) | (yy == n - 10) | (yy == 0)] *= 0.55
    return img


def hazard(n, rng):
    yy, xx = np.mgrid[0:n, 0:n]
    on = ((xx + yy) % (n // 2)) < n // 4
    img = np.where(on[..., None], rgb(238, 190, 40), rgb(38, 36, 40))
    return img * (0.86 + 0.22 * fractal(n, 6, rng, 3))[..., None]


def helipad(n, rng):
    img = ramp(fractal(n, 6, rng, 4), (62, 70, 92), (82, 90, 112))
    yy, xx = (np.mgrid[0:n, 0:n] - (n - 1) / 2) / (n / 2)
    r = np.hypot(xx, yy)
    paint = rgb(236, 232, 214)
    img[(r > 0.80) & (r < 0.88)] = rgb(244, 190, 48)
    img[(np.abs(np.abs(xx) - 0.27) < 0.075) & (np.abs(yy) < 0.44)] = paint
    img[(np.abs(yy) < 0.075) & (np.abs(xx) < 0.27)] = paint
    return img * (0.9 + 0.16 * lattice(n, 16, rng))[..., None]


def skylight(n, rng):
    """Lit glass in a dark frame."""
    yy, xx = np.mgrid[0:n, 0:n]
    img = ramp(stretch(fractal(n, 3, rng, 3)), (244, 188, 104), (255, 226, 158), (255, 240, 200))
    c = n // 2
    img[(yy % c < 3) | (xx % c < 3)] = rgb(48, 46, 58)
    return img


def facade(n, rng, seed, wall, cols, rows, size, lit, share, dark):
    """Windows by night. Every pane is on or off for good; the pattern repeats every tile."""
    r = random.Random(seed)
    img = np.ones((n, n, 1)) * rgb(*wall) * (0.85 + 0.3 * fractal(n, 6, rng, 4))[..., None]
    w, h = n // cols, n // rows
    pw, ph = int(w * size[0]), int(h * size[1])
    for j in range(rows):
        floor_on = r.random() < 0.18  # a cleaning crew: the whole floor is lit
        for i in range(cols):
            x, y = i * w + (w - pw) // 2, j * h + (h - ph) // 2
            on = floor_on or r.random() < share
            c = rgb(*r.choice(lit)) * r.uniform(0.62, 1.0) if on else rgb(*dark) * r.uniform(0.7, 1.4)
            img[y:y + ph, x:x + pw] = c
            if on:
                img[y:y + max(2, ph // 3), x:x + pw] *= 0.72
                if r.random() < 0.4:  # blinds
                    img[y + ph - ph // 3:y + ph, x:x + pw] *= 0.6
            img[y - 1, x:x + pw] *= 0.4
    return img


def street(n, rng):
    """The city far below: dark blocks between streets full of lamps and cars."""
    r = random.Random(8)
    img = ramp(fractal(n, 8, rng, 3), (20, 20, 38), (40, 34, 58))
    road = np.zeros((n, n), bool)
    for c in (0, n // 2):
        road[c:c + 9] = True
        road[:, c:c + 9] = True
    img[road] = rgb(120, 66, 44)
    for c in (0, n // 2):
        for k in range(0, n, 3):
            for at, col in ((2, (255, 236, 190)), (6, (255, 70, 40))):
                if r.random() < 0.55:
                    img[c + at, k] = rgb(*col)
                if r.random() < 0.55:
                    img[k, c + at] = rgb(*col)
    for _ in range(90):
        img[r.randrange(n), r.randrange(n)] = rgb(*r.choice([(255, 206, 120), (120, 200, 255), (255, 120, 190)]))
    return img


def door(n, rng):
    img = ramp(fractal(n, 5, rng, 3), (86, 60, 66), (112, 78, 82))
    yy, xx = np.mgrid[0:n, 0:n]
    e = np.minimum(np.minimum(xx, n - 1 - xx), n - 1 - yy)
    img[e < 5] = rgb(150, 150, 158)
    img[e == 5] *= 0.4
    img[(np.abs(yy - 28) < 3) & (xx > 46) & (xx < 56)] = rgb(220, 220, 210)
    img[(yy > 38) & (yy < 54) & (xx > 20) & (xx < 44)] = rgb(255, 214, 130)
    return img


def sign(size, rng, field, lines, frame, deco=None):
    """A lit panel: (text, y share from the top, scale, colour, outline or None)."""
    h, w = size
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.ones((h, w, 1)) * rgb(*field[0]) * (1 - yy / h)[..., None] + rgb(*field[1]) * (yy / h)[..., None]
    if deco:
        deco(img, xx, yy, w, h)
    for text, at, scale, col, edge in lines:
        write(img, text, w / 2, h * at, scale, rgb(*col), rgb(*edge) if edge else None)
    e = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))
    img[e < 3] = rgb(*frame)
    img[e == 3] *= 0.4
    return img


def rings(img, x, y, w, h):
    r = np.hypot(x - w * 0.5, y - h * 1.05)
    img[(r % 15 < 6) & (r > 12)] *= 1.45


def sunburst(img, x, y, w, h):
    a = np.arctan2(y - h * 1.1, x - w * 0.5)
    img[np.sin(a * 22) > 0] *= 0.72


def steam(img, x, y, w, h):
    for k in range(3):
        cx = w * (0.38 + 0.12 * k)
        img[(np.abs(x - cx - 3 * np.sin(y * 0.5)) < 1.6) & (y > h * 0.62) & (y < h * 0.92)] = rgb(255, 236, 200)


def waves(img, x, y, w, h):
    img[np.abs(y - h * 0.80 - 5 * np.sin(x * 0.28)) < 1.8] = rgb(120, 255, 214)


WALL = (66, 58, 76)
SPEC = {  # name: (size, function, args)
    "RoofFelt": (128, tar), "Pavers": (128, pavers), "Concrete": (128, slab),
    "Brick": (128, blocks, 12, 5, (70, 58, 62), ((118, 66, 62), (146, 82, 70), (170, 104, 84)), 51, 1.4, 0.08),
    "Unit": (64, unit), "Fan": (64, fan), "Duct": (64, duct), "Metal": (64, metal),
    "TrussYellow": (64, truss, (244, 176, 40)), "TrussSteel": (64, truss, (128, 142, 170)), "Hazard": (64, hazard),
    "Boards": (64, planks, 4, ((112, 78, 56), (146, 104, 72), (176, 130, 92)), 61),
    "Helipad": (128, helipad), "Skylight": (64, skylight), "Door": (64, door),
    "FacadeGlass": (128, facade, 71, (40, 52, 84), 8, 8, (0.86, 0.62), [(196, 236, 255), (150, 214, 255), (255, 232, 176)], 0.34, (30, 44, 78)),
    "FacadeBrick": (128, facade, 72, (84, 56, 66), 8, 4, (0.5, 0.52), [(255, 206, 120), (255, 178, 90), (255, 236, 190)], 0.36, (30, 28, 48)),
    "Street": (128, street),
    "TeamCyan": (64, neon, (30, 222, 244)), "TeamAmber": (64, neon, (255, 150, 26)), "Lamp": (64, lamp),
    "Red": (64, neon, (255, 52, 60)), "Pink": (64, neon, (255, 76, 178)),
    "SignHotel": ((64, 128), sign, ((70, 16, 74), (28, 12, 56)), [("HOTEL", 0.30, 3, (255, 214, 120), (120, 40, 20)), ("ORRIN", 0.70, 3, (255, 120, 190), None)], (255, 90, 170)),
    "SignPhone": ((64, 128), sign, ((20, 90, 200), (10, 34, 110)), [("BLIPTONE", 0.72, 2, (240, 250, 255), (8, 24, 70))], (120, 230, 255), rings),
    "SignSoda": ((64, 128), sign, ((255, 120, 40), (214, 30, 70)), [("KIKASODA", 0.5, 2, (255, 246, 214), (130, 10, 40))], (255, 232, 130), sunburst),
    "SignNoodle": ((64, 128), sign, ((150, 22, 26), (90, 10, 24)), [("ZUMBLE", 0.50, 2, (255, 222, 90), None), ("NOODLES", 0.80, 2, (255, 246, 220), None)], (255, 170, 60), steam),
    "SignRadio": ((64, 128), sign, ((16, 84, 80), (8, 34, 50)), [("WOBBLE FM", 0.62, 2, (170, 255, 220), None)], (90, 255, 200), waves),
    "Deck": (64, deck),
}


def build():
    out = {}
    for i, (name, (size, fn, *args)) in enumerate(SPEC.items()):
        img = np.clip(fn(size, np.random.default_rng(300 + i), *args), 0, 1)
        h, w = img.shape[:2]
        levels = np.array([31, 63, 31])
        d = np.tile(BAYER, (h // 4, w // 4))[..., None]
        out[name] = np.clip(np.round(img * levels + d * 0.8), 0, levels) / levels
    return out
