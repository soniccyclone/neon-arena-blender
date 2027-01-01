"""Rooftop map for Neon Arena (8 v 8): the roofs of a made-up city by night. Deterministic, headless:

    blender -b --python scenes/rooftops.py [-- --no-render]

Writes scenes/rooftops.blend, exports/rooftops.glb, the Godot project's assets/maps/rooftops.glb and renders/rooftops_*.png.

LAYOUT (top view, +Y up the page; Godot has z = -y). Mirrored in X; team 0 (cyan) at -X, team 1 (amber) at +X.

      x -54      -36  -31       -16.5  -8      8   16.5       31  36       54
   y 33 .   [T 10] .   |  HIGH ROOF |   | HELIPAD |   | HIGH ROOF |  . [T 10]  .
        |---------|    |   z 8.5    |===|  z 8.5  |===|   z 8.5   |   |--------|
     24 |  HOME   |====|            |   |         |   |           |===|  HOME  |
     14 |  z 6    |    '---//-------'   '----/----'   '------//---'   |  z 6   |
      8 |         |    .---//--------.  .----/----.  .-------//---.   |        |
        | spawns  |####|  MIDDLE z 6 |==| HOTEL 6 |==|  MIDDLE    |###| spawns |
     -8 |         |    '------//-----'  '----/----'  '---//-------'   |        |
    -14 |         |    .------//-----.  .----/----.  .---//-------.   |        |
        |         |====|  LOW z 4    |==| SITE  4 |==|  LOW z 4   |===|        |
    -24 '---------'    |             |  | floors 7.2, 10.4        |   '--------'
    -33                '-------------'  '---------'  '------------'
     === bridge or gangway   # covered footbridge   // ramp      everything between the roofs is a drop

Between the roofs there is nothing: whoever falls dies in the game's kill zone, whose top is at KILL_Z, and the body comes to rest on the
street far below (`BelowBody`). Gaps for a jump: 5 m is a
running jump, 6 to 8 m needs a sprint, 8.5 m (helipad to high roof) a bunny hop or a bullet jump.

As in arena.py the primitives below are the collision geometry, and the drawn meshes are made from them at the end. Everything in a group
ending in "-col" is drawn and solid, however high up it is: a player who gets there can stand there. Only trims a few cm thick are not.
"""
import bpy, math, os, random, shutil, sys
import numpy as np
from pathlib import Path
from mathutils import Vector, noise
from mathutils.bvhtree import BVHTree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scenes"))
import arena_bake as bake
import rooftops_textures
from rooftops_bake import Lamp, NightLight
_cands = [ROOT.parent / "neon-arena", ROOT.parent / "godot/neon-arena"]
GODOT_MAPS = Path(os.environ.get("NEON_ARENA_DIR") or next((c for c in _cands if c.exists()), _cands[0])) / "assets/maps"

HOME, MID, HIGH, LOW = 6.0, 6.0, 8.5, 4.0  # roof levels
KILL_Z = -5.0      # the game kills below this; nothing to stand on may reach out there above it
STREET_Z = -46.0
COVER_H = 1.41     # low cover, a little above the 1.35 m a crouching player needs and below a plain jump (1.5 m)
WALL_H = 3.6

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# ------------------------------------------------------------------ materials
MATERIALS, IMAGES = {}, {}
TEXTURES = rooftops_textures.build()


def material(name, tex, emit):
    if name in MATERIALS:
        return MATERIALS[name]
    px = TEXTURES[tex]
    img = bpy.data.images.new("T_" + tex, px.shape[1], px.shape[0])
    img.pixels.foreach_set(np.dstack([px, np.ones(px.shape[:2])]).astype(np.float32).ravel())
    img.pack()
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    node = nt.nodes.new("ShaderNodeTexImage")
    node.image = img
    nt.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 1.0
    if emit:  # marks what glows; the game draws it unlit in its texture
        mean = px.reshape(-1, 3).mean(0) ** 2.2
        bsdf.inputs["Emission Color"].default_value = (*mean, 1.0)
        bsdf.inputs["Emission Strength"].default_value = 1.0
    MATERIALS[name], IMAGES[name] = m, node
    return m


class Look:
    """Material, metres per texture repeat, how UVs are laid out, a tint for the vertex colour, and for things that carry their
    own light (`fixed`) a function from a point to that light."""
    def __init__(self, tex, metres=3.0, uv=("plane",), tint=(1, 1, 1), emit=False, fixed=None):
        self.mat, self.metres, self.uv, self.tint, self.emit, self.fixed = material("M_" + tex, tex, emit), metres, uv, tint, emit, fixed

    def with_uv(self, uv):
        out = Look.__new__(Look)
        out.__dict__.update(self.__dict__, uv=uv)
        return out


def shaft_light(p):
    """Warm from the streets below, cool towards the roofs."""
    t = min(1.0, max(0.0, (p.z - STREET_Z) / 55.0))
    return np.array((0.95, 0.60, 0.42)) * (1 - t) + np.array((0.62, 0.66, 0.92)) * t


def skyline_light(p):
    t = min(1.0, max(0.0, (p.z - STREET_Z) / 110.0))
    return np.array((0.85, 0.50, 0.46)) * (1 - t) + np.array((0.50, 0.52, 0.80)) * t


M = {k: Look(*v[0], **v[1]) for k, v in {
    "felt": (("RoofFelt",), {}), "felt_warm": (("RoofFelt",), {"tint": (1.0, 0.88, 0.80)}), "felt_blue": (("RoofFelt",), {"tint": (0.84, 0.94, 1.0)}),
    "pavers": (("Pavers",), {}), "concrete": (("Concrete",), {}), "concrete_dark": (("Concrete",), {"tint": (0.72, 0.72, 0.80)}),
    "coping": (("Concrete",), {"tint": (1.0, 0.98, 0.92)}),
    "brick": (("Brick",), {}), "unit": (("Unit", 1.5, ("fit",)), {}), "fan": (("Fan", 1.5, ("fit",)), {}),
    "duct": (("Duct", 1.5), {}), "white": (("Duct", 1.5), {"tint": (1.0, 0.98, 0.95)}), "red_paint": (("Duct", 1.5), {"tint": (1.0, 0.36, 0.30)}),
    "deck": (("Deck", 1.5), {}), "metal": (("Metal", 1.5), {}), "glass": (("Metal", 1.5), {"tint": (0.45, 0.60, 0.95)}),
    "truss_y": (("TrussYellow", 1.0, ("vfit",)), {}), "truss_s": (("TrussSteel", 1.0, ("vfit",)), {}), "hazard": (("Hazard", 1.5), {}),
    "boards": (("Boards", 1.5, ("grain",)), {}), "helipad": (("Helipad", 1.0, ("fit",)), {}), "door": (("Door", 1.0, ("fit",)), {}),
    "skylight": (("Skylight", 1.5, ("plane",)), {"emit": True}),
    "shaft_glass": (("FacadeGlass", 16.0), {"fixed": shaft_light}), "shaft_brick": (("FacadeBrick", 14.0), {"fixed": shaft_light}),
    "far_glass": (("FacadeGlass", 26.0), {"fixed": skyline_light}), "far_brick": (("FacadeBrick", 24.0), {"fixed": skyline_light}),
    "street": (("Street", 64.0), {"fixed": lambda p: np.array((0.9, 0.8, 0.8))}),
    "cyan": (("TeamCyan", 1.5, ("fit",)), {"emit": True}), "amber": (("TeamAmber", 1.5, ("fit",)), {"emit": True}),
    "lamp": (("Lamp", 1.5, ("fit",)), {"emit": True}), "red": (("Red", 1.5, ("fit",)), {"emit": True}), "pink": (("Pink", 1.5, ("fit",)), {"emit": True}),
    **{n: (("Sign" + n.capitalize(), 1.0, ("fit",)), {"emit": True}) for n in ("hotel", "phone", "soda", "noodle", "radio")},
}.items()}


def look(mat):
    return M[mat] if isinstance(mat, str) else mat


# ------------------------------------------------------------------ geometry
class Group:
    def __init__(self):
        self.verts, self.faces, self.mats = [], [], []

    def add(self, verts, faces, mats):
        n = len(self.verts)
        self.verts += [tuple(v) for v in verts]
        self.faces += [[i + n for i in f] for f in faces]
        self.mats += mats if isinstance(mats, list) else [mats] * len(faces)


GROUPS = {}


def G(name):
    return GROUPS.setdefault(name, Group())


def solid(group, mat, bottom, top, lid=None, floor=True):
    """Closed prism between two rings of 3D points. `mat`: one Look, or one per side. `lid`: the top's own."""
    n = len(bottom)
    if sum(bottom[i][0] * bottom[(i + 1) % n][1] - bottom[(i + 1) % n][0] * bottom[i][1] for i in range(n)) < 0:
        bottom, top = bottom[::-1], top[::-1]
        if isinstance(mat, list):
            mat = mat[::-1][1:] + mat[::-1][:1]
    sides = [look(m) for m in mat] if isinstance(mat, list) else [look(mat)] * n
    faces = [[i, (i + 1) % n, (i + 1) % n + n, i + n] for i in range(n)] + [list(range(n, 2 * n))]
    mats = sides + [look(lid) if lid else sides[0]]
    if floor:
        faces.append(list(range(n))[::-1])
        mats.append(sides[0])
    G(group).add(list(bottom) + list(top), faces, mats)


def rect(x0, x1, y0, y1, z):
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    return [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]


def box(group, mat, x0, x1, y0, y1, z0, z1, lid=None):
    """Sides in the order south, east, north, west when `mat` is a list."""
    solid(group, mat, rect(x0, x1, y0, y1, z0), rect(x0, x1, y0, y1, z1), lid)


def cbox(group, mat, cx, cy, z, sx, sy, sz, lid=None):
    box(group, mat, cx - sx / 2, cx + sx / 2, cy - sy / 2, cy + sy / 2, z, z + sz, lid)


def drum(group, mat, cx, cy, z, r1, r2, h, segs=8, lid=None):
    ring = lambda r, zz: [(cx + r * math.cos((i + 0.5) * math.tau / segs), cy + r * math.sin((i + 0.5) * math.tau / segs), zz) for i in range(segs)]
    lk = look(mat)
    if lk.uv[0] == "plane":
        lk = lk.with_uv(("cyl", cx, cy, max(1, round(math.tau * max(r1, r2) / lk.metres)), z, lk.metres))
    solid(group, lk, ring(r1, z), ring(r2, z + h), lid)


# ------------------------------------------------------------------ roofs, edges, bridges
COVER, LAMPS, SPOTS, HALOS = [], [], {}, []
ROOFS = []


def cover(x, y, z):
    COVER.append((x, y, z))


def spot(name, x, y, z):
    """A place worth reaching, for the sandbox (`tp`) and the tests."""
    SPOTS[name] = (x, y, z)


def lit(x, y, z, colour, power=14.0, reach=15.0):
    LAMPS.append(Lamp((x, y, z), colour, power, reach))


WARM, COOL, SODIUM = (1.0, 0.80, 0.52), (0.62, 0.80, 1.0), (1.0, 0.58, 0.24)
PINK, CYAN, AMBER = (1.0, 0.30, 0.62), (0.16, 0.86, 1.0), (1.0, 0.56, 0.12)


def roof(x0, x1, y0, y1, z, top, rim, shaft, edge=0.35):
    """A building: the roof with a pale border that shows its edge, a band of wall, and the front down to the street. Flush all the way:
    nothing sticks out that could catch somebody who falls."""
    x0, x1 = sorted((x0, x1))
    ROOFS.append((x0, x1, y0, y1, z))
    o, i = rect(x0, x1, y0, y1, z), rect(x0 + edge, x1 - edge, y0 + edge, y1 - edge, z)
    G("Roofs-col").add(o + i, [[4, 5, 6, 7]] + [[k, (k + 1) % 4, (k + 1) % 4 + 4, k + 4] for k in range(4)], [look(top)] + [M["coping"]] * 4)
    side = [[k, (k + 1) % 4, (k + 1) % 4 + 4, k + 4] for k in range(4)]
    G("Roofs-col").add(rect(x0, x1, y0, y1, z - 0.9) + o, side, look(rim))
    G("Fronts-col").add(rect(x0, x1, y0, y1, STREET_Z) + rect(x0, x1, y0, y1, z - 0.9), side, look(shaft))


def parapet(x0, y0, x1, y1, z, mat="concrete", h=COVER_H, t=0.4, pts=1, inward=(0, 0)):
    """Low wall along an axis. It is cover and part of the building, not a railing: whole stretches of every roof have none."""
    if x0 == x1:
        box("Parapets-col", mat, x0 - t / 2, x0 + t / 2, y0, y1, z, z + h, "coping")
    else:
        box("Parapets-col", mat, x0, x1, y0 - t / 2, y0 + t / 2, z, z + h, "coping")
    for i in range(pts):
        k = (i + 1) / (pts + 1)
        cover(x0 + (x1 - x0) * k + inward[0] * 0.95, y0 + (y1 - y0) * k + inward[1] * 0.95, z)


def bridge(p0, p1, z0, z1, width, top="deck", side="truss_s", depth=0.5):
    """Deck from p0 to p1 (centres of its ends, along X or Y), level or sloping."""
    (xa, ya), (xb, yb) = p0, p1
    w = width / 2
    if ya == yb:
        plan = [(xa, ya - w, z0), (xb, yb - w, z1), (xb, yb + w, z1), (xa, ya + w, z0)]
    else:
        plan = [(xa - w, ya, z0), (xa + w, ya, z0), (xb + w, yb, z1), (xb - w, yb, z1)]
    solid("Bridges-col", side, [(x, y, z - depth) for x, y, z in plan], plan, top)


# ------------------------------------------------------------------ things on the roofs
def ac(x, y, z, sx=2.0, sy=1.4, h=1.38, pts=((0, -1), (0, 1))):
    """Low cover, and the first step of most climbs."""
    cbox("Plant-col", "unit", x, y, z, sx, sy, h, "fan")
    for dx, dy in pts:
        cover(x + dx * (sx / 2 + 0.7), y + dy * (sy / 2 + 0.7), z)


def plant(x, y, z, sx=3.0, sy=2.2, h=2.5, pts=((1, 0), (-1, 0))):
    """Full cover."""
    cbox("Plant-col", "unit", x, y, z, sx, sy, h, "duct")
    for dx, dy in pts:
        cover(x + dx * (sx / 2 + 0.7), y + dy * (sy / 2 + 0.7), z)


def vents(x, y, z, s=1):
    for dx, dy in ((0, 0), (0.1, 1.0), (0.95 * s, 0.45)):
        drum("Plant-col", "duct", x + dx, y + dy, z, 0.40, 0.40, 1.38, 7, "metal")
    cover(x - 1.1 * s, y + 0.4, z)


def skylights(x, y, z, sx, sy, h=1.38):
    """A lit glass ridge: low cover, and a ramp to jump from on its long sides."""
    b = rect(x - sx / 2, x + sx / 2, y - sy / 2, y + sy / 2, z)
    t = rect(x - sx / 2, x + sx / 2, y - 0.3, y + 0.3, z + h)
    solid("Plant-col", ["skylight", "concrete", "skylight", "concrete"], b, t, "coping")
    lit(x, y - sy / 2 - 0.5, z + 0.9, WARM, 3.0, 7.0)
    lit(x, y + sy / 2 + 0.5, z + 0.9, WARM, 3.0, 7.0)
    cover(x, y - sy / 2 - 0.6, z)
    cover(x, y + sy / 2 + 0.6, z)


def stairhead(x, y, z, door_side, wall="brick", sx=3.2, sy=3.2, h=2.8, lamp=WARM):
    """The hut over a staircase. `door_side`: 0 south, 1 east, 2 north, 3 west."""
    cbox("Huts-col", wall, x, y, z, sx, sy, h, "felt")
    dx, dy = ((0, -1), (1, 0), (0, 1), (-1, 0))[door_side]
    fx, fy = x + dx * sx / 2, y + dy * sy / 2
    wide = (0.04 if dx else 1.1, 0.04 if dy else 1.1)
    cbox("Trim", "door", fx + dx * 0.02, fy + dy * 0.02, z, wide[0], wide[1], 2.15)
    cbox("Trim", "lamp", fx + dx * 0.10, fy + dy * 0.10, z + 2.32, 0.2 if dx else 0.5, 0.2 if dy else 0.5, 0.16)
    lit(fx + dx * 0.6, fy + dy * 0.6, z + 2.3, lamp, 9.0, 12.0)
    for k in range(4):
        ddx, ddy = ((0, -1), (1, 0), (0, 1), (-1, 0))[k]
        cover(x + ddx * (sx / 2 + 0.7), y + ddy * (sy / 2 + 0.7), z)


def floodlight(x, y, z, h=4.2, colour=COOL, power=20.0, reach=17.0, arm=(0, 0)):
    drum("Plant-col", "metal", x, y, z, 0.09, 0.07, h, 5)
    cbox("Plant-col", "lamp", x + arm[0] * 0.35, y + arm[1] * 0.35, z + h, 0.7, 0.7, 0.18, "metal")
    lit(x + arm[0] * 0.35, y + arm[1] * 0.35, z + h - 0.25, colour, power, reach)


def beacon(x, y, z, r=0.13):
    """Red aviation light; the game hangs a halo on it."""
    drum("Trim", "red", x, y, z, r, r, 0.3, 6)
    HALOS.append((x, y, z + 0.15))


def water_tower(s, x, y, z):
    """Legs, a walkway round the tank, the tank and its flat cone."""
    deck = z + 3.6
    for dx in (-1.45, 1.45):
        for dy in (-1.45, 1.45):
            cbox("Towers-col", "metal", x + dx, y + dy, z, 0.24, 0.24, 3.35)
            cover(x + dx * 1.55, y + dy * 1.55, z)
    drum("Towers-col", "boards", x, y, deck - 0.25, 2.5, 2.5, 0.25, 8)
    drum("Towers-col", "boards", x, y, deck, 1.6, 1.6, 1.85, 10)
    drum("Towers-col", "metal", x, y, deck + 1.85, 1.72, 0.12, 0.85, 10)
    spot("water_tower_%d" % (s > 0), x, y, deck + 2.7)
    spot("tower_walk_%d" % (s > 0), x, y + 2.05, deck)
    beacon(x, y, deck + 2.7)
    lit(x, y - 3.4, z + 2.6, WARM, 7.0, 10.0)


def billboard(s, x0, x1, y, z, face):
    """A lit panel on a frame, seen from the north. Its catwalk, two service platforms and the top edge are a way up."""
    low, high = z + 2.45, z + 6.0
    for x in (x0 + 0.6, (x0 + x1) / 2, x1 - 0.6):
        cbox("Towers-col", "metal", x, y, z, 0.3, 0.3, 2.45)
        cover(x, y + 1.0, z)
    box("Towers-col", ["truss_s", "metal", face, "metal"], x0, x1, y - 0.3, y + 0.3, low, high, "hazard")
    box("Towers-col", "truss_s", x0, x1, y + 0.3, y + 1.3, low - 0.25, low, "metal")
    end, out = (x1, 1) if s > 0 else (x0, -1)
    a, b = sorted((end + out * 0.1, end + out * 1.4))
    box("Towers-col", "truss_s", a, b, y + 0.1, y + 1.3, low + 1.05, low + 1.3, "hazard")
    box("Towers-col", "truss_s", a, b, y - 1.3, y - 0.1, low + 2.15, low + 2.4, "hazard")
    spot("billboard_%d" % (s > 0), (x0 + x1) / 2, y, high)
    spot("catwalk_%d" % (s > 0), (x0 + x1) / 2, y + 0.8, low)
    for k in (0.2, 0.5, 0.8):
        lit(x0 + (x1 - x0) * k, y + 1.9, low + 1.8, (1.0, 0.62, 0.42) if face == "soda" else (0.45, 0.72, 1.0), 9.0, 14.0)
    return (end + out * 0.75, y)


# ------------------------------------------------------------------ the two halves
def half(s):
    team, glow = ("cyan", CYAN) if s < 0 else ("amber", AMBER)
    X = lambda v: s * v
    side = lambda name: name + "_%d" % (s > 0)

    # --- the buildings; the two halves differ in dress only
    roof(X(36), X(54), -24, 24, HOME, "felt_blue" if s < 0 else "felt_warm", "concrete", "shaft_glass" if s < 0 else "shaft_brick")
    roof(X(16.5), X(31), 14, 33, HIGH, "pavers", "concrete", "shaft_brick" if s < 0 else "shaft_glass")
    roof(X(13), X(31), -8, 8, MID, "felt", "brick", "shaft_brick")
    roof(X(11), X(31), -32, -14, LOW, "felt_warm" if s < 0 else "felt_blue", "concrete", "shaft_glass" if s < 0 else "shaft_brick")
    roof(X(34.5), X(40), 28, 33.5, 10.0, "felt", "brick", "shaft_brick")

    # --- ways across
    bridge((X(36), 18.75), (X(31), 18.75), HOME, HIGH, 3.6)
    bridge((X(36), -19.25), (X(31), -19.25), HOME, LOW, 3.6)
    bridge((X(21.75), 8), (X(21.75), 14), MID, HIGH, 3.6)
    bridge((X(23.75), -8), (X(23.75), -14), MID, LOW, 3.6)
    bridge((X(16.5), 20.75), (X(8), 20.75), HIGH, HIGH, 3.6)
    bridge((X(13), 4.75), (X(8), 4.75), MID, MID, 3.6)
    bridge((X(11), -18.0), (X(7), -18.0), LOW, LOW, 3.8, "boards", "truss_y")
    box("Bridges-col", "truss_y", X(8), X(13), -6.2, -5.75, MID - 0.45, MID, "hazard")   # a bare girder: players only
    # pipes along one side of the long footbridge: low cover on the longest lane
    box("Bridges-col", "duct", X(9.5), X(15), 22.05, 22.5, HIGH, HIGH + COVER_H)
    cover(X(12.2), 21.4, HIGH)
    # covered footbridge home - middle: 5 m of close quarters, with a flat roof on top
    bridge((X(36), 0), (X(31), 0), HOME, MID, 3.8)
    a, b = X(31), X(36)
    for y in (-1.8, 1.8):
        box("Huts-col", "deck", a, b, y - 0.1, y + 0.1, HOME, HOME + 1.40)
        box("Huts-col", "deck", a, b, y - 0.1, y + 0.1, HOME + 2.2, HOME + 2.75)
        for x in (31.1, 33.5, 35.9):
            cbox("Huts-col", "metal", X(x), y, HOME + 1.4, 0.2, 0.2, 0.8)
    box("Huts-col", "metal", a, b, -1.9, 1.9, HOME + 2.75, HOME + 2.95, "duct")
    box("Trim", "lamp", X(32), X(35), -0.12, 0.12, HOME + 2.69, HOME + 2.75)
    lit(X(33.5), 0, HOME + 2.4, COOL, 6.0, 9.0)

    # --- home: a wall of signs towards the enemy with three openings, a screen behind each, spawns in between
    for y0, y1 in ((-15.5, -4.2), (4.2, 15.5)):
        box("Walls-col", "concrete", X(39), X(39.5), y0, y1, HOME, HOME + WALL_H, "coping")
        box("Trim", team, X(38.94), X(39.0), y0 + 1.0, y0 + 4.2, HOME + 1.5, HOME + 2.9)
        box("Trim", team, X(38.94), X(39.0), y1 - 4.2, y1 - 1.0, HOME + 1.5, HOME + 2.9)
        box("Trim", team, X(39.5), X(39.56), y0 + 0.4, y1 - 0.4, HOME + 3.0, HOME + 3.2)
        for y in (y0 + 2.6, y1 - 2.6):
            lit(X(38.2), y, HOME + 2.2, glow, 7.0, 10.0)
            lit(X(40.4), y, HOME + 3.0, glow, 5.0, 10.0)
            cover(X(40.4), y, HOME)
            cover(X(38.1), y, HOME)
    for y0, y1 in ((14.0, 22.5), (-22.5, -14.0)):
        box("Walls-col", "brick", X(43), X(43.5), y0, y1, HOME, HOME + WALL_H, "coping")
        box("Trim", team, X(42.94), X(43.0), y0 + 1.0, y1 - 1.0, HOME + 2.2, HOME + 2.5)
        lit(X(42.2), (y0 + y1) / 2, HOME + 2.4, glow, 7.0, 10.0)
        cover(X(44.4), y0 + 1.5, HOME)
        cover(X(44.4), y1 - 1.5, HOME)
        cover(X(42.0), (y0 + y1) / 2, HOME)
    box("Huts-col", "brick", X(43), X(47.5), -3.6, 3.6, HOME, HOME + 3.0, "felt")           # stair house behind the middle opening
    box("Trim", team, X(42.94), X(43.0), -2.4, 2.4, HOME + 1.9, HOME + 2.6)
    lit(X(42.2), 0, HOME + 2.3, glow, 7.0, 10.0)
    for y in (-2.0, 2.0):
        cover(X(42.0), y, HOME)
        cover(X(48.3), y, HOME)
    cbox("Plant-col", "unit", X(45.2), 4.4, HOME, 2.0, 1.5, 1.38, "fan")                   # step to its roof
    ac(X(45.2), -4.4, HOME, 2.0, 1.5, pts=())
    spot(side("stair_house"), X(45.2), 0, HOME + 3.0)
    plant(X(48.2), 10.2, HOME, 2.4, 2.4, 2.5, ((-1, 0), (0, 1), (0, -1)))
    plant(X(48.2), -10.2, HOME, 2.4, 2.4, 2.5, ((-1, 0), (0, 1), (0, -1)))
    vents(X(52.0), 21.0, HOME, s)
    vents(X(52.0), -22.0, HOME, s)
    parapet(X(53.8), -14, X(53.8), 14, HOME, inward=(-s, 0), pts=2)
    parapet(min(X(44.5), X(54)), 23.8, max(X(44.5), X(54)), 23.8, HOME, inward=(0, -1), pts=0)
    parapet(min(X(44.5), X(54)), -23.8, max(X(44.5), X(54)), -23.8, HOME, inward=(0, 1), pts=0)
    floodlight(X(52.6), 0, HOME, 5.0, COOL, 26.0, 19.0, (-s, 0))
    floodlight(X(52.6), 16.5, HOME, 5.0, COOL, 26.0, 19.0, (-s, 0))
    floodlight(X(52.6), -16.5, HOME, 5.0, COOL, 26.0, 19.0, (-s, 0))

    # --- the high roof (north): water tower, long sight lines
    water_tower(s, X(27.0), 28.6, HIGH)
    stairhead(X(20.2), 28.0, HIGH, 0, "brick")
    ac(X(20.2), 25.6, HIGH, 2.0, 1.5, 1.38, ((0, -1),))                                    # step to the hut's roof
    plant(X(27.0), 23.6, HIGH, 3.0, 2.2, 2.5, ((1, 0), (-1, 0), (0, -1)))
    ac(X(29.6), 23.6, HIGH, 1.6, 1.6, 1.38, ())
    ac(X(25.2), 16.6, HIGH, 2.4, 1.3)
    skylights(X(19.0), 17.2, HIGH, 3.0, 2.0)
    vents(X(18.0), 31.4, HIGH, s)
    parapet(X(16.7), 24, X(16.7), 30, HIGH, inward=(s, 0), pts=2)
    parapet(min(X(21), X(30)), 32.8, max(X(21), X(30)), 32.8, HIGH, inward=(0, -1), pts=2)
    parapet(min(X(25), X(31)), 14.2, max(X(25), X(31)), 14.2, HIGH, inward=(0, 1), pts=1)
    floodlight(X(30.4), 26.4, HIGH, 4.5, COOL, 20.0, 17.0, (-s, 0))
    lit(X(22.5), 21.0, HIGH + 4.5, WARM, 16.0, 15.0)
    # the corner tower: a small roof of its own behind the high roof. Its sign keeps it from looking into the yard
    box("Walls-col", ["noodle", "metal", "metal", "metal"], X(34.5), X(40), 28, 28.4, 10.0, 13.2, "coping")
    cbox("Plant-col", "unit", X(38.6), 31.6, 10.0, 1.6, 1.6, 1.38, "fan")
    spot(side("corner_tower"), X(36.6), 31.2, 10.0)
    beacon(X(39.6), 33.1, 10.0)
    lit(X(37.2), 27.0, 11.6, (1.0, 0.45, 0.25), 8.0, 13.0)
    lit(X(36.5), 30.6, 13.0, WARM, 8.0, 10.0)

    # --- the middle roofs: close quarters
    stairhead(X(27.4), 5.0, MID, 0, "brick")
    plant(X(18.4), -0.6, MID, 3.0, 2.4, 2.5, ((1, 0), (-1, 0), (0, -1), (0, 1)))
    ac(X(18.4), -2.55, MID, 1.8, 1.4, 1.38, ())
    ac(X(24.0), -1.2, MID, 2.2, 1.5)
    ac(X(15.2), 6.4, MID, 1.6, 1.6, 1.38, ((1, 0),))
    vents(X(28.6), -5.6, MID, s)
    skylights(X(23.2), 3.6, MID, 3.2, 2.0)
    parapet(X(13.2), -3.8, X(13.2), 1.6, MID, "brick", inward=(s, 0), pts=2)
    parapet(min(X(13), X(21)), -7.8, max(X(13), X(21)), -7.8, MID, "brick", inward=(0, 1), pts=2)
    parapet(min(X(25), X(31)), 7.8, max(X(25), X(31)), 7.8, MID, "brick", inward=(0, -1), pts=0)
    floodlight(X(30.2), -7.2, MID, 4.0, PINK, 16.0, 15.0, (-s, s * 0))
    lit(X(21.0), 1.0, MID + 4.0, WARM, 13.0, 14.0)
    lit(X(15.4), -5.0, MID + 3.0, PINK, 9.0, 11.0)

    # --- the low roofs (south): glass ridges, a billboard over the outer edge
    skylights(X(16.6), -22.4, LOW, 5.0, 2.2)
    skylights(X(24.6), -25.2, LOW, 5.0, 2.2)
    plant(X(28.2), -23.2 + 7.4, LOW, 2.4, 2.2, 2.5, ((-1, 0), (0, -1)))
    ac(X(18.6), -16.4, LOW, 2.4, 1.4)
    ac(X(12.8), -26.6, LOW, 1.5, 2.2, 1.38, ((1, 0), (0, 1)))
    vents(X(21.0), -20.4, LOW, s)
    stairhead(X(28.8), -27.4, LOW, 2, "concrete_dark", 3.0, 3.0)
    end = billboard(s, *sorted((X(14.0), X(24.0))), -31.0, LOW, "soda" if s < 0 else "phone")
    cbox("Plant-col", "unit", X(23.2), -29.0, LOW, 1.5, 1.3, 1.25, "fan")                 # step to the catwalk
    parapet(min(X(11), X(19)), -14.2, max(X(11), X(19)), -14.2, LOW, inward=(0, -1), pts=2)
    parapet(X(30.8), -31, X(30.8), -23, LOW, inward=(-s, 0), pts=1)
    floodlight(X(30.2), -15.0, LOW, 4.0, SODIUM, 20.0, 16.0, (-s, 0))
    lit(X(20.0), -18.6, LOW + 4.0, SODIUM, 13.0, 14.0)


# ------------------------------------------------------------------ the centre
def helicopter(x, y, z):
    """Small and boxy, nose to the south; every part is solid."""
    ring = lambda w, l, h, off=0.0: [(x + w * math.cos((i + 0.5) * math.tau / 8), y + off + l * math.sin((i + 0.5) * math.tau / 8), z + h) for i in range(8)]
    paint = ["white"] * 4 + ["glass"] * 3 + ["white"]
    solid("Plant-col", "red_paint", ring(0.65, 1.6, 0.45), ring(1.0, 2.1, 1.05), None)
    solid("Plant-col", paint, ring(1.0, 2.1, 1.05), ring(0.6, 1.3, 2.1, 0.2), "white", False)
    solid("Plant-col", "white", rect(x - 0.28, x + 0.28, y + 1.3, y + 5.0, z + 1.15), rect(x - 0.2, x + 0.2, y + 1.3, y + 5.0, z + 1.75), "red_paint")
    box("Plant-col", "red_paint", x - 0.06, x + 0.06, y + 4.5, y + 5.3, z + 1.75, z + 2.7)
    for sx in (-0.85, 0.85):
        box("Plant-col", "metal", x + sx - 0.07, x + sx + 0.07, y - 1.7, y + 1.7, z, z + 0.14)
        for dy in (-1.0, 1.0):
            box("Plant-col", "metal", x + sx - 0.05, x + sx + 0.05, y + dy - 0.05, y + dy + 0.05, z + 0.14, z + 0.8)
    drum("Plant-col", "metal", x, y + 0.2, z + 2.1, 0.16, 0.12, 0.55, 6)
    box("Plant-col", "metal", x - 3.6, x + 3.6, y + 0.04, y + 0.36, z + 2.65, z + 2.73, "hazard")
    box("Plant-col", "metal", x - 0.16, x + 0.16, y - 3.4, y + 0.04, z + 2.65, z + 2.73, "hazard")
    box("Plant-col", "metal", x - 0.16, x + 0.16, y + 0.36, y + 3.8, z + 2.65, z + 2.73, "hazard")
    spot("rotor", x, y + 0.2, z + 2.73)
    for dx, dy in ((-1.9, 0.4), (1.9, 0.4), (-1.0, 3.4), (1.0, 3.4)):
        cover(x + dx, y + dy, z)


def centre():
    roof(-8, 8, 16, 34, HIGH, "pavers", "concrete", "shaft_glass")
    roof(-8, 8, -9, 9, MID, "felt", "brick", "shaft_brick")
    roof(-7, 7, -33, -15, LOW, "concrete", "concrete_dark", "shaft_brick")
    bridge((0, 9), (0, 16), MID, HIGH, 3.8)
    bridge((0, -9), (0, -15), MID, LOW, 3.8, "boards", "truss_y")

    # --- helipad (north)
    pad = HIGH + 0.3
    ring = lambda r, z: [(r * math.cos((i + 0.5) * math.tau / 12), 26.4 + r * math.sin((i + 0.5) * math.tau / 12), z) for i in range(12)]
    solid("Roofs-col", "hazard", ring(5.9, HIGH), ring(5.2, pad), "helipad", False)
    helicopter(0, 26.0, pad)
    for i in range(6):
        a = i * math.tau / 6
        px, py = 5.55 * math.cos(a), 26.4 + 5.55 * math.sin(a)
        cbox("Trim", "red" if i % 2 else "lamp", px, py, HIGH + 0.12, 0.2, 0.2, 0.12)
    for s in (-1, 1):
        ac(s * 5.8, 17.9, HIGH, 2.0, 1.4)
        parapet(s * 7.8, 24.5, s * 7.8, 31, HIGH, inward=(-s, 0), pts=2)
        floodlight(s * 7.3, 32.6, HIGH, 4.6, COOL, 22.0, 18.0, (0, -1))
        lit(s * 5.0, 18.6, HIGH + 3.6, WARM, 9.0, 11.0)
    box("Huts-col", ["radio", "metal", "metal", "metal"], -2.4, 2.4, 32.2, 33.6, HIGH, HIGH + 2.6, "duct")
    lit(0, 31.3, HIGH + 1.8, (0.35, 1.0, 0.8), 6.0, 9.0)
    for x in (-3.2, 3.2):
        cover(x, 32.9, HIGH)
    cbox("Plant-col", "unit", 3.4, 33.0, HIGH, 1.4, 1.4, 1.35, "fan")
    spot("radio_hut", 0, 32.9, HIGH + 2.6)

    # --- hotel (middle): a block in the sight line, its sign on top, the crane above
    top = MID + 4.2
    box("Huts-col", "brick", -3.6, 3.6, -3.4, 3.4, MID, top, "felt")
    for y, dy in ((3.42, 0.6), (-3.42, -0.6)):
        cbox("Trim", "door", 0, y, MID, 1.2, 0.04, 2.2)
        cbox("Trim", "pink", 0, y + dy * 0.08, MID + 2.6, 3.4, 0.06, 0.35)
        lit(0, y + dy * 1.6, MID + 2.7, PINK, 10.0, 12.0)
    for x in (-3.66, 3.6):
        box("Trim", "pink", x, x + 0.06, -2.6, 2.6, MID + 3.3, MID + 3.5)
        lit(x * 1.25, 0, MID + 3.2, PINK, 9.0, 11.0)
    for s in (-1, 1):  # two steps up on each side
        cbox("Plant-col", "unit", s * 4.4, s * 2.4, MID, 1.6, 1.6, 1.38, "fan")
        cbox("Plant-col", "unit", s * 4.4, s * 0.8, MID, 1.6, 1.6, 2.76, "duct")
        cover(s * 5.9, s * 1.6, MID)
        cover(s * 4.4, s * 4.0, MID)
        cover(s * 4.4, s * -1.0, MID)
        ac(s * 6.0, -6.6, MID, 1.6, 2.0, 1.38, ((1, 0), (0, 1)))
        vents(s * 4.6, 7.0, MID, s)
        parapet(min(s * 2.6, s * 6.0), -8.8, max(s * 2.6, s * 6.0), -8.8, MID, "brick", inward=(0, 1), pts=1)
        lit(s * 6.0, -5.0, MID + 3.0, WARM, 7.0, 10.0)
        lit(s * 6.0, 6.0, MID + 3.0, WARM, 7.0, 10.0)
    spot("hotel_roof", 0, -1.6, top)
    for x in (-2.2, 2.2):
        cbox("Towers-col", "metal", x, 2.4, top, 0.2, 0.3, 0.75)
    box("Towers-col", ["hotel", "metal", "hotel", "metal"], -2.9, 2.9, 2.15, 2.65, top + 0.75, top + 2.8, "hazard")
    cbox("Plant-col", "unit", -2.3, 1.2, top, 1.5, 1.5, 1.40, "fan")
    spot("hotel_sign", 1.9, 2.4, top + 2.8)
    lit(0, 1.0, top + 2.0, (1.0, 0.45, 0.6), 7.0, 10.0)
    lit(0, 4.2, top + 2.0, (1.0, 0.45, 0.6), 7.0, 12.0)

    # --- building site (south): two bare floors over the roof, and the crane
    f2, f3, jib = 7.2, 10.4, top + 4.2
    box("Site-col", "concrete", -6.5, 6.5, -33, -24, f2 - 0.3, f2)
    bridge((0, -17.6), (0, -24), LOW, f2, 3.2, "boards", "truss_y", 0.3)
    for x in (-6.1, 6.1):
        for y in (-32.6, -28.4, -24.4):
            cbox("Site-col", "concrete_dark", x, y, LOW, 0.5, 0.5, f2 - 0.3 - LOW)
            cover(x * 0.84, y + 0.2, LOW)
    for s in (-1, 1):
        box("Site-col", "concrete", s * 2.6, s * 6.5, -33, -28, f3 - 0.3, f3)
        for x, y in ((s * 6.1, -32.6), (s * 6.1, -28.4), (s * 3.0, -32.6)):
            cbox("Site-col", "concrete_dark", x, y, f2, 0.4, 0.4, f3 - 0.3 - f2)
        cbox("Site-col", "boards", s * 5.2, -25.2, f2, 1.5, 1.5, 1.35)
        cbox("Site-col", "boards", s * 5.6, -26.9, f2, 1.4, 1.5, 2.65)
        cover(s * 3.9, -25.3, f2)
        cover(s * 4.3, -27.0, f2)
        cover(s * 4.6, -30.5, f2)
        cbox("Site-col", "boards", s * 4.6, -21.4, LOW, 1.6, 1.6, 1.38)
        cbox("Site-col", "duct", s * 4.2, -16.0, LOW, 2.6, 0.9, 1.38)
        cover(s * 4.6, -22.9, LOW)
        cover(s * 3.2, -21.4, LOW)
        cover(s * 4.2, -17.2, LOW)
        cover(s * 2.2, -29.0, LOW)
        spot("site_floor_%d" % (s > 0), s * 4.6, -30.0, f3)
        floodlight(s * 6.4, -16.0, LOW, 4.4, SODIUM, 22.0, 17.0, (-s, 0))
        lit(s * 4.4, -27.6, f2 - 0.6, SODIUM, 5.0, 9.0)
        lit(s * 3.6, -27.0, f3 + 1.8, SODIUM, 9.0, 11.0)
    # crane: mast, two platforms, cab, jib, counterweight
    cbox("Crane-col", ["truss_y"] * 4, 0, -30.5, LOW, 1.3, 1.3, jib - 0.7 - LOW)
    box("Crane-col", "truss_y", -1.7, 1.7, -32.1, -28.9, f3 + 1.05, f3 + 1.3, "hazard")
    box("Crane-col", ["red_paint", "glass", "glass", "glass"], 0.8, 2.2, -29.8, -27.8, jib - 1.45, jib - 0.02, "red_paint")
    box("Crane-col", "truss_y", -0.6, 0.6, -38.0, 12.0, jib - 0.7, jib, "deck")
    box("Crane-col", "concrete_dark", -1.1, 1.1, -38.0, -35.6, jib - 1.9, jib - 0.7)
    beacon(0, 11.7, jib)
    beacon(0, -30.5, jib)
    spot("crane_jib", 0, -10.0, jib)
    spot("crane_cab", 1.5, -28.8, jib)
    # its load, hanging over the drop between hotel and site
    box("Crane-col", "red_paint", -1.3, 1.3, -14.4, -9.6, jib - 6.2, jib - 3.9, "hazard")
    cbox("Crane-col", "metal", 0, -12.0, jib - 3.9, 0.1, 0.1, 3.2)
    lit(0, -17.0, jib - 5.5, SODIUM, 7.0, 10.0)
    spot("crane_load", 0, -13.2, jib - 3.9)
    return jib


# ------------------------------------------------------------------ pickups
# Number of the `pickup_NN` marker: (x, y, z of the roof). Numbers come from `tools/ticket.sh reserve <issue> pickup` in the game repo.
PICKUPS = {
    7: (0.0, 19.0, HIGH),      # sniper rifle: helipad, at the top of the stairs
    8: (0.0, -26.6, 7.2),      # sniper rifle: upper floor of the building site
    9: (0.0, -6.4, MID),       # hammer: hotel roof, south side
    10: (0.0, -27.0, LOW),     # heavy pistol: under the site's floor
    11: (-41.2, 0.0, HOME),    # volt rifle: inside each home, at the middle opening
    12: (41.2, 0.0, HOME),
    19: (-49.9, 0.0, HOME),    # shotgun: behind the stair house in the middle of each home
    20: (49.9, 0.0, HOME),
}


# ------------------------------------------------------------------ vantage points: where bots with a long-range weapon go
# One line each, for the west team: name, x, y, z of the roof, heading in degrees (0 = towards the enemy, east; 90 = north). The east
# team gets the mirror image. They become `vantage_NN` empties whose forward (local +Y) is the view. A place should overlook ground
# 12 to 45 m away, have cover in front of it if possible, and be walkable for bots: `vantages()` below checks the first and the last.
VANTAGES = [
    ("helipad, over the stairs", -4.1, 17.3, HIGH, -50),
    ("helipad, end of the parapet", 6.9, 23.4, HIGH, 0),
    ("high roof, end of the parapet", -17.6, 23.2, HIGH, -5),
    ("high roof, south corner", -17.4, 15.3, HIGH, -35),
    ("site, upper floor, front", 3.9, -25.3, 7.2, 35),
    ("site, upper floor, rear", 4.6, -30.5, 7.2, 10),
    ("hotel, south parapet", 3.6, -7.9, MID, -40),
    ("middle roof, rim", -14.1, -1.1, MID, 0),
    ("middle roof, south parapet", -17.0, -7.0, MID, -35),
]
VANTAGE_MIN_VIEW = 18   # cover points in view, 12 to 45 m away


def pickup_pads():
    for x, y, z in PICKUPS.values():
        ring = lambda r, h: [(x + r * math.cos((i + 0.5) * math.tau / 8), y + r * math.sin((i + 0.5) * math.tau / 8), z + h) for i in range(8)]
        steps = [ring(0.80, 0.0), ring(0.72, 0.035), ring(0.60, 0.035), ring(0.52, 0.035)]
        for (a, b), mat in zip(zip(steps, steps[1:]), ("metal", "metal", "lamp")):
            G("Trim").add(a + b, [(i, (i + 1) % 8, (i + 1) % 8 + 8, i + 8) for i in range(8)], M[mat])
        G("Trim").add(steps[-1], [tuple(range(8))], M["metal"])


# ------------------------------------------------------------------ the city around, all of it below the kill zone or far away
def open_box(group, mat, lid, x0, x1, y0, y1, z0, z1):
    """Only the sides that face the map, and the top if it can be seen from the roofs."""
    r0, r1 = rect(x0, x1, y0, y1, z0), rect(x0, x1, y0, y1, z1)
    faces, mats = [], []
    for k, seen in enumerate((y0 > 0, x1 < 0, y1 < 0, x0 > 0)):
        if seen or (k in (0, 2) and y0 < 0 < y1 and False):
            faces.append([k, (k + 1) % 4, (k + 1) % 4 + 4, k + 4])
            mats.append(look(mat))
    if z1 < 14:
        faces.append([4, 5, 6, 7])
        mats.append(look(lid))
    G(group).add(r0 + r1, faces, mats)


def city():
    r = random.Random("city")
    street = rect(-420, 420, -420, 420, STREET_Z)
    G("Street").add(street, [[0, 1, 2, 3]], M["street"])
    # Who falls off a roof dies on the way down and comes to rest on the street, or on the roof of a neighbour: both are solid.
    # "Below" is collision only, apart from the "-col" groups: the light, the checks and the navmesh of the roofs know nothing of it.
    G("Below").add(street, [[0, 1, 2, 3]], M["street"])
    # neighbours: their roofs lie below the kill zone's top, so nobody ever lands on one alive
    dark = Look("RoofFelt", 6.0, tint=(1, 1, 1), fixed=lambda p: np.array((0.16, 0.14, 0.26)))
    for gx in range(-4, 5):
        for gy in range(-3, 4):
            cx, cy = gx * 30 + r.uniform(-4, 4), gy * 32 + r.uniform(-4, 4)
            w, d = r.uniform(8, 12), r.uniform(8, 12)
            if abs(cx) < 54 + 7 + w and abs(cy) < 35 + 7 + d:
                continue
            wall, roof_z = r.choice(("far_glass", "far_brick")), r.uniform(-30, KILL_Z - 5)
            open_box("Skyline", wall, dark, cx - w, cx + w, cy - d, cy + d, STREET_Z, roof_z)
            G("Below").add(rect(cx - w, cx + w, cy - d, cy + d, STREET_Z) + rect(cx - w, cx + w, cy - d, cy + d, roof_z),
                           [[k, (k + 1) % 4, (k + 1) % 4 + 4, k + 4] for k in range(4)] + [[4, 5, 6, 7]], dark)
    # the skyline: taller the farther away
    for ring_r, count, lo, hi in ((150, 26, -8, 22), (215, 32, 6, 52), (300, 34, 20, 92)):
        for i in range(count):
            a = (i + r.uniform(-0.35, 0.35)) * math.tau / count
            x, y = ring_r * 1.12 * math.cos(a), ring_r * math.sin(a)
            w, d = r.uniform(9, 17), r.uniform(9, 17)
            h = lo + (hi - lo) * r.random() ** 1.6
            open_box("Skyline", r.choice(("far_glass", "far_glass", "far_brick")), dark, x - w, x + w, y - d, y + d, STREET_Z, h)
            if r.random() < 0.35:  # a set-back top storey
                open_box("Skyline", "far_glass", dark, x - w * 0.55, x + w * 0.55, y - d * 0.55, y + d * 0.55, h, h + r.uniform(5, 16))
    for x, y, z, w, name in ((-46, 148, 6, 15, "radio"), (60, 142, 0, 13, "hotel"), (24, -150, 4, 14, "noodle"), (-70, -140, 2, 13, "phone")):
        f = 1 if y > 0 else -1
        ring = [(x - w * f, y, z), (x + w * f, y, z), (x + w * f, y, z + w), (x - w * f, y, z + w)]
        G("Skyline").add(ring, [[0, 1, 2, 3]], M[name])


# ------------------------------------------------------------------ build
for sgn in (-1, 1):
    half(sgn)
JIB = centre()
pickup_pads()
city()

coll = bpy.data.collections.new("Rooftops")
scene.collection.children.link(coll)


def body_mesh(name, g):
    me = bpy.data.meshes.new(name.removesuffix("-col") + "_body")
    me.from_pydata(g.verts, [], g.faces)
    me.update()
    return me


BODIES = {name: body_mesh(name, g) for name, g in GROUPS.items()}


def triangles_of(name):
    me = BODIES[name]
    me.calc_loop_triangles()
    return [(tuple(t.vertices), t.polygon_index) for t in me.loop_triangles]


def tree_of(names):
    v, t = [], []
    for name in names:
        t += [[i + len(v) for i in tri] for tri, _ in triangles_of(name)]
        v += GROUPS[name].verts
    return v, t


SOLIDS = [n for n in GROUPS if n.endswith("-col")]
SOLID = BVHTree.FromPolygons(*tree_of(SOLIDS))
DOWN = Vector((0, 0, -1))
errors = []


# ------------------------------------------------------------------ empties
def floor_z(x, y, z):
    hit = SOLID.ray_cast(Vector((x, y, z + 0.6)), DOWN)[0]
    return hit.z if hit is not None and abs(hit.z - z) < 0.5 else None


def clear(x, y, z, radius=0.42):
    for h in (0.55, 0.9, 1.35):
        if SOLID.find_nearest(Vector((x, y, z + h)), radius)[0] is not None:
            return False
    above = SOLID.ray_cast(Vector((x, y, z + 1.0)), -DOWN)[1]
    if above is not None and above.z > 0:  # the lid of something seen from below: this is inside it
        return False
    hit = SOLID.ray_cast(Vector((x, y, z + 1.8)), DOWN)[0]
    return hit is not None and abs(hit.z - z) < 0.12


def empty(name, loc, rot_z=0.0):
    o = bpy.data.objects.new(name, None)
    o.empty_display_type = "ARROWS"
    o.location = loc
    o.rotation_euler.z = rot_z
    coll.objects.link(o)


def sees(a, b):
    d = b - a
    return SOLID.ray_cast(a, d.normalized(), d.length - 0.05)[0] is None


SPAWNS = {0: [], 1: []}
SPAWN_PLAN = [(45.8, 6.6), (50.6, 5.2), (45.6, 12.4), (51.2, 10.0), (46.4, 17.6), (50.6, 16.0)]
for team, s in ((0, -1), (1, 1)):
    for i, (x, y) in enumerate(SPAWN_PLAN + [(x, -y) for x, y in SPAWN_PLAN]):
        name = "spawn_t%d_%02d" % (team, i + 1)
        z = floor_z(s * x, y, HOME)
        if z is None or not clear(s * x, y, z, 0.5):
            errors.append("bad spawn %s" % name)
            continue
        empty(name, (s * x, y, z), math.radians(90 * s))  # forward = local +Y = Godot -Z: towards the enemy
        SPAWNS[team].append(Vector((s * x, y, z)))
covers = []
for x, y, z0 in COVER:
    for rad, ang in [(0, 0)] + [(r, a) for r in (0.25, 0.5, 0.75) for a in range(0, 360, 30)]:
        nx, ny = x + rad * math.cos(math.radians(ang)), y + rad * math.sin(math.radians(ang))
        z = floor_z(nx, ny, z0)
        # not on the very edge of a roof either, where a bot's next step could be its last
        safe = z is not None and all(floor_z(nx + dx, ny + dy, z) is not None or not clear(nx + dx, ny + dy, z, 0.05) for dx, dy in ((0.7, 0), (-0.7, 0), (0, 0.7), (0, -0.7)))
        if safe and clear(nx, ny, z, 0.52):  # the navmesh keeps 0.4 m from walls, rounded up to its cells
            if all((Vector((nx, ny, z)) - c).length > 0.9 for c in covers):
                covers.append(Vector((nx, ny, z)))
            break
    else:
        print("dropped cover point %.1f %.1f %.1f" % (x, y, z0))
for i, c in enumerate(covers):
    empty("cover_%02d" % (i + 1), c)
for number, (x, y, z0) in PICKUPS.items():
    z = floor_z(x, y, z0)
    if z is None or not clear(x, y, z, 0.5):
        errors.append("bad pickup %d" % number)
    empty("pickup_%02d" % number, (x, y, z0))


def vantages():
    """`vantage_NN`: odd numbers for the west team, even ones for the east."""
    number = 0
    for name, x, y, z0, heading in VANTAGES:
        for side in (1, -1):
            number += 1
            z = floor_z(side * x, y, z0)
            if z is None or not clear(side * x, y, z, 0.5):
                errors.append("vantage %d (%s): no room to stand" % (number, name))
                continue
            at = Vector((side * x, y, z))
            eye = at + Vector((0, 0, 1.5))
            view = [(c - at).length for c in covers if 12 < (c - at).length < 45 and sees(eye, c + Vector((0, 0, 1.2)))]
            print("vantage_%02d %-30s %d cover points in view" % (number, name, len(view)))
            if len(view) < VANTAGE_MIN_VIEW:
                errors.append("vantage %d (%s) overlooks too little (%d)" % (number, name, len(view)))
            turn = math.radians(heading - 90)  # local +Y is north
            empty("vantage_%02d" % number, at, turn if side > 0 else -turn)


for name, (x, y, z) in SPOTS.items():
    if not clear(x, y, z, 0.2):
        errors.append("spot %s: nothing to stand on at %.1f %.1f %.1f" % (name, x, y, z))
    empty("spot_" + name, (x, y, z), math.radians(90 if x > 0 else -90))
for i, at in enumerate(HALOS):
    empty("halo_%02d" % (i + 1), at)
empty("map_center", (0.0, 6.0, MID))
vantages()


# ------------------------------------------------------------------ checks
def sight_check():
    """From everywhere a player can stand, how many of a team's spawns are in view? No single place may cover them all."""
    eye = Vector((0, 0, 1.6))
    n = sum(sees(a + eye, b + eye) for a in SPAWNS[0] for b in SPAWNS[1])
    print("spawn-to-enemy-spawn sight lines: %d of %d" % (n, len(SPAWNS[0]) * len(SPAWNS[1])))
    pts = []
    for i in range(-54, 55, 2):
        for j in range(-38, 35, 2):
            z = 30.0
            for _ in range(5):
                hit = SOLID.ray_cast(Vector((i + 0.13, j + 0.17, z)), DOWN)
                if hit[0] is None or hit[0].z < LOW - 0.5:
                    break
                if hit[1].z > 0.7 and clear(hit[0].x, hit[0].y, hit[0].z, 0.2):
                    pts.append(hit[0])
                z = hit[0].z - 0.3
    for team, s in ((0, -1), (1, 1)):
        seen = sorted(((sum(sees(p + eye, q + eye) for q in SPAWNS[team]), tuple(round(v, 1) for v in p)) for p in pts if p.x * s < 35.5), reverse=True)
        print("team %d: spawns in view from outside its home, worst places: %s; none from %d of %d places" %
              (team, seen[:6], sum(k == 0 for k, _ in seen), len(seen)))
    r = random.Random("los")
    some = r.sample(pts, min(500, len(pts)))
    d = sorted((a - b).length for i, a in enumerate(some) for b in some[i + 1:] if sees(a + eye, b + eye))
    print("visible pairs: median %.0f m, p95 %.0f m, max %.0f m" % (d[len(d) // 2], d[int(len(d) * 0.95)], d[-1]))


sight_check()
for name, g in GROUPS.items():  # nothing outside the roofs may offer a footing above the kill zone
    if name.endswith("-col"):
        continue
    if name in ("Skyline",):
        for f in g.faces:
            if len({g.verts[i][2] for i in f}) == 1 and g.verts[f[0]][2] > KILL_Z and min(max(abs(g.verts[i][0]) - 54, abs(g.verts[i][1]) - 38) for i in f) < 45:
                errors.append("a skyline roof within reach at %s" % (g.verts[f[0]],))
for e in errors:
    print("ERROR", e)
print("spawns %d/%d, cover %d, spots %d, lamps %d" % (len(SPAWNS[0]), len(SPAWNS[1]), len(covers), len(SPOTS), len(LAMPS)))
if "--check" in sys.argv:
    sys.exit(0)


# ------------------------------------------------------------------ drawn meshes
# longest edge, shortest edge worth splitting to, light error that triggers a split, smoothing angle
DETAIL = {
    "Roofs": (4.6, 1.1, 0.13, 30), "Bridges": (4.0, 1.2, 0.16, 30), "Walls": (4.2, 1.2, 0.16, 30), "Parapets": (4.5, 1.4, 0.18, 30),
    "Huts": (4.0, 1.2, 0.16, 30), "Plant": (4.0, 1.2, 0.20, 50), "Towers": (4.5, 1.3, 0.20, 50), "Site": (4.2, 1.2, 0.18, 30),
    "Crane": (6.0, 1.6, 0.22, 30), "Trim": (99, 99, 9, 40), "Fronts": (99, 99, 9, 30), "Skyline": (999, 999, 9, 30), "Street": (999, 999, 9, 30),
}
BAKED = ("Roofs", "Bridges", "Walls", "Parapets", "Huts", "Plant", "Towers", "Site", "Crane", "Trim")


def visual(name, light):
    """(vertices, triangles, corner normals, UVs, looks, light) of one group."""
    g = GROUPS[name]
    short = name.removesuffix("-col")
    longest, shortest, tol, smooth = DETAIL[short]
    tris = triangles_of(name)
    mesh = bake.Mesh(g.verts, [t for t, _ in tris], [g.mats[p] for _, p in tris], smooth)
    poly = [p for _, p in tris]
    coarse = len(mesh.t)
    if short in BAKED:
        if short != "Trim":
            mesh.drop_hidden(light)
            mesh.refine(light, longest, shortest, tol)
            mesh.drop_hidden(light)
        col = mesh.bake(light)
    else:
        col = np.ones((len(mesh.t), 3, 3))
    extent = {}

    def info(f):
        i = poly[f]
        if i not in extent:
            pts = [Vector(g.verts[k]) for k in g.faces[i]]
            u, v = bake.frame(mesh.plane[f])
            us, vs = [p.dot(u) for p in pts], [p.dot(v) for p in pts]
            extent[i] = ((min(us), min(vs)), (max(us), max(vs))), sum(pts, Vector((0, 0, 0))) / len(pts)
        return extent[i]
    faces, normals, uvs, looks = [], [], [], []
    for k, (tri, cn, f) in enumerate(mesh.t):
        lk = mesh.spec[f]
        ext, mid = info(f)
        faces.append(tri)
        normals += cn
        looks.append(lk.mat)
        uvs += [bake.uv_of(mesh.v[a], mesh.plane[f], lk, ext, mid) for a in tri]
        if lk.emit:
            col[k] = 1.0
        elif lk.fixed:
            col[k] = [lk.fixed(mesh.v[a]) * lk.tint for a in tri]
        else:
            col[k] *= lk.tint
            if lk.uv[0] == "plane":
                for j, a in enumerate(tri):
                    col[k, j] *= 0.93 + 0.14 * noise.noise(mesh.v[a] * 0.16)
    print("  %-10s %6d -> %6d tris" % (short, coarse, len(faces)))
    return mesh.v, faces, normals, uvs, looks, col


def add_drawn(label, names, light):
    """Several groups as one mesh: one draw call per material, however many groups use it."""
    verts, faces, normals, uvs, looks, cols = [], [], [], [], [], []
    for name in names:
        v, f, n, u, lk, c = visual(name, light)
        faces += [[i + len(verts) for i in t] for t in f]
        verts += v
        normals, uvs, looks = normals + n, uvs + u, looks + lk
        cols.append(c)
    col = np.concatenate(cols)
    used = sorted({i for f in faces for i in f})
    new = {i: k for k, i in enumerate(used)}
    me = bpy.data.meshes.new(label)
    me.from_pydata([verts[i] for i in used], [], [[new[i] for i in f] for f in faces])
    slots = list(dict.fromkeys(looks))
    for m in slots:
        me.materials.append(m)
    me.polygons.foreach_set("material_index", [slots.index(m) for m in looks])
    me.polygons.foreach_set("use_smooth", [True] * len(faces))
    me.uv_layers.new(name="UVMap").data.foreach_set("uv", np.array(uvs, np.float32).ravel())
    attr = me.color_attributes.new("Light", "BYTE_COLOR", "CORNER")
    attr.data.foreach_set("color", np.concatenate([np.clip(col, 0, 1), np.ones((*col.shape[:2], 1))], 2).astype(np.float32).ravel())
    me.color_attributes.active_color = attr
    me.color_attributes.render_color_index = 0
    me.normals_split_custom_set([tuple(n) for n in normals])
    ob = bpy.data.objects.new(label, me)
    coll.objects.link(ob)
    print("%s: %d tris, %d materials" % (label, len(faces), len(slots)))
    return ob


light = NightLight(*tree_of(SOLIDS), LAMPS)
city_ob = add_drawn("City", SOLIDS + ["Trim"], light)
add_drawn("Backdrop", ["Skyline", "Street"], light)
for name in SOLIDS + ["Below"]:  # collision straight from the primitives: City/<Name>Body in Godot
    ob = bpy.data.objects.new(name.removesuffix("-col") + "Body-colonly", BODIES[name])
    ob.parent = city_ob
    coll.objects.link(ob)
print("drawn triangles: %d, collision: %d" % (sum(len(o.data.polygons) for o in coll.objects if o.type == "MESH" and not o.name.endswith("-colonly")),
                                              sum(len(triangles_of(n)) for n in SOLIDS + ["Below"])))

# ------------------------------------------------------------------ export, save, render
(ROOT / "exports").mkdir(exist_ok=True)
GODOT_MAPS.mkdir(parents=True, exist_ok=True)
glb = ROOT / "exports/rooftops.glb"
bpy.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", export_yup=True, export_cameras=False, export_lights=False, export_apply=True,
                          export_animations=False, use_selection=False, export_vertex_color="ACTIVE", export_all_vertex_colors=False, export_image_format="AUTO")
shutil.copy(glb, GODOT_MAPS / "rooftops.glb")

for o in coll.objects:
    if o.name.endswith("-colonly"):
        o.hide_render = True
        o.hide_set(True)
for name, m in MATERIALS.items():  # preview like the game draws it: texture x vertex colour, unlit
    nt = m.node_tree
    vc, mul, em = (nt.nodes.new(t) for t in ("ShaderNodeVertexColor", "ShaderNodeVectorMath", "ShaderNodeEmission"))
    vc.layer_name, mul.operation = "Light", "MULTIPLY"
    nt.links.new(IMAGES[name].outputs["Color"], mul.inputs[0])
    nt.links.new(vc.outputs["Color"], mul.inputs[1])
    nt.links.new(mul.outputs[0], em.inputs["Color"])
    nt.links.new(em.outputs[0], next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL").inputs["Surface"])
    m.use_backface_culling = True
world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
next(n for n in world.node_tree.nodes if n.type == "BACKGROUND").inputs["Color"].default_value = (0.03, 0.025, 0.07, 1)
cam_d = bpy.data.cameras.new("Camera")
cam = bpy.data.objects.new("Camera", cam_d)
scene.collection.objects.link(cam)
scene.camera = cam
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = 1280, 720
scene.view_settings.view_transform = "Standard"
bpy.ops.wm.save_as_mainfile(filepath=str(ROOT / "scenes/rooftops.blend"))


def shot(name, loc, target, lens=35, ortho=None):
    cam_d.type = "ORTHO" if ortho else "PERSP"
    if ortho:
        cam_d.ortho_scale = ortho
    cam_d.lens = lens
    cam_d.clip_end = 1500
    cam.location = loc
    cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = str(ROOT / "renders" / ("rooftops_%s.png" % name))
    bpy.ops.render.render(write_still=True)


if "--no-render" not in sys.argv:
    shot("top", (0, 0, 150), (0, 0.001, 0), ortho=122)
    shot("overview", (-62, -74, 58), (2, -2, 2), 32)
    shot("north", (40, 70, 30), (0, 8, 7), 30)
