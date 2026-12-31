"""Authors every gameplay animation for SK_Male / SK_Female and exports game-ready GLBs.

    blender -b --python scenes/avatar_anims.py

Reads scenes/avatars.blend (never written), saves scenes/avatars_animated.blend, exports
avatar_male.glb / avatar_female.glb. Poses are described in armature space (character faces -Y,
its left is +X) for the male's proportions and solved per frame with a small FK/IK solver, so both
bodies share one description. Everything is baked at 30 fps: rotations, plus pelvis location.

Pose keys (all tuples of floats, so any two poses can be interpolated):
  pel/pelr   pelvis offset (m) / rotation (deg, xyz)      spn  spine rotation, split over 3 bones
  look       head rotation: absolute (loop poses), or relative to the chest when headrel=1
  clr/cll    clavicle (swing, lift) degrees               er/el elbow pole directions
  w          weapon x,y,z,yaw,pitch,roll                  rg/lg 1 = hand on weapon, 0 = free target
  rh/lh      free hand target: grip centre(3), finger direction(3), thumb direction(3)
  fr/fl      foot: ball x,y, clearance, yaw, pitch(+ = heel up), toe bend     kr/kl knee poles
  lgrip      left-hand grip on the weapon: centre, finger dir, thumb dir, all in weapon space
  cr/cl      finger curl 0..1, thumb 0..1, index 0..1
  tumble     (optional) turn (deg, + = head over heels forwards), lean onto the right shoulder (deg): the
             solved pose is turned as one piece and then set down on the ground
"""
import bpy, json, math, os, struct
from pathlib import Path
from mathutils import Matrix, Quaternion, Vector

def game_dir():
    """The neon-arena Godot project: $NEON_ARENA_DIR, else a checkout next to this repo."""
    here = Path(__file__).resolve().parent.parent.parent
    cands = [here / "neon-arena", here / "godot/neon-arena"]
    return Path(os.environ.get("NEON_ARENA_DIR") or next((c for c in cands if c.exists()), cands[0]))

ROOT = str(Path(__file__).resolve().parent)
OUT_DIR = str(game_dir() / "assets/avatars")
FPS = 30
R = math.radians

# weapon_r-local attach rotations (weapon Blender axes -> bone axes); see assets/weapons/README.md
ATTACH_GUN = Matrix(((0, -1, 0), (0, 0, 1), (-1, 0, 0))).to_4x4()
KATANA_TILT = 20.0
ATTACH_KATANA = Matrix.Rotation(R(-KATANA_TILT), 4, "Z") @ Matrix(((0, 0, -1), (0, -1, 0), (-1, 0, 0))).to_4x4()
ATTACH = {"smg": ATTACH_GUN, "pistol": ATTACH_GUN, "katana": ATTACH_KATANA, "hammer": ATTACH_KATANA}
FINGERS = ("index", "middle", "ring", "pinky")
# Third person closes the hand like a mitten: only the first joint of each finger turns, by the whole
# curl, so the other 20 finger bones need no tracks. First person poses all the joints itself.
FIST_DEG, THUMB_DEG = 108, 62


# ------------------------------------------------------------------ maths
def rot(x=0.0, y=0.0, z=0.0):
    return (Matrix.Rotation(R(z), 3, "Z") @ Matrix.Rotation(R(x), 3, "X") @ Matrix.Rotation(R(y), 3, "Y"))


def frame(a, b):
    """Orthonormal basis with first axis a, second as close to b as possible."""
    a = Vector(a).normalized()
    b = Vector(b)
    b = (b - a * b.dot(a)).normalized()
    c = a.cross(b)
    return Matrix((a, b, c)).transposed()


def spline(keys, t, period=None):
    """Cubic Hermite through [(t, tuple)] with finite-difference tangents (flat at the ends)."""
    if period:
        t %= period
        keys = [(k - period, v) for k, v in keys] + keys + [(k + period, v) for k, v in keys]
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    i = max(j for j in range(len(keys)) if keys[j][0] <= t)

    def tan(j, c):
        if j == 0 or j == len(keys) - 1:
            return 0.0
        (ta, a), (tb, b), (tc, d) = keys[j - 1], keys[j], keys[j + 1]
        s0, s1 = (b[c] - a[c]) / (tb - ta), (d[c] - b[c]) / (tc - tb)
        if s0 * s1 <= 0:
            return 0.0                                  # no overshoot at extremes
        return 2 * s0 * s1 / (s0 + s1)

    (t0, a), (t1, b) = keys[i], keys[i + 1]
    h = t1 - t0
    u = (t - t0) / h
    out = []
    for c in range(len(a)):
        m0, m1 = tan(i, c) * h, tan(i + 1, c) * h
        out.append((2 * u ** 3 - 3 * u * u + 1) * a[c] + (u ** 3 - 2 * u * u + u) * m0
                   + (3 * u * u - 2 * u ** 3) * b[c] + (u ** 3 - u * u) * m1)
    return tuple(out)


def seq(base, keys, t):
    """keys = [(frame, {changed values})]; each key only lists what changes and carries forward."""
    cur, full = dict(base), []
    for f, d in keys:
        cur = {**cur, **d}
        full.append((f, cur))
    return {n: (spline([(f, p[n]) for f, p in full], t) if isinstance(v, tuple) else v) for n, v in base.items()}


def mix(p, **kw):
    q = dict(p)
    q.update(kw)
    return q


def add(p, **kw):
    """Component-wise offsets."""
    q = dict(p)
    for n, v in kw.items():
        q[n] = tuple(a + b for a, b in zip(q[n], v))
    return q


# ------------------------------------------------------------------- solver
class Rig:
    def __init__(self, arm):
        self.arm = arm
        self.rest = {b.name: b.matrix_local.copy() for b in arm.data.bones}
        self.parent = {b.name: b.parent.name if b.parent else None for b in arm.data.bones}
        self.order = [b.name for b in arm.data.bones]
        self.L = {n: (self.rest[p].inverted() @ m if p else m.copy())
                  for n, m in self.rest.items() for p in [self.parent[n]]}
        self.len = {b.name: b.length for b in arm.data.bones}
        self.k = self.rest["pelvis"].translation.z / 0.97
        self.hs = self.len["hand_l"] / 0.09
        self.miss = {}

    def h(self, n):
        return self.rest[n].translation

    def ik(self, tag, root, target, l1, l2, pole):
        d = target - root
        L = d.length
        lim = (l1 + l2) * 0.998
        if L > lim:
            self.miss[tag] = max(self.miss.get(tag, 0), L - lim)
        a = d.normalized()
        L = max(min(L, lim), abs(l1 - l2) + 0.02)
        p = Vector(pole)
        p = (p - a * p.dot(a)).normalized()
        x = (l1 * l1 - l2 * l2 + L * L) / (2 * L)
        mid = root + a * x + p * math.sqrt(max(l1 * l1 - x * x, 0))
        return mid, root + a * L, p.cross(a).normalized()

    def grip_hand(self, s, centre, f, t):
        """Hand matrix whose grip socket sits at centre with fingers along f and thumb side along t."""
        sx = 1 if s == "_l" else -1
        D = frame(f, t) @ frame((sx, 0, 0), (0, -1, 0)).transposed()
        off = self.h("weapon" + s) - self.h("hand" + s)
        M = (D @ self.rest["hand" + s].to_3x3()).to_4x4()
        M.translation = Vector(centre) - D @ off
        return M

    def solve(self, p):
        """Solve one frame; falling poses lift the pelvis just enough to keep the knees above ground."""
        M = self.solve_once(p)
        for _ in range(6 if p.get("kneefloor") else 0):
            low = min(M[n].translation.z for n in ("calf_l", "calf_r")) - 0.068 * self.k
            if low > -0.001:
                break
            p = add(p, pel=(0, 0, -low / self.k))
            M = self.solve_once(p)
        if "tumble" in p:
            self.tumble(p)
        return M

    def tumble(self, p):
        M, k = self.M, self.k
        turn, lean = p["tumble"]
        mid = (M["pelvis"].translation + M["spine_03"].translation + M["calf_l"].translation + M["calf_r"].translation) / 4
        T = Matrix.Translation(mid) @ (rot(turn) @ rot(0, -lean)).to_4x4() @ Matrix.Translation(-mid)
        low = min((T @ M[n] @ Vector(off)).z - r * k for n, off, r in BULK for n in ([n] if n in M else [n + "_l", n + "_r"]))
        for s in ("_l", "_r"):
            for n, y in (("foot", 0.072 * k), ("ball", -0.195 * k)):
                sole = self.rest[n + s].inverted() @ Vector((self.h(n + s).x, y, 0))
                low = min(low, (T @ M[n + s] @ sole).z)
        T = Matrix.Translation((0, 0, -low)) @ T
        for n in M:
            if n != "root":
                M[n] = T @ M[n]

    def solve_once(self, p):
        k, M = self.k, {}

        def place(n, D=None, rel=None):
            """D = absolute armature-space rotation from rest, rel = rotation on top of the parent's."""
            par = self.parent[n]
            m = M[par] @ self.L[n] if par else self.L[n].copy()
            if rel is not None:
                D = (M[par].to_3x3() @ self.rest[par].to_3x3().inverted()) @ rel
            if D is not None:
                t = m.translation.copy()
                m = (D @ self.rest[n].to_3x3()).to_4x4()
                m.translation = t
            M[n] = m
            return m

        def delta(n):
            return M[n].to_3x3() @ self.rest[n].to_3x3().inverted()

        place("root")
        place("pelvis", D=rot(*p["pelr"]))
        M["pelvis"].translation = self.h("pelvis") + Vector(p["pel"]) * k
        s3 = [c / 3 for c in p["spn"]]
        for n in ("spine_01", "spine_02", "spine_03"):
            place(n, rel=rot(*s3))
        look = rot(*p["look"])
        if p["headrel"]:
            place("neck_01", rel=rot(*[c * 0.45 for c in p["look"]]))
            place("head", rel=rot(*[c * 0.55 for c in p["look"]]))
        else:
            q = delta("spine_03").to_quaternion().slerp(look.to_quaternion(), 0.45)
            place("neck_01", D=q.to_matrix())
            place("head", D=look)
        for s, key, sx in (("_l", "cll", 1), ("_r", "clr", -1)):
            fwd, up = p[key]
            place("clavicle" + s, rel=rot(0, -sx * up, -sx * fwd))

        # weapon, carried by the chest when anchored
        x, y, z, yaw, pitch, roll = p["w"]
        W = rot(pitch, roll, yaw).to_4x4()
        W.translation = Vector((x, y, z)) * k
        if p["anchor"]:
            W.translation += M["neck_01"].translation - self.anchor(p)
        A = ATTACH[p["weapon"]]
        self.W = W
        grip_r = W @ A.inverted() @ self.L["weapon_r"].inverted()
        lc, lf, lt = p["lgrip"]
        grip_l = self.grip_hand("_l", W @ Vector(lc), W.to_3x3() @ Vector(lf), W.to_3x3() @ Vector(lt))
        for s, sx, grip, g, free, pole, curl in (("_r", -1, grip_r, p["rg"][0], p["rh"], p["er"], p["cr"]),
                                                 ("_l", 1, grip_l, p["lg"][0], p["lh"], p["el"], p["cl"])):
            H = grip
            if g < 0.999:
                F = self.grip_hand(s, Vector(free[:3]) * k, free[3:6], free[6:9])
                g = max(0.0, g)
                H = F.to_quaternion().slerp(grip.to_quaternion(), g).to_matrix().to_4x4()
                H.translation = F.translation.lerp(grip.translation, g)
            U, Lo, Ha = "upperarm" + s, "lowerarm" + s, "hand" + s
            root = place(U).translation.copy()
            e, wr, hinge = self.ik("arm" + s, root, H.translation, self.len[U], self.len[Lo], pole)
            if s == "_l":
                hinge = -hinge
            rd = lambda n: self.rest[n].to_3x3().col[1]
            place(U, D=frame(e - root, hinge) @ frame(rd(U), (0, 0, 1)).transposed())
            D = frame(wr - e, hinge) @ frame(rd(Lo), (0, 0, 1)).transposed()
            # share the wrist twist with the forearm so the skin does not candy-wrap
            Dh = H.to_3x3() @ self.rest[Ha].to_3x3().inverted()
            ax = (wr - e).normalized()
            q = (Dh @ D.transposed()).to_quaternion()
            tw = 2 * math.atan2(Vector((q.x, q.y, q.z)).dot(ax), q.w)
            tw = (tw + math.pi) % (2 * math.pi) - math.pi
            self.twist = max(getattr(self, "twist", 0), abs(math.degrees(tw)))
            place(Lo, D=Matrix.Rotation(tw * 0.6, 3, ax) @ D)
            place(Ha, D=Dh)
            place("weapon" + s)
            c, th, ix = curl
            for f in FINGERS:
                a = ix if f == "index" else c
                n = f + "_01" + s
                M[n] = M[Ha] @ self.L[n] @ Matrix.Rotation(R(-FIST_DEG * a), 4, "X")
            n = "thumb_01" + s
            M[n] = M[Ha] @ self.L[n] @ Matrix.Rotation(R(-THUMB_DEG * th), 4, "X")

        # legs
        for s, foot, pole in (("_l", p["fl"], p["kl"]), ("_r", p["fr"], p["kr"])):
            T, C, F, B = "thigh" + s, "calf" + s, "foot" + s, "ball" + s
            bx, by, clear, yaw, pitch, bend = foot
            D = rot(pitch, 0, yaw)
            Db = D @ rot(-bend)
            ank = self.h(F)
            sole = lambda y: Vector((ank.x, y * k, 0))
            ball = Vector((ank.x, self.h(B).y, 0))
            off = D @ (ball - ank)
            pts = [D @ (sole(0.072) - ank), off, off + Db @ (sole(-0.195) - ball), D @ Vector((0, -0.07 * k, -0.02 * k))]
            target = Vector((bx * k - off.x, by * k - off.y, clear * k - min(v.z for v in pts)))
            root = place(T).translation.copy()
            kp = Vector(pole) if any(pole) else rot(0, 0, yaw * 0.7) @ Vector((0, -1, 0))
            e, an, hinge = self.ik("leg" + s, root, target, self.len[T], self.len[C], kp)
            rd = lambda n: self.rest[n].to_3x3().col[1]
            place(T, D=frame(e - root, hinge) @ frame(rd(T), (1, 0, 0)).transposed())
            place(C, D=frame(an - e, hinge) @ frame(rd(C), (1, 0, 0)).transposed())
            place(F, D=D)
            place(B, D=Db)
        for n in self.order:
            if n not in M:
                place(n)
        self.M = M
        return M

    def anchor(self, p):
        """Neck position in the neutral standing hold the weapon coordinates were written for."""
        m = Matrix.Translation(self.h("pelvis"))
        pos = self.h("pelvis").copy()
        D = Matrix.Identity(3)
        s3 = rot(*[c / 3 for c in HOLD_SPINE[p["weapon"]]])
        names = ("pelvis", "spine_01", "spine_02", "spine_03", "neck_01")
        for a, b in zip(names, names[1:]):
            pos = pos + D @ (self.h(b) - self.h(a))
            D = D @ s3
        return pos

    def basis(self, n):
        par = self.parent[n]
        base = self.M[par] @ self.L[n] if par else self.L[n]
        return base.inverted() @ self.M[n]


# What touches the ground in a tumble: bone, point in its space, radius.
BULK = [("head", (0, 0.10, 0), 0.13), ("neck_01", (0, 0, 0), 0.08), ("spine_03", (0, 0.05, 0), 0.15), ("spine_02", (0, 0, 0), 0.14),
        ("pelvis", (0, 0, 0), 0.14), ("upperarm", (0, 0, 0), 0.09), ("lowerarm", (0, 0, 0), 0.05), ("hand", (0, 0.05, 0), 0.06),
        ("calf", (0, 0, 0), 0.068)]


# -------------------------------------------------------------------- poses
HOLD_SPINE = {"smg": (7, 0, -28), "pistol": (5, 0, -6), "katana": (4, 0, -16), "hammer": (3, 0, -14)}
Z3 = (0.0, 0.0, 0.0)
RIFLE = dict(
    pel=Z3, pelr=Z3, spn=HOLD_SPINE["smg"], look=(3, 5, 0), headrel=0, clr=(4, 0), cll=(14, 2), anchor=1, weapon="smg",
    w=(-0.115, -0.325, 1.395, 0, 0, 0), rg=(1.0,), lg=(1.0,), lgrip=[(0, -0.211, -0.004), (-0.62, -0.78, 0.05), (0, 0, 1)],
    rh=(-0.4, 0, 1.0, 0, 0, -1, 0, -1, 0), lh=(0.4, 0, 1.0, 0, 0, -1, 0, -1, 0),
    er=(-0.75, 0.25, -0.75), el=(0.45, -0.1, -1), cr=(1.0, 1.0, 0.42), cl=(1.0, 1.0, 1.0),
    fl=(0.13, -0.24, 0, 6, 0, 0), fr=(-0.15, 0.05, 0, -32, 0, 0), kl=Z3, kr=Z3)
PISTOL = mix(RIFLE, weapon="pistol", spn=HOLD_SPINE["pistol"], look=(3, 0, 0), clr=(12, 2), cll=(14, 2),
             w=(-0.02, -0.495, 1.505, 0, 0, 0), lgrip=[(0.012, -0.012, -0.022), (-0.5, -0.86, -0.12), (0, 0.1, 1)],
             er=(-0.7, 0.1, -0.8), el=(0.7, 0.1, -0.8), cl=(0.72, 0.8, 0.72))
KATANA = mix(RIFLE, weapon="katana", spn=HOLD_SPINE["katana"], look=(3, 0, 0), clr=(8, 0), cll=(16, 0),
             w=(-0.10, -0.33, 1.27, 12, -58, 0), lgrip=[(0, 0.145, 0), (-0.55, 0, -0.84), (0, -1, 0)],
             er=(-0.9, 0.2, -0.6), el=(0.8, 0.1, -0.7), cr=(1.0, 1.0, 1.0))


def swing_w(h):
    """`w` from a grip position, the direction from the grip to the weapon's head and the one its striking face looks in.
    Swings that pass overhead are keyed this way: yaw and roll are undefined when the weapon points straight up."""
    y = -Vector(h[3:6]).normalized()
    z = -Vector(h[6:9])
    z = (z - y * z.dot(y)).normalized()
    e = Matrix((y.cross(z), y, z)).transposed().to_euler("YXZ")
    return (*h[:3], math.degrees(e.z), math.degrees(e.x), math.degrees(e.y))


# head up outside the right shoulder, clear of the helmet; left hand low at the end of the haft
HAMMER_HOLD = (-0.20, -0.32, 1.22, -0.56, -0.16, 0.81, 0.0, -1.0, -0.2)
HAMMER = mix(RIFLE, weapon="hammer", spn=HOLD_SPINE["hammer"], look=(3, 0, 0), clr=(6, 0), cll=(18, -2), h=HAMMER_HOLD,
             w=swing_w(HAMMER_HOLD), lgrip=[(0, 0.28, 0), (-0.55, 0, -0.84), (0, -1, 0)],
             er=(-0.9, 0.3, -0.6), el=(0.8, 0.2, -0.6), cr=(1.0, 1.0, 1.0))


def breathe(p, u, amp=1.0):
    s = math.sin(2 * math.pi * u)
    c = math.sin(2 * math.pi * u - 0.7)
    return add(p, spn=(-1.0 * amp * s, 0, 0), w=(0, 0, 0.004 * amp * c, 0, 0.5 * amp * c, 0), clr=(0, 1.2 * amp * s),
               cll=(0, 1.2 * amp * s))


def idle(f, n):
    u = f / n
    s = math.sin(2 * math.pi * u)
    return add(breathe(RIFLE, u), pel=(0.012 * math.sin(2 * math.pi * u + 1.2), -0.01, -0.035 - 0.006 * s))


def hold(base):
    return lambda f, n: add(breathe(base, f / n), pel=(0, 0, 0))


RUN_FOOT = [  # phase, ball y, clearance, pitch, toe bend
    (0.00, -0.40, 0.000, -10, 0), (0.09, -0.225, 0.000, 0, 0), (0.18, -0.05, 0.000, 6, 6), (0.27, 0.125, 0.000, 26, 26),
    (0.36, 0.30, 0.000, 52, 40), (0.45, 0.42, 0.12, 74, 16), (0.56, 0.36, 0.25, 78, 6), (0.68, 0.06, 0.26, 48, 2),
    (0.80, -0.28, 0.20, 12, 0), (0.91, -0.47, 0.09, -12, 0)]
BACK_FOOT = [
    (0.00, 0.24, 0.000, 24, 24), (0.12, 0.08, 0.000, 8, 8), (0.24, -0.08, 0.000, 0, 0), (0.36, -0.24, 0.000, -4, 0),
    (0.44, -0.33, 0.000, -14, 0), (0.56, -0.28, 0.10, 2, 0), (0.70, -0.02, 0.17, 26, 6), (0.84, 0.24, 0.13, 40, 14),
    (0.93, 0.29, 0.05, 36, 24)]
SIDE_FOOT = [  # phase, travel along the strafe direction (+ = leading), clearance, pitch, toe bend
    (0.00, 1.00, 0.000, 2, 2), (0.14, 0.62, 0.000, 0, 0), (0.28, 0.24, 0.000, 4, 4), (0.42, -0.14, 0.000, 24, 24),
    (0.52, -0.26, 0.06, 36, 14), (0.68, 0.18, 0.15, 24, 4), (0.84, 0.82, 0.12, 6, 0), (0.94, 1.03, 0.04, 2, 0)]


def sway(p, u, bob, base, twist=4.0, roll=2.0, low=0.14):
    """Two bobs per cycle (lowest just after each contact) plus counter-rotating shoulders."""
    b = -math.cos(4 * math.pi * (u - low))
    c = math.cos(2 * math.pi * (u - 0.05))
    return add(p, pel=(0.012 * c, 0, base + bob * b), pelr=(0, roll * c, -twist * 0.8 * c), spn=(0, -roll * c, twist * 1.3 * c),
               w=(0.008 * c, 0, -0.012 * b, 1.2 * c, 1.0 * b, 1.5 * c))


def run(f, n):
    u = f / n
    p = sway(RIFLE, u, 0.032, -0.055)
    p = add(p, pelr=(2, 0, 0), spn=(8, 0, 0), look=(2, 0, 0))
    for key, x, yaw, off in (("fl", 0.085, 2, 0.0), ("fr", -0.085, -4, 0.5)):
        y, cl, pit, bend = spline([(k[0], k[1:]) for k in RUN_FOOT], u + off, 1.0)
        p[key] = (x, y, cl, yaw, pit, bend)
    return p


# On the ball of the foot, off the ground for half the cycle, heel to the seat and knee high on the way forward. The part on the
# ground is 0.971 m in 0.23 of the cycle: SPRINT_SPEED, `AvatarVisual.sprint_anim_speed` in the game.
SPRINT_SPEED = 6.33
SPRINT_FOOT = [  # phase, ball y, clearance, pitch, toe bend
    (0.00, -0.400, 0.000, 2, 0), (0.0575, -0.157, 0.000, 6, 6), (0.115, 0.085, 0.000, 16, 16), (0.1725, 0.328, 0.000, 36, 34),
    (0.23, 0.571, 0.000, 62, 40), (0.31, 0.64, 0.19, 92, 16), (0.42, 0.42, 0.42, 108, 6), (0.55, -0.02, 0.46, 78, 2),
    (0.68, -0.42, 0.38, 34, 0), (0.80, -0.62, 0.25, 6, 0), (0.91, -0.58, 0.10, -4, 0)]
# All of it sits this much further back, so that the head, which leads, stays at the hitbox: that is upright over the origin.
SPRINT_BACK = 0.15
SPRINT_LEAN = 12.0  # degrees at the hips; `AvatarVisual.SPRINT_LEAN` in the game levels the gun by the same angle


def sprint_body(f, n):
    """All-out: long steps, leaning into it. The same for every weapon; the arms are added by what is carried."""
    u = f / n
    c = math.cos(2 * math.pi * (u - 0.02))                # 1: left foot in front
    b = -math.cos(4 * math.pi * (u - 0.115))              # lowest in the middle of each step on the ground
    p = mix(RIFLE, pel=(0.010 * c, SPRINT_BACK - 0.02, -0.068 + 0.028 * b), pelr=(SPRINT_LEAN, 2 * c, -9 * c),
            spn=(16 - 1.5 * b, -3 * c, 20 * c), look=(2, 0, 0))
    for key, x, yaw, off in (("fl", 0.075, 1, 0.0), ("fr", -0.075, -2, 0.5)):
        y, cl, pit, bend = spline([(k[0], k[1:]) for k in SPRINT_FOOT], u + off, 1.0)
        p[key] = (x, y + SPRINT_BACK, cl, yaw, pit, bend)
    return p, c, b


def sprint(f, n):
    """With a one-handed weapon: the arms pump against the legs, the weapon stays in the right hand."""
    p, c, b = sprint_body(f, n)
    p = mix(p, rg=(0.0,), lg=(0.0,), clr=(5 * c, 2), cll=(-5 * c, 2), er=(-0.55, 1, -0.45), el=(0.55, 1, -0.45),
            cl=(0.85, 0.8, 0.85))
    a = 0.5 + 0.5 * c                                     # right hand: 0 back, 1 in front. Turned out a little
    p["rh"] = tuple(spline([(0.0, (-0.31, 0.02, 1.00, -0.05, -0.95, -0.25, -0.14, -0.25, 1)),
                            (0.5, (-0.29, -0.33, 1.00, 0.0, -0.95, 0.15, -0.20, 0.15, 1)),
                            (1.0, (-0.21, -0.60, 1.20, 0.05, -0.80, 0.50, -0.30, 0.50, 0.8))], a))
    a = 1 - a
    p["lh"] = tuple(spline([(0.0, (0.31, 0.08, 1.02, 0.05, -0.90, -0.40, -0.10, -0.40, 0.9)),
                            (0.5, (0.29, -0.33, 0.98, -0.05, -0.95, 0.20, -0.10, 0.20, 1)),
                            (1.0, (0.15, -0.62, 1.32, -0.25, -0.60, 0.75, -0.10, 0.75, 0.6))], a))
    for key in ("rh", "lh"):
        p[key] = (p[key][0], p[key][1] + SPRINT_BACK, *p[key][2:])
    return p


# Two-handed carries: weapon, `w` (as in the holds, carried by the chest), elbows. The off hand has the same grip as in the hold.
# Rifles at port arms: across the chest, muzzle up to the left. That is a slanted bar over the body, told from an aimed gun at a glance.
PORT_ARMS = (-0.17, -0.31, 1.24, 58, -36, 0)
# Hammer and katana: slanted the other way, the head or blade up outside the right shoulder.
HAMMER_CARRY = swing_w((-0.19, -0.41, 1.28, -0.74, -0.06, 0.67, 0.0, -1.0, -0.09))
KATANA_CARRY = swing_w((-0.19, -0.37, 1.22, -0.60, 0.12, 0.79, 0.0, -1.0, 0.15))


def sprint_both(base, w, er, el):
    """With both hands on the weapon: no pumping, the weapon swings with the shoulders and bounces a little."""
    def fn(f, n):
        p, c, b = sprint_body(f, n)
        x, y, z, yaw, pitch, roll = w
        return mix(p, weapon=base["weapon"], lgrip=base["lgrip"], cr=base["cr"], cl=base["cl"], er=er, el=el,
                   spn=(16 - 1.5 * b, -3 * c, 15 * c), clr=(8 + 3 * c, 1), cll=(12 - 3 * c, 1),
                   w=(x + 0.025 * c, y - 0.02 * abs(c), z - 0.014 * b, yaw + 7 * c, pitch + 2 * b, roll + 3 * c))
    return fn


def run_back(f, n):
    u = f / n
    p = sway(RIFLE, u, 0.018, -0.07, 3, 1.5, 0.2)
    p = add(p, pelr=(-1, 0, 0), spn=(2, 0, 0))
    for key, x, yaw, off in (("fl", 0.11, 6, 0.0), ("fr", -0.11, -14, 0.5)):
        y, cl, pit, bend = spline([(k[0], k[1:]) for k in BACK_FOOT], u + off, 1.0)
        p[key] = (x, y, cl, yaw, pit, bend)
    return p


def strafe(sgn):
    """sgn +1 = character's left (+X). The trailing foot passes in front, knees turned to travel."""
    def fn(f, n):
        u = f / n
        p = sway(RIFLE, u, 0.02, -0.08, 2, 0, 0.16)
        p = add(p, pelr=(1, 4 * sgn, 0), spn=(1, -5 * sgn, 0))
        for lead, off in ((True, 0.0), (False, 0.5)):
            left = (sgn > 0) == lead
            t, cl, pit, bend = spline([(k[0], k[1:]) for k in SIDE_FOOT], u + off, 1.0)
            x = sgn * (0.02 + 0.40 * t) if lead else sgn * (-0.42 + 0.40 * t)
            y = 0.02 if lead else -0.19
            yaw = sgn * (42 if lead else 30)
            p["fl" if left else "fr"] = (x, y, cl, yaw, pit, bend)
        return p
    return fn


CROUCH = add(RIFLE, pel=(0, 0.08, -0.60), pelr=(4, 0, 0), spn=(22, 0, 0), look=(-4, 0, 0))
CROUCH.update(fl=(0.15, -0.36, 0, 8, 0, 0), fr=(-0.16, 0.16, 0, -24, 38, 36), kl=(0.18, -1, 0.2), kr=(-0.5, -1, -0.1))


SLIDE_LEAN = 14.0  # degrees; `AvatarVisual.SLIDE_LEAN` in the game levels the gun by the same angle


def crouch_idle(f, n):
    u = f / n
    return add(breathe(CROUCH, u), pel=(0, 0, -0.004 * math.sin(2 * math.pi * u)))


CROUCH_FOOT = [(0.00, -0.42, 0.0, -6, 0), (0.18, -0.26, 0.0, 0, 0), (0.36, -0.10, 0.0, 10, 10), (0.54, 0.06, 0.0, 30, 30),
               (0.66, 0.10, 0.05, 46, 26), (0.78, -0.10, 0.09, 30, 6), (0.90, -0.36, 0.07, 2, 0)]


def crouch_walk(f, n):
    u = f / n
    p = sway(CROUCH, u, 0.012, 0.0, 4, 1.5, 0.2)
    for key, x, yaw, off in (("fl", 0.13, 10, 0.0), ("fr", -0.13, -16, 0.5)):
        y, cl, pit, bend = spline([(k[0], k[1:]) for k in CROUCH_FOOT], u + off, 1.0)
        p[key] = (x, y, cl, yaw, pit, bend)
    p["kl"], p["kr"] = (0.3, -1, 0.1), (-0.35, -1, 0.1)
    return p


def slide(f, n):
    """Crouch slide: sitting back on the folded right leg, left leg out in front. In game the upper
    body comes from the hold clips, so the backward lean must be in the pelvis."""
    s = math.sin(2 * math.pi * f / n)
    p = add(RIFLE, pel=(0, -0.02, -0.655 + 0.004 * s), pelr=(-SLIDE_LEAN, 0, 0), spn=(6, 0, 0), look=(2, 0, 0),
            w=(0, 0, 0.004 * s, 0, 0.5 * s, 0))
    p["fl"] = (0.13, -0.80, 0.02 + 0.004 * s, 6, -34, 0)
    p["fr"] = (-0.17, 0.22, 0.0, -30, 62, 34)
    p["kl"], p["kr"] = (0.25, -0.4, 1), (-0.55, -1, -0.15)
    return p


def roll(f, n):
    """Forward roll over the right shoulder, gun held across the body. The game sets the position in the
    clip from the progress of the dodge, and plays it backwards for a roll to the rear."""
    ready = mix(CROUCH, headrel=1, look=(-20, 0, 26), tumble=(0.0, 0.0))
    across = (-0.17, -0.25, 1.17, 72, 0, 0)               # gun along the axis of the roll, so it stays off the ground
    keys = [(0, {}),
            (2, dict(tumble=(34.0, 8.0), pel=(0, 0.02, -0.55), pelr=(12, 0, 0), spn=(40, 0, -14), look=(24, 0, 8),
                     w=(-0.16, -0.30, 1.22, 44, -8, 0))),
            (4, dict(tumble=(92.0, 24.0), pel=(0, 0.10, -0.60), pelr=(18, 0, 0), spn=(64, 0, 0), look=(36, 0, 0), w=across,
                     fl=(0.11, -0.12, 0.10, 6, 24, 0), fr=(-0.12, -0.06, 0.10, -10, 26, 0), kl=(0.1, -1, 0.5), kr=(-0.1, -1, 0.5))),
            (8, dict(tumble=(210.0, 18.0))),
            (11, dict(tumble=(300.0, 6.0), spn=(52, 0, 0), look=(24, 0, 0), fl=(0.12, -0.24, 0.05, 6, 6, 0),
                      fr=(-0.13, -0.04, 0.06, -14, 24, 10))),
            (13, dict(tumble=(348.0, 0.0), pel=(0, 0.08, -0.62), pelr=(8, 0, 0), spn=(34, 0, -18), look=(-4, 0, 16),
                      w=(-0.14, -0.30, 1.30, 26, 4, 0), fl=CROUCH["fl"], fr=CROUCH["fr"], kl=CROUCH["kl"], kr=CROUCH["kr"])),
            (n, dict(ready, tumble=(360.0, 0.0)))]
    return seq(ready, keys, f)


def jump(f, n):
    s = math.sin(2 * math.pi * f / n)
    p = add(RIFLE, pelr=(4, 0, 0), spn=(5, 0, 0), w=(0, 0, 0.012 + 0.004 * s, 0, 0.6 * s, 0))
    p["fl"] = (0.12, -0.36, 0.30 + 0.008 * s, 6, 18, 0)
    p["fr"] = (-0.12, 0.26, 0.16 - 0.008 * s, -10, 52, 8)
    return p


def fire(base, back, pitch, lean):
    def fn(f, n):
        a = spline([(0, (0.0,)), (1, (1.0,)), (2, (0.62,)), (3, (0.28,)), (n, (0.0,))], f)[0]
        return add(base, w=(0, back * a, 0.35 * back * a, 0, -pitch * a, 0), spn=(-lean * a, 0, 1.0 * a), clr=(-3 * a, 1.5 * a),
                   look=(-0.8 * a, 0, 0))
    return fn


def melee_swing(f, n):
    """Wide two-handed cut from over the right shoulder down across the front to the left hip. The game
    lands the hit 0.09 s in, so the wind-up is two frames and the blade crosses the front on the third."""
    kat = KATANA["w"]
    keys = [(0, {}),
            # wind-up: chest turned to the right, blade out over the right shoulder
            (2, dict(w=(-0.24, -0.26, 1.56, -70, -48, 40), spn=(-2, -4, -48), clr=(2, 12), cll=(28, 10), look=(3, 0, -4),
                     er=(-1, 0.3, -0.4), el=(0.5, -0.7, -0.5))),
            (3, dict(w=(-0.02, -0.50, 1.42, -8, -6, 55), spn=(8, 0, -8), clr=(18, 6), cll=(16, 4), er=(-1, 0.1, -0.6),
                     el=(0.8, -0.1, -0.6))),
            (4, dict(w=(0.17, -0.42, 1.24, 52, 18, 58), spn=(14, 4, 22), clr=(26, -2), cll=(4, 0), er=(-0.8, -0.2, -0.6),
                     el=(0.8, 0.5, -0.3))),
            # follow-through: blade out to the left, held long enough to be read
            (6, dict(w=(0.24, -0.27, 1.12, 98, 24, 60), spn=(15, 5, 38), clr=(28, -5), cll=(-2, 0), look=(5, 0, 4))),
            (8, dict(w=(0.24, -0.25, 1.11, 104, 25, 60))),
            (11, dict(w=(0.05, -0.38, 1.20, 50, -16, 26), spn=(9, 2, 6), clr=(16, 0), cll=(10, 0))),
            (n, dict(w=kat, spn=KATANA["spn"], clr=KATANA["clr"], cll=KATANA["cll"], look=KATANA["look"], er=KATANA["er"],
                     el=KATANA["el"]))]
    return mix(seq(KATANA, keys, f), anchor=0)


def hammer_swing(f, n):
    """Heavy overhead smash. Slow lift until the head hangs behind the helmet (0.23-0.30 s), down in three frames, the
    head on the ground in front at 0.40 s, where it stays for a moment. The legs belong to other clips, so the reach comes
    from the spine alone."""
    down = (-0.06, -0.53, 0.66, 0.0, -0.75, -0.66, 0.0, 0.66, -0.75)
    keys = [(0, {}),
            (4, dict(h=(-0.24, -0.30, 1.52, -0.30, 0.10, 0.95, 0.0, -1.0, 0.1), spn=(-6, -2, -22), clr=(4, 10), cll=(24, 8),
                     look=(0, 0, 0), er=(-1, 0.0, -0.4), el=(0.7, -0.4, -0.6))),
            (7, dict(h=(-0.13, -0.20, 1.86, -0.12, 0.74, 0.66, 0.0, -0.66, 0.74), spn=(-15, 0, -10), clr=(4, 24), cll=(12, 22),
                     look=(-3, 0, 0), er=(-1, -0.4, 0.0), el=(1, -0.4, 0.0))),
            (9, dict(h=(-0.12, -0.17, 1.88, -0.10, 0.90, 0.42, 0.0, -0.42, 0.90), spn=(-18, 0, -8))),
            (10, dict(h=(-0.10, -0.38, 1.86, -0.04, 0.05, 1.0, 0.0, -1.0, 0.05), spn=(-4, 0, -5), clr=(10, 20), cll=(14, 18))),
            (11, dict(h=(-0.07, -0.66, 1.40, 0.0, -0.86, 0.50, 0.0, -0.50, -0.86), spn=(26, 0, -2), clr=(16, 6), cll=(16, 6),
                      look=(8, 0, 0), er=(-1, 0.1, -0.4), el=(1, 0.1, -0.4))),
            (12, dict(h=down, spn=(66, 0, 4), clr=(20, -10), cll=(14, -6), look=(18, 0, 0), er=(-1, 0.5, 0.0), el=(1, 0.5, 0.0))),
            (14, dict(h=add(dict(h=down), h=(0, 0.01, 0.025, 0, 0, 0.03, 0, 0, 0))["h"], spn=(64, 0, 4))),
            (17, dict(h=down, spn=(66, 0, 4))),
            (22, dict(h=(-0.15, -0.59, 1.12, -0.30, -0.70, 0.45, 0.0, -0.55, -0.80), spn=(20, 0, -8), clr=(12, 0), cll=(18, 0),
                      look=(8, 0, 0), er=(-1, 0.3, -0.5), el=(0.9, 0.3, -0.5))),
            (n, {k: HAMMER[k] for k in ("h", "spn", "clr", "cll", "look", "er", "el")})]
    p = seq(HAMMER, keys, f)
    return mix(p, w=swing_w(p["h"]), anchor=0)


def reload(f, n):
    mag = (-0.095, -0.455, 1.33, -0.55, -0.75, 0.35, 0.15, -0.35, 1)
    hip = (0.20, -0.13, 1.02, -0.45, -0.55, -0.70, -0.2, -0.75, 0.6)
    tilt = (-0.105, -0.315, 1.385, 8, -16, -24)
    keys = [(0, dict(lh=mag)),
            (7, dict(w=tilt, lg=(0.0,), lh=mag, look=(12, 0, -2), cl=(0.35, 0.3, 0.35))),
            (10, dict(cl=(0.9, 0.9, 0.9), lh=mag)),
            (18, dict(lh=hip, spn=(9, 0, -22), el=(0.8, 0.5, -0.4), look=(14, 0, 4))),
            (22, dict(lh=hip, cl=(0.9, 0.9, 0.9))),
            (31, dict(lh=(-0.09, -0.445, 1.27) + mag[3:], spn=HOLD_SPINE["smg"], el=RIFLE["el"], look=(12, 0, -2), w=tilt)),
            (34, dict(lh=mag, w=add(dict(w=tilt), w=(0, 0, 0.022, 0, -3, 0))["w"])),
            (37, dict(lh=mag, lg=(0.0,), cl=(0.6, 0.6, 0.6), w=tilt)),
            (n, dict(w=RIFLE["w"], lg=(1.0,), cl=RIFLE["cl"], look=RIFLE["look"]))]
    return seq(RIFLE, keys, f)


STAND = add(RIFLE, pel=(0.0, -0.01, -0.035))


def death_base():
    """Neutral idle rewritten so the head is chest-relative (needed once the body tips over)."""
    return mix(STAND, look=(-4, 5, 28), headrel=1, anchor=0, kneefloor=1)


def death_back(f, n):
    keys = [
        (0, {}),
        (4, dict(pel=(0.0, 0.06, -0.06), pelr=(-8, 0, -4), spn=(-20, 2, -20), look=(-10, 4, 18), rg=(0.5,), lg=(0.0,),
                 w=(-0.16, -0.26, 1.50, 0, -40, 0), lh=(0.42, -0.40, 1.48, 0.4, -0.8, 0.4, -0.3, -0.2, 1), cl=(0.35, 0.3, 0.35),
                 rh=(-0.42, -0.36, 1.45, -0.4, -0.8, 0.4, 0.3, -0.2, 1))),
        (10, dict(pel=(0.01, 0.30, -0.30), pelr=(-32, 0, -6), spn=(-6, 2, -10), look=(16, 4, 10), rg=(0.0,), cr=(0.4, 0.4, 0.3),
                  lh=(0.46, 0.12, 1.34, 0.5, -0.7, 0.6, -0.3, -0.2, 1), rh=(-0.50, 0.20, 1.32, -0.5, -0.7, 0.6, 0.3, -0.2, 1),
                  fl=(0.15, -0.28, 0.0, 10, -20, 0), fr=(-0.17, 0.02, 0, -30, 0, 0))),
        (17, dict(pel=(0.02, 0.56, -0.66), pelr=(-66, 0, -6), spn=(8, 0, -4), look=(24, 0, 6),
                  lh=(0.58, 0.72, 0.82, 0.8, -0.1, 0.5, 0, -1, 0), rh=(-0.60, 0.86, 0.80, -0.8, -0.1, 0.5, 0, -1, 0),
                  fl=(0.17, -0.30, 0.03, 16, -50, 0), fr=(-0.20, 0.02, 0.02, -26, -8, 0),
                  el=(0.2, -1, -0.2), er=(-0.2, -1, -0.2), kr=(-0.35, -0.5, 1), kl=(0.2, -0.3, 1))),
        (21, dict(pel=(0.02, 0.62, -0.822), pelr=(-90, 0, -6), spn=(2, 0, 0), look=(-4, 0, 6),
                  lh=(0.66, 0.90, 0.10, 0.9, -0.2, 0.0, -0.1, -1, 0), rh=(-0.62, 1.42, 0.10, -0.7, 0.7, 0.0, 0.7, 0.7, 0.1),
                  er=(-1, -0.4, 0), el=(0.5, -1, 0), fl=(0.19, -0.30, 0.05, 24, -58, 0), fr=(-0.24, 0.05, 0.0, -28, 0, 0),
                  kr=(-0.5, -0.4, 1))),
        (24, dict(pel=(0.02, 0.63, -0.805), spn=(5, 0, 0), look=(8, 0, 10), lh=(0.67, 0.88, 0.13, 0.9, -0.2, 0.1, -0.1, -1, 0))),
        (n, dict(pel=(0.02, 0.64, -0.825), pelr=(-90, 0, -6), spn=(1, 0, 0), look=(-2, 0, 24),
                 lh=(0.68, 0.86, 0.055, 0.9, -0.3, 0.0, -0.1, -1, 0), rh=(-0.62, 1.42, 0.055, -0.7, 0.7, 0.0, 0.7, 0.7, 0),
                 cl=(0.4, 0.3, 0.3), cr=(0.45, 0.4, 0.3), fl=(0.21, -0.29, 0.0, 34, -56, 0), fr=(-0.30, 0.06, 0.0, -34, 0, 0),
                 kr=(-0.9, -0.4, 1)))]
    return seq(death_base(), keys, f)


def death_forward(f, n):
    keys = [
        (0, {}),
        (4, dict(pel=(0.0, -0.05, -0.06), pelr=(4, 0, 2), spn=(-14, 0, -14), look=(-20, 4, 14), lg=(0.0,), rg=(0.6,),
                 lh=(0.42, -0.34, 1.26, 0.2, -1, 0.1, -0.5, 0, 1), rh=(-0.42, -0.30, 1.22, -0.2, -1, 0, 0.5, 0, 1),
                 cl=(0.35, 0.3, 0.35))),
        (11, dict(pel=(0.0, -0.10, -0.38), pelr=(14, 0, 2), spn=(14, 0, -8), look=(14, 2, 8), rg=(0.0,), cr=(0.35, 0.3, 0.3),
                  lh=(0.40, -0.36, 0.92, 0.1, -0.9, -0.2, -0.8, 0, 0.6), rh=(-0.42, -0.32, 0.88, -0.1, -0.9, -0.2, 0.8, 0, 0.6),
                  fl=(0.13, 0.02, 0.0, 6, 44, 40), fr=(-0.15, 0.12, 0, -14, 48, 40))),
        (16, dict(pel=(0.0, -0.20, -0.55), pelr=(38, 0, 2), spn=(20, 0, -4), look=(4, 0, 4),
                  lh=(0.38, -0.78, 0.42, 0.1, -0.9, 0.3, -1, 0, 0), rh=(-0.40, -0.70, 0.40, -0.1, -0.9, 0.3, 1, 0, 0),
                  fl=(0.13, 0.26, 0.0, 6, 72, 40), fr=(-0.15, 0.32, 0, -14, 76, 36), el=(1, 0.2, 0.3), er=(-1, 0.2, 0.3))),
        (21, dict(pel=(0.0, -0.36, -0.80), pelr=(86, 0, 4), spn=(2, 0, 0), look=(-14, 0, 4),
                  lh=(0.42, -1.10, 0.06, 0.2, -1, 0.0, -1, -0.2, 0), rh=(-0.50, -0.80, 0.06, -0.3, -1, 0, 1, -0.3, 0),
                  fl=(0.14, 0.62, 0.02, 8, 120, 10), fr=(-0.20, 0.52, 0.03, -20, 124, 10),
                  kl=(0.4, -0.3, -0.8), kr=(-1, -0.4, -0.4), el=(1, 0.3, 0.15), er=(-1, 0.4, 0.15))),
        (24, dict(pel=(0.0, -0.37, -0.78), spn=(-4, 0, 0), look=(-10, 0, 14), fl=(0.14, 0.64, 0.05, 8, 126, 10))),
        (n, dict(pel=(0.0, -0.38, -0.815), pelr=(90, 0, 5), spn=(0, 0, 0), look=(-6, 0, 32),
                 lh=(0.40, -1.14, 0.045, 0.2, -1, 0.0, -1, -0.2, 0), rh=(-0.52, -0.80, 0.045, -0.3, -1, 0, 1, -0.3, 0),
                 fl=(0.15, 0.64, 0.03, 10, 138, 6), fr=(-0.26, 0.52, 0.03, -26, 138, 6)))]
    return seq(death_base(), keys, f)


# name: (function, frames, loops, upper-body only, weapon shown in verification renders)
ANIMS = {
    "idle": (idle, 60, True, False, "smg"),
    "run": (run, 20, True, False, "smg"),
    "sprint": (sprint, 20, True, False, "pistol"),
    "sprint_rifle": (sprint_both(RIFLE, PORT_ARMS, (-0.8, 0.5, -0.6), (0.7, 0.1, -0.8)), 20, True, False, "smg"),
    "sprint_melee": (sprint_both(KATANA, KATANA_CARRY, (-0.9, 0.4, -0.5), (0.8, 0.2, -0.6)), 20, True, False, "katana"),
    "sprint_hammer": (sprint_both(HAMMER, HAMMER_CARRY, (-0.9, 0.4, -0.5), (0.8, 0.2, -0.6)), 20, True, False, "hammer"),
    "strafe_left": (strafe(1), 18, True, False, "smg"),
    "strafe_right": (strafe(-1), 18, True, False, "smg"),
    "run_back": (run_back, 20, True, False, "smg"),
    "crouch_idle": (crouch_idle, 60, True, False, "smg"),
    "crouch_walk": (crouch_walk, 28, True, False, "smg"),
    "jump": (jump, 20, True, False, "smg"),
    "slide": (slide, 20, True, False, "smg"),
    "roll": (roll, 15, False, False, "smg"),
    "hold_rifle": (hold(RIFLE), 60, True, True, "smg"),
    "hold_pistol": (hold(PISTOL), 60, True, True, "pistol"),
    "hold_melee": (hold(KATANA), 60, True, True, "katana"),
    "fire_rifle": (fire(RIFLE, 0.028, 2.2, 1.5), 4, False, True, "smg"),
    "fire_pistol": (fire(PISTOL, 0.030, 9.0, 1.5), 6, False, True, "pistol"),
    "melee_swing": (melee_swing, 14, False, True, "katana"),
    "hold_hammer": (hold(HAMMER), 60, True, True, "hammer"),
    "hammer_swing": (hammer_swing, 27, False, True, "hammer"),
    "reload": (reload, 45, False, True, "smg"),
    "death_back": (death_back, 30, False, False, None),
    "death_forward": (death_forward, 30, False, False, None),
}


def keyed_bones(rig, upper):
    legs = ("pelvis", "thigh", "calf", "foot", "ball")
    out = [b.name for b in rig.arm.data.bones if b.use_deform
           and not (b.name.startswith(FINGERS + ("thumb",)) and "_01_" not in b.name)]
    return [n for n in out if not (upper and n.startswith(legs))]


# --------------------------------------------------------------------- bake
# While the body tumbles, per-frame arm IK can flip an elbow over. For these actions the arms are
# solved only on the key poses and interpolated as local rotations in between.
FK_ARM_KEYS = {"death_back": (0, 4, 10, 17, 21, 24, 30), "death_forward": (0, 4, 11, 16, 21, 24, 30)}
ARM_BONES = ("clavicle", "upperarm", "lowerarm", "hand", "thumb") + FINGERS


def arm_curves(rig, fn, n, frames):
    keys = {}
    for f in frames:
        rig.solve(fn(f, n))
        for b in keyed_bones(rig, True):
            if b.startswith(ARM_BONES):
                q = rig.basis(b).to_quaternion()
                track = keys.setdefault(b, [])
                if track and track[-1][1].dot(q) < 0:
                    q.negate()
                track.append((f, q))
    return {b: [(f, tuple(q)) for f, q in t] for b, t in keys.items()}


def bake(rig, tag):
    arm = rig.arm
    arm.animation_data_clear()
    ad = arm.animation_data_create()
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
    for name, (fn, n, loop, upper, _) in ANIMS.items():
        act = bpy.data.actions.new("%s_%s" % (tag, name))
        act.use_fake_user = True
        ad.action = act
        bones = keyed_bones(rig, upper)
        prev = {}
        rig.miss, rig.twist = {}, 0
        arms = arm_curves(rig, fn, n, FK_ARM_KEYS[name]) if name in FK_ARM_KEYS else {}
        for f in range(n + 1):
            rig.solve(fn(f % n if loop else f, n))
            for b in bones:
                pb = arm.pose.bones[b]
                loc, q, _s = rig.basis(b).decompose()
                if b in arms:
                    q = Quaternion(spline(arms[b], f)).normalized()
                if b in prev and prev[b].dot(q) < 0:
                    q.negate()
                prev[b] = q
                pb.rotation_quaternion = q
                pb.keyframe_insert("rotation_quaternion", frame=f, group=b)
                if b == "pelvis":
                    pb.location = loc
                    pb.keyframe_insert("location", frame=f, group=b)
        miss = {k: round(v, 3) for k, v in rig.miss.items() if v > 0.004}
        print("BAKED %-6s %-14s frames=%-3d forearm twist=%3.0f  out of reach: %s" % (tag, name, n, rig.twist, miss or "-"))
        slot = ad.action_slot
        ad.action = None
        tr = ad.nla_tracks.new()
        tr.name = name
        st = tr.strips.new(name, 0, act)
        if slot and hasattr(st, "action_slot"):
            st.action_slot = slot
        tr.mute = True
    for pb in arm.pose.bones:
        pb.rotation_quaternion = (1, 0, 0, 0)
        pb.location = (0, 0, 0)


# ------------------------------------------------------------------- export
def read_glb(path):
    data = open(path, "rb").read()
    n = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20:20 + n]), data[20 + n + 8:]


def slim_glb(path, rig):
    """Keep only the channels each animation really keys, then drop the unused buffer data.

    The exporter samples every bone for every animation; a hold pose must not carry leg tracks,
    or it could not be layered over the locomotion.
    """
    g, blob = read_glb(path)
    for a in g["animations"]:
        keep = set(keyed_bones(rig, ANIMS[a["name"]][3]))
        ch = []
        for c in a["channels"]:
            node, p = g["nodes"][c["target"]["node"]]["name"], c["target"]["path"]
            if node in keep and (p == "rotation" or (p == "translation" and node == "pelvis")):
                ch.append(c)
        used = sorted({c["sampler"] for c in ch})
        a["samplers"] = [a["samplers"][i] for i in used]
        for c in ch:
            c["sampler"] = used.index(c["sampler"])
        a["channels"] = ch
    g["animations"].sort(key=lambda a: list(ANIMS).index(a["name"]))
    slots = []                                        # every place that references an accessor
    for a in g["animations"]:
        slots += [(s, k) for s in a["samplers"] for k in ("input", "output")]
    for m in g["meshes"]:
        for pr in m["primitives"]:
            slots += [(pr["attributes"], k) for k in pr["attributes"]] + ([(pr, "indices")] if "indices" in pr else [])
    slots += [(s, "inverseBindMatrices") for s in g["skins"]]
    amap = {i: j for j, i in enumerate(sorted({d[k] for d, k in slots}))}
    for d, k in slots:
        d[k] = amap[d[k]]
    g["accessors"] = [g["accessors"][i] for i in amap]
    views, out, vmap = [], bytearray(), {}
    for acc in g["accessors"]:
        i = acc["bufferView"]
        if i not in vmap:
            v = dict(g["bufferViews"][i])
            o = v.get("byteOffset", 0)
            chunk = blob[o:o + v["byteLength"]]
            v["byteOffset"] = len(out)
            out += chunk + b"\0" * (-len(chunk) % 4)
            vmap[i] = len(views)
            views.append(v)
        acc["bufferView"] = vmap[i]
    assert not g.get("images"), "image buffer views are not handled"
    g["bufferViews"], g["buffers"] = views, [{"byteLength": len(out)}]
    js = json.dumps(g, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(out)))
        fh.write(struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(out), b"BIN\0") + out)


def export(rig, path):
    arm = rig.arm
    keep = arm.location.copy()
    arm.location = (0, 0, 0)
    for o in bpy.context.scene.objects:
        o.select_set(o == arm or o.parent == arm)
    bpy.context.view_layer.objects.active = arm
    for t in arm.animation_data.nla_tracks:
        t.mute = False
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_yup=True, export_apply=False,
                              export_animations=True, export_animation_mode="NLA_TRACKS", export_force_sampling=True,
                              export_optimize_animation_size=False, export_skins=True, export_def_bones=False,
                              export_anim_single_armature=False, export_morph=False,
                              export_vertex_color="ACTIVE", export_all_vertex_colors=False)
    for t in arm.animation_data.nla_tracks:
        t.mute = True
    arm.location = keep
    slim_glb(path, rig)


def main():
    bpy.ops.wm.open_mainfile(filepath=ROOT + "/avatars.blend")
    os.makedirs(OUT_DIR, exist_ok=True)
    sc = bpy.context.scene
    sc.render.fps = FPS
    sc.frame_start, sc.frame_end = 0, 60
    rigs = []
    for obj, tag, out in (("SK_Male", "M", "avatar_male"), ("SK_Female", "F", "avatar_female")):
        rig = Rig(bpy.data.objects[obj])
        bake(rig, tag)
        rigs.append((rig, "%s/%s.glb" % (OUT_DIR, out)))
    bpy.ops.wm.save_as_mainfile(filepath=ROOT + "/avatars_animated.blend", copy=False)
    for rig, path in rigs:
        export(rig, path)
    print("DONE")


if __name__ == "__main__":
    main()
