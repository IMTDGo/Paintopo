"""Face mode: draw guides; every closed region is filled with quads automatically.

The guides form a planar graph drawn on the surface:
  - An end point close to a node / an open vertex of the existing mesh / the middle of another line connects to
    it (a line hit in the middle is cut there, forming a T)
  - Lines that cross are cut at the crossing; a short stub left sticking out past the crossing is trimmed
    automatically
  - Ctrl + dragging a yellow node moves it; dropped on another node the two merge (without Ctrl, drawing from a
    yellow node draws a new line)
  - LMB click on a guide: adds a node there (cutting the line in two)
  - RMB on a guide: deletes that segment (the line between two nodes; the segment lights up while the cursor is
    on the line); RMB off the lines is the knife (knife.py, Enter cuts). RMB / Esc while drawing a line or
    smoothing only cancels that one action
  - Ctrl+RMB on a node: deletes that node; if exactly two lines meet there they are joined into one, otherwise
    the lines attached to it are deleted too
  - Ctrl+Shift+LMB: marks points / edges / faces of the mesh for deletion (same as Point mode, mesh_tools.py);
    they are deleted on release
  - Alt+LMB drag: slice (same as Point mode, slice_cut.py); a ring of faces grows where the cut goes
  - The border of the existing mesh is treated as "guides with a fixed segment count", so a new region can
    attach directly to the old mesh
  - A guide drawn between two closed border loops (e.g. the rings grown by two slices): previews a tube joining
    them (bridge); when the two loops differ in segment count the middle row transitions automatically (the
    difference has to be even)
  - A click inside a closed hole (or a loop drawn around the hole): previews the hole filled, following the
    surface curvature; click again to cancel
  - Shift is the smooth brush (brush.py, shared with Point mode): white over the mesh (the border stays put),
    yellow when Shift is pressed off the mesh (the border is smoothed too; it stays yellow for as long as Shift
    is held); a node attached to a border vertex follows the vertex
Region = a face of the planar graph (traced by sorting the lines at each node by angle); the fill pattern is
picked by the number of corners (patterns.py).
"""

import json
import math
import traceback

from mathutils import Vector
from mathutils.geometry import tessellate_polygon
from mathutils.kdtree import KDTree

from . import brush, core, patterns, slice_cut
from .capture import StrokeCapture
from .draw import COLOR_BAD, COLOR_CURRENT, COLOR_GRID, COLOR_GUIDE, COLOR_HOVER, COLOR_NODE, COLOR_VERT
from .knife import Knife
from .mesh_tools import MeshPick

# Key hints of the top hint panel: (spec, description); for spec see keymap.spec_tokens (keys follow the preferences)
HINTS = [  # laid out in two columns: drawing / nodes on the left; knife, slice, smooth, density on the right
    (('act', 'f_main', 'drag'), "draw a guide; closed areas fill (between two rings = bridge)"),
    (('act', 'f_main', 'click'), "on a guide = add a node; in a hole = fill it"),
    (('act', 'f_ctrl', 'drag'), "move a yellow node (onto a node = merge)"),
    (('act', 'f_delnode', 'click'), "on a node: delete it"),
    (('act', 'knife', 'click'), "on a guide = delete it; elsewhere = knife point"),
    (('act', 'mark', 'click'), "mark, release = delete (drag = more)"),
    (('act', 'slice', 'drag'), "slice: a ring of quads round the model"),
    (('act', 'f_shift', 'drag'), "smooth (start off the mesh = border too)"),
    (('act', 'wheel_ctrl'), "density"),
    (('act', 'wheel_shift'), "brush size"),
]
SHIFT_KEYS = {'LEFT_SHIFT', 'RIGHT_SHIFT'}

SNAP_PX = 28.0       # snap radius (times the UI scale)
NODE_PX = 10.0       # clicking a guide this close to a yellow node adds no node (a click on a yellow node adds nothing)
LINE_PX = 12.0       # an LMB click within this distance of a guide = add a node
TRIM_PX = 40.0       # a stub sticking out past a crossing is trimmed if shorter than this length
CORNER_DEG = 40.0    # only a turn larger than this angle counts as a corner of the region
MOVE = {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}


def _falloff(x):
    x = max(0.0, min(1.0, x))
    return 1.0 - x * x * (3.0 - 2.0 * x)


class Region:
    __slots__ = ("cycle", "sides", "n", "center", "rows", "valid", "patch", "lines", "outline", "reason",
                 "raw", "alts", "trans")

    def __init__(self, raw, alts, center, outline):
        self.raw = raw        # half-edges around the cycle (lines leaving a node)
        # Fill alternatives [(corners (indices into raw), transition)]: the first is computed from the turns,
        # the others are fallbacks for when that has no solution.
        # Transition: None = opposite sides must have the same segment count; 0 / 1 = sides 0 and 2 (or sides 1 and 3)
        # may differ by an even number of segments, with 3 → 1 transitions inserted in between
        self.alts = alts
        self.center = center
        self.outline = outline
        self.set_corners(*alts[0])

    def set_corners(self, corners, trans=None):
        self.trans = trans
        cyc = self.raw
        if corners:
            k0 = corners[0]
            cyc = cyc[k0:] + cyc[:k0]
            cs = [(k - k0) % len(cyc) for k in corners]
            self.sides = [cyc[cs[i]:(cs[i + 1] if i + 1 < len(cs) else len(cyc))] for i in range(len(cs))]
        else:
            self.sides = [cyc]
        self.cycle = cyc
        self.n = len(corners)
        self.rows = []
        self.valid = False
        self.patch = None
        self.lines = []
        self.reason = ""


class Patchy:
    """Region that skips the normal region solver (bridge between two loops, hole fill): patch already computed."""
    __slots__ = ("kind", "sides", "outline", "patch", "valid", "reason", "lines", "bad_lines", "center")

    def __init__(self, kind, sides, outline, patch, reason="", bad_lines=None):
        self.kind = kind
        self.sides = sides
        self.outline = outline
        self.patch = patch
        self.valid = patch is not None and bool(patch.faces)
        self.reason = reason
        self.lines = [patch.verts[i] for e in patch.edges() for i in e] if self.valid else []
        self.bad_lines = bad_lines
        self.center = sum(outline, Vector()) / max(1, len(outline))


class FaceTool(MeshPick):
    ALT_LMB = True  # Alt+LMB = slice (the operator does not pass it through to Blender)
    name = "FACE"

    def __init__(self, ctx):
        self.ctx = ctx
        self.nodes = {}        # nid -> Vector (world space)
        self.strokes = {}      # sid -> core.Stroke (lines drawn by the user, sid >= 0)
        self.implicit = {}     # sid -> core.Stroke (borders of the existing mesh, sid < 0)
        self.attached = set()  # nodes attached to border vertices of the mesh
        self._nid = 0
        self._sid = 0
        self.capture = None
        self.drag = None
        self.hover = None
        self.mouse = None
        self.smooth = None       # Shift smoothing in progress: {"scr", "border", "pins", "base"}
        self.brush_hover = None  # Shift held, not dragging: None / False (white) / True (yellow)
        self.line_hover = None   # cursor on a guide: where a click would add a node
        self.stroke_hover = None # cursor on a guide: the segment RMB would delete (sid)
        self.yellow = False      # Shift was pressed off the mesh: yellow smoothing until Shift is released
        self.regions = []
        self.preview_error = False  # the last refresh failed (the exception is printed to the system console)
        self._stats = None       # points / edges / faces the fill adds (by preview_stats; cleared when regions change)
        self._open_cache = None  # (mesh version, open vertices, KDTree): used by preview_stats
        self.holes = []          # holes to fill: position of one vertex on that border loop (world space)
        self._loops = []         # border loops of the mesh (computed by _link_mesh)
        self._per_loop = {}      # border loop → {index on the loop: node attached there}
        self._node_loop = {}     # node attached to a border → (loop, index)
        self._patch_cache = {}
        self._rs_cache = {}
        self._int_cache = {}     # segment count solver: the last solution of the same problem
        self.slice = None        # Alt+LMB slice drag in progress (the gesture dict of slice_cut)
        self.delete = None       # Ctrl+Shift+LMB marking for deletion in progress (the dict of mesh_tools)
        self.del_hover = None    # Ctrl+Shift hovering: the point / edge / face that would be marked
        self.knife = Knife(ctx)

    # ------------------------------------------------------------------ State

    def state(self):
        return ({k: p.copy() for k, p in self.nodes.items()},
                {k: s.copy() for k, s in self.strokes.items()}, self._nid, self._sid,
                [p.copy() for p in self.holes])

    def restore(self, st):
        nodes, strokes, self._nid, self._sid, holes = st
        self.holes = [p.copy() for p in holes]
        self.nodes = {k: p.copy() for k, p in nodes.items()}
        self.strokes = {k: s.copy() for k, s in strokes.items()}
        self.capture = self.drag = self.hover = self.smooth = self.line_hover = self.stroke_hover = None
        self.slice = self.delete = self.del_hover = None
        self.refresh()

    def dump(self):
        return json.dumps({
            "nodes": {str(k): list(p) for k, p in self.nodes.items()},
            "strokes": [[s.n0, s.n1, [list(p) for p in s.points]] for s in self.strokes.values()],
            "holes": [list(p) for p in self.holes],
        })

    def load(self, text):
        try:
            data = json.loads(text)
            self.nodes = {int(k): Vector(v) for k, v in data["nodes"].items()}
            self.strokes = {}
            for i, (n0, n1, pts) in enumerate(data["strokes"]):
                if n0 in self.nodes and n1 in self.nodes:
                    self.strokes[i] = core.Stroke([Vector(p) for p in pts], n0, n1)
            self._nid = max(self.nodes, default=-1) + 1
            self._sid = len(data["strokes"])
            self.holes = [Vector(p) for p in data.get("holes", [])]
        except (ValueError, KeyError, TypeError):
            self.nodes, self.strokes, self.holes = {}, {}, []
        self.refresh()

    # ------------------------------------------------------------------ Helpers

    def _new_node(self, p):
        nid = self._nid
        self._nid += 1
        self.nodes[nid] = p.copy()
        return nid

    def _add_stroke(self, pts, a, b):
        sid = self._sid
        self._sid += 1
        self.strokes[sid] = core.Stroke(pts, a, b)
        return sid

    def _len2d(self, pts):
        view = self.ctx.view
        s = [view.to2d(p) for p in pts]
        return sum((s[i + 1] - s[i]).length for i in range(len(s) - 1)
                   if s[i] is not None and s[i + 1] is not None)

    def _merge_node(self, old, new):
        for st in self.strokes.values():
            if st.n0 == old:
                st.n0 = new
                st.points[0] = self.nodes[new].copy()
                st.touch()
            if st.n1 == old:
                st.n1 = new
                st.points[-1] = self.nodes[new].copy()
                st.touch()

    def _cleanup(self):
        """Tidy up the guides:
        - Tiny line fragments: their two end nodes are merged
        - Two lines joining the same two nodes and lying almost on top of each other: only one is kept
        - A short stub attached to a crossing with its other end loose: trimmed
        - Nodes without any line: deleted
        """
        view = self.ctx.view
        tiny = view.px(6.0)
        radius = view.px(SNAP_PX)
        for sid in list(self.strokes):
            st = self.strokes.get(sid)
            if st is None:
                continue
            if st.n0 == st.n1:
                if self._len2d(st.points) < radius * 2:
                    del self.strokes[sid]
                continue
            if self._len2d(st.points) < tiny:
                del self.strokes[sid]
                self._merge_node(st.n1, st.n0)
        by_pair = {}
        for sid, st in list(self.strokes.items()):
            if st.n0 == st.n1:
                continue
            mid = view.to2d(core.point_at(st.points, core.cumulative(st.points), st.length * 0.5))
            key = frozenset((st.n0, st.n1))
            dup = False
            for m in by_pair.get(key, []):
                if mid is not None and m is not None and (mid - m).length < radius:
                    dup = True
                    break
            if dup:
                del self.strokes[sid]
            else:
                by_pair.setdefault(key, []).append(mid)

        limit = view.px(TRIM_PX)
        while True:
            deg = self._degrees()
            stubs = [sid for sid, s in self.strokes.items()
                     if s.n0 != s.n1 and sorted((deg[s.n0], deg[s.n1]))[0] == 1
                     and max(deg[s.n0], deg[s.n1]) >= 3 and self._len2d(s.points) < limit]
            if not stubs:
                break
            for sid in stubs:
                del self.strokes[sid]
        used = {n for s in self.strokes.values() for n in (s.n0, s.n1)}
        self.nodes = {n: p for n, p in self.nodes.items() if n in used}

    def _split(self, sid, cuts):
        """cuts: [(seg, frac, point, nid)]"""
        st = self.strokes.pop(sid)
        cuts = sorted(cuts, key=lambda c: (c[0], c[1]))
        pieces = core.cut_polyline(st.points, [(c[0], c[1], c[2]) for c in cuts])
        ends = [st.n0] + [c[3] for c in cuts] + [st.n1]
        for k, pts in enumerate(pieces):
            a, b = ends[k], ends[k + 1]
            if a == b and core.polyline_length(pts) < 1e-9:
                continue
            pts[0] = self.nodes[a].copy()
            pts[-1] = self.nodes[b].copy()
            self._add_stroke(pts, a, b)

    # ------------------------------------------------------------------ Snapping

    def _snap(self, co2d, skip_node=None, skip_strokes=()):
        """Search in order: node → open vertex of the mesh → the middle of another line."""
        ctx = self.ctx
        view, surf, tol = ctx.view, ctx.surface, ctx.tol
        radius = view.px(SNAP_PX)

        best, bd = None, radius
        for nid, p in self.nodes.items():
            if nid == skip_node:
                continue
            s = view.to2d(p)
            if s is None:
                continue
            d = (s - co2d).length
            if d < bd and view.visible(p, surf, tol):
                best, bd = ("node", nid), d
        if best:
            return best

        rm = ctx.rm
        scr = rm.screen(view, surf, tol)
        for v in rm.bm.verts:
            s = scr[v.index]
            if s is None or not rm.is_open(v):
                continue
            d = (s - co2d).length
            if d < bd:
                best, bd = ("vert", rm.co(v)), d
        if best:
            return best

        for sid, st in self.strokes.items():
            if sid in skip_strokes:
                continue
            s2d = [view.to2d(p) for p in st.points]
            d, i, t = core.closest_on_polyline_2d(s2d, co2d)
            if d < bd:
                p = st.points[i].lerp(st.points[i + 1], t)
                if view.visible(p, surf, tol):
                    best, bd = ("split", sid, i, t, p), d
        return best

    def _resolve(self, target, fallback):
        if target is None:
            return self._new_node(fallback)
        if target[0] == "node":
            return target[1]
        if target[0] == "vert":
            return self._new_node(target[1])
        _, sid, i, t, p = target
        nid = self._new_node(p)
        self._split(sid, [(i, t, p, nid)])
        return nid

    def _hover_node(self, co, radius=SNAP_PX):
        view = self.ctx.view
        best, bd = None, view.px(radius)
        for nid, p in self.nodes.items():
            if nid in self.attached:
                continue
            s = view.to2d(p)
            if s is None:
                continue
            d = (s - co).length
            if d < bd and view.visible(p, self.ctx.surface, self.ctx.tol):
                best, bd = nid, d
        return best

    # ------------------------------------------------------------------ Adding guides

    def _degrees(self):
        deg = {}
        for s in self.strokes.values():
            deg[s.n0] = deg.get(s.n0, 0) + 1
            deg[s.n1] = deg.get(s.n1, 0) + 1
        return deg

    def _crossings(self, pts):
        """Crossings of the new line with the old lines on screen (the depths must be close too), sorted by position
        along the new line.

        A crossing right next to a node of the old line that "already joins two or more lines" counts as the new
        line passing through that node (node is set to that node and the old line is not cut separately); a loose
        end of an old line is still cut as usual, and the extra stub is trimmed afterward.
        Returns (hits, total length of the new line on screen).
        """
        ctx = self.ctx
        view = ctx.view
        radius = view.px(SNAP_PX)
        gap = max(2.0 * ctx.quad_size, 0.02 * ctx.surface.size)
        new2d = [view.to2d(p) for p in pts]
        if any(s is None for s in new2d):
            return [], 0.0
        cum = [0.0]
        for i in range(len(new2d) - 1):
            cum.append(cum[-1] + (new2d[i + 1] - new2d[i]).length)
        deg = self._degrees()
        found = []
        for sid, st in self.strokes.items():
            s2d = [view.to2d(p) for p in st.points]
            for i, t, j, u in core.segment_hits_2d(new2d, s2d):
                x = new2d[i].lerp(new2d[i + 1], t)
                pn = pts[i].lerp(pts[i + 1], t)
                po = st.points[j].lerp(st.points[j + 1], u)
                if (pn - po).length > gap:
                    continue  # they cross on screen, but one is actually in front of the other
                node, nd = None, radius
                for end in (st.n0, st.n1):
                    e2d = view.to2d(self.nodes[end])
                    if e2d is not None and deg.get(end, 0) >= 2 and (x - e2d).length < nd:
                        node, nd = end, (x - e2d).length
                found.append({"i": i, "t": t, "sid": sid, "j": j, "u": u, "po": po, "x": x,
                              "arc": cum[i] + (cum[i + 1] - cum[i]) * t, "node": node})
        found.sort(key=lambda h: h["arc"])
        out = []
        last_on = {}
        for h in found:
            if out and ((h["x"] - out[-1]["x"]).length < 2.0 or
                        (h["node"] is not None and h["node"] == out[-1]["node"])):
                continue
            # Several crossings of the same old line within a very short distance (the old line doubles back on screen):
            # only the first one counts
            if h["sid"] in last_on and h["arc"] - last_on[h["sid"]] < radius:
                continue
            last_on[h["sid"]] = h["arc"]
            out.append(h)
        return out, cum[-1]

    def _finish_stroke(self):
        cap, self.capture = self.capture, None
        if cap is None or not cap.valid():
            return False
        ctx = self.ctx
        view = ctx.view
        reach = view.px(TRIM_PX)
        lasso = self._lasso_holes(cap.pts2d)
        if lasso:
            # A loop drawn around closed holes: those holes are to be filled (the line itself is not kept)
            ctx.push_undo()
            for li in lasso:
                if self._hole_index(li) is None:
                    self.holes.append(ctx.rm.co(self._loops[li][0]).copy())
            self.refresh()
            return True
        ctx.push_undo()

        # First see whether the line crosses an old line near its start or end: if so it was "drawn too far"; the
        # crossing wins and no end-point snapping is done
        # This uses the points sampled at equal spacing on screen and ray-cast back onto the surface, as they are.
        # No resampling in 3D: where the line crosses a deep groove or a silhouette,
        # 3D resampling would add points across the depth gap; projected back onto the surface they fold back and forth
        # on screen and cross other lines several times.
        raw = cap.polyline()
        hits, total = self._crossings(raw)
        over0 = any(h["node"] is None and h["arc"] < reach for h in hits)
        over1 = any(h["node"] is None and total - h["arc"] < reach for h in hits)

        start = None if over0 else self._snap(cap.pts2d[0])
        n0 = self._resolve(start, cap.pts[0])
        end = None if over1 else self._snap(cap.pts2d[-1])
        n1 = self._resolve(end, cap.pts[-1])

        pts = cap.polyline(self.nodes[n0] if start else None, self.nodes[n1] if end else None)
        pts[0], pts[-1] = self.nodes[n0].copy(), self.nodes[n1].copy()
        if n0 == n1 and self._len2d(pts) < view.px(SNAP_PX) * 4:
            ctx.undo()
            return False

        hits, total = self._crossings(pts)
        tiny = view.px(4.0)
        hits = [h for h in hits
                if h["node"] not in (n0, n1)
                and not (start and h["arc"] < tiny) and not (end and total - h["arc"] < tiny)]
        by_sid = {}
        cuts = []
        for h in hits:
            if h["node"] is not None:
                cuts.append((h["i"], h["t"], self.nodes[h["node"]], h["node"]))
                continue
            nid = self._new_node(h["po"])
            cuts.append((h["i"], h["t"], h["po"], nid))
            by_sid.setdefault(h["sid"], []).append((h["j"], h["u"], h["po"], nid))
        for sid, c in by_sid.items():
            self._split(sid, c)

        pieces = core.cut_polyline(pts, [(c[0], c[1], c[2]) for c in cuts])
        ends = [n0] + [c[3] for c in cuts] + [n1]
        last = len(pieces) - 1
        for k, pc in enumerate(pieces):
            a, b = ends[k], ends[k + 1]
            short = self._len2d(pc) < reach
            if last > 0 and short and ((k == 0 and start is None) or (k == last and end is None)):
                continue  # the stub sticking out past the crossing
            if a == b and self._len2d(pc) < view.px(SNAP_PX):
                continue
            pc[0], pc[-1] = self.nodes[a].copy(), self.nodes[b].copy()
            self._add_stroke(pc, a, b)
        self._cleanup()
        self.refresh()
        return True

    # ------------------------------------------------------------------ Dragging nodes

    def _deform(self, sid, base, nid, target):
        st = self.strokes[sid]
        cum = core.cumulative(base)
        total = cum[-1] or 1.0
        delta = target - (base[0] if st.n0 == nid else base[-1])
        new = []
        for k, p in enumerate(base):
            w = 0.0
            if st.n0 == nid:
                w = max(w, _falloff(cum[k] / total))
            if st.n1 == nid:
                w = max(w, _falloff((total - cum[k]) / total))
            new.append(p + delta * w)
        for k in range(1, len(new) - 1):
            hit = self.ctx.surface.nearest(new[k])
            if hit is not None:
                new[k] = hit[0]
        if st.n0 == nid:
            new[0] = target.copy()
        if st.n1 == nid:
            new[-1] = target.copy()
        st.points = new
        st.touch()

    def _drag_start(self, nid):
        if nid is None or nid in self.attached:
            return False
        self.ctx.push_undo()
        base = {sid: [p.copy() for p in st.points]
                for sid, st in self.strokes.items() if nid in (st.n0, st.n1)}
        self.drag = {"nid": nid, "base": base}
        return True

    def _drag_move(self, co):
        hit = self.ctx.view.hit(self.ctx.surface, co)
        if hit is None:
            return
        nid = self.drag["nid"]
        self.nodes[nid] = hit[0].copy()
        for sid, base in self.drag["base"].items():
            self._deform(sid, base, nid, hit[0])
        moved = set(self.drag["base"])
        self._stats = None
        self.regions = [r for r in self.regions
                        if not any(h[0] in moved for side in r.sides for h in side)]

    def _drag_end(self):
        drag, self.drag = self.drag, None
        nid = drag["nid"]
        s = self.ctx.view.to2d(self.nodes[nid])
        target = self._snap(s, skip_node=nid, skip_strokes=set(drag["base"])) if s is not None else None
        if target is not None:
            if target[0] == "vert":
                dest, pos = None, target[1]
            else:
                dest = self._resolve(target, None)
                pos = self.nodes[dest]
            for sid, base in drag["base"].items():
                if sid in self.strokes:
                    self._deform(sid, base, nid, pos)
            if dest is None:
                self.nodes[nid] = pos.copy()
            else:
                for st in self.strokes.values():
                    if st.n0 == nid:
                        st.n0 = dest
                    if st.n1 == nid:
                        st.n1 = dest
                del self.nodes[nid]
                radius = self.ctx.view.px(SNAP_PX)
                for sid in [k for k, st in self.strokes.items()
                            if st.n0 == st.n1 == dest and self._len2d(st.points) < radius * 2]:
                    del self.strokes[sid]
        self._cleanup()
        self.refresh()

    # ------------------------------------------------------------------ Existing mesh borders

    def _link_mesh(self):
        """Mark the nodes that lie on border vertices of the mesh as attached, and generate guides with a fixed
        segment count along the border.
        """
        rm = self.ctx.rm
        self.implicit = {}
        self.attached = set()
        self._per_loop, self._node_loop = {}, {}
        self._loops = loops = rm.boundary_loops()
        if not self.nodes or not loops:
            return
        flat = [(li, k, rm.co(v)) for li, lp in enumerate(loops) for k, v in enumerate(lp)]
        kd = KDTree(len(flat))
        for idx, (_li, _k, p) in enumerate(flat):
            kd.insert(p, idx)
        kd.balance()
        tol = self.ctx.weld * 10.0
        per_loop = {}
        for nid, p in self.nodes.items():
            _co, idx, dist = kd.find(p)
            if idx is not None and dist <= tol:
                li, k, vp = flat[idx]
                self.nodes[nid] = vp.copy()
                self.attached.add(nid)
                per_loop.setdefault(li, {}).setdefault(k, nid)
                self._node_loop[nid] = (li, k)
        for st in self.strokes.values():
            st.points[0] = self.nodes[st.n0].copy()
            st.points[-1] = self.nodes[st.n1].copy()

        self._per_loop = per_loop
        sid = -1
        for li, marks in per_loop.items():
            if len(marks) < 2:
                continue
            lp = loops[li]
            n = len(lp)
            ks = sorted(marks)
            for a in range(len(ks)):
                k0, k1 = ks[a], ks[(a + 1) % len(ks)]
                count = (k1 - k0) % n
                pts = [rm.co(lp[(k0 + i) % n]) for i in range(count + 1)]
                key = ("m", rm.version, li, k0, k1)
                self.implicit[sid] = core.Stroke(pts, marks[k0], marks[k1], exact=True, key=key)
                sid -= 1

        # A line the user traced once more along the mesh border: the mesh wins
        q = self.ctx.quad_size
        for usid, ust in list(self.strokes.items()):
            for ist in self.implicit.values():
                if {ust.n0, ust.n1} != {ist.n0, ist.n1}:
                    continue
                um = core.point_at(ust.points, core.cumulative(ust.points), ust.length * 0.5)
                im = core.point_at(ist.points, core.cumulative(ist.points), ist.length * 0.5)
                if (um - im).length < q:
                    del self.strokes[usid]
                    break

    # ------------------------------------------------------------------ Finding regions

    def _find_regions(self):
        ctx = self.ctx
        surf, q = ctx.surface, ctx.quad_size
        graph = dict(self.strokes)
        graph.update(self.implicit)

        deg = {}
        for st in graph.values():
            deg[st.n0] = deg.get(st.n0, 0) + 1
            deg[st.n1] = deg.get(st.n1, 0) + 1
        changed = True
        while changed:  # drop dangling lines (regions only look at the closed part)
            changed = False
            for sid in list(graph):
                st = graph[sid]
                if st.n0 != st.n1 and (deg[st.n0] <= 1 or deg[st.n1] <= 1):
                    deg[st.n0] -= 1
                    deg[st.n1] -= 1
                    del graph[sid]
                    changed = True
        if not graph:
            return [], graph

        normals = {}
        dirs = {}
        out = {}
        for sid, st in graph.items():
            for nid in (st.n0, st.n1):
                if nid not in normals:
                    normals[nid] = surf.normal(self.nodes[nid])
            d = max(min(q, 0.12 * st.length), 1e-9)
            dirs[sid, False] = core.start_tangent(st.points, d)
            dirs[sid, True] = core.start_tangent(st.points[::-1], d)
            out.setdefault(st.n0, []).append((sid, False))
            out.setdefault(st.n1, []).append((sid, True))
        pos = {}
        for nid, hs in out.items():
            t1, t2 = core.tangent_basis(normals[nid])
            hs.sort(key=lambda h: math.atan2(dirs[h].dot(t2), dirs[h].dot(t1)))
            for i, h in enumerate(hs):
                pos[h] = i

        def head(h):
            st = graph[h[0]]
            return st.n1 if h[1] else st.n0

        def tail(h):
            st = graph[h[0]]
            return st.n0 if h[1] else st.n1

        def nxt(h):
            lst = out[tail(h)]
            return lst[(pos[(h[0], not h[1])] - 1) % len(lst)]

        seen = set()
        regions = []
        for h0 in list(pos):
            if h0 in seen:
                continue
            cyc, h = [], h0
            while h not in seen and len(cyc) < 1000:
                seen.add(h)
                cyc.append(h)
                h = nxt(h)
            if h == h0:
                r = self._make_region(cyc, graph, dirs, normals, head, deg)
                if r is not None:
                    regions.append(r)
        return regions, graph

    def _make_region(self, cyc, graph, dirs, normals, head, deg):
        ctx = self.ctx
        seq = [head(h) for h in cyc]
        if len(set(seq)) != len(seq):
            return None
        if all(graph[h[0]].exact for h in cyc):
            return None
        pts = []
        for sid, rev in cyc:
            p = graph[sid].points
            pts.extend((p[::-1] if rev else p)[:-1])
        if len(pts) < 3:
            return None
        c = sum(pts, Vector()) / len(pts)
        navg = sum((normals[v] for v in seq), Vector())
        if navg.length < 1e-6:
            navg = ctx.surface.normal(c)
        navg.normalize()
        area = sum((pts[i] - c).cross(pts[(i + 1) % len(pts)] - c).dot(navg) for i in range(len(pts)))
        if area <= 0.0:
            return None  # the outer cycle (the face traced clockwise)
        hit = ctx.surface.project(c, navg)
        center = hit[0] if hit is not None else c
        d = ctx.rm.distance_to_faces(center)
        if d is not None and d < 0.3 * ctx.quad_size:
            return None  # a place that already has mesh

        turns = []
        for k, h in enumerate(cyc):
            prev = cyc[k - 1]
            tin = -dirs[prev[0], not prev[1]]
            turns.append(core.signed_angle(tin, dirs[h], normals[seq[k]]))
        corners = [k for k, t in enumerate(turns) if t > CORNER_DEG]
        alts = [(corners, None)]
        # Fallback: when there is no solution (e.g. one side of a triangle is a mesh edge of 1 segment, and two spokes
        # can never add up to 1), switch to a quad.
        # A quad always has a solution as long as opposite sides have the same segment count. With too few corners, add
        # the nodes that turn the most (nodes with another line coming in take priority),
        # with too many corners, keep the four that turn the most.
        quad = corners if len(corners) == 4 else None
        if len(corners) != 4 and len(cyc) >= 4:
            if len(corners) < 4:
                rest = sorted((k for k in range(len(cyc)) if k not in corners),
                              key=lambda k: turns[k] + (30.0 if deg.get(seq[k], 0) >= 3 else 0.0), reverse=True)
                quad = sorted(corners + rest[:4 - len(corners)])
            else:
                quad = sorted(sorted(corners, key=lambda k: turns[k], reverse=True)[:4])
            alts.append((quad, None))
        # Last fallback: when the opposite sides of the quad have fixed segment counts that do not match (e.g. the
        # top and bottom sides are both edges of the existing mesh, 6 segments against 4),
        # let one pair of opposite sides differ by an even number of segments, with a row of 3 → 1 transitions in
        # between. Only used when the normal fill patterns have no solution.
        if quad is not None:
            alts += [(quad, 0), (quad, 1)]
        return Region(cyc, alts, center, pts + pts[:1])

    # ------------------------------------------------------------------ Segment counts + filling faces

    def _side_points(self, side, graph, values):
        out = []
        for sid, rev in side:
            st = graph[sid]
            n = values["s", sid]
            key = (st.key, n)
            pts = self._rs_cache.get(key)
            if pts is None:
                pts = [p.copy() for p in st.points] if st.exact else core.resample(st.points, n)
                self._rs_cache[key] = pts
            p = pts[::-1] if rev else pts
            out.extend(p if not out else p[1:])
        return out

    def refresh(self):
        """Recompute the preview of every region. Errors are not raised: a raised exception would stop the whole
        tool, and since the guides are already stored back on the object, the same error would come up again on
        the next entry and the tool could never be entered again.
        """
        self._stats = None
        try:
            self._refresh()
            self.preview_error = False
        except Exception:
            traceback.print_exc()
            self.regions = []
            self.preview_error = True

    def preview_stats(self):
        """How many (vertices, edges, faces, triangles) the mesh gains once the fill is confirmed; None when no
        region can be filled.

        Same as commit: on borders shared by adjacent regions, and for points lying on an open border of the
        existing mesh, points within the weld distance of each other count as one point.
        """
        if self._stats is not None:
            return self._stats or None
        ok = [r for r in self.regions if r.valid and r.patch is not None and r.patch.faces]
        if not ok:
            self._stats = ()
            return None
        rm, w = self.ctx.rm, self.ctx.weld
        key = (rm.version, id(rm.bm), len(rm.bm.verts))
        if self._open_cache is None or self._open_cache[0] != key:
            # Open vertices of the existing mesh: no rescan while the mesh is unchanged (scanning a large mesh every
            # time is slow)
            opn = [v for v in rm.bm.verts if rm.is_open(v)]
            kd_old = KDTree(len(opn))
            for i, v in enumerate(opn):
                kd_old.insert(rm.co(v), i)
            kd_old.balance()
            self._open_cache = (key, opn, kd_old)
        _key, old, kd_old = self._open_cache
        n0 = len(old)
        pts, ids = [], []
        for r in ok:
            ids.append(n0 + len(pts))
            pts.extend(r.patch.verts)
        kd = KDTree(len(pts))
        for i, p in enumerate(pts):
            kd.insert(p, i)
        kd.balance()
        parent = list(range(n0 + len(pts)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def union(a, b):
            a, b = find(a), find(b)
            if a != b:
                if b < n0:  # an existing point becomes the root, so a later lookup can tell whether it is existing
                    a, b = b, a
                parent[b] = a

        for i, p in enumerate(pts):
            for _co, j, _d in kd_old.find_range(p, w):
                union(n0 + i, j)
            for _co, j, _d in kd.find_range(p, w):
                union(n0 + i, n0 + j)
        roots = {find(i) for i in range(n0, n0 + len(pts))}
        verts = sum(1 for c in roots if c >= n0)
        edges, faces, tris = set(), 0, 0
        for r, base in zip(ok, ids):
            for f in r.patch.faces:
                faces += 1
                tris += len(f) - 2
                for k in range(len(f)):
                    a, b = find(base + f[k]), find(base + f[(k + 1) % len(f)])
                    if a != b:
                        edges.add((a, b) if a < b else (b, a))
        new_edges = sum(1 for a, b in edges
                        if not (a < n0 and b < n0 and rm.bm.edges.get((old[a], old[b]))))
        self._stats = (verts, new_edges, faces, tris)
        return self._stats

    def _refresh(self):
        self._link_mesh()
        regions, graph = self._find_regions()
        if len(self._rs_cache) > 4000:
            self._rs_cache.clear()

        # Solve the segment counts of all regions together. When a region has no solution (or the counts found cannot
        # be filled), switch to its fallback corners and solve again,
        # if the fallbacks fail as well, take it out and solve again: the segment counts of the other regions are not
        # dragged down by it.
        choice = [0] * len(regions)
        for _attempt in range(8):
            values, failed = self._solve(regions, graph, choice)
            if not failed:
                break
            for ri in failed:
                choice[ri] = choice[ri] + 1 if choice[ri] + 1 < len(regions[ri].alts) else None
        for ri, r in enumerate(regions):
            if choice[ri] is None or ri in failed:
                r.valid = False
                r.reason = r.reason or "counts"
        if len(self._patch_cache) > 400:
            self._patch_cache.clear()
        self.regions = regions + self._bridge_regions() + self._hole_regions()

    def _solve(self, regions, graph, choice):
        """Solve the segment counts and build the patches according to choice (which corner alternative each region
        uses; None = not filled for now). Returns (values, the regions that failed).
        """
        q = self.ctx.quad_size
        prob = patterns.IntProblem()
        for sid, st in graph.items():
            if st.exact:
                prob.var(("s", sid), len(st.points) - 1, fixed=len(st.points) - 1)
            else:
                prob.var(("s", sid), st.length / q)

        active = []
        for ri, r in enumerate(regions):
            if choice[ri] is None:
                continue
            r.set_corners(*r.alts[choice[ri]])
            active.append(ri)
            S = [[(("s", sid), 1) for sid, _ in side] for side in r.sides]
            L = [sum(graph[sid].length for sid, _ in side) for side in r.sides]
            neg = lambda terms: [(k, -c) for k, c in terms]
            a = lambda name, ri=ri: ("a", ri, name)
            if r.n == 4 and r.trans is not None:
                # Sides p and p+2 differ by 2t segments (t sets of 3 → 1 transitions, positive or negative); the other
                # pair of opposite sides is equal as usual
                p = r.trans
                prob.var(a("t"), 0.0, 4.0, lo=None)
                r.rows = [prob.eq(S[p] + neg(S[p + 2]) + [(a("t"), -2)]), prob.eq(S[1 - p] + neg(S[3 - p]))]
            elif r.n == 4:
                r.rows = [prob.eq(S[0] + neg(S[2])), prob.eq(S[1] + neg(S[3]))]
            elif r.n == 2:
                prob.var(a(0), L[0] / (2 * q), 0.5)
                prob.var(a(1), L[1] / (2 * q), 0.5)
                r.rows = [prob.eq([(a(0), 1), (a(1), -1)]), prob.eq(S[0] + neg(S[1]))]
            elif r.n in (0, 1):
                for k in range(3):
                    prob.var(a(k), L[0] / (4 * q), 0.5)
                r.rows = [prob.eq([(a(0), 1), (a(2), -1)]),
                          prob.eq([(a(0), 1), (a(1), 2), (a(2), 1)] + neg(S[0]))]
                if r.n == 0:
                    prob.var(a("ring"), 0.35 * L[0] / (2 * math.pi) / q, 0.5)
            elif 3 <= r.n <= 8:
                for i, side in enumerate(r.sides):
                    pts = [p for sid, rev in side
                           for p in (graph[sid].points[::-1] if rev else graph[sid].points)]
                    mid = core.point_at(pts, core.cumulative(pts), L[i] * 0.5)
                    prob.var(a(i), (mid - r.center).length / q, 0.5)
                n = r.n
                r.rows = [prob.eq(S[i] + [(a((i - 1) % n), -1), (a((i + 1) % n), -1)]) for i in range(n)]
            else:
                r.reason = "too many corners"

        if len(self._int_cache) > 2000:
            self._int_cache.clear()
        values, bad = prob.solve(cache=self._int_cache) if active else ({}, set())
        relax = self.ctx.relax
        failed = []
        for ri in active:
            r = regions[ri]
            if r.reason or set(r.rows) & bad:
                r.reason = r.reason or "counts"
                failed.append(ri)
                continue
            sides = [self._side_points(side, graph, values) for side in r.sides]
            aux = tuple(values.get(("a", ri, k)) for k in ("ring", 0, 1, 2, 3, 4, 5, 6, 7))
            key = (r.n, tuple((graph[sid].key, rev, values["s", sid]) for side in r.sides for sid, rev in side),
                   aux, relax)
            patch = self._patch_cache.get(key)
            if patch is None:
                patch = self._build(r, ri, sides, values)
                if patch is not None:
                    self._patch_cache[key] = patch
            if patch is None:
                r.reason = "counts"
                failed.append(ri)
                continue
            r.patch = patch
            r.valid = True
            if r.trans is not None and len(sides[0]) == len(sides[2]) and len(sides[1]) == len(sides[3]):
                r.trans = None  # transition allowed, but the solution has equal opposite sides: not actually used
            v = patch.verts
            r.lines = [v[i] for e in patch.edges() for i in e]
        return values, failed

    def _build(self, r, ri, sides, values):
        surf = self.ctx.surface
        relax = self.ctx.relax
        a = lambda name: values.get(("a", ri, name))
        if r.n == 4:
            if len(sides[0]) != len(sides[2]) or len(sides[1]) != len(sides[3]):
                return patterns.fill_quad_transition(surf, sides, relax)
            return patterns.fill_quad(surf, sides, relax)
        if r.n == 2:
            s0, s1 = sides
            x, y = a(0), a(1)
            if not (0 < x < len(s0) - 1 and 0 < y < len(s1) - 1):
                return None
            return patterns.fill_quad(surf, [s0[:x + 1], s0[x:], s1[:y + 1], s1[y:]], relax)
        if r.n in (0, 1):
            side = sides[0]
            total = len(side) - 1
            k = [a(0), a(1), a(2)]
            k.append(total - sum(k))
            if min(k) < 1:
                return None
            if r.n == 1:
                return patterns.fill_quad(surf, patterns.split_closed(side, k), relax)
            return patterns.fill_disk(surf, side, k, a("ring"), relax)
        spokes = [a(i) for i in range(r.n)]
        for i in range(r.n):
            if not 0 < spokes[i - 1] < len(sides[i]) - 1:
                return None
        return patterns.fill_ngon(surf, sides, spokes, relax)

    # ------------------------------------------------------------------ Bridge between two loops, hole filling

    def _bridge_regions(self):
        """One guide whose two ends are each attached to a closed border loop (each of the two loops has only this
        one node): a tube grows between the two loops.
        """
        out = []
        loops, per_loop, nl = self._loops, self._per_loop, self._node_loop
        if not loops or not self.strokes:
            return out
        ctx = self.ctx
        rm, surf, q = ctx.rm, ctx.surface, ctx.quad_size
        deg = self._degrees()
        for sid, st in self.strokes.items():
            a, b = st.n0, st.n1
            if a == b or a not in nl or b not in nl:
                continue
            (la, ka), (lb, kb) = nl[a], nl[b]
            if la == lb or len(per_loop.get(la, ())) != 1 or len(per_loop.get(lb, ())) != 1:
                continue
            if deg.get(a, 0) != 1 or deg.get(b, 0) != 1:
                continue
            mid = core.point_at(st.points, core.cumulative(st.points), st.length * 0.5)
            dm = rm.distance_to_faces(mid)
            if dm is not None and dm < 0.3 * q:
                continue  # the line is drawn on the existing mesh (e.g. between the two borders of one ring of faces)
            LA, LB = loops[la], loops[lb]
            ra = [rm.co(v) for v in LA[ka:] + LA[:ka]]
            rb = patterns.align_ring(ra, [rm.co(v) for v in LB[kb:] + LB[:kb]])
            n = max(1, round(st.length / q))
            key = ("bridge", rm.version, la, ka, lb, kb, st.key, n, ctx.relax)
            if key in self._patch_cache:
                patch = self._patch_cache[key]
            else:
                patch = patterns.bridge_rings(surf, ra, rb, core.resample(st.points, n), ctx.relax)
                self._patch_cache[key] = patch
            reason = "" if patch is not None else f"bridge: {len(ra)} vs {len(rb)} edges (odd difference)"
            ring_lines = _segments(ra + ra[:1]) + _segments(rb + rb[:1])
            out.append(Patchy("bridge", [[(sid, False)]], ra + ra[:1], patch, reason, ring_lines))
        return out

    def _loop_pts(self, li):
        rm = self.ctx.rm
        return [rm.co(v) for v in self._loops[li]]

    def _hole_like(self, li):
        """This border loop surrounds empty space (a hole); it is not the outline of a piece of mesh.

        A border loop follows the winding direction of the faces (faces on its left-hand side): clockwise round a
        hole, counter-clockwise round the outline of a piece of mesh.
        The loop has to face roughly one way (one that goes round a pillar does not count).
        """
        ctx = self.ctx
        pts = self._loop_pts(li)
        nrm = sum((ctx.surface.normal(p) for p in pts), Vector())
        if nrm.length < 0.3 * len(pts):
            return False  # goes all the way round the model (e.g. a ring of faces on a pillar)
        nrm.normalize()
        c = sum(pts, Vector()) / len(pts)
        area = sum((pts[i] - c).cross(pts[(i + 1) % len(pts)] - c).dot(nrm) for i in range(len(pts)))
        return area < 0.0

    def _hole_index(self, li):
        tol = self.ctx.weld * 10.0
        pts = self._loop_pts(li)
        for i, hp in enumerate(self.holes):
            if any((p - hp).length <= tol for p in pts):
                return i
        return None

    def _hole_regions(self):
        out = []
        if not self.holes:
            return out
        ctx = self.ctx
        keep, used = [], set()
        for hp in self.holes:
            li = None
            tol = ctx.weld * 10.0
            for k in range(len(self._loops)):
                if k not in used and any((p - hp).length <= tol for p in self._loop_pts(k)):
                    li = k
                    break
            if li is None:
                continue  # that border loop is gone (filled or deleted)
            keep.append(hp)
            used.add(li)
            if li in self._per_loop:
                continue  # a guide is attached to that loop: left to the normal regions
            pts = self._loop_pts(li)
            key = ("hole", ctx.rm.version, li, len(pts), ctx.relax)
            if key in self._patch_cache:
                patch = self._patch_cache[key]
            else:
                patch = patterns.fill_hole(ctx.surface, pts, ctx.relax)
                self._patch_cache[key] = patch
            reason = "" if patch is not None else f"hole: {len(pts)} edges (odd)"
            out.append(Patchy("hole", [], pts + pts[:1], patch, reason, _segments(pts + pts[:1])))
        self.holes = keep
        return out

    def _hole_at(self, co):
        """Which closed border loop surrounds the hole the cursor clicked in (the clicked spot must be on the surface
        and have no mesh): the index of the loop, or None.
        """
        ctx = self.ctx
        if not self._loops or self._over_mesh(co):
            return None
        hit = ctx.view.hit(ctx.surface, co)
        if hit is None:
            return None
        P, N = hit
        t1, t2 = core.tangent_basis(N)
        best = None
        for li in range(len(self._loops)):
            if not self._hole_like(li):
                continue
            pts = self._loop_pts(li)
            uv = [((p - P).dot(t1), (p - P).dot(t2)) for p in pts]
            w = 0.0
            prev = math.atan2(uv[-1][1], uv[-1][0])
            for x, y in uv:
                a = math.atan2(y, x)
                d = a - prev
                if d > math.pi:
                    d -= 2 * math.pi
                elif d < -math.pi:
                    d += 2 * math.pi
                w += d
                prev = a
            if abs(w) < math.pi:
                continue
            area = 0.5 * abs(sum(uv[i][0] * uv[(i + 1) % len(uv)][1] - uv[(i + 1) % len(uv)][0] * uv[i][1]
                                 for i in range(len(uv))))
            if best is None or area < best[0]:
                best = (area, li)
        return best[1] if best is not None else None

    def _toggle_hole(self, li):
        ctx = self.ctx
        ctx.push_undo()
        i = self._hole_index(li)
        if i is not None:
            del self.holes[i]
        else:
            self.holes.append(ctx.rm.co(self._loops[li][0]).copy())
        self.refresh()
        return True

    def _lasso_holes(self, pts2d):
        """The drawn line closes up (its two ends meet) and fully encloses some closed border loops (which are also
        holes): returns those loops.
        """
        view = self.ctx.view
        if len(pts2d) < 8 or (pts2d[0] - pts2d[-1]).length > view.px(SNAP_PX):
            return []
        poly = [(p.x, p.y) for p in pts2d]

        def inside(x, y):
            c = False
            n = len(poly)
            for i in range(n):
                x0, y0 = poly[i]
                x1, y1 = poly[(i + 1) % n]
                if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                    c = not c
            return c

        out = []
        for li in range(len(self._loops)):
            ss = [view.to2d(p) for p in self._loop_pts(li)]
            if any(s is None for s in ss) or not all(inside(s.x, s.y) for s in ss):
                continue
            if self._hole_like(li):
                out.append(li)
        return out

    def commit(self):
        ok = [r for r in self.regions if r.valid]
        if not ok:
            return 0
        ctx = self.ctx
        ctx.push_undo()
        faces = 0
        for r in ok:
            faces += ctx.rm.add_patch(r.patch, ctx.surface, ctx.weld)
        used = {sid for r in ok for side in r.sides for sid, _ in side if sid >= 0}
        for sid in used:
            self.strokes.pop(sid, None)
        self._cleanup()
        self.refresh()
        return faces

    # ------------------------------------------------------------------ Events

    def on_event(self, event, co):
        t, v = event.type, event.value
        self.mouse = co
        if (t in SHIFT_KEYS and v == 'RELEASE') or (t not in SHIFT_KEYS and not event.shift):
            self.yellow = False  # releasing Shift (also in the middle of a drag) ends the yellow brush
        if self.slice is not None:
            return self._on_slice(event, co)
        if self.delete is not None:
            if t in MOVE:
                self.del_hover = self._mark(co, self.delete)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                dr, self.delete = self.delete, None
                if dr["marked"]:
                    self.ctx.push_undo()
                    self._apply_delete(dr["what"], dr["marked"])
                    self.refresh()
                self._update_hover(co, event.shift, event.ctrl)
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.delete = None  # cancel the marking, delete nothing
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if self.smooth is not None:
            if t in MOVE:
                self._smooth_step(co)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._smooth_end()
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.ctx.undo()  # cancel in the middle of smoothing (restore clears smooth)
            return True
        if self.capture is not None:
            if t in MOVE:
                self.capture.add(co)
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.capture = None  # cancel in the middle of drawing: this line is discarded
                self._update_hover(co, event.shift, event.ctrl)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                if self.capture.valid():
                    self._finish_stroke()
                else:
                    self.capture = None  # just a click: on a guide = add a node, in a hole = fill / unfill that hole
                    if not self._click_add(co):
                        li = self._hole_at(co)
                        if li is not None:
                            self._toggle_hole(li)
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if self.drag is not None:
            if t in MOVE:
                self._drag_move(co)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._drag_end()
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.ctx.undo()  # cancel in the middle of a node drag: back to before the drag (restore clears drag)
            return True
        if t in MOVE or t in {'LEFT_CTRL', 'RIGHT_CTRL'} or t in SHIFT_KEYS:
            ctrl = event.ctrl if t not in {'LEFT_CTRL', 'RIGHT_CTRL'} else v == 'PRESS'
            shift = event.shift if t not in SHIFT_KEYS else v == 'PRESS'
            if t in SHIFT_KEYS and v == 'PRESS' and not ctrl and not self.yellow and not getattr(event, "is_repeat", False):
                self.yellow = not self._over_mesh(co)
            self._update_hover(co, shift, ctrl)
            if self.knife.active:
                self.knife.on_move(co)
            return False
        if t == 'RIGHTMOUSE':
            if v == 'RELEASE' and self.knife.press is not None:
                self.knife.on_release(co)  # RMB drag = the knife draws a straight segment
                return True
            if v == 'PRESS' and event.ctrl and not event.shift:
                nid = self._node_at(co)
                if nid is not None:
                    self._delete_node(nid)
                    self._update_hover(co, False, True)
                return True
            return False
        if t == 'LEFTMOUSE':
            if v == 'PRESS':
                if event.alt:
                    self.slice = slice_cut.gesture_begin(co)
                    self.hover = self.line_hover = self.stroke_hover = self.brush_hover = None
                elif event.ctrl and event.shift:
                    tgt = self._delete_target(co)
                    self.delete = self._delete_begin(tgt, co)
                    self.del_hover = tgt
                elif event.ctrl:
                    self._drag_start(self._hover_node(co))
                elif event.shift:
                    self._smooth_begin(co, self.yellow or not self._over_mesh(co))
                else:
                    self.capture = StrokeCapture(self.ctx.view, self.ctx.surface)
                    self.capture.add(co)
            return True
        return False

    def on_wheel(self, event, up):
        if event.ctrl and not event.shift:
            self.ctx.quad_size *= 0.9 if up else 1.0 / 0.9
            self.refresh()
            return True
        if event.shift and not event.ctrl:
            brush.resize(self.ctx, up)
            return True
        return False

    @property
    def busy(self):
        """In the middle of drawing a line, dragging a node, smoothing, slicing or marking for deletion: every event
        goes to the tool first (Esc / RMB only cancel that one action).
        """
        return (self.capture is not None or self.drag is not None or self.smooth is not None
                or self.slice is not None or self.delete is not None)

    def on_rmb(self, co):
        """RMB (no modifier key, not dragging): with the cursor on a guide it deletes that segment; off the lines =
        the knife adds a point. Does not leave the tool.
        """
        sid = self._stroke_at(co)
        if sid is None:
            self.knife.on_press(co)
            return True
        self.ctx.push_undo()
        del self.strokes[sid]
        self._cleanup()  # nodes left without a line are removed too
        self.refresh()
        self._update_hover(co, False, False)
        return True

    def on_esc(self):
        """Esc (not dragging): cancels the knife."""
        if self.knife.active:
            self.knife.clear()
            return True
        return False

    def _node_at(self, co):
        """The visible node near the cursor (nodes attached to the mesh border count too)."""
        view = self.ctx.view
        best, bd = None, view.px(SNAP_PX)
        for nid, p in self.nodes.items():
            s = view.to2d(p)
            if s is None:
                continue
            d = (s - co).length
            if d < bd and view.visible(p, self.ctx.surface, self.ctx.tol):
                best, bd = nid, d
        return best

    def _delete_node(self, nid):
        """Delete a node: if exactly two lines meet there they are joined into one (the reverse of clicking a guide
        to add a node); otherwise the lines attached to it are deleted too.
        """
        touching = [sid for sid, st in self.strokes.items() if nid in (st.n0, st.n1)]
        self.ctx.push_undo()
        if len(touching) == 2 and all(self.strokes[x].n0 != self.strokes[x].n1 for x in touching):
            s1, s2 = (self.strokes[x] for x in touching)
            p1, a = (s1.points, s1.n0) if s1.n1 == nid else (s1.points[::-1], s1.n1)   # ends at nid
            p2, b = (s2.points, s2.n1) if s2.n0 == nid else (s2.points[::-1], s2.n0)   # starts at nid
            for x in touching:
                del self.strokes[x]
            self._add_stroke([q.copy() for q in p1] + [q.copy() for q in p2[1:]], a, b)
        else:
            for x in touching:
                del self.strokes[x]
        self.nodes.pop(nid, None)
        self._cleanup()
        self.refresh()
        return True

    def _on_slice(self, event, co):
        """Alt+LMB slice drag in progress (same as Point mode): moving updates the preview, the wheel adjusts the
        density, releasing builds it, Esc / RMB cancels.
        """
        t, v = event.type, event.value
        ctx = self.ctx
        dr = self.slice
        if t in MOVE:
            slice_cut.gesture_update(ctx, dr, ctx.slice_scale, co)
        elif t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'} and v == 'PRESS':
            ctx.slice_scale = slice_cut.gesture_wheel(ctx.slice_scale, t == 'WHEELUPMOUSE')
            slice_cut.gesture_update(ctx, dr, ctx.slice_scale)
        elif t == 'LEFTMOUSE' and v == 'RELEASE':
            slice_cut.gesture_update(ctx, dr, ctx.slice_scale, co)
            pl = dr["plan"]
            self.slice = None
            if pl is not None:
                ctx.push_undo()
                slice_cut.apply(ctx.rm, pl, ctx.surface)
                self.refresh()
            self._update_hover(co, event.shift, event.ctrl)
        elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
            self.slice = None  # cancel, nothing is cut
            self._update_hover(co, event.shift, event.ctrl)
        return True

    def _stroke_at(self, co):
        """The sid of the visible guide segment near the cursor (within LINE_PX); existing mesh borders do not count."""
        ctx = self.ctx
        view = ctx.view
        best, bd = None, view.px(LINE_PX)
        for sid, st in self.strokes.items():
            d, i, t = core.closest_on_polyline_2d([view.to2d(p) for p in st.points], co)
            if i >= 0 and d < bd and view.visible(st.points[i].lerp(st.points[i + 1], t), ctx.surface, ctx.tol):
                best, bd = sid, d
        return best

    def _update_hover(self, co, shift, ctrl):
        self.line_hover = self.stroke_hover = self.del_hover = None
        self.brush_hover = (self.yellow or not self._over_mesh(co)) if shift and not ctrl else None
        if shift and ctrl:
            self.hover = None
            self.del_hover = self._delete_target(co)
        elif ctrl:
            self.hover = self._node_at(co)  # yellow = draggable; attached to the border = not, but Ctrl+RMB deletes it
        elif shift:
            self.hover = None
        else:
            self.hover = None
            hit = self._line_at(co)
            self.line_hover = hit[3] if hit is not None else None
            self.stroke_hover = self._stroke_at(co)

    def _line_at(self, co):
        """The guide near the cursor (within LINE_PX): (sid, seg, frac, point); too close to a node does not count."""
        ctx = self.ctx
        view = ctx.view
        best, bd = None, view.px(LINE_PX)
        for sid, st in self.strokes.items():
            d, i, t = core.closest_on_polyline_2d([view.to2d(p) for p in st.points], co)
            if i >= 0 and d < bd:
                best, bd = (sid, i, t, st.points[i].lerp(st.points[i + 1], t)), d
        if best is None or not view.visible(best[3], ctx.surface, ctx.tol):
            return None
        s = view.to2d(best[3])
        near = view.px(NODE_PX)
        if s is None or any((q is not None and (q - s).length < near) for q in (view.to2d(p) for p in self.nodes.values())):
            return None
        return best

    def _click_add(self, co):
        """A click on a guide: adds a node there, cutting the line in two."""
        hit = self._line_at(co)
        if hit is None:
            return False
        sid, i, t, p = hit
        self.ctx.push_undo()
        nid = self._new_node(p)
        self._split(sid, [(i, t, p, nid)])
        self._cleanup()
        self.refresh()
        return True

    # ------------------------------------------------------------------ Shift: smoothing

    def _over_mesh(self, co):
        """A visible retopo face is under the cursor (faces on the back of the model, or hidden behind the high-poly,
        do not count).
        """
        return self.ctx.face_under(co) is not None

    def _smooth_begin(self, co, border):
        ctx = self.ctx
        rm = ctx.rm
        ctx.push_undo()
        pins = {}
        if border and self.attached:
            # Nodes attached to border vertices: remember which vertex, so that when the border is smoothed the node
            # (and the lines joined to it) follows along
            opn = [v for v in rm.bm.verts if rm.is_open(v)]
            if opn:
                kd = KDTree(len(opn))
                for i, v in enumerate(opn):
                    kd.insert(rm.co(v), i)
                kd.balance()
                tol = ctx.weld * 10.0
                for nid in self.attached:
                    _co, i, dist = kd.find(self.nodes[nid])
                    if i is not None and dist <= tol:
                        pins[nid] = opn[i]
        base = {sid: [p.copy() for p in st.points] for sid, st in self.strokes.items()
                if st.n0 in pins or st.n1 in pins}
        self.smooth = {"scr": list(rm.screen(ctx.view, ctx.surface, ctx.tol)), "border": border,
                       "pins": pins, "base": base}
        self.brush_hover = None
        self._smooth_step(co)

    def _smooth_step(self, co):
        sm = self.smooth
        brush.relax_at(self.ctx, sm["scr"], co, sm["border"])
        if not sm["pins"]:
            return
        rm = self.ctx.rm
        for nid, v in sm["pins"].items():
            if v.is_valid:
                self.nodes[nid] = rm.co(v).copy()
        for sid, base in sm["base"].items():
            st = self.strokes.get(sid)
            if st is None:
                continue
            pts = base
            for nid in {st.n0, st.n1} & set(sm["pins"]):
                self._deform(sid, pts, nid, self.nodes[nid])
                pts = st.points
        moved = set(sm["base"])
        self._stats = None
        self.regions = [r for r in self.regions
                        if not any(h[0] in moved for side in r.sides for h in side)]

    def _smooth_end(self):
        self.smooth = None
        self.refresh()

    def confirm(self):
        """Enter: if the knife has a knife line, cut along it; otherwise build the previewed faces."""
        if len(self.knife.pts) >= 2:
            self.ctx.push_undo()
            n = self.knife.apply()
            if not n:
                self.ctx.drop_undo()
            self.refresh()
            return n
        self.knife.clear()
        return self.commit()

    def leave(self):
        self.capture = self.drag = self.hover = self.smooth = self.brush_hover = self.line_hover = None
        self.stroke_hover = self.slice = self.delete = self.del_hover = None
        self.yellow = False
        self.knife.clear()

    # ------------------------------------------------------------------ Display

    def status(self):
        if self.slice is not None:
            return slice_cut.gesture_status(self.ctx, self.slice, self.ctx.slice_scale)
        if self.delete is not None:
            dr = self.delete
            return f"marked {len(dr['marked'])} {dr['what'] or 'item'}(s), release to delete, Esc to cancel"
        if self.knife.active:
            return self.knife.status()
        ok = sum(1 for r in self.regions if r.valid)
        bad = len(self.regions) - ok
        text = f"guides {len(self.strokes)} | fill {ok}"
        if self.stroke_hover in self.strokes and self.capture is None and self.drag is None:
            text = "RMB: delete this segment | " + text
        if bad:
            text += f" | {bad} can't fill (red)"
            why = next((r.reason for r in self.regions if not r.valid and isinstance(r, Patchy) and r.reason), "")
            if why:
                text += f": {why}"
        nb = sum(1 for r in self.regions if r.valid and isinstance(r, Patchy) and r.kind == "bridge")
        nh = sum(1 for r in self.regions if r.valid and isinstance(r, Patchy) and r.kind == "hole")
        nt = sum(1 for r in self.regions if r.valid and isinstance(r, Region) and r.trans is not None)
        if nt:
            text += f" | 3-to-1 {nt}"
        if nb:
            text += f" | bridge {nb}"
        if nh:
            text += f" | hole {nh}"
        if self.preview_error:
            text += " | preview failed (see the system console)"
        return text + f" | quad size {self.ctx.quad_size:.4g} | brush {self.ctx.brush_px:.0f}px"

    def hints(self):
        return HINTS

    def ui_at(self, co):
        """Face mode has no buttons of its own."""
        return False

    def draw(self, p):
        grid, bad, bad_tris = [], [], []
        for r in self.regions:
            if r.valid:
                grid.extend(r.lines)
            elif getattr(r, "bad_lines", None) is not None:
                bad.extend(r.bad_lines)
            else:
                bad.extend(_segments(r.outline))
                bad_tris.extend(_fill_tris(r.outline))
        p.lines(grid, COLOR_GRID, 1.5)
        # Regions that cannot be filled: covered with translucent red; the red outline is drawn on top of the guides
        # (otherwise the orange lines would cover it)
        p.tris(bad_tris, (COLOR_BAD[0], COLOR_BAD[1], COLOR_BAD[2], 0.28))
        guide = []
        for st in self.strokes.values():
            guide.extend(_segments(st.points))
        # The segment RMB would delete: a thick white line is laid underneath (it lights up)
        hs = self.strokes.get(self.stroke_hover) if self.capture is None and self.drag is None and self.smooth is None else None
        if hs is not None:
            p.lines(_segments(hs.points), (COLOR_HOVER[0], COLOR_HOVER[1], COLOR_HOVER[2], 0.75), 6.0)
        p.lines(guide, COLOR_GUIDE, 2.5)
        p.lines(bad, COLOR_BAD, 3.0)
        if self.capture is not None and len(self.capture.pts) > 1:
            p.lines(_segments(self.capture.pts), COLOR_CURRENT, 2.5)
        # Yellow nodes can be Ctrl-dragged; light blue nodes are attached to border vertices of the existing mesh and
        # have a fixed position
        p.points([q for n, q in self.nodes.items() if n not in self.attached], COLOR_NODE, 9.0)
        p.points([q for n, q in self.nodes.items() if n in self.attached], COLOR_VERT, 9.0)
        if self.hover is not None and self.hover in self.nodes:
            p.points([self.nodes[self.hover]], COLOR_HOVER, 15.0)
        if self.line_hover is not None and self.capture is None and self.drag is None:
            p.points([self.line_hover], COLOR_HOVER, 8.0)  # a click would add a node here
        if self.drag is not None:
            p.points([self.nodes[self.drag["nid"]]], COLOR_HOVER, 15.0)
        if self.delete is not None:
            self._draw_del(p, self.delete["what"], self.delete["marked"], True)
        elif self.del_hover is not None:
            self._draw_del(p, self.del_hover["what"], [self.del_hover["elem"]], False)
        if self.slice is not None:
            slice_cut.gesture_draw(p, self.slice)
        self.knife.draw(p)

    def draw_2d(self, p):
        """Shift smooth-brush ring (white: border stays put; yellow: border too), slice line, knife line."""
        border = self.smooth["border"] if self.smooth is not None else self.brush_hover
        if self.mouse is not None and border is not None:
            brush.draw_ring(p, self.ctx, self.mouse, border)
        if self.slice is not None:
            slice_cut.gesture_draw_2d(p, self.ctx, self.slice)
        self.knife.draw_2d(p)


def _fill_tris(outline):
    """Cut the outline of a region (a closed polyline on the surface) into triangles, for filling it with color."""
    pts = [q for i, q in enumerate(outline) if i == 0 or (q - outline[i - 1]).length_squared > 1e-16]
    if len(pts) > 1 and (pts[0] - pts[-1]).length_squared < 1e-16:
        pts.pop()
    if len(pts) < 3:
        return []
    try:
        tris = tessellate_polygon([pts])
    except Exception:
        return []
    return [pts[k] for t in tris for k in t]


def _segments(pts):
    out = []
    for a, b in zip(pts, pts[1:]):
        out.append(a)
        out.append(b)
    return out
