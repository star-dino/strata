"""Construct evaluated, material and winding controls with no external files."""

import sys

import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
plain = bpy.data.materials.new("Surface")
ink = bpy.data.materials.new("Outline")


def mesh(name, pts, faces, slots=()):
    data = bpy.data.meshes.new(name)
    data.from_pydata(pts, [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    for mat in slots:
        data.materials.append(mat)
    return obj


tri = [(0, 0, 0), (4, 0, 0), (0, 4, 0)]
pair = [(0, 1, 2), (3, 4, 5)]
face = pair[:1]
cross = [(1, 0, -1), (1, 0, 1), (1, 4, 0)]
mesh("Base", tri, face, (plain,)).location.x = 3
mesh("Upper", cross, face, (ink,)).location.x = 3
mesh("Far", cross, face, (ink,)).location.z = 3
for name, other in [
    ("Self", cross),
    ("Touch", [(1, 1, 0), (1, 2, 1), (2, 1, 2)]),
    ("Coplanar", [(1, 1, 0), (2, 1, 0), (1, 2, 0)]),
    ("Separate", [(v[0], v[1], 2) for v in tri]),
]:
    mesh(name, tri + other, pair)
mixed = mesh("Mixed", tri + cross, pair, (plain, ink))
mixed.data.polygons[1].material_index = 1
mesh("Shell", tri + cross, pair, (ink,))
mesh("Open", tri + [(4, 4, 0)], [(0, 1, 2), (2, 1, 3)])
mesh("Conflict", tri + [(4, 4, 0)], [(0, 1, 2), (1, 2, 3)])
mesh("Flat", [(0, 0, 0), (1, 0, 0), (2, 0, 0)], face)
mesh("Singular", tri, face).scale.z = 0
bad = mesh("Custom", tri, face)
bad.data.polygons[0].use_smooth = True
bad.data.normals_split_custom_set([(0, 0, -1), (0, 0, 1), (0, 0, 1)])
bad.scale = (-2, 1, 3)
bad.location = (3, 4, 5)
# Only the inverse transpose gives the expected sign after this anisotropic mirror.
oblique = mesh("Oblique", [(0, 0, 0), (1, 0, 1), (0, 1, 0)], face)
oblique.data.polygons[0].use_smooth = True
oblique.data.normals_split_custom_set([(-0.89442719, 0, -0.44721360)] * 3)
oblique.scale = (-4, 1, 1)
oblique.rotation_euler.z = 0.37
tetra = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]
for name, faces in [("Closed", tetra), ("Inward", [f[::-1] for f in tetra])]:
    mesh(name, tri + [(0, 0, 1)], faces).scale = (-2, 1, 3)
a = mesh("Evaluated", tri, face)
mod = a.modifiers.new("Repeat", "ARRAY")
mod.count = 2
mod.show_render = False
hidden = mesh("Hidden", tri, face)
hidden.modifiers.new("Repeat", "ARRAY").count = 2
bpy.context.view_layer.update()
hidden.hide_set(True)
disabled = mesh("Disabled", tri, face)
disabled.modifiers.new("Repeat", "ARRAY").count = 2
disabled.hide_viewport = True
mesh("Fold", tri + [(1, 1, 0)], [(0, 1, 2), (1, 0, 3)])
mesh("Spike", tri + [(1, 1, -1), (1, 1, 1)], [(0, 1, 2), (0, 3, 4)])
mesh("Fan", tri + [(2, 3, 0), (2, 2, 2)], [(0, 1, 2), (1, 0, 3), (1, 0, 4)])
mesh("RenderHidden", tri, face).hide_render = True
for rim in [False, True]:
    layer = mesh("Layer" + str(int(rim)), tri, face, (plain, ink))
    shell = layer.modifiers.new("Coat", "SOLIDIFY")
    shell.use_flip_normals = True
    shell.use_rim = rim
    shell.material_offset = 1
    shell.material_offset_rim = 1
bpy.context.view_layer.update()
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
