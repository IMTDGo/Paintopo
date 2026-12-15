"""面模式：畫導引線，任何封閉區域都自動填四邊形。

導引線構成一張畫在表面上的平面圖：
  - 端點靠近節點 / 既有網格的開放頂點 / 別條線的中段，就接上去（中段會被切開成 T 字）
  - 和別條線交叉就在交點切開；超出交點一小截的線頭自動剪掉
  - Ctrl + 拖曳黃點可以移動它，放到別的節點上就合併（不按 Ctrl 從黃點上畫是畫新線）
  - 左鍵在導引線上點一下：在那裡加一個節點（把線切成兩段）
  - 右鍵在導引線上：刪掉那一段（兩個節點之間的那條線；游標停在線上時那段會亮起來）；
    不在線上的右鍵照舊離開工具。畫線、平滑到一半按右鍵 / Esc 只取消那一下
  - 既有網格的邊界會被當成「固定段數的導引線」，新區域可以直接接在舊網格旁邊
  - Shift 是平滑筆刷（和點模式共用 brush.py）：網格上白色（邊界不動），網格外按下 Shift 黃色
    （邊界一起平滑，Shift 按著不放就一直是黃色）；貼在邊界頂點上的節點跟著頂點走
區域 = 平面圖的面（用每個節點上各條線的夾角排序來繞），依角數挑填法（patterns.py）。
"""

import json
import math

from mathutils import Vector
from mathutils.geometry import tessellate_polygon
from mathutils.kdtree import KDTree

from . import brush, core, patterns
from .capture import StrokeCapture

HINTS = [  # 上方面板排成兩欄：左邊畫線 / 節點，右邊密度與 Shift 平滑
    ("LMB drag", "draw guide, closed loops fill"),
    ("Ctrl+drag yellow", "move node (drop on a node = merge)"),
    ("Click a guide", "add a node there"),
    ("RMB on a guide", "delete that segment"),
    ("Enter", "build faces"),
    ("Ctrl+Wheel", "density"),
    ("Shift on mesh", "white smooth, border stays"),
    ("Shift off mesh", "yellow smooth + border, held = stays"),
    ("Shift+Wheel", "brush size"),
]
SHIFT_KEYS = {'LEFT_SHIFT', 'RIGHT_SHIFT'}

SNAP_PX = 28.0       # 吸附半徑（乘介面縮放）
NODE_PX = 10.0       # 點導引線加節點時，離黃點這個距離內不加（點在黃點上不會多一個點）
LINE_PX = 12.0       # 左鍵在導引線這個距離內點一下 = 加節點
TRIM_PX = 40.0       # 交點外多出來、短於這個長度的線頭會被剪掉
CORNER_DEG = 40.0    # 轉角大於這個角度才算區域的角
MOVE = {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}


def _falloff(x):
    x = max(0.0, min(1.0, x))
    return 1.0 - x * x * (3.0 - 2.0 * x)


class Region:
    __slots__ = ("cycle", "sides", "n", "center", "rows", "valid", "patch", "lines", "outline", "reason",
                 "raw", "alts")

    def __init__(self, raw, alts, center, outline):
        self.raw = raw        # 繞一圈的半邊（從節點出發的線）
        self.alts = alts      # 角的選法（raw 的索引）；第一個是照轉角算的，後面是解不出來時的備案
        self.center = center
        self.outline = outline
        self.set_corners(alts[0])

    def set_corners(self, corners):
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


class FaceTool:
    name = "FACE"

    def __init__(self, ctx):
        self.ctx = ctx
        self.nodes = {}        # nid -> Vector（世界座標）
        self.strokes = {}      # sid -> core.Stroke（使用者畫的線，sid >= 0）
        self.implicit = {}     # sid -> core.Stroke（既有網格邊界，sid < 0）
        self.attached = set()  # 貼在網格邊界頂點上的節點
        self._nid = 0
        self._sid = 0
        self.capture = None
        self.drag = None
        self.hover = None
        self.mouse = None
        self.smooth = None       # Shift 平滑中：{"scr", "border", "pins", "base"}
        self.brush_hover = None  # Shift 按著、沒在拖：None / False（白）/ True（黃）
        self.line_hover = None   # 游標在導引線上：點一下會加節點的位置
        self.stroke_hover = None # 游標在導引線上：右鍵會刪掉的那一段（sid）
        self.yellow = False      # 在網格外按下 Shift：放開 Shift 前一直是黃色平滑
        self.regions = []
        self._patch_cache = {}
        self._rs_cache = {}

    # ------------------------------------------------------------------ 狀態

    def state(self):
        return ({k: p.copy() for k, p in self.nodes.items()},
                {k: s.copy() for k, s in self.strokes.items()}, self._nid, self._sid)

    def restore(self, st):
        nodes, strokes, self._nid, self._sid = st
        self.nodes = {k: p.copy() for k, p in nodes.items()}
        self.strokes = {k: s.copy() for k, s in strokes.items()}
        self.capture = self.drag = self.hover = self.smooth = self.line_hover = self.stroke_hover = None
        self.refresh()

    def dump(self):
        return json.dumps({
            "nodes": {str(k): list(p) for k, p in self.nodes.items()},
            "strokes": [[s.n0, s.n1, [list(p) for p in s.points]] for s in self.strokes.values()],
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
        except (ValueError, KeyError, TypeError):
            self.nodes, self.strokes = {}, {}
        self.refresh()

    # ------------------------------------------------------------------ 小工具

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
        """整理導引線：
        - 極短的碎線：兩端節點合併
        - 兩條線連同樣的兩個節點、而且幾乎疊在一起：只留一條
        - 接在交叉點上、另一頭懸空的短線頭：剪掉
        - 沒有線的節點：刪掉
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

    # ------------------------------------------------------------------ 吸附

    def _snap(self, co2d, skip_node=None, skip_strokes=()):
        """依序找：節點 → 網格開放頂點 → 別條線的中段。"""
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

    # ------------------------------------------------------------------ 新增導引線

    def _degrees(self):
        deg = {}
        for s in self.strokes.values():
            deg[s.n0] = deg.get(s.n0, 0) + 1
            deg[s.n1] = deg.get(s.n1, 0) + 1
        return deg

    def _crossings(self, pts):
        """新線和舊線在螢幕上的交點（深度也要接近），依新線上的位置排序。

        交點如果就在舊線一個「已經接了兩條以上線」的節點旁邊，視為新線經過那個節點
        （node 設成那個節點，不另外切舊線）；舊線的懸空線頭則照樣切，多出來的線頭之後會被剪掉。
        回傳 (hits, 新線在螢幕上的總長)。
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
                    continue  # 螢幕上交叉，但其實一前一後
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
            # 同一條舊線在很短的距離內被交叉好幾次（舊線在螢幕上折返）：只算第一次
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
        ctx.push_undo()

        # 先看頭尾附近有沒有和舊線交叉：有的話是「畫過頭」，以交點為準，不做端點吸附
        # 直接用螢幕上等距取樣、raycast 回表面的點。不在 3D 重取樣：線跨過深的凹槽或輪廓時，
        # 3D 重取樣會在斷層上補點，投回表面後在螢幕上折來折去，和別條線交叉好幾次。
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
                continue  # 超出交點的線頭
            if a == b and self._len2d(pc) < view.px(SNAP_PX):
                continue
            pc[0], pc[-1] = self.nodes[a].copy(), self.nodes[b].copy()
            self._add_stroke(pc, a, b)
        self._cleanup()
        self.refresh()
        return True

    # ------------------------------------------------------------------ 拖動節點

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

    # ------------------------------------------------------------------ 既有網格邊界

    def _link_mesh(self):
        """把落在網格邊界頂點上的節點標成 attached，並沿邊界生成固定段數的導引線。"""
        rm = self.ctx.rm
        self.implicit = {}
        self.attached = set()
        if not self.nodes:
            return
        loops = rm.boundary_loops()
        if not loops:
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
        for st in self.strokes.values():
            st.points[0] = self.nodes[st.n0].copy()
            st.points[-1] = self.nodes[st.n1].copy()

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

        # 使用者沿著網格邊界又描了一次的線：以網格為準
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

    # ------------------------------------------------------------------ 找區域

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
        while changed:  # 去掉懸空的線（區域只看封閉的部分）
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
            return None  # 外圈（順時針繞的那一面）
        hit = ctx.surface.project(c, navg)
        center = hit[0] if hit is not None else c
        d = ctx.rm.distance_to_faces(center)
        if d is not None and d < 0.3 * ctx.quad_size:
            return None  # 已經有網格的地方

        turns = []
        for k, h in enumerate(cyc):
            prev = cyc[k - 1]
            tin = -dirs[prev[0], not prev[1]]
            turns.append(core.signed_angle(tin, dirs[h], normals[seq[k]]))
        corners = [k for k, t in enumerate(turns) if t > CORNER_DEG]
        alts = [corners]
        # 備案：解不出來（例如三角形的一邊是 1 段的網格邊，兩根輻條加起來不可能是 1）時改成四邊形。
        # 四邊形只要對邊段數相同，一定有解。角不夠就補轉得最多的節點（有別條線接進來的節點優先），
        # 角太多就留轉得最多的四個。
        if len(corners) != 4 and len(cyc) >= 4:
            if len(corners) < 4:
                rest = sorted((k for k in range(len(cyc)) if k not in corners),
                              key=lambda k: turns[k] + (30.0 if deg.get(seq[k], 0) >= 3 else 0.0), reverse=True)
                alts.append(sorted(corners + rest[:4 - len(corners)]))
            else:
                alts.append(sorted(sorted(corners, key=lambda k: turns[k], reverse=True)[:4]))
        return Region(cyc, alts, center, pts + pts[:1])

    # ------------------------------------------------------------------ 分段數 + 填面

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
        ctx = self.ctx
        self._link_mesh()
        regions, graph = self._find_regions()
        if len(self._rs_cache) > 4000:
            self._rs_cache.clear()

        # 一起解所有區域的段數。有區域解不出來（或解出來的段數填不了）就換它的備案角再解一次，
        # 備案也不行就把它拿掉重解：其他區域的段數不會被它拖累。
        choice = [0] * len(regions)
        for _attempt in range(5):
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
        self.regions = regions

    def _solve(self, regions, graph, choice):
        """依 choice（每個區域用第幾種角的選法，None = 先不填）解段數並建 patch。回傳 (values, 失敗的區域)。"""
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
            r.set_corners(r.alts[choice[ri]])
            active.append(ri)
            S = [[(("s", sid), 1) for sid, _ in side] for side in r.sides]
            L = [sum(graph[sid].length for sid, _ in side) for side in r.sides]
            neg = lambda terms: [(k, -c) for k, c in terms]
            a = lambda name, ri=ri: ("a", ri, name)
            if r.n == 4:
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

        values, bad = prob.solve() if active else ({}, set())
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
            v = patch.verts
            r.lines = [v[i] for e in patch.edges() for i in e]
        return values, failed

    def _build(self, r, ri, sides, values):
        surf = self.ctx.surface
        relax = self.ctx.relax
        a = lambda name: values.get(("a", ri, name))
        if r.n == 4:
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

    # ------------------------------------------------------------------ 事件

    def on_event(self, event, co):
        t, v = event.type, event.value
        self.mouse = co
        if (t in SHIFT_KEYS and v == 'RELEASE') or (t not in SHIFT_KEYS and not event.shift):
            self.yellow = False  # 放開 Shift（拖曳中放開也算）就解除黃色筆刷
        if self.smooth is not None:
            if t in MOVE:
                self._smooth_step(co)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._smooth_end()
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.ctx.undo()  # 平滑到一半取消（restore 會清掉 smooth）
            return True
        if self.capture is not None:
            if t in MOVE:
                self.capture.add(co)
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.capture = None  # 畫到一半取消：這條線不要了
                self._update_hover(co, event.shift, event.ctrl)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                if self.capture.valid():
                    self._finish_stroke()
                else:
                    self.capture = None  # 只點了一下：點在導引線上就加節點
                    self._click_add(co)
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if self.drag is not None:
            if t in MOVE:
                self._drag_move(co)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._drag_end()
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.ctx.undo()  # 拖節點到一半取消：回到拖之前（restore 會清掉 drag）
            return True
        if t in MOVE or t in {'LEFT_CTRL', 'RIGHT_CTRL'} or t in SHIFT_KEYS:
            ctrl = event.ctrl if t not in {'LEFT_CTRL', 'RIGHT_CTRL'} else v == 'PRESS'
            shift = event.shift if t not in SHIFT_KEYS else v == 'PRESS'
            if t in SHIFT_KEYS and v == 'PRESS' and not ctrl and not self.yellow and not getattr(event, "is_repeat", False):
                self.yellow = not self._over_mesh(co)
            self._update_hover(co, shift, ctrl)
            return False
        if t == 'LEFTMOUSE':
            if v == 'PRESS':
                if event.ctrl:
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
        """畫線、拖節點、平滑到一半：Esc / 右鍵先交給工具取消那一下，不離開工具。"""
        return self.capture is not None or self.drag is not None or self.smooth is not None

    def on_rmb(self, co):
        """右鍵（沒按修飾鍵、沒在拖）：游標在導引線上就刪掉那一段，回傳 True；不在線上回傳 False（離開工具）。"""
        sid = self._stroke_at(co)
        if sid is None:
            return False
        self.ctx.push_undo()
        del self.strokes[sid]
        self._cleanup()  # 沒有線的節點一起拿掉
        self.refresh()
        self._update_hover(co, False, False)
        return True

    def _stroke_at(self, co):
        """游標附近（LINE_PX 內）、看得到的那一段導引線的 sid；既有網格的邊界不算。"""
        ctx = self.ctx
        view = ctx.view
        best, bd = None, view.px(LINE_PX)
        for sid, st in self.strokes.items():
            d, i, t = core.closest_on_polyline_2d([view.to2d(p) for p in st.points], co)
            if i >= 0 and d < bd and view.visible(st.points[i].lerp(st.points[i + 1], t), ctx.surface, ctx.tol):
                best, bd = sid, d
        return best

    def _update_hover(self, co, shift, ctrl):
        self.line_hover = self.stroke_hover = None
        self.brush_hover = (self.yellow or not self._over_mesh(co)) if shift and not ctrl else None
        if ctrl:
            self.hover = self._hover_node(co)
        elif shift:
            self.hover = None
        else:
            self.hover = None
            hit = self._line_at(co)
            self.line_hover = hit[3] if hit is not None else None
            self.stroke_hover = self._stroke_at(co)

    def _line_at(self, co):
        """游標附近（LINE_PX 內）的導引線：(sid, seg, frac, 點)；太靠近節點的不算。"""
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
        """在導引線上點一下：在那裡加一個節點，線切成兩段。"""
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

    # ------------------------------------------------------------------ Shift：平滑

    def _over_mesh(self, co):
        """游標下有看得到的 retopo 面（模型背面、被高模擋住的不算）。"""
        return self.ctx.face_under(co) is not None

    def _smooth_begin(self, co, border):
        ctx = self.ctx
        rm = ctx.rm
        ctx.push_undo()
        pins = {}
        if border and self.attached:
            # 貼在邊界頂點上的節點：記下是哪個頂點，邊界平滑時節點（和接到它的線）跟著走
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
        self.regions = [r for r in self.regions
                        if not any(h[0] in moved for side in r.sides for h in side)]

    def _smooth_end(self):
        self.smooth = None
        self.refresh()

    def confirm(self):
        return self.commit()

    def leave(self):
        self.capture = self.drag = self.hover = self.smooth = self.brush_hover = self.line_hover = None
        self.stroke_hover = None
        self.yellow = False

    # ------------------------------------------------------------------ 顯示

    def status(self):
        ok = sum(1 for r in self.regions if r.valid)
        bad = len(self.regions) - ok
        text = f"guides {len(self.strokes)} | fill {ok}"
        if self.stroke_hover in self.strokes and self.capture is None and self.drag is None:
            text = "RMB: delete this segment | " + text
        if bad:
            text += f" | {bad} can't fill (red)"
        return text + f" | quad size {self.ctx.quad_size:.4g} | brush {self.ctx.brush_px:.0f}px"

    def hints(self):
        return HINTS

    def draw(self, p):
        from .draw import COLOR_GRID, COLOR_GUIDE, COLOR_BAD, COLOR_NODE, COLOR_CURRENT, COLOR_HOVER, COLOR_VERT
        grid, bad, bad_tris = [], [], []
        for r in self.regions:
            if r.valid:
                grid.extend(r.lines)
            else:
                bad.extend(_segments(r.outline))
                bad_tris.extend(_fill_tris(r.outline))
        p.lines(grid, COLOR_GRID, 1.5)
        # 填不起來的區域：半透明紅色鋪滿，紅框畫在導引線上面（不然會被橘線蓋住）
        p.tris(bad_tris, (COLOR_BAD[0], COLOR_BAD[1], COLOR_BAD[2], 0.28))
        guide = []
        for st in self.strokes.values():
            guide.extend(_segments(st.points))
        # 右鍵會刪掉的那一段：底下墊一條白色粗線（亮起來）
        hs = self.strokes.get(self.stroke_hover) if self.capture is None and self.drag is None and self.smooth is None else None
        if hs is not None:
            p.lines(_segments(hs.points), (COLOR_HOVER[0], COLOR_HOVER[1], COLOR_HOVER[2], 0.75), 6.0)
        p.lines(guide, COLOR_GUIDE, 2.5)
        p.lines(bad, COLOR_BAD, 3.0)
        if self.capture is not None and len(self.capture.pts) > 1:
            p.lines(_segments(self.capture.pts), COLOR_CURRENT, 2.5)
        # 黃點可以 Ctrl 拖曳；淺藍點貼在既有網格的邊界頂點上，位置固定
        p.points([q for n, q in self.nodes.items() if n not in self.attached], COLOR_NODE, 9.0)
        p.points([q for n, q in self.nodes.items() if n in self.attached], COLOR_VERT, 9.0)
        if self.hover is not None and self.hover in self.nodes:
            p.points([self.nodes[self.hover]], COLOR_HOVER, 15.0)
        if self.line_hover is not None and self.capture is None and self.drag is None:
            p.points([self.line_hover], COLOR_HOVER, 8.0)  # 點一下會在這裡加節點
        if self.drag is not None:
            p.points([self.nodes[self.drag["nid"]]], COLOR_HOVER, 15.0)

    def draw_2d(self, p):
        """Shift 平滑筆刷的圈（白：邊界不動；黃：連邊界）。"""
        border = self.smooth["border"] if self.smooth is not None else self.brush_hover
        if self.mouse is not None and border is not None:
            brush.draw_ring(p, self.ctx, self.mouse, border)


def _fill_tris(outline):
    """區域外框（表面上的封閉折線）切成三角形，用來鋪顏色。"""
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
