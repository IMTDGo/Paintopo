"""點模式裡從邊線拉出來的一條面：放開滑鼠後變成一段可以編輯的三次 Bezier 曲線。

- 起點錨點 = 起始邊旁既有面的中心
- 終點錨點：
  - 沒接到別的邊（end=False）：最後一個面的中心；拖它時這條面跟著變長變短
  - 接到別的邊（end=True）：那條邊旁既有面的中心；最後一排就是那條邊
- 面沿曲線排：第 0 排是起始邊，之後每排間距約 step；拉長曲線會自動多長幾排，縮短就少幾排。
  兩端都接上時，中間的排數依曲線長度 / step，寬度從起始邊漸變到終點邊
- 拖起點（或接上的終點）：那條邊跟著游標走，周圍的既有網格用軟選取（smoothstep 衰減，
  半徑約 SOFT_R 個寬度）一起帶過去，接縫才不會突然折一下
- 點空白處、Enter、切換模式或離開工具就定案，曲線消失，不能再回來編輯
"""

import bisect
import heapq
import math

from mathutils import Vector

from . import core

PICK_PX = 16.0
MAX_ROWS = 400
SOFT_R = 1.6   # 軟選取半徑 = 這個倍數 × 那條邊的長度


def _closest_arc(pts, cum, p):
    """折線上離 p 最近的點的弧長位置。"""
    best, bs = None, 0.0
    for j in range(len(pts) - 1):
        a, b = pts[j], pts[j + 1]
        ab = b - a
        L2 = ab.length_squared
        t = 0.0 if L2 <= 0.0 else max(0.0, min(1.0, (p - a).dot(ab) / L2))
        d = (a + ab * t - p).length
        if best is None or d < best:
            best, bs = d, cum[j] + (cum[j + 1] - cum[j]) * t
    return bs


def _falloff(t):
    """軟選取衰減：t=0 → 1，t=1 → 0（smoothstep）。"""
    t = max(0.0, min(1.0, t))
    return 1.0 - t * t * (3.0 - 2.0 * t)


class StripEdit:
    def __init__(self, ctx, rows, p0, h0, h1, p1, step, end=False):
        self.ctx = ctx
        self.rows = rows  # [(a 側, b 側) BMVert]，rows[0] 是起始邊；end=True 時 rows[-1] 是接上的邊
        self.p0, self.h0, self.h1, self.p1 = p0, h0, h1, p1
        self.step = step
        self.end = end
        a, b = rows[0]
        self.width = (ctx.rm.co(a) - ctx.rm.co(b)).length
        self.curve = []
        self.soft = None  # 拖起點 / 終點時：{"kind", "anchor", "handle", "verts": [(v, 原位置, 權重)]}

    @classmethod
    def from_rows(cls, ctx, rows, origin, end_origin=None):
        """拖曳長完的一條面 → 擬合成一段曲線。

        起點 origin（起始邊旁既有面的中心）；end_origin 不是 None 時 rows[-1] 是接上的邊，
        終點 = end_origin（那條邊旁既有面的中心），否則終點 = 最後一個面的中心。
        """
        rm = ctx.rm
        mids = [(rm.co(a) + rm.co(b)) / 2 for a, b in rows]
        path = [origin.copy(), mids[0]] + [(mids[k] + mids[k + 1]) / 2 for k in range(len(mids) - 1)]
        gaps = [(mids[k + 1] - mids[k]).length for k in range(len(mids) - 1)]
        if end_origin is not None:
            path += [mids[-1], end_origin.copy()]
            gaps = gaps[:-1]  # 最後一格是接過去的橋，長度不準
        seg = core.fit_bezier(path, tolerance=float("inf"), max_depth=0)[0]
        a, b = rows[0]
        width = (rm.co(a) - rm.co(b)).length
        step = sum(gaps) / len(gaps) if gaps else width
        return cls(ctx, rows, seg[0], seg[1], seg[2], seg[3], max(step, width * 0.1), end=end_origin is not None)

    # ------------------------------------------------------------------ 復原

    def state(self):
        return ([(a.index, b.index) for a, b in self.rows],
                self.p0.copy(), self.h0.copy(), self.h1.copy(), self.p1.copy(), self.step, self.end)

    @classmethod
    def from_state(cls, ctx, st):
        idx, p0, h0, h1, p1, step, end = st
        verts = ctx.rm.bm.verts
        verts.ensure_lookup_table()
        try:
            rows = [(verts[i], verts[j]) for i, j in idx]
        except IndexError:
            return None
        ed = cls(ctx, rows, p0.copy(), h0.copy(), h1.copy(), p1.copy(), step, end)
        ed.curve = ed._sample()
        return ed

    # ------------------------------------------------------------------ 曲線

    def _sample(self):
        surf = self.ctx.surface
        pts = core.sample_bezier([(self.p0, self.h0, self.h1, self.p1)], 64)
        for i, p in enumerate(pts):
            hit = surf.nearest(p)
            if hit is not None:
                pts[i] = hit[0]
        return pts

    @staticmethod
    def _at(pts, cum, s):
        """弧長 s 的位置與切線；超出曲線尾端時沿尾端切線外插。"""
        total = cum[-1]
        if s >= total:
            t = (pts[-1] - pts[-2]).normalized()
            return pts[-1] + t * (s - total), t
        if s <= 0.0:
            t = (pts[1] - pts[0]).normalized()
            return pts[0] + t * s, t
        j = max(0, min(len(pts) - 2, bisect.bisect_right(cum, s) - 1))
        seg = cum[j + 1] - cum[j]
        u = 0.0 if seg <= 0.0 else (s - cum[j]) / seg
        lo, hi = max(0, j - 1), min(len(pts) - 1, j + 2)
        return pts[j].lerp(pts[j + 1], u), (pts[hi] - pts[lo]).normalized()

    def regen(self):
        """依曲線重排這條面：排數跟著長度變，位置全部重算。"""
        if self.end:
            return self._regen_bridge()
        ctx = self.ctx
        rm, surf = ctx.rm, ctx.surface
        rows = self.rows
        pts = self._sample()
        self.curve = pts
        cum = core.cumulative(pts)
        A0, B0 = rm.co(rows[0][0]), rm.co(rows[0][1])
        sb = _closest_arc(pts, cum, (A0 + B0) / 2)
        L = max(cum[-1] - sb, self.step * 0.5)
        n = max(1, min(MAX_ROWS, round(L / self.step + 0.5)))
        h = L / (n - 0.5)

        side_prev = (A0 - B0).normalized()
        half = self.width / 2
        targets = []
        for k in range(1, n + 1):
            C, T = self._at(pts, cum, sb + k * h)
            hit = surf.nearest(C)
            if hit is not None:
                C = hit[0]
            N = hit[1] if hit is not None else surf.normal(C)
            side = N.cross(T)
            if side.length < 1e-9:
                side = side_prev.copy()
            side.normalize()
            if side.dot(side_prev) < 0:
                side.negate()
            side_prev = side
            pa = surf.project(C + side * half, N)
            pb = surf.project(C - side * half, N)
            targets.append((pa[0] if pa is not None else C + side * half,
                            pb[0] if pb is not None else C - side * half))

        while len(rows) - 1 > n:
            for v in rows.pop():
                if v.is_valid:
                    rm.bm.verts.remove(v)
        for k in range(1, len(rows)):
            rm.set_co(rows[k][0], targets[k - 1][0])
            rm.set_co(rows[k][1], targets[k - 1][1])
        while len(rows) - 1 < n:
            pa, pb = targets[len(rows) - 1]
            va, vb = rm.new_vert(pa), rm.new_vert(pb)
            prev = rows[-1]
            if rm.make_face([prev[0], prev[1], vb, va], surf) is None:
                rm.bm.verts.remove(va)
                rm.bm.verts.remove(vb)
                break
            rows.append((va, vb))
        rm.changed()

    def _frame(self, pts, cum, s, side_prev):
        surf = self.ctx.surface
        C, T = self._at(pts, cum, s)
        hit = surf.nearest(C)
        if hit is not None:
            C = hit[0]
        N = hit[1] if hit is not None else surf.normal(C)
        side = N.cross(T)
        if side.length < 1e-9:
            side = side_prev.copy()
        side.normalize()
        if side.dot(side_prev) < 0:
            side.negate()
        return C, side

    def _regen_bridge(self):
        """兩端都接在既有的邊上：中間的排沿曲線平均分配，兩端的邊不動。

        每一排先照曲線的框架排（中心在曲線上、橫向垂直於切線，寬度從起始邊漸變到終點邊），
        兩端實際的邊和框架的差（邊沒有垂直於曲線、中點不在曲線上）沿路線性分攤到中間的排。
        """
        ctx = self.ctx
        rm, surf = ctx.rm, ctx.surface
        rows = self.rows
        pts = self._sample()
        self.curve = pts
        cum = core.cumulative(pts)
        A0, B0 = rm.co(rows[0][0]), rm.co(rows[0][1])
        Ae, Be = rm.co(rows[-1][0]), rm.co(rows[-1][1])
        sb = _closest_arc(pts, cum, (A0 + B0) / 2)
        se = _closest_arc(pts, cum, (Ae + Be) / 2)
        L = max(se - sb, 1e-6)
        n = max(1, min(MAX_ROWS, round(L / self.step)))
        h = L / n
        w0, we = (A0 - B0).length, (Ae - Be).length

        side_prev = (A0 - B0).normalized()
        frames = []
        for k in range(n + 1):
            C, side = self._frame(pts, cum, sb + k * h, side_prev)
            side_prev = side
            half = (w0 + (we - w0) * k / n) / 2
            frames.append((C + side * half, C - side * half))
        ra, rb = A0 - frames[0][0], B0 - frames[0][1]
        ea, eb = Ae - frames[n][0], Be - frames[n][1]
        targets = []
        for k in range(1, n):
            t = k / n
            pa = frames[k][0] + ra.lerp(ea, t)
            pb = frames[k][1] + rb.lerp(eb, t)
            ha, hb = surf.nearest(pa), surf.nearest(pb)
            targets.append((ha[0] if ha is not None else pa, hb[0] if hb is not None else pb))

        if len(rows) - 2 != n - 1:
            # 排數變了：中間的排整個重建（刪點會連同它們的面一起刪掉）
            for r in rows[1:-1]:
                for v in r:
                    if v.is_valid:
                        rm.bm.verts.remove(v)
            a0, b0 = rows[0]
            ae, be = rows[-1]
            for f in list(a0.link_faces):
                if set(f.verts) == {a0, b0, ae, be}:
                    rm.bm.faces.remove(f)  # 原本只有一格（兩條邊直接接）
            mid = [(rm.new_vert(pa), rm.new_vert(pb)) for pa, pb in targets]
            chain = [rows[0]] + mid + [rows[-1]]
            for (pa, pb), (va, vb) in zip(chain, chain[1:]):
                rm.make_face([pa, pb, vb, va], surf)
            rows[:] = chain
        else:
            for k in range(1, n):
                rm.set_co(rows[k][0], targets[k - 1][0])
                rm.set_co(rows[k][1], targets[k - 1][1])
        rm.changed()

    def faces(self):
        return len(self.rows) - 1

    # ------------------------------------------------------------------ 拖曳

    def handles(self):
        return [("p0", self.p0), ("h0", self.h0), ("h1", self.h1), ("p1", self.p1)]

    def _soft_kind(self, kind):
        """拖這個點時要不要帶動既有網格：起點一定要；終點只有接上別的邊時才要。"""
        return kind == "p0" or (kind == "p1" and self.end)

    def soft_radius(self, kind):
        a, b = self.rows[0] if kind == "p0" else self.rows[-1]
        rm = self.ctx.rm
        return SOFT_R * (rm.co(a) - rm.co(b)).length

    def begin_drag(self, kind):
        """按下錨點：起點 / 接上的終點 → 記下軟選取的範圍（從那條邊沿著網格的邊走，SOFT_R 個寬度內）。"""
        self.soft = None
        if not self._soft_kind(kind):
            return
        rm = self.ctx.rm
        edge = self.rows[0] if kind == "p0" else self.rows[-1]
        other = self.rows[-1] if kind == "p0" else self.rows[0]
        skip = {v for r in self.rows[1:-1] for v in r}
        if self.end or kind == "p1":
            skip |= set(other)  # 另一端的邊不跟著動
        skip -= set(edge)
        R = self.soft_radius(kind)
        dist = {v: 0.0 for v in edge}
        heap = [(0.0, i, v) for i, v in enumerate(edge)]
        tie = len(heap)
        while heap:
            d, _i, v = heapq.heappop(heap)
            if d > dist.get(v, math.inf):
                continue
            for e in v.link_edges:
                w = e.other_vert(v)
                if w in skip:
                    continue
                nd = d + (rm.co(w) - rm.co(v)).length
                if nd < R and nd < dist.get(w, math.inf):
                    dist[w] = nd
                    tie += 1
                    heapq.heappush(heap, (nd, tie, w))
        verts = [(v, rm.co(v).copy(), _falloff(d / R)) for v, d in dist.items()]
        anchor = self.p0 if kind == "p0" else self.p1
        handle = self.h0 if kind == "p0" else self.h1
        self.soft = {"kind": kind, "anchor": anchor.copy(), "handle": handle.copy(), "verts": verts}

    def end_drag(self):
        self.soft = None

    def pick(self, co):
        view = self.ctx.view
        best, bd = None, view.px(PICK_PX)
        for kind, p in self.handles():
            s = view.to2d(p)
            if s is None:
                continue
            d = (s - co).length
            if d < bd:
                best, bd = kind, d
        return best

    def drag_to(self, kind, co):
        view = self.ctx.view
        soft = self.soft if self.soft is not None and self.soft["kind"] == kind else None
        if soft is not None:
            hit = view.hit(self.ctx.surface, co)
            if hit is None:
                return
            delta = hit[0] - soft["anchor"]
            rm, surf = self.ctx.rm, self.ctx.surface
            for v, p, w in soft["verts"]:
                if not v.is_valid:
                    continue
                q = surf.nearest(p + delta * w)
                rm.set_co(v, q[0] if q is not None else p + delta * w)
            setattr(self, kind, hit[0].copy())
            setattr(self, "h0" if kind == "p0" else "h1", soft["handle"] + delta)
        elif kind == "p1":
            hit = view.hit(self.ctx.surface, co)
            if hit is None:
                return
            delta = hit[0] - self.p1
            self.p1 = hit[0].copy()
            self.h1 = self.h1 + delta
        else:
            old = getattr(self, kind)
            p = view.at_depth(co, old)
            if p is None:
                return
            setattr(self, kind, p)
        self.regen()

    def scale_density(self, f):
        self.step = max(self.width * 0.1, self.step * f)
        self.regen()

    # ------------------------------------------------------------------ 顯示

    def soft_ring(self, kind):
        """軟選取範圍的圈（畫在那條邊的中點，沿表面）。"""
        if not self._soft_kind(kind):
            return []
        rm, surf = self.ctx.rm, self.ctx.surface
        a, b = self.rows[0] if kind == "p0" else self.rows[-1]
        c = (rm.co(a) + rm.co(b)) / 2
        n = surf.normal(c)
        t1, t2 = core.tangent_basis(n)
        R = self.soft_radius(kind)
        ring = []
        for i in range(49):
            ang = 2 * math.pi * i / 48
            q = c + (t1 * math.cos(ang) + t2 * math.sin(ang)) * R
            hit = surf.nearest(q)
            ring.append(hit[0] if hit is not None else q)
        return ring

    def draw(self, p, hover):
        from .draw import COLOR_GUIDE, COLOR_HANDLE, COLOR_NODE, COLOR_HOVER
        if len(self.curve) > 1:
            p.lines([x for a, b in zip(self.curve, self.curve[1:]) for x in (a, b)], COLOR_GUIDE, 2.5)
        p.lines([self.p0, self.h0, self.p1, self.h1], COLOR_HANDLE, 1.5)
        p.points([self.h0, self.h1], COLOR_HANDLE, 8.0)
        p.points([self.p0, self.p1], COLOR_NODE, 11.0)
        if hover is not None:
            p.points([getattr(self, hover)], COLOR_HOVER, 15.0)
            ring = self.soft_ring(hover) if hover in ("p0", "p1") else []
            if ring:
                p.lines([x for a, b in zip(ring, ring[1:]) for x in (a, b)], COLOR_HANDLE, 1.0)
