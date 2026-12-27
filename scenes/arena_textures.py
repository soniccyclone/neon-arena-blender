"""Small tiling textures for the arena, drawn with numpy (no downloaded images). Deterministic.

`build()` returns {name: float array (h, w, 3), sRGB 0..1, row 0 at the bottom}. 64 or 128 px, reduced to
RGB565 with an ordered dither, the usual colour depth of 2001-2005 console textures.
"""
import math, random
import numpy as np


def lattice(n, cells, rng):
    """Smooth tiling value noise, 0..1. cells = (rows, columns)."""
    cy, cx = cells if isinstance(cells, tuple) else (cells, cells)
    g = rng.random((cy, cx))
    fy, fx = np.arange(n) * cy / n, np.arange(n) * cx / n
    iy, ix = fy.astype(int), fx.astype(int)
    ty, tx = fy - iy, fx - ix
    ty, tx = (ty * ty * (3 - 2 * ty))[:, None], (tx * tx * (3 - 2 * tx))[None, :]
    a, b = g[iy][:, ix], g[iy][:, (ix + 1) % cx]
    c, d = g[(iy + 1) % cy][:, ix], g[(iy + 1) % cy][:, (ix + 1) % cx]
    return (a * (1 - tx) + b * tx) * (1 - ty) + (c * (1 - tx) + d * tx) * ty


def fractal(n, cells, rng, octaves=4):
    cy, cx = cells if isinstance(cells, tuple) else (cells, cells)
    out, amp, tot = np.zeros((n, n)), 1.0, 0.0
    for _ in range(octaves):
        if max(cy, cx) > n:
            break
        out += lattice(n, (cy, cx), rng) * amp
        tot += amp
        cy, cx, amp = cy * 2, cx * 2, amp * 0.55
    return out / tot


def ramp(t, *stops):
    """Colour ramp over evenly spaced 0-255 RGB stops."""
    t = np.clip(t, 0, 1) * (len(stops) - 1)
    s = np.array(stops, float) / 255
    i = np.minimum(t.astype(int), len(stops) - 2)
    f = (t - i)[..., None]
    return s[i] * (1 - f) + s[i + 1] * f


def stretch(a):
    return (a - a.min()) / (a.max() - a.min())


def rgb(*c):
    return np.array(c, float) / 255


def grass(n, rng):
    img = ramp(stretch(fractal(n, 4, rng)), (62, 112, 40), (88, 146, 48), (112, 168, 58))
    r = random.Random(3)
    for _ in range(620):  # blades: short upright strokes that wrap around the edges
        x, y, ln = r.randrange(n), r.randrange(n), r.randint(3, 7)
        col = rgb(*r.choice([(134, 186, 66), (52, 100, 36), (104, 164, 52), (156, 196, 82)]))
        lean = r.uniform(-0.5, 0.5)
        for k in range(ln):
            p = (y + k) % n, int(x + lean * k) % n
            img[p] = img[p] * 0.45 + col * 0.55
    return img


def path(n, rng):
    img = ramp(stretch(fractal(n, 4, rng, 5)), (168, 128, 80), (198, 160, 104), (220, 186, 128))
    r = random.Random(5)
    yy, xx = np.mgrid[0:n, 0:n]
    for _ in range(46):  # pebbles, lit from above
        x, y, s = r.uniform(0, n), r.uniform(0, n), r.uniform(1.2, 3.0)
        dx, dy = (xx - x + n / 2) % n - n / 2, (yy - y + n / 2) % n - n / 2
        d = np.hypot(dx, dy * 1.3) / s
        img[(np.hypot(dx, (dy + 1) * 1.3) / s) < 1] *= 0.72
        img[d < 1] = (rgb(206, 186, 152) * r.uniform(0.82, 1.1))
    return img


def blocks(n, rng, rows, cols, mortar, stops, seed, gap=1.6, bevel=0.16):
    """Coursed stones of uneven width."""
    r = random.Random(seed)
    img = np.empty((n, n, 3))
    img[:] = rgb(*mortar)
    grain = fractal(n, 8, rng, 4)
    rh = n / rows
    for j in range(rows):
        w = [r.uniform(0.7, 1.4) for _ in range(cols)]
        edges = np.cumsum([0] + w) / sum(w) * n + (j % 2) * n / cols / 2
        for i in range(cols):
            tone = r.random()
            x0, x1 = edges[i] + gap / 2, edges[i + 1] - gap / 2
            y0, y1 = j * rh + gap / 2, (j + 1) * rh - gap / 2
            for y in range(math.ceil(y0), math.ceil(y1)):
                for x in range(math.ceil(x0), math.ceil(x1)):
                    # knock the corners off
                    cx, cy = min(x - x0, x1 - x), min(y - y0, y1 - y)
                    if cx + cy < 1.6:
                        continue
                    c = ramp(np.array(0.25 * tone + 0.75 * grain[y, x % n]), *stops) * (0.9 + 0.2 * tone)
                    if y1 - y < 2.2 or x - x0 < 1.2:
                        c = c * (1 + bevel)
                    elif y - y0 < 2.2 or x1 - x < 1.6:
                        c = c * (1 - bevel)
                    img[y, x % n] = c
    return img


def rock(n, rng):
    a = fractal(n, 3, rng, 5)
    ridge = 1 - np.abs(fractal(n, (5, 3), rng, 4) * 2 - 1) * 2.2
    img = ramp(stretch(a), (98, 90, 86), (134, 124, 114), (166, 154, 138))
    lit = np.roll(a, 1, 0) - np.roll(a, -1, 0)  # fake relief, light from above
    img *= (1 - np.clip(ridge - 0.62, 0, 1) * 1.1)[..., None]
    return img * (1 - lit * 2.2)[..., None]


def plaster(n, rng):
    img = ramp(stretch(fractal(n, 4, rng, 5)), (214, 198, 164), (234, 222, 194), (244, 236, 214))
    lit = lattice(n, 32, rng)
    return img * (0.97 + 0.06 * (np.roll(lit, 1, 0) - lit + 0.5))[..., None]


def planks(n, rng, boards, stops, seed, gap=(48, 28, 18), joints=True):
    """Boards along U."""
    r = random.Random(seed)
    grain = fractal(n, (32, 3), rng, 3)
    img = np.empty((n, n, 3))
    bh = n // boards
    for j in range(boards):
        tone, off, joint = r.uniform(-0.22, 0.22), r.randrange(n), r.randrange(n)
        g = np.roll(grain[j * bh:(j + 1) * bh], off, 1)
        img[j * bh:(j + 1) * bh] = ramp(stretch(g) * 0.75 + 0.12 + tone, *stops)
        img[(j + 1) * bh - 2] *= 1.12
        img[j * bh] = rgb(*gap)
        img[j * bh + 1] *= 0.8
        if joints:
            img[j * bh:(j + 1) * bh, joint] = rgb(*gap)
            for dx in (-3, 3):  # nails
                img[j * bh + bh // 2, (joint + dx) % n] = rgb(*gap)
    return img


def roof(n, rng, stops, rows=6, cols=6):
    """Overlapping rounded tiles; V runs up the slope."""
    img = np.empty((n, n, 3))
    grain = fractal(n, 6, rng, 4)
    tone = np.random.default_rng(11).random((rows, cols))
    for y in range(n):
        for x in range(n):
            v = y * rows / n
            j = int(v)
            u = (x * cols / n + 0.5 * (j % 2)) % cols
            fu, fv = u % 1 - 0.5, v % 1
            lip = 0.30 * (1 - math.sqrt(max(0.0, 1 - (2 * fu) ** 2)))  # rounded lower edge
            c = ramp(np.array(0.6 * grain[y, x] + 0.4 * tone[j, int(u)]), *stops) * (1.08 - 0.5 * abs(fu) ** 1.5)
            if fv < lip:
                c = c * 0.45
            elif fv < lip + 0.12:
                c = c * 1.18
            img[y, x] = c * (1.0 - 0.28 * fv ** 2)
    return img


def crate(n, rng):
    img = planks(n, rng, 4, ((150, 98, 46), (188, 130, 66), (212, 156, 86)), 21, joints=False)
    yy, xx = np.mgrid[0:n, 0:n]
    dark = ramp(fractal(n, 8, rng, 3), (118, 72, 32), (160, 104, 50))
    brace = np.abs(xx - yy) < n * 0.075
    img[np.abs(xx - yy) < n * 0.075 + 1.5] *= 0.6
    img[brace] = dark[brace] * 1.05
    e = np.minimum(np.minimum(xx, n - 1 - xx), np.minimum(yy, n - 1 - yy))
    b = int(n * 0.13)
    img[(e >= b) & (e < b + 2)] *= 0.55
    img[e < b] = dark[e < b] * 1.18
    img[e == 0] *= 0.55
    img[e == 1] *= 1.2
    for x in (4, n - 5):
        for y in (4, n - 5):
            img[y - 1:y + 1, x - 1:x + 1] = rgb(60, 52, 48)
    return img


def container(n, rng, base):
    """Corrugated painted steel; V spans the whole side once."""
    yy, xx = np.mgrid[0:n, 0:n]
    wave = np.sin(xx / n * math.tau * 4)
    shade = 0.86 + 0.2 * np.clip(wave * 1.8, -1, 1) + 0.12 * (np.cos(xx / n * math.tau * 4) > 0.75)
    img = rgb(*base) * shade[..., None] * (0.9 + 0.2 * fractal(n, 4, rng, 4))[..., None]
    img[yy < 5] = rgb(*base) * 0.62
    img[yy >= n - 5] = rgb(*base) * 1.12
    img[(yy == 5) | (yy == n - 6)] *= 0.6
    rust = np.clip(fractal(n, (3, 12), rng, 3) * 2.2 - 0.95 - yy / n * 0.9, 0, 0.8)[..., None]
    return img * (1 - rust) + rgb(120, 62, 32) * rust


def barrel(n, rng, base):
    yy, _ = np.mgrid[0:n, 0:n]
    img = rgb(*base) * (0.84 + 0.3 * fractal(n, (3, 8), rng, 4))[..., None]
    for c in (n * 0.17, n * 0.5, n * 0.83):
        d = yy - c
        img[np.abs(d) < 3.5] = rgb(92, 88, 92)
        img[(d > 1) & (d < 3.5)] = rgb(150, 146, 150)
        img[(d < -3.4) & (d > -5.5)] *= 0.6
    return img


def metal(n, rng):
    return ramp(stretch(fractal(n, (12, 2), rng, 3)), (52, 54, 64), (78, 80, 92))


def window(n, rng):
    """Dark panes with a sky glint and a frame."""
    yy, xx = np.mgrid[0:n, 0:n] / n
    img = ramp(np.clip(yy * 0.7 + 0.35 * (np.abs(xx - yy) < 0.12), 0, 1), (16, 22, 40), (40, 58, 92), (120, 128, 150))
    e = np.minimum(np.minimum(xx, 1 - xx), np.minimum(yy, 1 - yy))
    img[(e < 0.1) | (np.abs(xx - 0.5) < 0.05) | (np.abs(yy - 0.5) < 0.05)] = rgb(96, 70, 48)
    return img


def stripes(n, rng):
    """Lighthouse paint over blockwork: V covers one white and one red band."""
    yy, xx = np.mgrid[0:n, 0:n]
    grain = fractal(n, 6, rng, 4)
    white = ramp(grain, (222, 212, 192), (252, 246, 232))
    red = ramp(grain, (176, 30, 24), (216, 52, 38))
    img = np.where((yy < n // 2)[..., None], white, red)
    course = n // 16
    joint = (yy % course == 0) | ((xx + (yy // course % 2) * 16) % 32 == 0)
    img[joint] *= 0.86
    img[(yy % course == course - 1)] *= 1.03
    streak = np.clip(fractal(n, (2, 24), rng, 2) * 2 - 1.05, 0, 1)
    return img * (1 - 0.35 * streak * (yy < n // 2))[..., None]


def water(n, rng):
    a, b = fractal(n, (6, 4), rng, 3), fractal(n, (4, 6), rng, 3)
    crest = np.clip(1 - np.abs(a - b) * 9, 0, 1) ** 2
    img = ramp(stretch(a + b), (18, 72, 118), (28, 104, 146), (44, 134, 166))
    return img + crest[..., None] * rgb(70, 84, 76)


def neon(n, rng, base):
    """Light panel: bright core lines on a slightly darker field."""
    yy, xx = np.mgrid[0:n, 0:n]
    e = np.minimum(np.minimum(xx, n - 1 - xx), np.minimum(yy, n - 1 - yy))
    img = np.ones((n, n, 1)) * rgb(*base)
    img[(yy % 16) < 2] *= 0.8
    core = (e >= 4) & (e < 8)
    img[core] = img[core] * 0.45 + 0.55
    img[e < 2] *= 0.7
    return img


def lamp(n, rng):
    yy, xx = np.mgrid[0:n, 0:n] / n
    return ramp(np.clip(1.15 - np.hypot(xx - 0.5, yy - 0.5) * 1.5, 0, 1), (255, 190, 70), (255, 226, 130), (255, 250, 220))


WOOD = ((116, 74, 40), (156, 106, 58), (190, 138, 82))
SPEC = {  # name: (size, function, args)
    "Grass": (128, grass), "Path": (128, path),
    "Paving": (128, blocks, 4, 3, (112, 104, 98), ((136, 130, 126), (160, 154, 146), (184, 176, 162)), 31, 1.8, 0.08),
    "StoneWall": (128, blocks, 6, 4, (74, 68, 68), ((116, 108, 102), (152, 142, 130), (186, 174, 154)), 32),
    "Rock": (128, rock), "Plaster": (128, plaster),
    "Wood": (128, planks, 8, WOOD, 41),
    "BoardsBlue": (64, planks, 4, ((34, 70, 116), (48, 96, 150), (74, 124, 172)), 42, (18, 30, 50), False),
    "BoardsWhite": (64, planks, 4, ((206, 198, 178), (228, 222, 206), (244, 240, 228)), 43, (110, 100, 88), False),
    "BoardsRed": (64, planks, 4, ((150, 28, 24), (184, 44, 34), (206, 66, 48)), 44, (70, 14, 14), False),
    "RoofTile": (128, roof, ((156, 56, 32), (196, 82, 46), (222, 116, 66))),
    "RoofShingle": (128, roof, ((92, 62, 42), (126, 88, 58), (158, 116, 80)), 8, 6),
    "Crate": (64, crate),
    "ContainerRed": (64, container, (206, 52, 38)), "ContainerBlue": (64, container, (40, 104, 176)),
    "BarrelRed": (64, barrel, (200, 48, 36)), "BarrelBlue": (64, barrel, (42, 100, 168)), "BarrelWood": (64, barrel, (150, 100, 54)),
    "Metal": (64, metal), "Window": (64, window), "Stripes": (128, stripes), "Water": (128, water),
    "TeamCyan": (64, neon, (30, 222, 244)), "TeamAmber": (64, neon, (255, 150, 26)), "Lamp": (64, lamp),
}

BAYER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]) / 16 - 0.47


def build():
    out = {}
    for i, (name, (n, fn, *args)) in enumerate(SPEC.items()):
        img = np.clip(fn(n, np.random.default_rng(100 + i), *args), 0, 1)
        levels = np.array([31, 63, 31])
        d = np.tile(BAYER, (n // 4, n // 4))[..., None]
        out[name] = np.clip(np.round(img * levels + d * 0.8), 0, levels) / levels
    return out
