"""View slice (Alt+LMB drag in Point mode and Face mode): cuts through the high-poly along the drawn line, in the
direction the camera looks, and grows a ring of faces where the cut goes.

Draw a line a→b; the cutting plane = the plane holding the two view rays through a and b (perspective: a fan
through the eye; orthographic: along the view direction).
  - The cutting plane meets the high-poly in a full loop (round the back and closed again); where the high-poly has
    an opening it is an open piece that ends at the opening
  - Only the loops the line passes over get a ring: whichever loop the visible high-poly under the line lies on;
    when the line is drawn across several separate parts (several pillars), each gets its own ring
  - Each loop gets points at equal spacing set by the density (quad size), pushed half a quad along the surface to
    either side of the cut → one row of square quads with the cut running down the middle of the row;
    the existing mesh is not touched
"""

import blf
import numpy as np
from mathutils import Vector

from .draw import COLOR_HOVER, COLOR_LOOP

MIN_POINTS = 3


class SlicePlan:
    """The result worked out before release: the preview and the actual build use the same one."""

    __slots__ = ("origin", "normal", "loops", "points", "segments")

    def __init__(self, origin, normal):
        self.origin = origin
        self.normal = normal
        # [(points on one side of the cut [Vector], points on the other side [Vector], closed)], world space,
        # matched one to one
        self.loops = []
        self.points = []      # preview: all points
        self.segments = []    # preview: all edges (pairs of world-space points)

    @property
    def faces(self):
        return sum(len(a) if closed else len(a) - 1 for a, _b, closed in self.loops)

    @property
    def count(self):
        return len(self.points)


def plane_from_line(view, a, b):
    """Screen line a→b → cutting plane (point, normal) in world space; None when a and b are too close."""
    if (b - a).length < 1.0:
        return None
    oa, da = view.ray(a)
    ob, db = view.ray(b)
    da, db = da.normalized(), db.normalized()
    n = ((ob + db) - (oa + da)).cross(da)
    if n.length < 1e-12:
        return None
    return oa.copy(), n.normalized()


def sections(surface, origin, normal):
    """Intersection of the cutting plane with the high-poly: [(np.ndarray (k, 3) in world space, closed)].

    A triangle with vertices on both sides of the plane has exactly two edges cut; adjacent triangles share a cut
    edge, and chaining them gives the intersection line.
    """
    V, T = surface.tri_arrays()
    if len(T) == 0:
        return []
    mw = np.array(surface.mw, dtype=np.float64)
    m3, tr = mw[:3, :3], mw[:3, 3]
    n_l = m3.T @ np.array(normal, dtype=np.float64)   # cutting plane converted to local space
    o_l = np.array(surface.imw @ origin, dtype=np.float64)
    d = (V - o_l) @ n_l
    d[np.abs(d) < 1e-12] = 1e-12                      # vertices exactly on the plane count as the positive side
    side = d > 0.0
    st = side[T]
    hit = st.any(axis=1) & ~st.all(axis=1)
    if not hit.any():
        return []
    tc = T[hit]
    sc = st[hit]
    nv = np.int64(len(V))
    ea = np.stack((tc[:, 0], tc[:, 1], tc[:, 2]), axis=1).astype(np.int64)
    eb = np.stack((tc[:, 1], tc[:, 2], tc[:, 0]), axis=1).astype(np.int64)
    cross = np.stack((sc[:, 0] != sc[:, 1], sc[:, 1] != sc[:, 2], sc[:, 2] != sc[:, 0]), axis=1)
    keys = np.minimum(ea, eb) * nv + np.maximum(ea, eb)
    kc = keys[cross].reshape(-1, 2)                    # exactly two per triangle
    uniq, inv = np.unique(kc, return_inverse=True)
    inv = inv.reshape(-1, 2)
    i, j = uniq // nv, uniq % nv
    t = d[i] / (d[i] - d[j])
    pts = V[i] + (V[j] - V[i]) * t[:, None]
    pts = pts @ m3.T + tr                              # world space

    # Chain them: every cut edge joins two triangles (openings / non-manifold places are the exception)
    pairs = inv.tolist()
    adj = [[] for _ in range(len(uniq))]
    for r, (e1, e2) in enumerate(pairs):
        adj[e1].append(r)
        adj[e2].append(r)
    used = bytearray(len(pairs))

    def step(e_cur):
        for q in adj[e_cur]:
            if not used[q]:
                used[q] = 1
                a, b = pairs[q]
                return b if a == e_cur else a
        return None

    out = []
    for r0 in range(len(pairs)):
        if used[r0]:
            continue
        used[r0] = 1
        e_start, e_cur = pairs[r0]
        chain = [e_start, e_cur]
        closed = False
        while True:
            e_next = step(e_cur)
            if e_next is None:
                break
            if e_next == e_start:
                closed = True
                break
            chain.append(e_next)
            e_cur = e_next
        if not closed:
            back = []
            e_cur = e_start
            while True:
                e_next = step(e_cur)
                if e_next is None:
                    break
                back.append(e_next)
                e_cur = e_next
            chain = back[::-1] + chain
        out.append((pts[chain], closed))
    return out


def _seg_dist(p, A, B):
    """Distance from point p to every segment A→B, and the parameter t."""
    ab = B - A
    L2 = np.einsum("ij,ij->i", ab, ab)
    t = np.clip(np.einsum("ij,ij->i", p - A, ab) / np.maximum(L2, 1e-30), 0.0, 1.0)
    q = A + ab * t[:, None]
    return np.linalg.norm(q - p, axis=1), t


def _resample(P, closed, step, start):
    """Place points at equal arc length: a closed loop gets N of them, starting at start (an arc length); an open
    one gets N+1, from end to end.
    """
    Q = np.vstack((P, P[:1])) if closed else P
    seg = np.linalg.norm(np.diff(Q, axis=0), axis=1)
    cum = np.concatenate(([0.0], np.cumsum(seg)))
    L = cum[-1]
    if L <= 1e-12:
        return []
    if closed:
        n = max(MIN_POINTS, int(round(L / step)))
        s = (start + np.arange(n) * (L / n)) % L
    else:
        n = max(1, int(round(L / step)))
        s = np.arange(n + 1) * (L / n)
    xyz = np.stack([np.interp(s, cum, Q[:, k]) for k in range(3)], axis=1)
    return [Vector(x) for x in xyz]


def plan(surface, origin, normal, picks, step):
    """picks: where the line hits the high-poly (world space); they decide which loops get a ring. Returns None when
    there is nothing to put a ring on.
    """
    if not picks or step <= 0.0:
        return None
    secs = sections(surface, origin, normal)
    if not secs:
        return None
    A, B, owner, starts = [], [], [], []
    for k, (P, closed) in enumerate(secs):
        if len(P) < 2:
            continue
        Q = np.vstack((P, P[:1])) if closed else P
        A.append(Q[:-1])
        B.append(Q[1:])
        owner.append(np.full(len(Q) - 1, k))
        starts.append(np.concatenate(([0.0], np.cumsum(np.linalg.norm(np.diff(Q, axis=0), axis=1))))[:-1])
    if not A:
        return None
    A, B, owner, starts = np.vstack(A), np.vstack(B), np.concatenate(owner), np.concatenate(starts)
    tol = surface.size * 1e-3
    chosen = {}  # which loop -> where the line first passes it (arc length); points are placed starting there
    for h in picks:
        dist, t = _seg_dist(np.array(h, dtype=np.float64), A, B)
        i = int(np.argmin(dist))
        if dist[i] > tol:
            continue
        k = int(owner[i])
        if k not in chosen:
            chosen[k] = starts[i] + t[i] * np.linalg.norm(B[i] - A[i])
    if not chosen:
        return None
    pl = SlicePlan(origin, normal)
    for k, s0 in chosen.items():
        P, closed = secs[k]
        mid = _resample(P, closed, step, s0)
        if len(mid) < 2:
            continue
        band = _band(surface, mid, closed, normal, step * 0.5)
        if band is None:
            continue
        A, B = band
        pl.loops.append((A, B, closed))
        pl.points.extend(A)
        pl.points.extend(B)
        m = len(A) if closed else len(A) - 1
        for i in range(m):
            j = (i + 1) % len(A)
            pl.segments.extend((A[i], A[j], B[i], B[j]))
        for i in range(len(A)):
            pl.segments.extend((A[i], B[i]))
    return pl if pl.loops else None


def _band(surface, mid, closed, normal, half):
    """Push the cut points mid by half along the surface to each side: returns the points of both sides (A, B).

    Push direction = surface normal × direction of the cut (on the surface, perpendicular to the cut), always
    turned toward the side of the cutting plane's normal (A).
    """
    n = len(mid)
    A, B = [], []
    prev = None
    for i in range(n):
        if closed:
            T = mid[(i + 1) % n] - mid[i - 1]
        else:
            T = mid[min(i + 1, n - 1)] - mid[max(i - 1, 0)]
        hit = surface.nearest(mid[i])
        if hit is None or T.length < 1e-12:
            return None
        N = hit[1]
        side = N.cross(T)
        if side.length < 1e-12:
            side = normal.copy()
        side.normalize()
        d = side.dot(normal)
        if abs(d) > 0.2 or prev is None:
            if d < 0:
                side.negate()
        elif side.dot(prev) < 0:
            side.negate()
        prev = side
        for out, sgn in ((A, 1.0), (B, -1.0)):
            q = surface.project(mid[i] + side * (half * sgn), N)
            out.append(q[0] if q is not None else mid[i] + side * (half * sgn))
    return A, B


def apply(rm, pl, surface):
    """Create the points of both sides and the row of quads between them (one row per loop). Returns the number of
    faces added.
    """
    n = 0
    for A, B, closed in pl.loops:
        va = [rm.new_vert(p) for p in A]
        vb = [rm.new_vert(p) for p in B]
        m = len(va) if closed else len(va) - 1
        for i in range(m):
            j = (i + 1) % len(va)
            if rm.make_face([va[i], va[j], vb[j], vb[i]], surface) is not None:
                n += 1
    rm.changed()
    return n


# ---------------------------------------------------------------------------
# Drag gesture (shared by Point mode and Face mode): Alt+LMB press → drag → release builds; the wheel changes
# the density; Esc / RMB cancels
# The state is kept in one dict: {"kind": "slice", "a", "b", "plan", "plane", "front", "back", "front_pts"}
# ---------------------------------------------------------------------------

SLICE_MIN_PX = 8.0     # a drag shorter than this does not cut


def gesture_begin(co):
    return {"kind": "slice", "a": co.copy(), "b": co.copy(), "plan": None, "plane": None}


def gesture_update(ctx, dr, scale, co=None):
    """Cursor moved to co (None = just recompute, e.g. the wheel changed the density). scale: quad size multiplier."""
    if co is not None:
        dr["b"] = co.copy()
    a, b = dr["a"], dr["b"]
    if (b - a).length < ctx.view.px(SLICE_MIN_PX):
        dr["plan"] = dr["plane"] = None
        return
    dr["plane"] = plane_from_line(ctx.view, a, b)
    if dr["plane"] is None:
        dr["plan"] = None
        return
    # Where the line hits the high-poly: decides which loops get a ring
    n = max(2, int((b - a).length / ctx.view.px(4.0)) + 1)
    picks = []
    for k in range(n + 1):
        hit = ctx.view.hit(ctx.surface, a.lerp(b, k / n))
        if hit is not None:
            picks.append(hit[0])
    dr["plan"] = plan(ctx.surface, dr["plane"][0], dr["plane"][1], picks, ctx.quad_size * scale)
    pl = dr["plan"]
    if pl is None:
        return
    # Edges on the back (hidden behind the high-poly) are drawn fainter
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


def gesture_wheel(scale, up):
    """Wheel: point spacing (up = denser). Returns the new multiplier."""
    return min(8.0, max(0.125, scale * (0.85 if up else 1 / 0.85)))


def gesture_status(ctx, dr, scale):
    pl = dr["plan"]
    if pl is None:
        return "slice | draw a line across the model | Esc to cancel"
    rings = f"{len(pl.loops)} rings" if len(pl.loops) > 1 else "1 ring"
    return (f"slice | {rings}, {pl.faces} faces | quad size {ctx.quad_size * scale:.3g} (wheel)"
            f" | release to add, Esc to cancel")


def gesture_draw(p, dr):
    """3D: yellow lines = the ring of faces to grow (fainter on the back of the model); white dots = the points."""
    if dr["plan"] is None:
        return
    p.lines(dr.get("back", []), (COLOR_LOOP[0], COLOR_LOOP[1], COLOR_LOOP[2], 0.3), 2.0)
    p.lines(dr.get("front", []), COLOR_LOOP, 3.0)
    p.points(dr.get("front_pts", []), COLOR_HOVER, 6.0)


def gesture_draw_2d(p, ctx, dr):
    """2D: the drawn line (white), its faint extensions on both sides = where the cutting plane lies on screen, and
    the face count next to the cursor.
    """
    a, b = dr["a"], dr["b"]
    if (b - a).length >= 1.0:
        d = (b - a).normalized() * (ctx.view.region.width + ctx.view.region.height)
        p.lines([a - d, a, b, b + d], (1.0, 1.0, 1.0, 0.25), 1.0)
    p.lines([a, b], (1.0, 1.0, 1.0, 0.95), 2.0)
    p.points([a, b], (1.0, 1.0, 1.0, 0.95), 6.0)
    _draw_badge(p, ctx, dr)


def _draw_badge(p, ctx, dr):
    """Show, in large type next to the cursor, how many faces the ring has (easy to see while using the wheel)."""
    pl = dr["plan"]
    if pl is None:
        return
    sc = ctx.view.scale
    region = ctx.view.region
    num = str(pl.faces)
    label = "faces" if len(pl.loops) == 1 else f"faces, {len(pl.loops)} rings"
    tip = "wheel: more / fewer"
    try:
        blf.size(0, 26.0 * sc)
        nw, _nh = blf.dimensions(0, num)
        blf.size(0, 12.0 * sc)
        lw = blf.dimensions(0, label)[0]
        blf.size(0, 10.0 * sc)
        tw = blf.dimensions(0, tip)[0]
    except Exception:
        return
    pad = 8.0 * sc
    w = max(nw + 6.0 * sc + lw, tw) + 2 * pad
    h = 26.0 * sc + 14.0 * sc + 2 * pad
    b = dr["b"]
    x0 = min(max(b.x + 22.0 * sc, 4.0 * sc), region.width - w - 4.0 * sc)
    y0 = min(max(b.y + 14.0 * sc, 4.0 * sc), region.height - h - 4.0 * sc)
    x1, y1 = x0 + w, y0 + h
    p.rect(x0, y0, x1, y1, (0.06, 0.06, 0.06, 0.88))
    p.lines([(x0, y0), (x1, y0), (x1, y0), (x1, y1), (x1, y1), (x0, y1), (x0, y1), (x0, y0)],
            COLOR_LOOP, 1.5)
    ty = y1 - pad - 20.0 * sc
    blf.size(0, 26.0 * sc)
    blf.color(0, *COLOR_LOOP)
    blf.position(0, x0 + pad, ty, 0)
    blf.draw(0, num)
    blf.size(0, 12.0 * sc)
    blf.color(0, 1.0, 1.0, 1.0, 0.95)
    blf.position(0, x0 + pad + nw + 6.0 * sc, ty, 0)
    blf.draw(0, label)
    blf.size(0, 10.0 * sc)
    blf.color(0, 0.7, 0.7, 0.7, 1.0)
    blf.position(0, x0 + pad, y0 + pad, 0)
    blf.draw(0, tip)
