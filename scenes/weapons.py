"""Builds the arena weapons (katana, pistol, smg, sniper, hammer, heavy_pistol, volt_rifle, shotgun) and exports one GLB each.

    blender -b --python scenes/weapons.py

Convention: object origin = right-hand grip point, barrel/blade along -Y, up = +Z, metres.
Every weapon has one child empty: `muzzle` (guns) or `tip` (katana; on the hammer the middle of the
striking face). Parts that the game moves are separate child meshes: the `cell_N` of the volt rifle, the
`shell_N` and the `pump` of the shotgun.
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
SCOPE_Z = 0.164  # sniper scope axis above the grip
SMG_SIGHT_Z, PISTOL_SIGHT_Z, HEAVY_SIGHT_Z = 0.143, 0.095, 0.108  # lines of sight: `sight_rear` and `sight_front` in the game's defs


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

    def loft(self, rings, seg=10, mat=ARMOR, mats=None, tube=False):
        """rings = [(y, z_centre, radius_x, radius_z)]; mats = material per ring gap.
        tube: the last ring joins the first instead of capping both ends, which leaves a hole along Y."""
        p = bmesh.new()
        rows = [[p.verts.new((rx * math.cos(2 * math.pi * i / seg), y, z + rz * math.sin(2 * math.pi * i / seg)))
                 for i in range(seg)] for y, z, rx, rz in rings]
        for j in range(len(rows) if tube else len(rows) - 1):
            nxt = rows[(j + 1) % len(rows)]
            for i in range(seg):
                f = p.faces.new((rows[j][i], rows[j][(i + 1) % seg], nxt[(i + 1) % seg], nxt[i]))
                f.material_index = mats[j] if mats else mat
        for r, k in () if tube else ((rows[0], 0), (rows[-1], -1)):
            p.faces.new(r).material_index = mats[k] if mats else mat
        bmesh.ops.recalc_face_normals(p, faces=p.faces)
        self.merge(p, None)

    def drum(self, rings, mats, y=0.0):
        """Square block with cut corners, stacked along Z: rings = [(z, half_x, half_y, corner cut)], mats per ring gap;
        the ends are closed with the first and last material. The mirror image below z = 0 is added as well."""
        for s in (1, -1):
            p = bmesh.new()
            rows = []
            for z, hx, hy, c in rings:
                sec = [(hx, hy - c), (hx - c, hy), (-hx + c, hy), (-hx, hy - c), (-hx, -hy + c), (-hx + c, -hy), (hx - c, -hy),
                       (hx, -hy + c)]
                rows.append([p.verts.new((a, y + b, s * z)) for a, b in sec])
            for a, b, m in zip(rows, rows[1:], mats):
                for i in range(8):
                    f = p.faces.new((a[i], a[(i + 1) % 8], b[(i + 1) % 8], b[i]))
                    f.material_index = m
            p.faces.new(rows[-1]).material_index = mats[-1]
            bmesh.ops.recalc_face_normals(p, faces=p.faces)
            if s * (p.faces[:][-1].normal.z) < 0:                           # the open side is at z = 0
                bmesh.ops.reverse_faces(p, faces=p.faces)
            self.merge(p, None)

    def blade(self, rings, mats):
        """Upright blade of one piece, closed at both ends: rings = [(z, y0, y1, half width)] from the bottom up, mats per ring gap."""
        p = bmesh.new()
        rows = [[p.verts.new(v) for v in ((-hw, y0, z), (hw, y0, z), (hw, y1, z), (-hw, y1, z))] for z, y0, y1, hw in rings]
        for a, b, m in zip(rows, rows[1:], mats):
            for i in range(4):
                p.faces.new((a[i], a[(i + 1) % 4], b[(i + 1) % 4], b[i])).material_index = m
        p.faces.new(rows[0]).material_index = mats[0]
        p.faces.new(rows[-1]).material_index = mats[-1]
        bmesh.ops.recalc_face_normals(p, faces=p.faces)
        self.merge(p, None)

    def sights(self, z, base, post, x, hw, blade, tip):
        """Iron sights that are open by their shape, because the game cuts nothing away: z = the line of sight. Side profiles [(y, z), ...]
        of the base, which starts inside the gun and joins the two posts at +-x (half width hw), then the lower rings of the front blade,
        from inside the gun up, and the y of its lit tip. tests/test_aim.gd in the game measures the picture."""
        self.plate(base, x + hw, ARMOR, 0.0015)
        for s in (1, -1):
            self.plate(post, hw, ARMOR, 0.001, x=s * x)
        self.blade(blade + [(z - 0.005, tip - 0.0055, tip + 0.005, 0.0014), (z, tip - 0.0045, tip + 0.004, 0.0014)], [ARMOR, ARMOR, GLOW])

    def lathe(self, rings, mats, seg=8):
        """Upright round body, closed at both ends: rings = [(z, radius)] from the bottom up, mats per ring gap; the ends take the
        first and the last material."""
        p = bmesh.new()
        rows = [[p.verts.new((r * math.cos(2 * math.pi * (i + 0.5) / seg), r * math.sin(2 * math.pi * (i + 0.5) / seg), z))
                 for i in range(seg)] for z, r in rings]
        for a, b, m in zip(rows, rows[1:], mats):
            for i in range(seg):
                p.faces.new((a[i], a[(i + 1) % seg], b[(i + 1) % seg], b[i])).material_index = m
        for r, m in ((rows[0], mats[0]), (rows[-1], mats[-1])):
            p.faces.new(r).material_index = m
        bmesh.ops.recalc_face_normals(p, faces=p.faces)
        self.merge(p, None)

    def mesh(self, name):
        """The finished mesh datablock, and its number of triangles."""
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
        return me, tris

    def finish(self, name, empty, loc):
        me, tris = self.mesh(name)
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
    # sights, see `Kit.sights`: two long cheeks at the back, a blade near the end of the rail
    k.sights(SMG_SIGHT_Z, base=[(0.022, 0.104), (0.015, 0.121), (-0.047, 0.121), (-0.062, 0.104)],
             post=[(0.0145, 0.116), (0.010, SMG_SIGHT_Z - 0.0045), (-0.043, SMG_SIGHT_Z - 0.0045), (-0.055, 0.116)], x=0.0148, hw=0.0026,
             blade=[(0.106, -0.243, -0.205, 0.0045), (0.113, -0.242, -0.208, 0.0024)], tip=-0.233)
    k.plate([(0.06, 0.082), (0.06, 0.088), (-0.13, 0.088), (-0.142, 0.077), (-0.142, 0.070), (-0.126, 0.082)],
            0.0222, GLOW, 0)                                               # side light line
    return k.finish("smg", "muzzle", (0, -0.330, 0.078))


def build_pistol():
    k = Kit()
    # the slide falls away towards the muzzle, out of the picture in the sights
    k.plate([(0.045, 0.04), (0.038, 0.074), (-0.135, 0.0675), (-0.15, 0.060), (-0.15, 0.042)], 0.0145)
    k.plate([(0.036, 0.026), (0.046, 0.042), (-0.135, 0.042), (-0.128, 0.028), (-0.06, 0.02)], 0.012)
    k.plate([(-0.022, 0.03), (0.024, 0.03), (0.042, -0.064), (0.0, -0.070)], 0.0135, GRIP, 0.004)
    k.box(-0.001, 0.044, -0.078, -0.066, 0.015, ARMOR, 0.002)
    k.box(-0.072, -0.018, -0.010, -0.005, 0.005, ARMOR, 0.001)
    k.plate([(-0.068, -0.010), (-0.074, -0.006), (-0.080, 0.026), (-0.073, 0.026)], 0.005, ARMOR, 0.001)
    k.plate([(-0.034, 0.026), (-0.042, 0.026), (-0.047, 0.004), (-0.042, 0.004)], 0.003, GLOW, 0)
    k.plate([(0.02, 0.055), (0.02, 0.061), (-0.105, 0.061), (-0.118, 0.052), (-0.142, 0.052), (-0.142, 0.047),
             (-0.115, 0.047), (-0.102, 0.055)], 0.0151, GLOW, 0)
    k.plate([(0.012, 0.0), (0.004, 0.0), (0.018, -0.055), (0.026, -0.055)], 0.0142, GLOW, 0)
    k.loft([(-0.146, 0.058, 0.0095, 0.0095), (-0.158, 0.058, 0.0095, 0.0095), (-0.158, 0.058, 0.006, 0.006),
            (-0.150, 0.058, 0.005, 0.005)], 8, mats=[ARMOR, GLOW, GRIP, GRIP])
    k.sights(PISTOL_SIGHT_Z, base=[(0.0440, 0.066), (0.0395, 0.0765), (0.018, 0.0765), (0.010, 0.066)],
             post=[(0.036, 0.072), (0.034, PISTOL_SIGHT_Z - 0.005), (0.025, PISTOL_SIGHT_Z - 0.005), (0.019, 0.072)], x=0.0158, hw=0.0022,
             blade=[(0.060, -0.140, -0.108, 0.0035), (0.0685, -0.137, -0.111, 0.0022)], tip=-0.130)
    return k.finish("pistol", "muzzle", (0, -0.158, 0.058))


def build_sniper():
    """Long rifle. The grips sit where the smg's do, so the same hold animation fits. The scope is an open tube
    along Y at z = SCOPE_Z; assets/weapons/README.md in the game lists its measurements."""
    k = Kit()
    k.plate([(0.080, 0.050), (0.080, 0.092), (0.060, 0.104), (-0.175, 0.104), (-0.205, 0.092), (-0.205, 0.045), (-0.07, 0.036),
             (0.05, 0.036)], 0.020)                                         # receiver
    k.plate([(-0.022, 0.040), (0.022, 0.040), (0.038, -0.066), (-0.004, -0.070)], 0.0135, GRIP, 0.004)
    k.box(-0.082, -0.018, -0.006, -0.001, 0.005, ARMOR, 0)                  # trigger guard
    k.box(-0.082, -0.076, -0.001, 0.040, 0.005, ARMOR, 0)
    k.plate([(-0.036, 0.038), (-0.044, 0.038), (-0.050, 0.010), (-0.045, 0.010)], 0.003, GLOW, 0)
    k.plate([(-0.094, 0.042), (-0.150, 0.042), (-0.154, -0.030), (-0.100, -0.036)], 0.013, ARMOR, 0.003)  # small box magazine
    k.plate([(-0.100, -0.012), (-0.152, -0.007), (-0.1525, -0.015), (-0.1005, -0.020)], 0.0138, GLOW, 0)
    # stock: a slab with a wedge-shaped opening, raised cheek rest, tall butt
    k.plate([(0.072, 0.062), (0.072, 0.094), (0.105, 0.100), (0.255, 0.100), (0.255, 0.072)], 0.0125)
    k.plate([(0.030, 0.036), (0.072, 0.060), (0.255, 0.006), (0.255, -0.028), (0.225, -0.028)], 0.0095, ARMOR, 0)
    k.plate([(0.110, 0.100), (0.125, 0.116), (0.215, 0.116), (0.228, 0.100)], 0.0115, GRIP, 0)
    k.plate([(0.250, -0.034), (0.250, 0.104), (0.264, 0.108), (0.272, 0.098), (0.266, 0.035), (0.274, -0.030), (0.264, -0.040)],
            0.0155, GRIP)
    # fore-end: deep keel for the left hand, then a tapering open shroud over the barrel
    k.plate([(-0.200, 0.046), (-0.200, 0.090), (-0.460, 0.090), (-0.480, 0.080), (-0.470, 0.062), (-0.290, 0.044)], 0.0180)
    k.plate([(-0.180, 0.048), (-0.192, -0.020), (-0.206, -0.030), (-0.226, -0.028), (-0.262, 0.016), (-0.325, 0.050)],
            0.0125, GRIP, 0.004)
    for y in (-0.310, -0.350, -0.390, -0.430):                              # lit vents, leaning forward
        k.plate([(y, 0.060), (y - 0.012, 0.060), (y - 0.024, 0.082), (y - 0.012, 0.082)], 0.0186, GLOW, 0)
    k.loft([(-0.470, 0.074, 0.0125, 0.0125), (-0.640, 0.074, 0.0105, 0.0105), (-0.640, 0.074, 0.0145, 0.0145),
            (-0.646, 0.074, 0.0145, 0.0145), (-0.656, 0.074, 0.0145, 0.0145), (-0.662, 0.074, 0.0145, 0.0145),
            (-0.662, 0.074, 0.0100, 0.0100), (-0.800, 0.074, 0.0095, 0.0095)], 8,
           mats=[ARMOR, ARMOR, ARMOR, GLOW, ARMOR, ARMOR, ARMOR])           # barrel with one lit collar
    # muzzle brake: wide and flat, so that it stays below the view through the scope
    k.plate([(-0.785, 0.074), (-0.800, 0.088), (-0.850, 0.088), (-0.868, 0.082), (-0.868, 0.064), (-0.850, 0.056),
             (-0.800, 0.056)], 0.0210)
    for y in (-0.806, -0.830):
        k.plate([(y, 0.062), (y - 0.010, 0.062), (y - 0.016, 0.082), (y - 0.006, 0.082)], 0.0216, GRIP, 0)
    k.loft([(-0.866, 0.074, 0.0105, 0.0105), (-0.875, 0.074, 0.0105, 0.0105), (-0.875, 0.074, 0.0065, 0.0065),
            (-0.862, 0.074, 0.0055, 0.0055)], 8, mats=[ARMOR, GLOW, GRIP, GRIP])
    # scope: outside from the eyepiece forwards, then back along the inside
    z = SCOPE_Z
    out = [(0.050, 0.0245), (0.044, 0.0275), (0.006, 0.0275), (-0.016, 0.0225), (-0.130, 0.0225), (-0.165, 0.0340),
           (-0.196, 0.0340), (-0.202, 0.0340), (-0.210, 0.0340)]
    inn = [(-0.210, 0.0305), (-0.165, 0.0305), (-0.130, 0.0200), (0.050, 0.0215)]
    k.loft([(y, z, r, r) for y, r in out + inn], 12, tube=True,
           mats=[ARMOR, GRIP, ARMOR, ARMOR, ARMOR, ARMOR, GLOW, ARMOR, ARMOR, GRIP, GRIP, GRIP, ARMOR])
    # mounts and turrets stop at 0.0212 from the axis: inside the tube's wall, clear of the hole
    for y in (-0.030, -0.112):
        k.plate([(y + 0.014, 0.102), (y + 0.008, z - 0.0212), (y - 0.008, z - 0.0212), (y - 0.014, 0.102)], 0.0095, ARMOR, 0)
    k.box(-0.083, -0.059, z + 0.0212, z + 0.037, 0.0105, ARMOR, 0.003)      # turrets: top and left
    k.box(-0.081, -0.061, z - 0.010, z + 0.010, 0.0064, ARMOR, 0, x=0.0276)
    k.box(0.010, 0.026, 0.078, 0.088, 0.0130, ARMOR, 0, x=-0.0300)          # bolt handle, right side
    k.plate([(0.066, 0.068), (0.066, 0.074), (-0.150, 0.074), (-0.170, 0.084), (-0.290, 0.084), (-0.290, 0.079), (-0.172, 0.079),
             (-0.152, 0.068)], 0.0206, GLOW, 0)                             # side light line
    return k.finish("sniper", "muzzle", (0, -0.875, 0.074))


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


HAMMER_Y, HAMMER_FACE = -0.62, 0.190  # middle of the head along the haft; its half height = striking face


def build_hammer():
    """Two-handed maul. The haft runs along Y, the head lies across it along Z with the same emitter on both ends;
    -Z is the striking side (where the katana has its edge). The left hand goes to y = +0.28."""
    k = Kit()
    # haft, from the counterweight to the fork: two wrapped grips with a bare, lit stretch between them
    k.loft([(0.420, 0, 0.016, 0.016), (0.410, 0, 0.027, 0.027), (0.385, 0, 0.027, 0.027), (0.375, 0, 0.027, 0.027),
            (0.355, 0, 0.022, 0.022), (0.345, 0, 0.0150, 0.0165), (0.215, 0, 0.0150, 0.0165), (0.210, 0, 0.0185, 0.020),
            (0.196, 0, 0.0185, 0.020), (0.190, 0, 0.0125, 0.0140), (0.090, 0, 0.0125, 0.0140), (0.084, 0, 0.0185, 0.020),
            (0.070, 0, 0.0185, 0.020), (0.065, 0, 0.0150, 0.0165), (-0.075, 0, 0.0150, 0.0165), (-0.080, 0, 0.0200, 0.0220),
            (-0.100, 0, 0.0200, 0.0220), (-0.106, 0, 0.0185, 0.0205), (-0.460, 0, 0.0205, 0.0225)], 8,
           mats=[ARMOR, ARMOR, GLOW, ARMOR, ARMOR, GRIP, ARMOR, ARMOR, ARMOR, ARMOR, ARMOR, ARMOR, ARMOR, GRIP, ARMOR, ARMOR,
                 ARMOR, ARMOR])
    # power line up both sides of the haft into the fork
    k.box(-0.450, -0.125, -0.0045, 0.0045, 0.0215, GLOW, 0)
    # fork: a wedge that opens into two cheeks which hold the head left and right
    k.plate([(-0.400, 0.022), (-0.400, -0.022), (-0.470, -0.046), (-0.512, -0.046), (-0.512, 0.046), (-0.470, 0.046)], 0.046,
            ARMOR, 0.008)
    for s in (1, -1):
        k.plate([(-0.455, 0.020), (-0.455, -0.020), (-0.520, -0.042), (-0.690, -0.042), (-0.735, -0.018), (-0.735, 0.018),
                 (-0.690, 0.042), (-0.520, 0.042)], 0.013, ARMOR, 0.005, x=s * 0.092)
        k.plate([(-0.685, 0.0), (-0.640, 0.024), (-0.565, 0.024), (-0.610, 0.0), (-0.565, -0.024), (-0.640, -0.024)], 0.002,
                GLOW, 0, x=s * 0.1055)                                      # lit arrow on each cheek
    k.box(-0.505, -0.470, -0.030, 0.030, 0.095, ARMOR, 0.006)               # cross bar of the fork
    # head: lit coil in the waist, then a block that widens towards an emitter sunk into each end
    f = HAMMER_FACE
    k.drum([(0.0, 0.070, 0.082, 0.028), (0.020, 0.070, 0.082, 0.028), (0.020, 0.080, 0.092, 0.028), (0.046, 0.080, 0.092, 0.028),
            (0.062, 0.104, 0.116, 0.030), (0.118, 0.108, 0.120, 0.030), (0.118, 0.098, 0.110, 0.028), (0.132, 0.098, 0.110, 0.028),
            (0.132, 0.112, 0.124, 0.032), (f - 0.010, 0.112, 0.124, 0.032), (f, 0.102, 0.114, 0.029), (f, 0.084, 0.096, 0.024),
            (f - 0.016, 0.076, 0.088, 0.022), (f - 0.016, 0.046, 0.058, 0.016), (f - 0.002, 0.040, 0.052, 0.014)],
           [GLOW, ARMOR, ARMOR, ARMOR, ARMOR, ARMOR, GLOW, ARMOR, ARMOR, ARMOR, ARMOR, GRIP, GLOW, ARMOR], y=HAMMER_Y)
    return k.finish("hammer", "tip", (0, HAMMER_Y, -f))


# The power cells of the volt rifle stand in a rack on its left side, leaning outwards. Number 1 is the rearmost, next to the
# shooter. Middle of the first one, step to the next, lean in degrees.
CELL_AT, CELL_STEP, CELL_LEAN = Vector((0.054, -0.082, 0.086)), Vector((0, -0.053, 0)), 32.0
CELLS = 5
SIGHT_Z = 0.160  # top of the front post, and the line of sight


def build_volt_rifle():
    """Short rifle with a row of power cells too big for it and coils round the barrel. The grips sit where the smg's do, so the
    same hold animation fits. Child meshes: cell_1 .. cell_5 (one shared mesh, origin in the middle, long axis = local Z) and `bolt`
    (origin on its handle)."""
    k = Kit()
    k.plate([(0.080, 0.050), (0.080, 0.090), (0.060, 0.102), (-0.330, 0.102), (-0.350, 0.090), (-0.350, 0.048), (-0.07, 0.034),
             (0.05, 0.036)], 0.020)                                         # receiver
    k.plate([(-0.022, 0.040), (0.022, 0.040), (0.038, -0.066), (-0.004, -0.070)], 0.0135, GRIP, 0.004)
    k.box(-0.082, -0.018, -0.006, -0.001, 0.005, ARMOR, 0)                  # trigger guard
    k.box(-0.082, -0.076, -0.001, 0.040, 0.005, ARMOR, 0)
    k.plate([(-0.036, 0.038), (-0.044, 0.038), (-0.050, 0.010), (-0.045, 0.010)], 0.003, GLOW, 0)
    # stock: thick and short, with a lit slot
    k.plate([(0.072, 0.046), (0.072, 0.092), (0.110, 0.100), (0.215, 0.100), (0.215, -0.020), (0.180, -0.020), (0.110, 0.034)],
            0.0135)
    k.plate([(0.120, 0.056), (0.110, 0.070), (0.190, 0.070), (0.190, 0.056)], 0.0142, GLOW, 0)
    k.plate([(0.212, -0.028), (0.212, 0.104), (0.226, 0.108), (0.234, 0.098), (0.230, 0.035), (0.236, -0.024), (0.226, -0.034)],
            0.0165, GRIP)
    # foregrip where the smg and the sniper rifle have theirs
    k.plate([(-0.180, 0.044), (-0.192, -0.020), (-0.206, -0.030), (-0.226, -0.028), (-0.250, 0.010), (-0.300, 0.044)],
            0.0125, GRIP, 0.004)
    # rack: a trough under the feet of the cells and a wall at each end
    lean = math.radians(CELL_LEAN)
    out, up = Vector((math.sin(lean), 0, math.cos(lean))), Vector((-math.cos(lean), 0, math.sin(lean)))
    y0, y1 = CELL_AT.y + 0.032, CELL_AT.y + CELL_STEP.y * (CELLS - 1) - 0.032

    def slab(ya, yb, a0, a1, b0, b1, mat, bevel=0.0):
        """Box between two places along the barrel; a runs along the leaning cells, b across them, both from the cell's middle."""
        p = bmesh.new()
        ends = []
        for y in (ya, yb):
            ends.append([p.verts.new(Vector((CELL_AT.x, y, CELL_AT.z)) + out * a + up * b)
                         for a, b in ((a0, b0), (a1, b0), (a1, b1), (a0, b1))])
        p.faces.new(ends[0])
        p.faces.new(ends[1])
        for i in range(4):
            p.faces.new((ends[0][i], ends[0][(i + 1) % 4], ends[1][(i + 1) % 4], ends[1][i]))
        bmesh.ops.recalc_face_normals(p, faces=p.faces)
        if bevel:
            bmesh.ops.bevel(p, geom=list(p.edges), offset=bevel, segments=1, affect="EDGES")
        k.merge(p, mat)

    slab(y0, y1, -0.066, -0.052, -0.027, 0.030, ARMOR, 0.003)               # floor
    slab(y0, y1, -0.054, -0.036, -0.030, -0.024, ARMOR)                     # low lip on the outside
    for y in (y0, y1 + 0.007):
        slab(y, y - 0.007, -0.062, 0.012, -0.026, 0.030, ARMOR, 0.002)      # end walls
    for i in range(CELLS):                                                  # a lit contact behind every cell
        y = CELL_AT.y + CELL_STEP.y * i
        k.box(y - 0.010, y + 0.010, 0.080, 0.092, 0.0206, GLOW, 0)
    # barrel: bare, with three fat coils, and a fork of two prongs at the end
    b = 0.074
    k.loft([(-0.345, b, 0.0165, 0.0165), (-0.385, b, 0.0165, 0.0165), (-0.392, b, 0.0110, 0.0110), (-0.640, b, 0.0100, 0.0100)], 8,
           mats=[ARMOR, ARMOR, ARMOR])
    for y in (-0.420, -0.490, -0.560):
        k.loft([(y, b, 0.0110, 0.0110), (y, b, 0.0205, 0.0205), (y - 0.010, b, 0.0225, 0.0225), (y - 0.028, b, 0.0225, 0.0225),
                (y - 0.038, b, 0.0205, 0.0205), (y - 0.038, b, 0.0110, 0.0110)], 8, mats=[ARMOR, ARMOR, GLOW, ARMOR, ARMOR])
    k.box(-0.662, -0.630, b - 0.018, b + 0.014, 0.0225, ARMOR, 0.004)
    for s in (1, -1):
        k.plate([(-0.655, b - 0.015), (-0.655, b + 0.012), (-0.700, b + 0.010), (-0.735, b + 0.003), (-0.735, b - 0.004),
                 (-0.700, b - 0.013)], 0.0045, ARMOR, 0.0015, x=s * 0.0165)
        k.box(-0.728, -0.660, b - 0.004, b + 0.002, 0.0012, GLOW, 0, x=s * 0.0116)
    # sights: a low rail, a wide open notch at the back, a blade in front of the coils. They must give a clear picture as they are (see `Kit.sights`):
    # the two posts at the back stay below the line of sight, the blade is one piece from inside the
    # barrel to its lit tip. The notch is one piece with the receiver: a base that starts inside it and swallows the end of the rail and
    # the feet of the posts.
    k.box(-0.310, 0.020, 0.100, 0.108, 0.008, ARMOR, 0.002)
    k.plate([(0.050, 0.092), (0.038, 0.128), (-0.006, 0.128), (-0.018, 0.092)], 0.0190, ARMOR, 0.002)
    for s in (1, -1):
        k.plate([(0.034, 0.112), (0.028, SIGHT_Z - 0.006), (0.012, SIGHT_Z - 0.006), (-0.002, 0.112)], 0.0030, ARMOR, 0.001,
                x=s * 0.0140)
    k.blade([(0.078, -0.418, -0.376, 0.0050), (0.108, -0.414, -0.384, 0.0019), (SIGHT_Z - 0.005, -0.405, -0.395, 0.0014),
             (SIGHT_Z, -0.404, -0.396, 0.0014)], [ARMOR, ARMOR, GLOW])
    k.plate([(0.066, 0.064), (0.066, 0.071), (-0.335, 0.071), (-0.335, 0.064)], 0.0206, GLOW, 0)            # side light line
    ob = k.finish("volt_rifle", "muzzle", (0, -0.735, b))

    c = Kit()                                                               # one power cell
    h, r = 0.0580, 0.0245
    c.lathe([(-h, r * 0.62), (-h + 0.005, r * 0.92), (-h + 0.017, r * 0.92), (-h + 0.017, r), (h - 0.022, r), (h - 0.022, r * 1.04),
             (h - 0.004, r * 1.04), (h, r * 0.80)], [GRIP, ARMOR, ARMOR, GLOW, ARMOR, ARMOR, ARMOR])
    c.box(-r * 0.46, r * 0.46, h - 0.001, h + 0.0015, r * 0.46, GLOW, 0)    # lit contact on top
    c.lathe([(-0.005, r * 1.06), (0.004, r * 1.06)], [ARMOR])               # collar round the band
    cell, tris = c.mesh("cell")
    for i in range(CELLS):
        o = bpy.data.objects.new("cell_%d" % (i + 1), cell)
        o.location, o.rotation_euler, o.parent = CELL_AT + CELL_STEP * i, (0, lean, 0), ob
        bpy.context.scene.collection.objects.link(o)
    d = Kit()                                                               # bolt: a rod with a plain knob, on the right. Nothing on it
    d.box(-0.006, 0.006, -0.006, 0.006, 0.0140, ARMOR, 0, x=0.0060)         # glows, or it would pass for a loose cell.
    d.lathe([(-0.0095, 0.0055), (-0.005, 0.0100), (0.005, 0.0100), (0.0095, 0.0055)], [GRIP, GRIP, GRIP])
    bolt, more = d.mesh("bolt")
    o = bpy.data.objects.new("bolt", bolt)
    o.location, o.parent = (-0.036, 0.010, 0.082), ob
    bpy.context.scene.collection.objects.link(o)
    print("       + %d cells of %d triangles, bolt %d" % (CELLS, tris, more))
    return ob


SHOTGUN_SIGHT_Z = 0.158
SHELLS = 6
SHELL_AT, SHELL_STEP = Vector((0.0395, 0.058, 0.070)), Vector((0, -0.0275, 0))   # shell_1, nearest to the shooter, and on to the next
PUMP_AT = Vector((0, -0.232, 0.027))


def build_shotgun():
    """Pump shotgun: two fat tubes one above the other, a deep pump between them and the hand, a heavy club of a stock and six lit
    shells on the left of the receiver. The grips sit where the smg's do, so the same hold animation fits. Child meshes: shell_1 .. shell_6
    (one shared mesh, origin in the middle, long axis = local Z) and `pump` (origin in its middle; the game slides it back along the tube)."""
    k = Kit()
    b, t = 0.084, 0.042                                                     # height of the barrel and of the tube below it
    k.plate([(0.084, 0.044), (0.084, 0.088), (0.062, 0.110), (-0.094, 0.110), (-0.116, 0.100), (-0.116, 0.030), (0.040, 0.030)],
            0.0235, ARMOR, 0.004)                                           # receiver
    k.plate([(-0.022, 0.036), (0.022, 0.036), (0.040, -0.066), (-0.004, -0.070)], 0.0145, GRIP, 0.004)
    k.box(-0.082, -0.018, -0.006, -0.001, 0.0055, ARMOR, 0)                 # trigger guard
    k.box(-0.082, -0.076, -0.001, 0.034, 0.0055, ARMOR, 0)
    k.plate([(-0.036, 0.034), (-0.044, 0.034), (-0.050, 0.008), (-0.045, 0.008)], 0.003, GLOW, 0)
    # stock: one solid piece that drops and widens to a thick pad, dark grips let into its sides
    k.plate([(0.040, 0.030), (0.074, 0.092), (0.112, 0.094), (0.222, 0.074), (0.222, -0.052), (0.190, -0.052), (0.104, 0.020)], 0.0160, ARMOR, 0.005)
    k.plate([(0.112, 0.036), (0.112, 0.072), (0.200, 0.058), (0.200, -0.022), (0.186, -0.022)], 0.0168, GRIP, 0)
    k.plate([(0.206, -0.060), (0.206, 0.078), (0.222, 0.086), (0.240, 0.076), (0.234, 0.012), (0.244, -0.054), (0.230, -0.068)],
            0.0190, GRIP, 0.004)
    # the two tubes: the barrel ends in a wide crown, the lower one in a lit cap, and a yoke holds them together
    k.loft([(-0.110, b, 0.0225, 0.0225), (-0.500, b, 0.0210, 0.0210), (-0.500, b, 0.0260, 0.0260), (-0.512, b, 0.0280, 0.0280),
            (-0.522, b, 0.0280, 0.0280), (-0.530, b, 0.0280, 0.0280), (-0.556, b, 0.0280, 0.0280), (-0.564, b, 0.0255, 0.0255),
            (-0.564, b, 0.0175, 0.0175), (-0.535, b, 0.0160, 0.0160)], 10,
           mats=[ARMOR, ARMOR, ARMOR, ARMOR, GLOW, ARMOR, ARMOR, ARMOR, GRIP])
    k.loft([(-0.110, t, 0.0160, 0.0160), (-0.440, t, 0.0160, 0.0160), (-0.440, t, 0.0185, 0.0185), (-0.452, t, 0.0185, 0.0185),
            (-0.460, t, 0.0185, 0.0185), (-0.478, t, 0.0185, 0.0185), (-0.484, t, 0.0140, 0.0140)], 10,
           mats=[ARMOR, ARMOR, ARMOR, GLOW, ARMOR, ARMOR])
    k.plate([(-0.408, 0.022), (-0.400, 0.110), (-0.424, 0.110), (-0.436, 0.022)], 0.0250, ARMOR, 0.003)
    # shell rack: a plate on the left with a lip below and a wall at each end
    y0, y1 = SHELL_AT.y + 0.0155, SHELL_AT.y + SHELL_STEP.y * (SHELLS - 1) - 0.0155
    k.box(y1, y0, 0.036, 0.0435, 0.0170, ARMOR, 0.002, x=0.0380)            # the shells stand on it
    k.box(y1, y0, 0.036, 0.0540, 0.0012, ARMOR, 0, x=0.0540)
    for y in (y0, y1 + 0.004):
        k.box(y - 0.004, y, 0.037, 0.088, 0.0165, ARMOR, 0.001, x=0.0380)
    # port on the right, where the spent ones would come out
    k.plate([(0.020, 0.066), (0.020, 0.094), (-0.062, 0.094), (-0.074, 0.066)], 0.002, GRIP, 0, x=-0.0228)
    k.plate([(0.074, 0.052), (0.074, 0.058), (-0.098, 0.058), (-0.098, 0.052)], 0.0015, GLOW, 0, x=-0.0232)
    # sights, see `Kit.sights`
    k.sights(SHOTGUN_SIGHT_Z, base=[(0.050, 0.104), (0.040, 0.124), (-0.008, 0.124), (-0.022, 0.104)],
             post=[(0.036, 0.118), (0.030, SHOTGUN_SIGHT_Z - 0.0055), (0.012, SHOTGUN_SIGHT_Z - 0.0055), (-0.002, 0.118)], x=0.0158, hw=0.0030,
             blade=[(0.094, -0.436, -0.390, 0.0050), (0.108, -0.432, -0.398, 0.0021)], tip=-0.414)
    ob = k.finish("shotgun", "muzzle", (0, -0.564, b))

    c = Kit()                                                               # one shell: a metal foot, a lit body, a dark crimp
    h, r = 0.0265, 0.0118
    c.lathe([(-h, r * 1.10), (-h + 0.004, r * 1.10), (-h + 0.004, r), (-h + 0.014, r), (h - 0.006, r), (h - 0.0015, r * 0.86), (h, r * 0.55)],
            [ARMOR, ARMOR, ARMOR, GLOW, GRIP, GRIP])
    shell, tris = c.mesh("shell")
    for i in range(SHELLS):
        o = bpy.data.objects.new("shell_%d" % (i + 1), shell)
        o.location, o.parent = SHELL_AT + SHELL_STEP * i, ob
        bpy.context.scene.collection.objects.link(o)

    d = Kit()                                                               # pump: a ribbed block round the tube with a keel for the palm
    d.plate([(0.080, -0.012), (0.080, 0.036), (-0.078, 0.036), (-0.092, 0.024), (-0.092, -0.004), (-0.070, -0.016)], 0.0255, ARMOR, 0.005)
    d.plate([(0.064, -0.010), (0.040, -0.052), (0.004, -0.058), (-0.044, -0.026), (-0.068, -0.010)], 0.0150, GRIP, 0.005)
    for y in (0.058, 0.030, 0.002, -0.026, -0.054):
        d.plate([(y, -0.006), (y - 0.012, -0.006), (y - 0.018, 0.028), (y - 0.006, 0.028)], 0.0263, GRIP, 0)
    pump, more = d.mesh("pump")
    o = bpy.data.objects.new("pump", pump)
    o.location, o.parent = PUMP_AT, ob
    bpy.context.scene.collection.objects.link(o)
    print("       + %d shells of %d triangles, pump %d" % (SHELLS, tris, more))
    return ob


def build_heavy_pistol():
    """Hand cannon: a slab-sided slide that ends in a wider muzzle block, over a deep keel with three lit cells. The grip
    sits where the pistol's does, so the same hold and reload animations fit."""
    k = Kit()
    k.plate([(0.050, 0.040), (0.040, 0.086), (-0.118, 0.080), (-0.134, 0.072), (-0.152, 0.072), (-0.152, 0.040)], 0.0180)  # slide
    k.plate([(-0.146, 0.034), (-0.146, 0.080), (-0.205, 0.0765), (-0.218, 0.069), (-0.218, 0.044), (-0.204, 0.030)], 0.0215)  # muzzle block
    for y in (-0.160, -0.181):                                              # its ports, leaning forward
        k.plate([(y, 0.046), (y - 0.010, 0.046), (y - 0.018, 0.074), (y - 0.008, 0.074)], 0.0221, GRIP, 0)
    k.plate([(0.040, 0.022), (0.052, 0.044), (-0.090, 0.044), (-0.080, 0.018), (-0.050, 0.016)], 0.0150)  # frame
    k.plate([(0.036, 0.026), (0.070, 0.045), (0.067, 0.058), (0.040, 0.066)], 0.0115)                      # spur over the hand
    k.plate([(-0.074, 0.012), (-0.074, 0.044), (-0.205, 0.044), (-0.205, 0.020), (-0.182, -0.002), (-0.092, -0.002)], 0.0156)  # keel
    for y in (-0.098, -0.124, -0.150):                                      # lit cells in the keel
        k.plate([(y, 0.006), (y - 0.013, 0.006), (y - 0.021, 0.032), (y - 0.008, 0.032)], 0.0162, GLOW, 0)
    k.plate([(-0.024, 0.030), (0.026, 0.030), (0.046, -0.066), (-0.002, -0.074)], 0.0143, GRIP, 0.004)
    k.box(-0.007, 0.052, -0.088, -0.071, 0.0172, ARMOR, 0.003)              # magazine foot
    k.box(-0.080, -0.018, -0.013, -0.007, 0.0055, ARMOR, 0.001)             # trigger guard
    k.plate([(-0.074, -0.013), (-0.082, -0.009), (-0.088, 0.018), (-0.080, 0.018)], 0.0055, ARMOR, 0.001)
    k.plate([(-0.034, 0.026), (-0.042, 0.026), (-0.047, 0.003), (-0.042, 0.003)], 0.003, GLOW, 0)
    for y in (0.034, 0.022, 0.010):                                         # grooves at the back of the slide
        k.plate([(y, 0.050), (y - 0.005, 0.050), (y - 0.009, 0.080), (y - 0.004, 0.080)], 0.0186, GRIP, 0)
    k.plate([(-0.012, 0.057), (-0.016, 0.063), (-0.134, 0.063), (-0.138, 0.057)], 0.0186, GLOW, 0)         # side light line
    k.loft([(-0.214, 0.059, 0.0135, 0.0135), (-0.228, 0.059, 0.0135, 0.0135), (-0.228, 0.059, 0.0088, 0.0088),
            (-0.216, 0.059, 0.0075, 0.0075)], 8, mats=[ARMOR, GLOW, GRIP, GRIP])
    k.sights(HEAVY_SIGHT_Z, base=[(0.0465, 0.078), (0.0415, 0.0895), (0.018, 0.0895), (0.008, 0.078)],
             post=[(0.038, 0.085), (0.035, HEAVY_SIGHT_Z - 0.005), (0.024, HEAVY_SIGHT_Z - 0.005), (0.018, 0.085)], x=0.0166, hw=0.0028,
             blade=[(0.068, -0.200, -0.146, 0.0045), (0.079, -0.196, -0.150, 0.0026)], tip=-0.170)
    return k.finish("heavy_pistol", "muzzle", (0, -0.228, 0.059))


BUILDERS = {"katana": build_katana, "pistol": build_pistol, "smg": build_smg, "sniper": build_sniper,
            "hammer": build_hammer, "heavy_pistol": build_heavy_pistol,
            "volt_rifle": build_volt_rifle,
            "shotgun": build_shotgun}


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
