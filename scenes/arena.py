"""Lighthouse arena for Neon Arena (8 v 8). Deterministic, headless:

    blender -b --python scenes/arena.py [-- --no-render]

Writes scenes/arena.blend, exports/arena.glb, the Godot project's assets/maps/arena.glb
and renders/arena_*.png. Long axis is X: team 0 (cyan) at -X, team 1 (amber) at +X.
Gameplay geometry is mirrored in X. Ground is z = 1.0, sea z = 0, high ground z = 2.8.

The primitives below are the collision geometry and are exported untouched as `-colonly` meshes. The
drawn meshes are made from them at the end: textured (arena_textures.py) and with the light baked into
vertex colours (arena_bake.py). Changing the look must not change the primitives.

Nothing is out of reach: whatever is drawn and bigger than a trim collides, so put it in a group ending in
"-col" (drawn and solid) or, for decoration, in SOLID_DECOR. Plain "Decor" is for trims a few cm proud,
things below knee height and things out at sea.
"""
import bpy, bmesh, math, os, random, shutil, sys
import numpy as np
from collections import deque
from pathlib import Path
from mathutils import Vector, Matrix, noise
from mathutils.bvhtree import BVHTree
from mathutils.geometry import delaunay_2d_cdt

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scenes"))
import arena_bake as bake
import arena_textures
_cands = [ROOT.parent / "neon-arena", ROOT.parent / "godot/neon-arena"]
# The neon-arena Godot project: $NEON_ARENA_DIR, else a checkout next to this repo.
GODOT_MAPS = Path(os.environ.get("NEON_ARENA_DIR") or next((c for c in _cands if c.exists()), _cands[0])) / "assets/maps"
GZ, HZ = 1.0, 2.8  # ground level, raised level
SEED = 7
rng = random.Random(SEED)

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene


# ------------------------------------------------------------------ materials
MATERIALS, IMAGES = {}, {}


def material(name, tex, emit=0.0):
    """Base colour texture only. Emission (constant colour) marks the materials that glow."""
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
    mean = px.reshape(-1, 3).mean(0) ** 2.2
    m.diffuse_color = (*mean, 1.0)
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*mean, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emit
    MATERIALS[name], IMAGES[name] = m, node
    return m


class Look:
    """Material + metres per texture repeat + how UVs are laid out + a tint multiplied into the vertex colour."""
    def __init__(self, name, tex, metres=3.0, uv=("plane",), tint=(1, 1, 1), emit=0.0):
        self.mat, self.metres, self.uv, self.tint, self.emit = material(name, tex, emit), metres, uv, tint, emit

    def with_uv(self, uv):
        out = Look.__new__(Look)
        out.__dict__.update(self.__dict__, uv=uv)
        return out


# 128 px covers 3 m and 64 px covers 1.5 m, about 43 texels per metre everywhere.
TEXTURES = arena_textures.build()
DARK_WOOD = (0.50, 0.44, 0.42)
M = {k: Look(*v) for k, v in {
    "rock": ("M_Rock", "Rock", 3.0, ("box",)),
    "rock_dark": ("M_Rock", "Rock", 3.0, ("box",), (0.66, 0.66, 0.72)),
    "grass": ("M_Grass", "Grass"),
    "path": ("M_Path", "Path"),
    "paving": ("M_Paving", "Paving"),
    "sea": ("M_Sea", "Water", 8.0),
    "stone": ("M_Stone", "StoneWall"),
    "stone_dark": ("M_Stone", "StoneWall", 3.0, ("plane",), (0.78, 0.76, 0.80)),
    "plaster": ("M_Plaster", "Plaster"),
    "stripes": ("M_LighthouseStripes", "Stripes"),
    "white": ("M_PaintWhite", "BoardsWhite", 1.5, ("grain",)),
    "red": ("M_PaintRed", "BoardsRed", 1.5, ("grain",)),
    "blue": ("M_PaintBlue", "BoardsBlue", 1.5),
    "wood": ("M_Wood", "Wood", 3.0, ("grain",), DARK_WOOD),
    "floor": ("M_Wood", "Wood", 3.0, ("plane",), (0.80, 0.74, 0.70)),
    "wood_light": ("M_Wood", "Wood", 3.0, ("grain",)),
    "roof": ("M_Roof", "RoofTile"),
    "shingle": ("M_RoofShingle", "RoofShingle"),
    "crate": ("M_Crate", "Crate", 1.5, ("fit",)),
    "container_red": ("M_ContainerRed", "ContainerRed", 1.5, ("vfit",)),
    "container_blue": ("M_ContainerBlue", "ContainerBlue", 1.5, ("vfit",)),
    "barrel_red": ("M_BarrelRed", "BarrelRed", 1.5),
    "barrel_blue": ("M_BarrelBlue", "BarrelBlue", 1.5),
    "barrel_wood": ("M_BarrelWood", "BarrelWood", 1.5),
    "metal": ("M_Metal", "Metal", 1.5),
    "dark": ("M_Metal", "Metal", 1.5, ("plane",), (0.25, 0.25, 0.30)),
    "window": ("M_Window", "Window", 1.5, ("fit",)),
    "lamp": ("M_LampGlass", "Lamp", 1.5, ("fit",), (1, 1, 1), 3.0),
    "cyan": ("M_TeamCyan", "TeamCyan", 1.5, ("fit",), (1, 1, 1), 1.0),
    "amber": ("M_TeamAmber", "TeamAmber", 1.5, ("fit",), (1, 1, 1), 1.0),
}.items()}


def look(mat):
    return M[mat] if isinstance(mat, str) else mat


# ------------------------------------------------------------------ geometry accumulator
class Group:
    """One exported object: many primitives merged."""
    def __init__(self):
        self.verts, self.faces, self.mats = [], [], []  # mats: one Look per face

    def add(self, verts, faces, mats):
        n = len(self.verts)
        self.verts += [tuple(v) for v in verts]
        self.faces += [[i + n for i in f] for f in faces]
        self.mats += mats if isinstance(mats, list) else [mats] * len(faces)

    def add_bm(self, bm, mat, recalc=True):
        if recalc:
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.verts.index_update()
        self.add([v.co.copy() for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces], mat)
        bm.free()


GROUPS = {}
# Drawn as part of "Decor", and collides (the game gets it as Decor/DecorBody).
SOLID_DECOR = "Decor+solid"


def G(name):
    return GROUPS.setdefault(name, Group())


def solid(group, mat, pts_bottom, pts_top, cap_bottom=True):
    """Prism between two equally long rings of 3D points."""
    n = len(pts_bottom)
    bm = bmesh.new()
    b = [bm.verts.new(p) for p in pts_bottom]
    t = [bm.verts.new(p) for p in pts_top]
    bm.faces.new(t)
    if cap_bottom:
        bm.faces.new(b[::-1])
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((b[i], b[j], t[j], t[i]))
    if group == SOLID_DECOR:
        G("Decor").add_bm(bm.copy(), look(mat))
        group = "Decor-colonly"
    G(group).add_bm(bm, look(mat))


def box(group, mat, x0, x1, y0, y1, z0, z1):
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    ring = lambda z: [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]
    solid(group, mat, ring(z0), ring(z1))


def cbox(group, mat, cx, cy, z, sx, sy, sz, rot=0.0):
    c, s = math.cos(rot), math.sin(rot)
    ring = lambda h: [(cx + x * c - y * s, cy + x * s + y * c, h) for x, y in
                      ((-sx / 2, -sy / 2), (sx / 2, -sy / 2), (sx / 2, sy / 2), (-sx / 2, sy / 2))]
    solid(group, mat, ring(z), ring(z + sz))


def frustum(group, mat, cx, cy, z, r1, r2, h, segs=10, cap_bottom=True):
    ring = lambda r, zz: [(cx + r * math.cos(i * math.tau / segs), cy + r * math.sin(i * math.tau / segs), zz)
                          for i in range(segs)]
    # wrap the texture around: whole repeats, V in metres (or once over the height for "vfit")
    lk = look(mat)
    if lk.uv[0] == "plane":
        reps = max(1, round(math.tau * max(r1, r2) / lk.metres))
        lk = lk.with_uv(("cyl", cx, cy, reps, z, lk.metres))
    solid(group, lk, ring(r1, z), ring(r2, z + h), cap_bottom)


def rock(group, mat, x, y, z, rx, ry, rz, key, subdiv=1, jitter=0.22, mirror=1, top=None):
    """Faceted boulder. Same key + mirror=-1 gives the mirrored twin. With `top` its highest point is there, whatever z."""
    r = random.Random("rock-%s" % key)
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=subdiv, radius=1.0)
    rot = Matrix.Rotation(r.uniform(0, math.tau), 3, "Z")
    for v in bm.verts:
        v.co += v.co.normalized() * r.uniform(-jitter, jitter)
        p = rot @ v.co
        v.co = Vector((x + mirror * p.x * rx, y + p.y * ry, z + p.z * rz))
    if top is not None:
        lift = top - max(v.co.z for v in bm.verts)
        for v in bm.verts:
            v.co.z += lift
    # recalc_face_normals guesses from stale normals here and turned some rocks inside out, which
    # also made their collision one-way. The sign of the volume is exact.
    if bm.calc_volume(signed=True) < 0.0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
    bm.normal_update()
    G(group).add_bm(bm, M[mat], recalc=False)


# ------------------------------------------------------------------ cover / blockers
COVER = []  # (x, y)
FOOT = []   # flat-ground footprints (x0, x1, y0, y1)
SEALED = []  # solid boxes: no ground inside (would leave navmesh islands)


# Standard low cover. The game's crouched hull is 1.25 m (movement.tres), so anything meant to hide a
# crouching player is at least this tall; a standing player (eye 1.62 m) still sees and shoots over it.
LOW = 1.35
SILL = LOW + 0.05  # window sills: crouch under them, stand to shoot through


def cover(x, y):
    COVER.append((x, y))


def crate(x, y, z=GZ, size=1.1, rot=0.0, mat="crate", height=None):
    height = height or max(size, LOW)
    cbox("Props-col", mat, x, y, z, size, size, height, rot)


def crate_stack(x, y, s=1):
    """2.3 m full-height cover with a waist-high step beside it."""
    crate(x, y, size=1.3, height=1.3)
    crate(x, y, GZ + 1.3, 1.05, 0.25 * s, height=1.05)
    crate(x, y + 1.3, size=1.25)
    cover(x - 1.35 * s, y + 0.3)
    cover(x, y - 1.35)


def barrels(x, y, s=1):
    for i, (dx, dy) in enumerate([(0, 0), (0.0, 0.85), (0.8 * s, 0.4)]):
        lk = M[("barrel_red", "barrel_blue", "barrel_wood")[i]]
        frustum("Props-col", lk.with_uv(("cyl", x + dx, y + dy, 2, GZ, LOW)), x + dx, y + dy, GZ, 0.44, 0.44, LOW, 8)
    cover(x - 1.05 * s, y + 0.4)


def container(x, y, along_x, mat, s=1, z=GZ, points=True):
    sx, sy = (5.0, 2.2) if along_x else (2.2, 5.0)
    box("Props-col", mat, x - sx / 2, x + sx / 2, y - sy / 2, y + sy / 2, z, z + 2.5)
    if z == GZ:
        a, b = sx / 2 - 0.05, sy / 2 - 0.05
        SEALED.append([(x - a, y - b), (x + a, y - b), (x + a, y + b), (x - a, y + b)])
    if points:
        if along_x:
            cover(x - s * (sx / 2 + 0.7), y)
            cover(x - s * 1.2, y - sy / 2 - 0.7)
        else:
            cover(x - s * (sx / 2 + 0.7), y - 1.0)
            cover(x - s * 0.3, y - sy / 2 - 0.7)


def low_wall(x0, y0, x1, y1, z=GZ, h=LOW + 0.06, t=0.55, pts=1, side=1):
    """Chest-high dry-stone wall from (x0,y0) to (x1,y1)."""
    a, b = Vector((x0, y0)), Vector((x1, y1))
    d = b - a
    n = max(1, round(d.length / 1.6))
    ang = math.atan2(d.y, d.x)
    r = random.Random("wall-%.1f-%.1f" % (abs(x0), y0))
    for i in range(n):
        c = a + d * ((i + 0.5) / n)
        cbox("Walls-col", "stone" if i % 2 else "stone_dark", c.x, c.y, z, d.length / n, t, h + r.uniform(-0.06, 0.08), ang)
    nrm = Vector((-d.y, d.x)).normalized()
    if nrm.x * side > 0 or (abs(nrm.x) < 1e-6 and nrm.y * side > 0):
        nrm = -nrm  # default: the side facing own spawn (-X for side=+1) / -Y
    for i in range(pts):
        c = a + d * ((i + 1) / (pts + 1)) + nrm * (t / 2 + 0.65)
        cover(c.x, c.y)


def outcrop(x, y, key, mirror=1, z=GZ, r=1.7, h=2.6, pts=True):
    """Full-height rock cluster."""
    rock("Rocks-col", "rock", x, y, z + 0.5, r, r * 0.85, h * 0.85, key, mirror=mirror)
    rock("Rocks-col", "rock_dark", x + mirror * r * 0.75, y + 0.5, z + 0.2, r * 0.6, r * 0.6, h * 0.45, key + "b", mirror=mirror)
    if pts:
        cover(x - mirror * (r * 1.2 + 0.7), y)
        cover(x, y - r * 1.15 - 0.7)


def boulder(x, y, key, mirror=1, z=GZ, r=1.1):
    rock("Rocks-col", "rock_dark", x, y, z + r * 0.45, r, r, r * 1.3, key, mirror=mirror)  # tall enough to crouch behind
    cover(x - mirror * (r * 1.2 + 0.65), y)


def boat(x, y, rot, group="Boats-col", z=GZ, L=5.5, W=2.2, H=1.45, upturned=True, mat="blue"):
    """Low-poly hull: upturned on land (cover) or afloat."""
    c, s = math.cos(rot), math.sin(rot)
    wx = lambda u, v, h: (x + u * c - v * s, y + u * s + v * c, h)
    prof = [(-L / 2, -W * 0.36), (L * 0.18, -W / 2), (L / 2, 0), (L * 0.18, W / 2), (-L / 2, W * 0.36)]
    wide = [(u, v) for u, v in prof]
    keel = [(u * 0.82, v * 0.35) for u, v in prof]
    lo, hi = (wide, keel) if upturned else (keel, wide)
    solid(group, mat, [wx(u, v, z) for u, v in lo], [wx(u, v, z + H) for u, v in hi])
    rim_z = z + 0.05 if upturned else z + H - 0.12
    solid("Decor", "white", [wx(u * 1.03, v * 1.05, rim_z) for u, v in wide],
          [wx(u * 1.03, v * 1.05, rim_z + 0.16) for u, v in wide])
    if upturned:
        solid(SOLID_DECOR, "wood", [wx(u, v, z + H - 0.02) for u, v in ((-L * 0.4, -0.08), (L * 0.36, -0.08), (L * 0.36, 0.08), (-L * 0.4, 0.08))],
              [wx(u, v, z + H + 0.14) for u, v in ((-L * 0.4, -0.08), (L * 0.36, -0.08), (L * 0.36, 0.08), (-L * 0.4, 0.08))])
    else:
        solid("Decor", "wood_light", [wx(u * 0.9, v * 0.82, z + H) for u, v in wide], [wx(u * 0.9, v * 0.82, z + H + 0.03) for u, v in wide])
        frustum(SOLID_DECOR, "wood", x, y, z + H, 0.1, 0.06, 3.6, 6)


# ------------------------------------------------------------------ buildings
def wall_run(mat, axis, fixed, a0, a1, openings, z0=GZ, h=3.0, t=0.35):
    """Wall along 'x' or 'y' with openings [(centre, width, sill, top)]."""
    def seg(u0, u1, b, tp):
        if u1 - u0 < 0.01 or tp - b < 0.01:
            return
        if axis == "x":
            box("Buildings-col", mat, u0, u1, fixed - t / 2, fixed + t / 2, z0 + b, z0 + tp)
        else:
            box("Buildings-col", mat, fixed - t / 2, fixed + t / 2, u0, u1, z0 + b, z0 + tp)

    u = a0
    for c, w, sill, top in sorted(openings):
        seg(u, c - w / 2, 0, h)
        seg(c - w / 2, c + w / 2, 0, sill)
        seg(c - w / 2, c + w / 2, top, h)
        u = c + w / 2
        # dark frame trim (visual only)
        for uu in (c - w / 2 - 0.07, c + w / 2 - 0.01):
            if axis == "x":
                box("Decor", "wood", uu, uu + 0.08, fixed - t / 2 - 0.04, fixed + t / 2 + 0.04, z0 + sill, z0 + top)
            else:
                box("Decor", "wood", fixed - t / 2 - 0.04, fixed + t / 2 + 0.04, uu, uu + 0.08, z0 + sill, z0 + top)
    seg(u, a1, 0, h)


def gable_roof(cx, cy, z, w, d, rise, mat, over=0.45):
    a, b = w / 2 + over, d / 2 + over
    vs = [(cx - a, cy - b, z), (cx + a, cy - b, z), (cx + a, cy + b, z), (cx - a, cy + b, z),
          (cx - a, cy, z + rise), (cx + a, cy, z + rise)]
    G("Roofs-col").add(vs, [(0, 1, 5, 4), (2, 3, 4, 5), (3, 0, 4), (1, 2, 5), (3, 2, 1, 0)], M[mat])


DOOR_W, DOOR_H = 1.9, 2.55


def cottage(s, cx=22.0, cy=-9.5, w=9.0, d=7.0):
    x = s * cx
    x0, x1, y0, y1 = x - w / 2, x + w / 2, cy - d / 2, cy + d / 2
    FOOT.append((x0, x1, y0, y1))
    door = lambda c: (c, DOOR_W, 0.0, DOOR_H)
    win = lambda c: (c, 1.5, SILL, 2.25)
    wall_run("plaster", "x", y1, x0 - 0.175, x1 + 0.175, [win(x - 2.3), win(x + 2.3)])
    wall_run("plaster", "x", y0, x0 - 0.175, x1 + 0.175, [door(x - s * 1.5), win(x + s * 2.3)])
    wall_run("plaster", "y", x0, y0 + 0.175, y1 - 0.175, [door(cy + 0.6)])
    wall_run("plaster", "y", x1, y0 + 0.175, y1 - 0.175, [door(cy - 0.6)])
    box("Roofs-col", "wood", x0, x1, y0, y1, GZ + 3.0, GZ + 3.15)  # ceiling, 3 m interior
    gable_roof(x, cy, GZ + 3.15, w, d, 2.0, "roof")
    box("Roofs-col", "stone", x + s * 2.6, x + s * 3.3, cy + 0.4, cy + 1.1, GZ + 3.6, GZ + 5.6)
    # furniture: a counter and a corner crate
    cbox("Props-col", "wood", x + s * 0.4, cy + 0.9, GZ, 1.8, 1.0, LOW)
    crate(x - s * 3.5, cy - 2.4, size=1.1)
    cover(x + s * 0.4, cy + 2.2)
    cover(x - s * 3.3, cy + 2.4)


def boat_shed(s, cx=21.0, cy=-27.0, w=9.0, d=7.0):
    x = s * cx
    x0, x1, y0, y1 = x - w / 2, x + w / 2, cy - d / 2, cy + d / 2
    FOOT.append((x0, x1, y0, y1))
    wall_run("blue", "x", y1, x0, x1, [(x + s * 1.5, DOOR_W, 0.0, DOOR_H), (x - s * 2.4, 1.5, SILL, 2.25)])
    wall_run("blue", "x", y0, x0, x1, [(x, 3.0, SILL, 2.3)])
    for xx in (x0 + 0.175, x1 - 0.175):  # both ends open: 3.6 m doorway
        wall_run("blue", "y", xx, y0 + 0.175, y1 - 0.175, [(cy, 3.6, 0.0, 2.7)])
    box("Roofs-col", "wood", x0, x1, y0, y1, GZ + 3.0, GZ + 3.15)
    gable_roof(x, cy, GZ + 3.15, w, d, 1.5, "shingle")
    crate(x - s * 0.5, cy - 2.4)
    crate(x + s * 0.65, cy - 2.45, size=1.0, rot=0.2)
    cover(x, cy - 1.2)
    cover(x - s * 3.0, cy + 2.4)


# ------------------------------------------------------------------ ground, high ground, ramps
def mirrored_outline():
    south = [(-50, -30), (-42, -36), (-28, -37), (-10, -35.5)]
    east = [(-54, 0), (-52, -20)]
    north = [(-10, 37.8), (-30, 37.8), (-44, 33), (-52, 22)]
    left_s = east[1:] + south
    right_s = [(-x, y) for x, y in reversed(left_s)]
    right_n = [(-x, y) for x, y in reversed(north)]
    return left_s + right_s + [(54, 0)] + right_n + north + [(-54, 0)]  # counter-clockwise


OUTLINE = mirrored_outline()

LIGHT_PLAT = [(-10, 4), (-7, 1), (7, 1), (10, 4), (10, 14), (7, 17), (-7, 17), (-10, 14)]
CLIFF_PLAT = [(-24, 22), (-8, 22), (8, 22), (24, 22), (24, 37.6), (8, 37.6), (-8, 37.6), (-24, 37.6)]
PLATFORMS = {"light": LIGHT_PLAT, "cliff": CLIFF_PLAT}

RAMPS = []  # (top edge p0, p1, direction of descent, length)
for s in (-1, 1):
    RAMPS += [((s * 10, 6.0), (s * 10, 11.0), (s, 0), 5.0),      # lighthouse rock, sides
              ((s * 24, 25.0), (s * 24, 31.0), (s, 0), 6.0),     # cliff path, ends
              ((s * 13, 22.0), (s * 18, 22.0), (0, -1), 5.0)]    # cliff path, south face
RAMPS.append(((-2.75, 1.0), (2.75, 1.0), (0, -1), 5.0))          # lighthouse rock, front


def ramp_poly(r):
    p0, p1, d, ln = r
    return [p0, p1, (p1[0] + d[0] * ln, p1[1] + d[1] * ln), (p0[0] + d[0] * ln, p0[1] + d[1] * ln)]


def inside(p, poly):
    x, y = p
    res = False
    for i in range(len(poly)):
        (ax, ay), (bx, by) = poly[i], poly[(i + 1) % len(poly)]
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            res = not res
    return res


def seg_dist(p, a, b):
    p, a, b = Vector(p), Vector(a), Vector(b)
    t = max(0, min(1, (p - a).dot(b - a) / (b - a).length_squared))
    return (p - (a + (b - a) * t)).length


def poly_dist(p, poly):
    return min(seg_dist(p, poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly)))


def ground_material(x, y):
    ax = abs(x)
    for x0, x1, y0, y1 in FOOT:
        if x0 < x < x1 and y0 < y < y1:
            return "floor"
    if y < -20 and ax < 40:
        return "paving"                                  # quay
    if -5.5 < y < 1.5 and ax < 40 or (ax < 9 and -14 < y < 1):
        return "path"                                    # village street and plaza
    if 34.5 < ax < 37 or (ax < 3 and y < -10):
        return "path"
    if ax > 39 and abs(y) < 24:
        return "paving" if 44 < ax < 46 else "path"      # spawn yard with a paved strip
    return "grass"


def triangulated_top(boundary, holes, spacing, zfun, matfun, group, regions=()):
    """Constrained Delaunay surface with jittered interior points."""
    pts, edges = [], []
    for poly in [boundary] + list(holes) + list(regions):
        n0 = len(pts)
        dense = []
        for i in range(len(poly)):
            a, b = Vector(poly[i]), Vector(poly[(i + 1) % len(poly)])
            k = max(1, math.ceil((b - a).length / spacing))
            dense += [a.lerp(b, j / k) for j in range(k)]
        pts += dense
        edges += [(n0 + i, n0 + (i + 1) % len(dense)) for i in range(len(dense))]
    xs, ys = [p[0] for p in boundary], [p[1] for p in boundary]
    y, row = min(ys), 0
    r = random.Random("top" + group + str(len(boundary)) + str(boundary[0]))
    while y < max(ys):
        x = min(xs) + (spacing / 2 if row % 2 else 0)
        while x < max(xs):
            p = (x + r.uniform(-0.3, 0.3) * spacing, y + r.uniform(-0.3, 0.3) * spacing)
            polys = [boundary] + list(holes) + list(regions)
            if inside(p, boundary) and all(poly_dist(p, q) > spacing * 0.35 for q in polys):
                pts.append(Vector(p))
            x += spacing
        y += spacing * 0.87
        row += 1
    vs, _e, faces, *_ = delaunay_2d_cdt(pts, edges, [], 0, 1e-5)
    out_v = [(v.x, v.y, zfun(v.x, v.y)) for v in vs]
    out_f, mats = [], []
    for f in faces:
        c = (sum(vs[i].x for i in f) / len(f), sum(vs[i].y for i in f) / len(f))
        if not inside(c, boundary) or any(inside(c, h) for h in holes):
            continue
        a, b, d = (Vector(vs[i]) for i in f[:3])
        if (b - a).cross(d - a) < 0:
            f = f[::-1]
        out_f.append(list(f))
        mats.append(M[matfun(*c)])
    G(group).add(out_v, out_f, mats)


def build_ground():
    holes = list(PLATFORMS.values()) + [ramp_poly(r) for r in RAMPS] + SEALED
    r = random.Random("ground-z")
    cache = {}

    def z(x, y):
        key = (round(x, 2), round(y, 2))
        if key not in cache:
            flat = (poly_dist(key, OUTLINE) < 0.6 or any(poly_dist(key, h) < 1.0 for h in holes) or
                    any(a - 1.2 < x < b + 1.2 and c - 1.2 < y < d + 1.2 for a, b, c, d in FOOT))
            cache[key] = GZ if flat else GZ + r.uniform(-0.045, 0.045)
        return cache[key]

    foot_polys = [[(a, c), (b, c), (b, d), (a, d)] for a, b, c, d in FOOT]
    triangulated_top(OUTLINE, holes, 3.6, z, ground_material, "Ground-col", foot_polys)

    for name, poly in PLATFORMS.items():
        top = lambda x, y: HZ
        mf = (lambda x, y: "path" if math.hypot(x, y - 9) < 6.5 else "grass") if name == "light" else \
             (lambda x, y: "path" if 26 < y < 30 else "grass")
        triangulated_top(poly, [], 3.6, top, mf, "Ground-col")
        rock_skirt(poly, HZ, GZ - 0.3, out=0.45, step=2.5, key=name)

    for i, rp in enumerate(RAMPS):
        p0, p1, d, ln = rp
        q1 = (p1[0] + d[0] * ln, p1[1] + d[1] * ln)
        q0 = (p0[0] + d[0] * ln, p0[1] + d[1] * ln)
        base = [(*p0, GZ - 0.3), (*p1, GZ - 0.3), (*q1, GZ - 0.3), (*q0, GZ - 0.3)]
        top = [(*p0, HZ), (*p1, HZ), (*q1, GZ), (*q0, GZ)]
        solid("Ramps-col", "path" if i == len(RAMPS) - 1 else "paving", base, top)
        # side posts: drawn only, by the owner's wish (nothing on a ramp may get in the way of movement)
        for p in (p0, p1):
            for k in (0.15, 0.5, 0.85):
                x, y = p[0] + d[0] * ln * k, p[1] + d[1] * ln * k
                frustum("Decor", "wood", x, y, HZ - (HZ - GZ) * k - 0.2, 0.11, 0.09, 0.55, 6)


def rock_skirt(poly, z_top, z_bot, out, step, key):
    """Faceted vertical cliff around a polygon; bulges outward only, below the rim."""
    r = random.Random("skirt-" + key)
    ring = []
    for i in range(len(poly)):
        a, b = Vector(poly[i]), Vector(poly[(i + 1) % len(poly)])
        d = (b - a).normalized()
        nrm = Vector((d.y, -d.x))  # outward for CCW
        k = max(1, math.ceil((b - a).length / step))
        for j in range(k):
            ring.append((a.lerp(b, j / k), nrm, j == 0))
    verts, faces, mats = [], [], []
    n = len(ring)

    def near_ramp(p):
        return any(poly_dist((p.x, p.y), ramp_poly(rp)) < 0.9 for rp in RAMPS)

    for p, nrm, corner in ring:
        bulge = 0.0 if near_ramp(p) else out
        north = key == "cliff" and nrm.y > 0.9
        m = p + nrm * r.uniform(0.85 if north else 0.3, 1.0) * bulge * (0.4 if corner and not north else 1.0)
        # The cliff path's north side goes down into the water, in front of the strip of low ground there: that would be a ledge
        # to catch a fall into the sea.
        b = p + nrm * r.uniform(0.85 if north else 0.4, 1.0) * bulge
        foot = -1.6 if north else z_bot
        verts += [(p.x, p.y, z_top), (m.x, m.y, foot + (z_top - foot) * r.uniform(0.4, 0.7)), (b.x, b.y, foot)]
    for i in range(n):
        j = (i + 1) % n
        for lv in range(2):
            a, b, c, d = i * 3 + lv, i * 3 + lv + 1, j * 3 + lv + 1, j * 3 + lv
            tris = [(a, b, c), (a, c, d)] if r.random() < 0.5 else [(a, b, d), (b, c, d)]
            for t in tris:
                faces.append(t)
                r.random()  # keeps the sequence, and so the shape, of earlier versions
                mats.append(M["rock"])
    G("Cliffs-col" if key in PLATFORMS else "IslandSides-col").add(verts, faces, mats)


# ------------------------------------------------------------------ landmark
LX, LY = 0.0, 9.0


def lighthouse():
    z = HZ
    frustum("Lighthouse-col", "stone", LX, LY, z, 3.7, 3.4, 1.2, 10)
    z += 1.2
    bands, H, R0, R1 = 5, 17.0, 2.9, 1.75
    base = z
    for i in range(bands):
        ra, rb = R0 + (R1 - R0) * i / bands, R0 + (R1 - R0) * (i + 1) / bands
        frustum("Lighthouse-col", M["stripes"].with_uv(("cyl", LX, LY, 5, base, 2 * H / bands)), LX, LY, z + i * H / bands, ra, rb, H / bands, 10, False)
    z += H
    frustum("Landmark-col", "stone", LX, LY, z, R1, 2.6, 0.8)
    z += 0.8
    frustum("Landmark-col", "metal", LX, LY, z, 2.75, 2.75, 0.3)
    z += 0.3
    top = z
    for i in range(10):
        a = i * math.tau / 10
        frustum("Landmark-col", "metal", LX + math.cos(a) * 2.55, LY + math.sin(a) * 2.55, z, 0.07, 0.07, 1.15, 4)
    # rail ring
    for i in range(10):
        a, b = i * math.tau / 10, (i + 1) * math.tau / 10
        m = (a + b) / 2
        cbox("Landmark-col", "metal", LX + math.cos(m) * 2.43, LY + math.sin(m) * 2.43, z + 1.05,
             0.14, 1.6, 0.12, m)
    frustum("Landmark-col", "plaster", LX, LY, z, 1.5, 1.5, 0.55, 8)
    z += 0.55
    frustum("Landmark-col", "lamp", LX, LY, z, 1.32, 1.32, 2.2, 8)
    for i in range(8):
        a = i * math.tau / 8
        frustum("Landmark-col", "metal", LX + math.cos(a) * 1.35, LY + math.sin(a) * 1.35, z, 0.08, 0.08, 2.2, 4)
    z += 2.2
    frustum("Landmark-col", "roof", LX, LY, z, 1.85, 1.85, 0.22, 8)
    z += 0.22
    frustum("Landmark-col", "roof", LX, LY, z, 1.8, 0.16, 1.65, 8)
    z += 1.65
    rock("Landmark-col", "metal", LX, LY, z + 0.15, 0.28, 0.28, 0.28, "finial", jitter=0.0)

    def on_tower(mat, w, h, zz, ang, depth=0.3):
        r = R0 + (R1 - R0) * ((zz + h / 2 - base) / H)
        cbox("Landmark-col", mat, LX + math.cos(ang) * r * 0.955, LY + math.sin(ang) * r * 0.955, zz, depth, w, h, ang)

    south = math.radians(-90 + 0)
    on_tower("wood", 1.4, 2.4, base, south, 0.35)
    for k, (h, a) in enumerate([(5.0, -54), (9.0, -126), (13.0, -90), (6.0, 90), (11.0, 54)]):
        on_tower("window", 0.65, 1.05, base + h, math.radians(a), 0.25)
    return top


# ------------------------------------------------------------------ spawn compounds
def spawn_wall_piece(s, x, y0, y1, h=3.6, t=0.8):
    box("Walls-col", "stone", s * x - t / 2, s * x + t / 2, y0, y1, GZ - 0.2, GZ + h)
    box("Decor", "stone_dark", s * x - t / 2 - 0.05, s * x + t / 2 + 0.05, y0 - 0.02, y1 + 0.02, GZ - 0.2, GZ + 0.55)
    n = int((y1 - y0) // 1.6)
    for i in range(n):  # crenels
        if i % 2 == 0:
            yy = y0 + (i + 0.5) * (y1 - y0) / n
            box(SOLID_DECOR, "stone_dark", s * x - t / 2 - 0.08, s * x + t / 2 + 0.08, yy - 0.55, yy + 0.55, GZ + h, GZ + h + 0.45)


def spawn_compound(s):
    team = "cyan" if s < 0 else "amber"
    # main wall with three exits
    for y0, y1 in ((-36.4, -24.5), (-19.0, -2.75), (2.75, 19.5), (25.0, 36.0)):
        spawn_wall_piece(s, 38, y0, y1)
    # baffles in front of every exit
    for y0, y1 in ((-28.5, -15.5), (-7.0, 7.0), (15.5, 29.0)):
        spawn_wall_piece(s, 33, y0, y1, h=3.6)
        for yy in (y0 + 2.0, y1 - 2.0):
            cover(s * 31.9, yy)
        box("Decor", team, s * 33 - s * 0.47, s * 33 - s * 0.40, (y0 + y1) / 2 - 1.2, (y0 + y1) / 2 + 1.2,
            GZ + 1.3, GZ + 2.2)
    for y in (-30.0, -11.0, 11.0, 31.0):  # banners, both faces
        for off in (-0.47, 0.40):
            box("Decor", team, s * 38 + off, s * 38 + off + 0.07, y - 0.8, y + 0.8, GZ + 1.2, GZ + 3.2)
    # cottage-style guard house against the back, solid
    a, b = sorted((s * 49.55, s * 52.55))
    SEALED.append([(a, -3.45), (b, -3.45), (b, 3.45), (a, 3.45)])
    box("Buildings-col", "plaster", s * 49.5, s * 52.6, -3.5, 3.5, GZ - 0.2, GZ + 3.0)
    gable_roof(s * 51.05, 0, GZ + 3.0, 3.1, 7.0, 1.6, "roof", 0.3)
    for yy in (-1.8, 1.8):
        box("Decor", team, s * 49.44, s * 49.5, yy - 0.5, yy + 0.5, GZ + 1.1, GZ + 2.2)
    for y in (-27.5, 27.0):
        frustum("Props-col", "metal", s * 46, y, GZ, 0.18, 0.12, 5.0, 6)
        box(SOLID_DECOR, team, s * 46, s * 43.8, y - 0.04, y + 0.04, GZ + 3.6, GZ + 4.9)
    crate_stack(s * 41.5, -29.0, s)
    barrels(s * 42.0, 28.0, s)


# ------------------------------------------------------------------ lanes
def half(s):
    cottage(s)
    boat_shed(s)
    spawn_compound(s)
    k = lambda n: n  # same key on both halves -> mirrored rocks

    # --- harbour lane (south)
    crate_stack(s * 29.0, -22.5, s)
    boat(s * 29.0, -31.5, math.pi / 2 - s * (math.pi / 2 - 0.15))
    cover(s * 29.0, -29.6)
    cover(s * 26.0, -33.4)
    container(s * 11.5, -23.0, False, "container_red" if s < 0 else "container_blue", s)
    container(s * 10.0, -32.0, True, "container_blue" if s < 0 else "container_red", s)
    barrels(s * 17.0, -20.2, s)
    crate(s * 5.0, -19.0)
    crate(s * 5.0, -20.2)
    cover(s * 6.2, -19.6)
    low_wall(s * 33.0, -15.0, s * 27.5, -15.0, side=s)
    low_wall(s * 20.0, -17.0, s * 13.0, -17.0, side=s, pts=2)

    # --- village street (middle)
    crate_stack(s * 29.0, -3.0, s)
    barrels(s * 29.5, -10.0, s)
    low_wall(s * 14.5, -8.0, s * 14.5, -13.0, side=s)
    crate_stack(s * 13.5, -2.0, s)
    low_wall(s * 24.0, -1.2, s * 19.0, -1.2, side=s)
    crate(s * 7.0, -11.0, size=1.2)
    crate(s * 7.0, -12.3, size=1.2, rot=0.15 * s)
    cover(s * 8.4, -11.6)

    # --- rocky ground between street and cliff
    outcrop(s * 21.0, 9.0, k("mid"), s)
    outcrop(s * 29.0, 14.0, k("mid2"), s, r=1.5, h=2.3)
    low_wall(s * 26.0, 3.5, s * 26.0, 8.0, side=s)
    low_wall(s * 17.5, 15.5, s * 12.5, 15.5, side=s)
    boulder(s * 16.0, 2.8, k("b1"), s)
    crate(s * 29.0, 2.5)
    cover(s * 30.2, 2.5)
    outcrop(s * 8.5, 19.5, k("gulch"), s, r=1.0, h=2.0, pts=False)
    cover(s * 10.4, 19.5)
    boulder(s * 25.0, 20.0, k("b2"), s, r=1.2)

    # --- cliff path (north, raised)
    outcrop(s * 13.0, 33.0, k("cliff"), s, z=HZ, r=1.8)
    low_wall(s * 8.0, 23.8, s * 12.0, 23.8, z=HZ, side=s)
    low_wall(s * 18.5, 23.8, s * 22.5, 23.8, z=HZ, side=s)
    boulder(s * 19.0, 30.5, k("b3"), s, z=HZ)
    low_wall(s * 5.0, 27.0, s * 5.0, 31.5, z=HZ, side=s, pts=2)
    crate(s * 21.0, 35.5, HZ)
    cover(s * 22.3, 35.5)

    # --- lighthouse rock
    low_wall(s * 9.3, 12.2, s * 9.3, 14.0, z=HZ, side=-s, pts=0)
    crate(s * 6.3, 4.0, HZ, 1.15)
    cover(s * 5.1, 4.0)
    low_wall(s * 3.6, 1.6, s * 6.6, 1.6, z=HZ, side=s, pts=0)
    cover(s * 5.0, 2.8)
    low_wall(s * 5.8, 15.9, s * 2.2, 15.9, z=HZ, side=s, pts=0)
    cover(s * 4.0, 14.7)
    cover(s * 4.4, 9.0)


def centre():
    # plaza well
    frustum("Props-col", "stone", 0, -12.0, GZ, 1.5, 1.4, LOW, 10)
    frustum("Decor", "dark", 0, -12.0, GZ + LOW, 1.1, 1.1, 0.02, 10)
    for sx in (-1.2, 1.2):
        box("Props-col", "wood", sx - 0.1, sx + 0.1, -12.1, -11.9, GZ + LOW - 0.05, GZ + 3.0)
    gable_roof(0, -12.0, GZ + 3.0, 2.7, 1.4, 0.8, "roof", 0.1)
    for p in ((-2.3, -12.0), (2.3, -12.0), (0, -9.8), (0, -14.2)):
        cover(*p)
    # harbour centre: cargo stack
    container(0.0, -27.5, True, "container_blue", 1, points=False)
    container(0.0, -27.5, False, "container_red", 1, z=GZ + 2.5, points=False)
    crate(-3.4, -26.9)
    crate(3.4, -28.1)
    for p in ((-4.6, -26.9), (4.6, -28.1), (0, -25.7), (0, -29.3)):
        cover(*p)
    # street screen: stacked cargo between the two plazas
    crate_stack(0.0, -19.0)
    # gulch behind the lighthouse rock
    crate(0.0, 19.5, size=1.2)
    cover(-1.3, 19.5)
    cover(1.3, 19.5)
    # cliff centre: standing stones
    outcrop(0.0, 29.0, "centre", 1, z=HZ, r=1.6, h=2.8, pts=False)
    for p in ((-3.0, 29.0), (3.6, 29.0), (0.0, 26.6), (0.0, 31.6)):
        cover(*p)


# ------------------------------------------------------------------ weapon pickups
# Number of the `pickup_NN` marker: place. The game refers to the numbers, so a spot keeps its own; new ones come from
# `tools/ticket.sh reserve <issue> pickup` in the game repo, one line each, so that parallel tickets do not collide.
# 1 to 4 are on the centre line, so equally far from the two teams; 1 and 2 on flat raised ground (z = HZ exactly). 5 and 6 are a
# mirrored pair, one inside each team's yard at the middle exit, in full view of the spawns. 13 to 16 are two more in each
# yard, at the south and north exits (the middle of the wall's gaps), mirrored too and clear of the spawns' 1.1 m reach.
# 17 and 18 are the shotguns: on the middle line of each yard, 4 m behind the volt rifle, between the two rows of spawns.
PICKUPS = {
    1: (0.0, 24.6),   # cliff path, south of the standing stones
    2: (0.0, 3.1),    # lighthouse rock, top of the front ramp
    3: (0.0, -32.0),  # harbour quay, between the cargo stack and the pier
    4: (0.0, -16.4),  # village street, between the well and the stacked crates
    5: (-41.0, 0.0),  # cyan yard, middle exit
    6: (41.0, 0.0),   # amber yard, the same
    13: (-40.5, -21.75),  # cyan yard, south exit
    14: (40.5, -21.75),   # amber yard, the same
    15: (-40.5, 22.25),   # cyan yard, north exit
    16: (40.5, 22.25),    # amber yard, the same
    17: (-45.0, 0.0),     # cyan yard, on the way to the middle exit
    18: (45.0, 0.0),      # amber yard, the same
}


# ------------------------------------------------------------------ vantage points: where bots with a long-range weapon go
# One line each, for the west team: name, x, y, heading in degrees (0 = towards the enemy, east; 90 = north). The east team gets the
# mirror image. They become `vantage_NN` empties whose forward (local +Y) is the view. A place should overlook ground 12 to 45 m
# away, have cover in front of it if possible, and be walkable for bots: `vantages()` below checks the first, `walk_check` the last.
VANTAGES = [
    ("lighthouse rock, front wall", 5.0, 2.5, -45),
    ("lighthouse rock, far side", 8.5, 13.1, 0),
    ("lighthouse rock, near corner", -8.3, 3.4, -25),
    ("cliff path, end of the outer wall", -23.3, 24.2, -45),
    ("cliff path, end of the inner wall", -13.0, 24.2, -50),
    ("cliff path, over the gulch", 4.6, 23.6, -70),
    ("pier end", -0.6, -42.0, 80),
    ("street, wall at the plaza", -15.3, -10.5, 0),
]
VANTAGE_MIN_VIEW = 12   # cover points in view, 12 to 45 m away


def pickup_pads():
    """A thin plate under every pickup. Drawn only: no collision, so walking and the navmesh do not change."""
    g = G("Ground-col")
    ground = BVHTree.FromPolygons([Vector(v) for v in g.verts], g.faces)
    for x, y in PICKUPS.values():
        ring = lambda r, z: [(x + r * math.cos((i + 0.5) * math.tau / 8), y + r * math.sin((i + 0.5) * math.tau / 8), z)
                             for i in range(8)]
        # low ground is a few cm uneven: the plate lies on its highest point, the rim goes down to its lowest
        hit = [ground.ray_cast(Vector(p), Vector((0, 0, -1)))[0].z for r in (0.8, 0.6, 0.3, 0.0) for p in ring(r, HZ + 1.0)]
        lo, hi = (HZ, HZ) if min(hit) > HZ - 0.001 else (min(hit) - 0.01, max(hit))
        steps = [ring(0.80, lo), ring(0.72, hi + 0.035), ring(0.60, hi + 0.035), ring(0.52, hi + 0.035)]
        for (a, b), mat in zip(zip(steps, steps[1:]), ("metal", "metal", "lamp")):
            G("PickupPads").add(a + b, [(i, (i + 1) % 8, (i + 1) % 8 + 8, i + 8) for i in range(8)], look(mat))
        G("PickupPads").add(steps[-1], [tuple(range(8))], look("metal"))
        print("pickup pad (%.1f, %.1f): ground %.3f..%.3f, plate top %.3f" % (x, y, min(hit), max(hit), hi + 0.035))


# ------------------------------------------------------------------ pier, sea, shore, scenery
# The edges are open all round: whoever walks or is thrown off them falls into the sea and dies there. The game's kill zone
# (arena.tscn) covers all water up to KILL_TOP. So everything out there is either higher and solid (pier, boats in the
# berth), or never reaches KILL_TOP (rocks awash), or is so far out that nobody gets there (sea stacks).
KILL_TOP = 0.3
PIER = (-3.0, 3.0, -46.0, -35.3)


def pier():
    x0, x1, y0, y1 = PIER
    y = y0
    i = 0
    while y < y1 - 0.01:
        yy = min(y + 0.9, y1)
        box("Decor", "wood" if i % 3 == 0 else "wood_light", x0, x1, y, yy - 0.04, GZ - 0.18, GZ + 0.005)
        y, i = yy, i + 1
    box("Pier-colonly", "wood", x0, x1, y0, y1 + 0.3, GZ - 0.3, GZ)
    for px in (x0 + 0.15, x1 - 0.15):
        for py in (y0 + 0.2, y0 + 3.7, y0 + 7.2):
            frustum(SOLID_DECOR, "wood", px, py, -1.5, 0.22, 0.2, 3.3, 7)
    crate(-1.8, -43.5)
    crate(-1.8, -42.3, size=1.0, rot=0.3)
    crate_stack(1.6, -40.5, 1)
    cover(-1.8, -44.8)
    boat(-6.5, -42.0, math.pi / 2 + 0.08, z=-0.35, L=7.0, W=2.8, H=1.5, upturned=False, mat="red")
    boat(7.0, -40.5, math.pi / 2 - 0.12, z=-0.35, L=6.0, W=2.4, H=1.3, upturned=False, mat="white")


def shore_path():
    """Island outline with the pier spliced into its south edge."""
    out = []
    x0, x1, y0, _ = PIER
    for i, a in enumerate(OUTLINE):
        b = OUTLINE[(i + 1) % len(OUTLINE)]
        out.append(a)
        if a == (-10, -35.5) and b == (10, -35.5):
            out += [(x0, -35.5), (x0, y0), (x1, y0), (x1, -35.5)]
    return out


def shoreline():
    # Steep, so that nobody can stand on it: over the edge means into the water.
    rock_skirt(OUTLINE, GZ, -1.6, out=0.55, step=3.0, key="island")
    r = random.Random("shore")
    path = OUTLINE
    for i in range(len(path)):
        a, b = Vector(path[i]), Vector(path[(i + 1) % len(path)])
        d = (b - a).normalized()
        nrm = Vector((d.y, -d.x))
        for j in range(int((b - a).length // 4.5)):
            p = a + d * (j * 4.5 + r.uniform(0.5, 3.5))
            north = p.y > 30
            size = r.uniform(1.8, 3.4) if north else r.uniform(0.5, 1.3)
            q = p + nrm * (size + r.uniform(0.4, 2.0))
            if abs(q.x) < 11 and q.y < -34:
                continue  # keep the pier berth clear
            # Awash: the tips break the surface but stay below KILL_TOP, so nobody ever stands on one.
            rock("Scenery", "rock" if r.random() < 0.6 else "rock_dark", q.x, q.y, 0.0, size, size, size * 0.45,
                 "shore%d-%d" % (i, j), top=r.uniform(0.02, KILL_TOP - 0.08))
    # distant sea stacks and islets: 35 m or more from the shore, farther than any jump or throw; not solid
    for i, (x, y, rr, h) in enumerate([(-95, 55, 9, 14), (-70, 85, 5, 9), (30, 100, 14, 11), (105, 40, 7, 16),
                                       (90, -70, 11, 8), (-100, -50, 8, 10), (-20, -110, 6, 6)]):
        rock("Scenery", "rock_dark", x, y, 0, rr, rr, h, "far%d" % i, subdiv=2, jitter=0.18)
        rock("Scenery", "rock", x + rr, y - rr * 0.4, -0.5, rr * 0.5, rr * 0.5, h * 0.4, "farb%d" % i)


def sea():
    """Flat and coarse: the game draws its own animated sea and hides this one."""
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=260)
    G("Sea").add_bm(bm, M["sea"], recalc=False)


TUFTS = []  # (root, half width vector, tip)


def grass_tufts():
    """Tiny flat decoration (no collision, below knee height)."""
    r = random.Random("tufts")
    placed = 0
    while placed < 260:
        x, y = r.uniform(-52, 52), r.uniform(-19, 36)
        if not inside((x, y), OUTLINE) or ground_material(x, y) != "grass":
            continue
        if any(poly_dist((x, y), p) < 0.8 or inside((x, y), p) for p in
               list(PLATFORMS.values()) + [ramp_poly(q) for q in RAMPS]):
            continue
        for k in range(3):
            p = Vector((x + r.uniform(-0.25, 0.25), y + r.uniform(-0.25, 0.25), GZ - 0.05))
            a = r.uniform(0, math.tau)
            TUFTS.append((p, Vector((math.cos(a), math.sin(a), 0)) * 0.07,
                          p + Vector((r.uniform(-0.1, 0.1), r.uniform(-0.1, 0.1), r.uniform(0.25, 0.42)))))
        placed += 1


# ------------------------------------------------------------------ build
for sgn in (-1, 1):  # footprints must exist before the ground is triangulated
    half(sgn)
centre()
pier()
build_ground()
top_z = lighthouse()
shoreline()
sea()
grass_tufts()
pickup_pads()

coll = bpy.data.collections.new("Arena")
scene.collection.children.link(coll)


def body_mesh(name, g):
    me = bpy.data.meshes.new(name.removesuffix("-col") + "_body")
    me.from_pydata(g.verts, [], g.faces)
    me.update()
    return me


BODIES = {name: body_mesh(name, g) for name, g in GROUPS.items()}  # exactly the primitives


# ------------------------------------------------------------------ empties
def bvh_of(pred):
    verts, faces = [], []
    for name, g in GROUPS.items():
        if pred(name):
            n = len(verts)
            verts += g.verts
            faces += [[i + n for i in f] for f in g.faces]
    return BVHTree.FromPolygons(verts, faces)


FLOOR = bvh_of(lambda n: n in ("Ground-col", "Ramps-col", "Pier-colonly"))
SOLID = bvh_of(lambda n: n.endswith("-col") or n.endswith("-colonly"))
DOWN = Vector((0, 0, -1))


def floor_z(x, y):
    hit = FLOOR.ray_cast(Vector((x, y, 20)), DOWN)[0]
    return None if hit is None else hit.z


def clear(x, y, z, radius=0.42):
    """Capsule-ish free space check at a standing position."""
    for h in (0.55, 0.9, 1.35):
        if SOLID.find_nearest(Vector((x, y, z + h)), radius)[0] is not None:
            return False
    # nothing above the floor = not buried inside a closed prop
    hit = SOLID.ray_cast(Vector((x, y, z + 1.8)), DOWN)[0]
    return hit is not None and abs(hit.z - z) < 0.12


def empty(name, loc, rot_z=0.0, size=0.6, kind="ARROWS"):
    o = bpy.data.objects.new(name, None)
    o.empty_display_type = kind
    o.empty_display_size = size
    o.location = loc
    o.rotation_euler.z = rot_z
    coll.objects.link(o)
    return o


def sees(a, b):
    d = b - a
    return SOLID.ray_cast(a, d.normalized(), d.length - 0.05)[0] is None


SPAWNS = {0: [], 1: []}
PICKUP_SPOTS = []
VANTAGE_SPOTS = []
errors = []
for team, s in ((0, -1), (1, 1)):
    pts = [(x, y) for x in (42.5, 47.0) for y in (-21.0, -14.0, -7.0, 7.0, 14.0, 21.0)]
    for i, (x, y) in enumerate(pts):
        x *= s
        z = floor_z(x, y)
        name = "spawn_t%d_%02d" % (team, i + 1)
        if z is None or not clear(x, y, z, 0.5):
            errors.append("bad spawn %s %.1f %.1f" % (name, x, y))
        # Forward = local +Y in Blender = -Z (Godot forward) after +Y-up export.
        # Team 0 looks toward +X (rot -90 deg), team 1 toward -X.
        empty(name, (x, y, z), math.radians(90 * s))
        SPAWNS[team].append(Vector((x, y, z)))

covers = []
for x, y in COVER:
    z = floor_z(x, y)
    if z is None or not clear(x, y, z):
        # nudge to the nearest free spot
        for rad, ang in ((r, a) for r in (0.25, 0.5, 0.75) for a in range(0, 360, 30)):
            nx, ny = x + rad * math.cos(math.radians(ang)), y + rad * math.sin(math.radians(ang))
            nz = floor_z(nx, ny)
            if nz is not None and clear(nx, ny, nz):
                x, y, z = nx, ny, nz
                break
        else:
            print("dropped cover point", round(x, 1), round(y, 1))
            continue
    if all((Vector((x, y, z)) - c).length > 0.9 for c in covers):
        covers.append(Vector((x, y, z)))
for i, c in enumerate(covers):
    empty("cover_%02d" % (i + 1), c, 0.0, 0.3, "PLAIN_AXES")
for number, (x, y) in PICKUPS.items():
    z = floor_z(x, y)
    if z is None or not clear(x, y, z, 0.5):
        errors.append("bad pickup %d %.1f %.1f" % (number, x, y))
    # Forward is meaningless here; +Y (Godot -Z) like the cover points.
    empty("pickup_%02d" % number, (x, y, z), 0.0, 0.5, "PLAIN_AXES")
    PICKUP_SPOTS.append(Vector((x, y, z)))


def vantages():
    """`vantage_NN`: odd numbers for the west team, even ones for the east."""
    number = 0
    for name, x, y, heading in VANTAGES:
        for side in (1, -1):
            number += 1
            z = floor_z(side * x, y)
            if z is None or not clear(side * x, y, z, 0.5):
                errors.append("vantage %d (%s): no room to stand" % (number, name))
                continue
            at = Vector((side * x, y, z))
            eye = at + Vector((0, 0, 1.5))
            view = [c for c in covers if 12 < (c - at).length < 45 and sees(eye, c + Vector((0, 0, 1.2)))]
            print("vantage_%02d %-34s %d cover points in view" % (number, name, len(view)))
            if len(view) < VANTAGE_MIN_VIEW:
                errors.append("vantage %d (%s) overlooks too little (%d)" % (number, name, len(view)))
            turn = math.radians(heading - 90)  # local +Y is north
            empty("vantage_%02d" % number, at, turn if side > 0 else -turn)
            VANTAGE_SPOTS.append(at)


vantages()
empty("lighthouse_top", (LX, LY - 2.4, top_z), math.pi, 1.0)
empty("map_center", (0.0, -7.0, floor_z(0.0, -7.0)), 0.0, 1.0)


# ------------------------------------------------------------------ verification
def walk_check():
    """0.4 m grid flood fill: a cheap stand-in for navmesh connectivity."""
    step = 0.4
    nodes = {}
    for i in range(int(-56 / step), int(56 / step) + 1):
        for j in range(int(-48 / step), int(40 / step) + 1):
            x, y = i * step, j * step
            z = floor_z(x, y)
            if z is not None and clear(x, y, z, 0.38):
                nodes[(i, j)] = z
    near = lambda p: min(nodes, key=lambda k: (k[0] * step - p.x) ** 2 + (k[1] * step - p.y) ** 2 + (nodes[k] - p.z) ** 2)
    start = near(SPAWNS[0][0])
    seen, q = {start}, deque([start])
    while q:
        i, j = q.popleft()
        for k in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
            if k in nodes and k not in seen and abs(nodes[k] - nodes[(i, j)]) <= 0.3:
                seen.add(k)
                q.append(k)
    bad = [p for p in SPAWNS[0] + SPAWNS[1] + covers + PICKUP_SPOTS + VANTAGE_SPOTS if near(p) not in seen]
    print("walk grid: %d free cells, %d reachable (%.0f m2); unreachable points: %s" %
          (len(nodes), len(seen), len(seen) * step * step, [tuple(round(v, 1) for v in p) for p in bad]))
    outside = [k for k in seen if not inside((k[0] * step, k[1] * step), shore_path())]
    print("reachable cells outside the shore:", len(outside))
    return nodes, seen, step


def shore_check():
    """Nothing to stand on between the edge and the open sea."""
    for name, limit in (("Scenery", None), ("IslandSides-col", 46.0), ("Cliffs-col", 46.0)):
        g = GROUPS[name]
        for f in g.faces:
            pts = [Vector(g.verts[i]) for i in f]
            c = sum(pts, Vector()) / len(pts)
            if limit is None:
                if max(p.z for p in pts) > KILL_TOP and abs(poly_dist((c.x, c.y), OUTLINE)) < 25:
                    errors.append("scenery above the kill zone near the shore at %.1f %.1f %.1f" % tuple(c))
            else:
                slope = math.degrees((pts[1] - pts[0]).cross(pts[2] - pts[0]).angle(Vector((0, 0, 1))))
                if min(slope, 180 - slope) < limit + 5:
                    errors.append("shore too flat (%.0f degrees) at %.1f %.1f %.1f" % (min(slope, 180 - slope), *c))


def sight_check(nodes, seen, step):
    eye = Vector((0, 0, 1.6))
    n = sum(sees(a + eye, b + eye) for a in SPAWNS[0] for b in SPAWNS[1])
    print("spawn-to-enemy-spawn sight lines:", n, "of", len(SPAWNS[0]) * len(SPAWNS[1]))
    r = random.Random("los")
    pts = [Vector((k[0] * step, k[1] * step, nodes[k])) + eye for k in r.sample(sorted(seen), 700)]
    d = sorted((a - b).length for i, a in enumerate(pts) for b in pts[i + 1:] if sees(a, b))
    print("visible pair distances: median %.0f m, p95 %.0f m, p99 %.0f m, max %.0f m" %
          (d[len(d) // 2], d[int(len(d) * .95)], d[int(len(d) * .99)], d[-1]))
    # enemy spawn visibility from positions outside the enemy compound
    for team, s in ((0, -1), (1, 1)):
        seers = [p for p in pts if p.x * s < 31 and any(sees(p, q + eye) for q in SPAWNS[team])]
        print("team %d spawns visible from %d of %d sampled outside points (%d of them on high ground)" %
              (team, len(seers), len(pts), sum(p.z > 3.5 for p in seers)))
        if "--debug" in sys.argv:
            print(sorted((round(p.x), round(p.y), round(p.z, 1)) for p in seers))


# ------------------------------------------------------------------ drawn meshes
# longest edge, shortest edge worth splitting to, light error that triggers a split, smoothing angle
DETAIL = {
    "Ground": (3.2, 0.75, 0.10, 30), "Ramps": (2.5, 0.8, 0.10, 30), "Cliffs": (3.0, 0.8, 0.12, 80),
    "Walls": (3.4, 1.0, 0.14, 30), "Buildings": (2.6, 0.7, 0.11, 30), "Lighthouse": (3.6, 0.9, 0.12, 60),
    "Props": (2.6, 0.7, 0.12, 60), "Rocks": (2.5, 0.7, 0.14, 80), "Boats": (2.6, 0.7, 0.14, 40),
    "Roofs": (3.2, 0.9, 0.12, 30), "Decor": (6.0, 1.4, 0.24, 50), "Landmark": (3.0, 0.8, 0.2, 60),
    "IslandSides": (4.5, 1.6, 0.16, 80), "Scenery": (14.0, 1.6, 0.18, 80), "Sea": (99.0, 99.0, 9.0, 30),
    "PickupPads": (6.0, 6.0, 9.0, 30),
}


def ground_look(p, lk):
    """Borders between grass and path wander; paving keeps its straight edges. With p = None: is lk fixed?"""
    if p is None:
        return lk is M["floor"]
    q = Vector((p.x * 0.4, p.y * 0.4, 0.0))
    x = p.x + 0.9 * noise.noise(q)
    y = p.y + 0.9 * noise.noise(q + Vector((31.0, 17.0, 5.0)))
    if p.z > GZ + 0.5:
        if p.y < 19:
            return M["path" if math.hypot(x, y - 9) < 6.5 else "grass"]
        return M["path" if 26 < y < 30 else "grass"]
    here = ground_material(p.x, p.y)
    warped = ground_material(x, y)
    return M[here if here == "paving" or warped in ("paving", "floor") else warped]


def triangles_of(name):
    me = BODIES[name]
    me.calc_loop_triangles()
    return [(tuple(t.vertices), t.polygon_index) for t in me.loop_triangles]


def add_visual(name, light):
    g = GROUPS[name]
    short = name.removesuffix("-col")
    longest, shortest, tol, smooth = DETAIL[short]
    tris = triangles_of(name)
    mesh = bake.Mesh(g.verts, [t for t, _ in tris], [g.mats[p] for _, p in tris], smooth)
    poly = [p for _, p in tris]
    coarse = len(mesh.t)
    if short == "Ground":
        n0 = len(mesh.plane)
        mesh.cut_materials(ground_look)
        poly += [None] * (len(mesh.plane) - n0)
    if short != "Sea":
        # nothing below the waterline is drawn; hidden faces go first to save work, then hidden parts of faces
        mesh.drop_hidden(light, -0.35)
        mesh.refine(light, longest, shortest, tol)
        mesh.drop_hidden(light, -0.35)
        col = mesh.bake(light)
    else:
        col = np.ones((len(mesh.t), 3, 3))

    extent = {}

    def info(f):
        """UV box and centre of the primitive face that triangle f belongs to."""
        i = poly[f]
        if i is None:
            return ((0, 0), (1, 1)), Vector((0, 0, 0))
        if i not in extent:
            pts = [Vector(g.verts[k]) for k in g.faces[i]]
            u, v = bake.frame(mesh.plane[f])
            us, vs = [p.dot(u) for p in pts], [p.dot(v) for p in pts]
            extent[i] = ((min(us), min(vs)), (max(us), max(vs))), sum(pts, Vector((0, 0, 0))) / len(pts)
        return extent[i]

    verts, faces, normals, uvs, looks = list(mesh.v), [], [], [], []
    for k, (tri, cn, f) in enumerate(mesh.t):
        lk = mesh.spec[f]
        ext, centre = info(f)
        faces.append(tri)
        normals += cn
        looks.append(lk.mat)
        uvs += [bake.uv_of(mesh.v[a], mesh.plane[f], lk, ext, centre) for a in tri]
        if lk.emit:
            col[k] = 1.0
            continue
        col[k] *= lk.tint
        if lk.mat.name in ("M_Grass", "M_Path", "M_Rock", "M_Paving"):  # broad tone changes hide the tiling
            for j, a in enumerate(tri):
                col[k, j] *= 0.93 + 0.14 * noise.noise(mesh.v[a] * 0.16)
    if short == "Ground":  # grass tufts share the ground's grass surface: no extra draw call
        extra = []
        for root, half, tip in TUFTS:
            base = np.minimum(light.sample(root + bake.UP * 0.12, bake.UP, bake.UP, light.fine[0])[0], 1.0)
            for h in (half, -half):
                n = len(verts)
                verts += [root - h, root + h, tip]
                faces.append((n, n + 1, n + 2))
                normals += [bake.UP] * 3
                looks.append(M["grass"].mat)
                uvs += [(root.x, root.y), (root.x + 0.05, root.y), (root.x + 0.03, root.y + 0.1)]
                extra.append([base * 0.62, base * 0.62, np.minimum(base * 1.1, 1.0)])
        col = np.concatenate([col, np.array(extra)])

    used = sorted({i for f in faces for i in f})
    new = {i: k for k, i in enumerate(used)}
    me = bpy.data.meshes.new(short)
    me.from_pydata([verts[i] for i in used], [], [[new[i] for i in f] for f in faces])
    slots = list(dict.fromkeys(looks))
    for m in slots:
        me.materials.append(m)
    me.polygons.foreach_set("material_index", [slots.index(m) for m in looks])
    me.polygons.foreach_set("use_smooth", [True] * len(faces))
    me.uv_layers.new(name="UVMap").data.foreach_set("uv", np.array(uvs, np.float32).ravel())
    attr = me.color_attributes.new("Light", "BYTE_COLOR", "CORNER")
    attr.data.foreach_set("color", np.concatenate([col, np.ones((*col.shape[:2], 1))], 2).astype(np.float32).ravel())
    me.color_attributes.active_color = attr
    me.color_attributes.render_color_index = 0
    me.normals_split_custom_set([tuple(n) for n in normals])
    ob = bpy.data.objects.new(short, me)
    coll.objects.link(ob)
    print("  %-12s %6d -> %6d tris, %d materials" % (short, coarse, len(faces), len(slots)))
    return ob


def add_body(name, parent=None):
    """Collision only, straight from the primitives. Under a drawn mesh it becomes <Mesh>/<body> in Godot."""
    short = name.removesuffix("-col").removesuffix("-colonly")
    # The game's map test looks the rocks up as Rocks/StaticBody3D, the name Godot's "-col" suffix gave it.
    label = name if parent is None else "StaticBody3D-colonly" if short == "Rocks" else short + "Body-colonly"
    ob = bpy.data.objects.new(label, BODIES[name])
    ob.parent = parent
    coll.objects.link(ob)


nodes, seen, step = walk_check()
sight_check(nodes, seen, step)
shore_check()
for e in errors:
    print("ERROR", e)
print("spawns %d/%d cover %d" % (len(SPAWNS[0]), len(SPAWNS[1]), len(covers)))

occ_v, occ_t = [], []
for name, g in GROUPS.items():
    if not name.endswith("-colonly") and name not in ("Sea", "PickupPads"):  # pads are too thin to shade the ground
        occ_t += [[i + len(occ_v) for i in t] for t, _ in triangles_of(name)]
        occ_v += [tuple(v) for v in g.verts]
light = bake.Light(occ_v, occ_t)
drawn = {}
for name in GROUPS:
    if name.endswith("-colonly"):
        add_body(name, drawn.get(name.removesuffix("-colonly")))  # "Decor-colonly" goes under "Decor"
    else:
        ob = drawn[name] = add_visual(name, light)
        if name.endswith("-col"):
            add_body(name, ob)
print("drawn triangles:", sum(len(o.data.polygons) for o in coll.objects if o.type == "MESH" and not o.name.endswith("-colonly")))


# ------------------------------------------------------------------ export, save, render
(ROOT / "exports").mkdir(exist_ok=True)
GODOT_MAPS.mkdir(parents=True, exist_ok=True)
glb = ROOT / "exports/arena.glb"
bpy.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", export_yup=True, export_cameras=False,
                          export_lights=False, export_apply=True, export_animations=False, use_selection=False,
                          export_vertex_color="ACTIVE", export_all_vertex_colors=False, export_image_format="AUTO")
shutil.copy(glb, GODOT_MAPS / "arena.glb")

for o in coll.objects:
    if o.name.endswith("-colonly"):
        o.hide_render = True
        o.hide_set(True)

# Preview like the game draws it: unlit, texture x vertex colour.
for name, m in MATERIALS.items():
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
wt = world.node_tree
geo, sep, grad = (wt.nodes.new(t) for t in ("ShaderNodeTexCoord", "ShaderNodeSeparateXYZ", "ShaderNodeValToRGB"))
wt.links.new(geo.outputs["Generated"], sep.inputs[0])
wt.links.new(sep.outputs["Z"], grad.inputs[0])
grad.color_ramp.elements[0].color = (0.79, 0.37, 0.22, 1)
grad.color_ramp.elements[1].color = (0.03, 0.07, 0.22, 1)
grad.color_ramp.elements[1].position = 0.6
wt.links.new(grad.outputs[0], next(n for n in wt.nodes if n.type == "BACKGROUND").inputs["Color"])
cam_d = bpy.data.cameras.new("Camera")
cam = bpy.data.objects.new("Camera", cam_d)
scene.collection.objects.link(cam)
scene.camera = cam
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = 1280, 720
scene.view_settings.view_transform = "Standard"
bpy.ops.wm.save_as_mainfile(filepath=str(ROOT / "scenes/arena.blend"))


def shot(name, loc, target, lens=35, ortho=None):
    cam_d.type = "ORTHO" if ortho else "PERSP"
    if ortho:
        cam_d.ortho_scale = ortho
    cam_d.lens = lens
    cam_d.clip_end = 1000
    cam.location = loc
    cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = str(ROOT / "renders" / ("arena_%s.png" % name))
    bpy.ops.render.render(write_still=True)


if "--no-render" not in sys.argv:
    shot("top", (0, -4, 150), (0, -3.999, 0), ortho=158)
    shot("overview", (-62, -92, 64), (2, -2, 2), 40)
    shot("east", (75, 45, 42), (0, -2, 3), 35)
    shot("harbour", (-30, -55, 16), (0, -18, 2), 30)
    shot("eye_street", (-25.5, -3.2, GZ + 1.65), (0, -3.0, 3.0), 20)
    shot("eye_harbour", (-28, -18, GZ + 1.65), (0, -26, 2.0), 20)
    shot("eye_cliff", (-22, 27.5, HZ + 1.65), (0, 25, 3.5), 20)
    shot("eye_spawn", (-47, -14, GZ + 1.65), (-33, -2, 2.0), 18)
