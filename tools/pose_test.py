"""Puts SK_Male into an aiming/stepping pose to eyeball skin weights. Run reset_pose.py to undo."""
import bpy, math
arm = bpy.data.objects["SK_Male"]
R = math.radians
pose = {
    "upperarm_r": (0, 0, R(65)), "lowerarm_r": (0, 0, R(75)), "hand_r": (0, 0, R(-10)),
    "upperarm_l": (0, 0, R(-80)), "lowerarm_l": (0, 0, R(-35)),
    "clavicle_r": (0, 0, R(10)), "clavicle_l": (0, 0, R(-10)),
    "thigh_l": (R(65), 0, 0), "calf_l": (R(-85), 0, 0), "foot_l": (R(-15), 0, 0),
    "thigh_r": (R(-15), 0, 0), "calf_r": (R(-20), 0, 0), "ball_r": (R(-25), 0, 0),
    "spine_01": (R(8), R(8), 0), "spine_02": (0, R(10), 0), "spine_03": (0, R(8), 0),
    "neck_01": (0, R(-10), 0), "head": (R(-8), R(-15), 0),
}
for side in "lr":
    for f in ("index", "middle", "ring", "pinky"):
        for i in (1, 2, 3):
            pose["%s_%02d_%s" % (f, i, side)] = (R(-55 if i < 3 else -35), 0, 0)
    pose["thumb_02_" + side] = (R(-25), 0, 0)
    pose["thumb_03_" + side] = (R(-30), 0, 0)
pose["index_01_r"] = (R(-15), 0, 0); pose["index_02_r"] = (R(-25), 0, 0)
for pb in arm.pose.bones:
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = pose.get(pb.name, (0, 0, 0))
print("posed")
