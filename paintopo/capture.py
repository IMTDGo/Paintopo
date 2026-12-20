"""View helpers and stroke capture (shared by the three modes)."""

import math

import bpy
from bpy_extras import view3d_utils
from mathutils import Vector

from . import core


def ui_scale():
    """UI scale factor: on 4K / high-DPI screens the pixel thresholds have to grow with it. In background mode it
    is 0, which is treated as 1.
    """
    try:
        s = bpy.context.preferences.system.ui_scale
    except (AttributeError, ReferenceError):
        s = 0.0
    return s if s > 0.0 else 1.0


class View:
    def __init__(self, region, rv3d, scale=1.0):
        self.region = region
        self.rv3d = rv3d
        self.scale = scale

    def to2d(self, p):
        return view3d_utils.location_3d_to_region_2d(self.region, self.rv3d, p)

    def ray(self, co):
        return (view3d_utils.region_2d_to_origin_3d(self.region, self.rv3d, co),
                view3d_utils.region_2d_to_vector_3d(self.region, self.rv3d, co))

    def at_depth(self, co, p):
        return view3d_utils.region_2d_to_location_3d(self.region, self.rv3d, co, p)

    def hit(self, surface, co):
        o, d = self.ray(co)
        return surface.ray_cast(o, d)

    def eye_forward(self):
        """(eye position, view direction); an orthographic view has eye position None (same direction everywhere)."""
        vi = self.rv3d.view_matrix.inverted()
        fwd = -(vi.to_3x3() @ Vector((0.0, 0.0, 1.0)))
        return (vi.translation.copy() if self.rv3d.is_perspective else None), fwd.normalized()

    def key(self):
        m = self.rv3d.perspective_matrix
        return (self.region.width, self.region.height,
                tuple(round(x, 6) for row in m for x in row))

    def visible(self, p, surface, tol):
        """Whether p is visible, i.e. not hidden by the high-poly (tol: how deep it may be buried in the surface)."""
        s = self.to2d(p)
        if s is None:
            return False
        o, d = self.ray(s)
        hit = surface.ray_cast(o, d)
        if hit is None:
            return True
        return (hit[0] - o).dot(d) >= (p - o).dot(d) - tol

    def px(self, n):
        return n * self.scale


class StrokeCapture:
    """Ray-cast each point as the mouse drags; on release resample and smooth in screen space, then ray-cast again.

    Smoothing in 3D instead goes wrong: where the stroke crosses a hollow or an occlusion edge the depth jumps,
    the smoothed points float in the air, and projecting them back folds the line into spikes.
    """

    MIN_SAMPLE_PX = 3.0

    def __init__(self, view, surface):
        self.view = view
        self.surface = surface
        self.pts = []
        self.pts2d = []

    def add(self, co):
        co = Vector(co)
        if self.pts2d and (co - self.pts2d[-1]).length < self.view.px(self.MIN_SAMPLE_PX):
            return
        hit = self.view.hit(self.surface, co)
        if hit is not None:
            self.pts.append(hit[0])
            self.pts2d.append(co)

    def valid(self):
        return len(self.pts) >= 2 and core.polyline_length(self.pts2d) > self.view.px(6.0)

    def polyline(self, start=None, end=None, reach=60.0):
        """Return the 3D polyline lying on the surface; start / end give the exact positions of its two ends (the
        nodes that were snapped to).

        When snapping, the part of the stroke beyond the point closest to the snap target, searched within
        reach pixels of that end (the overshoot), is trimmed off; otherwise the line would shoot past the node
        and fold back to it, leaving a small hook.
        """
        view = self.view
        pts2d = list(self.pts2d)
        reach = view.px(reach)
        s0 = view.to2d(start) if start is not None else None
        s1 = view.to2d(end) if end is not None else None
        if s0 is not None:
            cum, best, i0 = 0.0, None, 0
            for i, co in enumerate(pts2d[:-1]):
                if i:
                    cum += (co - pts2d[i - 1]).length
                if cum > reach:
                    break
                d = (co - s0).length
                if best is None or d < best:
                    best, i0 = d, i
            pts2d = pts2d[i0:]
        if s1 is not None and len(pts2d) > 2:
            cum, best, i1 = 0.0, None, len(pts2d) - 1
            for i in range(len(pts2d) - 1, 0, -1):
                if i < len(pts2d) - 1:
                    cum += (pts2d[i] - pts2d[i + 1]).length
                if cum > reach:
                    break
                d = (pts2d[i] - s1).length
                if best is None or d < best:
                    best, i1 = d, i
            pts2d = pts2d[:max(i1, 1) + 1]
        if s0 is not None:
            pts2d[0] = s0
        if s1 is not None:
            pts2d[-1] = s1
        segments = max(2, math.ceil(core.polyline_length(pts2d) / view.px(6.0)))
        pts2d = core.smooth(core.resample(pts2d, segments), iterations=3)
        inner = []
        for co in pts2d[1:-1]:
            hit = view.hit(self.surface, co)
            if hit is not None:
                inner.append(hit[0])
        first = start if start is not None else self.pts[0]
        last = end if end is not None else self.pts[-1]
        return [first.copy()] + inner + [last.copy()]
