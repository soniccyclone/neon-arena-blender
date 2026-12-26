import bpy, bmesh, math, random
from mathutils import Vector

random.seed(7)
scene = bpy.context.scene

# Remove only the stock startup objects.
for n in ("Cube", "Light", "Camera"):
    o = bpy.data.objects.get(n)
    if o:
        bpy.data.objects.remove(o, do_unlink=True)


def material(name, rgb, rough=0.8, emit=0.0):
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
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*rgb, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emit
    return m


M = {
    "rock": material("Rock", (0.33, 0.31, 0.29)),
    "rock_dark": material("Rock Dark", (0.20, 0.19, 0.19)),
    "grass": material("Grass", (0.27, 0.48, 0.18)),
    "sea": material("Sea", (0.05, 0.30, 0.45), rough=0.25),
    "white": material("Paint White", (0.92, 0.90, 0.85)),
    "red": material("Paint Red", (0.72, 0.08, 0.06)),
    "stone": material("Stone", (0.55, 0.53, 0.50)),
    "dark": material("Dark", (0.04, 0.04, 0.05)),
    "metal": material("Metal", (0.10, 0.10, 0.11), rough=0.4),
    "lamp": material("Lamp Glass", (1.0, 0.82, 0.35), rough=0.2, emit=6.0),
    "roof": material("House Roof", (0.45, 0.16, 0.10)),
}


def collection(name):
    c = bpy.data.collections.get(name)
    if c:
        for o in list(c.objects):
            bpy.data.objects.remove(o, do_unlink=True)
    else:
        c = bpy.data.collections.new(name)
        scene.collection.children.link(c)
    return c


def add(name, bm, coll, mats, loc=(0, 0, 0), rot_z=0.0):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for m in mats:
        me.materials.append(m)
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    ob.rotation_euler.z = rot_z
    coll.objects.link(ob)
    return ob


def frustum(name, coll, mat, r1, r2, depth, z, segs=10, loc=(0, 0), caps=True):
    """Tapered cylinder whose base sits at height z."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=caps, cap_tris=False, segments=segs, radius1=r1, radius2=r2, depth=depth)
    return add(name, bm, coll, [mat], (loc[0], loc[1], z + depth / 2))


def box(name, coll, mat, size, loc, rot_z=0.0):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * size[0], v.co.y * size[1], v.co.z * size[2]))
    return add(name, bm, coll, [mat], loc, rot_z)


def rock(name, coll, mat, radius, loc, squash=0.7, subdiv=1, jitter=0.25):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=subdiv, radius=radius)
    for v in bm.verts:
        v.co += v.normal * random.uniform(-jitter, jitter) * radius
        v.co.z *= squash
    return add(name, bm, coll, [mat], loc, random.uniform(0, math.tau))


# ---------------------------------------------------------------- sea
env = collection("Environment")
bm = bmesh.new()
bmesh.ops.create_grid(bm, x_segments=26, y_segments=26, size=40)
for v in bm.verts:
    v.co.z = random.uniform(-0.09, 0.09)
bmesh.ops.triangulate(bm, faces=bm.faces[:])
add("Sea", bm, env, [M["sea"]])

# ------------------------------------------------------------- island
isl = collection("Island")
PLATEAU = 2.4
bm = bmesh.new()
bmesh.ops.create_icosphere(bm, subdivisions=3, radius=1.0)
for v in bm.verts:
    n = v.co.normalized()
    v.co = Vector((n.x * 6.0, n.y * 5.0, n.z * 3.0))
    v.co += n * random.uniform(-0.45, 0.45)
    v.co.x += random.uniform(-0.2, 0.2)
    v.co.y += random.uniform(-0.2, 0.2)
    if v.co.z > PLATEAU:
        v.co.z = PLATEAU + random.uniform(-0.05, 0.05)
bm.normal_update()
for f in bm.faces:
    c = f.calc_center_median()
    if f.normal.z > 0.8 and c.z > PLATEAU - 0.4:
        f.material_index = 1
    elif c.z < 0.5 or random.random() < 0.2:
        f.material_index = 2
add("Island", bm, isl, [M["rock"], M["grass"], M["rock_dark"]])

for i in range(11):
    a = random.uniform(0, math.tau)
    d = random.uniform(0.9, 1.35)
    r = random.uniform(0.35, 1.1)
    rock("Rock.%02d" % i, isl, M["rock"] if i % 3 else M["rock_dark"], r,
         (math.cos(a) * 6.0 * d, math.sin(a) * 5.0 * d, random.uniform(-0.1, 0.2)))
for i, (x, y, r) in enumerate([(2.6, -1.6, 0.35), (-2.9, 1.2, 0.3), (0.9, 2.3, 0.25)]):
    rock("Boulder.%02d" % i, isl, M["rock_dark"], r, (x, y, PLATEAU + r * 0.3))

# --------------------------------------------------------- lighthouse
lh = collection("Lighthouse")
LX, LY = -0.9, 0.0
at = (LX, LY)
z = PLATEAU - 0.15
frustum("Plinth", lh, M["stone"], 1.35, 1.25, 0.5, z, 10, at)
z += 0.5

BANDS, H, R0, R1 = 5, 5.0, 1.05, 0.62
for i in range(BANDS):
    ra = R0 + (R1 - R0) * i / BANDS
    rb = R0 + (R1 - R0) * (i + 1) / BANDS
    frustum("Tower.Band.%d" % i, lh, M["red"] if i % 2 else M["white"], ra, rb, H / BANDS, z + i * H / BANDS, 10, at)
tower_base = z
z += H

frustum("Corbel", lh, M["stone"], R1, 0.95, 0.3, z, 10, at)
z += 0.3
frustum("Gallery", lh, M["metal"], 1.0, 1.0, 0.12, z, 10, at)
z += 0.12
for i in range(10):
    a = i * math.tau / 10
    frustum("Rail.Post.%d" % i, lh, M["metal"], 0.025, 0.025, 0.42, z, 4,
            (LX + math.cos(a) * 0.93, LY + math.sin(a) * 0.93))
frustum("Rail.Top", lh, M["metal"], 0.95, 0.95, 0.05, z + 0.40, 10, at)
frustum("Lantern.Base", lh, M["white"], 0.55, 0.55, 0.2, z, 8, at)
z += 0.2
lantern_z = z + 0.4
frustum("Lantern.Glass", lh, M["lamp"], 0.48, 0.48, 0.8, z, 8, at)
for i in range(8):
    a = i * math.tau / 8
    frustum("Lantern.Mullion.%d" % i, lh, M["metal"], 0.03, 0.03, 0.8, z, 4,
            (LX + math.cos(a) * 0.49, LY + math.sin(a) * 0.49))
z += 0.8
frustum("Lantern.Eave", lh, M["red"], 0.68, 0.68, 0.08, z, 8, at)
z += 0.08
frustum("Lantern.Roof", lh, M["red"], 0.66, 0.06, 0.6, z, 8, at)
z += 0.6
rock("Finial", lh, M["metal"], 0.1, (LX, LY, z + 0.05), squash=1.0, jitter=0.0)

# Door and windows face the camera side (-Y, slightly +X).
def on_tower(name, mat, size, height, angle):
    t = (height - tower_base) / H
    r = R0 + (R1 - R0) * t
    return box(name, lh, mat, size,
               (LX + math.cos(angle) * r, LY + math.sin(angle) * r, height), angle)

door_a = math.radians(-60)
on_tower("Door", M["dark"], (0.16, 0.5, 0.95), tower_base + 0.45, door_a)
on_tower("Door.Step", M["stone"], (0.5, 0.8, 0.15), tower_base - 0.05, door_a)
on_tower("Window.0", M["dark"], (0.12, 0.26, 0.42), tower_base + 2.4, math.radians(-30))
on_tower("Window.1", M["dark"], (0.12, 0.24, 0.38), tower_base + 3.9, math.radians(-85))

# ------------------------------------------------------ keeper's house
hx, hy, hz = 2.0, 0.5, PLATEAU - 0.1
W, D, WALL, ROOF = 1.7, 1.3, 0.95, 0.65
box("House.Walls", lh, M["white"], (W, D, WALL), (hx, hy, hz + WALL / 2))
bm = bmesh.new()
o = 0.12
vs = [bm.verts.new(p) for p in [
    (-W / 2 - o, -D / 2 - o, 0), (W / 2 + o, -D / 2 - o, 0), (W / 2 + o, D / 2 + o, 0), (-W / 2 - o, D / 2 + o, 0),
    (-W / 2 - o, 0, ROOF), (W / 2 + o, 0, ROOF)]]
for idx in [(0, 1, 5, 4), (2, 3, 4, 5), (3, 0, 4), (1, 2, 5), (3, 2, 1, 0)]:
    bm.faces.new([vs[i] for i in idx])
bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
add("House.Roof", bm, lh, [M["roof"]], (hx, hy, hz + WALL))
box("House.Chimney", lh, M["stone"], (0.22, 0.22, 0.6), (hx + 0.5, hy + 0.25, hz + WALL + 0.45))
box("House.Door", lh, M["dark"], (0.32, 0.06, 0.6), (hx - 0.35, hy - D / 2, hz + 0.3))
box("House.Window", lh, M["lamp"], (0.34, 0.06, 0.3), (hx + 0.35, hy - D / 2, hz + 0.55))

# ------------------------------------------------- lights, camera, sky
sun_d = bpy.data.lights.new("Sun", "SUN")
sun_d.energy = 3.5
sun_d.color = (1.0, 0.93, 0.82)
sun = bpy.data.objects.new("Sun", sun_d)
sun.rotation_euler = (math.radians(55), 0, math.radians(35))
env.objects.link(sun)

lamp_d = bpy.data.lights.new("Lantern Light", "POINT")
lamp_d.energy = 400
lamp_d.color = (1.0, 0.8, 0.4)
lamp = bpy.data.objects.new("Lantern Light", lamp_d)
lamp.location = (LX, LY, lantern_z)
lh.objects.link(lamp)

cam_d = bpy.data.cameras.new("Camera")
cam_d.lens = 36
cam = bpy.data.objects.new("Camera", cam_d)
cam.location = (16.0, -20.0, 8.5)
target = Vector((0.3, 0.0, 3.4))
cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
env.objects.link(cam)
scene.camera = cam

world = scene.world or bpy.data.worlds.new("World")
scene.world = world
sky = (0.45, 0.68, 0.90)
world.color = sky
if world.node_tree:
    bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
    if bg:
        bg.inputs["Color"].default_value = (*sky, 1.0)
        bg.inputs["Strength"].default_value = 1.0

print("built", len(bpy.data.objects), "objects; lighthouse top z =", round(z, 2))
