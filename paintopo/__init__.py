bl_info = {
    "name": "Paintopo",
    "author": "Paintopo",
    "version": (1, 0, 0),
    "blender": (5, 2, 0),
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
