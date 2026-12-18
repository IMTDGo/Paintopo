if "operators" in locals():
    import importlib
    from . import (core, patterns, surface, retopo, capture, brush, slice_cut, mesh_tools, knife, keymap,
                   face_mode, strip_edit, point_mode, draw, prefs)
    for _mod in (core, patterns, surface, retopo, capture, brush, slice_cut, mesh_tools, knife, keymap,
                 face_mode, strip_edit, point_mode, draw, prefs, operators):
        importlib.reload(_mod)
else:
    from . import operators, prefs


def register():
    prefs.register()
    operators.register()


def unregister():
    operators.unregister()
    prefs.unregister()
