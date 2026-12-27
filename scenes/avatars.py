"""Builds two rigged sci-fi FPS avatars (male + female) with neon-line armour, at a GameCube-era budget.

    blender -b --python scenes/avatars.py

Writes scenes/avatars.blend and exports/Avatar_*.glb/.fbx (rest pose). Run avatar_anims.py next: it
adds the animations and exports into the game.

Everything is generated: meshes are lofted tubes with analytic skin weights, so there is no
dependence on automatic weighting. How the triangle count stays under 3,000 per character:
  - each limb is one closed tube whose profile steps out where an armour plate sits, instead of a
    plate shell over a hidden body underneath;
  - rings only at joints, plate edges and where the outline curves;
  - neon lines are thin ribbons laid on the facets, so they add no columns to the tube;
  - dark creases are baked into vertex colour (COLOR_0, white = unoccluded).
"""
import bpy, bmesh, math
from pathlib import Path
from mathutils import Vector, geometry
from mathutils.bvhtree import BVHTree

# __file__ is set by tools/call.py when this runs through the MCP server.
OUT = str(Path(__file__).resolve().parent / "avatars.blend")
EXPORTS = Path(__file__).resolve().parent.parent / "exports"
SUIT, ARMOR, VISOR, GLOW = 0, 1, 2, 3


# ----------------------------------------------------------------- helpers
def sstep(a, b, x):
    t = max(0.0, min(1.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def chain(x, zones, d):
    """Weights along a bone chain. zones = [(bone, start_x), ...] ascending."""
    w = {}
    for i, (name, st) in enumerate(zones):
        lo = 1.0 if i == 0 else sstep(st - d, st + d, x)
        hi = 1.0 if i == len(zones) - 1 else 1.0 - sstep(zones[i + 1][1] - d, zones[i + 1][1] + d, x)
        if lo * hi > 1e-4:
            w[name] = lo * hi
    return w


def se(th, n):
    c, s = math.cos(th), math.sin(th)
    e = 2.0 / n
    return math.copysign(abs(c) ** e, c), math.copysign(abs(s) ** e, s)


def swap(name):
    return name[:-2] + "_r" if name.endswith("_l") else name[:-2] + "_l" if name.endswith("_r") else name


def cell(i, v0=0.0, v1=1.0, u0=0.0, u1=1.0):
    cu, cv, cs = (i % 4) * 0.25 + 0.01, (i // 4) * 0.25 + 0.01, 0.23
    return (cu + cs * u0, cv + cs * v0, cu + cs * u1, cv + cs * v1)


class Tube:
    """A loft through rings of (centre, radius_u, radius_v, superellipse_n)."""

    def __init__(self, rings, u, v, smooth=True):
        self.R = [(Vector(c), ru, rv, n) for c, ru, rv, n in rings]
        self.u, self.v, self.smooth, self.N = Vector(u), Vector(v), smooth, len(rings)

    def params(self, s):
        s = max(0.0, min(self.N - 1.0, s))
        k = min(int(s), self.N - 2)
        t = s - k
        R = self.R
        if not self.smooth:
            a, b = R[k], R[k + 1]
            return a[0].lerp(b[0], t), a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t, a[3] + (b[3] - a[3]) * t
        p0, p1, p2, p3 = R[max(k - 1, 0)], R[k], R[k + 1], R[min(k + 2, self.N - 1)]

        def cr(a, b, c, d):
            return 0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3)

        c = Vector([cr(p0[0][i], p1[0][i], p2[0][i], p3[0][i]) for i in range(3)])
        return (c, max(cr(p0[1], p1[1], p2[1], p3[1]), 1e-4), max(cr(p0[2], p1[2], p2[2], p3[2]), 1e-4),
                max(cr(p0[3], p1[3], p2[3], p3[3]), 1.5))

    def point(self, th, s, off=0.0, dn=0.0, fat=1.0):
        """Surface point at angle th (degrees), offset outwards; dn squares the section off."""
        c, ru, rv, n = self.params(s)
        n += dn
        co, si = math.cos(math.radians(th)), math.sin(math.radians(th))
        r = (abs(co / (ru + off)) ** n + abs(si / (rv + off)) ** n) ** (-1.0 / n) * fat
        return c + self.u * (r * co) + self.v * (r * si)

    def ds(self, s, dist):
        """How far s moves for a distance (m) along the tube."""
        a, b = max(0.0, s - 0.05), min(self.N - 1.0, s + 0.05)
        return dist * (b - a) / max((self.params(b)[0] - self.params(a)[0]).length, 1e-5)


class MB:
    """Mesh builder that records per-vertex bone weights by name."""

    def __init__(self):
        self.bm = bmesh.new()
        self.w = []
        self.uv = self.bm.loops.layers.uv.new("UVMap")
        self.decal = self.bm.faces.layers.int.new("decal")   # neon ribbons: ignored by the occlusion bake

    def vert(self, co, w, mirror):
        if mirror:
            co = Vector((-co.x, co.y, co.z))
            w = {swap(k): v for k, v in w.items()}
        t = sum(w.values())
        self.w.append({k: v / t for k, v in w.items()})
        return self.bm.verts.new(co)

    def face(self, vs, mat, out, uvs, decal=0):
        n = geometry.normal([v.co for v in vs])
        if n.dot(out) < 0:
            vs, uvs = vs[::-1], uvs[::-1]
        try:
            f = self.bm.faces.new(vs)
        except ValueError:
            return
        f.material_index = mat
        f.smooth = True
        f[self.decal] = decal
        for l, uv in zip(f.loops, uvs):
            l[self.uv].uv = uv


LIP = 0.002    # length (m) of the step at a plate's edge


def plate(s0, s1, off, dn=0.3, mid=(), glow=None, mat=ARMOR):
    """Armour between s0 and s1. mid = extra rings (s, or (s, bulge)), glow = (from, to) lit band, as fractions."""
    return s0, s1, off, dn, tuple(mid), glow, mat


def columns(n):
    """n column angles with a facet (not an edge) facing 0 degrees, so neon lines lie flat."""
    return [-180 + 360.0 / n * (i + 0.5) for i in range(n)]


class Loft:
    """One closed tube: body suit at the given knots, stepping outwards where plates sit."""

    def __init__(self, mb, tube, wf, cols, knots, plates=(), mat=SUIT, caps=(False, False), mirror=False, uvrect=None):
        self.mb, self.tube, self.wf, self.mirror = mb, tube, wf, mirror
        self.A = A = sorted(cols) if hasattr(cols, "__len__") else columns(cols)
        nA, smax = len(A), tube.N - 1.0
        # Widen so the facets' average radius, not their corners, matches the round shape.
        fat = 2.0 / (1.0 + math.cos(math.pi / nA))
        steps = [(k, 0.0, 0.0, mat) for k in knots if not any(p[0] < k < p[1] for p in plates)]
        for s0, s1, off, dn, mid, glow, m in plates:
            l0, l1 = tube.ds(s0, LIP), tube.ds(s1, LIP)
            inner = [(q if isinstance(q, tuple) else (q, 0.0)) + (m,) for q in mid]
            if glow:
                g0, g1 = (s0 + (s1 - s0) * g for g in glow)
                inner += [(g0, 0.0, GLOW), (g1, 0.0, m)]
            steps += [(s0, 0.0, 0.0, m), (s0 + l0, off, dn, m)] + [(q, off + o, dn, im) for q, o, im in inner]
            steps += [(s1 - l1, off, dn, m), (s1, 0.0, 0.0, mat)]
        steps.sort(key=lambda r: r[0])                  # (s, offset, squareness, material up to the next ring)
        # Plates that touch share one ring at the bottom of the groove.
        steps = [r for r, nx in zip(steps, steps[1:] + [None]) if not nx or r[:3] != nx[:3]]
        self.S = [r[0] for r in steps]
        self.P = [[tube.point(a, sv, off, dn, fat) for a in A] for sv, off, dn, _m in steps]
        u0, v0, u1, v1 = uvrect or (0, 0, 1, 1)
        uv = lambda a, sv: (u0 + (u1 - u0) * (a + 180) / 360.0, v0 + (v1 - v0) * sv / smax)
        V = [[mb.vert(p, wf(p, sv), mirror) for p in row] for sv, row in zip(self.S, self.P)]
        for j in range(len(V) - 1):
            axis = (tube.params(self.S[j])[0] + tube.params(self.S[j + 1])[0]) / 2
            for i in range(nA):
                i2 = (i + 1) % nA
                a0, a1 = A[i], A[i2] if i2 else A[0] + 360
                q = [self.P[j][i], self.P[j][i2], self.P[j + 1][i2], self.P[j + 1][i]]
                mb.face([V[j][i], V[j][i2], V[j + 1][i2], V[j + 1][i]], self.face_mat(steps[j], a0, a1),
                        self.fx(sum(q, Vector()) / 4 - axis),
                        [uv(a0, self.S[j]), uv(a1, self.S[j]), uv(a1, self.S[j + 1]), uv(a0, self.S[j + 1])])
        for end, on in ((0, caps[0]), (-1, caps[1])):
            if on:
                sv = self.S[end]
                out = tube.params(sv)[0] - tube.params(sv + (0.5 if end == 0 else -0.5))[0]
                mb.face(list(V[end]), mat, self.fx(out), [uv(a, sv) for a in A])

    def face_mat(self, step, a0, a1):
        return step[3]

    def fx(self, v):
        return Vector((-v.x, v.y, v.z)) if self.mirror else v

    def at(self, a, s):
        """Point and normal on the facets themselves at angle a, parameter s."""
        A, S, n = self.A, self.S, len(self.A)
        a = (a - A[0]) % 360 + A[0]
        i = max(k for k in range(n) if A[k] <= a + 1e-6)
        i2, a1 = (i + 1) % n, A[i + 1] if i + 1 < n else A[0] + 360
        j = max(0, min(len(S) - 2, max([k for k in range(len(S)) if S[k] <= s + 1e-6] or [0])))
        t, r = (a - A[i]) / (a1 - A[i]), (s - S[j]) / max(S[j + 1] - S[j], 1e-9)
        p00, p01, p10, p11 = self.P[j][i], self.P[j][i2], self.P[j + 1][i], self.P[j + 1][i2]
        p = p00.lerp(p01, t).lerp(p10.lerp(p11, t), r)
        nrm = (p01 - p00 + p11 - p10).cross(p10 - p00 + p11 - p01).normalized()
        if nrm.dot(p - self.tube.params(s)[0]) < 0:
            nrm = -nrm
        return p, nrm

    def trace(self, path, width=0.011, off=0.003, sym=False):
        """A thin glowing ribbon along (angle, s) waypoints, cut wherever it crosses a facet edge."""
        for sign in ((1, -1) if sym else (1,)):
            pts = []
            for (a0, s0), (a1, s1) in zip(path, path[1:]):
                cuts = {0.0, 1.0}
                a0, a1 = a0 * sign, a1 * sign
                for a in self.A:
                    for w in (a - 360, a, a + 360):
                        if min(a0, a1) < w < max(a0, a1):
                            cuts.add((w - a0) / (a1 - a0))
                for sv in self.S:
                    if min(s0, s1) < sv < max(s0, s1):
                        cuts.add((sv - s0) / (s1 - s0))
                for t in sorted(cuts):
                    pt = (a0 + (a1 - a0) * t, s0 + (s1 - s0) * t)
                    P = self.at(*pt)
                    if not pts or (P[0] - pts[-1][1][0]).length > 0.006:
                        pts.append((pt, P))
            rows = []
            for i, ((a, sv), (p, nrm)) in enumerate(pts):
                tan = (pts[min(i + 1, len(pts) - 1)][1][0] - pts[max(i - 1, 0)][1][0]).normalized()
                side, w = tan.cross(nrm).normalized() * (width / 2), self.wf(p, sv)
                p = p + nrm * off
                rows.append((self.mb.vert(p - side, w, self.mirror), self.mb.vert(p + side, w, self.mirror), self.fx(nrm)))
            for a, b in zip(rows, rows[1:]):
                self.mb.face([a[0], a[1], b[1], b[0]], GLOW, a[2], [cell(15)[:2]] * 4, decal=1)


def material(name, rgb, rough=0.6, metal=0.0, emit=0.0):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.diffuse_color = (*rgb, 1.0)
    if hasattr(m, "use_nodes") and not m.node_tree:
        m.use_nodes = True
    nt = m.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None) or nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*rgb, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emit
    return m


# -------------------------------------------------------------- proportions
TORSO_M = [  # z, half-width, half-depth, centre offset (back +), squareness
    (0.845, 0.045, 0.045, 0.0, 2.0), (0.875, 0.125, 0.095, 0.005, 2.3), (0.94, 0.165, 0.115, 0.01, 2.4),
    (1.02, 0.155, 0.105, 0.01, 2.4), (1.10, 0.140, 0.098, 0.005, 2.3), (1.20, 0.160, 0.108, 0.0, 2.4),
    (1.32, 0.190, 0.125, 0.0, 2.6), (1.42, 0.195, 0.118, 0.005, 2.6), (1.485, 0.165, 0.095, 0.01, 2.4),
    (1.525, 0.075, 0.07, 0.01, 2.0), (1.57, 0.056, 0.058, 0.005, 2.0), (1.61, 0.054, 0.056, 0.0, 2.0)]
TORSO_F = [
    (0.845, 0.045, 0.045, 0.0, 2.0), (0.875, 0.125, 0.095, 0.005, 2.3), (0.94, 0.168, 0.118, 0.012, 2.3),
    (1.02, 0.150, 0.105, 0.01, 2.3), (1.11, 0.112, 0.085, 0.005, 2.2), (1.20, 0.128, 0.092, 0.0, 2.3),
    (1.31, 0.150, 0.118, -0.012, 2.4), (1.41, 0.158, 0.102, 0.004, 2.5), (1.485, 0.138, 0.085, 0.01, 2.4),
    (1.525, 0.062, 0.06, 0.01, 2.0), (1.57, 0.048, 0.05, 0.005, 2.0), (1.61, 0.047, 0.049, 0.0, 2.0)]
HELM_M = [  # dz above helmet base, half-width, half-depth, centre offset, squareness
    (-0.03, 0.066, 0.07, 0.012, 2.2), (0.0, 0.078, 0.086, 0.012, 2.3), (0.035, 0.094, 0.108, 0.008, 2.5),
    (0.085, 0.103, 0.120, 0.006, 2.6), (0.145, 0.106, 0.124, 0.006, 2.6), (0.205, 0.102, 0.120, 0.008, 2.5),
    (0.25, 0.088, 0.104, 0.010, 2.3), (0.28, 0.062, 0.074, 0.012, 2.1), (0.297, 0.028, 0.034, 0.012, 2.0)]
HELM_F = [
    (-0.03, 0.058, 0.062, 0.012, 2.1), (0.0, 0.068, 0.078, 0.012, 2.1), (0.035, 0.080, 0.098, 0.008, 2.2),
    (0.085, 0.092, 0.112, 0.006, 2.3), (0.145, 0.098, 0.117, 0.006, 2.3), (0.205, 0.095, 0.113, 0.008, 2.2),
    (0.25, 0.082, 0.098, 0.010, 2.1), (0.28, 0.058, 0.070, 0.012, 2.0), (0.297, 0.026, 0.032, 0.012, 2.0)]


def params(sex):
    f = sex == "F"
    k = 0.93 if f else 1.0
    P = dict(sex=sex, f=f, k=k, lt=0.9 if f else 1.0, at=0.82 if f else 1.0, hs=0.88 if f else 1.0,
             ankle=0.085 * k, knee=0.5 * k, hip=0.93 * k, pelvis=0.97 * k, sp1=1.04 * k, sp2=1.15 * k,
             sp3=1.28 * k, sh=1.47 * k, neck=1.52 * k, head=1.6 * k, hb=1.555 * k, eye=1.70 * k,
             sh_x=0.165 if f else 0.195, hip_x=0.092 if f else 0.095,
             knee_x=0.075 if f else 0.09, ank_x=0.07 if f else 0.085)
    P["elbow"] = P["sh_x"] + 0.29 * k
    P["wrist"] = P["elbow"] + 0.265 * k
    P["ball_y"] = -0.105 * k
    return P


def finger_defs(P):
    hs, z, wx = P["hs"], P["sh"], P["wrist"]
    out = []
    for name, y, dx, L, r in (("index", -0.030, 0.0, 0.072, 0.0095), ("middle", -0.0105, 0.003, 0.082, 0.0098),
                              ("ring", 0.009, -0.002, 0.075, 0.009), ("pinky", 0.028, -0.010, 0.058, 0.008)):
        out.append((name, Vector((wx + (0.09 + dx) * hs, y * hs, z)), Vector((1, 0, 0)),
                    [L * hs * 0.45, L * hs * 0.30, L * hs * 0.25], r * hs))
    out.append(("thumb", Vector((wx + 0.02 * hs, -0.03 * hs, z - 0.006)), Vector((0.6, -0.75, -0.15)).normalized(),
                [0.085 * hs * 0.40, 0.085 * hs * 0.33, 0.085 * hs * 0.27], 0.0115 * hs))
    return out


# ----------------------------------------------------------------- skeleton
def skeleton(P):
    B = []
    k, sy = P["k"], 0.015

    def b(name, parent, head, tail, connect=False, deform=True, roll=(0, -1, 0)):
        B.append((name, parent, Vector(head), Vector(tail), connect, deform, Vector(roll)))

    up = (0, 0, 1)
    b("root", None, (0, 0, 0), (0, 0.15, 0), deform=False, roll=up)
    b("pelvis", "root", (0, sy, P["pelvis"]), (0, sy, P["sp1"]))
    b("spine_01", "pelvis", (0, sy, P["sp1"]), (0, sy, P["sp2"]), True)
    b("spine_02", "spine_01", (0, sy, P["sp2"]), (0, sy, P["sp3"]), True)
    b("spine_03", "spine_02", (0, sy, P["sp3"]), (0, sy, P["neck"]), True)
    b("neck_01", "spine_03", (0, sy, P["neck"]), (0, 0.01, P["head"]), True)
    b("head", "neck_01", (0, 0.01, P["head"]), (0, 0.01, P["head"] + 0.2 * k), True)
    b("camera_socket", "head", (0, -0.09 * k, P["eye"]), (0, -0.19 * k, P["eye"]), deform=False, roll=up)
    for sx, s in ((1, "_l"), (-1, "_r")):
        z = P["sh"]
        b("clavicle" + s, "spine_03", (sx * 0.025, sy, z - 0.02), (sx * P["sh_x"], 0, z), roll=up)
        b("upperarm" + s, "clavicle" + s, (sx * P["sh_x"], 0, z), (sx * P["elbow"], 0.012, z), True, roll=up)
        b("lowerarm" + s, "upperarm" + s, (sx * P["elbow"], 0.012, z), (sx * P["wrist"], 0, z), True, roll=up)
        b("hand" + s, "lowerarm" + s, (sx * P["wrist"], 0, z), (sx * (P["wrist"] + 0.09 * P["hs"]), 0, z), True, roll=up)
        grip = (sx * (P["wrist"] + 0.06 * P["hs"]), 0, z - 0.03)
        b("weapon" + s, "hand" + s, grip, (grip[0], -0.1, grip[2]), deform=False, roll=up)
        for name, base, d, Ls, r in finger_defs(P):
            p, parent = base.copy(), "hand" + s
            for i, L in enumerate(Ls):
                q = p + d * L
                m = lambda v: (sx * v.x, v.y, v.z)
                b("%s_%02d%s" % (name, i + 1, s), parent, m(p), m(q), i > 0, roll=up)
                p, parent = q, "%s_%02d%s" % (name, i + 1, s)
        hx, kx, ax = sx * P["hip_x"], sx * P["knee_x"], sx * P["ank_x"]
        b("thigh" + s, "pelvis", (hx, 0, P["hip"]), (kx, -0.008, P["knee"]))
        b("calf" + s, "thigh" + s, (kx, -0.008, P["knee"]), (ax, 0.005, P["ankle"]), True)
        b("foot" + s, "calf" + s, (ax, 0.005, P["ankle"]), (ax, P["ball_y"], 0.03), True, roll=up)
        b("ball" + s, "foot" + s, (ax, P["ball_y"], 0.03), (ax, -0.2 * k, 0.03), True, roll=up)
    # Non-deforming IK targets and sockets, laid out like common game skeletons.
    b("ik_foot_root", "root", (0, 0, 0), (0, 0.1, 0), deform=False, roll=up)
    b("ik_hand_root", "root", (0, 0, 0), (0, 0.1, 0), deform=False, roll=up)
    gun = (-P["wrist"], 0, P["sh"])
    b("ik_hand_gun", "ik_hand_root", gun, (gun[0], 0.08, gun[2]), deform=False, roll=up)
    for sx, s in ((1, "_l"), (-1, "_r")):
        a = (sx * P["ank_x"], 0.005, P["ankle"])
        b("ik_foot" + s, "ik_foot_root", a, (a[0], 0.085, a[2]), deform=False, roll=up)
        h = (sx * P["wrist"], 0, P["sh"])
        b("ik_hand" + s, "ik_hand_gun", h, (h[0], 0.08, h[2]), deform=False, roll=up)
    return B


def build_armature(name, P, coll):
    arm = bpy.data.objects.new(name, bpy.data.armatures.new(name))
    coll.objects.link(arm)
    bones = skeleton(P)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm.data.edit_bones
    for bname, parent, head, tail, connect, deform, roll in bones:
        e = eb.new(bname)
        e.head, e.tail = head, tail
        e.align_roll(roll)
        e.use_deform = deform
        if parent:
            e.parent = eb[parent]
            e.use_connect = connect
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.show_in_front = True
    arm.data.display_type = "STICK"
    return arm, [b[0] for b in bones]


def bake_occlusion(parts, rays=96, reach=0.22, strength=0.75, floor=0.35):
    """Ambient occlusion of the rest pose into a colour per face corner. Neon stays white."""
    verts, polys = [], []
    for mb in parts:
        base = len(verts)
        mb.bm.verts.index_update()
        verts += [v.co.copy() for v in mb.bm.verts]
        polys += [[base + v.index for v in f.verts] for f in mb.bm.faces if not f[mb.decal]]
    tree = BVHTree.FromPolygons(verts, polys)
    dirs = []
    for i in range(rays):                               # even spread over the sphere
        z, a = 1 - (2 * i + 1) / rays, i * math.pi * (3 - math.sqrt(5))
        r = math.sqrt(1 - z * z)
        dirs.append(Vector((r * math.cos(a), r * math.sin(a), z)))
    for mb in parts:
        layer = mb.bm.loops.layers.float_color.new("Col")
        mb.bm.normal_update()
        for v in mb.bm.verts:
            # the faces on each side of a hard edge see different things
            for f in v.link_faces:
                n = sum((g.normal for g in v.link_faces if g.normal.dot(f.normal) > 0.47), Vector()).normalized()
                hit = total = 0.0
                for d in dirs:
                    c = d.dot(n)
                    if c > 0.05:
                        total += c
                        dist = tree.ray_cast(v.co + n * 0.003, d, reach)[3]
                        if dist is not None:
                            hit += c * (1 - dist / reach)
                k = 1.0 if f.material_index == GLOW else max(floor, 1 - strength * hit / total)
                for l in f.loops:
                    if l.vert == v:
                        l[layer] = (k, k, k, 1.0)


def finish(mb, name, mats, arm, order, coll):
    bm = mb.bm
    bm.normal_update()
    # Hard edges at plate steps only; the few-sided tubes must still shade as round.
    for e in bm.edges:
        if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(62):
            e.smooth = False
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    me.color_attributes.active_color_index = me.color_attributes.render_color_index = 0
    tris = sum(len(f.verts) - 2 for f in bm.faces)
    bm.free()
    for m in mats:
        me.materials.append(m)
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    used = {}
    for i, w in enumerate(mb.w):
        for n, val in w.items():
            used.setdefault(n, []).append((i, val))
    missing = set(used) - set(order)
    assert not missing, missing
    for n in order:
        if n in used:
            vg = ob.vertex_groups.new(name=n)
            for i, val in used[n]:
                vg.add([i], val, "REPLACE")
    ob.modifiers.new("Armature", "ARMATURE").object = arm
    ob.parent = arm
    return ob, tris


# ------------------------------------------------------------------- avatar
def build_avatar(sex, label, glow, x_offset):
    P = params(sex)
    f, k = P["f"], P["k"]
    coll = bpy.data.collections.new("Avatar_" + label)
    bpy.context.scene.collection.children.link(coll)
    arm, order = build_armature("SK_" + label, P, coll)
    mats = [material("M_Suit", (0.014, 0.016, 0.02), rough=0.7),
            material("M_Armor", (0.012, 0.014, 0.02), rough=0.32, metal=0.7),
            material("M_Visor", (0.0, 0.0, 0.0), rough=0.06, metal=0.9), glow]
    front, left, upv = (0, -1, 0), (1, 0, 0), (0, 0, 1)

    # ---- weights
    def w_torso(p, s):
        w = chain(p.z, [("pelvis", 0), ("spine_01", P["sp1"]), ("spine_02", P["sp2"]), ("spine_03", P["sp3"]),
                        ("neck_01", P["neck"]), ("head", P["head"])], 0.035)
        side = (sstep(0.08, P["sh_x"] - 0.01, abs(p.x)) * sstep(P["sh"] - 0.13, P["sh"] - 0.02, p.z)
                * (1 - sstep(P["neck"], P["neck"] + 0.03, p.z)) * 0.55)
        if side > 1e-3:
            w = {n: v * (1 - side) for n, v in w.items()}
            w["clavicle_l" if p.x > 0 else "clavicle_r"] = side
        return w

    def w_leg(p, s):
        # A wide blend at the knee keeps the kneecap round when crouching; it has only three rings.
        near = abs(p.z - P["knee"]) < 0.1
        return chain(-p.z, [("pelvis", 0), ("thigh_l", -(P["hip"] + 0.03)), ("calf_l", -P["knee"]),
                            ("foot_l", -P["ankle"])], 0.06 if near else 0.04)

    def w_foot(p, s):
        return chain(-p.y, [("foot_l", 0), ("ball_l", -P["ball_y"])], 0.02)

    def w_arm(p, s):
        return chain(p.x, [("clavicle_l", 0), ("upperarm_l", P["sh_x"] - 0.01), ("lowerarm_l", P["elbow"]),
                           ("hand_l", P["wrist"])], 0.035)

    def w_head(p, s):
        return {"head": 1.0}

    # ---- body: torso, legs, feet
    body = MB()
    torso_t = Tube([((0, yc, z * k), fb, side, n) for z, side, fb, yc, n in (TORSO_F if f else TORSO_M)], front, left)
    c0, c1 = 5.0, 8.45                                    # chest plate
    torso = Loft(body, torso_t, w_torso, 12, (0, 3.65, 9.0, 10.2), (
        plate(0.9, 2.58, 0.012, 0.2, mid=(1.7,)), plate(2.58, 3.15, 0.012, glow=(0.36, 0.64)),
        plate(4.15, c0, 0.007), plate(c0, c1, 0.011, 0.4, mid=(6, 7, 7.8))), caps=(True, False), uvrect=cell(1))
    if f:
        lines = [([(0, 0.22), (34, 0.74), (66, 0.74)], True), ([(180, 0.2), (150, 0.62), (118, 0.62)], True),
                 ([(180, 0.08), (180, 0.9)], False)]
    else:
        lines = [([(0, 0.6), (30, 0.78), (62, 0.78)], True), ([(0, 0.3), (40, 0.3), (60, 0.12)], True),
                 ([(180, 0.5), (150, 0.72), (115, 0.72)], True), ([(0, 0.12), (0, 0.72)], False),
                 ([(180, 0.08), (180, 0.9)], False)]
    for path, sym in lines:
        torso.trace([(a, c0 + (c1 - c0) * t) for a, t in path], sym=sym, off=0.005)

    def legx(z):
        if z >= P["knee"]:
            t = min(1.0, (z - P["knee"]) / (P["hip"] - P["knee"]))
            return P["knee_x"] + (P["hip_x"] - P["knee_x"]) * t
        t = max(0.0, (z - P["ankle"]) / (P["knee"] - P["ankle"]))
        return P["ank_x"] + (P["knee_x"] - P["ank_x"]) * t

    lt = P["lt"]
    LEG = [(P["hip"] + 0.03 * k, 0.045, 0.05, 0.0, 2.0), (P["hip"] - 0.04 * k, 0.09, 0.095, 0.0, 2.0),
           (P["hip"] - 0.2 * k, 0.078, 0.084, 0.0, 2.0), (P["knee"] + 0.08 * k, 0.06, 0.064, -0.004, 2.0),
           (P["knee"], 0.054, 0.058, -0.008, 2.2), (P["knee"] - 0.12 * k, 0.054, 0.06, 0.012, 2.0),
           (P["knee"] - 0.28 * k, 0.043, 0.046, 0.008, 2.0), (P["ankle"] + 0.03 * k, 0.036, 0.04, 0.004, 2.0),
           (P["ankle"] - 0.03 * k, 0.036, 0.042, 0.0, 2.0)]
    leg_t = Tube([((legx(z), yc, z), fb * lt, side * lt, n) for z, side, fb, yc, n in LEG], front, left)
    fs = k * (0.94 if f else 1.0)
    FOOT = [(0.075, 0.028, 0.03, 3.0, 0.04), (0.05, 0.042, 0.05, 3.5, 0.05), (-0.02, 0.044, 0.052, 3.5, 0.052),
            (-0.09, 0.05, 0.036, 3.5, 0.036), (-0.16, 0.046, 0.028, 3.5, 0.028), (-0.20, 0.034, 0.02, 3.0, 0.02)]
    foot_t = Tube([((P["ank_x"], y * fs, cz * fs), rx * fs, rz * fs, n) for y, rx, rz, n, cz in FOOT], left, upv)
    for mir in (False, True):
        leg = Loft(body, leg_t, w_leg, 8, (0,), (
            plate(1.15, 2.85, 0.008), plate(3.55, 4.45, 0.009, 0.4, mid=((4, 0.009),)),
            plate(4.8, 6.85, 0.009, 0.5, mid=(5.4,)), plate(7.05, 7.95, 0.010, 0.6, glow=(0.36, 0.66))),
            mirror=mir, uvrect=cell(3))
        leg.trace([(90, 1.32), (90, 2.68)])
        leg.trace([(-21, 3.82), (21, 3.82)], width=0.016)
        leg.trace([(0, 5.0), (0, 6.65)])
        foot = Loft(body, foot_t, w_foot, 8, (0, 1, 2, 3, 4, 5), mat=ARMOR, caps=(True, True), mirror=mir, uvrect=cell(4))
        foot.trace([(90, 2.4), (90, 4.6)])

    # ---- arms and hands. Also seen up close in first person, so the forearm and fingers get more.
    arms = MB()
    at, hs, sx, ex, wx, z = P["at"], P["hs"], P["sh_x"], P["elbow"], P["wrist"], P["sh"]
    ARM = [(sx - 0.04, 0.045, 0.05, 2.0), (sx + 0.02, 0.056, 0.06, 2.0), (sx + 0.13 * k, 0.05, 0.05, 2.0),
           (ex - 0.05, 0.043, 0.043, 2.0), (ex, 0.041, 0.041, 2.2), (ex + 0.07 * k, 0.046, 0.042, 2.0),
           (ex + 0.17 * k, 0.039, 0.035, 2.0), (wx - 0.02, 0.03, 0.025, 2.3), (wx + 0.015, 0.02, 0.012, 2.5)]   # tapers into the palm
    arm_t = Tube([((x, 0, z), fb * at, ud * at, n) for x, fb, ud, n in ARM], front, upv)
    PALM = [(0.0, 0.029, 0.021, 3.0), (0.03, 0.04, 0.017, 3.5), (0.085, 0.041, 0.014, 3.5), (0.095, 0.036, 0.011, 3.0)]
    palm_t = Tube([((wx + dx * hs, 0, z), ry * hs, rz * hs, n) for dx, ry, rz, n in PALM], front, upv, smooth=False)
    for mir in (False, True):
        upper = Loft(arms, arm_t, w_arm, 8, (0, 4, 5.05), (
            plate(0.55, 1.9, 0.016, 0.8, mid=(1.2,)), plate(2.1, 2.9, 0.008, glow=(0.38, 0.62))),
            mirror=mir, uvrect=cell(1))
        upper.trace([(90, 0.75), (90, 1.7)])
        fore = Loft(arms, arm_t, w_arm, 10, (8,), (
            plate(4.95, 7.5, 0.009, 0.6, mid=(5.9,), glow=(0.80, 0.87)),), mirror=mir, uvrect=cell(1))
        fore.trace([(90, 5.2), (90, 6.8)], width=0.009)
        palm = Loft(arms, palm_t, w_arm, 8, (0, 1, 2, 3), mat=ARMOR, caps=(False, True), mirror=mir, uvrect=cell(2))
        palm.trace([(90, 1.2), (90, 2.0)], width=0.014, off=0.002)
        for fi, (name, base, d, Ls, r) in enumerate(finger_defs(P)):
            fu = d.cross(Vector(upv)).normalized()
            fv = fu.cross(d).normalized()
            pts, acc = [base.copy()], base.copy()
            for L in Ls:
                acc = acc + d * L
                pts.append(acc.copy())
            ft = Tube([(pts[0], r, r, 2.3), (pts[1], r * 0.95, r * 0.95, 2.3), (pts[2], r * 0.88, r * 0.88, 2.3),
                       (pts[3], r * 0.7, r * 0.7, 2.3)], fu, fv, smooth=False)

            def w_finger(p, s, base=base, d=d, Ls=Ls, name=name):
                return chain((p - base).dot(d), [("hand_l", 0), (name + "_01_l", 0.0), (name + "_02_l", Ls[0]),
                                                 (name + "_03_l", Ls[0] + Ls[1])], 0.006)

            Loft(arms, ft, w_finger, 5, (0, 1, 2, 3), caps=(False, True), mirror=mir,
                 uvrect=cell(3, u0=fi / 5, u1=(fi + 1) / 5))

    # ---- helmet: columns at the visor's edges, rings at its top and bottom
    head = MB()
    helm_t = Tube([((0, yc, P["hb"] + dz * k), fb * k, side * k, n) for dz, side, fb, yc, n in (HELM_F if f else HELM_M)],
                  front, left)
    va, fa, v0, v1 = (60, 67, 2.3, 4.9) if f else (72, 79, 2.45, 4.6)
    fr = 0.17                                             # neon frame, in rings
    front_cols = [va * t for t in (-1, -0.6, -0.2, 0.2, 0.6, 1)]
    back_cols = [fa + (360 - 2 * fa) * i / 7 for i in range(8)]
    cols = [a if a < 180 else a - 360 for a in front_cols + back_cols]

    class Helmet(Loft):
        def face_mat(self, step, a0, a1):
            mid = ((a0 + a1) / 2 + 180) % 360 - 180
            if abs(mid) > fa or not v0 - fr - 1e-6 <= step[0] < v1 + fr - 1e-6:
                return ARMOR
            return VISOR if abs(mid) < va and v0 - 1e-6 <= step[0] < v1 - 1e-6 else GLOW

    helm = Helmet(head, helm_t, w_head, cols, (0, 1, v0 - fr, v0, 3.5, v1, v1 + fr, 6.1, 7.2, 8), mat=ARMOR,
                  caps=(True, True), uvrect=(0.02, 0.02, 0.98, 0.98))
    if f:
        helm.trace([(10.5, v1 + fr), (10.5, 7.7)], sym=True, width=0.009)
        helm.trace([(fa, 2.6), (100, 2.6), (130, 4.2), (165, 4.2)], sym=True, width=0.009)
    else:
        helm.trace([(0, v1 + fr), (0, 7.9)])
        helm.trace([(fa, 3.5), (110, 3.5), (135, 2.2), (160, 2.2)], sym=True, width=0.009)
    helm.trace([(180, 1.2), (180, 7.9)])

    bake_occlusion((body, arms, head))
    tris = {}
    for part, mb in (("Body", body), ("Arms", arms), ("Head", head)):
        ob, tris[part] = finish(mb, "SM_%s_%s" % (label, part), mats, arm, order, coll)
    arm.location.x = x_offset
    print(label, "bones:", len(order), "tris:", tris, "total:", sum(tris.values()))
    return arm


# -------------------------------------------------------------------- scene
def export_rest(arm):
    """exports/Avatar_<Name>: armature and meshes in the rest pose, at the origin."""
    keep = arm.location.copy()
    arm.location = (0, 0, 0)
    for o in bpy.context.scene.objects:
        o.select_set(o == arm or o.parent == arm)
    bpy.context.view_layer.objects.active = arm
    bpy.context.view_layer.update()
    path = str(EXPORTS / arm.name.replace("SK_", "Avatar_"))
    bpy.ops.export_scene.gltf(filepath=path + ".glb", use_selection=True, export_format="GLB", export_yup=True,
                              export_animations=False, export_vertex_color="ACTIVE", export_all_vertex_colors=False)
    bpy.ops.export_scene.fbx(filepath=path + ".fbx", use_selection=True, object_types={"ARMATURE", "MESH"},
                             add_leaf_bones=False, bake_anim=False, mesh_smooth_type="EDGE")
    arm.location = keep


def main():
    if bpy.data.filepath != OUT:
        bpy.ops.wm.save_as_mainfile(filepath=OUT)
    for coll in (bpy.data.objects, bpy.data.meshes, bpy.data.armatures, bpy.data.lights, bpy.data.cameras,
                 bpy.data.materials, bpy.data.collections):
        for item in list(coll):
            coll.remove(item)
    scene = bpy.context.scene
    male = build_avatar("M", "Male", material("M_Glow_Cyan", (0.05, 0.75, 1.0), rough=0.3, emit=9.0), -1.0)
    female = build_avatar("F", "Female", material("M_Glow_Amber", (1.0, 0.42, 0.05), rough=0.3, emit=9.0), 1.0)

    stage = bpy.data.collections.new("Stage")
    scene.collection.children.link(stage)
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=12)
    me = bpy.data.meshes.new("Floor")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(material("M_Floor", (0.02, 0.022, 0.03), rough=0.25, metal=0.3))
    stage.objects.link(bpy.data.objects.new("Floor", me))
    for name, loc, energy, color in (("Key", (2.5, -4.5, 4.0), 900, (1, 1, 1)), ("Fill", (-4, -3, 2.0), 350, (0.7, 0.85, 1)),
                                     ("Rim", (0, 4.5, 3.5), 900, (0.8, 0.9, 1))):
        ld = bpy.data.lights.new(name, "AREA")
        ld.energy, ld.size, ld.color = energy, 3.0, color
        lo = bpy.data.objects.new(name, ld)
        lo.location = loc
        lo.rotation_euler = (Vector((0, 0, 1.0)) - lo.location).to_track_quat("-Z", "Y").to_euler()
        stage.objects.link(lo)
    cd = bpy.data.cameras.new("Camera")
    cd.lens = 50
    cam = bpy.data.objects.new("Camera", cd)
    cam.location = (0, -6.2, 1.25)
    cam.rotation_euler = (Vector((0, 0, 0.95)) - cam.location).to_track_quat("-Z", "Y").to_euler()
    stage.objects.link(cam)
    scene.camera = cam
    scene.render.resolution_x, scene.render.resolution_y = 1600, 900
    world = scene.world or bpy.data.worlds.new("World")
    scene.world = world
    world.color = (0.01, 0.012, 0.02)
    if world.node_tree:
        bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg:
            bg.inputs["Color"].default_value = (0.01, 0.012, 0.02, 1.0)
    bpy.ops.wm.save_mainfile()
    export_rest(male)
    export_rest(female)


main()
