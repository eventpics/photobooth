# -*- coding: utf-8 -*-
"""Builds the 10 degree wedge for the camera and writes it as an STL.

Run with Blender, which does the boolean cuts:
    /Applications/Blender.app/Contents/MacOS/Blender --background --python wedge.py

Everything is in millimetres; Blender works in metres, so every number is
scaled once on the way in.
"""
import math
import sys

import bmesh
import bpy

MM = 0.001

# ---- what you can change ----------------------------------------------------
WINKEL = 10.0        # how far the camera looks down, in degrees
LAENGE = 46.0        # front to back, the direction the wedge rises in
BREITE = 46.0        # left to right
DICKE = 3.0          # material left under the low edge
FENSTER = (15.0, 10.0)   # opening for lens and ribbon
KAMERA_LOCH = (21.0, 12.5)   # hole pattern of the Camera Module 3, M2
LOCH_D = 2.3         # M2 clearance
SCHLITZ_D = 3.6      # wood screws, in a slot so the height can be adjusted
SCHLITZ_WEG = 7.0    # how far the slot lets them travel
OUT = sys.argv[-1] if sys.argv[-1].endswith(".stl") else "camera-wedge.stl"


def leeren():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()


def keil():
    """The body: a trapezoid in side view, extruded sideways."""
    hoch = DICKE + LAENGE * math.tan(math.radians(WINKEL))
    mesh = bpy.data.meshes.new("keil")
    obj = bpy.data.objects.new("keil", mesh)
    bpy.context.collection.objects.link(obj)
    bm = bmesh.new()
    y0, y1 = -BREITE / 2, BREITE / 2
    punkte = [(0, y0, 0), (LAENGE, y0, 0), (LAENGE, y0, hoch), (0, y0, DICKE),
              (0, y1, 0), (LAENGE, y1, 0), (LAENGE, y1, hoch), (0, y1, DICKE)]
    vs = [bm.verts.new((x * MM, y * MM, z * MM)) for x, y, z in punkte]
    bm.verts.ensure_lookup_table()
    for a, b, c, d in [(0, 1, 2, 3), (7, 6, 5, 4), (0, 3, 7, 4),
                       (1, 5, 6, 2), (0, 4, 5, 1), (3, 2, 6, 7)]:
        bm.faces.new((vs[a], vs[b], vs[c], vs[d]))
    bm.to_mesh(mesh)
    bm.free()
    return obj


def zylinder(x, y, d, tief=60.0, drehung=0.0):
    bpy.ops.mesh.primitive_cylinder_add(radius=d / 2 * MM, depth=tief * MM,
                                        location=(x * MM, y * MM, 0))
    o = bpy.context.object
    if drehung:
        o.rotation_euler = (0, math.radians(drehung), 0)
    return o


def quader(x, y, z, sx, sy, sz, drehung=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x * MM, y * MM, z * MM))
    o = bpy.context.object
    o.scale = (sx * MM, sy * MM, sz * MM)
    if drehung:
        o.rotation_euler = (0, math.radians(drehung), 0)
    return o


def abziehen(koerper, werkzeug):
    m = koerper.modifiers.new("cut", "BOOLEAN")
    m.object = werkzeug
    m.operation = "DIFFERENCE"
    bpy.context.view_layer.objects.active = koerper
    bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.data.objects.remove(werkzeug, do_unlink=True)


leeren()
body = keil()
mitte = LAENGE / 2

# Fenster für Objektiv und Flachband, senkrecht durch das Teil
abziehen(body, quader(mitte, 0, 20, FENSTER[0], FENSTER[1], 80))

# Löcher für die Kamera, senkrecht zur schrägen Fläche
for dx in (-KAMERA_LOCH[0] / 2, KAMERA_LOCH[0] / 2):
    for dy in (-KAMERA_LOCH[1] / 2, KAMERA_LOCH[1] / 2):
        x = mitte + dx
        hoehe = DICKE + x * math.tan(math.radians(WINKEL))
        werkzeug = zylinder(x, dy, LOCH_D, tief=80.0, drehung=WINKEL)
        werkzeug.location = (x * MM, dy * MM, (hoehe - 10) * MM)
        abziehen(body, werkzeug)

# Schlitze für die Holzschrauben, links und rechts neben dem Fenster
for y in (-BREITE / 2 + 5.5, BREITE / 2 - 5.5):
    for dx in (-SCHLITZ_WEG / 2, SCHLITZ_WEG / 2):
        abziehen(body, zylinder(mitte + dx, y, SCHLITZ_D, tief=80.0))
    abziehen(body, quader(mitte, y, 20, SCHLITZ_WEG, SCHLITZ_D, 80))

bpy.ops.object.select_all(action="DESELECT")
body.select_set(True)
bpy.context.view_layer.objects.active = body
bpy.ops.wm.stl_export(filepath=OUT, export_selected_objects=True, global_scale=1000.0)
print("geschrieben:", OUT)
