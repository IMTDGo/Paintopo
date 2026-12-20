"""Mesh tools shared by Point mode and Face mode: picking points / edges, and marking points, edges and faces
for deletion with Ctrl+Shift.

  Ctrl+Shift over the mesh   red mark on a point / edge / face (point > edge > face; a face only when the cursor is
                             in the middle of it)
  Ctrl+Shift+LMB drag        keeps marking the same kind, deleted only when LMB is released; isolated edges and
                             points left behind by the deletion are removed with it;
                             deleting an inner edge = merging the faces on both sides
"""

import bmesh

from .draw import COLOR_DELETE, COLOR_DELETE_LINE

PICK_PX = 14.0


def point_seg_2d(p, a, b):
    """Distance from point p to segment ab, and the position t (0–1) of the closest point on the segment."""
    ab = b - a
    L2 = ab.length_squared
    t = 0.0 if L2 <= 0 else max(0.0, min(1.0, (p - a).dot(ab) / L2))
    return (a + ab * t - p).length, t


class MeshPick:
    """Needs self.ctx (ToolContext)."""

    @property
    def rm(self):
        return self.ctx.rm

    def _screen(self):
        ctx = self.ctx
        return ctx.rm.screen(ctx.view, ctx.surface, ctx.tol)

    def _find_vert(self, co, only_open=False, loose=False, skip=(), radius=None):
        scr = self._screen()
        best, bd = None, radius or self.ctx.view.px(PICK_PX)
        for v in self.rm.bm.verts:
            s = scr[v.index]
            if s is None or v in skip:
                continue
            if loose and v.link_edges:
                continue
            if only_open and not self.rm.is_open(v):
                continue
            d = (s - co).length
            if d < bd:
                best, bd = v, d
        return best

    def _find_edge(self, co, need_quad=False, radius=None):
        scr = self._screen()
        best, bd = None, radius or self.ctx.view.px(PICK_PX)
        for e in self.rm.bm.edges:
            a, b = scr[e.verts[0].index], scr[e.verts[1].index]
            if a is None or b is None:
                continue
            if need_quad and not any(len(f.verts) == 4 for f in e.link_faces):
                continue
            d, t = point_seg_2d(co, a, b)
            if d < bd:
                best, bd = (e, t), d
        return best

    # ------------------------------------------------------------------ Ctrl+Shift: mark for deletion

    def _delete_target(self, co, what=None):
        """What Ctrl+Shift points at: point > edge > face. If what is given, only that kind is looked for (used to
        keep marking during a drag).

        When the face is small on screen, the pick radii of points and edges shrink with it (to at most
        30% / 15% of the face size), and the face is only picked with the cursor in the middle of it; when an
        edge is short, the point radius shrinks too (to at most 30% of the edge length).
        """
        view = self.ctx.view
        r = self.ctx.face_under(co)
        face = r[0] if r is not None else None
        rv, re_ = view.px(PICK_PX * 0.75), view.px(PICK_PX * 0.5)
        if face is not None and what is None:
            scr = self._screen()
            ss = [scr[v.index] for v in face.verts]
            if all(x is not None for x in ss):
                size = sum((ss[i] - ss[i - 1]).length for i in range(len(ss))) / len(ss)
                rv, re_ = min(rv, size * 0.3), min(re_, size * 0.15)
        if what is None:
            # The edge is short on screen (e.g. a dense edge loop): the point pick radius is at most 30% of the edge
            # length, so pointing at the middle of the edge picks the edge
            near = self._find_edge(co, radius=re_)
            if near is not None:
                scr = self._screen()
                a, b = scr[near[0].verts[0].index], scr[near[0].verts[1].index]
                rv = min(rv, (a - b).length * 0.3)
        if what in (None, "vert"):
            v = self._find_vert(co, radius=rv)
            if v is not None:
                return {"kind": "del", "what": "vert", "elem": v}
            if what == "vert":
                return None
        if what in (None, "edge"):
            found = self._find_edge(co, radius=re_)
            if found is not None:
                return {"kind": "del", "what": "edge", "elem": found[0]}
            if what == "edge":
                return None
        if face is None:
            return None
        return {"kind": "del", "what": "face", "elem": face}

    @staticmethod
    def _delete_begin(target, co):
        """Ctrl+Shift+LMB pressed: start one round of marking (the dict goes to _mark / _apply_delete)."""
        return {"kind": "delete", "what": target["what"] if target else None,
                "marked": [target["elem"]] if target else [],
                "seen": {target["elem"]} if target else set(), "last": co.copy()}

    def _mark(self, co, dr):
        """During the drag, add the points / edges / faces passed over to the marks (one kind only); when the mouse
        moves fast, extra samples are taken along the way.

        Returns what the cursor points at now (for the hover display).
        """
        last = dr["last"]
        steps = max(1, min(64, int((co - last).length / self.ctx.view.px(6.0))))
        scr = self._screen()
        for k in range(1, steps + 1):
            q = last.lerp(co, k / steps)
            tgt = self._delete_target(q, dr["what"])
            if tgt is None:
                continue
            if dr["what"] == "edge" and tgt["elem"] not in dr["seen"]:
                # Dragging along an edge loop past a vertex, several edges meet there at about the same distance:
                # mark an edge only in its middle part, so the crossing edges do not get marked
                a, b = scr[tgt["elem"].verts[0].index], scr[tgt["elem"].verts[1].index]
                if a is not None and b is not None and not 0.15 <= point_seg_2d(q, a, b)[1] <= 0.85:
                    continue
            dr["what"] = tgt["what"]
            if tgt["elem"] not in dr["seen"]:
                dr["seen"].add(tgt["elem"])
                dr["marked"].append(tgt["elem"])
        dr["last"] = co.copy()
        return self._delete_target(co, dr["what"])

    def _apply_delete(self, what, elems):
        """Delete what is marked, then remove the isolated edges and isolated points this leaves behind."""
        rm = self.rm
        bm = rm.bm
        elems = [x for x in elems if x.is_valid]
        if not elems:
            return False
        if what == "vert":
            gone = {f for v in elems for f in v.link_faces}
            touched = {e for f in gone for e in f.edges} | {e for v in elems for e in v.link_edges}
        elif what == "edge":
            gone = {f for e in elems if len(e.link_faces) == 1 for f in e.link_faces}
            touched = set(elems) | {e for f in gone for e in f.edges}
        else:
            gone = set(elems)
            touched = {e for f in elems for e in f.edges}
        touched_v = {v for e in touched for v in e.verts}

        if what == "vert":
            bmesh.ops.delete(bm, geom=elems, context='VERTS')
        elif what == "edge":
            # Border edge: delete its face; edge with a face on both sides: merge the two sides (marking the whole
            # loop amounts to removing one edge loop)
            if gone:
                bmesh.ops.delete(bm, geom=list(gone), context='FACES_ONLY')
            inner = [e for e in elems if e.is_valid and len(e.link_faces) == 2]
            if inner:
                bmesh.ops.dissolve_edges(bm, edges=inner, use_verts=True, use_face_split=False)
        else:
            bmesh.ops.delete(bm, geom=list(gone), context='FACES_ONLY')
        for e in touched:
            if e.is_valid and not e.link_faces:
                bm.edges.remove(e)
        for v in touched_v:
            if v.is_valid and not v.link_edges:
                bm.verts.remove(v)
        rm.changed()
        return True

    def _draw_del(self, p, what, elems, strong):
        rm = self.rm
        fill = COLOR_DELETE if strong else (COLOR_DELETE[0], COLOR_DELETE[1], COLOR_DELETE[2], COLOR_DELETE[3] * 0.6)
        if what == "face":
            tris, outline = [], []
            for f in elems:
                if not f.is_valid:
                    continue
                pts = [rm.co(v) for v in f.verts]
                tris += [x for i in range(1, len(pts) - 1) for x in (pts[0], pts[i], pts[i + 1])]
                outline += [x for i in range(len(pts)) for x in (pts[i], pts[(i + 1) % len(pts)])]
            p.tris(tris, fill)
            p.lines(outline, COLOR_DELETE_LINE, 1.5)
        elif what == "edge":
            p.lines([rm.co(x) for e in elems if e.is_valid for x in e.verts], COLOR_DELETE_LINE, 5.0 if strong else 4.0)
        elif what == "vert":
            p.points([rm.co(x) for x in elems if x.is_valid], COLOR_DELETE_LINE, 14.0 if strong else 12.0)
