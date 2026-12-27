"""Builds two rigged sci-fi FPS avatars (male + female) with neon-line armour.

Everything is generated: meshes are lofted tubes with analytic skin weights,
so there is no dependence on automatic weighting. Re-running rebuilds the file.
"""
import bpy, bmesh, math
from pathlib import Path
from mathutils import Vector, geometry

# __file__ is set by tools/call.py when this runs through the MCP server.
OUT = str(Path(__file__).resolve().parent / "avatars.blend")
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

    def point(self, th, s, off=0.0):
        c, ru, rv, n = self.params(s)
        co, si = math.cos(math.radians(th)), math.sin(math.radians(th))
        r = (abs(co / (ru + off)) ** n + abs(si / (rv + off)) ** n) ** (-1.0 / n)
        return c + self.u * (r * co) + self.v * (r * si), c

    def shell(self, s0, s1, off, n=4, dn=0.4, tuck=0.012, eps=0.05):
        """Hard armour plate hugging this tube between s0 and s1."""
        n = max(n, math.ceil((s1 - s0) * 3) + 1)
        ss = [s0] + [s0 + eps + (s1 - s0 - 2 * eps) * i / (n - 1) for i in range(n)] + [s1]
        rings = []
        for i, sv in enumerate(ss):
            c, ru, rv, nn = self.params(sv)
            o = -tuck if i in (0, len(ss) - 1) else off
            rings.append((c, ru + o, rv + o, nn + dn))
        t = Tube(rings, self.u, self.v, smooth=False)
        t.vrange = (s0 / (self.N - 1), s1 / (self.N - 1))
        return t


class MB:
    """Mesh builder that records per-vertex bone weights by name."""

    def __init__(self):
        self.bm = bmesh.new()
        self.w = []
        self.uv = self.bm.loops.layers.uv.new("UVMap")

    def vert(self, co, w, mirror):
        if mirror:
            co = Vector((-co.x, co.y, co.z))
            w = {swap(k): v for k, v in w.items()}
        t = sum(w.values())
        self.w.append({k: v / t for k, v in w.items()})
        return self.bm.verts.new(co)

    def face(self, vs, mat, out, uvs):
        n = geometry.normal([v.co for v in vs])
        if n.dot(out) < 0:
            vs, uvs = vs[::-1], uvs[::-1]
        try:
            f = self.bm.faces.new(vs)
        except ValueError:
            return
        f.material_index = mat
        f.smooth = True
        for l, uv in zip(f.loops, uvs):
            l[self.uv].uv = uv


def add_tube(mb, tube, wf, mat, nseg=12, sub=2, regions=(), caps=(True, True), mirror=False, tnorm=False, uvrect=None):
    smax = tube.N - 1.0
    regs = []
    for r in regions:
        a0, a1, s0, s1, m = r[:5]
        if tnorm:
            s0, s1 = s0 * smax, s1 * smax
        regs.append((a0, a1, s0, s1, m))
        if len(r) > 5 and r[5]:
            regs.append((-a1, -a0, s0, s1, m))
    bA, bS = set(), set()
    for a0, a1, s0, s1, m in regs:
        if not (a0 <= -180 and a1 >= 180):
            for a in (a0, a1):
                bA.add(round(a - 360 if a >= 180 else a, 3))
        for s in (s0, s1):
            if 0 < s < smax:
                bS.add(round(s, 4))
    step = 360.0 / nseg
    tol = min(4.0, step * 0.3)

    def far(a):
        return all(min(abs(a - b), 360 - abs(a - b)) > tol for b in bA)

    A = sorted(bA | {round(-180 + step * i, 3) for i in range(nseg) if far(-180 + step * i)})
    base = [k / sub for k in range(int(smax * sub) + 1)]
    S = sorted(bS | {round(s, 4) for s in base if all(abs(s - b) > 0.3 / sub for b in bS)})
    nA = len(A)
    fx = (lambda v: Vector((-v.x, v.y, v.z))) if mirror else (lambda v: v)
    u0, v0, u1, v1 = uvrect or (0, 0, 1, 1)
    if hasattr(tube, "vrange"):
        v0, v1 = v0 + (v1 - v0) * tube.vrange[0], v0 + (v1 - v0) * tube.vrange[1]

    def uv(th, s):
        return (u0 + (u1 - u0) * (th + 180) / 360.0, v0 + (v1 - v0) * s / smax)

    V = []
    for s in S:
        row = []
        for a in A:
            p, _ = tube.point(a, s)
            row.append(mb.vert(p, wf(p, s), mirror))
        V.append(row)
    for j in range(len(S) - 1):
        sm = (S[j] + S[j + 1]) / 2
        for i in range(nA):
            i2 = (i + 1) % nA
            th0, th1 = A[i], A[i2] if i2 else A[0] + 360
            tm = (th0 + th1) / 2
            tmn = tm - 360 if tm >= 180 else tm
            m = mat
            for a0, a1, s0, s1, rm in regs:
                if a0 <= tmn <= a1 and s0 <= sm <= s1:
                    m = rm
                    break
            p, c = tube.point(tm, sm)
            mb.face([V[j][i], V[j][i2], V[j + 1][i2], V[j + 1][i]], m, fx(p - c),
                    [uv(th0, S[j]), uv(th1, S[j]), uv(th1, S[j + 1]), uv(th0, S[j + 1])])
    for end, on in ((0, caps[0]), (-1, caps[1])):
        if on:
            s_end = S[end]
            c0 = tube.params(s_end)[0]
            c1 = tube.params(s_end + (0.5 if end == 0 else -0.5))[0]
            mb.face(list(V[end]), mat, fx(c0 - c1), [uv(a, s_end) for a in A])


def add_trace(mb, tube, path, wf, width=0.007, off=0.0035, mirror=False, sym=False, tnorm=False):
    """A thin glowing ribbon following (angle, s) waypoints just above a tube's surface."""
    smax = tube.N - 1.0
    for sign in ((1, -1) if sym else (1,)):
        pts = []
        for (a0, s0), (a1, s1) in zip(path, path[1:]):
            if tnorm:
                s0, s1 = s0 * smax, s1 * smax
            n = max(1, math.ceil(max(abs(a1 - a0) / 8.0, abs(s1 - s0) / 0.2)))
            for i in range(n + (1 if (a1, s1 / (smax if tnorm else 1)) == tuple(path[-1]) else 0)):
                t = i / n
                pts.append((sign * (a0 + (a1 - a0) * t), s0 + (s1 - s0) * t))
        P = [tube.point(a, s, off) for a, s in pts]
        fx = (lambda v: Vector((-v.x, v.y, v.z))) if mirror else (lambda v: v)
        rows = []
        for i, (p, c) in enumerate(P):
            r = (p - c).normalized()
            tan = (P[min(i + 1, len(P) - 1)][0] - P[max(i - 1, 0)][0]).normalized()
            side = tan.cross(r).normalized() * (width / 2)
            w = wf(p, pts[i][1])
            rows.append((mb.vert(p - side, w, mirror), mb.vert(p + side, w, mirror), fx(r)))
        uvs = [cell(15)[:2]] * 4
        for a, b in zip(rows, rows[1:]):
            mb.face([a[0], a[1], b[1], b[0]], GLOW, a[2], uvs)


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


def view3d():
    win = bpy.context.window or bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    return dict(window=win, area=area, region=next(r for r in area.regions if r.type == "WINDOW"))


def build_armature(name, P, coll):
    arm = bpy.data.objects.new(name, bpy.data.armatures.new(name))
    coll.objects.link(arm)
    bones = skeleton(P)
    with bpy.context.temp_override(**view3d()):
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


def finish(mb, name, mats, arm, order, coll):
    bm = mb.bm
    bm.normal_update()
    for e in bm.edges:
        if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(40):
            e.smooth = False
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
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
        return chain(-p.z, [("pelvis", 0), ("thigh_l", -(P["hip"] + 0.03)), ("calf_l", -P["knee"]),
                            ("foot_l", -P["ankle"])], 0.04)

    def w_foot(p, s):
        return chain(-p.y, [("foot_l", 0), ("ball_l", -P["ball_y"])], 0.02)

    def w_arm(p, s):
        return chain(p.x, [("clavicle_l", 0), ("upperarm_l", P["sh_x"] - 0.01), ("lowerarm_l", P["elbow"]),
                           ("hand_l", P["wrist"])], 0.035)

    def w_head(p, s):
        return {"head": 1.0}

    # ---- body: torso, legs, feet
    body = MB()
    torso = Tube([((0, yc, z * k), fb, side, n) for z, side, fb, yc, n in (TORSO_F if f else TORSO_M)], front, left)
    add_tube(body, torso, w_torso, SUIT, nseg=20, sub=3, uvrect=cell(0))
    add_tube(body, torso.shell(0.9, 2.55, 0.012, dn=0.2), w_torso, ARMOR, nseg=20, sub=1, caps=(0, 0), uvrect=cell(1))
    add_tube(body, torso.shell(2.6, 3.15, 0.012, n=2), w_torso, ARMOR, nseg=20, sub=1, caps=(0, 0), tnorm=True,
             regions=[(-180, 180, 0.42, 0.58, GLOW)], uvrect=cell(1))
    add_tube(body, torso.shell(4.15, 4.9, 0.007, n=2), w_torso, ARMOR, nseg=20, sub=1, caps=(0, 0), uvrect=cell(1))
    chest = torso.shell(5.1, 8.45, 0.011, n=6, dn=0.4)
    if f:
        cr = [(178, 180, 0.08, 0.9, GLOW, True)]
        ct = [[(0, 0.22), (34, 0.74), (66, 0.74)], [(180, 0.2), (150, 0.62), (118, 0.62)]]
    else:
        cr = [(-2, 2, 0.12, 0.72, GLOW), (178, 180, 0.08, 0.9, GLOW, True)]
        ct = [[(2.5, 0.6), (30, 0.78), (62, 0.78)], [(2.5, 0.3), (40, 0.3), (60, 0.12)],
              [(177, 0.5), (150, 0.72), (115, 0.72)]]
    add_tube(body, chest, w_torso, ARMOR, nseg=20, sub=1, caps=(0, 0), tnorm=True, regions=cr, uvrect=cell(1))
    for path in ct:
        add_trace(body, chest, path, w_torso, sym=True, tnorm=True)
    add_tube(body, torso.shell(8.9, 9.9, 0.008, n=2), w_torso, ARMOR, nseg=20, sub=1, caps=(0, 0), uvrect=cell(1))

    def legx(z):
        if z >= P["knee"]:
            t = min(1.0, (z - P["knee"]) / (P["hip"] - P["knee"]))
            return P["knee_x"] + (P["hip_x"] - P["knee_x"]) * t
        t = max(0.0, (z - P["ankle"]) / (P["knee"] - P["ankle"]))
        return P["ank_x"] + (P["knee_x"] - P["ank_x"]) * t

    lt = P["lt"]
    LEG = [(P["hip"] + 0.05 * k, 0.07, 0.075, 0.0, 2.0), (P["hip"] - 0.04 * k, 0.09, 0.095, 0.0, 2.0),
           (P["hip"] - 0.2 * k, 0.078, 0.084, 0.0, 2.0), (P["knee"] + 0.08 * k, 0.06, 0.064, -0.004, 2.0),
           (P["knee"], 0.054, 0.058, -0.008, 2.2), (P["knee"] - 0.12 * k, 0.054, 0.06, 0.012, 2.0),
           (P["knee"] - 0.28 * k, 0.043, 0.046, 0.008, 2.0), (P["ankle"] + 0.03 * k, 0.036, 0.04, 0.004, 2.0),
           (P["ankle"] - 0.03 * k, 0.036, 0.042, 0.0, 2.0)]
    leg = Tube([((legx(z), yc, z), fb * lt, side * lt, n) for z, side, fb, yc, n in LEG], front, left)
    fs = k * (0.94 if f else 1.0)
    FOOT = [(0.075, 0.028, 0.03, 3.0, 0.04), (0.05, 0.042, 0.05, 3.5, 0.05), (-0.02, 0.044, 0.052, 3.5, 0.052),
            (-0.09, 0.05, 0.036, 3.5, 0.036), (-0.16, 0.046, 0.028, 3.5, 0.028), (-0.20, 0.034, 0.02, 3.0, 0.02)]
    foot = Tube([((P["ank_x"], y * fs, cz * fs), rx * fs, rz * fs, n) for y, rx, rz, n, cz in FOOT], left, upv)
    for mir in (False, True):
        kw = dict(mirror=mir, uvrect=cell(3), caps=(0, 0), tnorm=True)
        add_tube(body, leg, w_leg, SUIT, nseg=12, sub=3, mirror=mir, uvrect=cell(2))
        add_tube(body, leg.shell(1.15, 2.85, 0.008), w_leg, ARMOR, sub=1, regions=[(86, 94, 0.1, 0.9, GLOW)], **kw)
        add_tube(body, leg.shell(3.6, 4.45, 0.012, n=3, dn=0.6), w_leg, ARMOR, sub=1,
                 regions=[(-30, 30, 0.44, 0.56, GLOW)], **kw)
        add_tube(body, leg.shell(4.8, 6.85, 0.009, dn=0.5), w_leg, ARMOR, sub=1,
                 regions=[(-7, 7, 0.1, 0.9, GLOW)], **kw)
        add_tube(body, leg.shell(7.05, 8.0, 0.010, n=2, dn=0.6), w_leg, ARMOR, sub=1,
                 regions=[(-180, 180, 0.45, 0.58, GLOW)], **kw)
        add_tube(body, foot, w_foot, ARMOR, nseg=12, sub=2, mirror=mir, uvrect=cell(4),
                 regions=[(86, 94, 2.4, 4.6, GLOW)])

    # ---- arms and hands
    arms = MB()
    at, hs, sx, ex, wx, z = P["at"], P["hs"], P["sh_x"], P["elbow"], P["wrist"], P["sh"]
    ARM = [(sx - 0.04, 0.045, 0.05, 2.0), (sx + 0.02, 0.056, 0.06, 2.0), (sx + 0.13 * k, 0.05, 0.05, 2.0),
           (ex - 0.05, 0.043, 0.043, 2.0), (ex, 0.041, 0.041, 2.2), (ex + 0.07 * k, 0.046, 0.042, 2.0),
           (ex + 0.17 * k, 0.039, 0.035, 2.0), (wx - 0.02, 0.03, 0.025, 2.3), (wx + 0.01, 0.03, 0.023, 2.5)]
    arm_t = Tube([((x, 0, z), fb * at, ud * at, n) for x, fb, ud, n in ARM], front, upv)
    PALM = [(0.0, 0.029, 0.021, 3.0), (0.03, 0.04, 0.017, 3.5), (0.085, 0.041, 0.014, 3.5), (0.095, 0.036, 0.011, 3.0)]
    palm = Tube([((wx + dx * hs, 0, z), ry * hs, rz * hs, n) for dx, ry, rz, n in PALM], front, upv, smooth=False)
    for mir in (False, True):
        kw = dict(mirror=mir, uvrect=cell(1), caps=(0, 0), tnorm=True, sub=1)
        add_tube(arms, arm_t, w_arm, SUIT, nseg=12, sub=3, mirror=mir, uvrect=cell(0))
        add_tube(arms, arm_t.shell(0.55, 1.9, 0.016, n=3, dn=0.8), w_arm, ARMOR,
                 regions=[(84, 96, 0.15, 0.85, GLOW)], **kw)
        add_tube(arms, arm_t.shell(2.1, 2.9, 0.008, n=2), w_arm, ARMOR, regions=[(-180, 180, 0.45, 0.55, GLOW)], **kw)
        add_tube(arms, arm_t.shell(4.95, 7.5, 0.009, dn=0.6), w_arm, ARMOR,
                 regions=[(84, 96, 0.1, 0.72, GLOW), (-180, 180, 0.82, 0.87, GLOW)], **kw)
        add_tube(arms, palm, w_arm, ARMOR, nseg=12, sub=1, mirror=mir, uvrect=cell(2),
                 regions=[(78, 102, 1.2, 2.0, GLOW)])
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

            add_tube(arms, ft, w_finger, SUIT, nseg=6, sub=2, mirror=mir, uvrect=cell(3, u0=fi / 5, u1=(fi + 1) / 5))

    # ---- helmet
    head = MB()
    helm = Tube([((0, yc, P["hb"] + dz * k), fb * k, side * k, n) for dz, side, fb, yc, n in (HELM_F if f else HELM_M)],
                front, left)
    if f:
        hr = [(-60, 60, 2.3, 4.9, VISOR), (-66, 66, 2.15, 2.3, GLOW), (-66, 66, 4.9, 5.05, GLOW),
              (60, 66, 2.15, 5.05, GLOW, True), (8, 13, 5.05, 8.0, GLOW, True), (177, 180, 1.2, 8.0, GLOW, True)]
        ht = [[(66, 2.6), (100, 2.6), (130, 4.2), (165, 4.2)]]
    else:
        hr = [(-72, 72, 2.45, 4.6, VISOR), (-78, 78, 2.3, 2.45, GLOW), (-78, 78, 4.6, 4.75, GLOW),
              (72, 78, 2.3, 4.75, GLOW, True), (-3, 3, 4.75, 8.0, GLOW), (177, 180, 1.2, 8.0, GLOW, True)]
        ht = [[(78, 3.5), (110, 3.5), (135, 2.2), (160, 2.2)]]
    add_tube(head, helm, w_head, ARMOR, nseg=24, sub=3, regions=hr, uvrect=(0.02, 0.02, 0.98, 0.98))
    for path in ht:
        add_trace(head, helm, path, w_head, sym=True)

    tris = {}
    for part, mb in (("Body", body), ("Arms", arms), ("Head", head)):
        ob, tris[part] = finish(mb, "SM_%s_%s" % (label, part), mats, arm, order, coll)
    arm.location.x = x_offset
    print(label, "bones:", len(order), "tris:", tris, "total:", sum(tris.values()))
    return arm


# -------------------------------------------------------------------- scene
def main():
    if bpy.data.filepath != OUT:
        bpy.ops.wm.save_as_mainfile(filepath=OUT)
    for coll in (bpy.data.objects, bpy.data.meshes, bpy.data.armatures, bpy.data.lights, bpy.data.cameras,
                 bpy.data.materials, bpy.data.collections):
        for item in list(coll):
            coll.remove(item)
    scene = bpy.context.scene
    build_avatar("M", "Male", material("M_Glow_Cyan", (0.05, 0.75, 1.0), rough=0.3, emit=9.0), -1.0)
    build_avatar("F", "Female", material("M_Glow_Amber", (1.0, 0.42, 0.05), rough=0.3, emit=9.0), 1.0)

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


main()
