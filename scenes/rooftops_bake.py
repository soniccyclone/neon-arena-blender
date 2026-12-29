"""Night light for the rooftop map: the sky, the glow of the city from below, a weak moon and the lamps on the roofs, all baked into vertex
colours with the machinery of arena_bake.py. Nothing here costs the game anything.
"""
import math
import numpy as np
from mathutils import Vector
import arena_bake as bake

# Direction the moonlight travels, Blender axes. In Godot axes (x, z, -y): (-0.4330, -0.7071, 0.5590). `rooftops.gd` lights the
# characters from the same side.
MOON_TRAVEL = Vector((-0.4330, -0.5590, -0.7071)).normalized()
TO_MOON = -MOON_TRAVEL
MOON = np.array((0.20, 0.27, 0.44))
ZENITH, HORIZON = np.array((0.13, 0.17, 0.36)), np.array((0.30, 0.20, 0.36))
BOUNCE = np.array((0.055, 0.050, 0.080))
BELOW = np.array((0.34, 0.21, 0.17))     # street light from far below


class Lamp:
    """Falls off with the square of the distance and reaches zero at `reach`."""
    def __init__(self, at, colour, power=14.0, reach=15.0):
        self.at, self.colour, self.power, self.reach = Vector(at), np.array(colour, float), power, reach


class NightLight(bake.Light):
    def __init__(self, verts, tris, lamps):
        super().__init__(verts, tris)
        self.lamps = lamps

    def sample(self, p, n, face_n, dirs):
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
        k = n.dot(TO_MOON)
        if k > 0 and self.bvh.ray_cast(o, TO_MOON)[0] is None:
            total = total + MOON * k
        for lamp in self.lamps:
            to = lamp.at - o
            d = to.length
            if d >= lamp.reach or d < 1e-3:
                continue
            k = n.dot(to) / d
            if k <= 0 or face_n.dot(to) <= 0 or self.bvh.ray_cast(o, to / d, d - 0.05)[0] is not None:
                continue
            total = total + lamp.colour * (lamp.power * k * (1 - (d / lamp.reach) ** 2) ** 2 / (d * d + 2.0))
        return total, inside / len(dirs)
