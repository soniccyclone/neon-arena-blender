"""Turns the arena's coarse primitives into the drawn meshes: UVs, extra vertices where the light changes,
and sun + sky light baked into vertex colours. Never moves a surface: every new vertex lies on an old edge.
"""
import math, random
from mathutils import Vector, noise
from mathutils.bvhtree import BVHTree
import numpy as np

# Direction the sunlight travels (Blender axes): 35 degrees above the horizon, from the south-west.
# In Godot axes (x, z, -y): (0.4096, -0.5736, -0.7094), the arena scene's sun, rotation (-35, -30, 0) deg.
SUN_TRAVEL = Vector((math.cos(math.radians(35)) * 0.5, math.cos(math.radians(35)) * math.sqrt(0.75), -math.sin(math.radians(35))))
TO_SUN = -SUN_TRAVEL
SUN = np.array((1.50, 1.24, 0.90))             # linear; clamped at 1, so sunny ground is close to white
ZENITH, HORIZON = np.array((0.27, 0.33, 0.52)), np.array((0.44, 0.36, 0.40))
BOUNCE = np.array((0.125, 0.115, 0.125))       # light arriving from whatever a sky ray hits
BELOW = np.array((0.15, 0.17, 0.21))           # rays that leave downwards, over the sea
UP = Vector((0, 0, 1))
GOLDEN = math.pi * (3 - math.sqrt(5))


def hemisphere(n, turn=0.0):
    """Cosine-weighted directions around +Z."""
    out = []
    for i in range(n):
        r = math.sqrt((i + 0.5) / n)
        out.append((r * math.cos(i * GOLDEN + turn), r * math.sin(i * GOLDEN + turn), math.sqrt(1 - r * r)))
    return out


class Light:
    def __init__(self, verts, tris):
        self.bvh = BVHTree.FromPolygons(verts, tris)
        self.coarse = hemisphere(14)
        self.fine = [hemisphere(20, t * math.tau / 7) for t in range(7)]
        self.cache = {}

    def sample(self, p, n, face_n, dirs):
        """Linear RGB light at p, and the share of rays that say p is inside something solid."""
        o = p + face_n * 0.012
        t = n.orthogonal().normalized()
        b = n.cross(t)
        total, inside = np.zeros(3), 0
        for x, y, z in dirs:
            d = t * x + b * y + n * z
            if d.dot(face_n) <= 0.01:
                d = d - face_n * (2 * d.dot(face_n) - 0.02)
            hit = self.bvh.ray_cast(o, d, 60.0)
            if hit[0] is None:
                total += HORIZON + (ZENITH - HORIZON) * min(1.0, d.z * 1.6) if d.z > 0 else BELOW
            elif hit[1].dot(d) > 0:
                inside += 1
            else:
                total += BOUNCE
        total /= len(dirs)
        k = n.dot(TO_SUN)
        if k > 0 and self.bvh.ray_cast(o, TO_SUN)[0] is None:
            total = total + SUN * k
        return total, inside / len(dirs)

    def quick(self, p, n, face_n):
        key = (round(p.x, 3), round(p.y, 3), round(p.z, 3), round(n.x, 2), round(n.y, 2), round(n.z, 2))
        if key not in self.cache:
            self.cache[key] = float(np.minimum(self.sample(p, n, face_n, self.coarse)[0], 1.0).mean())
        return self.cache[key]

    def buried(self, p, face_n, dirs):
        o = p + face_n * 0.012
        hit = self.bvh.ray_cast(o, UP)
        if hit[0] is not None and hit[1].z > 0:
            return True
        return self.sample(p, face_n, face_n, dirs)[1] > 0.8


class Mesh:
    """Triangles as (vertex ids, corner normals, face id). Faces keep their original plane."""
    def __init__(self, verts, tris, specs, smooth_deg):
        self.v = [Vector(p) for p in verts]
        self.spec, self.plane = specs, []
        self.t = []
        normals = [(self.v[b] - self.v[a]).cross(self.v[c] - self.v[a]) for a, b, c in tris]
        around = {}
        for i, tri in enumerate(tris):
            for a in tri:
                around.setdefault(a, []).append(i)
        lim = math.cos(math.radians(smooth_deg))
        for i, tri in enumerate(tris):
            fn = normals[i].normalized()
            self.plane.append(fn)
            cn = []
            for a in tri:
                s = Vector((0, 0, 0))
                for j in around[a]:
                    if normals[j].length > 1e-9 and normals[j].normalized().dot(fn) >= lim:
                        s += normals[j]
                cn.append(s.normalized() if s.length > 1e-9 else fn)
            if normals[i].length > 1e-7:
                self.t.append((tuple(tri), tuple(cn), i))

    def edge_len(self, a, b):
        return (self.v[a] - self.v[b]).length

    def split(self, marked):
        """Bisect marked edges, longest first; neighbours follow, so there are no T-junctions."""
        def longest(tri):
            return max(((min(a, b), max(a, b)) for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0]))),
                       key=lambda e: (round(self.edge_len(*e), 5), e))
        grew = True
        while grew:
            grew = False
            for tri, _, _ in self.t:
                es = [(min(a, b), max(a, b)) for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0]))]
                if any(e in marked for e in es):
                    e = longest(tri)
                    if e not in marked:
                        marked.add(e)
                        grew = True
        mid = {}
        for a, b in sorted(marked):
            mid[(a, b)] = len(self.v)
            self.v.append((self.v[a] + self.v[b]) / 2)
        out = []

        def emit(tri, cn, f):
            best = None
            for i in range(3):
                a, b = tri[i], tri[(i + 1) % 3]
                e = (min(a, b), max(a, b))
                if e in mid:
                    k = (round(self.edge_len(a, b), 5), e, i)
                    best = max(best, k) if best else k
            if best is None:
                out.append((tri, cn, f))
                return
            i = best[2]
            m, (a, b, c) = mid[best[1]], (tri[i], tri[(i + 1) % 3], tri[(i + 2) % 3])
            na, nb, nc = cn[i], cn[(i + 1) % 3], cn[(i + 2) % 3]
            nm = (na + nb).normalized()
            emit((a, m, c), (na, nm, nc), f)
            emit((m, b, c), (nm, nb, nc), f)
        for tri, cn, f in self.t:
            emit(tri, cn, f)
        self.t = out

    def refine(self, light, longest, shortest, tolerance, rounds=6):
        """Split over-long edges, then edges across which the light is not close to linear."""
        for _ in range(8):
            m = set()
            for tri, _, _ in self.t:
                for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                    if self.edge_len(a, b) > longest:
                        m.add((min(a, b), max(a, b)))
            if not m:
                break
            self.split(m)
        for _ in range(rounds):
            m, done = set(), set()
            for tri, cn, f in self.t:
                fn = self.plane[f]
                for i in range(3):
                    a, b, na, nb = tri[i], tri[(i + 1) % 3], cn[i], cn[(i + 1) % 3]
                    e = (min(a, b), max(a, b))
                    if e in m or (e, f) in done or self.edge_len(a, b) < shortest * 2:
                        continue
                    done.add((e, f))
                    pa, pb = self.v[a], self.v[b]
                    la, lb = light.quick(pa, na, fn), light.quick(pb, nb, fn)
                    # two probes: one midpoint alone can miss a narrow shadow
                    if any(abs(light.quick(pa.lerp(pb, k), na.lerp(nb, k).normalized(), fn) - (la + (lb - la) * k)) > tolerance
                           for k in (0.5, 0.25)):
                        m.add(e)
            if not m:
                break
            self.split(m)

    def cut_materials(self, pick):
        """Re-cut the borders between materials: pick(point, spec) gives a spec for a point; pick(None, spec) says whether spec is left alone."""
        label = pick
        for _ in range(8):  # first split edges that jump over a narrow strip of another material, or cross a border far apart
            m = set()
            for tri, _, f in self.t:
                s = self.spec[f]
                if pick(None, s):
                    continue
                for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                    if self.edge_len(a, b) < 1.0:
                        continue
                    seen = [label(self.v[a].lerp(self.v[b], 0.02 + 0.96 * k / 8), s) for k in range(9)]
                    changes = sum(p is not q for p, q in zip(seen, seen[1:]))
                    if changes > 1 or (changes and self.edge_len(a, b) > 2.2):
                        m.add((min(a, b), max(a, b)))
            if not m:
                break
            self.split(m)
        cuts, out, spec = {}, [], self.spec
        planes, new_spec = self.plane, list(spec)

        def face(f, s):
            planes.append(planes[f])
            new_spec.append(s)
            return len(planes) - 1

        def crossing(a, b, s):
            e = (min(a, b), max(a, b))
            if e not in cuts:
                p, q = self.v[e[0]].copy(), self.v[e[1]].copy()
                lp = label(p, s)
                for _ in range(18):
                    m = (p + q) / 2
                    if label(m, s) is lp:
                        p = m
                    else:
                        q = m
                cuts[e] = len(self.v)
                self.v.append((p + q) / 2)
            return cuts[e]

        for tri, cn, f in self.t:
            s = spec[f]
            if pick(None, s):  # fixed material (building floors)
                out.append((tri, cn, f))
                continue
            c = (self.v[tri[0]] + self.v[tri[1]] + self.v[tri[2]]) / 3
            # corners on an outline are ambiguous, so classify a hair towards the middle
            lab = [label(self.v[a].lerp(c, 0.004), s) for a in tri]
            cut = [i for i in range(3) if lab[i] is not lab[(i + 1) % 3]]
            if not cut:
                out.append((tri, cn, face(f, lab[0])))
            elif len(cut) == 2:
                i = next(i for i in range(3) if i in cut and (i + 2) % 3 in cut)  # the odd corner
                a, b, d = tri[i], tri[(i + 1) % 3], tri[(i + 2) % 3]
                na, nb, nd = cn[i], cn[(i + 1) % 3], cn[(i + 2) % 3]
                x, y = crossing(a, b, s), crossing(d, a, s)
                nx, ny = (na + nb).normalized(), (na + nd).normalized()
                fa, fb = face(f, lab[i]), face(f, lab[(i + 1) % 3])
                out += [((a, x, y), (na, nx, ny), fa), ((x, b, d), (nx, nb, nd), fb), ((x, d, y), (nx, nd, ny), fb)]
            else:  # three materials meet
                xs = [crossing(tri[i], tri[(i + 1) % 3], s) for i in range(3)]
                m = len(self.v)
                self.v.append(c)
                n0 = (cn[0] + cn[1] + cn[2]).normalized()
                for i in range(3):
                    fi = face(f, lab[i])
                    out += [((tri[i], xs[i], m), (cn[i], n0, n0), fi), ((tri[i], m, xs[(i + 2) % 3]), (cn[i], n0, n0), fi)]
        self.t, self.spec = out, new_spec

    def drop(self, test):
        self.t = [t for t in self.t if not test(t)]

    def drop_hidden(self, light, floor_z=None):
        dirs = hemisphere(12)
        bary = ((0.34, 0.33, 0.33), (0.9, 0.05, 0.05), (0.05, 0.9, 0.05), (0.05, 0.05, 0.9), (0.48, 0.48, 0.04), (0.48, 0.04, 0.48), (0.04, 0.48, 0.48))

        def hidden(t):
            a, b, c = (self.v[i] for i in t[0])
            if floor_z is not None and max(a.z, b.z, c.z) < floor_z:
                return True
            return all(light.buried(a * x + b * y + c * z, self.plane[t[2]], dirs) for x, y, z in bary)
        self.drop(hidden)

    def bake(self, light):
        """Least-squares vertex colours: the values whose interpolation best fits samples over the triangles."""
        ids, corner = {}, []
        for tri, cn, _ in self.t:
            corner.append([ids.setdefault((a, round(n.x, 2), round(n.y, 2), round(n.z, 2)), len(ids)) for a, n in zip(tri, cn)])
        rows, bar, val = [], [], []
        k = 0
        for (tri, cn, f), cid in zip(self.t, corner):
            a, b, c = (self.v[i] for i in tri)
            area = (b - a).cross(c - a).length / 2
            n = max(3, min(12, math.ceil(area / 0.12)))
            got = []
            for i in range(n):
                u, w = (0.5 + (i + 1) * 0.7548776662) % 1, (0.5 + (i + 1) * 0.5698402910) % 1
                if u + w > 1:
                    u, w = 1 - u, 1 - w
                x = 1 - u - w
                nn = (cn[0] * x + cn[1] * u + cn[2] * w).normalized()
                lum, ins = light.sample(a * x + b * u + c * w, nn, self.plane[f], light.fine[k % 7])
                k += 1
                got.append((lum, ins, (x, u, w)))
            open_ones = [g for g in got if g[1] < 0.5] or got  # ignore the buried part of a triangle
            for lum, _, bc in open_ones:
                rows.append(cid)
                bar.append([*bc, area / len(open_ones)])
                val.append(np.minimum(lum, 1.0))
        R, B, S = np.array(rows), np.array(bar), np.array(val)
        W, B = B[:, 3:4], B[:, :3]
        n = len(ids)

        def gather(x):  # transpose of the interpolation, weighted
            out = np.zeros((n, 3))
            for j in range(3):
                np.add.at(out, R[:, j], x * B[:, j:j + 1] * W)
            return out
        mass = gather(np.ones((len(R), 3))) + 1e-9
        mean = gather(S) / mass
        reg = 0.12 * mass
        A = lambda x: gather(sum(x[R[:, j]] * B[:, j:j + 1] for j in range(3))) + reg * x
        x = mean.copy()
        r = gather(S) + reg * mean - A(x)
        z = r / mass
        p, rz = z.copy(), (r * z).sum(0)
        for _ in range(40):
            q = A(p)
            al = rz / np.maximum((p * q).sum(0), 1e-20)
            x, r = x + al * p, r - al * q
            z = r / mass
            new = (r * z).sum(0)
            p, rz = z + new / np.maximum(rz, 1e-20) * p, new
        return np.clip(x, 0.02, 1.0)[np.array(corner)]  # (triangles, 3 corners, rgb)


# ------------------------------------------------------------------ UVs
def frame(n):
    """Horizontal and up-slope axes of a plane; plain X/Y for ground."""
    if abs(n.z) > 0.985:
        return Vector((1, 0, 0)), Vector((0, 1, 0))
    u = UP.cross(n).normalized()
    return u, n.cross(u)


def dominant(n):
    a = max(range(3), key=lambda i: abs(n[i]))
    return (Vector((0, 1, 0)), UP) if a == 0 else (Vector((1, 0, 0)), UP) if a == 1 else (Vector((1, 0, 0)), Vector((0, 1, 0)))


def uv_of(p, n, spec, extent, centre):
    """extent = (lo, hi) box of the primitive face the point came from."""
    mode, size = spec.uv, spec.metres
    if mode[0] == "box":
        u, v = dominant(n)
        return p.dot(u) / size, p.dot(v) / size
    if mode[0] == "cyl" and abs(n.z) < 0.8:  # (cx, cy, repeats around, z0, metres per V)
        _, cx, cy, reps, z0, vm = mode
        mid = math.atan2(centre.y - cy, centre.x - cx)
        d = (math.atan2(p.y - cy, p.x - cx) - mid + math.pi) % math.tau - math.pi
        return (mid + d) / math.tau * reps, (p.z - z0) / vm
    u, v = frame(n)
    a, b = p.dot(u), p.dot(v)
    (lu, lv), (hu, hv) = extent
    if mode[0] == "fit":       # one picture per face
        return (a - lu) / (hu - lu), (b - lv) / (hv - lv)
    if mode[0] == "vfit" and abs(n.z) < 0.5:  # whole height once, whole repeats along
        reps = max(1, round((hu - lu) / size))
        return (a - lu) / (hu - lu) * reps, (b - lv) / (hv - lv)
    if mode[0] == "grain" and hv - lv > (hu - lu) * 1.2:  # boards run along the longer side
        a, b = b, a
    return a / size, b / size
