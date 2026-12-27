"""Builds the arena weapons (katana, pistol, smg) and exports one GLB each.

    blender -b --python scenes/weapons.py

Convention: object origin = right-hand grip point, barrel/blade along -Y, up = +Z, metres.
Every weapon has one child empty: `muzzle` (guns) or `tip` (katana).
"""
import bpy, bmesh, math, os
from pathlib import Path
from mathutils import Vector

def game_dir():
    """The neon-arena Godot project: $NEON_ARENA_DIR, else a checkout next to this repo."""
    here = Path(__file__).resolve().parent.parent.parent
    cands = [here / "neon-arena", here / "godot/neon-arena"]
    return Path(os.environ.get("NEON_ARENA_DIR") or next((c for c in cands if c.exists()), cands[0]))

OUT_DIR = str(game_dir() / "assets/weapons")
ARMOR, GRIP, GLOW = 0, 1, 2


def material(name, rgb, rough, metal, emit=0.0):
    m = bpy.data.materials.get(name)
    if m:
        return m
    m = bpy.data.materials.new(name)
    if not m.node_tree:
        m.use_nodes = True
    m.diffuse_color = (*rgb, 1)
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*rgb, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emit:
        b.inputs["Emission Color"].default_value = (*rgb, 1)
        b.inputs["Emission Strength"].default_value = emit
    return m


def materials():
    return [material("M_Armor_Weapon", (0.02, 0.023, 0.032), 0.35, 0.7),
            material("M_Grip_Weapon", (0.014, 0.016, 0.02), 0.75, 0.0),
            material("M_Glow_Weapon", (0.05, 0.75, 1.0), 0.3, 0.0, 6.0)]


class Kit:
    def __init__(self):
        self.bm = bmesh.new()

    def merge(self, part, mat):
        for f in part.faces:
            if mat is not None:
                f.material_index = mat
        me = bpy.data.meshes.new("tmp")
        part.to_mesh(me)
        part.free()
        self.bm.from_mesh(me)
        bpy.data.meshes.remove(me)

    def plate(self, profile, hw, mat=ARMOR, bevel=0.003, x=0.0):
        """Side profile [(y, z), ...] extruded to +-hw in X, all edges chamfered."""
        p = bmesh.new()
        a = [p.verts.new((x - hw, y, z)) for y, z in profile]
        b = [p.verts.new((x + hw, y, z)) for y, z in profile]
        n = len(profile)
        p.faces.new(a)
        p.faces.new(b)
        for i in range(n):
            p.faces.new((a[i], a[(i + 1) % n], b[(i + 1) % n], b[i]))
        bmesh.ops.recalc_face_normals(p, faces=p.faces)
        if bevel:
            bmesh.ops.bevel(p, geom=list(p.edges), offset=bevel, segments=1, affect="EDGES")
        self.merge(p, mat)

    def box(self, y0, y1, z0, z1, hw, mat=ARMOR, bevel=0.003, x=0.0):
        self.plate([(y0, z0), (y1, z0), (y1, z1), (y0, z1)], hw, mat, bevel, x)

    def loft(self, rings, seg=10, mat=ARMOR, mats=None):
        """rings = [(y, z_centre, radius_x, radius_z)]; mats = material per ring gap."""
        p = bmesh.new()
        rows = [[p.verts.new((rx * math.cos(2 * math.pi * i / seg), y, z + rz * math.sin(2 * math.pi * i / seg)))
                 for i in range(seg)] for y, z, rx, rz in rings]
        for j in range(len(rows) - 1):
            for i in range(seg):
                f = p.faces.new((rows[j][i], rows[j][(i + 1) % seg], rows[j + 1][(i + 1) % seg], rows[j + 1][i]))
                f.material_index = mats[j] if mats else mat
        for r, k in ((rows[0], 0), (rows[-1], -1)):
            p.faces.new(r).material_index = mats[k] if mats else mat
        bmesh.ops.recalc_face_normals(p, faces=p.faces)
        self.merge(p, None)

    def finish(self, name, empty, loc):
        bm = self.bm
        for f in bm.faces:
            f.smooth = True
        for e in bm.edges:
            if len(e.link_faces) == 2 and e.calc_face_angle(0) > math.radians(32):
                e.smooth = False
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        tris = sum(len(f.verts) - 2 for f in bm.faces)
        bm.free()
        for m in materials():
            me.materials.append(m)
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        em = bpy.data.objects.new(empty, None)
        em.empty_display_size = 0.03
        em.location = loc
        em.parent = ob
        bpy.context.scene.collection.objects.link(em)
        cs = [v.co for v in me.vertices]
        size = [max(c[i] for c in cs) - min(c[i] for c in cs) for i in range(3)]
        print("WEAPON %-7s tris=%d  width=%.3f length=%.3f height=%.3f  %s=%s" % (name, tris, *size, empty, tuple(loc)))
        return ob


def build_smg():
    k = Kit()
    k.plate([(0.075, 0.05), (0.075, 0.098), (0.05, 0.108), (-0.13, 0.108), (-0.15, 0.098), (-0.15, 0.05)], 0.021)
    k.plate([(0.045, 0.028), (0.06, 0.055), (-0.135, 0.055), (-0.135, 0.03)], 0.016)
    k.plate([(-0.022, 0.035), (0.022, 0.035), (0.036, -0.062), (-0.004, -0.066)], 0.0135, GRIP, 0.004)
    k.box(-0.004, 0.036, -0.074, -0.062, 0.015, ARMOR, 0.002)
    k.box(-0.078, -0.018, -0.006, -0.001, 0.005, ARMOR, 0.001)            # trigger guard
    k.box(-0.080, -0.074, -0.006, 0.034, 0.005, ARMOR, 0.001)
    k.plate([(-0.036, 0.032), (-0.044, 0.032), (-0.050, 0.008), (-0.045, 0.008)], 0.003, GLOW, 0)
    k.plate([(-0.088, 0.045), (-0.128, 0.045), (-0.134, -0.05), (-0.148, -0.13), (-0.108, -0.138), (-0.094, -0.05)],
            0.012, ARMOR, 0.003)                                            # magazine
    k.plate([(-0.104, 0.02), (-0.112, 0.02), (-0.118, -0.05), (-0.131, -0.122), (-0.123, -0.124), (-0.110, -0.05)],
            0.0128, GLOW, 0)
    k.plate([(-0.15, 0.052), (-0.15, 0.1), (-0.262, 0.098), (-0.272, 0.088), (-0.272, 0.058), (-0.255, 0.05)], 0.0185)
    for y in (-0.170, -0.196, -0.222, -0.248):                              # handguard vents
        k.plate([(y, 0.064), (y - 0.012, 0.064), (y - 0.006, 0.086), (y + 0.006, 0.086)], 0.0195, GRIP, 0)
    k.plate([(-0.192, 0.052), (-0.230, 0.052), (-0.226, -0.052), (-0.198, -0.056)], 0.0125, GRIP, 0.004)  # foregrip
    k.loft([(-0.268, 0.078, 0.010, 0.010), (-0.292, 0.078, 0.010, 0.010), (-0.292, 0.078, 0.0165, 0.0165),
            (-0.300, 0.078, 0.0165, 0.0165), (-0.306, 0.078, 0.0165, 0.0165), (-0.326, 0.078, 0.0165, 0.0165),
            (-0.330, 0.078, 0.013, 0.013), (-0.330, 0.078, 0.007, 0.007), (-0.315, 0.078, 0.006, 0.006)],
           10, mats=[ARMOR, ARMOR, ARMOR, GLOW, ARMOR, ARMOR, ARMOR, GRIP, GRIP])
    k.plate([(0.07, 0.074), (0.07, 0.096), (0.205, 0.092), (0.205, 0.078)], 0.010)                         # stock
    k.plate([(0.07, 0.058), (0.07, 0.066), (0.2, 0.03), (0.2, 0.018)], 0.006, ARMOR, 0.002)
    k.plate([(0.196, 0.008), (0.196, 0.104), (0.214, 0.108), (0.222, 0.1), (0.222, 0.012), (0.212, 0.004)], 0.0145)
    k.box(-0.245, 0.055, 0.105, 0.113, 0.008, ARMOR, 0.002)                 # top rail
    k.plate([(0.02, 0.112), (0.012, 0.142), (-0.045, 0.142), (-0.06, 0.112)], 0.013)
    k.box(-0.057, 0.017, 0.119, 0.134, 0.0075, GLOW, 0)
    k.plate([(-0.225, 0.112), (-0.238, 0.112), (-0.236, 0.132), (-0.23, 0.132)], 0.004, ARMOR, 0.001)
    k.plate([(0.06, 0.082), (0.06, 0.088), (-0.13, 0.088), (-0.142, 0.077), (-0.142, 0.070), (-0.126, 0.082)],
            0.0222, GLOW, 0)                                               # side light line
    return k.finish("smg", "muzzle", (0, -0.330, 0.078))


def build_pistol():
    k = Kit()
    k.plate([(0.045, 0.04), (0.038, 0.074), (-0.135, 0.074), (-0.15, 0.064), (-0.15, 0.042)], 0.0145)
    k.plate([(0.036, 0.026), (0.046, 0.042), (-0.135, 0.042), (-0.128, 0.028), (-0.06, 0.02)], 0.012)
    k.plate([(-0.022, 0.03), (0.024, 0.03), (0.042, -0.064), (0.0, -0.070)], 0.0135, GRIP, 0.004)
    k.box(-0.001, 0.044, -0.078, -0.066, 0.015, ARMOR, 0.002)
    k.box(-0.072, -0.018, -0.010, -0.005, 0.005, ARMOR, 0.001)
    k.plate([(-0.068, -0.010), (-0.074, -0.006), (-0.080, 0.026), (-0.073, 0.026)], 0.005, ARMOR, 0.001)
    k.plate([(-0.034, 0.026), (-0.042, 0.026), (-0.047, 0.004), (-0.042, 0.004)], 0.003, GLOW, 0)
    k.plate([(0.02, 0.055), (0.02, 0.061), (-0.105, 0.061), (-0.118, 0.052), (-0.142, 0.052), (-0.142, 0.047),
             (-0.115, 0.047), (-0.102, 0.055)], 0.0155, GLOW, 0)
    k.plate([(0.012, 0.0), (0.004, 0.0), (0.018, -0.055), (0.026, -0.055)], 0.0142, GLOW, 0)
    k.loft([(-0.146, 0.058, 0.0095, 0.0095), (-0.158, 0.058, 0.0095, 0.0095), (-0.158, 0.058, 0.006, 0.006),
            (-0.150, 0.058, 0.005, 0.005)], 8, mats=[ARMOR, GLOW, GRIP, GRIP])
    k.box(0.022, 0.034, 0.072, 0.081, 0.009, ARMOR, 0.0015)
    k.box(-0.135, -0.126, 0.072, 0.081, 0.003, ARMOR, 0.001)
    return k.finish("pistol", "muzzle", (0, -0.158, 0.058))


def build_katana():
    k = Kit()
    k.loft([(0.222, 0, 0.009, 0.012), (0.216, 0, 0.0155, 0.0195), (0.205, 0, 0.0155, 0.0195), (0.200, 0, 0.0155, 0.0195),
            (0.196, 0, 0.0125, 0.0165)], 10, mats=[ARMOR, ARMOR, GLOW, ARMOR])
    rings, mats = [], []
    n = 13
    for i in range(n):                                                      # wrapped hilt: alternating ridges
        y0 = 0.196 - i * 0.242 / n
        y1 = 0.196 - (i + 1) * 0.242 / n
        rings += [(y0, 0, 0.0118, 0.0155), (y0 - 0.003, 0, 0.0138, 0.0178), (y1 + 0.003, 0, 0.0138, 0.0178)]
        mats += [GRIP, ARMOR if i % 2 else GRIP, GRIP]
    k.loft(rings + [(-0.046, 0, 0.0118, 0.0155)], 10, mats=mats)
    k.loft([(-0.046, 0, 0.018, 0.022), (-0.052, 0, 0.034, 0.042), (-0.055, 0, 0.037, 0.045), (-0.059, 0, 0.037, 0.045),
            (-0.062, 0, 0.034, 0.042), (-0.066, 0, 0.012, 0.018)], 8, mats=[ARMOR, ARMOR, GLOW, ARMOR, ARMOR])
    k.loft([(-0.064, 0.0, 0.007, 0.0175), (-0.088, 0.0, 0.0062, 0.0165)], 8)  # habaki collar
    # Blade: gently curved, edge down (-Z), spine up. Lower part of the cross-section glows.
    p = bmesh.new()
    y_a, y_b, N = -0.070, -0.745, 14
    rows = []
    for i in range(N + 1):
        t = i / N
        y, zc = y_a + (y_b - y_a) * t, 0.030 * t * t
        h = 0.0155 - 0.0035 * t
        w = 0.0036 - 0.0008 * t
        sec = [(0, h), (w, h - 0.003), (w, -h * 0.1), (w * 0.62, -h * 0.55), (0, -h), (-w * 0.62, -h * 0.55), (-w, -h * 0.1),
               (-w, h - 0.003)]
        rows.append([p.verts.new((x, y, zc + z)) for x, z in sec])
    tip = p.verts.new((0, -0.785, 0.030 + 0.012))
    gl = {3, 4}
    for a, b in zip(rows, rows[1:]):
        for i in range(8):
            p.faces.new((a[i], a[(i + 1) % 8], b[(i + 1) % 8], b[i])).material_index = GLOW if i in gl else ARMOR
    for i in range(8):
        p.faces.new((rows[-1][i], rows[-1][(i + 1) % 8], tip)).material_index = GLOW if i in gl | {2, 5} else ARMOR
    p.faces.new(rows[0])
    bmesh.ops.recalc_face_normals(p, faces=p.faces)
    k.merge(p, None)
    return k.finish("katana", "tip", (0, -0.785, 0.042))


BUILDERS = {"katana": build_katana, "pistol": build_pistol, "smg": build_smg}


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    for name, fn in BUILDERS.items():
        ob = fn()
        for o in bpy.context.scene.objects:
            o.select_set(o == ob or o.parent == ob)
        bpy.context.view_layer.objects.active = ob
        bpy.ops.export_scene.gltf(filepath="%s/%s.glb" % (OUT_DIR, name), export_format="GLB", use_selection=True,
                                  export_yup=True, export_apply=True, export_animations=False)
        for o in [ob] + list(ob.children):       # keep names free of .001 suffixes
            bpy.data.objects.remove(o)


if __name__ == "__main__":
    main()
