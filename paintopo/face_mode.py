"""面模式：畫導引線，任何封閉區域都自動填四邊形。

導引線構成一張畫在表面上的平面圖：
  - 端點靠近節點 / 既有網格的開放頂點 / 別條線的中段，就接上去（中段會被切開成 T 字）
  - 和別條線交叉就在交點切開；超出交點一小截的線頭自動剪掉
  - Ctrl + 拖曳黃點可以移動它，放到別的節點上就合併（不按 Ctrl 從黃點上畫是畫新線）
  - 左鍵在導引線上點一下：在那裡加一個節點（把線切成兩段）
  - 右鍵在導引線上：刪掉那一段（兩個節點之間的那條線；游標停在線上時那段會亮起來）；
    不在線上的右鍵是刀子（knife.py，Enter 切）。畫線、平滑到一半按右鍵 / Esc 只取消那一下
  - Ctrl+右鍵在節點上：刪掉那個節點；剛好接兩條線就把兩條接成一條，否則接在它上面的線一起刪
  - Ctrl+Shift+左鍵：標記刪除網格的點 / 邊 / 面（和點模式一樣，mesh_tools.py），放開才刪
  - Alt+左鍵拖曳：視角切片（和點模式一樣，slice_cut.py），在下刀的地方長一圈面
  - 既有網格的邊界會被當成「固定段數的導引線」，新區域可以直接接在舊網格旁邊
  - 兩圈封閉的邊界（例如兩次切片長出來的圈）之間畫一條導引線：預覽一段管子把它們接起來（bridge），
    兩圈段數不同時中間一排自動轉接（差偶數才行）
  - 在封閉的洞裡點一下（或畫一圈把洞圈起來）：預覽把洞填起來，貼著表面曲率；再點一下取消
  - Shift 是平滑筆刷（和點模式共用 brush.py）：網格上白色（邊界不動），網格外按下 Shift 黃色
    （邊界一起平滑，Shift 按著不放就一直是黃色）；貼在邊界頂點上的節點跟著頂點走
區域 = 平面圖的面（用每個節點上各條線的夾角排序來繞），依角數挑填法（patterns.py）。
"""

import json
import math
import traceback

from mathutils import Vector
from mathutils.geometry import tessellate_polygon
from mathutils.kdtree import KDTree

from . import brush, core, patterns, slice_cut
from .capture import StrokeCapture
from .knife import Knife
from .mesh_tools import MeshPick

# 上方提示介面的按鍵說明：(spec, 說明)；spec 見 keymap.spec_tokens（按鍵跟著偏好設定變）
HINTS = [  # 排成兩欄：左邊畫線 / 節點，右邊刀子、切片、平滑、密度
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
                 "raw", "alts", "trans")

    def __init__(self, raw, alts, center, outline):
        self.raw = raw        # 繞一圈的半邊（從節點出發的線）
        # 填法的選法 [(角（raw 的索引）, 轉接)]：第一個是照轉角算的，後面是解不出來時的備案。
        # 轉接：None = 對邊段數要相同；0 / 1 = 第 0、2 邊（或第 1、3 邊）可以差偶數段，中間插 3 → 1 轉接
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
    """不走一般區域解法的區域（兩圈之間的 bridge、填洞）：patch 已經算好。"""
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
    ALT_LMB = True  # Alt+左鍵 = 視角切片（operator 不放行給 Blender）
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
        self.preview_error = False  # 上次 refresh 出錯（例外印在系統主控台）
        self._stats = None       # 填下去會多幾個點 / 邊 / 面（preview_stats 算，regions 變了就清掉）
        self._open_cache = None  # (網格版本, 開放頂點, KDTree)：preview_stats 用
        self.holes = []          # 要填的洞：那圈邊界上一個頂點的位置（世界座標）
        self._loops = []         # 網格的邊界圈（_link_mesh 算）
        self._per_loop = {}      # 邊界圈 → {圈上的索引: 貼在那裡的節點}
        self._node_loop = {}     # 貼在邊界上的節點 → (圈, 索引)
        self._patch_cache = {}
        self._rs_cache = {}
        self._int_cache = {}     # 段數求解：同一組問題上次的解
        self.slice = None        # Alt+左鍵切片拖曳中（slice_cut 的手勢 dict）
        self.delete = None       # Ctrl+Shift+左鍵標記刪除中（mesh_tools 的 dict）
        self.del_hover = None    # Ctrl+Shift 停著：會標到的點 / 邊 / 面
        self.knife = Knife(ctx)

    # ------------------------------------------------------------------ 狀態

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
        lasso = self._lasso_holes(cap.pts2d)
        if lasso:
            # 畫一圈把封閉的洞圈起來：那些洞要填（不留這條線）
            ctx.push_undo()
            for li in lasso:
                if self._hole_index(li) is None:
                    self.holes.append(ctx.rm.co(self._loops[li][0]).copy())
            self.refresh()
            return True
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

    # ------------------------------------------------------------------ 既有網格邊界

    def _link_mesh(self):
        """把落在網格邊界頂點上的節點標成 attached，並沿邊界生成固定段數的導引線。"""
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
        alts = [(corners, None)]
        # 備案：解不出來（例如三角形的一邊是 1 段的網格邊，兩根輻條加起來不可能是 1）時改成四邊形。
        # 四邊形只要對邊段數相同，一定有解。角不夠就補轉得最多的節點（有別條線接進來的節點優先），
        # 角太多就留轉得最多的四個。
        quad = corners if len(corners) == 4 else None
        if len(corners) != 4 and len(cyc) >= 4:
            if len(corners) < 4:
                rest = sorted((k for k in range(len(cyc)) if k not in corners),
                              key=lambda k: turns[k] + (30.0 if deg.get(seq[k], 0) >= 3 else 0.0), reverse=True)
                quad = sorted(corners + rest[:4 - len(corners)])
            else:
                quad = sorted(sorted(corners, key=lambda k: turns[k], reverse=True)[:4])
            alts.append((quad, None))
        # 最後的備案：四邊形的對邊段數被固定住對不上（例如上下兩邊都是既有網格的邊，6 段對 4 段）時，
        # 讓其中一組對邊差偶數段，中間插一排 3 → 1 轉接。只在一般填法解不出來時才用。
        if quad is not None:
            alts += [(quad, 0), (quad, 1)]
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
        """重算所有區域的預覽。出錯時不丟出去：例外丟出去會讓整個工具停掉，
        導引線又已經存回物件，下次一進來還是同樣的錯，就再也進不去了。"""
        self._stats = None
        try:
            self._refresh()
            self.preview_error = False
        except Exception:
            traceback.print_exc()
            self.regions = []
            self.preview_error = True

    def preview_stats(self):
        """按下確定填面之後，網格會多幾個 (頂點, 邊, 面, 三角面)；沒有可以填的區域回傳 None。

        和 commit 一樣：相鄰區域共用的邊界、貼著既有網格開放邊界的點，距離在焊接距離內的算同一個點。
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
            # 既有網格的開放頂點：網格沒變就不用重掃（大網格每次掃一遍很慢）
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
                if b < n0:  # 既有的點當代表，後面才查得到它是不是既有的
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
        ctx = self.ctx
        self._link_mesh()
        regions, graph = self._find_regions()
        if len(self._rs_cache) > 4000:
            self._rs_cache.clear()

        # 一起解所有區域的段數。有區域解不出來（或解出來的段數填不了）就換它的備案角再解一次，
        # 備案也不行就把它拿掉重解：其他區域的段數不會被它拖累。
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
            r.set_corners(*r.alts[choice[ri]])
            active.append(ri)
            S = [[(("s", sid), 1) for sid, _ in side] for side in r.sides]
            L = [sum(graph[sid].length for sid, _ in side) for side in r.sides]
            neg = lambda terms: [(k, -c) for k, c in terms]
            a = lambda name, ri=ri: ("a", ri, name)
            if r.n == 4 and r.trans is not None:
                # 第 p、p+2 邊差 2t 段（t 組 3 → 1 轉接，正負都可以）；另一組對邊照樣相同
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
                r.trans = None  # 允許轉接，但解出來對邊剛好一樣：其實沒用到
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

    # ------------------------------------------------------------------ 兩圈之間的 bridge、填洞

    def _bridge_regions(self):
        """一條導引線、兩端各貼在一圈封閉的邊界上（那兩圈都只有這一個節點）：兩圈之間長一段管子。"""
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
                continue  # 線畫在既有的網格上（例如同一圈面的兩條邊界之間）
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
        """這圈邊界圍著的是空的（洞），不是一塊網格的外框。

        邊界圈沿著面的繞行方向走（面在左手邊）：繞著洞是順時針、繞著一塊網格的外框是逆時針。
        圈要大致朝同一邊（繞著柱子一圈的不算）。
        """
        ctx = self.ctx
        pts = self._loop_pts(li)
        nrm = sum((ctx.surface.normal(p) for p in pts), Vector())
        if nrm.length < 0.3 * len(pts):
            return False  # 繞著模型一圈（例如柱子上的一圈面）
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
                continue  # 那圈邊界已經不在了（填掉了、刪掉了）
            keep.append(hp)
            used.add(li)
            if li in self._per_loop:
                continue  # 有導引線接在那圈上：交給一般的區域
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
        """游標點在哪一圈封閉邊界圍著的洞裡（點的地方要在表面上、沒有網格）：圈的索引或 None。"""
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
        """畫的線頭尾接起來、整個圈住某幾圈封閉邊界（而且是洞）：回傳那些圈。"""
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

    # ------------------------------------------------------------------ 事件

    def on_event(self, event, co):
        t, v = event.type, event.value
        self.mouse = co
        if (t in SHIFT_KEYS and v == 'RELEASE') or (t not in SHIFT_KEYS and not event.shift):
            self.yellow = False  # 放開 Shift（拖曳中放開也算）就解除黃色筆刷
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
                self.delete = None  # 取消標記，什麼都不刪
                self._update_hover(co, event.shift, event.ctrl)
            return True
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
                    self.capture = None  # 只點了一下：點在導引線上就加節點，點在洞裡就填 / 取消填那個洞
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
                self.ctx.undo()  # 拖節點到一半取消：回到拖之前（restore 會清掉 drag）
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
                self.knife.on_release(co)  # 右鍵拖曳 = 刀子拉一段直線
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
        """畫線、拖節點、平滑、切片、標記刪除到一半：所有事件先交給工具（Esc / 右鍵只取消那一下）。"""
        return (self.capture is not None or self.drag is not None or self.smooth is not None
                or self.slice is not None or self.delete is not None)

    def on_rmb(self, co):
        """右鍵（沒按修飾鍵、沒在拖）：游標在導引線上就刪掉那一段；不在線上 = 刀子加一個點。不會離開工具。"""
        sid = self._stroke_at(co)
        if sid is None:
            self.knife.on_press(co)
            return True
        self.ctx.push_undo()
        del self.strokes[sid]
        self._cleanup()  # 沒有線的節點一起拿掉
        self.refresh()
        self._update_hover(co, False, False)
        return True

    def on_esc(self):
        """Esc（沒在拖）：取消刀子。"""
        if self.knife.active:
            self.knife.clear()
            return True
        return False

    def _node_at(self, co):
        """游標附近、看得到的節點（貼在網格邊界上的也算）。"""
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
        """刪掉節點：剛好接兩條線就把兩條接成一條（點導引線加節點的反動作），否則接在它上面的線一起刪。"""
        touching = [sid for sid, st in self.strokes.items() if nid in (st.n0, st.n1)]
        self.ctx.push_undo()
        if len(touching) == 2 and all(self.strokes[x].n0 != self.strokes[x].n1 for x in touching):
            s1, s2 = (self.strokes[x] for x in touching)
            p1, a = (s1.points, s1.n0) if s1.n1 == nid else (s1.points[::-1], s1.n1)   # 走到 nid
            p2, b = (s2.points, s2.n1) if s2.n0 == nid else (s2.points[::-1], s2.n0)   # 從 nid 出發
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
        """Alt+左鍵切片拖曳中（和點模式一樣）：移動更新預覽、滾輪調密度、放開建立、Esc / 右鍵取消。"""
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
            self.slice = None  # 取消，什麼都不切
            self._update_hover(co, event.shift, event.ctrl)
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
        self.line_hover = self.stroke_hover = self.del_hover = None
        self.brush_hover = (self.yellow or not self._over_mesh(co)) if shift and not ctrl else None
        if shift and ctrl:
            self.hover = None
            self.del_hover = self._delete_target(co)
        elif ctrl:
            self.hover = self._node_at(co)  # 黃點可以拖；貼在邊界上的不能拖，但 Ctrl+右鍵可以刪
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
        self._stats = None
        self.regions = [r for r in self.regions
                        if not any(h[0] in moved for side in r.sides for h in side)]

    def _smooth_end(self):
        self.smooth = None
        self.refresh()

    def confirm(self):
        """Enter：刀子有刀線就照它切，否則建立預覽的面。"""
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

    # ------------------------------------------------------------------ 顯示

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
        """面模式沒有自己的按鈕。"""
        return False

    def draw(self, p):
        from .draw import COLOR_GRID, COLOR_GUIDE, COLOR_BAD, COLOR_NODE, COLOR_CURRENT, COLOR_HOVER, COLOR_VERT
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
        if self.delete is not None:
            self._draw_del(p, self.delete["what"], self.delete["marked"], True)
        elif self.del_hover is not None:
            self._draw_del(p, self.del_hover["what"], [self.del_hover["elem"]], False)
        if self.slice is not None:
            slice_cut.gesture_draw(p, self.slice)
        self.knife.draw(p)

    def draw_2d(self, p):
        """Shift 平滑筆刷的圈（白：邊界不動；黃：連邊界）、切片的線、刀線。"""
        border = self.smooth["border"] if self.smooth is not None else self.brush_hover
        if self.mouse is not None and border is not None:
            brush.draw_ring(p, self.ctx, self.mouse, border)
        if self.slice is not None:
            slice_cut.gesture_draw_2d(p, self.ctx, self.slice)
        self.knife.draw_2d(p)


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
