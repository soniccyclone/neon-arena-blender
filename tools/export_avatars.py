"""Exports each avatar (armature + its meshes) at the origin as .glb and .fbx."""
import bpy, os
from pathlib import Path
OUT = str(Path(__file__).resolve().parent.parent / "exports")  # __file__ is set by tools/call.py
win = bpy.context.window or bpy.context.window_manager.windows[0]
area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
ctx = dict(window=win, area=area, region=next(r for r in area.regions if r.type == "WINDOW"))
for arm in [o for o in bpy.data.objects if o.type == "ARMATURE"]:
    for pb in arm.pose.bones:
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (0, 0, 0)
    keep = arm.location.copy()
    arm.location = (0, 0, 0)
    bpy.context.view_layer.update()
    with bpy.context.temp_override(**ctx):
        bpy.ops.object.select_all(action="DESELECT")
        arm.select_set(True)
        for c in arm.children:
            c.select_set(True)
        bpy.context.view_layer.objects.active = arm
        name = arm.name.replace("SK_", "Avatar_")
        bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, name + ".glb"), use_selection=True,
                                  export_format="GLB", export_yup=True, export_animations=False)
        try:
            bpy.ops.export_scene.fbx(filepath=os.path.join(OUT, name + ".fbx"), use_selection=True,
                                     object_types={"ARMATURE", "MESH"}, add_leaf_bones=False,
                                     bake_anim=False, mesh_smooth_type="EDGE")
        except Exception as ex:
            print("FBX failed:", ex)
        bpy.ops.object.select_all(action="DESELECT")
    arm.location = keep
bpy.ops.wm.save_mainfile()
print(sorted(os.listdir(OUT)))
