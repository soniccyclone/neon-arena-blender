"""Research for ticket #79 of the game: the solid geometry of a map as the separate pieces its script builds it from, before they are joined into meshes.

    blender -b --python-exit-code 1 --python tools/blocks_dump.py -- --out=FOLDER [arena] [rooftops]

Runs scenes/<map>.py as far as the point where the pieces are complete, without the checks, the light, the export and the pictures, and listens to
`Group.add`, which every piece goes through once. Changes nothing of the maps. Prints how many pieces are convex, of which kind, and what is
left, and writes FOLDER/<map>_blocks.json, for the tools/blocks_*.gd of the game repo:
    pieces: [{group, by, kind, points, triangles, lid}]     by: the function of the map script; kind: box, prism, hull; points: x, y, z in Godot's
                                            axes, metres; triangles: the ones of today's mesh, as numbers of points, in Godot's winding; lid:
                                            triangles of the mesh that belong to it besides, as x, y, z of their corners
    rest:   {group: [x, y, z, ...]}         triangles of what is not convex, in Godot's winding
"""
import collections, json, math, sys
from pathlib import Path
import bmesh, bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parent.parent
STOP = {"arena": "\n# ------------------------------------------------------------------ empties", "rooftops": "\n# ------------------------------------------------------------------ empties"}
EXACT = 0.001    # a corner this far out of a face, metres, still counts as convex
HELPERS = ("add", "add_bm", "solid", "box", "cbox", "frustum", "drum", "seg", "listen")


def triangles(verts, faces):
    """As the export makes them: the same call as for the bodies of the maps."""
    me = bpy.data.meshes.new("piece")
    me.from_pydata(verts, [], faces)
    me.update()
    me.calc_loop_triangles()
    out = [tuple(t.vertices) for t in me.loop_triangles]
    bpy.data.meshes.remove(me)
    return out


def look_at(verts, tris):
    """(kind, how far the worst corner stands out of a face)"""
    v = [Vector(p) for p in verts]
    planes = []
    for a, b, c in tris:
        n = (v[b] - v[a]).cross(v[c] - v[a])
        if n.length > 1e-9:
            planes.append((n.normalized(), v[a]))
    out = max((n.dot(p - at) for n, at in planes for p in v), default=0.0)
    if max(abs(planes[0][0].dot(p - planes[0][1])) for p in v) < EXACT:
        return "flat", out
    if out > EXACT:
        return "other", out
    levels = {round(p.z, 4) for p in v}
    rings = [sorted((round(p.x, 4), round(p.y, 4)) for p in v if round(p.z, 4) == h) for h in levels]
    if len(levels) == 2 and rings[0] == rings[1]:
        if len(v) == 8:
            ring = [p for p in v if round(p.z, 4) == min(levels)]
            far = sorted(ring[1:], key=lambda p: (p - ring[0]).length)
            if abs((far[0] - ring[0]).dot(far[1] - ring[0])) < 1e-4 and (far[0] + far[1] - ring[0] - far[2]).length < 1e-3:
                return "box", out
        return "prism", out
    return "hull", out


def run(name, folder):
    source = (ROOT / "scenes" / (name + ".py")).read_text()
    end = source.index(STOP[name])
    scope = {"__name__": "map", "__file__": str(ROOT / "scenes" / (name + ".py"))}
    start = source.index("GROUPS = {}")
    exec(compile(source[:start], name + ".py", "exec"), scope)
    heard = []
    plain = scope["Group"].add

    def listen(self, verts, faces, mats):
        frame, by = sys._getframe(1), "?"
        while frame:
            if frame.f_code.co_name not in HELPERS:
                by = frame.f_code.co_name
                break
            frame = frame.f_back
        heard.append((self, by, [tuple(p) for p in verts], [list(f) for f in faces]))
        plain(self, verts, faces, mats)

    scope["Group"].add = listen
    # The same line numbers as in the file, should something go wrong.
    exec(compile("\n" * source[:start].count("\n") + source[start:end], name + ".py", "exec"), scope)
    names = {id(g): n for n, g in scope["GROUPS"].items()}
    godot = lambda p: [round(p[0], 5), round(p[2], 5), round(-p[1], 5)]
    pieces, rest = [], collections.defaultdict(list)
    kinds, by_group, left, total = collections.Counter(), collections.defaultdict(collections.Counter), collections.defaultdict(lambda: [0, 0, 0.0]), 0
    lid = []
    for group, by, verts, faces in heard:
        g = names[id(group)]
        solid = g.endswith("-col") or g.endswith("-colonly") or g == "Below"
        if not solid:
            continue
        tris = triangles(verts, faces)
        total += len(tris)
        kind, out = look_at(verts, tris)
        short = g.removesuffix("-colonly").removesuffix("-col")
        if by == "roof" and kind == "flat":
            # `roof` makes the top, then the band under it, open at the top: together they are one block.
            kinds["lid of a roof, part of the next block"] += 1
            lid = [c for t in tris for i in reversed(t) for c in godot(verts[i])]
            continue
        if kind in ("flat", "other"):
            entry = left[(short, by, kind)]
            entry[0] += 1
            entry[1] += len(tris)
            entry[2] = max(entry[2], out)
            for t in tris:
                rest[short] += [c for i in reversed(t) for c in godot(verts[i])]
            continue
        kinds[kind] += 1
        by_group[short][kind] += 1
        pieces.append({"group": short, "by": by, "kind": kind, "points": [c for p in verts for c in godot(p)],
                       "triangles": [i for t in tris for i in reversed(t)], "lid": lid})
        lid = []
    print("\n=== %s: %d solid triangles today, %d convex pieces %s" % (name, total, len(pieces), dict(kinds)))
    for g, c in sorted(by_group.items()):
        print("    %-12s %4d  %s" % (g, sum(c.values()), dict(c)))
    print("  not convex:")
    for (g, by, kind), (count, tris, out) in sorted(left.items()):
        print("    %-12s %-18s %-6s %3d pieces, %5d triangles, a corner up to %.3f m out of a face" % (g, by, kind, count, tris, out))
    corners = collections.Counter(len(p["points"]) // 3 for p in pieces)
    print("  corners per piece:", dict(sorted(corners.items())))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (name + "_blocks.json")).write_text(json.dumps({"pieces": pieces, "rest": rest}))


args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
out = next((Path(a[6:]) for a in args if a.startswith("--out=")), None)
if out is None:
    sys.exit("where to? --out=FOLDER")
for name in [a for a in args if not a.startswith("--")] or list(STOP):
    run(name, out)
