#!/bin/sh
# shot.sh NAME "cam x,y,z" "target x,y,z" [lens]  -> renders/NAME.png
cd "$(dirname "$0")/.." || exit 1
cam=$(mktemp --suffix=.py)
cat > "$cam" <<PY
import bpy
from mathutils import Vector
cam = bpy.data.objects["Camera"]
cam.location = ($2)
cam.data.lens = ${4:-50}
cam.rotation_euler = (Vector(($3)) - cam.location).to_track_quat("-Z", "Y").to_euler()
PY
.venv/bin/python tools/call.py execute_blender_code "{\"code\":\"@$cam\"}" | grep -E 'isError: True|Error|error'
rm -f "$cam"
# The server renders into Blender's temp folder and reports the real path.
f=$(.venv/bin/python tools/call.py render_viewport_to_path "{\"output_path\":\"$PWD/renders/$1.png\"}" | grep filepath | sed 's/.*: "\(.*\)".*/\1/')
cp "$f" "renders/$1.png" && echo "renders/$1.png"
