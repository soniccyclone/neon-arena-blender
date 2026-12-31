"""Draws strips of a sprint as the game's animation tree makes it, frame by frame, without opening the game.

    (game repo)  tools/heavy.sh godot --headless --path . tools/pose_dump.tscn -- --out=/tmp/poses.json
    (this repo)  blender -b --python-exit-code 1 --python scenes/sprint_strip.py -- /tmp/poses.json renders/anim_sprint.png \
                     cycle_smg:side cycle_smg:front [take:view[:first:last[:count]]] ...

One row per `take:view` (view = side, front, back or quarter), by default eight frames over one cycle. Reads
scenes/avatars_animated.blend and the weapons of the game, saves only the picture.
"""
import bpy, json, math, sys
from pathlib import Path
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from avatar_anims import ROOT, game_dir

C = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))     # Godot space (forward -Z) -> Blender (forward +Y)
VIEWS = {"side": 90, "front": 180, "back": 0, "quarter": 145}             # heading of the runner, 90 = to the right
CYCLE = 0.6667 / 1.5 * 60                                                 # frames of the dump
STEP_X, STEP_Z = 1.75, 2.25


def mat4(m):
    return Matrix((m[0:4], m[4:8], m[8:12], (0, 0, 0, 1)))


def freeze(objs, place):
    """Copies of the evaluated meshes, moved by `place`."""
    dg = bpy.context.evaluated_depsgraph_get()
    for o in objs:
        e = o.evaluated_get(dg)
        me = bpy.data.meshes.new_from_object(e, depsgraph=dg)
        n = bpy.data.objects.new("still", me)
        n.matrix_world = place @ e.matrix_world
        bpy.context.scene.collection.objects.link(n)


def main():
    path, out, *rows = sys.argv[sys.argv.index("--") + 1:]
    takes = {t["name"]: t for t in json.load(open(path))}
    bpy.ops.wm.open_mainfile(filepath=ROOT + "/avatars_animated.blend")
    sc = bpy.context.scene
    for m in bpy.data.materials:                       # lighter than in the game, so that limbs can be told apart
        if m.name.startswith(("M_Suit", "M_Armor")):
            m.diffuse_color = (0.16, 0.17, 0.20, 1) if m.name.startswith("M_Suit") else (0.42, 0.44, 0.48, 1)
    guns = {}
    for t in takes.values():
        if t["weapon"] not in guns:
            old = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=str(game_dir() / "assets/weapons" / (t["weapon"] + ".glb")))
            guns[t["weapon"]] = [(o, o.matrix_world.copy()) for o in set(bpy.data.objects) - old if o.type == "MESH"]
    arms = {"male": bpy.data.objects["SK_Male"], "female": bpy.data.objects["SK_Female"]}
    for a in arms.values():
        a.animation_data_clear()
        a.matrix_world = Matrix.Identity(4)
    shown = list(bpy.data.objects)
    widest = 0
    for r, row in enumerate(rows):
        take, view, *span = row.split(":")
        first, last = (float(v) for v in span[:2]) if len(span) > 1 else (0, CYCLE)
        count = int(span[2]) if len(span) > 2 else 8
        widest = max(widest, count)
        t = takes[take]
        arm = arms[t["avatar"]]
        rest = {b.name: b.matrix_local for b in arm.data.bones}
        for i in range(count):
            f = t["frames"][min(len(t["frames"]) - 1, round(first + (last - first) * i / count))]
            pose = {n: C @ mat4(m) for n, m in f["bones"].items()}
            for pb in arm.pose.bones:
                par = pb.parent.name if pb.parent else None
                local = rest[par].inverted() @ rest[pb.name] if par else rest[pb.name]
                pb.matrix_basis = ((pose[par] if par else Matrix.Identity(4)) @ local).inverted() @ pose[pb.name]
            for o, own in guns[t["weapon"]]:
                o.matrix_world = C @ mat4(f["weapon"]) @ C.inverted() @ own
            bpy.context.view_layer.update()
            place = Matrix.Translation((i * STEP_X, 0, -r * STEP_Z)) @ Matrix.Rotation(math.radians(-VIEWS[view]), 4, "Z")
            freeze([o for o in arm.children_recursive if o.type == "MESH"] + [o for o, _ in guns[t["weapon"]]], place)
        bpy.ops.mesh.primitive_plane_add(size=1, location=((count - 1) * STEP_X / 2, 0, -r * STEP_Z - 0.01))
        bpy.context.object.scale = (count * STEP_X, 1.0, 1)
        bpy.context.object.dimensions = (count * STEP_X, 1.0, 0)
    for o in shown:
        o.hide_render = True
    cam = bpy.data.objects.new("strip_cam", bpy.data.cameras.new("strip_cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"
    width, height = widest * STEP_X, len(rows) * STEP_Z
    cam.data.ortho_scale = max(width, height)
    cam.location = ((widest - 1) * STEP_X / 2, -30, 1.0 - (len(rows) - 1) * STEP_Z / 2 + 0.7)
    cam.rotation_euler = (math.radians(88.7), 0, 0)
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.light = "STUDIO"
    sc.display.shading.color_type = "MATERIAL"
    sc.display.shading.background_type = "VIEWPORT"
    sc.display.shading.background_color = (0.30, 0.34, 0.40)
    sc.display.shading.show_cavity = True
    sc.display.shading.show_object_outline = True
    sc.render.resolution_x, sc.render.resolution_y = int(width * 150), int(height * 150)
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = False
    sc.render.dither_intensity = 0.0                   # its noise would make the file ten times as big
    sc.render.image_settings.file_format = "PNG"
    sc.render.filepath = str(Path(out).resolve())
    bpy.ops.render.render(write_still=True)


main()
