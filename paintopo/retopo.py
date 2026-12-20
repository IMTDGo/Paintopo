"""Editing layer of the retopo mesh (the target object): the three modes share one BMesh.

- After every change, changed() writes it back to the object, so the viewport shows it at once.
- snapshot() / restore() are for Ctrl+Z inside the tool.
- screen() caches each vertex's screen coordinates and whether it is hidden behind the high-poly (recomputed only
  when the view or the mesh changed).
- cull = True (backface culling is on): faces turned away from the camera cannot be picked, and points that are
  only on such faces are treated as not visible either.
"""

import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree


class RetopoMesh:
    def __init__(self, obj):
        self.obj = obj
        self.bm = bmesh.new()
        self.bm.from_mesh(obj.data)
        self.mw = obj.matrix_world.copy()
        self.imw = self.mw.inverted()
        self.imw3 = self.imw.to_3x3()
        scale = self.mw.to_scale()
        self.local_scale = 1.0 / max(1e-9, max(abs(scale.x), abs(scale.y), abs(scale.z)))
        self.version = 0
        self._bvh = None
        self._screen = None
        self._screen_key = None
        self._front = None
        self._front_key = None
        self.cull = False
        self._lookup()

    # ------------------------------------------------------------------ Basics

    def _lookup(self):
        self.bm.verts.ensure_lookup_table()
        self.bm.edges.ensure_lookup_table()
        self.bm.faces.ensure_lookup_table()
        self.bm.verts.index_update()
        self.bm.edges.index_update()
        self.bm.faces.index_update()

    def changed(self):
        self.bm.normal_update()
        self._lookup()
        self.bm.to_mesh(self.obj.data)
        self.obj.data.update()
        self.version += 1
        self._bvh = None
        self._screen = None
        self._screen_key = None

    def free(self):
        self.bm.free()

    def stats(self):
        """(vertices, edges, faces, triangles). The sidebar panel asks on every redraw: if the mesh did not change,
        the last result is reused.
        """
        bm = self.bm
        key = (self.version, id(bm), len(bm.verts), len(bm.edges), len(bm.faces))
        if getattr(self, "_stats_key", None) != key:
            self._stats_key = key
            self._stats = (len(bm.verts), len(bm.edges), len(bm.faces),
                           sum(len(f.verts) - 2 for f in bm.faces))
        return self._stats

    def snapshot(self):
        return self.bm.copy()

    def restore(self, snap):
        self.bm.free()
        self.bm = snap
        self.changed()

    def co(self, v):
        return self.mw @ v.co

    def set_co(self, v, p):
        v.co = self.imw @ p

    def new_vert(self, p):
        return self.bm.verts.new(self.imw @ p)

    @staticmethod
    def is_open(v):
        """A vertex that can still grow new faces: a loose vertex, or one on the border."""
        if not v.link_edges:
            return True
        return any(len(e.link_faces) < 2 for e in v.link_edges)

    @staticmethod
    def is_loose(v):
        return not v.link_edges

    # ------------------------------------------------------------------ Queries

    def front_faces(self, view):
        """Faces that face the camera (a set of indices); recomputed only when the view or the mesh changed."""
        key = (self.version, view.key())
        if key != self._front_key:
            eye, fwd = view.eye_forward()
            nm = self.imw3.transposed()
            front = set()
            for f in self.bm.faces:
                n = nm @ f.normal
                d = (self.mw @ f.calc_center_median() - eye) if eye is not None else fwd
                if n.dot(d) < 0.0:
                    front.add(f.index)
            self._front, self._front_key = front, key
        return self._front

    def is_front(self, face, view):
        return face.index in self.front_faces(view)

    def screen(self, view, surface, tol):
        """Screen coordinates of every vertex (None where it is not visible), indexed like bm.verts.
        With backface culling on, a vertex connected only to faces turned away from the camera is None as well
        (it cannot be picked or snapped to).
        """
        key = (self.version, view.key(), self.cull)
        if key != self._screen_key:
            out = []
            for v in self.bm.verts:
                p = self.co(v)
                s = view.to2d(p)
                if s is not None and not (0 <= s.x <= view.region.width and 0 <= s.y <= view.region.height):
                    s = None
                if s is not None and not view.visible(p, surface, tol):
                    s = None
                out.append(s)
            if self.cull and self.bm.faces:
                front = self.front_faces(view)
                for v in self.bm.verts:
                    if out[v.index] is not None and v.link_faces and \
                            not any(f.index in front for f in v.link_faces):
                        out[v.index] = None
            self._screen = out
            self._screen_key = key
        return self._screen

    def bvh(self):
        if self._bvh is None:
            self._bvh = BVHTree.FromBMesh(self.bm)
        return self._bvh

    def ray_face(self, origin, direction):
        if not self.bm.faces:
            return None
        loc, _nor, idx, _dist = self.bvh().ray_cast(self.imw @ origin, (self.imw3 @ direction).normalized())
        if idx is None:
            return None
        return self.bm.faces[idx], self.mw @ loc

    def distance_to_faces(self, p):
        if not self.bm.faces:
            return None
        loc, _nor, _idx, _dist = self.bvh().find_nearest(self.imw @ p)
        if loc is None:
            return None
        return (self.mw @ loc - p).length

    def boundary_loops(self):
        """Border loops: [[BMVert...]] in face winding order (closed, the start is not repeated at the end)."""
        loops = []
        seen = set()
        for e0 in self.bm.edges:
            if len(e0.link_faces) != 1 or e0.index in seen:
                continue
            seen.add(e0.index)
            lp = e0.link_loops[0]
            start, cur = lp.vert, lp.link_loop_next.vert
            verts = [start]
            ok = True
            while cur is not start:
                verts.append(cur)
                nxt = None
                for e in cur.link_edges:
                    if len(e.link_faces) == 1 and e.index not in seen:
                        nxt = e
                        break
                if nxt is None:
                    ok = False
                    break
                seen.add(nxt.index)
                cur = nxt.other_vert(cur)
            if ok and len(verts) >= 3:
                loops.append(verts)
        return loops

    # ------------------------------------------------------------------ Editing

    def add_patch(self, patch, surface, weld):
        """Write a PatchMesh into the mesh and weld its border to the existing open vertices."""
        if not patch.faces:
            return 0
        existing = [v for v in self.bm.verts if self.is_open(v)]
        verts = [self.new_vert(p) for p in patch.verts]

        # Face orientation: majority vote against the high-poly normals (each patch is consistent inside anyway)
        votes = 0
        step = max(1, len(patch.faces) // 12)
        for f in patch.faces[::step]:
            a, b, c, d = (patch.verts[i] for i in f)
            n = (c - a).cross(d - b)
            hit = surface.nearest((a + b + c + d) * 0.25)
            if hit is not None:
                votes += 1 if n.dot(hit[1]) >= 0 else -1
        flip = votes < 0

        made = 0
        for f in patch.faces:
            vs = [verts[i] for i in f]
            if flip:
                vs.reverse()
            try:
                self.bm.faces.new(vs)
                made += 1
            except ValueError:
                pass
        bmesh.ops.remove_doubles(self.bm, verts=verts + existing, dist=weld * self.local_scale)
        self.changed()
        return made

    def make_face(self, verts, surface):
        """Build a face from 4 vertices, oriented along the high-poly normal. Returns None if it already exists."""
        pts = [self.co(v) for v in verts]
        n = (pts[2] - pts[0]).cross(pts[3] - pts[1])
        hit = surface.nearest(sum(pts, Vector()) / 4)
        if hit is not None and n.dot(hit[1]) < 0:
            verts = list(reversed(verts))
        for a, b in zip(verts, verts[1:] + verts[:1]):
            e = self.bm.edges.get((a, b))
            if e is not None and len(e.link_faces) >= 2:
                return None
        try:
            return self.bm.faces.new(verts)
        except ValueError:
            return None

    def relax(self, verts, surface, factor=0.5, weights=None):
        """Tangential Laplacian smoothing; only the vertices passed in are moved, then projected back onto the surface.

        A vertex on the border is averaged only with its two border neighbors (it slides along the border), and
        one extra reversed Taubin step is done so that the border does not shrink inward the more it is smoothed.
        """
        n = self._relax_pass(verts, surface, factor, weights)
        border = [k for k, v in enumerate(verts) if self.is_open(v)]
        if border:
            self._relax_pass([verts[k] for k in border], surface, -factor * 1.06,
                             [weights[k] for k in border] if weights is not None else None)
        return n

    def _relax_pass(self, verts, surface, factor, weights):
        moved = []
        for k, v in enumerate(verts):
            if self.is_open(v):
                nb = [e.other_vert(v) for e in v.link_edges if len(e.link_faces) <= 1]
                if len(nb) != 2:
                    continue
            else:
                nb = [e.other_vert(v) for e in v.link_edges]
            if not nb:
                continue
            p = self.co(v)
            avg = sum((self.co(o) for o in nb), Vector()) / len(nb)
            w = factor * (weights[k] if weights is not None else 1.0)
            d = (avg - p) * w
            n = surface.normal(p)
            d -= n * d.dot(n)
            moved.append((v, p + d))
        for v, p in moved:
            hit = surface.nearest(p)
            self.set_co(v, hit[0] if hit is not None else p)
        return len(moved)
