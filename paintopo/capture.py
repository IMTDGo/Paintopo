"""視角工具與筆畫擷取（三種模式共用）。"""

import math

import bpy
from bpy_extras import view3d_utils
from mathutils import Vector

from . import core


def ui_scale():
    """介面縮放倍率：4K / 高 DPI 螢幕上像素門檻要跟著放大。背景模式下是 0，當 1 用。"""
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
        """(相機位置, 視線方向)；正交視角的相機位置是 None（視線方向處處一樣）。"""
        vi = self.rv3d.view_matrix.inverted()
        fwd = -(vi.to_3x3() @ Vector((0.0, 0.0, 1.0)))
        return (vi.translation.copy() if self.rv3d.is_perspective else None), fwd.normalized()

    def key(self):
        m = self.rv3d.perspective_matrix
        return (self.region.width, self.region.height,
                tuple(round(x, 6) for row in m for x in row))

    def visible(self, p, surface, tol):
        """p 有沒有被高模擋住（tol：容許埋進表面的深度）。"""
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
    """滑鼠拖曳時逐點 raycast；放開後在螢幕空間重取樣、平滑，再 raycast 一次。

    在 3D 裡平滑的話，經過凹陷 / 遮擋邊界時深度會跳，平滑後的點懸空，投影回去會折出尖刺。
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
        """回傳貼在表面上的 3D 折線；start / end 指定頭尾的確切位置（吸附到的節點）。

        吸附時，頭尾 reach 像素內離吸附點最近的地方之外那一截（畫過頭的線頭）會被裁掉，
        不然接到節點時會先衝過去再折回來，形成一個小鉤子。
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
