"""點模式：類似 Maya Quad Draw，直接在 retopo 網格上點點、補面。

  左鍵點表面               新增一個點；按住拖曳可以調位置，放到別的點上就合併
  Shift 停在 4 個點之間     綠色預覽一個 quad，Shift+左鍵建立；按住拖曳一路補（只用既有的點）
  Shift 停在邊界的邊上      那條邊亮起來（Shift 要在網格上按下）；按住往外拉，從那條邊長出一條面（只沿這一條一路往前長），
                            拉到別條邊界的邊上就接過去；放開後跳出「Free / Precise」：Precise（預設）
                            變成一段曲線，起點 / 終點 / 把手都能拉（strip_edit）；Free 保留放開前拉出來的樣子。
                            Tab 或點按鈕切換。只點一下不會長面
  Shift 停在邊界旁          旁邊有既有的點時，預覽接到那些點的面
  Shift 在網格上、沒預覽    白色平滑筆刷（邊界不動）
  Shift 在網格外按下、沒預覽  黃色平滑筆刷（邊界一起平滑，尖角不動）；按下 Shift 就鎖定，按著不放就一直是
                            黃色筆刷，移到邊上、點旁邊也不會跳出補面 / 長面（就算按在邊外一點也是黃色）
  Ctrl 停在邊上             黃色預覽一圈 loop，Ctrl+左鍵插入
  Ctrl+Shift                紅色標記點 / 邊 / 面（按住拖曳連續標記同一種），放開左鍵才刪；
                            刪掉後留下的孤立邊和點一起清掉；刪內部的邊 = 合併兩側的面
  Alt+左鍵拖曳              視角切片（slice_cut）：畫一條線，沿著攝影機看的方向切過高模，在下刀的地方長一圈面
                            （一排 quad，繞到模型背面接回來）；線經過好幾個獨立的部分就各自一圈。不動既有的網格。
                            點的間距 = 密度，拖曳中滾輪調；放開左鍵才建，Esc / 右鍵取消
"""

import itertools
import math

import bmesh
from mathutils import Quaternion, Vector
from mathutils.geometry import intersect_line_line_2d

from . import brush, slice_cut
from .strip_edit import StripEdit

PICK_PX = 14.0
FILL_PX = 260.0
MAX_BEND = math.radians(45.0)   # 拖曳長面時每一格最多轉多少
MOVE = {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}
MODKEYS = {'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL'}

HINTS = [  # 上方面板排成兩欄：左邊滑鼠 / Ctrl，右邊 Shift
    ("LMB", "add point, drag to move / merge"),
    ("Ctrl", "insert edge loop"),
    ("Ctrl+Shift", "mark, release = delete"),
    ("Alt+LMB drag", "slice: ring of faces round the model"),
    ("Ctrl/Shift+Wheel", "brush size"),
    ("Shift", "fill quad, drag = keep filling"),
    ("Shift on border edge", "drag out a strip, onto an edge = join"),
    ("Shift on mesh", "white smooth, border stays"),
    ("Shift off mesh", "yellow smooth + border, locked"),
]
HINTS_EDIT = [
    ("Drag yellow ends", "move start / end (mesh follows softly)"),
    ("Drag white", "bend the strip"),
    ("Ctrl+Wheel", "strip density"),
    ("Click / Enter", "finish the strip"),
    ("Tab / Free button", "keep the strip as drawn instead"),
]
HINTS_FREE = [
    ("Tab / Precise button", "back to curve edit"),
    ("Anything else", "keep the strip as drawn"),
]
SLICE_MIN_PX = 8.0     # Alt+左鍵拖曳短於這個長度不切
EDGE_ON_PX = 2.0       # 按下 Shift 時離邊界的邊這麼近算「按在邊上」（不鎖黃色）


def _cross2(a, b):
    return a.x * b.y - a.y * b.x


def _point_seg_2d(p, a, b):
    ab = b - a
    L2 = ab.length_squared
    t = 0.0 if L2 <= 0 else max(0.0, min(1.0, (p - a).dot(ab) / L2))
    return (a + ab * t - p).length, t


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


class PointTool:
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
        self.slice_scale = 1.0  # 切片那圈面的 quad 大小 = 密度 × 這個（拖曳中滾輪調，下次沿用）

    # 筆刷大小和面模式共用，存在 ctx
    @property
    def brush_px(self):
        return self.ctx.brush_px

    @brush_px.setter
    def brush_px(self, value):
        self.ctx.brush_px = value

    # ------------------------------------------------------------------ 狀態

    def state(self):
        return (self.brush_px, self.edit.state() if self.edit is not None else None)

    def restore(self, st):
        self.brush_px, est = st
        self._drop_choice()
        self.hover = self.drag = self.edit_hover = None
        self.edit = StripEdit.from_state(self.ctx, est) if est is not None else None

    @property
    def rm(self):
        return self.ctx.rm

    def _screen(self):
        ctx = self.ctx
        return ctx.rm.screen(ctx.view, ctx.surface, ctx.tol)

    # ------------------------------------------------------------------ 拾取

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
            d, t = _point_seg_2d(co, a, b)
            if d < bd:
                best, bd = (e, t), d
        return best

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

    def _delete_target(self, co, what=None):
        """Ctrl+Shift 指到的東西：點 > 邊 > 面。what 指定時只找那一種（拖曳連續標記用）。

        面在螢幕上很小時，點和邊的拾取半徑跟著縮（最多到面大小的 30% / 15%），
        游標在面中間時才選得到面；邊很短時點的半徑也縮（最多到邊長的 30%）。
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
            # 邊在螢幕上很短（例如很密的一圈邊）：點的拾取半徑最多到邊長的 30%，點在邊中間就是選邊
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
            v = self._find_vert(co)
            self.hover = {"kind": "vert", "vert": v, "pts": [self.rm.co(v)]} if v is not None else None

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

    def _mark(self, co):
        """拖曳中把經過的點 / 邊 / 面加進標記（只標同一種）；滑鼠移動快時沿路補取樣。"""
        dr = self.drag
        last = dr["last"]
        steps = max(1, min(64, int((co - last).length / self.ctx.view.px(6.0))))
        scr = self._screen()
        for k in range(1, steps + 1):
            q = last.lerp(co, k / steps)
            tgt = self._delete_target(q, dr["what"])
            if tgt is None:
                continue
            if dr["what"] == "edge" and tgt["elem"] not in dr["seen"]:
                # 沿著一圈邊拖過頂點時，那裡幾條邊交會、距離都差不多：只在邊的中段才標，不會標到交叉的邊
                a, b = scr[tgt["elem"].verts[0].index], scr[tgt["elem"].verts[1].index]
                if a is not None and b is not None and not 0.15 <= _point_seg_2d(q, a, b)[1] <= 0.85:
                    continue
            dr["what"] = tgt["what"]
            if tgt["elem"] not in dr["seen"]:
                dr["seen"].add(tgt["elem"])
                dr["marked"].append(tgt["elem"])
        dr["last"] = co.copy()
        self.hover = self._delete_target(co, dr["what"])

    def _apply_delete(self, what, elems):
        """刪除標記的東西，再把因此留下來的孤立邊、孤立點清掉。"""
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
            # 邊界上的邊：刪掉它的面；兩側都有面的邊：合併兩側（整圈都標就等於拿掉一圈 loop）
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

    # ------------------------------------------------------------------ 事件

    def on_event(self, event, co):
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
            return False

        if t == 'LEFTMOUSE' and v == 'PRESS' and event.alt:
            if self.edit is not None:
                self.edit = None  # 正在編輯的那條面先定案
                self.edit_hover = None
            self._drop_choice()
            self._slice_begin(co)
            return True

        if self.choice is not None:
            if t == 'TAB' and v == 'PRESS':
                self._set_choice("free" if self.choice["mode"] == "precise" else "precise")
                return True
            if v == 'PRESS' and t in {'LEFTMOUSE', 'RIGHTMOUSE'}:
                which = self._choice_at(co) if t == 'LEFTMOUSE' else None
                if which is not None:
                    self._set_choice(which)
                    return True
                if self.choice["mode"] == "free":
                    self._drop_choice()  # Free：做別的事就定案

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
                    self._update_hover(co, shift, ctrl)
                    return True
            if shift and ctrl:
                tgt = self._delete_target(co)
                self.drag = {"kind": "delete", "what": tgt["what"] if tgt else None,
                             "marked": [tgt["elem"]] if tgt else [],
                             "seen": {tgt["elem"]} if tgt else set(), "last": co.copy()}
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
                    ctx.push_undo()
                    a, b = grab["verts"]
                    self.drag = {"kind": "strip", "rows": [(a, b)], "edge": grab["edge"], "origin": grab["origin"]}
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
                vert = self._find_vert(co)
                ctx.push_undo()
                if vert is None:
                    hit = ctx.view.hit(ctx.surface, co)
                    if hit is None:
                        ctx.undo()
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
        self.drag = {"kind": "slice", "a": co.copy(), "b": co.copy(), "plan": None, "plane": None}
        self.hover = None
        return True

    def _slice_update(self, co=None):
        dr = self.drag
        if co is not None:
            dr["b"] = co.copy()
        ctx = self.ctx
        a, b = dr["a"], dr["b"]
        if (b - a).length < ctx.view.px(SLICE_MIN_PX):
            dr["plan"] = dr["plane"] = None
            return
        dr["plane"] = slice_cut.plane_from_line(ctx.view, a, b)
        if dr["plane"] is None:
            dr["plan"] = None
            return
        # 線底下打到高模的點：決定圍哪幾圈
        n = max(2, int((b - a).length / ctx.view.px(4.0)) + 1)
        picks = []
        for k in range(n + 1):
            hit = ctx.view.hit(ctx.surface, a.lerp(b, k / n))
            if hit is not None:
                picks.append(hit[0])
        dr["plan"] = slice_cut.plan(ctx.surface, dr["plane"][0], dr["plane"][1], picks,
                                    ctx.quad_size * self.slice_scale)
        pl = dr["plan"]
        if pl is not None:
            # 背面（被高模擋住）的邊畫淡一點
            view, surf, tol = ctx.view, ctx.surface, ctx.tol
            seen_pt = {}

            def vis(q):
                k = (round(q.x, 7), round(q.y, 7), round(q.z, 7))
                if k not in seen_pt:
                    seen_pt[k] = view.visible(q, surf, tol)
                return seen_pt[k]

            front, back = [], []
            segs = pl.segments
            for i in range(0, len(segs), 2):
                (front if vis(segs[i]) and vis(segs[i + 1]) else back).extend((segs[i], segs[i + 1]))
            dr["front"], dr["back"] = front, back
            dr["front_pts"] = [q for q in pl.points if vis(q)]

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
        if kind == "slice":
            if t in MOVE:
                self._slice_update(co)
            elif t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'} and v == 'PRESS':
                # 滾輪：點的間距（往上 = 密）
                self.slice_scale = min(8.0, max(0.125, self.slice_scale * (0.85 if t == 'WHEELUPMOUSE' else 1 / 0.85)))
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
        if v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'}:
            if kind == "delete":
                self.drag = None  # 取消標記，什麼都不刪
                self._update_hover(co, event.shift, event.ctrl)
            elif kind in ("strip", "curve"):
                ctx.undo()  # 拉到一半取消：回到按下之前（長出來的面拿掉 / 曲線和軟選取帶動的網格還原）
                self.drag = None
                self._update_hover(co, event.shift, event.ctrl)
            return True
        if t in MOVE:
            if kind == "move":
                hit = ctx.view.hit(ctx.surface, co)
                vert = self.drag["vert"]
                if hit is not None and vert.is_valid:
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
                self._mark(co)
            elif kind == "curve":
                self.edit.drag_to(self.drag["which"], co)
        elif t == 'LEFTMOUSE' and v == 'RELEASE':
            if kind == "move":
                vert = self.drag["vert"]
                s = ctx.view.to2d(rm.co(vert)) if vert.is_valid else None
                other = self._find_vert(s, skip=(vert,), radius=ctx.view.px(PICK_PX * 0.8)) if s else None
                if other is not None:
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
                    ctx.drop_undo()  # 只點了一下、沒拉出去：什麼都沒做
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
        """Enter：剛長出來的那條面定案。"""
        self._drop_choice()
        if self.edit is None:
            return 0
        n = self.edit.faces()
        self.edit = self.edit_hover = None
        return n

    def leave(self):
        self._drop_choice()
        self.hover = self.drag = self.edit = self.edit_hover = None
        self.yellow = False

    # ------------------------------------------------------------------ 顯示

    def status(self):
        if self.edit is not None:
            joined = " | joined to an edge" if self.edit.end else ""
            mode = " | Precise (Tab = Free)" if self.choice is not None else ""
            return f"new strip {self.edit.faces()} faces | width {self.edit.width:.4g}{joined}{mode}"
        if self.choice is not None:
            return "new strip kept as drawn | Free (Tab = Precise)"
        dr = self.drag
        if dr is not None and dr["kind"] == "delete":
            return f"marked {len(dr['marked'])} {dr['what'] or 'item'}(s), release to delete, Esc to cancel"
        if dr is not None and dr["kind"] == "slice":
            pl = dr["plan"]
            if pl is None:
                return "slice | draw a line across the model | Esc to cancel"
            rings = f"{len(pl.loops)} rings" if len(pl.loops) > 1 else "1 ring"
            return (f"slice | {rings}, {pl.faces} faces | quad size {self.ctx.quad_size * self.slice_scale:.3g} (wheel)"
                    f" | release to add, Esc to cancel")
        bm = self.rm.bm
        dots = sum(1 for v in bm.verts if not v.link_edges)
        return f"verts {len(bm.verts)} | faces {len(bm.faces)} | dots {dots} | brush {self.brush_px:.0f}px"

    def hints(self):
        if self.edit is not None:
            return HINTS_EDIT
        if self.choice is not None:
            return HINTS_FREE
        return HINTS

    def _draw_del(self, p, what, elems, strong):
        from .draw import COLOR_DELETE, COLOR_DELETE_LINE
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

    def draw(self, p):
        from .draw import COLOR_FILL, COLOR_FILL_EDGE, COLOR_LOOP, COLOR_HOVER
        dr = self.drag
        if self.edit is not None:
            self.edit.draw(p, dr["which"] if dr is not None and dr["kind"] == "curve" else self.edit_hover)
        if dr is not None and dr["kind"] == "delete":
            self._draw_del(p, dr["what"], dr["marked"], True)
        if dr is not None and dr["kind"] == "slice":
            # 黃線：要長的那圈面（模型背面那段淡一點）；白點：點
            pl = dr["plan"]
            if pl is not None:
                p.lines(dr.get("back", []), (COLOR_LOOP[0], COLOR_LOOP[1], COLOR_LOOP[2], 0.3), 2.0)
                p.lines(dr.get("front", []), COLOR_LOOP, 3.0)
                p.points(dr.get("front_pts", []), COLOR_HOVER, 6.0)
            return
        h = self.hover
        if h is None or dr is not None and dr["kind"] in ("move", "curve"):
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
            # 畫的那條線（白）；往兩邊延長的淡線 = 切面在螢幕上的位置
            a, b = dr["a"], dr["b"]
            if (b - a).length >= 1.0:
                d = (b - a).normalized() * (self.ctx.view.region.width + self.ctx.view.region.height)
                p.lines([a - d, a, b, b + d], (1.0, 1.0, 1.0, 0.25), 1.0)
            p.lines([a, b], (1.0, 1.0, 1.0, 0.95), 2.0)
            p.points([a, b], (1.0, 1.0, 1.0, 0.95), 6.0)
        self._draw_choice(p)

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
