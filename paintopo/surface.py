"""Queries on the high-poly surface (relies on mathutils.bvhtree)."""

import math

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import core


class Surface:
    """BVH of the Source high-poly; callers always work in world space.

    BVHTree.FromObject builds the tree in the object's local space (built in C, fast even with millions of faces);
    a query converts the ray / point to local space and the result back to world space.
    """

    def __init__(self, obj, depsgraph):
        self.obj = obj
        self.bvh = BVHTree.FromObject(obj, depsgraph)
        self.mw = obj.matrix_world.copy()
        self.imw = self.mw.inverted()
        self.imw3 = self.imw.to_3x3()
        self.nmat = self.imw3.transposed()  # normals use the inverse transpose
        self.size = max(obj.dimensions) or 1.0
        self._tris = None

    def tri_arrays(self):
        """High-poly vertices (local space, float64 (n, 3)) and triangles (int (m, 3)), numpy; built on first use."""
        if self._tris is None:
            ob = self.obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            me = ob.to_mesh()
            try:
                me.calc_loop_triangles()
                co = np.empty(len(me.vertices) * 3, np.float32)
                me.vertices.foreach_get("co", co)
                tri = np.empty(len(me.loop_triangles) * 3, np.int32)
                me.loop_triangles.foreach_get("vertices", tri)
            finally:
                ob.to_mesh_clear()
            self._tris = (co.reshape(-1, 3).astype(np.float64), tri.reshape(-1, 3))
        return self._tris

    def _to_world(self, loc, nor):
        return self.mw @ loc, (self.nmat @ nor).normalized()

    def ray_cast(self, origin, direction):
        loc, nor, _idx, _dist = self.bvh.ray_cast(
            self.imw @ origin, (self.imw3 @ direction).normalized())
        if loc is None:
            return None
        return self._to_world(loc, nor)

    def nearest(self, p):
        loc, nor, _idx, _dist = self.bvh.find_nearest(self.imw @ p)
        if loc is None:
            return None
        return self._to_world(loc, nor)

    def normal(self, p):
        hit = self.nearest(p)
        return hit[1] if hit is not None else Vector((0.0, 0.0, 1.0))

    def project(self, p, normal=None):
        """Project onto the surface: with an expected normal, cast a ray back along it from the outside; the nearest
        point is used only when that ray misses.
        """
        near = self.nearest(p)
        if near is None:
            return None
        if normal is None or normal.length < 1e-9:
            return near
        n = normal.normalized()
        depth = (near[0] - p).length
        reach = depth * 3.0 + self.size * 1e-4
        hit = self.ray_cast(p + n * reach, -n)
        if hit is not None and (hit[0] - p).length < reach * 1.5:
            return hit
        return near

    def line(self, a, b, segments, na=None, nb=None):
        """A "straight line" a→b on the surface: sample the 3D segment and project each sample; both ends stay put."""
        segments = max(1, int(segments))
        out = [a.copy()]
        for k in range(1, segments):
            t = k / segments
            p = a.lerp(b, t)
            n = na.lerp(nb, t) if na is not None and nb is not None else None
            hit = self.project(p, n)
            out.append(hit[0] if hit is not None else p)
        out.append(b.copy())
        return out

    def resample_on(self, pts, spacing):
        """Resample at equal arc length in 3D; inner points are projected back onto the surface, both ends stay put."""
        segments = max(2, math.ceil(core.polyline_length(pts) / max(spacing, 1e-9)))
        out = core.resample(pts, segments)
        for i in range(1, len(out) - 1):
            hit = self.nearest(out[i])
            if hit is not None:
                out[i] = hit[0]
        return out
