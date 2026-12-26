#!/bin/sh
# shot.sh NAME "cam x,y,z" "target x,y,z" [lens]  -> renders/NAME.png
cd /home/nathan/code-stuff/blender-mcp
cat > /tmp/claude-1000/s/341134290091/scratchpad/cam.py <<PY
import bpy
from mathutils import Vector
cam = bpy.data.objects["Camera"]
cam.location = ($2)
cam.data.lens = ${4:-50}
cam.rotation_euler = (Vector(($3)) - cam.location).to_track_quat("-Z", "Y").to_euler()
PY
.venv/bin/python tools/call.py execute_blender_code '{"code":"@/tmp/claude-1000/s/341134290091/scratchpad/cam.py"}' | grep -E 'isError: True|Error|error' 
f=$(.venv/bin/python tools/call.py render_viewport_to_path "{\"output_path\":\"/home/nathan/code-stuff/blender-mcp/renders/$1.png\"}" | grep filepath | sed 's/.*: "\(.*\)".*/\1/')
cp "$f" renders/$1.png && echo "renders/$1.png"
