"""Point mode: like Maya's Quad Draw, place points and fill faces directly on the retopo mesh.

  LMB click on the surface                add a point; hold and drag to adjust its position; near another point it snaps
                                          to it (yellow ring) and merges on release
  LMB drag an edge / a face               move the whole edge / face (it stays on the surface like a dragged point; when
                                          one of its points comes near another point it snaps to it, merging on
                                          release); dragging a selected edge (with 2 or more selected) moves all of them
                                          together. Without Shift this only moves, it does not select
  Shift hovering between 4 points         green preview of a quad, Shift+LMB builds it; hold and drag to keep filling
                                          (existing points only)
  Shift hovering on a border edge         the edge lights up (Shift has to be pressed over the mesh); hold and pull
                                          outward to grow a strip from that edge (it keeps growing forward along this
                                          one strip only); pulled onto another border edge it joins it; on release
                                          "Free / Precise" pops up: Precise (the default) turns it into a curve whose
                                          start / end / handles can all be dragged (strip_edit); Free keeps the shape
                                          that was pulled out before the release. Click the buttons to switch. A single
                                          click grows no faces
  Shift hovering next to a border         when existing points are nearby, previews the face that connects to those
                                          points
  Shift over the mesh, no preview         white smooth brush (the border stays put)
  Shift pressed off the mesh, no preview  yellow smooth brush (the border is smoothed too, sharp corners stay put); it
                                          locks when Shift is pressed and stays the yellow brush for as long as Shift is
                                          held: moving onto an edge or next to a point brings up no fill / grow preview
                                          (pressed slightly outside an edge it is yellow as well)
  Shift+click a border edge               select / deselect (orange; edges can be added one at a time). Like Maya:
                                          Shift+double-click an unselected edge = select the whole span from the last
                                            clicked edge to this one;
                                          Shift+double-click a selected edge = deselect the whole span from the last
                                            clicked edge to this one;
                                          Shift+double-click the same edge (or nothing was clicked before) = select a
                                            whole loop along the edge flow.
                                          There are two ways to "walk along" (switched with the buttons of the panel
                                          below; switching redoes the last double-click with the new walk mode):
                                            Follow Flow   follows the quad edge flow (like Maya's edge loop), stops at
                                                          corners and poles
                                            Whole Border  ignores the edge flow, walks every border edge connected to
                                                          this edge (for when the edge flow is messy)
                                          Next to the edge selected last, the count of selected edges and the buttons
                                          for the two walk modes pop up (small buttons like Free / Precise). Esc clears
                                          the selection
  Shift+drag selected edges (2 or more)   extrude them together into rows of faces (Free preview, following the drag
                                          path); when the cursor comes near another border that has enough edges it
                                          becomes the Precise preview (the joined result); built only when LMB is
                                          released
  Selection is a whole closed border      previews the hole being filled (following the surface curvature), Enter builds
                                          the faces
  Ctrl hovering on an edge                yellow preview of an edge loop, Ctrl+LMB inserts it
  Ctrl+Shift                              mark points / edges / faces in red (hold and drag to keep marking the same
                                          kind), deleted only when LMB is released; loose edges and points left behind
                                          by the deletion are removed with them; deleting an inner edge = merging the
                                          faces on both sides
  Alt+LMB drag                            slice (slice_cut): draw a line; it cuts through the high-poly along the
                                          camera's view direction and a ring of faces grows where the cut goes (one row
                                          of quads that runs round the back of the model and closes up); a line crossing
                                          several separate parts gives one ring each. The existing mesh is not touched.
                                          Point spacing = density, adjusted with the wheel during the drag; built only
                                          when LMB is released, Esc / RMB cancels
  RMB                                     knife (knife.py): click out a knife line (drag = straight line), Enter cuts
                                          the mesh along it
"""

import itertools
import math
from collections import deque

import blf
import bmesh
from mathutils import Matrix, Quaternion, Vector
from mathutils.geometry import intersect_line_line_2d
from mathutils.kdtree import KDTree

from . import brush, core, patterns, slice_cut
from .draw import (COLOR_DELETE_LINE, COLOR_FILL, COLOR_FILL_EDGE, COLOR_GRID, COLOR_HOVER, COLOR_LOOP, COLOR_MOVE,
                   COLOR_NODE, COLOR_SEL, COLOR_VERT)
from .knife import Knife
from .mesh_tools import PICK_PX, MeshPick
from .mesh_tools import point_seg_2d as _point_seg_2d
from .strip_edit import StripEdit

FILL_PX = 260.0
MAX_BEND = math.radians(45.0)   # max turn per quad while a strip is dragged out
MOVE = {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}
MODKEYS = {'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL'}

# Key hints of the top hint panel: (spec, description); for spec see keymap.spec_tokens (keys follow the preferences)
HINTS = [  # laid out in two columns: LMB, Ctrl, slice, knife on the left; Shift on the right
    (('act', 'p_main', 'click'), "add a point; clears the edge selection"),
    (('act', 'p_main', 'drag'), "move a point / edge / face (onto a point = merge)"),
    (('act', 'p_ctrl', 'click'), "insert an edge loop"),
    (('act', 'mark', 'click'), "mark, release = delete (drag = more)"),
    (('act', 'slice', 'drag'), "slice: a ring of quads round the model"),
    (('act', 'knife', 'click'), "knife point (drag = straight line)"),
    (('act', 'p_shift', 'hold'), "preview: green quad / border edge / smooth brush"),
    (('act', 'p_shift', 'click'), "build the green quad; border edge = select"),
    (('act', 'p_shift', 'drag'), "border edge = grow a strip; selected = extrude"),
    (('act', 'p_shift', 'double'), "border edge: span / whole line (selected = deselect)"),
    (('act', 'wheel_shift'), "brush size"),
]
HINTS_EDIT = [
    (('act', 'p_main', 'drag'), "yellow ends: move start / end"),
    (('act', 'p_main', 'drag'), "white handles: bend the strip"),
    (('act', 'wheel_ctrl'), "strip density"),
    (('act', 'p_main', 'click'), "anywhere else: finish the strip"),
    (('btn', "Free"), "keep the strip as drawn instead"),
]
HINTS_FREE = [
    (('btn', "Precise"), "back to curve edit"),
    (('txt', "anything else"), "keep the strip as drawn"),
]
CLICK_PX = 8.0         # Shift pressed on an edge and released after moving less than this = a click (select)
JOIN_PX = PICK_PX * 1.6  # while extruding, cursor this close to another border: look for a target to join
EDGE_ON_PX = 2.0       # Shift pressed this close to a border edge counts as "pressed on the edge" (no yellow lock)
SNAP_VERT_PX = PICK_PX * 1.3  # a dragged point snaps to another point this close to the cursor (let go only at 1.5×)
# No modifier key: cursor this near an edge = drag the edge (farther, on a face = drag the face; off it = add a point)
MOVE_EDGE_PX = PICK_PX * 0.55

# The two walk modes of the Shift+double-click "walk along": (id, button text, description)
SEL_MODES = (
    ("flow", "Follow Flow", "follows the quads, stops at corners (Maya)"),
    ("border", "Whole Border", "walks every connected border edge"),
)
_sel_mode = ["flow"]  # walk mode used last (kept for the next time the tool is started)


def _cross2(a, b):
    return a.x * b.y - a.y * b.x


def _inside_convex(poly, p):
    return all(_cross2(poly[(i + 1) % len(poly)] - poly[i], p - poly[i]) > 0 for i in range(len(poly)))


def edge_ring(e, va, vb):
    """Edge ring walked through the quads: [(edge, va, vb)] (va→vb consistently oriented), and whether it is closed."""
    visited = {e}

    def walk(face, edge, a, b):
        out = []
        while face is not None and len(face.verts) == 4:
            lp = next(l for l in face.loops if l.edge is edge)
            opp = lp.link_loop_next.link_loop_next
            if lp.vert is a:
                na, nb = opp.link_loop_next.vert, opp.vert
            else:
                na, nb = opp.vert, opp.link_loop_next.vert
            ne = opp.edge
            if ne in visited:
                return out, ne is e
            visited.add(ne)
            out.append((ne, na, nb))
            others = [f for f in ne.link_faces if f is not face]
            face = others[0] if others else None
            edge, a = ne, na
        return out, False

    faces = list(e.link_faces)
    if not faces:
        return [], False
    fwd, closed = walk(faces[0], e, va, vb)
    if closed:
        return [(e, va, vb)] + fwd, True
    bwd = walk(faces[1], e, va, vb)[0] if len(faces) > 1 else []
    return list(reversed(bwd)) + [(e, va, vb)] + fwd, False


def _open_edges_at(v):
    return [e for e in v.link_edges if len(e.link_faces) <= 1]


def walk_chain(e0, edges_at):
    """Walk both ways from e0 along the edges where "every point joins exactly two": (verts, edges, closed);
    edges[i] connects verts[i]–verts[i+1].
    """
    seen = {e0}
    a, b = e0.verts

    def walk(v):
        vs, es, e = [], [], e0
        while True:
            nx = [x for x in edges_at(v) if x != e]
            if len(nx) != 1:
                return vs, es, False
            ne = nx[0]
            if ne == e0:
                return vs, es, True
            if ne in seen:
                return vs, es, False
            seen.add(ne)
            v = ne.other_vert(v)
            vs.append(v)
            es.append(ne)
            e = ne

    fv, fe, closed = walk(b)
    if closed:
        return [a, b] + fv[:-1], [e0] + fe, True
    bv, be, _ = walk(a)
    return list(reversed(bv)) + [a, b] + fv, list(reversed(be)) + [e0] + fe, False


def border_chain(e0):
    """The border a border edge belongs to (one-face edges only; faceless edges join in only when e0 has no face)."""
    if len(e0.link_faces) == 1:
        return walk_chain(e0, lambda v: [e for e in v.link_edges if len(e.link_faces) == 1])
    return walk_chain(e0, _open_edges_at)


def _same_kind(e0):
    """Edges of the same kind as e0: border edges (one face); when e0 has no face, all open edges (≤ 1 face)."""
    if len(e0.link_faces) == 1:
        return lambda e: len(e.link_faces) == 1
    return lambda e: len(e.link_faces) <= 1


def flow_chain(e0):
    """Follow the edge flow (like Maya's edge loop): passes only through "regular" border points, i.e. two border
    edges plus one edge going inward; stops at corners (only two edges at the point), concave corners and poles
    (four or more). Wires without faces: passes only through points that join exactly two of them.
    Returns (verts, edges, closed) like walk_chain.
    """
    ok = _same_kind(e0)
    wire = not e0.link_faces

    def at(v):
        es = [x for x in v.link_edges if ok(x)]
        if wire:
            return es if len(v.link_edges) == 2 else []
        rest = [x for x in v.link_edges if not ok(x)]
        if len(es) == 2 and len(rest) == 1 and len(rest[0].link_faces) == 2:
            return es
        return []

    return walk_chain(e0, at)


def flow_path(a, b):
    """a and b are on the same flow line: the edges between them (both ends included; a closed loop goes the
    shorter way round); not on the same line: returns None.
    """
    _verts, edges, closed = flow_chain(a)
    pos = {x: i for i, x in enumerate(edges)}
    if b not in pos:
        return None
    i, j, n = pos[a], pos[b], len(edges)
    if closed:
        f, bk = (j - i) % n, (i - j) % n
        return [edges[(i + k) % n] for k in range(f + 1)] if f <= bk else [edges[(i - k) % n] for k in range(bk + 1)]
    lo, hi = sorted((i, j))
    return edges[lo:hi + 1]


def border_component(e0):
    """The whole border: all same-kind edges connected to e0 (forks are followed too), sorted by distance from e0."""
    ok = _same_kind(e0)
    seen, order, queue = {e0}, [e0], deque([e0])
    while queue:
        e = queue.popleft()
        for v in e.verts:
            for x in v.link_edges:
                if x not in seen and ok(x):
                    seen.add(x)
                    order.append(x)
                    queue.append(x)
    return order


def border_path(a, b):
    """The path along border edges from a to b with the fewest edges (both ends included); None if not connected."""
    if a == b:
        return [a]
    ok = _same_kind(a)
    if not ok(b):
        return None
    prev, queue = {a: None}, deque([a])
    while queue and b not in prev:
        e = queue.popleft()
        for v in e.verts:
            for x in v.link_edges:
                if x not in prev and ok(x):
                    prev[x] = e
                    queue.append(x)
    if b not in prev:
        return None
    path, e = [], b
    while e is not None:
        path.append(e)
        e = prev[e]
    return path[::-1]


def _frame(T, N):
    """Orthonormal frame from tangent T and normal N (3×3, columns = T, N×T, N)."""
    B = N.cross(T)
    if B.length < 1e-12:
        B = N.orthogonal()
    B.normalize()
    T = B.cross(N).normalized()
    return Matrix((T, B, N)).transposed()


def patch_draw_lists(pm):
    """PatchMesh → (line segments, triangles) for the preview."""
    v = pm.verts
    lines = [v[i] for e in pm.edges() for i in e]
    tris = []
    for f in pm.faces:
        a, b, c, d = (v[i] for i in f)
        tris += [a, b, c, a, c, d]
    return lines, tris


class PointTool(MeshPick):
    ALT_LMB = True  # Alt+LMB = slice (the operator does not pass it through to Blender)
    name = "POINT"

    def __init__(self, ctx):
        self.ctx = ctx
        self.hover = None
        self.drag = None
        self.mouse = None
        self.edit = None        # the strip that was just grown and can still be edited with the curve
        self.edit_hover = None
        self.yellow = False     # Shift pressed off the mesh (no preview): yellow smooth brush while Shift stays down
        self.choice = None      # Free / Precise switch after a strip was pulled: {"mode", "raw", "precise", "anchor"}
        self.sel = []           # border edges selected with Shift+click (BMEdge, in the order selected)
        self._last_click = None # (edge, whether this click added it): a double-click first reverts its first click
        self._fill_cache = None # hole-fill preview when the selection is a whole loop: (key, PatchMesh or None)
        self.sel_mode = _sel_mode[0]  # walk mode for the Shift+double-click walk: "flow" / "border"
        self._anchor = None     # the edge clicked last: a Shift+double-click spans from it to the double-clicked edge
        self._prev_anchor = None  # the anchor before that click (the first click of a double-click gets reverted)
        self._plain_click = None  # where a plain LMB went down: no drag before release = a click, clears the selection
        self._last_op = None    # the last Shift+double-click: redone with the new walk mode when the mode is switched
        self.knife = Knife(ctx)

    # Brush size and slice density are shared with Face mode and stored in ctx
    @property
    def brush_px(self):
        return self.ctx.brush_px

    @brush_px.setter
    def brush_px(self, value):
        self.ctx.brush_px = value

    @property
    def slice_scale(self):
        """Quad size of the slice's ring of faces = density × this (set by the wheel mid-drag, kept for next time)."""
        return self.ctx.slice_scale

    @slice_scale.setter
    def slice_scale(self, value):
        self.ctx.slice_scale = value

    @property
    def busy(self):
        """In the middle of a drag: every event goes to the tool first."""
        return self.drag is not None

    # ------------------------------------------------------------------ State

    def state(self):
        sel = [(e.verts[0].index, e.verts[1].index) for e in self._sel_edges()]
        return (self.brush_px, self.edit.state() if self.edit is not None else None, sel)

    def restore(self, st):
        self.brush_px, est, sel = st
        self._drop_choice()
        self.hover = self.drag = self.edit_hover = None
        self.edit = StripEdit.from_state(self.ctx, est) if est is not None else None
        bm = self.rm.bm
        bm.verts.ensure_lookup_table()
        self.sel = []
        for i, j in sel:
            if i < len(bm.verts) and j < len(bm.verts):
                e = bm.edges.get((bm.verts[i], bm.verts[j]))
                if e is not None:
                    self.sel.append(e)
        self._last_click = None
        self._anchor = self._prev_anchor = self._last_op = None

    # ------------------------------------------------------------------ Shift: fill preview

    def _quad_from_points(self, co):
        rm = self.rm
        scr = self._screen()
        R = self.ctx.view.px(FILL_PX)
        cands = []
        for v in rm.bm.verts:
            s = scr[v.index]
            if s is None or not rm.is_open(v):
                continue
            d = (s - co).length
            if d < R:
                cands.append((d, v, s))
        cands.sort(key=lambda c: c[0])
        cands = cands[:7]
        if len(cands) < 4:
            return None

        reach = R * 1.5
        near_edges = []
        for e in rm.bm.edges:
            a, b = scr[e.verts[0].index], scr[e.verts[1].index]
            if a is None or b is None:
                continue
            if min((a - co).length, (b - co).length) > reach:
                continue
            near_edges.append((a, b, e, min(a.x, b.x), max(a.x, b.x), min(a.y, b.y), max(a.y, b.y)))
        near_faces = []
        for f in rm.bm.faces:
            ss = [scr[v.index] for v in f.verts]
            if any(s is None for s in ss):
                continue
            c = sum(ss, Vector((0.0, 0.0))) / len(ss)
            if (c - co).length < reach:
                near_faces.append(c)

        min_area = self.ctx.view.px(10.0) ** 2
        best = None
        for combo in itertools.combinations(cands, 4):
            pts = [c[2] for c in combo]
            cen = sum(pts, Vector((0.0, 0.0))) / 4
            order = sorted(range(4), key=lambda i: math.atan2(pts[i].y - cen.y, pts[i].x - cen.x))
            P = [pts[i] for i in order]
            V = [combo[i][1] for i in order]
            if not _inside_convex(P, co):
                continue
            if any(_cross2(P[(i + 1) % 4] - P[i], P[(i + 2) % 4] - P[i]) <= 0 for i in range(4)):
                continue
            area = 0.5 * sum(_cross2(P[i], P[(i + 1) % 4]) for i in range(4))
            perim = sum((P[(i + 1) % 4] - P[i]).length for i in range(4))
            if area < min_area or area / (perim * perim / 16.0) < 0.2:
                continue  # too small or too thin (e.g. a few points of the same border joined into a sliver)
            if any(_inside_convex(P, fc) for fc in near_faces):
                continue
            reuse, bad = 0, False
            for i in range(4):
                a, b = V[i], V[(i + 1) % 4]
                e = rm.bm.edges.get((a, b))
                if e is not None:
                    if len(e.link_faces) >= 2:
                        bad = True
                        break
                    reuse += 1
                    continue
                pa, pb = P[i], P[(i + 1) % 4]
                x0, x1 = min(pa.x, pb.x), max(pa.x, pb.x)
                y0, y1 = min(pa.y, pb.y), max(pa.y, pb.y)
                for s0, s1, ee, ex0, ex1, ey0, ey1 in near_edges:
                    if ex1 < x0 or ex0 > x1 or ey1 < y0 or ey0 > y1:
                        continue
                    if a in ee.verts or b in ee.verts:
                        continue
                    if intersect_line_line_2d(pa, pb, s0, s1) is not None:
                        bad = True
                        break
                if bad:
                    break
            if bad:
                continue
            for i in range(4):
                if rm.bm.edges.get((V[i], V[(i + 1) % 4])) is not None:
                    continue
                m = ((P[i] + P[(i + 1) % 4]) / 2).lerp(cen, 0.15)
                if self._over_mesh(m):
                    bad = True  # the new edge would cover an existing face
                    break
            if bad:
                continue
            score = perim * (1.0 - 0.15 * reuse)
            if best is None or score < best[0]:
                best = (score, V)
        if best is None:
            return None
        return {"kind": "quad", "verts": best[1], "pts": [rm.co(v) for v in best[1]]}

    def _quad_from_edge(self, co):
        """Cursor next to an open edge: grow a face from that edge.

        - Both new corners match existing points: fills a hole / connects (kind "extend", snapped)
        - Only one matches: fills a corner (kind "extend")
        - Neither matches: a face out of nothing, the first quad of a strip (kind "strip")
        """
        ctx = self.ctx
        rm = self.rm
        view = ctx.view
        scr = self._screen()
        hit = view.hit(ctx.surface, co)
        if hit is None:
            return None
        H = hit[0]
        R = view.px(FILL_PX * 0.6)
        best, bd = None, None
        for e in rm.bm.edges:
            if len(e.link_faces) > 1:
                continue
            a, b = scr[e.verts[0].index], scr[e.verts[1].index]
            if a is None or b is None:
                continue
            d, _t = _point_seg_2d(co, a, b)
            # Too far from the edge: no preview, that is left to the "smooth brush off the mesh"
            if d > min(R, max(1.6 * (b - a).length, view.px(40.0))):
                continue
            if bd is None or d < bd:
                best, bd = e, d
        if best is None:
            return None
        e = best
        a, b = e.verts
        A, B = rm.co(a), rm.co(b)
        ab = B - A
        if ab.length < 1e-9:
            return None
        t = max(0.0, min(1.0, (H - A).dot(ab) / ab.length_squared))
        d = H - (A + ab * t)
        fc = rm.mw @ e.link_faces[0].calc_center_median() if e.link_faces else None
        if fc is not None and d.dot(fc - (A + ab * t)) > 0:
            return None  # the cursor is on the side that already has a face
        if d.length < 0.15 * ab.length:
            return None

        snaps = []
        for v, P in ((b, B), (a, A)):
            snap = None
            for e2 in v.link_edges:
                if e2 is e or len(e2.link_faces) > 1:
                    continue
                w = e2.other_vert(v)
                dw = rm.co(w) - P
                if dw.length > 1e-9 and dw.angle(d) < math.radians(50):
                    snap = w
            if snap is None:
                s = view.to2d(P + d)
                if s is not None:
                    snap = self._find_vert(s, only_open=True, skip=(a, b))
                if snap is not None:
                    # The matched point must lie in the growth direction; with faces small on screen, the adjacent
                    # points on the same border fall inside the pick radius too, and matching one folds a crooked face
                    dw = rm.co(snap) - P
                    if dw.length < 1e-9 or dw.angle(d) > math.radians(50):
                        snap = None
            snaps.append(snap)
        snap_b, snap_a = snaps
        if snap_b is not None and snap_b is snap_a:
            return None
        if snap_b is not None or snap_a is not None:
            verts = [a, b]
            for sn, P in ((snap_b, B), (snap_a, A)):
                if sn is not None:
                    verts.append(sn)
                else:
                    h = ctx.surface.nearest(P + d)
                    verts.append(h[0] if h is not None else P + d)
            pts = [x if isinstance(x, Vector) else rm.co(x) for x in verts]
            return {"kind": "extend", "verts": verts, "pts": pts,
                    "snapped": snap_b is not None and snap_a is not None}

        return None  # growing a face out of nothing is now done by pulling from the lit edge (_edge_grab)

    def _edge_fwd(self, e, toward=None):
        """Direction a border edge grows outward: perpendicular to it, away from its face (no face: toward toward)."""
        rm = self.rm
        A, B = rm.co(e.verts[0]), rm.co(e.verts[1])
        M = (A + B) / 2
        fwd = self.ctx.surface.normal(M).cross(B - A)
        if fwd.length < 1e-9:
            return None
        fwd.normalize()
        if e.link_faces:
            fc = rm.mw @ e.link_faces[0].calc_center_median()
            if fwd.dot(fc - M) > 0:
                fwd.negate()
        elif toward is not None and fwd.dot(toward - M) < 0:
            fwd.negate()
        return fwd

    def _edge_grab(self, co, reach=PICK_PX * 0.8):
        """Shift hovering on a border edge (within PICK_PX × 0.8 on screen): the edge lights up; hold and pull outward
        to grow a strip from it.
        """
        rm = self.rm
        scr = self._screen()
        best, bd = None, self.ctx.view.px(reach)
        for e in rm.bm.edges:
            if len(e.link_faces) > 1:
                continue
            a, b = scr[e.verts[0].index], scr[e.verts[1].index]
            if a is None or b is None or (b - a).length < 1.0:
                continue
            d, _t = _point_seg_2d(co, a, b)
            if d < bd:
                best, bd = e, d
        if best is None:
            return None
        a, b = best.verts
        A, B = rm.co(a), rm.co(b)
        M = (A + B) / 2
        fc = rm.mw @ best.link_faces[0].calc_center_median() if best.link_faces else None
        fwd = self._edge_fwd(best)
        origin = fc if fc is not None else (M - fwd * ((B - A).length / 2) if fwd is not None else M)
        return {"kind": "edge", "edge": best, "verts": [a, b], "pts": [A, B], "origin": origin}

    def _strip_next(self, A, B, fwd, H, need, bend):
        """Grow one row forward from edge A (a side)–B (b side): as wide as the edge, depth = width (a square).

        H: where the cursor hits the surface; closer than need × width to the edge midpoint, nothing grows. The
        direction turns toward the cursor, by at most bend.
        Returns the new (a side, b side) positions, or None.
        """
        surf = self.ctx.surface
        M = (A + B) / 2
        w = (A - B).length
        if w < 1e-9:
            return None
        n = surf.normal(M)
        f = fwd - n * fwd.dot(n)
        d = H - M
        d -= n * d.dot(n)
        if f.length < 1e-9 or d.length < max(need * w, 1e-9):
            return None
        f.normalize()
        dirv = d.normalized()
        if dirv.dot(f) <= 0.0:
            return None  # the cursor is behind
        if f.angle(dirv) > bend:
            axis = f.cross(dirv)
            dirv = Quaternion(axis.normalized(), bend) @ f if bend > 0.0 and axis.length > 1e-9 else f
        c = surf.nearest(M + dirv * w)
        if c is None:
            return None
        C, nC = c
        side = nC.cross(dirv)
        if side.length < 1e-9:
            return None
        side.normalize()
        if side.dot(A - B) < 0:
            side.negate()
        half = w / 2
        pa = surf.project(C + side * half, nC)
        pb = surf.project(C - side * half, nC)
        return (pa[0] if pa is not None else C + side * half,
                pb[0] if pb is not None else C - side * half)

    # ------------------------------------------------------------------ Ctrl / Ctrl+Shift previews

    def _loop_preview(self, co):
        found = self._find_edge(co, need_quad=True)
        if found is None:
            return None
        e, t = found
        ring, closed = edge_ring(e, e.verts[0], e.verts[1])
        if not ring:
            return None
        rm = self.rm
        pts = [rm.co(va).lerp(rm.co(vb), t) for _e, va, vb in ring]
        if closed:
            pts.append(pts[0])
        return {"kind": "loop", "ring": ring, "t": t, "pts": pts}

    def _over_mesh(self, co):
        """A visible retopo face is under the cursor (faces on the back of the model, or hidden behind the high-poly,
        do not count).
        """
        return self.ctx.face_under(co) is not None

    def _fill_preview(self, co):
        """Fill preview for Shift; no fill while the cursor is over an existing face (the smooth brush works there)."""
        if self._over_mesh(co):
            return None
        return self._quad_from_points(co) or self._quad_from_edge(co)

    def _bridge_preview(self, co):
        """For fill-by-dragging: only faces whose four corners are existing points (no new points out of nothing)."""
        if self._over_mesh(co):
            return None
        prev = self._quad_from_points(co)
        if prev is None:
            prev = self._quad_from_edge(co)
            if prev is None or prev["kind"] != "extend" or not prev["snapped"]:
                return None
        return prev

    def _update_hover(self, co, shift, ctrl):
        self.mouse = co
        self.edit_hover = None
        if self.edit is not None and not shift:
            self.edit_hover = self.edit.pick(co)
            if self.edit_hover is not None:
                self.hover = None
                return
        if shift and ctrl:
            self.hover = self._delete_target(co)
        elif ctrl:
            self.hover = self._loop_preview(co)
        elif shift and self.yellow:
            self.hover = {"kind": "brush", "border": True}
        elif shift:
            # The yellow lock is decided the moment Shift is pressed (off the mesh = locked); only a press over
            # the mesh lights up edges / fills / smooths in white
            prev = self._edge_grab(co) or self._fill_preview(co)
            self.hover = prev or {"kind": "brush", "border": not self._over_mesh(co)}
        else:
            self.hover = self._move_target(co)

    def _move_target(self, co):
        """What can be dragged under the cursor with no modifier key: point > edge > face (none = LMB adds a point)."""
        rm = self.rm
        v = self._find_vert(co)
        if v is not None:
            return {"kind": "vert", "vert": v, "pts": [rm.co(v)]}
        found = self._find_edge(co, radius=self.ctx.view.px(MOVE_EDGE_PX))
        if found is not None:
            e = found[0]
            return {"kind": "medge", "edge": e, "pts": [rm.co(e.verts[0]), rm.co(e.verts[1])]}
        hit = self.ctx.face_under(co)
        if hit is not None:
            f = hit[0]
            return {"kind": "mface", "face": f, "pts": [rm.co(x) for x in f.verts]}
        return None

    # ------------------------------------------------------------------ Actions

    def _create(self, prev):
        rm = self.rm
        vs = []
        made = []
        for x in prev["verts"]:
            if isinstance(x, Vector):
                v = rm.new_vert(x)
                made.append(v)
                vs.append(v)
            else:
                vs.append(x)
        if len(set(vs)) < 4 or rm.make_face(vs, self.ctx.surface) is None:
            for v in made:
                rm.bm.verts.remove(v)
            rm.changed()
            return None
        rm.changed()
        return vs

    def _insert_loop(self, prev):
        rm = self.rm
        new = []
        for e, va, _vb in prev["ring"]:
            if not e.is_valid:
                return False
            _ne, nv = bmesh.utils.edge_split(e, va, prev["t"])
            new.append(nv)
        bmesh.ops.connect_verts(rm.bm, verts=new)
        surf = self.ctx.surface
        for v in new:
            hit = surf.nearest(rm.co(v))
            if hit is not None:
                rm.set_co(v, hit[0])
        rm.changed()
        return True

    def _vert_snap(self, co, vert):
        """The point a dragged point snaps to: the nearest other point within SNAP_VERT_PX of the cursor; a point
        already snapped to is let go only at 1.5 times that distance.
        """
        view = self.ctx.view
        cur = self.drag.get("snap") if self.drag is not None else None
        if cur is not None and cur.is_valid and cur is not vert:
            s = view.to2d(self.rm.co(cur))
            if s is not None and (s - co).length < view.px(SNAP_VERT_PX * 1.5):
                return cur
        return self._find_vert(co, skip=(vert,), radius=view.px(SNAP_VERT_PX))

    def _relax(self, co):
        brush.relax_at(self.ctx, self.drag["scr"], co, self.drag["border"])

    def _strip_drag(self, co):
        """Dragging out a strip: it only grows forward from the strip's last row and never switches to another edge."""
        ctx = self.ctx
        rm = self.rm
        rows = self.drag["rows"]
        self.hover = None
        hit = ctx.view.hit(ctx.surface, co)
        if hit is None:
            return
        H = hit[0]
        made = False

        # The cursor is on another border edge: no more growing forward, preview the joining quad; release joins it
        target = self._connect_target(co, rows)
        self.drag["target"] = target
        if target is not None:
            va, vb = rows[-1]
            ea, eb = self._orient_end(target, va, vb)
            self.hover = {"kind": "connect", "pts": [rm.co(va), rm.co(vb), rm.co(eb), rm.co(ea)],
                          "edge": [rm.co(ea), rm.co(eb)]}
            return

        def forward():
            va, vb = rows[-1]
            A, B = rm.co(va), rm.co(vb)
            if len(rows) >= 2:
                pa, pb = rows[-2]
                return A, B, (A + B) / 2 - (rm.co(pa) + rm.co(pb)) / 2, MAX_BEND
            # No row grown yet: outward, perpendicular to the edge (to the cursor's side when the edge has no face);
            # the turn of the first quad toward the cursor is limited as well
            return A, B, self._edge_fwd(self.drag["edge"], H), MAX_BEND

        for _ in range(20):
            va, vb = rows[-1]
            A, B, fwd, bend = forward()
            if fwd is None:
                break
            nxt = self._strip_next(A, B, fwd, H, 0.8, bend)
            if nxt is None:
                break
            na, nb = rm.new_vert(nxt[0]), rm.new_vert(nxt[1])
            if rm.make_face([va, vb, nb, na], ctx.surface) is None:
                rm.bm.verts.remove(na)
                rm.bm.verts.remove(nb)
                break
            rows.append((na, nb))
            made = True
        if made:
            rm.changed()
        A, B, fwd, bend = forward()
        nxt = self._strip_next(A, B, fwd, H, 0.15, bend) if fwd is not None else None
        if nxt is not None:
            self.hover = {"kind": "quad", "pts": [A, B, nxt[1], nxt[0]]}
        elif len(rows) == 1:
            self.hover = {"kind": "edge", "pts": [A, B]}  # not pulled out yet: the edge stays lit

    def _connect_target(self, co, rows):
        """While a strip is pulled, the cursor rests on another border edge (within PICK_PX × 0.8 on screen): returns
        that edge. Edges touching the strip's own points do not count.
        """
        rm = self.rm
        used = {v for r in rows for v in r}
        scr = self._screen()
        best, bd = None, self.ctx.view.px(PICK_PX * 0.8)
        for e in rm.bm.edges:
            if len(e.link_faces) > 1 or e.verts[0] in used or e.verts[1] in used:
                continue
            a, b = scr[e.verts[0].index], scr[e.verts[1].index]
            if a is None or b is None or (b - a).length < 1.0:
                continue
            d, _t = _point_seg_2d(co, a, b)
            if d < bd:
                best, bd = e, d
        return best

    def _orient_end(self, edge, va, vb):
        """Which end of the joined edge goes with the a side: same direction as the last row."""
        rm = self.rm
        c, d = edge.verts
        if (rm.co(c) - rm.co(d)).dot(rm.co(va) - rm.co(vb)) >= 0:
            return c, d
        return d, c

    def _connect(self):
        """Join another edge on release: fills the last quad and returns the center of the existing face next to
        that edge (the end point of the curve); returns None when it cannot join.
        """
        rm = self.rm
        rows, target = self.drag["rows"], self.drag.get("target")
        if target is None or not target.is_valid:
            return None
        va, vb = rows[-1]
        ea, eb = self._orient_end(target, va, vb)
        M = (rm.co(ea) + rm.co(eb)) / 2
        if target.link_faces:
            end_origin = rm.mw @ target.link_faces[0].calc_center_median()
        else:
            last = (rm.co(va) + rm.co(vb)) / 2
            end_origin = M + (M - last).normalized() * (rm.co(ea) - rm.co(eb)).length / 2
        if rm.make_face([va, vb, eb, ea], self.ctx.surface) is None:
            return None
        rows.append((ea, eb))
        rm.changed()
        return end_origin

    # ------------------------------------------------------------------ Shift: select border edges (multi-select)

    def _sel_edges(self):
        """Selected edges that are still valid and still on a border (dropped automatically after the mesh changes)."""
        out = [e for e in self.sel if e.is_valid and len(e.link_faces) <= 1]
        if len(out) != len(self.sel):
            self.sel = out
        return out

    def _toggle_sel(self, e):
        if e in self.sel:
            self.sel.remove(e)
            self._last_click = (e, False)
        else:
            self.sel.append(e)
            self._last_click = (e, True)
        self._prev_anchor, self._anchor = self._anchor, e
        self._fill_cache = None

    def _double_click(self, e):
        """Shift+double-click on e (like Maya). anchor = the edge last selected by Shift+click / double-click that is
        still selected:
          e unselected, with anchor  → select the whole span from anchor to e
          e unselected, no anchor    → select the whole line e is on
          e selected, with anchor    → deselect everything selected between anchor and e
          e selected, no anchor      → deselect the whole line e is on
        An anchor that is e itself, is no longer selected, or is not on the same flow line / border as e counts as
        no anchor. The walk mode comes from sel_mode.
        """
        lc, self._last_click = self._last_click, None
        if lc is not None and lc[0] == e:
            # The first click of the double-click already toggled this edge: revert that first, and put anchor back to
            # what it was before that click
            if lc[1]:
                if e in self.sel:
                    self.sel.remove(e)
            elif e not in self.sel:
                self.sel.append(e)
            self._anchor = self._prev_anchor
        a = self._anchor
        if a is not None and (a == e or not a.is_valid or len(a.link_faces) > 1 or a not in self.sel):
            a = None  # the edge clicked last is no longer selected (or Esc cleared it): no span starts from it
        op = {"target": e, "anchor": a, "before": list(self._sel_edges())}
        self._run_sel_op(op)
        self._last_op = op
        # After a select the next one continues from e; after a deselect there is no anchor (e is no longer selected)
        self._prev_anchor, self._anchor = self._anchor, (e if op["add"] else None)

    # ------------------------------------------------------------------ LMB drag an edge / face (like dragging a point)

    def _group_begin(self, co, tgt):
        """Pressed on an edge / face: record the points that move together. Pressed on a selected edge (with 2 or
        more selected) = all selected edges together.
        """
        ctx, rm = self.ctx, self.rm
        if tgt["kind"] == "medge":
            e = tgt["edge"]
            sel = self._sel_edges()
            edges = sel if (e in sel and len(sel) >= 2) else [e]
            verts = list(dict.fromkeys(v for x in edges for v in x.verts))
            what = "selected edges" if len(edges) > 1 else "edge"
        else:
            e = None
            verts = list(tgt["face"].verts)
            what = "face"
        hit = ctx.view.hit(ctx.surface, co)
        if hit is None:
            return
        ctx.push_undo()
        moving = set(verts)
        # Snap targets: the points that are not moving (their screen positions stay the same during the drag, so the
        # KD-tree is built up front)
        scr = self._screen()
        others = [v for v in rm.bm.verts if v not in moving and scr[v.index] is not None]
        kd = KDTree(max(1, len(others)))
        for i, v in enumerate(others):
            s = scr[v.index]
            kd.insert((s.x, s.y, 0.0), i)
        kd.balance()
        self.drag = {"kind": "gmove", "verts": verts, "orig": [rm.co(v).copy() for v in verts], "H0": hit[0].copy(),
                     "press": co.copy(), "edge": e, "what": what, "snaps": {}, "kd": kd, "others": others,
                     "moved": False}
        self.hover = None

    def _group_snap(self, new):
        """Whether the moving points come near other points: returns {moving point: target point} and the offset to
        add to the whole group (so that the closest pair coincides exactly).
        """
        dr = self.drag
        view = self.ctx.view
        rm = self.rm
        R = view.px(SNAP_VERT_PX)
        best = None
        prev = dr["snaps"]
        for v, p in zip(dr["verts"], new):
            s = view.to2d(p)
            if s is None:
                continue
            co3, i, d = dr["kd"].find((s.x, s.y, 0.0))
            if i is None:
                continue
            w = dr["others"][i]
            lim = R * (1.5 if prev.get(v) is w else 1.0)  # already snapped: let go only 1.5 times as far away
            if d < lim and (best is None or d < best[0]):
                best = (d, v, w, p)
        if best is None:
            return {}, None
        _d, v, w, p = best
        shift = rm.co(w) - p
        snaps = {v: w}
        # After the offset is added to the whole group, others that happen to land on another point merge as well
        for u, q in zip(dr["verts"], new):
            if u is v:
                continue
            s = view.to2d(q + shift)
            if s is None:
                continue
            co3, i, d = dr["kd"].find((s.x, s.y, 0.0))
            if i is not None and d < R * 0.5 and dr["others"][i] not in snaps.values():
                snaps[u] = dr["others"][i]
        return snaps, shift

    def _group_move(self, co):
        dr = self.drag
        ctx, rm = self.ctx, self.rm
        if not dr["moved"] and (co - dr["press"]).length < ctx.view.px(CLICK_PX) * 0.5:
            return
        dr["moved"] = True
        hit = ctx.view.hit(ctx.surface, co)
        if hit is None:
            return
        D = hit[0] - dr["H0"]
        surf = ctx.surface
        new = []
        for P in dr["orig"]:
            q = surf.nearest(P + D)
            new.append(q[0] if q is not None else P + D)
        snaps, shift = self._group_snap(new)
        dr["snaps"] = snaps
        for v, p in zip(dr["verts"], new):
            if not v.is_valid:
                continue
            if v in snaps:
                rm.set_co(v, rm.co(snaps[v]))
            elif shift is not None:
                q = surf.nearest(p + shift)
                rm.set_co(v, q[0] if q is not None else p + shift)
            else:
                rm.set_co(v, p)
        rm.changed()

    def _group_release(self, co):
        dr, self.drag = self.drag, None
        ctx, rm = self.ctx, self.rm
        if not dr["moved"] or (co - dr["press"]).length < ctx.view.px(CLICK_PX) * 0.5 and not dr["snaps"]:
            # Only a click: restore the positions and drop the undo step (no selecting; selecting takes Shift)
            for v, P in zip(dr["verts"], dr["orig"]):
                if v.is_valid:
                    rm.set_co(v, P)
            rm.changed()
            ctx.drop_undo()
            return
        tm = {v: w for v, w in dr["snaps"].items() if v.is_valid and w.is_valid and v is not w}
        if tm:
            bmesh.ops.weld_verts(rm.bm, targetmap=tm)
            rm.changed()
        self._fill_cache = None

    def _sel_whole(self, e):
        return flow_chain(e)[1] if self.sel_mode == "flow" else border_component(e)

    def _sel_path(self, a, b):
        return flow_path(a, b) if self.sel_mode == "flow" else border_path(a, b)

    def _run_sel_op(self, op):
        """Work out the new selection from op (the double-clicked edge, anchor, the selection before the double-click)
        and the current walk mode.
        """
        e, a = op["target"], op["anchor"]
        sel = [x for x in op["before"] if x.is_valid]
        add = e not in sel  # double-click on an unselected edge = select; on a selected one = deselect
        path = self._sel_path(a, e) if a is not None and a.is_valid and a != e else None
        edges, kind = (self._sel_whole(e), "loop") if path is None else (path, "span")
        if add:
            have = set(sel)
            sel += [x for x in edges if x not in have]
        else:
            drop = set(edges)
            sel = [x for x in sel if x not in drop]
        self.sel = sel
        op.update(after=set(sel), kind=kind, add=add, count=len(edges))
        self._fill_cache = None

    def _set_sel_mode(self, mode):
        """Switch the walk mode; if the selection has not changed since the last double-click, redo that double-click
        with the new walk mode (like Adjust Last Operation).
        """
        if mode == self.sel_mode:
            return False
        self.sel_mode = _sel_mode[0] = mode
        op = self._last_op
        if (op is not None and op["target"].is_valid and (op["anchor"] is None or op["anchor"].is_valid)
                and all(x.is_valid for x in op["after"]) and set(self._sel_edges()) == op["after"]):
            self._run_sel_op(op)
        return True

    @staticmethod
    def _chains(edges):
        """The selected edges split into connected chains: [(verts, edges, closed)]."""
        es = set(edges)
        by_v = {}
        for e in es:
            for v in e.verts:
                by_v.setdefault(v, []).append(e)
        seen, out = set(), []
        for e in edges:
            if e in seen:
                continue
            verts, chain, closed = walk_chain(e, lambda v: by_v.get(v, []))
            seen.update(chain)
            out.append((verts, chain, closed))
        return out

    def _sel_loop(self):
        """The selected edges are exactly one whole closed border: returns the points of that loop, otherwise None."""
        sel = self._sel_edges()
        if len(sel) < 3:
            return None
        chains = self._chains(sel)
        if len(chains) != 1 or not chains[0][2]:
            return None
        verts, edges, _closed = chains[0]
        full = border_chain(edges[0])
        if not full[2] or len(full[1]) != len(edges):
            return None
        return verts

    def _sel_fill(self):
        """Hole-fill preview when the selection is a whole loop (PatchMesh, or None when it cannot be filled);
        returns (verts, patch).
        """
        loop = self._sel_loop()
        if loop is None:
            self._fill_cache = None
            return None, None
        key = (self.rm.version, tuple(v.index for v in loop), self.ctx.relax)
        if self._fill_cache is None or self._fill_cache[0] != key:
            pts = [self.rm.co(v) for v in loop]
            pm = patterns.fill_hole(self.ctx.surface, pts, self.ctx.relax)
            outer = pm is not None and self._fill_covers_faces(loop, pm)
            self._fill_cache = (key, None if outer else pm, outer)
        return loop, self._fill_cache[1]

    def _fill_is_outer(self):
        """Last hole-fill preview: the selected loop is the outside of a patch (faces inside the loop), not a hole."""
        c = self._fill_cache
        return c is not None and c[2]

    def _fill_covers_faces(self, loop, pm):
        """The fill grid lands on the side of the original faces: along most edges, the adjacent preview face and
        the original face are on the same side of the edge.
        """
        rm = self.rm
        if not pm.faces:
            return False
        centers = [sum((pm.verts[i] for i in f), Vector()) / len(f) for f in pm.faces]
        same = votes = 0
        n = len(loop)
        for k in range(n):
            a, b = loop[k], loop[(k + 1) % n]
            e = rm.bm.edges.get((a, b))
            if e is None or len(e.link_faces) != 1:
                continue
            pa, pb = rm.co(a), rm.co(b)
            m, d = (pa + pb) / 2, pb - pa
            dd = d.length_squared
            if dd == 0.0:
                continue

            def side(c):
                u = c - m
                return u - d * (u.dot(d) / dd)

            f = e.link_faces[0]
            cf = sum((rm.co(v) for v in f.verts), Vector()) / len(f.verts)
            cp = min(centers, key=lambda c: (c - m).length_squared)
            votes += 1
            if side(cf).dot(side(cp)) > 0.0:
                same += 1
        return votes > 0 and 2 * same > votes

    def on_esc(self):
        """Esc (no drag): cancel the knife first, then clear the selection. Esc does not leave the tool (Tab does)."""
        if self.knife.active:
            self.knife.clear()
            return True
        return self._clear_sel()

    def _clear_sel(self):
        """Clear the selected edges (Esc, or a click without Shift); returns False when nothing was selected."""
        had = bool(self._sel_edges())
        self.sel = []
        self._fill_cache = None
        self._last_click = None
        self._anchor = self._prev_anchor = self._last_op = None
        return had

    def on_rmb(self, co):
        """RMB (no drag, no modifier key): adds a knife point. RMB does not leave the tool."""
        if self.edit is not None:
            self.edit = self.edit_hover = None  # finish the strip being edited first
            self._drop_choice()
        self.knife.on_press(co)
        self.hover = None
        return True

    # ------------------------------------------------------------------ Selection buttons: count, the two walk modes

    def _sel_anchor_edge(self, sel):
        """The edge the buttons stick to: the one selected last (the double-clicked one); when it is not visible,
        go back through the earlier ones for one that is.
        """
        view = self.ctx.view
        order = list(sel)
        if self._anchor is not None and self._anchor in sel:
            order.remove(self._anchor)
            order.append(self._anchor)
        for e in reversed(order):
            m = (self.rm.co(e.verts[0]) + self.rm.co(e.verts[1])) / 2
            s = view.to2d(m)
            if s is not None and 0 <= s.x <= view.region.width and 0 <= s.y <= view.region.height:
                return s
        return None

    def _sel_panel_rects(self, bounds=None):
        """Positions (region coordinates) of the selected-edge count + the two walk-mode buttons, placed like the
        Free / Precise of a pulled strip, at the lower right of the edge selected last. Returns None when nothing is
        selected (or that edge is not visible).
        """
        sel = self._sel_edges()
        if not sel:
            return None
        s = self._sel_anchor_edge(sel)
        if s is None:
            return None
        view = self.ctx.view
        sc = view.scale
        cw, bw, h, gap = 70.0 * sc, 84.0 * sc, 22.0 * sc, 3.0 * sc
        w = cw + 2 * (bw + gap)
        x0 = min(max(s.x + 24.0 * sc, 4.0 * sc), view.region.width - w - 4.0 * sc)
        y0 = min(max(s.y - h - 20.0 * sc, 4.0 * sc), view.region.height - h - 4.0 * sc)
        x1 = x0 + cw + gap
        return {"panel": (x0, y0, x0 + w, y0 + h), "count": (x0, y0, x0 + cw, y0 + h),
                "flow": (x1, y0, x1 + bw, y0 + h), "border": (x1 + bw + gap, y0, x1 + 2 * bw + gap, y0 + h)}

    def _sel_panel_at(self, co):
        """Click on the selection buttons: returns the walk mode that was hit ("flow" / "border"), "panel" for the
        count cell, None when not on them.
        """
        if co is None:
            return None
        rects = self._sel_panel_rects()
        if rects is None:
            return None
        for key in ("flow", "border", "panel"):
            x0, y0, x1, y1 = rects[key]
            if x0 <= co[0] <= x1 and y0 <= co[1] <= y1:
                return key
        return None

    def ui_at(self, co):
        """The cursor is on one of the tool's own buttons (Free / Precise, the selection walk modes): the operator
        presses them with LMB directly, whatever the key settings are.
        """
        return self._choice_at(co) is not None or self._sel_panel_at(co) is not None

    # ------------------------------------------------------------------ Extrude the selected edges

    def _band_begin(self, co, edge, sel):
        rm, surf = self.rm, self.ctx.surface
        chains = []
        for verts, edges, closed in self._chains(sel):
            pts = [rm.co(v) for v in verts]
            chains.append({"verts": verts, "pts": pts, "nrm": [surf.normal(p) for p in pts],
                           "closed": closed, "k": len(edges)})
        lens = [(rm.co(e.verts[0]) - rm.co(e.verts[1])).length for e in sel]
        step = max(sum(lens) / len(lens), self.ctx.surface.size * 1e-4)
        A, B = rm.co(edge.verts[0]), rm.co(edge.verts[1])
        anchor = (A + B) / 2
        self.drag = {"kind": "band", "chains": chains, "step": step, "path": [anchor], "T0": None,
                     "press": co.copy(), "edge": edge, "rows": [], "target": None, "short": None,
                     "patch": None, "pkey": None, "rails": None}
        self.hover = None

    def _band_path(self, co):
        """Drag path (points on the surface): the stored points + the cursor's current position."""
        dr = self.drag
        hit = self.ctx.view.hit(self.ctx.surface, co)
        path = dr["path"]
        if hit is None:
            return list(path)
        H = hit[0]
        if (H - path[-1]).length > dr["step"] * 0.25:
            path.append(H.copy())
        return path + [H] if (H - path[-1]).length > 1e-9 else list(path)

    def _band_rows(self, path):
        """Free: move each chain along the drag path as rigid rows (turns with the path, at most MAX_BEND per row)."""
        dr = self.drag
        surf = self.ctx.surface
        L = core.polyline_length(path)
        step = dr["step"]
        n = int(L / step + 0.5)
        if n < 1:
            return []
        cum = core.cumulative(path)
        P0 = path[0]
        if dr["T0"] is None:
            d = core.point_at(path, cum, min(L, step * 0.5)) - P0
            if d.length < 1e-9:
                return []
            dr["T0"] = d.normalized()
        N0 = surf.normal(P0)
        F0t = _frame(dr["T0"], N0).transposed()
        Tprev = dr["T0"] - N0 * dr["T0"].dot(N0)
        h = L / n
        frames = []
        for r in range(1, n + 1):
            sr = r * h
            C = core.point_at(path, cum, sr)
            T = (core.point_at(path, cum, min(L, sr + step * 0.5))
                 - core.point_at(path, cum, max(0.0, sr - step * 0.5)))
            N = surf.normal(C)
            T -= N * T.dot(N)
            Tp = Tprev - N * Tprev.dot(N)
            if T.length < 1e-9:
                T = Tp.copy()
            if T.length < 1e-9 or Tp.length < 1e-9:
                return []
            T.normalize()
            ang = core.signed_angle(Tp, T, N)
            if abs(ang) > math.degrees(MAX_BEND):
                T = Quaternion(N, math.copysign(MAX_BEND, ang)) @ Tp.normalized()
            Tprev = T
            frames.append((C, _frame(T, N) @ F0t))
        out = []
        for ch in dr["chains"]:
            rows = [ch["pts"]]
            for C, R in frames:
                row = []
                for p, nv in zip(ch["pts"], ch["nrm"]):
                    q = C + R @ (p - P0)
                    hh = surf.project(q, R @ nv)
                    row.append(hh[0] if hh is not None else q)
                rows.append(row)
            out.append(rows)
        return out

    def _band_target(self, co, ref):
        """The cursor is near another border: find the edges to join onto.

        Returns None (no border nearby), {"short": (needed, available)} (that border is not long enough),
        or {"verts": [...], "closed": bool} (points already in order, same direction as the source chain).
        ref: the source chain as dragged to the cursor (the last row of Free), used to pick the closest edges.
        """
        dr = self.drag
        if len(dr["chains"]) != 1:
            return None
        ch = dr["chains"][0]
        rm = self.rm
        used = set(ch["verts"])
        scr = self._screen()
        best, bd = None, self.ctx.view.px(JOIN_PX)
        for e in rm.bm.edges:
            if len(e.link_faces) > 1 or e.verts[0] in used or e.verts[1] in used:
                continue
            a, b = scr[e.verts[0].index], scr[e.verts[1].index]
            if a is None or b is None or (b - a).length < 1.0:
                continue
            d, _t = _point_seg_2d(co, a, b)
            if d < bd:
                best, bd = e, d
        if best is None:
            return None
        tverts, tedges, tclosed = border_chain(best)
        k = ch["k"]
        co3 = [rm.co(v) for v in tverts]
        if ch["closed"]:
            # Loop to loop: all-quad only if the segment counts differ by an even number (3 → 1 transitions in between)
            m = len(tedges)
            if not tclosed or used & set(tverts) or (m - k) % 2 or abs(m - k) // 2 > min(m, k):
                return {"short": (k, m if tclosed else 0), "edges": tedges}
            start = min(range(m), key=lambda j: (co3[j] - ref[0]).length)
            ring = co3[start:] + co3[:start]
            vring = tverts[start:] + tverts[:start]
            al = patterns.align_ring(ref, ring)
            if al is not ring:
                vring = [vring[0]] + vring[:0:-1]
            return {"verts": vring, "closed": True}
        m = len(tedges)
        nv = len(tverts)

        def sharp(i):
            # The border turns more than 60° at this point (e.g. a patch corner): the edges to join must not cross it
            if not tclosed and (i == 0 or i == nv - 1):
                return False
            a, b, c = co3[(i - 1) % nv], co3[i], co3[(i + 1) % nv]
            u, w = b - a, c - b
            return u.length > 1e-12 and w.length > 1e-12 and u.angle(w) > math.radians(60.0)

        j = tedges.index(best)
        # How many edges there are in the corner-free stretch that contains the cursor's edge
        run = 1
        for step_ in (1, -1):
            i = j
            while run < m:
                vi = (i + 1) % nv if step_ == 1 else i
                if (not tclosed and (vi == 0 or vi == nv - 1)) or sharp(vi):
                    break
                i = (i + step_) % m
                if i == j:
                    break
                run += 1
        if run < k:
            return {"short": (k, run), "edges": tedges}
        cands = []
        for st in range(j - k + 1, j + 1):
            if tclosed:
                idx = [(st + i) % nv for i in range(k + 1)]
            else:
                if st < 0 or st + k > m:
                    continue
                idx = list(range(st, st + k + 1))
            if any(tverts[i] in used for i in idx) or any(sharp(i) for i in idx[1:-1]):
                continue
            for order in (idx, idx[::-1]):
                cost = sum((co3[i] - r).length for i, r in zip(order, ref))
                cands.append((cost, order))
        if not cands:
            return {"short": (k, 0), "edges": tedges}
        order = min(cands, key=lambda c: c[0])[1]
        return {"verts": [tverts[i] for i in order], "closed": False}

    def _band_precise(self, tgt, path):
        """Precise: the faces between the source chain and the target edges (a Coons grid, projected onto the surface
        along the normals).
        """
        dr = self.drag
        rm, surf = self.rm, self.ctx.surface
        ch = dr["chains"][0]
        src = ch["pts"]
        dst = [rm.co(v) for v in tgt["verts"]]
        if dr["rails"] is None or dr["rails"][0] != tuple(v.index for v in tgt["verts"]):
            # The bend of the drag path is recorded at the moment of joining; moving the cursor afterward no longer
            # changes the shape (stable preview)
            dr["rails"] = (tuple(v.index for v in tgt["verts"]), [p.copy() for p in path])
        shape = dr["rails"][1]
        cum = core.cumulative(shape)
        Lp = cum[-1]
        cs = sum(src, Vector()) / len(src)
        ct = sum(dst, Vector()) / len(dst)

        def dev(t):
            if Lp <= 1e-12:
                return Vector()
            return core.point_at(shape, cum, t * Lp) - shape[0].lerp(shape[-1], t)

        mid = [cs.lerp(ct, i / 16) + dev(i / 16) for i in range(17)]
        n = max(1, round(core.polyline_length(mid) / dr["step"]))
        key = (tuple(v.index for v in tgt["verts"]), n, rm.version, self.ctx.relax)
        if dr["pkey"] == key:
            return dr["patch"]

        def rail(a, b):
            out = [a.copy()]
            na, nb = surf.normal(a), surf.normal(b)
            for i in range(1, n):
                t = i / n
                p = a.lerp(b, t) + dev(t)
                h = surf.project(p, na.lerp(nb, t))
                out.append(h[0] if h is not None else p)
            out.append(b.copy())
            return out

        if tgt["closed"]:
            pm = patterns.bridge_rings(surf, src, dst, rail(src[0], dst[0]), self.ctx.relax)
        else:
            left, right = rail(src[0], dst[0]), rail(src[-1], dst[-1])
            pm = patterns.fill_quad(surf, [src, right, dst[::-1], left[::-1]], self.ctx.relax)
        dr["patch"], dr["pkey"] = pm, key
        return pm

    def _band_update(self, co):
        dr = self.drag
        path = self._band_path(co)
        dr["rows"] = self._band_rows(path)
        ch = dr["chains"][0]
        if dr["rows"] and len(dr["rows"][0]) > 1:
            ref = dr["rows"][0][-1]
        else:
            hit = self.ctx.view.hit(self.ctx.surface, co)
            off = (hit[0] - path[0]) if hit is not None else Vector()
            ref = [p + off for p in ch["pts"]]
        tgt = self._band_target(co, ref)
        dr["short"] = tgt if tgt is not None and "short" in tgt else None
        dr["target"] = tgt if tgt is not None and "verts" in tgt else None
        if dr["target"] is None:
            dr["patch"], dr["pkey"], dr["rails"] = None, None, None
        else:
            self._band_precise(dr["target"], path)

    def _band_release(self, co):
        dr, self.drag = self.drag, None
        ctx = self.ctx
        rm = self.rm
        if dr["target"] is not None and dr["patch"] is not None:
            ctx.push_undo()
            n = rm.add_patch(dr["patch"], ctx.surface, ctx.weld)
            self.sel = []
            return n
        if dr["rows"]:
            ctx.push_undo()
            n = 0
            for ch, rows in zip(dr["chains"], dr["rows"]):
                n += rm.add_patch(patterns.rows_patch(rows, ch["closed"]), ctx.surface, ctx.weld)
            self.sel = []
            return n
        if (co - dr["press"]).length < ctx.view.px(CLICK_PX):
            self._toggle_sel(dr["edge"])  # not pulled out: a click on a selected edge = deselect
        return 0

    def _band_faces(self):
        dr = self.drag
        if dr["target"] is not None and dr["patch"] is not None:
            return len(dr["patch"].faces)
        return sum((len(rows) - 1) * ch["k"] for ch, rows in zip(dr["chains"], dr["rows"]))

    # ------------------------------------------------------------------ Events

    def on_event(self, event, co):
        if event.type == 'LEFTMOUSE':
            plain, self._plain_click = self._plain_click, None
            r = self._on_event(event, co)
            if (event.value == 'RELEASE' and plain is not None and co is not None
                    and (co - plain).length < self.ctx.view.px(CLICK_PX)):
                self._clear_sel()  # a click anywhere without Shift (no drag) = deselect everything
            return r
        return self._on_event(event, co)

    def _on_event(self, event, co):
        t, v = event.type, event.value
        ctx = self.ctx
        rm = self.rm
        self.mouse = co
        shift_keys = {'LEFT_SHIFT', 'RIGHT_SHIFT'}
        if (t in shift_keys and v == 'RELEASE') or (t not in shift_keys and not event.shift):
            self.yellow = False  # releasing Shift (also in the middle of a drag) ends the yellow brush

        if self.drag is not None:
            return self._on_drag(event, co)

        if t in MOVE or t in MODKEYS:
            shift, ctrl = event.shift, event.ctrl
            if t in {'LEFT_SHIFT', 'RIGHT_SHIFT'}:
                shift = v == 'PRESS'
                if v == 'PRESS' and not ctrl and not self.yellow and not getattr(event, "is_repeat", False):
                    # Shift pressed off the mesh (a fill between points excepted): locks to the yellow smooth brush
                    # until Shift is released; pressing outside a border edge does the same
                    # (to pull faces, press Shift over the mesh or on an edge)
                    self.yellow = (not self._over_mesh(co) and self._fill_preview(co) is None
                                   and self._edge_grab(co, EDGE_ON_PX) is None)
            if t in {'LEFT_CTRL', 'RIGHT_CTRL'}:
                ctrl = v == 'PRESS'
            if not shift:
                self.yellow = False
            self._update_hover(co, shift, ctrl)
            if self.knife.active:
                self.knife.on_move(co)
            return False

        if t == 'RIGHTMOUSE' and v == 'RELEASE' and self.knife.press is not None:
            self.knife.on_release(co)  # RMB drag = the knife draws a straight segment
            return True

        if t == 'LEFTMOUSE' and v == 'PRESS' and event.alt:
            if self.edit is not None:
                self.edit = None  # finish the strip being edited first
                self.edit_hover = None
            self._drop_choice()
            self._slice_begin(co)
            return True

        if self.choice is not None and t == 'LEFTMOUSE' and v == 'PRESS':
            which = self._choice_at(co)
            if which is not None:
                self._set_choice(which)
                return True
            if self.choice["mode"] == "free":
                self._drop_choice()  # Free: doing anything else finishes it

        if t == 'LEFTMOUSE' and v == 'PRESS':
            which = self._sel_panel_at(co)
            if which is not None:
                # The selection panel below: the buttons switch the walk mode; clicking elsewhere on the panel does not
                # draw on the model either
                if which in ("flow", "border"):
                    self._set_sel_mode(which)
                self.drag = {"kind": "noop"}
                self.hover = None
                return True

        if t == 'LEFTMOUSE' and v == 'PRESS':
            shift, ctrl = event.shift, event.ctrl
            if self.edit is not None:
                pick = self.edit.pick(co) if not shift else None
                if pick is not None:
                    ctx.push_undo()
                    self.edit.begin_drag(pick)
                    self.drag = {"kind": "curve", "which": pick}
                    return True
                # Click somewhere else: the strip is finished and the curve disappears; without a modifier key this
                # click does nothing but finish it
                self.edit = None
                self.edit_hover = None
                self._drop_choice()
                if not (shift or ctrl):
                    self._plain_click = co.copy()
                    self._update_hover(co, shift, ctrl)
                    return True
            if shift and ctrl:
                tgt = self._delete_target(co)
                self.drag = self._delete_begin(tgt, co)
                self.hover = tgt
            elif ctrl:
                prev = self._loop_preview(co)
                if prev is not None:
                    ctx.push_undo()
                    self._insert_loop(prev)
                self.hover = None
            elif shift and self.yellow:
                ctx.push_undo()
                self.drag = {"kind": "relax", "scr": list(self._screen()), "border": True}
                self._relax(co)
                self.hover = None
            elif shift:
                # Edge lit = pull a strip out of that edge; with a fill preview the face is built;
                # no preview, over the existing mesh = smooth (the border stays put);
                # no preview, off the mesh = smooth the border as well
                grab = self._edge_grab(co)
                if grab is not None:
                    e = grab["edge"]
                    if getattr(event, "double", False):
                        # Shift+double-click: (de)select a span, or a whole loop along the edge flow (_double_click)
                        self._double_click(e)
                        self.drag = {"kind": "noop"}
                        self.hover = None
                        return True
                    sel = self._sel_edges()
                    if e in sel and len(sel) >= 2:
                        self._band_begin(co, e, sel)  # pressed on a selected edge: extrude them together
                        return True
                    ctx.push_undo()
                    a, b = grab["verts"]
                    self.drag = {"kind": "strip", "rows": [(a, b)], "edge": e, "origin": grab["origin"],
                                 "press": co.copy()}
                    self.hover = {"kind": "edge", "pts": grab["pts"]}
                    return True
                prev = self._fill_preview(co)
                ctx.push_undo()
                vs = self._create(prev) if prev is not None else None
                if vs is not None:
                    self.drag = {"kind": "paint"}
                else:
                    self.drag = {"kind": "relax", "scr": list(self._screen()),
                                 "border": not self._over_mesh(co)}
                    self._relax(co)
                self.hover = None
            else:
                self._plain_click = co.copy()  # released without dragging = a click: clears the selection (on_event)
                tgt = self._move_target(co)
                kind = tgt["kind"] if tgt is not None else None
                if kind in ("medge", "mface"):  # without Shift: only moves, never selects
                    self._group_begin(co, tgt)
                    return True
                vert = tgt["vert"] if kind == "vert" else None
                ctx.push_undo()
                if vert is None:
                    hit = ctx.view.hit(ctx.surface, co)
                    if hit is None:
                        ctx.drop_undo()  # clicked off the model: nothing changed (it only deselects, see on_event)
                        return True
                    vert = rm.new_vert(hit[0])
                    rm.changed()
                self.drag = {"kind": "move", "vert": vert}
            return True
        if t == 'LEFTMOUSE':
            return True
        return False

    # ------------------------------------------------------------------ Alt+LMB: slice

    def _slice_begin(self, co):
        self.drag = slice_cut.gesture_begin(co)
        self.hover = None
        return True

    def _slice_update(self, co=None):
        slice_cut.gesture_update(self.ctx, self.drag, self.slice_scale, co)

    # ------------------------------------------------------------------ After pulling a strip: Free / Precise

    def _drop_choice(self):
        ch, self.choice = self.choice, None
        if ch is None:
            return
        ch["raw"].free()
        if ch["precise"] is not None:
            ch["precise"][0].free()

    def _set_choice(self, mode):
        """Free: back to the shape pulled out before LMB was released (no curve); Precise: back to curve editing."""
        ch = self.choice
        if ch is None or ch["mode"] == mode:
            return False
        rm = self.rm
        if mode == "free":
            if self.edit is None:
                return False
            if ch["precise"] is not None:
                ch["precise"][0].free()
            ch["precise"] = (rm.snapshot(), self.edit.state())
            rm.restore(ch["raw"].copy())
            self.edit = self.edit_hover = None
        else:
            snap, est = ch["precise"]
            rm.restore(snap.copy())
            self.edit = StripEdit.from_state(self.ctx, est)
            self.edit_hover = None
        ch["mode"] = mode
        self.hover = None
        return True

    def _choice_rects(self):
        ch = self.choice
        if ch is None:
            return None
        view = self.ctx.view
        s = view.to2d(ch["anchor"])
        if s is None:
            return None
        sc = view.scale
        w, h, gap = 64.0 * sc, 22.0 * sc, 3.0 * sc
        x0 = min(max(s.x + 24.0 * sc, 4.0 * sc), view.region.width - 2 * w - gap - 4.0 * sc)
        y0 = min(max(s.y - h - 20.0 * sc, 4.0 * sc), view.region.height - h - 4.0 * sc)
        return {"free": (x0, y0, x0 + w, y0 + h), "precise": (x0 + w + gap, y0, x0 + 2 * w + gap, y0 + h)}

    def _choice_at(self, co):
        rects = self._choice_rects()
        if rects is None or co is None:
            return None
        for key, (x0, y0, x1, y1) in rects.items():
            if x0 <= co[0] <= x1 and y0 <= co[1] <= y1:
                return key
        return None

    def _on_drag(self, event, co):
        t, v = event.type, event.value
        ctx = self.ctx
        rm = self.rm
        kind = self.drag["kind"]
        if kind == "noop":  # the release after a double-click selection
            if (t == 'LEFTMOUSE' and v == 'RELEASE') or (v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}):
                self.drag = None
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if kind == "band":
            if t in MOVE:
                self._band_update(co)
            elif t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'} and v == 'PRESS':
                # Wheel: depth of each row (up = denser)
                self.drag["step"] *= 0.85 if t == 'WHEELUPMOUSE' else 1 / 0.85
                self.drag["pkey"] = None
                self._band_update(co)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._band_release(co)
                self._update_hover(co, event.shift, event.ctrl)
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.drag = None  # cancel: nothing is built (the mesh was not changed during the drag)
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if kind == "slice":
            if t in MOVE:
                self._slice_update(co)
            elif t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'} and v == 'PRESS':
                self.slice_scale = slice_cut.gesture_wheel(self.slice_scale, t == 'WHEELUPMOUSE')
                self._slice_update()
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._slice_update(co)
                pl = self.drag["plan"]
                self.drag = None
                if pl is not None:
                    ctx.push_undo()
                    slice_cut.apply(rm, pl, ctx.surface)
                self._update_hover(co, event.shift, event.ctrl)
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.drag = None  # cancel, nothing is cut
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if kind == "gmove":
            if t in MOVE:
                self._group_move(co)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._group_release(co)
                self._update_hover(co, event.shift, event.ctrl)
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                ctx.undo()  # cancelled mid-drag: back to before the press
                self.drag = None
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
            if kind == "delete":
                self.drag = None  # cancel the marking, delete nothing
                self._update_hover(co, event.shift, event.ctrl)
            elif kind in ("strip", "curve", "move"):
                # Cancelled mid-drag: back to before the press (grown faces are removed / the mesh dragged along by the
                # curve and soft selection is restored / the point returns to its place)
                ctx.undo()
                self.drag = None
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if t in MOVE:
            if kind == "move":
                vert = self.drag["vert"]
                if vert.is_valid:
                    snap = self._vert_snap(co, vert)
                    self.drag["snap"] = snap
                    if snap is not None:
                        rm.set_co(vert, rm.co(snap))  # snapped: merges on release
                        rm.changed()
                    else:
                        hit = ctx.view.hit(ctx.surface, co)
                        if hit is not None:
                            rm.set_co(vert, hit[0])
                            rm.changed()
            elif kind == "paint":
                prev = self._bridge_preview(co)
                if prev is not None:
                    self._create(prev)
                self.hover = None
            elif kind == "strip":
                self._strip_drag(co)
            elif kind == "relax":
                self._relax(co)
            elif kind == "delete":
                self.hover = self._mark(co, self.drag)
            elif kind == "curve":
                self.edit.drag_to(self.drag["which"], co)
        elif t == 'LEFTMOUSE' and v == 'RELEASE':
            if kind == "move":
                vert, other = self.drag["vert"], self.drag.get("snap")
                if other is not None and other.is_valid and vert.is_valid and other is not vert:
                    bmesh.ops.pointmerge(rm.bm, verts=[vert, other], merge_co=other.co.copy())
                    rm.changed()
            elif kind == "delete":
                if self.drag["marked"]:
                    ctx.push_undo()
                    self._apply_delete(self.drag["what"], self.drag["marked"])
            elif kind == "strip":
                rows = self.drag["rows"]
                end_origin = self._connect()
                if len(rows) < 2:
                    ctx.drop_undo()  # only a click, nothing pulled out: no faces grown
                    if (co - self.drag["press"]).length < ctx.view.px(CLICK_PX):
                        self._toggle_sel(self.drag["edge"])  # click on a border edge = select / deselect
                elif all(x.is_valid for r in rows for x in r):
                    raw = rm.snapshot()  # Free: the shape pulled out before the release
                    last = rows[-1]
                    anchor = (rm.co(last[0]) + rm.co(last[1])) / 2
                    self.edit = StripEdit.from_rows(ctx, rows, self.drag["origin"], end_origin)
                    self.edit.regen()
                    self._drop_choice()
                    self.choice = {"mode": "precise", "raw": raw, "precise": None, "anchor": anchor}
            elif kind == "curve" and self.edit is not None:
                self.edit.end_drag()
            self.drag = None
            self._update_hover(co, event.shift, event.ctrl)
        return True

    def on_wheel(self, event, up):
        if event.ctrl and not event.shift:
            if self.edit is not None:
                self.edit.scale_density(0.9 if up else 1.0 / 0.9)
            else:
                brush.resize(self.ctx, up)
            return True
        if event.shift and not event.ctrl:
            brush.resize(self.ctx, up)  # as in Face mode, Shift+wheel is the brush size too
            return True
        return False

    def confirm(self):
        """Enter: cut along the knife line if there is one; finish the strip that was just grown; fill the hole when
        the selection is a whole closed border.
        """
        if len(self.knife.pts) >= 2:
            self.ctx.push_undo()
            n = self.knife.apply()
            if not n:
                self.ctx.drop_undo()
            self.sel = [e for e in self.sel if e.is_valid]
            self._fill_cache = None
            return n
        self.knife.clear()
        self._drop_choice()
        if self.edit is not None:
            n = self.edit.faces()
            self.edit = self.edit_hover = None
            return n
        loop, pm = self._sel_fill()
        if loop is None or pm is None or not pm.faces:
            return 0
        self.ctx.push_undo()
        n = self.rm.add_patch(pm, self.ctx.surface, self.ctx.weld)
        self.sel = []
        self._fill_cache = None
        return n

    def leave(self):
        self._drop_choice()
        self.hover = self.drag = self.edit = self.edit_hover = None
        self.yellow = False
        self._last_click = None
        self.knife.clear()

    # ------------------------------------------------------------------ Display

    def status(self):
        if self.edit is not None:
            joined = " | joined to an edge" if self.edit.end else ""
            mode = " | Precise (Free button = as drawn)" if self.choice is not None else ""
            return f"new strip {self.edit.faces()} faces | width {self.edit.width:.4g}{joined}{mode}"
        if self.choice is not None:
            return "new strip kept as drawn | Free (Precise button = curve edit)"
        dr = self.drag
        if dr is not None and dr["kind"] == "gmove":
            n = len(dr["snaps"])
            text = f"move {dr['what']} ({len(dr['verts'])} points)"
            return text + (f" | snapped: release = merge {n} point(s)" if n else " | near a point = snap and merge")
        if dr is not None and dr["kind"] == "delete":
            return f"marked {len(dr['marked'])} {dr['what'] or 'item'}(s), release to delete, Esc to cancel"
        if dr is not None and dr["kind"] == "slice":
            return slice_cut.gesture_status(self.ctx, dr, self.slice_scale)
        if self.knife.active and dr is None:
            return self.knife.status()
        if dr is not None and dr["kind"] == "band":
            k = sum(ch["k"] for ch in dr["chains"])
            f = self._band_faces()
            if dr["target"] is not None:
                return f"join {k} edges to that border | {f} faces | Precise | release to build, Esc to cancel"
            text = f"extrude {k} edges | {f} faces | Free"
            if dr["short"] is not None:
                need, have = dr["short"]["short"]
                text += f" | that border can't take them ({have} edges, needs {need})"
            elif len(dr["chains"]) == 1:
                text += " | onto a border = join"
            return text + " | wheel = rows | release to build, Esc to cancel"
        sel = self._sel_edges()
        if sel and dr is None:
            name = next(label for key, label, _d in SEL_MODES if key == self.sel_mode)
            text = f"selected {len(sel)} border edge(s) | {name}"
            loop, pm = self._sel_fill()
            if loop is not None:
                if pm is not None:
                    text += f" | closed: Enter = fill {len(pm.faces)} faces"
                elif self._fill_is_outer():
                    text += " | closed: the outside of a patch, not a hole (nothing to fill)"
                else:
                    text += f" | closed, {len(loop)} edges: odd, can't fill with quads"
            return text
        bm = self.rm.bm
        dots = sum(1 for v in bm.verts if not v.link_edges)
        return f"verts {len(bm.verts)} | faces {len(bm.faces)} | dots {dots} | brush {self.brush_px:.0f}px"

    def hints(self):
        if self.edit is not None:
            return HINTS_EDIT
        if self.choice is not None:
            return HINTS_FREE
        return HINTS

    def _draw_band(self, p, dr):
        rm = self.rm
        if dr["target"] is not None and dr["patch"] is not None:
            # Precise: the joined result (blue grid lines like the Face mode preview) + the edges to join onto
            lines, tris = patch_draw_lists(dr["patch"])
            p.tris(tris, COLOR_FILL)
            p.lines(lines, COLOR_GRID, 2.0)
            W = [rm.co(v) for v in dr["target"]["verts"] if v.is_valid]
            ring = W + W[:1] if dr["target"]["closed"] else W
            p.lines([x for a, b in zip(ring, ring[1:]) for x in (a, b)], COLOR_LOOP, 6.0)
            p.points(W, COLOR_HOVER, 6.0)
            return
        for ch, rows in zip(dr["chains"], dr["rows"]):
            lines, tris = patch_draw_lists(patterns.rows_patch(rows, ch["closed"]))
            p.tris(tris, COLOR_FILL)
            p.lines(lines, COLOR_FILL_EDGE, 2.0)
        if dr["short"] is not None:
            es = dr["short"].get("edges") or []
            p.lines([rm.co(x) for e in es if e.is_valid for x in e.verts], COLOR_DELETE_LINE, 4.0)

    def draw(self, p):
        dr = self.drag
        if self.edit is not None:
            self.edit.draw(p, dr["which"] if dr is not None and dr["kind"] == "curve" else self.edit_hover)
        sel = self._sel_edges()
        if sel:
            rm = self.rm
            p.lines([rm.co(x) for e in sel for x in e.verts], COLOR_SEL, 5.0)
            if dr is None:
                _loop, pm = self._sel_fill()
                if pm is not None:
                    lines, tris = patch_draw_lists(pm)  # a whole loop: hole-fill preview, Enter builds it
                    p.tris(tris, COLOR_FILL)
                    p.lines(lines, COLOR_GRID, 1.5)
        if dr is not None and dr["kind"] == "band":
            self._draw_band(p, dr)
            return
        if dr is not None and dr["kind"] == "delete":
            self._draw_del(p, dr["what"], dr["marked"], True)
        if dr is not None and dr["kind"] == "slice":
            slice_cut.gesture_draw(p, dr)
            return
        self.knife.draw(p)
        h = self.hover
        if h is None or dr is not None and dr["kind"] in ("move", "curve", "gmove"):
            return
        kind = h["kind"]
        if kind in ("quad", "extend", "strip", "connect"):
            a, b, c, d = h["pts"]
            p.tris([a, b, c, a, c, d], COLOR_FILL)
            p.lines([a, b, b, c, c, d, d, a], COLOR_FILL_EDGE, 2.5)
            if kind == "connect":
                p.lines(h["edge"], COLOR_LOOP, 7.0)  # the edge to join onto
                p.points(h["edge"], COLOR_HOVER, 7.0)
        elif kind == "edge":
            # Yellow (same color as the Ctrl loop preview), white dots at both ends: still visible when the edge is
            # very short or covered by the panel
            p.lines(h["pts"], COLOR_LOOP, 7.0)
            p.points(h["pts"], COLOR_HOVER, 7.0)
        elif kind == "loop":
            pts = h["pts"]
            p.lines([x for i in range(len(pts) - 1) for x in (pts[i], pts[i + 1])], COLOR_LOOP, 3.0)
        elif kind == "del":
            self._draw_del(p, h["what"], [h["elem"]], False)
        elif kind == "vert":
            p.points(h["pts"], COLOR_HOVER, 15.0)
        elif kind == "medge":
            p.lines(h["pts"], COLOR_MOVE, 4.0)  # this edge can be dragged
        elif kind == "mface":
            pts = h["pts"]
            tris = [x for i in range(1, len(pts) - 1) for x in (pts[0], pts[i], pts[i + 1])]
            p.tris(tris, (1.0, 1.0, 1.0, 0.12))  # this face can be dragged
            p.lines([x for a, b in zip(pts, pts[1:] + pts[:1]) for x in (a, b)], COLOR_MOVE, 1.5)

    def draw_2d(self, p):
        """Vertices drawn in 2D (visible ones only), and the brush ring."""
        scr = self._screen()
        loose, other = [], []
        for v in self.rm.bm.verts:
            s = scr[v.index] if v.index < len(scr) else None
            if s is None:
                continue
            (loose if not v.link_edges else other).append(s)
        p.points(other, COLOR_VERT, 5.0)
        p.points(loose, COLOR_NODE, 9.0)
        border = None
        if self.drag is not None and self.drag["kind"] == "relax":
            border = self.drag["border"]
        elif self.hover is not None and self.hover["kind"] == "brush":
            border = self.hover["border"]
        if self.mouse is not None and border is not None:
            brush.draw_ring(p, self.ctx, self.mouse, border)
        dr = self.drag
        if dr is not None and dr["kind"] == "slice":
            slice_cut.gesture_draw_2d(p, self.ctx, dr)
        if dr is not None and dr["kind"] == "move" and dr.get("snap") is not None and dr["snap"].is_valid:
            self._draw_snap(p, dr["snap"])
        if dr is not None and dr["kind"] == "gmove":
            for i, w in enumerate(dr["snaps"].values()):
                if w.is_valid:
                    self._draw_snap(p, w, label=i == 0)
        self.knife.draw_2d(p)
        self._draw_choice(p)
        self._draw_sel_panel(p)

    def _draw_snap(self, p, v, label=True):
        """Dragged point snapped to another point: a yellow ring around that point, "merge" written beside it."""
        s = self.ctx.view.to2d(self.rm.co(v))
        if s is None:
            return
        sc = self.ctx.view.scale
        r = 11.0 * sc
        ring = [s + Vector((math.cos(k * math.tau / 24), math.sin(k * math.tau / 24))) * r for k in range(25)]
        p.lines([x for a, b in zip(ring, ring[1:]) for x in (a, b)], COLOR_LOOP, 2.5)
        p.points([s], COLOR_LOOP, 9.0)
        if not label:
            return
        try:
            blf.size(0, 11.0 * sc)
            blf.color(0, *COLOR_LOOP)
            blf.position(0, s.x + r + 5.0 * sc, s.y - 4.0 * sc, 0)
            blf.draw(0, "merge")
        except Exception:
            pass

    def _draw_sel_panel(self, p):
        """With edges selected, next to the edge selected last: the count of selected edges and the buttons for the
        two walk modes (small buttons like Free / Precise).
        """
        dr = self.drag
        if dr is not None and dr["kind"] != "noop":
            return
        rects = self._sel_panel_rects()
        if rects is None:
            return
        sc = self.ctx.view.scale
        sel = self._sel_edges()
        x0, y0, x1, y1 = rects["count"]
        p.rect(x0, y0, x1, y1, (0.08, 0.08, 0.08, 0.85))
        p.lines([(x0, y0), (x1, y0), (x1, y0), (x1, y1), (x1, y1), (x0, y1), (x0, y1), (x0, y0)],
                COLOR_SEL, 1.5)
        num = str(len(sel))
        loop = self._sel_loop() is not None
        try:
            blf.size(0, 13.0 * sc)
            nw = blf.dimensions(0, num)[0]
            blf.size(0, 9.0 * sc)
            label = "loop" if loop else "edges"
            lw = blf.dimensions(0, label)[0]
            tx = (x0 + x1) / 2 - (nw + 4.0 * sc + lw) / 2
            blf.size(0, 13.0 * sc)
            blf.color(0, *COLOR_SEL)
            blf.position(0, tx, y0 + 6.0 * sc, 0)
            blf.draw(0, num)
            blf.size(0, 9.0 * sc)
            blf.color(0, 1.0, 1.0, 1.0, 0.9)
            blf.position(0, tx + nw + 4.0 * sc, y0 + 6.5 * sc, 0)
            blf.draw(0, label)
        except Exception:
            pass
        for key, text, _desc in SEL_MODES:
            bx0, by0, bx1, by1 = rects[key]
            on = key == self.sel_mode
            p.rect(bx0, by0, bx1, by1, COLOR_SEL if on else (0.08, 0.08, 0.08, 0.85))
            p.lines([(bx0, by0), (bx1, by0), (bx1, by0), (bx1, by1), (bx1, by1), (bx0, by1), (bx0, by1), (bx0, by0)],
                    COLOR_SEL, 1.5)
            try:
                blf.size(0, 11.0 * sc)
                tw = blf.dimensions(0, text)[0]
                blf.position(0, (bx0 + bx1) / 2 - tw / 2, by0 + 6.0 * sc, 0)
                blf.color(0, *((0.05, 0.05, 0.05, 1.0) if on else (1.0, 1.0, 1.0, 0.95)))
                blf.draw(0, text)
            except Exception:
                pass

    def _draw_choice(self, p):
        """The switch that pops up after pulling a strip: Free (shape before the release) / Precise (curve editing)."""
        rects = self._choice_rects()
        if rects is None:
            return
        sc = self.ctx.view.scale
        for key, label in (("free", "Free"), ("precise", "Precise")):
            x0, y0, x1, y1 = rects[key]
            on = self.choice["mode"] == key
            p.rect(x0, y0, x1, y1, COLOR_FILL_EDGE if on else (0.08, 0.08, 0.08, 0.85))
            p.lines([(x0, y0), (x1, y0), (x1, y0), (x1, y1), (x1, y1), (x0, y1), (x0, y1), (x0, y0)],
                    COLOR_FILL_EDGE, 1.5)
            try:
                blf.size(0, 11.0 * sc)
                tw = blf.dimensions(0, label)[0]
                blf.position(0, (x0 + x1) / 2 - tw / 2, y0 + 6.0 * sc, 0)
                c = (0.05, 0.05, 0.05, 1.0) if on else (1.0, 1.0, 1.0, 0.95)
                blf.color(0, *c)
                blf.draw(0, label)
            except Exception:
                pass
