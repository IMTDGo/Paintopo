"""Smooth brush shared by Point mode and Face mode.

- White: Shift pressed over the mesh; the interior is smoothed, the border stays put
- Yellow: Shift pressed off the mesh (where nothing is previewed); the border is smoothed too (it slides along
  the border, sharp corners stay put); it stays yellow for as long as Shift is held and ends on release
- The brush size is stored in ToolContext.brush_px and shared by both modes
"""

import math

from mathutils import Vector

from .draw import COLOR_LOOP

CORNER_DEG = 115.0   # when smoothing the border, corners sharper than this angle stay put
MIN_PX, MAX_PX = 10.0, 400.0


def border_movable(rm, v):
    """A vertex that border smoothing may move: it joins exactly two border edges (edges with a face on one side
    only, or a loop of edges with no face on either side) and is not a sharp corner.
    """
    nb = [e.other_vert(v) for e in v.link_edges if len(e.link_faces) <= 1]
    if len(nb) != 2:
        return False
    p = rm.co(v)
    a, b = rm.co(nb[0]) - p, rm.co(nb[1]) - p
    if a.length < 1e-12 or b.length < 1e-12:
        return False
    return math.degrees(a.angle(b)) >= CORNER_DEG


def resize(ctx, up):
    ctx.brush_px = max(MIN_PX, min(MAX_PX, ctx.brush_px * (0.9 if up else 1.0 / 0.9)))


def relax_at(ctx, scr, co, border):
    """One brush dab at screen position co. scr: screen coordinates of the vertices at press time (not recomputed
    during the drag, which keeps the brush area stable).
    """
    rm = ctx.rm
    R = ctx.view.px(ctx.brush_px)
    verts, weights = [], []
    for v in rm.bm.verts:
        s = scr[v.index] if v.index < len(scr) else None
        if s is None or not v.link_edges:
            continue
        if rm.is_open(v) and not (border and border_movable(rm, v)):
            continue
        d = (s - co).length
        if d < R:
            verts.append(v)
            weights.append(1.0 - (d / R) ** 2)
    if verts:
        rm.relax(verts, ctx.surface, 0.5, weights)
        rm.changed()
    return verts


def draw_ring(p, ctx, center, border):
    """White ring: the border stays put; yellow ring: the border is smoothed too."""
    r = ctx.view.px(ctx.brush_px)
    ring = [Vector((center[0] + r * math.cos(a * math.pi / 24), center[1] + r * math.sin(a * math.pi / 24)))
            for a in range(49)]
    color = COLOR_LOOP if border else (1.0, 1.0, 1.0, 0.8)
    p.lines([x for i in range(48) for x in (ring[i], ring[i + 1])], color, 1.5)
