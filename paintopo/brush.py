"""點模式和面模式共用的平滑筆刷。

- 白色：在網格上按 Shift，內部平滑，邊界不動
- 黃色：在網格外（沒有預覽的地方）按下 Shift，邊界一起平滑（沿著邊界順，尖角不動）；
  Shift 按著不放就一直是黃色，放開才解除
- 筆刷大小存在 ToolContext.brush_px，兩種模式共用
"""

import math

from mathutils import Vector

CORNER_DEG = 115.0   # 邊界平滑時，比這個角度還尖的角不動
MIN_PX, MAX_PX = 10.0, 400.0


def border_movable(rm, v):
    """邊界平滑時能動的點：剛好接兩條邊界邊（只有一邊有面，或兩邊都沒面的一圈邊），而且不是尖角。"""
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
    """在螢幕位置 co 刷一下。scr：按下時的頂點螢幕座標（拖曳中不重算，筆刷範圍才穩定）。"""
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
    """白圈：邊界不動；黃圈：連邊界一起平滑。"""
    from .draw import COLOR_LOOP
    r = ctx.view.px(ctx.brush_px)
    ring = [Vector((center[0] + r * math.cos(a * math.pi / 24), center[1] + r * math.sin(a * math.pi / 24)))
            for a in range(49)]
    color = COLOR_LOOP if border else (1.0, 1.0, 1.0, 0.8)
    p.lines([x for i in range(48) for x in (ring[i], ring[i + 1])], color, 1.5)
