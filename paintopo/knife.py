"""Knife (works in Point mode and Face mode): click a polyline on screen with RMB; it cuts the retopo mesh along
the view direction, but only when Enter is pressed.

  RMB click    add a knife point (near a mesh vertex it sticks to the vertex)
  RMB drag     pull a straight segment (from where it was pressed to where it was released)
  Enter        cut as previewed (only the faces that can be seen); Esc cancels
Each segment of the knife line = the cutting plane holding the view rays at both ends of that segment (same as the
Alt slice); a point is added wherever it crosses a mesh edge; two consecutive cut points on the same face get an
edge between them, which splits the face. The part of the knife line that stops in the middle of a face does not
cut (no dangling point is left behind).
Points are stored in world space: turn the view halfway through and the knife line still lies on the model.
"""

import math

import bmesh

from . import slice_cut
from .draw import COLOR_KNIFE
from .mesh_tools import PICK_PX

DRAG_PX = 8.0        # RMB moved further than this between press and release = a straight segment
VERT_SNAP_PX = 4.0     # the knife line is closer than this to a vertex on screen,
VERT_SNAP_FRAC = 0.12  # and closer than this fraction of its shortest edge: the line goes straight through the vertex


class Knife:
    def __init__(self, ctx):
        self.ctx = ctx
        self.pts = []        # knife points (world space)
        self.press = None    # RMB held: screen position of the press
        self.cursor = None   # cursor (the last previewed segment follows it)
        self._cache = None   # (key, entries, pairs)

    @property
    def active(self):
        return bool(self.pts) or self.press is not None

    def clear(self):
        self.pts = []
        self.press = None
        self._cache = None

    # ------------------------------------------------------------------ Adding points

    def _to3d(self, co):
        """Screen position → world space: on a mesh vertex > hit on the high-poly > depth of the previous point."""
        ctx = self.ctx
        rm = ctx.rm
        scr = rm.screen(ctx.view, ctx.surface, ctx.tol)
        best, bd = None, ctx.view.px(PICK_PX)
        for v in rm.bm.verts:
            s = scr[v.index]
            if s is not None and (s - co).length < bd:
                best, bd = v, (s - co).length
        if best is not None:
            return rm.co(best).copy()
        hit = ctx.view.hit(ctx.surface, co)
        if hit is not None:
            return hit[0].copy()
        ref = self.pts[-1] if self.pts else ctx.surface.mw.translation
        return ctx.view.at_depth(co, ref)

    def on_press(self, co):
        self.press = co.copy()
        self.cursor = co.copy()
        if self.pts:
            s = self.ctx.view.to2d(self.pts[-1])
            if s is not None and (s - co).length < self.ctx.view.px(3.0):
                return  # pressing again at the same position (e.g. a double-click) does not add the point twice
        self.pts.append(self._to3d(co))
        self._cache = None

    def on_release(self, co):
        """RMB released: dragged far enough = one more point at the release position (a straight segment)."""
        if self.press is None:
            return
        if (co - self.press).length >= self.ctx.view.px(DRAG_PX):
            self.pts.append(self._to3d(co))
            self._cache = None
        self.press = None

    def on_move(self, co):
        self.cursor = co.copy()

    # ------------------------------------------------------------------ Computing the cut points

    def _plan(self):
        """The cut points (in the order of the knife line) and the pairs of cut points to connect.

        entries: [("v", vertex, position) or ("e", edge, fraction measured from e.verts[0], position)]
        pairs: [(i, j)], entries[i] and entries[j] are on the same face (the cut joins them with an edge)
        """
        ctx = self.ctx
        rm, view, surf = ctx.rm, ctx.view, ctx.surface
        key = (rm.version, view.key(), tuple(tuple(round(x, 7) for x in p) for p in self.pts))
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1], self._cache[2]
        entries = []
        # A knife point that sits on a vertex: the vertex lies exactly on the cutting plane (the tolerance covers
        # the error of projecting back and forth)
        eps = surf.size * 1e-5
        co = {v: rm.co(v) for v in rm.bm.verts}
        for p, q in zip(self.pts, self.pts[1:]):
            a, b = view.to2d(p), view.to2d(q)
            if a is None or b is None:
                continue
            plane = slice_cut.plane_from_line(view, a, b)
            if plane is None:
                continue
            pc, pn = plane
            ab = b - a
            L2 = ab.length_squared
            dist = {v: (c - pc).dot(pn) for v, c in co.items()}

            def where(X):
                s = view.to2d(X)
                if s is None:
                    return None
                t = (s - a).dot(ab) / L2
                if t < -1e-6 or t > 1 + 1e-6 or not view.visible(X, surf, ctx.tol):
                    return None
                return t

            # Edges cut by the knife line (their two ends are on opposite sides of the cutting plane)
            cross = []
            for e in rm.bm.edges:
                if not e.link_faces:
                    continue
                d0, d1 = dist[e.verts[0]], dist[e.verts[1]]
                if abs(d0) <= eps or abs(d1) <= eps or (d0 > 0) == (d1 > 0):
                    continue
                cross.append(e)
            # Vertices: exactly on the cutting plane, or very near the knife line on screen (closer than VERT_SNAP_PX
            # and closer than VERT_SNAP_FRAC of its shortest edge) → the knife line goes straight through the vertex,
            # and its edges are not cut separately (no sliver and no extra point is left behind)
            scr = {}

            def s2(v):
                if v not in scr:
                    scr[v] = view.to2d(co[v])
                return scr[v]

            snap, ab_len = view.px(VERT_SNAP_PX), math.sqrt(L2)
            cand = {v for v, d in dist.items() if abs(d) <= eps and v.link_faces}
            cand.update(v for e in cross for v in e.verts)
            seg, on_vert = [], set()
            for v in cand:
                if abs(dist[v]) > eps:
                    sv = s2(v)
                    if sv is None:
                        continue
                    lim = snap
                    for le in v.link_edges:
                        so = s2(le.other_vert(v))
                        if so is not None:
                            lim = min(lim, VERT_SNAP_FRAC * (so - sv).length)
                    if abs((sv - a).cross(ab)) / ab_len >= lim:
                        continue
                t = where(co[v])
                if t is not None:
                    seg.append((t, ("v", v, co[v])))
                    on_vert.add(v)
            for e in cross:
                v0, v1 = e.verts
                if v0 in on_vert or v1 in on_vert:
                    continue
                d0, d1 = dist[v0], dist[v1]
                f = d0 / (d0 - d1)
                X = co[v0].lerp(co[v1], f)
                t = where(X)
                if t is not None:
                    seg.append((t, ("e", e, f, X)))
            seg.sort(key=lambda x: x[0])
            for _t, it in seg:
                if entries and it[0] == "v" and entries[-1][0] == "v" and entries[-1][1] is it[1]:
                    continue  # knife point exactly on a vertex: the segments before and after it both cut it
                entries.append(it)

        def faces(it):
            return set(it[1].link_faces)

        pairs = []
        for i in range(len(entries) - 1):
            a, b = entries[i], entries[i + 1]
            if a[0] == "v" and b[0] == "v" and rm.bm.edges.get((a[1], b[1])) is not None:
                continue  # the two vertices are already joined by an edge
            if faces(a) & faces(b):
                pairs.append((i, i + 1))
        self._cache = (key, entries, pairs)
        return entries, pairs

    def cuts(self):
        """How many new edges the cut will make."""
        if len(self.pts) < 2:
            return 0
        return len(self._plan()[1])

    def apply(self):
        """Cut as previewed: returns the number of edges added."""
        if len(self.pts) < 2:
            self.clear()
            return 0
        entries, pairs = self._plan()
        ctx = self.ctx
        rm, surf = ctx.rm, ctx.surface
        bm = rm.bm
        used = {i for pr in pairs for i in pr}
        if not used:
            self.clear()
            return 0
        # 1. Cut points on edges: an edge that is cut several times is split in order, starting from the verts[0] end
        by_edge = {}
        for i in sorted(used):
            it = entries[i]
            if it[0] == "e":
                by_edge.setdefault(it[1], []).append((it[2], i))
        vert_of = {}
        for e, lst in by_edge.items():
            if not e.is_valid:
                continue
            v0, v1 = e.verts
            lst.sort()
            cur, start, done = e, v0, 0.0
            for f, i in lst:
                if cur is None or 1.0 - done < 1e-9:
                    break
                _ne, nv = bmesh.utils.edge_split(cur, start, (f - done) / (1.0 - done))
                vert_of[i] = nv
                cur, start, done = bm.edges.get((nv, v1)), nv, f
        for nv in vert_of.values():
            hit = surf.nearest(rm.co(nv))
            if hit is not None:
                rm.set_co(nv, hit[0])

        def vert(i):
            it = entries[i]
            return it[1] if it[0] == "v" else vert_of.get(i)

        # 2. Add an edge between each pair of cut points (splitting the face they share)
        made = 0
        for i, j in pairs:
            a, b = vert(i), vert(j)
            if a is None or b is None or a is b or not a.is_valid or not b.is_valid:
                continue
            if bm.edges.get((a, b)) is not None:
                continue
            common = [f for f in a.link_faces if b in f.verts]
            if not common:
                continue
            try:
                bmesh.utils.face_split(common[0], a, b)
                made += 1
            except ValueError:
                pass
        rm.changed()
        self.clear()
        return made

    # ------------------------------------------------------------------ Display

    def status(self):
        n = self.cuts()
        return (f"knife | {len(self.pts)} point(s), {n} cut(s) | RMB = add point (drag = line)"
                f" | Enter = cut, Esc = cancel")

    def draw(self, p):
        """3D: the new edges the cut will make, and the cut points."""
        if len(self.pts) < 2:
            return
        entries, pairs = self._plan()
        p.lines([x for i, j in pairs for x in (entries[i][-1], entries[j][-1])], COLOR_KNIFE, 3.0)
        p.points([entries[i][-1] for i in sorted({k for pr in pairs for k in pr})], COLOR_KNIFE, 7.0)

    def draw_2d(self, p):
        """2D: knife line (solid between clicked points, faint from the last one to the cursor) and knife points."""
        view = self.ctx.view
        scr = [view.to2d(q) for q in self.pts]
        scr = [s for s in scr if s is not None]
        if not scr:
            return
        line = [x for a, b in zip(scr, scr[1:]) for x in (a, b)]
        p.lines(line, (COLOR_KNIFE[0], COLOR_KNIFE[1], COLOR_KNIFE[2], 0.9), 1.5)
        if self.cursor is not None:
            p.lines([scr[-1], self.cursor], (COLOR_KNIFE[0], COLOR_KNIFE[1], COLOR_KNIFE[2], 0.45), 1.0)
        p.points(scr, (1.0, 1.0, 1.0, 0.95), 7.0)
