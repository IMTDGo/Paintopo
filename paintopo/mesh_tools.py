"""點模式和面模式共用的網格工具：拾取點 / 邊、Ctrl+Shift 標記刪除點線面。

  Ctrl+Shift 停在網格上      紅色標記點 / 邊 / 面（點 > 邊 > 面，游標在面中間才是面）
  Ctrl+Shift+左鍵拖曳        連續標記同一種，放開左鍵才刪；刪掉後留下的孤立邊和點一起清掉；
                             刪內部的邊 = 合併兩側的面
"""

import bmesh

PICK_PX = 14.0


def point_seg_2d(p, a, b):
    """點 p 到線段 ab 的距離，和最近點在線段上的位置 t（0–1）。"""
    ab = b - a
    L2 = ab.length_squared
    t = 0.0 if L2 <= 0 else max(0.0, min(1.0, (p - a).dot(ab) / L2))
    return (a + ab * t - p).length, t


class MeshPick:
    """需要 self.ctx（ToolContext）。"""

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

    # ------------------------------------------------------------------ Ctrl+Shift：標記刪除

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

    @staticmethod
    def _delete_begin(target, co):
        """按下 Ctrl+Shift+左鍵：開始一次標記（dict 交給 _mark / _apply_delete）。"""
        return {"kind": "delete", "what": target["what"] if target else None,
                "marked": [target["elem"]] if target else [],
                "seen": {target["elem"]} if target else set(), "last": co.copy()}

    def _mark(self, co, dr):
        """拖曳中把經過的點 / 邊 / 面加進標記（只標同一種）；滑鼠移動快時沿路補取樣。

        回傳游標現在指到的東西（給 hover 顯示）。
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
                # 沿著一圈邊拖過頂點時，那裡幾條邊交會、距離都差不多：只在邊的中段才標，不會標到交叉的邊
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
