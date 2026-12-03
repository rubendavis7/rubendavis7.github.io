"""Director scene library: builds and renders one stylized 3D shot with Blender.

This file is copied into <project>/blender/common.py.  Every shots/<id>.py script imports it and
calls render_shot().  It runs either inside Blender (`blender -b -P shots/x.py -- --quality draft`)
or under the pip `bpy` module (`python shots/x.py --quality draft`).

Conventions: metres, +Z up, characters stand on z=0 and face -Y, the camera starts on the -Y side.
Placeholder characters are built from primitives.  To use a real model, put a .blend file at
<project>/assets/characters/<character_id>.blend containing a collection (or object) named
<character_id>; it is appended and scaled to the character's height_m.
"""

import argparse
import colorsys
import math
import os
import random
import sys
import zlib

import bpy  # noqa: I001  (must come first: provides bmesh and mathutils)
import bmesh
from mathutils import Quaternion, Vector

SENSOR_W = 36.0
SENSOR_H = SENSOR_W * 9.0 / 16.0          # 16:9 frame on a 36 mm wide sensor

# size -> (visible frame height as a multiple of subject height, camera look-at height as a
# fraction of subject height, f-stop).  Wide sizes frame the tallest subject, close ones the average.
FRAMING = {
    "EXTREME_WIDE":  (9.0, 2.2, 11.0),
    "WIDE":          (3.6, 1.2, 5.6),
    "FULL":          (1.5, 0.52, 4.0),
    "MEDIUM":        (0.9, 0.66, 2.8),
    "MEDIUM_CLOSE":  (0.68, 0.72, 2.0),
    "CLOSE":         (0.52, 0.76, 1.6),
    "EXTREME_CLOSE": (0.2, 0.78, 1.2),
    "OVER_SHOULDER": (0.8, 0.70, 2.0),
    "INSERT":        (0.3, 0.40, 1.8),
}
TRAVEL = {"PAN_LEFT": 0.2, "PAN_RIGHT": 0.2, "TRACK_LEFT": 0.25, "TRACK_RIGHT": 0.25}
WIDE_SIZES = ("EXTREME_WIDE", "WIDE", "FULL")
TIGHT_SIZES = ("MEDIUM_CLOSE", "CLOSE", "EXTREME_CLOSE", "INSERT", "OVER_SHOULDER")

# angle -> camera elevation in degrees above the look-at point, and roll in degrees
ANGLE_ELEVATION = {"EYE": 0.0, "LOW": -14.0, "HIGH": 28.0, "BIRDS_EYE": 78.0, "DUTCH": 4.0}
DUTCH_ROLL = 14.0

# Lighting presets.  sun/key/fill/rim: (azimuth deg from camera axis toward +X, elevation deg, colour,
# strength).  Sun strength is W/m2, area/point strength is watts.  sky = (zenith, horizon, strength).
LIGHT_PRESETS = {
    "DAY": dict(sky=((0.12, 0.38, 0.95), (0.55, 0.78, 1.0), 1.0), sun=(-35, 52, (1.0, 0.95, 0.85), 4.0, 0.06),
                fill=(70, 22, (0.65, 0.8, 1.0), 220), rim=(180, 38, (1.0, 0.97, 0.9), 380), exposure=0.0),
    "GOLDEN_HOUR": dict(sky=((0.30, 0.42, 0.80), (1.0, 0.62, 0.36), 0.9), sun=(-65, 13, (1.0, 0.60, 0.28), 5.5, 0.08),
                        fill=(75, 20, (0.55, 0.65, 1.0), 260), rim=(170, 18, (1.0, 0.7, 0.4), 650), exposure=0.0),
    "OVERCAST": dict(sky=((0.55, 0.60, 0.68), (0.78, 0.80, 0.84), 1.5), sun=(-30, 60, (0.9, 0.93, 1.0), 0.7, 0.35),
                     fill=(60, 30, (0.85, 0.9, 1.0), 300), rim=(180, 40, (0.9, 0.95, 1.0), 220), exposure=0.0),
    "NIGHT": dict(sky=((0.01, 0.02, 0.09), (0.04, 0.06, 0.18), 0.7), sun=(-40, 42, (0.5, 0.6, 1.0), 0.22, 0.03),
                  fill=(70, 20, (0.4, 0.5, 1.0), 30), rim=(180, 35, (0.4, 0.6, 1.0), 300),
                  lantern=((-1.6, -1.8, 1.2), (1.0, 0.62, 0.28), 300), exposure=0.0),
    "INTERIOR_WARM": dict(sky=((0.12, 0.09, 0.07), (0.2, 0.14, 0.1), 0.5), sun=None,
                          key=(-35, 36, (1.0, 0.78, 0.55), 1700, 3.5), fill=(60, 20, (1.0, 0.85, 0.7), 330),
                          rim=(180, 35, (1.0, 0.75, 0.5), 520), exposure=0.2),
    "INTERIOR_COOL": dict(sky=((0.06, 0.09, 0.14), (0.12, 0.17, 0.24), 0.5), sun=None,
                          key=(-35, 36, (0.8, 0.92, 1.0), 1500, 3.5), fill=(60, 20, (0.5, 0.85, 0.9), 330),
                          rim=(180, 35, (0.4, 0.8, 1.0), 560), exposure=0.2),
    "DRAMATIC": dict(sky=((0.02, 0.02, 0.04), (0.05, 0.04, 0.07), 0.35), sun=None,
                     key=(-78, 24, (1.0, 0.86, 0.68), 3000, 0.9), fill=(70, 10, (0.5, 0.55, 0.8), 45),
                     rim=(160, 32, (0.35, 0.75, 1.0), 1500), exposure=0.3),
}

QUALITY = {
    "draft": dict(res=(960, 540), samples=16, bounces=3, engine="CYCLES"),
    "final": dict(res=None, samples=192, bounces=8, engine="CYCLES"),
}


def log(msg):
    print(f"[director] {msg}", flush=True)


class ShotError(Exception):
    """A problem the user can act on (bad input, missing engine); reported without a traceback."""


# ----------------------------------------------------------------------------- small helpers
def srgb_to_linear(hex_color, mul=1.0):
    """'#rrggbb' -> linear RGBA, optionally brightened/darkened by `mul` (done in sRGB space)."""
    h = hex_color.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = min(1.0, int(h[i:i + 2], 16) / 255.0 * mul)
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return (*out, 1.0)


def shade_hex(hex_color, v_mul=1.0, s_mul=1.0, h_shift=0.0):
    """Return a '#rrggbb' with its HSV value/saturation/hue adjusted."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    hh, ss, vv = colorsys.rgb_to_hsv(r, g, b)
    r, g, b = colorsys.hsv_to_rgb((hh + h_shift) % 1.0, min(1.0, ss * s_mul), min(1.0, vv * v_mul))
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def set_enum(obj, attr, candidates):
    """Set an enum property to the first accepted candidate (names differ between Blender versions).
    Only an unknown enum value is tolerated; returns the value used or None."""
    for c in candidates:
        try:
            setattr(obj, attr, c)
            return c
        except (TypeError, ValueError):
            continue
    log(f"warning: none of {candidates} accepted for {attr}; leaving the default")
    return None


def set_input(node, names, value):
    """Set a shader node input by the first name that exists (Principled inputs were renamed in 4.0)."""
    for n in names:
        if n in node.inputs:
            node.inputs[n].default_value = value
            return True
    return False


def seeded(shot_id, salt=""):
    return random.Random(zlib.crc32((shot_id + salt).encode("utf-8")))


def smoothstep(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def aim(pos, target, roll_deg=0.0):
    """Quaternion for a camera/light at `pos` looking at `target`, rolled about its view axis."""
    q = (Vector(target) - Vector(pos)).to_track_quat("-Z", "Y")
    if roll_deg:
        q = q @ Quaternion((0, 0, 1), math.radians(roll_deg))
    return q


def sph(az_deg, el_deg, radius):
    """Point at azimuth (0 = camera side, -Y; positive toward +X) and elevation."""
    az, el = math.radians(az_deg), math.radians(el_deg)
    return Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el))) * radius


# ----------------------------------------------------------------------------- scene building blocks
class Builder:
    """Owns the scene and creates meshes/materials; keeps a cache so repeated colours share a material."""

    def __init__(self, scene):
        self.scene = scene
        self.mats = {}

    def material(self, hex_color, rough=0.55, emit=0.0, key=None, coat=0.0):
        key = key or (hex_color, rough, emit, coat)
        if key in self.mats:
            return self.mats[key]
        m = bpy.data.materials.new("mat_" + hex_color.lstrip("#"))
        m.use_nodes = True
        bsdf = m.node_tree.nodes["Principled BSDF"]
        col = srgb_to_linear(hex_color)
        bsdf.inputs["Base Color"].default_value = col
        bsdf.inputs["Roughness"].default_value = rough
        set_input(bsdf, ["Coat Weight", "Clearcoat"], coat)
        if emit:
            set_input(bsdf, ["Emission Color", "Emission"], col)
            set_input(bsdf, ["Emission Strength"], emit)
        self.mats[key] = m
        return m

    def _link(self, name, mesh, mat, loc, scale, rot, parent):
        obj = bpy.data.objects.new(name, mesh)
        if mat is not None:
            obj.data.materials.append(mat)
        obj.location = loc
        obj.scale = scale
        obj.rotation_euler = rot
        obj.parent = parent
        self.scene.collection.objects.link(obj)
        return obj

    def sphere(self, name, radius, loc, mat, scale=(1, 1, 1), rot=(0, 0, 0), parent=None, seg=28):
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=max(8, seg // 2), radius=radius)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        mesh.shade_smooth()
        return self._link(name, mesh, mat, loc, scale, rot, parent)

    def cone(self, name, r1, r2, depth, loc, mat, parent=None, seg=14):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=seg, radius1=r1, radius2=r2, depth=depth)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        mesh.shade_smooth()
        return self._link(name, mesh, mat, loc, (1, 1, 1), (0, 0, 0), parent)

    def quad(self, name, corners, mat):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([tuple(c) for c in corners], [], [(0, 1, 2, 3)])
        mesh.update()
        return self._link(name, mesh, mat, (0, 0, 0), (1, 1, 1), (0, 0, 0), None)

    def empty(self, name, loc=(0, 0, 0), parent=None):
        e = bpy.data.objects.new(name, None)
        e.location = loc
        e.parent = parent
        self.scene.collection.objects.link(e)
        return e

    def ground_material(self, hex_color, rough=0.92, variation=0.16):
        """Soft two-tone noise so the ground reads as grass/floor, not a flat sheet."""
        m = bpy.data.materials.new("ground")
        m.use_nodes = True
        nt = m.node_tree
        bsdf = nt.nodes["Principled BSDF"]
        bsdf.inputs["Roughness"].default_value = rough
        coord = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 0.6
        noise.inputs["Detail"].default_value = 4.0
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = srgb_to_linear(hex_color, 1.0 - variation)
        ramp.color_ramp.elements[1].color = srgb_to_linear(hex_color, 1.0 + variation)
        ramp.color_ramp.elements[0].position = 0.35
        ramp.color_ramp.elements[1].position = 0.65
        nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        return m


def build_world(scene, sky):
    """Vertical gradient sky: horizon colour at eye level fading to the zenith colour overhead."""
    zenith, horizon, strength = sky
    w = bpy.data.worlds.new("World")
    scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    bg = nt.nodes.new("ShaderNodeBackground")
    out = nt.nodes.new("ShaderNodeOutputWorld")
    ramp.color_ramp.elements[0].position = 0.5
    ramp.color_ramp.elements[0].color = (*[c ** 2.2 for c in horizon], 1)
    ramp.color_ramp.elements[1].position = 0.7
    ramp.color_ramp.elements[1].color = (*[c ** 2.2 for c in zenith], 1)
    bg.inputs["Strength"].default_value = strength
    nt.links.new(coord.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def add_light(scene, name, kind, pos, color, energy, target=(0, 0, 1.0), size=None):
    data = bpy.data.lights.new(name, kind)
    data.color = color
    data.energy = energy
    if kind == "AREA":
        data.shape = "DISK"
        data.size = size or 4.0
    elif kind == "POINT":
        data.shadow_soft_size = size or 0.3
    elif kind == "SUN":
        data.angle = math.radians(size if size is not None else 3.0)
    obj = bpy.data.objects.new(name, data)
    obj.location = pos
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = aim(pos, target)
    scene.collection.objects.link(obj)
    return obj


def build_lighting(scene, name, reach):
    """Three-point rig scaled to `reach` (metres from the action to the lights) for a LIGHTING preset."""
    p = LIGHT_PRESETS[name]
    build_world(scene, p["sky"])
    centre = (0, 0, reach * 0.12)
    sun = p.get("sun")
    if sun:
        az, el, col, strength, soft = sun
        add_light(scene, "key_sun", "SUN", sph(az, el, 50), col, strength, centre, size=math.degrees(soft))
    if p.get("key"):
        az, el, col, watts, size = p["key"]
        # area power grows with the square of distance so the look is the same at any scale
        add_light(scene, "key", "AREA", sph(az, el, reach * 1.1), col, watts * (reach / 6.0) ** 2, centre,
                  size=size * reach / 6.0)
    for nm, key, size in (("fill", "fill", 5.0), ("rim", "rim", 4.0)):
        az, el, col, watts = p[key]
        add_light(scene, nm, "AREA", sph(az, el, reach * 1.2), col, watts * (reach / 6.0) ** 2, centre,
                  size=size * reach / 6.0)
    if p.get("lantern"):
        pos, col, watts = p["lantern"]
        add_light(scene, "lantern", "POINT", Vector(pos) * reach / 6.0, col, watts * (reach / 6.0) ** 2,
                  size=0.25)
    return p


# ----------------------------------------------------------------------------- environment
def build_environment(b, location, light_name, rng):
    """Ground plus simple stylized scenery (trees/hills outdoors, walls and lamps indoors)."""
    ground = location.get("ground_color") or "#6fae4f"
    interior = location.get("setting") == "INT" or light_name.startswith("INTERIOR")
    big = 400.0
    gmat = b.ground_material(ground, rough=0.6 if interior else 0.92, variation=0.07 if interior else 0.16)
    b.quad("ground", [(-big, -big, 0), (big, -big, 0), (big, big, 0), (-big, big, 0)], gmat)
    if interior:
        wall = b.material(shade_hex(ground, 1.1, 0.8), rough=0.85)
        trim = b.material(shade_hex(ground, 0.6, 0.6), rough=0.6)
        w, h, back = 12.0, 8.0, 7.0
        b.quad("back_wall", [(-w * 2, back, 0), (w * 2, back, 0), (w * 2, back, h), (-w * 2, back, h)], wall)
        b.quad("left_wall", [(-w, -60, 0), (-w, back, 0), (-w, back, h), (-w, -60, h)], wall)
        b.quad("right_wall", [(w, back, 0), (w, -60, 0), (w, -60, h), (w, back, h)], wall)
        glow = b.material("#ffe2b0" if light_name != "INTERIOR_COOL" else "#bfe6ff", emit=6.0, key="glow")
        for i, x in enumerate((-7.0, 0.0, 7.0)):
            b.cone(f"pillar{i}", 0.45, 0.45, h, (x, back - 0.5, h / 2), trim)
            b.sphere(f"lamp{i}", 0.35, (x * 0.8, back - 1.4, 3.6), glow)
        return
    foliage = [b.material(shade_hex(ground, v, 1.15, hs), rough=0.7) for v, hs in ((0.7, -0.02), (0.85, 0.02), (0.6, 0.0))]
    trunk = b.material("#6b4a32", rough=0.9)
    rock = b.material("#8f8f98", rough=0.85)
    hill = b.material(shade_hex(ground, 0.8, 0.55), rough=1.0)
    for i in range(3):   # distant soft hills close the horizon
        x = rng.uniform(-90, 90)
        b.sphere(f"hill{i}", 1.0, (x, rng.uniform(120, 170), -6), hill, scale=(rng.uniform(55, 80), 40, rng.uniform(18, 30)), seg=24)
    for i in range(26):
        x = rng.uniform(-45, 45)
        y = rng.uniform(9, 60)
        s = rng.uniform(2.0, 4.6)
        t = b.empty(f"tree{i}", (x, y, 0))
        b.cone("trunk", 0.18 * s / 3, 0.12 * s / 3, s * 0.6, (0, 0, s * 0.3), trunk, parent=t)
        fm = rng.choice(foliage)
        b.sphere("crown", s * 0.55, (0, 0, s * 0.85), fm, scale=(1, 1, 1.15), parent=t)
        b.sphere("crown2", s * 0.38, (s * 0.25, -s * 0.1, s * 1.25), fm, parent=t)
    for i in range(9):
        r = rng.uniform(0.25, 0.7)
        b.sphere(f"rock{i}", r, (rng.uniform(-14, 14), rng.uniform(3.5, 16), r * 0.3), rock, scale=(1.2, 1, 0.65), seg=12)


# ----------------------------------------------------------------------------- characters
def make_placeholder(b, ch, shot_id, idx):
    """Chibi-proportioned character (big head, stubby limbs, shiny eyes) as a root empty."""
    H = ch["height_m"]
    base = ch.get("color") or "#c8a06e"
    skin = b.material(base, rough=0.5, coat=0.25)
    belly = b.material(shade_hex(base, 1.25, 0.45), rough=0.55)
    dark = b.material(shade_hex(base, 0.45, 1.0), rough=0.4, coat=0.3)
    white = b.material("#ffffff", rough=0.15, coat=0.5, key="eyewhite")
    black = b.material("#08080c", rough=0.1, key="pupil")
    glint = b.material("#ffffff", emit=4.0, key="glint")
    root = b.empty(f"{ch['id']}_root")
    S = b.sphere
    S("body", 0.23 * H, (0, 0, 0.30 * H), skin, scale=(1.0, 0.9, 1.15), parent=root)
    S("belly", 0.15 * H, (0, -0.14 * H, 0.27 * H), belly, scale=(1, 0.55, 1.1), parent=root)
    for sgn in (-1, 1):
        S("foot", 0.075 * H, (sgn * 0.11 * H, -0.04 * H, 0.04 * H), dark, scale=(1.1, 1.6, 0.6), parent=root)
        S("arm", 0.06 * H, (sgn * 0.25 * H, -0.02 * H, 0.34 * H), skin, scale=(0.8, 0.8, 2.2),
          rot=(0, sgn * math.radians(20), 0), parent=root)
        S("hand", 0.05 * H, (sgn * 0.31 * H, -0.04 * H, 0.22 * H), belly, parent=root)
    head = b.empty("head", (0, 0, 0.75 * H), parent=root)
    S("skull", 0.25 * H, (0, 0, 0), skin, scale=(1.0, 0.95, 0.92), parent=head)
    S("snout", 0.05 * H, (0, -0.235 * H, -0.05 * H), dark, scale=(1.2, 0.8, 0.9), parent=head)
    S("mouth", 0.05 * H, (0, -0.225 * H, -0.095 * H), black, scale=(1.5, 0.25, 0.35), parent=head)
    for sgn in (-1, 1):
        S("ear", 0.075 * H, (sgn * 0.17 * H, 0.0, 0.2 * H), skin, scale=(0.8, 0.7, 1.2), parent=head)
    eyes = b.empty("eyes", (0, 0, 0.03 * H), parent=head)
    for sgn in (-1, 1):
        S("eye", 0.075 * H, (sgn * 0.095 * H, -0.215 * H, 0), white, scale=(1, 0.55, 1.2), parent=eyes)
        S("pupil", 0.042 * H, (sgn * 0.095 * H, -0.243 * H, 0), black, parent=eyes)
        S("glint", 0.014 * H, (sgn * 0.095 * H + 0.015 * H, -0.272 * H, 0.018 * H), glint, parent=eyes, seg=12)
    return root, head, eyes


def append_model(b, ch, project_dir):
    """Append assets/characters/<id>.blend (collection or object named <id>); None if absent."""
    path = os.path.join(project_dir, "assets", "characters", ch["id"] + ".blend")
    if not os.path.isfile(path):
        return None
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        if ch["id"] in src.collections:
            dst.collections = [ch["id"]]
        elif ch["id"] in src.objects:
            dst.objects = [ch["id"]]
        else:
            raise ShotError(f"{path} has no collection or object named '{ch['id']}'")
    root = b.empty(f"{ch['id']}_root")
    objs = []
    if dst.collections:
        coll = dst.collections[0]
        b.scene.collection.children.link(coll)
        objs = list(coll.all_objects)
    else:
        objs = [dst.objects[0]]
        b.scene.collection.objects.link(objs[0])
    tops = [o for o in objs if o.parent is None or o.parent not in objs]
    for o in tops:
        o.parent = root
    bpy.context.view_layer.update()
    zs = [(o.matrix_world @ Vector(c)).z for o in objs if o.type == "MESH" for c in o.bound_box]
    if zs and max(zs) - min(zs) > 1e-4:
        root.scale = (ch["height_m"] / (max(zs) - min(zs)),) * 3
        root.location.z = -min(zs) * root.scale[0]
    log(f"using model {path}")
    return root


def animate_character(root, head, eyes, H, n, fps, rng):
    """Idle life: squash-and-stretch bob, head sway/nod, and a blink; keys every 2 frames."""
    period = rng.uniform(1.1, 1.6) * fps
    phase = rng.uniform(0, math.tau)
    base_z = root.location.z
    base_s = root.scale.x
    sway_ph, nod_ph = rng.uniform(0, math.tau), rng.uniform(0, math.tau)
    blink = rng.randint(int(0.4 * n), max(int(0.4 * n) + 1, int(0.9 * n))) if n > 2 * fps else -10
    frames = sorted(set(list(range(1, n + 1, 2)) + [n]))
    for f in frames:
        a = math.sin(f / period * math.tau + phase)
        root.location.z = base_z + 0.012 * H * a
        k = 1.0 + 0.018 * a
        root.scale = (base_s / math.sqrt(k), base_s / math.sqrt(k), base_s * k)
        root.keyframe_insert("location", index=2, frame=f)
        root.keyframe_insert("scale", frame=f)
        if head:
            head.rotation_euler = (0.05 * math.sin(f / (period * 1.7) * math.tau + nod_ph), 0,
                                   0.07 * math.sin(f / (period * 2.3) * math.tau + sway_ph))
            head.keyframe_insert("rotation_euler", frame=f)
    if eyes:
        for f, s in ((blink - 1, 1.0), (blink, 0.08), (blink + 2, 0.08), (blink + 3, 1.0)):
            if 1 <= f <= n:
                eyes.scale = (1, 1, s)
                eyes.keyframe_insert("scale", frame=f)


def layout(chars, size, rng):
    """x/y positions for the characters in frame (centred on x=0).  Tight shots pack them closer."""
    tight = size in TIGHT_SIZES
    xs, cur, prev_r = [], 0.0, None
    for c in chars:
        r = (0.27 if tight else 0.36) * c["height_m"]
        if prev_r is not None:
            cur += (r + prev_r) * (1.0 if tight else 1.45)
        xs.append((cur, r))
        prev_r = r
    lo, hi = xs[0][0] - xs[0][1], xs[-1][0] + xs[-1][1]
    mid = (lo + hi) / 2
    out = []
    for i, (x, r) in enumerate(xs):
        H = chars[i]["height_m"]
        if size in WIDE_SIZES:      # loose depth stagger so a wide shot isn't a police line-up
            y = rng.choice([0.0, 0.3, -0.1]) * H + 0.25 * H * (i % 2)
        else:                       # closer shots stay nearly flat so nobody is cropped by perspective
            y = 0.06 * H * (i % 2)
        out.append((x - mid, y, r))
    return out, hi - lo


# ----------------------------------------------------------------------------- camera
class Rig:
    """The camera path for one shot: pose(t) returns (camera position, look-at target, roll degrees)."""

    def __init__(self, shot, target, dist, elevation, azimuth, rng, n, lens):
        self.move = shot["movement"]
        self.T = Vector(target)
        self.d = dist
        self.el = elevation
        self.az = azimuth
        self.roll = DUTCH_ROLL * rng.choice([-1, 1]) if shot["angle"] == "DUTCH" else 0.0
        self.min_z = 0.15
        # handheld: sums of sines with seeded phases (deterministic, no random per frame)
        self.hh = [(rng.uniform(0.5, 2.4), rng.uniform(0, math.tau)) for _ in range(12)]
        self.hh_amp = 0.007 * dist
        self.n = n
        self.frame_w = dist * SENSOR_W / lens      # visible width at the subject

    def _noise(self, t, k):
        secs = t * self.n / 24.0
        return sum(math.sin(f * secs * math.tau + p + k * 1.7) for f, p in self.hh[k:k + 4]) / 4.0

    def pose(self, t):
        e = smoothstep(t)
        d, az, el, T, m = self.d, self.az, self.el, self.T, self.move
        roll = self.roll
        z_off = 0.0
        if m == "PUSH_IN":
            d = self.d * (1.12 - 0.24 * e)
        elif m == "PULL_OUT":
            d = self.d * (0.88 + 0.24 * e)
        elif m == "ORBIT":
            az = self.az + math.radians(-17 + 34 * e)
        elif m == "CRANE_UP":
            z_off = self.d * (-0.12 + 0.34 * e)
        elif m == "CRANE_DOWN":
            z_off = self.d * (0.22 - 0.34 * e)
        pos = T + Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el))) * d
        pos.z += z_off
        tgt = T.copy()
        right = Vector((math.cos(az), math.sin(az), 0))
        if m in ("PAN_LEFT", "PAN_RIGHT"):
            tgt += right * self.frame_w * TRAVEL[m] * (e - 0.5) * (1 if m == "PAN_RIGHT" else -1)
        elif m in ("TRACK_LEFT", "TRACK_RIGHT"):
            s = 1 if m == "TRACK_RIGHT" else -1
            pos += right * self.frame_w * TRAVEL[m] * (e - 0.5) * s
            tgt += right * self.frame_w * TRAVEL[m] * (e - 0.5) * s
        elif m == "CRANE_UP" or m == "CRANE_DOWN":
            tgt.z += z_off * 0.3
        elif m == "HANDHELD":
            a = self.hh_amp
            pos += Vector((self._noise(t, 0), self._noise(t, 2), self._noise(t, 4))) * a
            tgt += Vector((self._noise(t, 1), 0, self._noise(t, 3))) * a * 1.3
            roll += self._noise(t, 5) * 0.5
        pos.z = max(pos.z, self.min_z)
        return pos, tgt, roll


def build_camera(scene, shot, T, dist, rig, n, fstop, lens):
    data = bpy.data.cameras.new("cam")
    data.lens = lens
    data.sensor_fit = "HORIZONTAL"
    data.sensor_width = SENSOR_W
    data.clip_start = 0.05
    data.clip_end = 2000.0
    data.dof.use_dof = True
    data.dof.aperture_fstop = fstop
    cam = bpy.data.objects.new("camera", data)
    cam.rotation_mode = "QUATERNION"
    scene.collection.objects.link(cam)
    scene.camera = cam
    prev = None
    frames = list(range(1, n + 1))
    for f in frames:
        t = (f - 1) / (n - 1) if n > 1 else 0.5
        pos, tgt, roll = rig.pose(t)
        q = aim(pos, tgt, roll)
        if prev is not None and q.dot(prev) < 0:    # keep quaternion keys on one hemisphere
            q.negate()
        prev = q
        cam.location = pos
        cam.rotation_quaternion = q
        data.dof.focus_distance = (tgt - pos).length
        cam.keyframe_insert("location", frame=f)
        cam.keyframe_insert("rotation_quaternion", frame=f)
        data.dof.keyframe_insert("focus_distance", frame=f)
    return cam


# ----------------------------------------------------------------------------- the shot
def group_band(chars, v, zc):
    """Vertical window (visible height, centre height) for a tight shot of characters of different heights.
    Framing on the average height alone can leave a tiny character below the frame and crop a tall one.
    So the average-height window is widened until every character's eye line (78% of their height) sits
    inside it with a margin of a fifth of the window.  Equal heights are unchanged."""
    lo, hi, m = zc - v / 2, zc + v / 2, 0.2 * v
    for c in chars:
        eye = 0.78 * c["height_m"]
        lo, hi = min(lo, eye - m), max(hi, eye + m)
    return hi - lo, (hi + lo) / 2


def build_shot(shot, characters, location, project_dir, fps):
    """Create the whole scene for one shot in the current (empty) Blender file."""
    scene = bpy.context.scene
    b = Builder(scene)
    sid = shot["id"]
    rng = seeded(sid)
    n = max(1, int(round(shot["duration_s"] * fps)))
    size = shot["size"]
    lens = float(shot.get("lens_mm") or 35)
    light_name = shot.get("lighting") or "DAY"
    chars = list(characters)
    vmul, tfrac, fstop = FRAMING[size]

    # --- camera azimuth first: characters turn to face the camera's starting position
    az = math.radians(rng.choice([-1, 1]) * rng.uniform(3, 9)) if shot["angle"] != "BIRDS_EYE" else 0.0
    el = math.radians(ANGLE_ELEVATION[shot["angle"]])

    # --- characters
    placed = []          # (root, head, eyes, char, x, y)
    ots_fg = None
    if size == "OVER_SHOULDER":
        ots_fg = chars[0] if len(chars) > 1 else None
        chars_main = chars[1:] if len(chars) > 1 else chars
    else:
        chars_main = chars
    if chars_main:
        pos, width = layout(chars_main, size, rng)
        Hmax = max(c["height_m"] for c in chars_main)
        Hmean = sum(c["height_m"] for c in chars_main) / len(chars_main)
        Hv = Hmax if size in WIDE_SIZES else Hmean
        if size == "OVER_SHOULDER":          # frame the second character; the rest stand beside them
            Hv = chars_main[0]["height_m"]
            width = 2 * pos[0][2]
        ty = sum(p[1] for p in pos) / len(pos)
    else:
        pos, width, Hmax, Hv, ty = [], 2.0, 1.6, 1.6, 0.0
    for i, ch in enumerate(chars_main):
        x, y, _ = pos[i]
        root = append_model(b, ch, project_dir) if project_dir else None
        head = eyes = None
        if root is None:
            root, head, eyes = make_placeholder(b, ch, sid, i)
        root.location = (x, y, root.location.z)
        root.rotation_euler = (0, 0, az + rng.uniform(-0.12, 0.12) * (size in WIDE_SIZES))
        placed.append((root, head, eyes, ch))

    # --- camera distance so subjects fill the intended fraction of the frame
    v, zc = vmul * Hv, tfrac * Hv
    if len(chars_main) > 1 and size not in WIDE_SIZES + ("OVER_SHOULDER", "INSERT"):
        v, zc = group_band(chars_main, v, zc)
    travel = TRAVEL.get(shot["movement"], 0.0)      # fraction of the frame width the camera slides
    d = max(v * lens / SENSOR_H, width * 1.18 / (1 - travel) * lens / SENSOR_W)
    d = max(d, 0.45 * Hv)             # wide lenses on tight shots must not put the camera inside a head
    if size in TIGHT_SIZES:
        el = min(el, math.radians(40))   # looking straight down at a close subject would end inside it
    T = Vector((0.0, ty, zc))
    rig = Rig(shot, T, d, el, az, rng, n, lens)
    base_pos, _, _ = rig.pose(0.5)

    # --- over-the-shoulder foreground character (or a dark shoulder when alone)
    fwd = (T - base_pos)
    fwd_h = Vector((fwd.x, fwd.y, 0)).normalized()
    right = Vector((fwd_h.y, -fwd_h.x, 0))
    if size == "OVER_SHOULDER":
        dA = 0.7 * d
        xoff = -0.5 * dA * SENSOR_W / lens * 0.9
        spot = Vector((base_pos.x, base_pos.y, 0)) + fwd_h * dA + right * xoff
        yaw = math.atan2(fwd_h.x, -fwd_h.y)
        fg = ots_fg or {"id": "stranger", "height_m": Hv * 1.05, "color": "#3a4256"}
        root, head, eyes = make_placeholder(b, fg, sid, 99)
        root.location, root.rotation_euler = spot, (0, 0, yaw)
        placed.append((root, head, eyes, fg))
    for root, head, eyes, ch in placed:
        animate_character(root, head, eyes, ch["height_m"], n, fps, rng)

    # --- world
    reach = max(6.0, 3.0 * Hmax + 3.0)
    build_environment(b, location or {}, light_name, rng)
    preset = build_lighting(scene, light_name, reach)
    scene.view_settings.exposure = preset.get("exposure", 0.0)
    build_camera(scene, shot, T, d, rig, n, fstop, lens)
    return n


# ----------------------------------------------------------------------------- render settings
def enable_gpu(scene):
    """Use a GPU for Cycles when one is present; returns the device type used or None."""
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for dev_type in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
        try:
            prefs.compute_device_type = dev_type
        except (TypeError, ValueError):
            continue
        prefs.get_devices()
        gpus = [d for d in prefs.devices if d.type != "CPU"]
        if gpus:
            for d in prefs.devices:
                d.use = d.type != "CPU"
            scene.cycles.device = "GPU"
            return dev_type
    return None


def configure_render(scene, quality, fps, project_res, res_scale, engine_pref, device_pref):
    q = QUALITY[quality]
    r = scene.render
    res = q["res"] or tuple(project_res or (1920, 1080))
    r.resolution_x = max(16, int(round(res[0] * res_scale)))
    r.resolution_y = max(16, int(round(res[1] * res_scale)))
    r.resolution_percentage = 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1.0
    ifps = max(1, int(round(fps)))
    r.fps, r.fps_base = ifps, ifps / fps
    r.use_motion_blur = True
    r.motion_blur_shutter = 0.5
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.color_depth = "8"
    r.use_overwrite = False       # resume: frames already on disk are skipped
    r.use_placeholder = False

    scene.view_settings.view_transform = "Standard"
    set_enum(scene.view_settings, "view_transform", ["AgX", "Filmic"])
    set_enum(scene.view_settings, "look", ["AgX - Punchy", "AgX - Medium High Contrast", "Medium High Contrast", "None"])
    scene.display_settings.display_device = "sRGB"

    engines = {i.identifier for i in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
    if "CYCLES" not in engines:
        bpy.ops.preferences.addon_enable(module="cycles")
    want = (engine_pref or "auto").upper()
    if want in ("AUTO", "CYCLES"):
        engine = "CYCLES"
    elif want.startswith("EEVEE"):
        engine = next((e for e in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT") if e in engines), None)
        if engine is None:
            raise ShotError("this Blender has no EEVEE engine; use --engine cycles")
        log("EEVEE needs OpenGL/Vulkan; it aborts on machines without a GPU display stack")
    else:
        raise ShotError(f"unknown --engine '{engine_pref}' (use auto, cycles or eevee)")
    r.engine = engine
    if engine == "CYCLES":
        c = scene.cycles
        c.samples = q["samples"]
        c.use_adaptive_sampling = True
        c.adaptive_threshold = 0.03 if quality == "draft" else 0.01
        c.max_bounces = q["bounces"]
        c.diffuse_bounces = min(q["bounces"], 3)
        c.glossy_bounces = min(q["bounces"], 3)
        c.transmission_bounces = 2
        c.use_denoising = True
        if quality == "draft" and hasattr(c, "use_light_tree"):
            c.use_light_tree = False      # cheaper with our handful of lights
        set_enum(c, "denoiser", ["OPENIMAGEDENOISE"])
        c.device = "CPU"
        used = None
        if device_pref != "cpu":
            used = enable_gpu(scene)
        log(f"engine CYCLES on {used or 'CPU'}, {q['samples']} samples")
    else:
        e = scene.eevee
        if hasattr(e, "taa_render_samples"):
            e.taa_render_samples = q["samples"]
        log(f"engine {engine}")
    return engine


# ----------------------------------------------------------------------------- entry points
def parse_args(argv=None, default_out="renders"):
    """Arguments after '--' when run under `blender -P`, else everything after the script name."""
    if argv is None:
        argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    ap = argparse.ArgumentParser(description="Render one Director shot")
    ap.add_argument("--quality", choices=sorted(QUALITY), default="draft")
    ap.add_argument("--out", default=default_out, help="renders folder (default: <project>/renders)")
    ap.add_argument("--frames", type=int, default=0, help="render only the first N frames (testing)")
    ap.add_argument("--res-scale", type=float, default=1.0, help="multiply the resolution (testing)")
    ap.add_argument("--engine", default="auto", help="auto|cycles|eevee (auto = Cycles, which runs without a GPU)")
    ap.add_argument("--device", choices=["auto", "cpu"], default="auto", help="cpu = never use a GPU")
    return ap.parse_args(argv)


def frame_path(out_dir, i):
    return os.path.join(out_dir, f"f_{i:04d}.png")


def read_text(path):
    try:
        with open(path) as fh:
            return fh.read().strip()
    except OSError:
        return None


def render_shot(shot, characters, location, meta, project_dir, argv=None):
    """Build the shot and write renders/<shot_id>/f_####.png.  Raises ShotError on user-facing problems."""
    args = parse_args(argv, default_out=os.path.join(project_dir, "renders"))
    fps = float(meta.get("fps") or 24)
    n = max(1, int(round(shot["duration_s"] * fps)))
    last = min(n, args.frames) if args.frames > 0 else n
    out_dir = os.path.join(os.path.abspath(args.out), shot["id"])
    if args.frames > 0 or args.res_scale != 1.0:
        log("testing options in use: send them to a scratch --out so they never mix with real frames")
    marker = os.path.join(out_dir, ".quality")
    same_quality = read_text(marker) == args.quality
    testing = args.frames > 0 or args.res_scale != 1.0       # test renders never claim a quality
    if all(os.path.isfile(frame_path(out_dir, i)) for i in range(1, last + 1)) and (same_quality or testing):
        log(f"{shot['id']}: all {last} frames already rendered ({args.quality}), skipping")
        return out_dir
    os.makedirs(out_dir, exist_ok=True)
    if not testing and not same_quality:
        # frames from another quality (or an unknown one) must not be mixed in or reused: start clean
        for name in os.listdir(out_dir):
            if name.startswith("f_") and name.endswith(".png"):
                os.remove(os.path.join(out_dir, name))
        with open(marker, "w") as fh:
            fh.write(args.quality)
    if shot["size"] not in FRAMING:
        raise ShotError(f"unknown shot size {shot['size']}")
    if shot.get("lighting") not in LIGHT_PRESETS:
        raise ShotError(f"unknown lighting {shot.get('lighting')}")
    if shot["angle"] not in ANGLE_ELEVATION:
        raise ShotError(f"unknown angle {shot['angle']}")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    build_shot(shot, characters, location, project_dir, fps)
    configure_render(scene, args.quality, fps, meta.get("resolution"), args.res_scale, args.engine, args.device)
    scene.frame_start, scene.frame_end = 1, last
    scene.render.filepath = os.path.join(out_dir, "f_")
    log(f"{shot['id']}: rendering {last}/{n} frames at {scene.render.resolution_x}x{scene.render.resolution_y} -> {out_dir}")
    bpy.ops.render.render(animation=True)
    missing = [i for i in range(1, last + 1) if not os.path.isfile(frame_path(out_dir, i))]
    if missing:
        raise ShotError(f"{shot['id']}: Blender finished but frames are missing: {missing[:5]}")
    return out_dir


def run(shot, characters, location, meta, project_dir, argv=None):
    """Wrapper for shot scripts: prints a clear message and exits non-zero on failure."""
    try:
        render_shot(shot, characters, location, meta, project_dir, argv)
    except ShotError as e:
        print(f"[director] ERROR: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:      # real bugs keep their traceback but still give a clear last line
        import traceback
        traceback.print_exc()
        print(f"[director] ERROR: shot {shot['id']} failed: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
