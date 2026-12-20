"""Paintopo: draw low-poly topology straight onto a high-poly model (Point and Face modes).

Module imports follow the Blender handbook (Add-on Development Setup > Reloading Scripts):
  - first load: `bpy` is not in this namespace yet, so every sub-module is imported with a relative import
  - Reload Scripts: Blender runs this file again in the same namespace, `bpy` is already there,
    so every sub-module is reloaded with importlib.reload instead of being imported again

The sub-modules import each other at the top of their files (no imports inside functions), so both lists
below are in dependency order: a module comes after the modules it imports. Keep the two lists in sync
when a module is added or the imports between modules change.
"""

if "bpy" in locals():
    import importlib

    importlib.reload(core)
    importlib.reload(keymap)
    importlib.reload(draw)
    importlib.reload(patterns)
    importlib.reload(surface)
    importlib.reload(retopo)
    importlib.reload(capture)
    importlib.reload(brush)
    importlib.reload(slice_cut)
    importlib.reload(mesh_tools)
    importlib.reload(knife)
    importlib.reload(strip_edit)
    importlib.reload(face_mode)
    importlib.reload(point_mode)
    importlib.reload(prefs)
    importlib.reload(operators)
else:
    import bpy  # only needed here as the "already loaded" marker tested above

    from . import (
        core,
        keymap,
        draw,
        patterns,
        surface,
        retopo,
        capture,
        brush,
        slice_cut,
        mesh_tools,
        knife,
        strip_edit,
        face_mode,
        point_mode,
        prefs,
        operators,
    )


def register():
    prefs.register()
    operators.register()


def unregister():
    operators.unregister()
    prefs.unregister()
