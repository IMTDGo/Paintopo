"""點模式：類似 Maya Quad Draw，直接在 retopo 網格上點點、補面。

  左鍵點表面               新增一個點；按住拖曳可以調位置，靠近別的點會吸過去（黃圈），放開就合併
  左鍵拖邊 / 面             整條邊 / 整個面一起移動（和拖點一樣貼著表面；有個點靠近別的點就吸過去，放開合併）；
                            拖的是已選的邊（選了 2 條以上）就全部一起移動。不按 Shift 只會移動，不會選取
  Shift 停在 4 個點之間     綠色預覽一個 quad，Shift+左鍵建立；按住拖曳一路補（只用既有的點）
  Shift 停在邊界的邊上      那條邊亮起來（Shift 要在網格上按下）；按住往外拉，從那條邊長出一條面（只沿這一條一路往前長），
                            拉到別條邊界的邊上就接過去；放開後跳出「Free / Precise」：Precise（預設）
                            變成一段曲線，起點 / 終點 / 把手都能拉（strip_edit）；Free 保留放開前拉出來的樣子。
                            點按鈕切換。只點一下不會長面
  Shift 停在邊界旁          旁邊有既有的點時，預覽接到那些點的面
  Shift 在網格上、沒預覽    白色平滑筆刷（邊界不動）
  Shift 在網格外按下、沒預覽  黃色平滑筆刷（邊界一起平滑，尖角不動）；按下 Shift 就鎖定，按著不放就一直是
                            黃色筆刷，移到邊上、點旁邊也不會跳出補面 / 長面（就算按在邊外一點也是黃色）
  Shift+點邊界的邊           選取 / 取消選取（橘色，可以一條一條加選）。像 Maya：
                            Shift+雙擊沒選的邊 = 選起上一條點的邊到這條之間的整段；
                            Shift+雙擊已選的邊 = 取消上一條點的邊到這條之間的整段；
                            Shift+雙擊同一條邊（或之前沒點過）= 順著佈線選一整圈。
                            怎麼「順著走」有兩種（下方面板的按鈕切換；換了會用新的走法重做上一次雙擊）：
                              Follow Flow  照四邊形佈線（像 Maya 的 edge loop），在轉角、極點停下
                              Whole Border 不管佈線，和這條邊相連的邊界邊全部走過（佈線亂的時候用）
                            最後選的那條邊旁邊跳出已選幾條、兩種走法的按鈕（和 Free / Precise 一樣的小按鈕）。Esc 清掉選取
  Shift+拖已選的邊（2 條以上） 一起往外擠出一排排面（Free 預覽，跟著拖的路徑）；游標靠近別的邊界、而且那裡有
                            夠多條邊時變成 Precise 預覽（接起來的結果），放開左鍵才建
  選取是一整圈封閉的邊界     預覽把洞填起來（貼著表面曲率），Enter 建面
  Ctrl 停在邊上             黃色預覽一圈 loop，Ctrl+左鍵插入
  Ctrl+Shift                紅色標記點 / 邊 / 面（按住拖曳連續標記同一種），放開左鍵才刪；
                            刪掉後留下的孤立邊和點一起清掉；刪內部的邊 = 合併兩側的面
  Alt+左鍵拖曳              視角切片（slice_cut）：畫一條線，沿著攝影機看的方向切過高模，在下刀的地方長一圈面
                            （一排 quad，繞到模型背面接回來）；線經過好幾個獨立的部分就各自一圈。不動既有的網格。
                            點的間距 = 密度，拖曳中滾輪調；放開左鍵才建，Esc / 右鍵取消
  右鍵                      刀子（knife.py）：點出一條刀線（拖曳 = 直線），Enter 沿著它把網格切開
"""

import itertools
import math
from collections import deque

import bmesh
from mathutils import Quaternion, Vector
from mathutils.geometry import intersect_line_line_2d

from . import brush, core, patterns, slice_cut
from .knife import Knife
from .mesh_tools import PICK_PX, MeshPick
from .mesh_tools import point_seg_2d as _point_seg_2d
from .strip_edit import StripEdit

FILL_PX = 260.0
MAX_BEND = math.radians(45.0)   # 拖曳長面時每一格最多轉多少
MOVE = {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}
MODKEYS = {'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL'}

# 上方提示介面的按鍵說明：(spec, 說明)；spec 見 keymap.spec_tokens（按鍵跟著偏好設定變）
HINTS = [  # 排成兩欄：左邊左鍵、Ctrl、切片、刀子，右邊 Shift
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
CLICK_PX = 8.0         # Shift 按在邊上、放開時移動不到這個距離 = 點一下（選取）
JOIN_PX = PICK_PX * 1.6  # 擠出時游標離別的邊界這麼近：找接上去的目標
EDGE_ON_PX = 2.0       # 按下 Shift 時離邊界的邊這麼近算「按在邊上」（不鎖黃色）
SNAP_VERT_PX = PICK_PX * 1.3  # 拖點時游標離別的點這麼近就吸過去（離開 1.5 倍才放開）
MOVE_EDGE_PX = PICK_PX * 0.55  # 不按修飾鍵時，游標離邊這麼近 = 拖的是邊（再遠一點、在面上 = 拖面；面外 = 加點）

# Shift+雙擊「順著走」的兩種走法：(代號, 按鈕上的字, 說明)
SEL_MODES = (
    ("flow", "Follow Flow", "follows the quads, stops at corners (Maya)"),
    ("border", "Whole Border", "walks every connected border edge"),
)
_sel_mode = ["flow"]  # 上次用的走法（下次開工具沿用）


def _cross2(a, b):
    return a.x * b.y - a.y * b.x


def _inside_convex(poly, p):
    return all(_cross2(poly[(i + 1) % len(poly)] - poly[i], p - poly[i]) > 0 for i in range(len(poly)))


def edge_ring(e, va, vb):
    """沿四邊面走出邊環：[(edge, va, vb)]（va→vb 方向一致），以及是否封閉。"""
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
            edge, a, b = ne, na, nb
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
    """從 e0 沿著「每個點剛好接兩條」的邊往兩頭走：(點, 邊, 是否封閉)，edges[i] 連 verts[i]–verts[i+1]。"""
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
    """邊界邊所在的那條邊界（只走有一個面的邊；e0 沒有面時才連沒有面的邊一起走）。"""
    if len(e0.link_faces) == 1:
        return walk_chain(e0, lambda v: [e for e in v.link_edges if len(e.link_faces) == 1])
    return walk_chain(e0, _open_edges_at)


def _same_kind(e0):
    """和 e0 同一類的邊：邊界邊（一個面）；e0 沒有面時是所有開放的邊（≤ 1 個面）。"""
    if len(e0.link_faces) == 1:
        return lambda e: len(e.link_faces) == 1
    return lambda e: len(e.link_faces) <= 1


def flow_chain(e0):
    """照佈線走（像 Maya 的 edge loop）：只穿過「規則」的邊界點——兩條邊界邊加一條往內的邊；
    在轉角（點上只有兩條邊）、內凹角或極點（四條以上）停下。沒有面的線：只穿過剛好接兩條線的點。
    回傳和 walk_chain 一樣的 (點, 邊, 是否封閉)。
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
    """a、b 在同一條佈線上：兩條之間的邊（含兩頭，封閉的圈走短的那邊）；不在同一條上回傳 None。"""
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
    """整條邊界：和 e0 相連的所有同類邊（遇到分岔也繼續走），依離 e0 的遠近排。"""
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
    """沿著邊界邊從 a 走到 b、經過最少條邊的路（含兩頭）；不相連回傳 None。"""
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
    """切線 T、法線 N 的正交框架（3×3，欄 = T, N×T, N）。"""
    from mathutils import Matrix
    B = N.cross(T)
    if B.length < 1e-12:
        B = N.orthogonal()
    B.normalize()
    T = B.cross(N).normalized()
    return Matrix((T, B, N)).transposed()


def patch_draw_lists(pm):
    """PatchMesh → (線段, 三角形) 給預覽用。"""
    v = pm.verts
    lines = [v[i] for e in pm.edges() for i in e]
    tris = []
    for f in pm.faces:
        a, b, c, d = (v[i] for i in f)
        tris += [a, b, c, a, c, d]
    return lines, tris


class PointTool(MeshPick):
    ALT_LMB = True  # Alt+左鍵 = 視角切片（operator 不放行給 Blender）
    name = "POINT"

    def __init__(self, ctx):
        self.ctx = ctx
        self.hover = None
        self.drag = None
        self.mouse = None
        self.edit = None        # 剛長出來、還能用曲線編輯的一條面
        self.edit_hover = None
        self.yellow = False     # 在網格外按下 Shift（沒有預覽）：Shift 按著不放就一直是黃色平滑筆刷
        self.choice = None      # 拉完一條面後的 Free / Precise 切換：{"mode", "raw", "precise", "anchor"}
        self.sel = []           # Shift+點選的邊界邊（BMEdge，依選的順序）
        self._last_click = None # (edge, 這一下是不是加選)：雙擊時先還原第一下
        self._fill_cache = None # 選取是一整圈時的填洞預覽：(key, PatchMesh 或 None)
        self.sel_mode = _sel_mode[0]  # Shift+雙擊順著走的走法："flow" / "border"
        self._anchor = None     # 最後點的那條邊：Shift+雙擊從這條算到雙擊的那條
        self._prev_anchor = None  # 點那一下之前的 anchor（雙擊的第一下要還原）
        self._plain_click = None  # 不按修飾鍵按下左鍵的位置：放開時沒拖 = 點一下，清掉選取
        self._last_op = None    # 最後一次 Shift+雙擊：換走法時用新的走法重做
        self.knife = Knife(ctx)

    # 筆刷大小、切片密度和面模式共用，存在 ctx
    @property
    def brush_px(self):
        return self.ctx.brush_px

    @brush_px.setter
    def brush_px(self, value):
        self.ctx.brush_px = value

    @property
    def slice_scale(self):
        """切片那圈面的 quad 大小 = 密度 × 這個（拖曳中滾輪調，下次沿用）。"""
        return self.ctx.slice_scale

    @slice_scale.setter
    def slice_scale(self, value):
        self.ctx.slice_scale = value

    @property
    def busy(self):
        """拖曳到一半：所有事件先交給工具。"""
        return self.drag is not None

    # ------------------------------------------------------------------ 狀態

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

    # ------------------------------------------------------------------ Shift：補面預覽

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
                continue  # 太小或太細長（例如同一條邊界上的幾個點連成一條縫）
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
                    bad = True  # 新邊會蓋到既有的面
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
        """游標在開放的邊旁邊：從那條邊長一個面。

        - 兩個新角都對到既有的點：補洞 / 連接（kind "extend"，snapped）
        - 只有一個對到：補角（kind "extend"）
        - 都沒對到：憑空長面，是一條面的第一格（kind "strip"）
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
            # 離邊太遠就不預覽：留給「網格外的平滑筆刷」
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
            return None  # 游標在已經有面的那一側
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
                    # 對到的點要在長面的方向上；面在螢幕上很小時，同一條邊界上的鄰點也在拾取半徑內，
                    # 對上去會摺出一個歪掉的面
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

        return None  # 憑空長面改成從亮起來的邊拉出去（_edge_grab）

    def _edge_fwd(self, e, toward=None):
        """邊界邊往外長的方向：垂直於邊、背對既有的面（沒有面就朝 toward）。"""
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
        """Shift 停在邊界的邊上（螢幕上 PICK_PX × 0.8 內）：那條邊亮起來，按住往外拉就從它長出一條面。"""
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
        """從邊 A（a 側）–B（b 側）往前長一排，寬度和邊一樣、深度 = 寬度（正方形）。

        H：游標打到表面的點，離邊中點不到 need × 寬度就不長；方向往游標轉，最多轉 bend。
        回傳新的 (a 側, b 側) 位置，或 None。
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
            return None  # 游標在後面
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

    # ------------------------------------------------------------------ Ctrl / Ctrl+Shift 預覽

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
        """游標下有看得到的 retopo 面（模型背面、被高模擋住的不算）。"""
        return self.ctx.face_under(co) is not None

    def _fill_preview(self, co):
        """Shift 的補面預覽；游標在既有的面上方時不補面（那裡是平滑筆刷）。"""
        if self._over_mesh(co):
            return None
        return self._quad_from_points(co) or self._quad_from_edge(co)

    def _bridge_preview(self, co):
        """拖曳一路補面時用：只接受四個角都是既有點的面（不會憑空長出新的點）。"""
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
            # 黃色鎖定在按下 Shift 那一刻決定（網格外 = 鎖定）；在網格上按下的才會亮邊 / 補面 / 白色平滑
            prev = self._edge_grab(co) or self._fill_preview(co)
            self.hover = prev or {"kind": "brush", "border": not self._over_mesh(co)}
        else:
            self.hover = self._move_target(co)

    def _move_target(self, co):
        """不按修飾鍵時游標下可以拖的東西：點 > 邊 > 面（都沒有 = 左鍵加點）。"""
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

    # ------------------------------------------------------------------ 動作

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
        """拖點時要吸過去的點：游標 SNAP_VERT_PX 內最近的別的點；已經吸住的點要離開 1.5 倍遠才放開。"""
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
        """拖曳長面：只從這條面的最後一排往前長，不會換到別的邊。"""
        ctx = self.ctx
        rm = self.rm
        rows = self.drag["rows"]
        self.hover = None
        hit = ctx.view.hit(ctx.surface, co)
        if hit is None:
            return
        H = hit[0]
        made = False

        # 游標到了別條邊界的邊上：不再往前長，預覽接過去的那一格；放開就接上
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
            # 還沒長出第一排：垂直於邊往外（邊沒有面時朝游標那一側），第一格往游標轉的角度也限制住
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
            self.hover = {"kind": "edge", "pts": [A, B]}  # 還沒拉出去：邊繼續亮著

    def _connect_target(self, co, rows):
        """拉長面時游標停在別條邊界的邊上（螢幕上 PICK_PX × 0.8 內）：回傳那條邊。碰到這條面自己的點的不算。"""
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
        """接上的邊哪一端對 a 側：和最後一排同方向。"""
        rm = self.rm
        c, d = edge.verts
        if (rm.co(c) - rm.co(d)).dot(rm.co(va) - rm.co(vb)) >= 0:
            return c, d
        return d, c

    def _connect(self):
        """放開時接上別條邊：補最後一格，回傳那條邊旁既有面的中心（曲線的終點）；接不上回傳 None。"""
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

    # ------------------------------------------------------------------ Shift 選邊界的邊（複選）

    def _sel_edges(self):
        """還有效、還在邊界上的已選邊（網格改過之後會自動少掉）。"""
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
        """Shift+雙擊 e（像 Maya）。anchor = 上一條 Shift 點 / 雙擊選起來、現在還選著的邊：
          e 沒選，有 anchor   → 選起 anchor 到 e 之間的整段
          e 沒選，沒有 anchor → 選起 e 那一整條
          e 已經選了，有 anchor   → anchor 到 e 之間已選的全部取消
          e 已經選了，沒有 anchor → e 那一整條全部取消
        anchor 是 e 自己、已經取消選取，或和 e 不在同一條佈線 / 邊界上，都算沒有 anchor。走法看 sel_mode。
        """
        lc, self._last_click = self._last_click, None
        if lc is not None and lc[0] == e:
            # 雙擊的第一下已經切換過這條邊：先還原，anchor 也回到點那一下之前
            if lc[1]:
                if e in self.sel:
                    self.sel.remove(e)
            elif e not in self.sel:
                self.sel.append(e)
            self._anchor = self._prev_anchor
        a = self._anchor
        if a is not None and (a == e or not a.is_valid or len(a.link_faces) > 1 or a not in self.sel):
            a = None  # 上一條點的邊已經取消選取（或 Esc 清掉了）：不從它開始選一段
        op = {"target": e, "anchor": a, "before": list(self._sel_edges())}
        self._run_sel_op(op)
        self._last_op = op
        # 選起來的話下一次從 e 接下去；取消的話沒有 anchor（e 已經不在選取裡）
        self._prev_anchor, self._anchor = self._anchor, (e if op["add"] else None)

    # ------------------------------------------------------------------ 左鍵拖邊 / 面（和拖點一樣）

    def _group_begin(self, co, tgt):
        """按在邊 / 面上：記下要一起移動的點。按在已選的邊上（選了 2 條以上）= 全部已選的邊一起。"""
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
        # 吸附的目標：不在移動的點（拖曳中它們在螢幕上的位置不變，先建好 KD 樹）
        from mathutils.kdtree import KDTree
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
        """移動中的點有沒有靠近別的點：回傳 {移動的點: 目標點} 和要整組補上的位移（讓最近的那對剛好重疊）。"""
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
            lim = R * (1.5 if prev.get(v) is w else 1.0)  # 已經吸住的要離開 1.5 倍遠才放開
            if d < lim and (best is None or d < best[0]):
                best = (d, v, w, p)
        if best is None:
            return {}, None
        _d, v, w, p = best
        shift = rm.co(w) - p
        snaps = {v: w}
        # 整組補上位移之後，其他剛好也疊到別的點上的一起合併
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
            # 只點了一下：位置還原、拿掉復原點（不選取；選取要按 Shift）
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
        """照 op（雙擊的那條、anchor、雙擊前的選取）和目前的走法算出新的選取。"""
        e, a = op["target"], op["anchor"]
        sel = [x for x in op["before"] if x.is_valid]
        add = e not in sel  # 雙擊沒選的 = 選；雙擊已選的 = 取消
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
        """換走法；選取從上次雙擊之後都沒動過的話，用新的走法重做那次雙擊（像 Adjust Last Operation）。"""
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
        """已選的邊分成一段段連續的鏈：[(點, 邊, 是否封閉)]。"""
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
        """已選的邊剛好是一整圈封閉的邊界：回傳那圈的點，否則 None。"""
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
        """選取是一整圈時的填洞預覽（PatchMesh，填不了是 None）；回傳 (點, patch)。"""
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
        """上一次的填洞預覽：選的那圈是一塊網格的外框（面在圈裡面），不是洞。"""
        c = self._fill_cache
        return c is not None and c[2]

    def _fill_covers_faces(self, loop, pm):
        """填洞的格子落在原本的面那一側：大部分的邊上，緊鄰的預覽面和原本的面在邊的同一側。"""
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
        """Esc（沒在拖）：先取消刀子，再清掉選取。Esc 不會離開工具（Tab 才會）。"""
        if self.knife.active:
            self.knife.clear()
            return True
        return self._clear_sel()

    def _clear_sel(self):
        """清掉選取的邊（Esc、不按 Shift 點一下）；本來就沒選回傳 False。"""
        had = bool(self._sel_edges())
        self.sel = []
        self._fill_cache = None
        self._last_click = None
        self._anchor = self._prev_anchor = self._last_op = None
        return had

    def on_rmb(self, co):
        """右鍵（沒在拖、沒按修飾鍵）：刀子加一個點。右鍵不會離開工具。"""
        if self.edit is not None:
            self.edit = self.edit_hover = None  # 正在編輯的那條面先定案
            self._drop_choice()
        self.knife.on_press(co)
        self.hover = None
        return True

    # ------------------------------------------------------------------ 選取的按鈕：已選幾條、兩種走法

    def _sel_anchor_edge(self, sel):
        """按鈕跟著的那條邊：最後選的（雙擊的那條）；看不到就往前找看得到的。"""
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
        """已選幾條 + 兩個走法按鈕的位置（region 座標），和拉完一條面的 Free / Precise 一樣放在
        最後選的那條邊的右下方。沒有選取（或那條邊看不到）回傳 None。"""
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
        """點在選取的按鈕上：回傳按到的走法（"flow" / "border"）、數字那格是 "panel"，不在上面是 None。"""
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
        """游標在工具自己的按鈕上（Free / Precise、選取的走法）：operator 直接用左鍵按，不管按鍵怎麼設。"""
        return self._choice_at(co) is not None or self._sel_panel_at(co) is not None

    # ------------------------------------------------------------------ 擠出已選的邊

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
        """拖曳路徑（表面上的點）：存下來的點 + 游標現在的位置。"""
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
        """Free：沿拖曳路徑把每段鏈整排搬過去（剛體，跟著路徑轉，每排最多轉 MAX_BEND）。"""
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
        """游標靠近別的邊界：找要接上去的那幾條邊。

        回傳 None（附近沒有邊界）、{"short": (需要, 有)}（那條邊界不夠長）、
        或 {"verts": [...], "closed": bool}（點的順序已經對好，和來源鏈同方向）。
        ref：來源鏈拖到游標這裡的樣子（Free 的最後一排），用來挑最貼近的那幾條邊。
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
            # 整圈接整圈：段數差偶數才能全 quad（中間用 3 → 1 轉接）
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
            # 邊界在這個點轉超過 60°（例如一塊網格的角）：接上去的那幾條邊不能跨過它
            if not tclosed and (i == 0 or i == nv - 1):
                return False
            a, b, c = co3[(i - 1) % nv], co3[i], co3[(i + 1) % nv]
            u, w = b - a, c - b
            return u.length > 1e-12 and w.length > 1e-12 and u.angle(w) > math.radians(60.0)

        j = tedges.index(best)
        # 游標那條邊所在、沒有轉角的那一段有幾條邊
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
        """Precise：來源鏈和目標那幾條邊之間的面（Coons 格子，沿法線投到表面）。"""
        dr = self.drag
        rm, surf = self.rm, self.ctx.surface
        ch = dr["chains"][0]
        src = ch["pts"]
        dst = [rm.co(v) for v in tgt["verts"]]
        if dr["rails"] is None or dr["rails"][0] != tuple(v.index for v in tgt["verts"]):
            # 接上去的那一刻記下拖曳路徑的彎度，之後移動游標不再改形狀（預覽穩定）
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
            self._toggle_sel(dr["edge"])  # 沒拉出去：點一下已選的邊 = 取消選取
        return 0

    def _band_faces(self):
        dr = self.drag
        if dr["target"] is not None and dr["patch"] is not None:
            return len(dr["patch"].faces)
        return sum((len(rows) - 1) * ch["k"] for ch, rows in zip(dr["chains"], dr["rows"]))

    # ------------------------------------------------------------------ 事件

    def on_event(self, event, co):
        if event.type == 'LEFTMOUSE':
            plain, self._plain_click = self._plain_click, None
            r = self._on_event(event, co)
            if (event.value == 'RELEASE' and plain is not None and co is not None
                    and (co - plain).length < self.ctx.view.px(CLICK_PX)):
                self._clear_sel()  # 不按 Shift 點一下（沒拖）任何地方 = 取消全部選取
            return r
        return self._on_event(event, co)

    def _on_event(self, event, co):
        t, v = event.type, event.value
        ctx = self.ctx
        rm = self.rm
        self.mouse = co
        shift_keys = {'LEFT_SHIFT', 'RIGHT_SHIFT'}
        if (t in shift_keys and v == 'RELEASE') or (t not in shift_keys and not event.shift):
            self.yellow = False  # 放開 Shift（拖曳中放開也算）就解除黃色筆刷

        if self.drag is not None:
            return self._on_drag(event, co)

        if t in MOVE or t in MODKEYS:
            shift, ctrl = event.shift, event.ctrl
            if t in {'LEFT_SHIFT', 'RIGHT_SHIFT'}:
                shift = v == 'PRESS'
                if v == 'PRESS' and not ctrl and not self.yellow and not getattr(event, "is_repeat", False):
                    # 在網格外按下 Shift（點和點之間的補面除外）：鎖成黃色平滑筆刷，直到放開 Shift；
                    # 按在邊界的邊外面也一樣（要拉面就在網格上或邊上按 Shift）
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
            self.knife.on_release(co)  # 右鍵拖曳 = 刀子拉一段直線
            return True

        if t == 'LEFTMOUSE' and v == 'PRESS' and event.alt:
            if self.edit is not None:
                self.edit = None  # 正在編輯的那條面先定案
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
                self._drop_choice()  # Free：做別的事就定案

        if t == 'LEFTMOUSE' and v == 'PRESS':
            which = self._sel_panel_at(co)
            if which is not None:
                # 下方的選取面板：按鈕換走法；面板其他地方點了也不會畫到模型上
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
                # 點在別的地方：這條面定案，曲線消失；沒按修飾鍵的這一下只用來定案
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
                # 邊亮著 = 從那條邊拉出一條面；有補面預覽就建面；
                # 在既有網格上沒預覽 = 平滑（邊界不動）；網格外沒預覽 = 連邊界一起平滑
                grab = self._edge_grab(co)
                if grab is not None:
                    e = grab["edge"]
                    if getattr(event, "double", False):
                        # Shift+雙擊：選 / 取消一段，或順著佈線選一整圈（_double_click）
                        self._double_click(e)
                        self.drag = {"kind": "noop"}
                        self.hover = None
                        return True
                    sel = self._sel_edges()
                    if e in sel and len(sel) >= 2:
                        self._band_begin(co, e, sel)  # 按在已選的邊上：一起擠出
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
                self._plain_click = co.copy()  # 放開時沒拖 = 點一下：清掉選取（on_event）
                tgt = self._move_target(co)
                kind = tgt["kind"] if tgt is not None else None
                if kind in ("medge", "mface"):  # 不按 Shift：只移動，不選取
                    self._group_begin(co, tgt)
                    return True
                vert = tgt["vert"] if kind == "vert" else None
                ctx.push_undo()
                if vert is None:
                    hit = ctx.view.hit(ctx.surface, co)
                    if hit is None:
                        ctx.drop_undo()  # 點在模型外：什麼都沒改（只取消選取，見 on_event）
                        return True
                    vert = rm.new_vert(hit[0])
                    rm.changed()
                self.drag = {"kind": "move", "vert": vert}
            return True
        if t == 'LEFTMOUSE':
            return True
        return False

    # ------------------------------------------------------------------ Alt+左鍵：視角切片

    def _slice_begin(self, co):
        self.drag = slice_cut.gesture_begin(co)
        self.hover = None
        return True

    def _slice_update(self, co=None):
        slice_cut.gesture_update(self.ctx, self.drag, self.slice_scale, co)

    # ------------------------------------------------------------------ 拉完一條面：Free / Precise

    def _drop_choice(self):
        ch, self.choice = self.choice, None
        if ch is None:
            return
        ch["raw"].free()
        if ch["precise"] is not None:
            ch["precise"][0].free()

    def _set_choice(self, mode):
        """Free：回到放開左鍵前拉出來的樣子（沒有曲線）；Precise：回到曲線編輯。"""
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
        if kind == "noop":  # 雙擊選取之後的放開
            if (t == 'LEFTMOUSE' and v == 'RELEASE') or (v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}):
                self.drag = None
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if kind == "band":
            if t in MOVE:
                self._band_update(co)
            elif t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'} and v == 'PRESS':
                # 滾輪：每排的深度（往上 = 密）
                self.drag["step"] *= 0.85 if t == 'WHEELUPMOUSE' else 1 / 0.85
                self.drag["pkey"] = None
                self._band_update(co)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._band_release(co)
                self._update_hover(co, event.shift, event.ctrl)
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                self.drag = None  # 取消：什麼都不建（拖曳中沒有改網格）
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
                self.drag = None  # 取消，什麼都不切
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if kind == "gmove":
            if t in MOVE:
                self._group_move(co)
            elif t == 'LEFTMOUSE' and v == 'RELEASE':
                self._group_release(co)
                self._update_hover(co, event.shift, event.ctrl)
            elif v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
                ctx.undo()  # 拖到一半取消：回到按下之前
                self.drag = None
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
            if kind == "delete":
                self.drag = None  # 取消標記，什麼都不刪
                self._update_hover(co, event.shift, event.ctrl)
            elif kind in ("strip", "curve", "move"):
                ctx.undo()  # 拉到一半取消：回到按下之前（長出來的面拿掉 / 曲線和軟選取帶動的網格還原 / 點回原位）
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
                        rm.set_co(vert, rm.co(snap))  # 吸過去：放開就合併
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
                    ctx.drop_undo()  # 只點了一下、沒拉出去：沒長面
                    if (co - self.drag["press"]).length < ctx.view.px(CLICK_PX):
                        self._toggle_sel(self.drag["edge"])  # 點一下邊界的邊 = 選取 / 取消選取
                elif all(x.is_valid for r in rows for x in r):
                    raw = rm.snapshot()  # Free：放開前拉出來的樣子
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
            brush.resize(self.ctx, up)  # 和面模式一樣，Shift+滾輪也是筆刷大小
            return True
        return False

    def confirm(self):
        """Enter：刀子有刀線就照它切；剛長出來的那條面定案；選取是一整圈封閉的邊界時把洞填起來。"""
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

    # ------------------------------------------------------------------ 顯示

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
        from .draw import COLOR_DELETE_LINE, COLOR_FILL, COLOR_FILL_EDGE, COLOR_GRID, COLOR_HOVER, COLOR_LOOP
        rm = self.rm
        if dr["target"] is not None and dr["patch"] is not None:
            # Precise：接起來的結果（和面模式的預覽一樣是藍色格線）＋要接上的那幾條邊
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
        from .draw import COLOR_FILL, COLOR_FILL_EDGE, COLOR_GRID, COLOR_LOOP, COLOR_HOVER, COLOR_SEL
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
                    lines, tris = patch_draw_lists(pm)  # 一整圈：填洞預覽，Enter 建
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
                p.lines(h["edge"], COLOR_LOOP, 7.0)  # 要接上的那條邊
                p.points(h["edge"], COLOR_HOVER, 7.0)
        elif kind == "edge":
            # 黃色（和 Ctrl 的 loop 預覽同色），兩端加白點：邊很短、被面板蓋住時也看得到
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
            from .draw import COLOR_MOVE
            p.lines(h["pts"], COLOR_MOVE, 4.0)  # 這條邊可以拖
        elif kind == "mface":
            from .draw import COLOR_MOVE
            pts = h["pts"]
            tris = [x for i in range(1, len(pts) - 1) for x in (pts[0], pts[i], pts[i + 1])]
            p.tris(tris, (1.0, 1.0, 1.0, 0.12))  # 這個面可以拖
            p.lines([x for a, b in zip(pts, pts[1:] + pts[:1]) for x in (a, b)], COLOR_MOVE, 1.5)

    def draw_2d(self, p):
        """頂點畫在 2D（只畫看得到的），筆刷圈。"""
        from .draw import COLOR_NODE, COLOR_VERT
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
        """拖點吸住別的點：那個點外面一圈黃色，旁邊寫 merge。"""
        from . import draw
        s = self.ctx.view.to2d(self.rm.co(v))
        if s is None:
            return
        sc = self.ctx.view.scale
        r = 11.0 * sc
        ring = [s + Vector((math.cos(k * math.tau / 24), math.sin(k * math.tau / 24))) * r for k in range(25)]
        p.lines([x for a, b in zip(ring, ring[1:]) for x in (a, b)], draw.COLOR_LOOP, 2.5)
        p.points([s], draw.COLOR_LOOP, 9.0)
        if not label:
            return
        try:
            draw.blf.size(0, 11.0 * sc)
            draw.blf.color(0, *draw.COLOR_LOOP)
            draw.blf.position(0, s.x + r + 5.0 * sc, s.y - 4.0 * sc, 0)
            draw.blf.draw(0, "merge")
        except Exception:
            pass

    def _draw_sel_panel(self, p):
        """有選取的邊時，最後選的那條邊旁邊：已選幾條、兩種走法的按鈕（和 Free / Precise 一樣的小按鈕）。"""
        dr = self.drag
        if dr is not None and dr["kind"] != "noop":
            return
        rects = self._sel_panel_rects()
        if rects is None:
            return
        from . import draw
        blf = draw.blf
        sc = self.ctx.view.scale
        sel = self._sel_edges()
        x0, y0, x1, y1 = rects["count"]
        p.rect(x0, y0, x1, y1, (0.08, 0.08, 0.08, 0.85))
        p.lines([(x0, y0), (x1, y0), (x1, y0), (x1, y1), (x1, y1), (x0, y1), (x0, y1), (x0, y0)],
                draw.COLOR_SEL, 1.5)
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
            blf.color(0, *draw.COLOR_SEL)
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
            p.rect(bx0, by0, bx1, by1, draw.COLOR_SEL if on else (0.08, 0.08, 0.08, 0.85))
            p.lines([(bx0, by0), (bx1, by0), (bx1, by0), (bx1, by1), (bx1, by1), (bx0, by1), (bx0, by1), (bx0, by0)],
                    draw.COLOR_SEL, 1.5)
            try:
                blf.size(0, 11.0 * sc)
                tw = blf.dimensions(0, text)[0]
                blf.position(0, (bx0 + bx1) / 2 - tw / 2, by0 + 6.0 * sc, 0)
                blf.color(0, *((0.05, 0.05, 0.05, 1.0) if on else (1.0, 1.0, 1.0, 0.95)))
                blf.draw(0, text)
            except Exception:
                pass

    def _draw_choice(self, p):
        """拉完一條面後跳出的切換：Free（放開前的樣子）/ Precise（曲線編輯）。"""
        rects = self._choice_rects()
        if rects is None:
            return
        from . import draw
        COLOR_FILL_EDGE = draw.COLOR_FILL_EDGE
        blf = draw.blf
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
