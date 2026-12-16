"""刀子（點模式、面模式都能用）：右鍵在畫面上點出一條折線，沿著視線把 retopo 網格切開，Enter 才切。

  右鍵點一下         加一個刀子的點（靠近網格頂點時貼在頂點上）
  右鍵按住拖曳       拉一段直線（按下的地方到放開的地方）
  Enter              照預覽切下去（只切看得到的面）；Esc 取消
每一段刀線 = 包含那段線兩端視線的切面（和 Alt 切片一樣），和網格的邊交在哪就在哪裡加點；
同一個面上前後相鄰的兩個切點之間加一條邊把面切開。刀線停在面中間的那一截不切（不會留下懸空的點）。
點存世界座標：切到一半轉視角，刀線還是貼在模型上。
"""

import math

import bmesh

from . import slice_cut
from .mesh_tools import PICK_PX

DRAG_PX = 8.0        # 右鍵按下到放開移動超過這個距離 = 拉一段直線
VERT_SNAP_PX = 4.0     # 刀線在螢幕上離頂點不到這個距離，
VERT_SNAP_FRAC = 0.12  # 也不到它最短那條邊的這個比例：刀線直接經過那個頂點


class Knife:
    def __init__(self, ctx):
        self.ctx = ctx
        self.pts = []        # 刀子的點（世界座標）
        self.press = None    # 右鍵按著：按下的螢幕位置
        self.cursor = None   # 游標（預覽最後一段跟著它）
        self._cache = None   # (key, entries, pairs)

    @property
    def active(self):
        return bool(self.pts) or self.press is not None

    def clear(self):
        self.pts = []
        self.press = None
        self._cache = None

    # ------------------------------------------------------------------ 加點

    def _to3d(self, co):
        """螢幕位置 → 世界座標：貼在網格頂點上 > 打到高模的點 > 和上一個點同深度。"""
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
                return  # 同一個位置再按一次（例如雙擊）不重複加點
        self.pts.append(self._to3d(co))
        self._cache = None

    def on_release(self, co):
        """右鍵放開：拖得夠遠就在放開的地方再加一個點（一段直線）。"""
        if self.press is None:
            return
        if (co - self.press).length >= self.ctx.view.px(DRAG_PX):
            self.pts.append(self._to3d(co))
            self._cache = None
        self.press = None

    def on_move(self, co):
        self.cursor = co.copy()

    # ------------------------------------------------------------------ 算切點

    def _plan(self):
        """切點（照刀線的順序）和要連的成對切點。

        entries：[("v", 頂點, 位置) 或 ("e", 邊, 從 e.verts[0] 算的比例, 位置)]
        pairs：[(i, j)]，entries[i] 和 entries[j] 在同一個面上（切下去會連一條邊）
        """
        ctx = self.ctx
        rm, view, surf = ctx.rm, ctx.view, ctx.surface
        key = (rm.version, view.key(), tuple(tuple(round(x, 7) for x in p) for p in self.pts))
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1], self._cache[2]
        entries = []
        eps = surf.size * 1e-5  # 刀子的點貼在頂點上：那個頂點剛好在切面上（容許來回投影的誤差）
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

            # 被刀線切到的邊（兩端在切面兩側）
            cross = []
            for e in rm.bm.edges:
                if not e.link_faces:
                    continue
                d0, d1 = dist[e.verts[0]], dist[e.verts[1]]
                if abs(d0) <= eps or abs(d1) <= eps or (d0 > 0) == (d1 > 0):
                    continue
                cross.append(e)
            # 頂點：剛好在切面上，或在螢幕上離刀線很近（不到 VERT_SNAP_PX，也不到它最短那條邊的
            # VERT_SNAP_FRAC）→ 刀線直接經過它，它那幾條邊就不再另外切（不會留下細條或多出來的點）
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
                    continue  # 刀子的點剛好在頂點上：前後兩段都會切到它
                entries.append(it)

        def faces(it):
            return set(it[1].link_faces)

        pairs = []
        for i in range(len(entries) - 1):
            a, b = entries[i], entries[i + 1]
            if a[0] == "v" and b[0] == "v" and rm.bm.edges.get((a[1], b[1])) is not None:
                continue  # 兩個頂點本來就有邊連著
            if faces(a) & faces(b):
                pairs.append((i, i + 1))
        self._cache = (key, entries, pairs)
        return entries, pairs

    def cuts(self):
        """會切出幾條新邊。"""
        if len(self.pts) < 2:
            return 0
        return len(self._plan()[1])

    def apply(self):
        """照預覽切下去：回傳新加了幾條邊。"""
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
        # 1. 邊上的切點：同一條邊被切好幾次時，從 verts[0] 那頭依序切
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

        # 2. 成對的切點之間加邊（在它們共用的那個面上切開）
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

    # ------------------------------------------------------------------ 顯示

    def status(self):
        n = self.cuts()
        return (f"knife | {len(self.pts)} point(s), {n} cut(s) | RMB = add point (drag = line)"
                f" | Enter = cut, Esc = cancel")

    def draw(self, p):
        """3D：會切出來的新邊、切點。"""
        from .draw import COLOR_KNIFE
        if len(self.pts) < 2:
            return
        entries, pairs = self._plan()
        p.lines([x for i, j in pairs for x in (entries[i][-1], entries[j][-1])], COLOR_KNIFE, 3.0)
        p.points([entries[i][-1] for i in sorted({k for pr in pairs for k in pr})], COLOR_KNIFE, 7.0)

    def draw_2d(self, p):
        """2D：刀線（點過的實線、最後一段跟著游標的淡線）和刀子的點。"""
        from .draw import COLOR_KNIFE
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
