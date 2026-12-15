bl_info = {
    "name": "Paintopo (prototype)",
    "author": "Paintopo",
    "version": (0, 3, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Paintopo",
    "description": "Retopology by drawing: Point / Face modes",
    "category": "Mesh",
}

if "operators" in locals():
    import importlib
    from . import core, patterns, surface, retopo, capture, brush, slice_cut, face_mode, strip_edit, point_mode, draw
    for _mod in (core, patterns, surface, retopo, capture, brush, slice_cut, face_mode, strip_edit, point_mode, draw,
                 operators):
        importlib.reload(_mod)
else:
    from . import operators


def register():
    operators.register()


def unregister():
    operators.unregister()
