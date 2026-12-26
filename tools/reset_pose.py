import bpy
for arm in (o for o in bpy.data.objects if o.type == "ARMATURE"):
    for pb in arm.pose.bones:
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (0, 0, 0)
        pb.location = (0, 0, 0)
print("reset")
