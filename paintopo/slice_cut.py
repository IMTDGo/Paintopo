"""點模式的視角切片（Alt+左鍵拖曳）：沿著畫的那條線、朝攝影機看的方向切過高模，在下刀的地方長一圈面。

畫一條線 a→b，切面 = 包含 a、b 兩條視線的平面（透視：過眼睛的扇形；正交：沿著看的方向）。
  - 切面和高模的交線一整圈（繞到背面接回來）；高模有開口的話是一段，到開口為止
  - 只圍線經過的那幾圈：線底下看得到的高模在哪一圈上就圍哪一圈；
    好幾個獨立的部分（好幾根柱子）線都畫過的話，各自一圈
  - 每圈照密度（quad 大小）等距取點，沿著表面往切口兩側各推半個 quad → 一排正方形的 quad，切口在這排面的正中間；
    不動既有的網格
"""

import numpy as np
from mathutils import Vector

MIN_POINTS = 3


class SlicePlan:
    """放開前先算好的結果：預覽和實際建立用同一份。"""

    __slots__ = ("origin", "normal", "loops", "points", "segments")

    def __init__(self, origin, normal):
        self.origin = origin
        self.normal = normal
        self.loops = []       # [(切口這側的點 [Vector], 另一側的點 [Vector], 封閉)]，世界座標，一一對應
        self.points = []      # 預覽：所有點
        self.segments = []    # 預覽：所有邊（成對的世界座標）

    @property
    def faces(self):
        return sum(len(a) if closed else len(a) - 1 for a, _b, closed in self.loops)

    @property
    def count(self):
        return len(self.points)


def plane_from_line(view, a, b):
    """螢幕上的線 a→b → 切面 (點, 法線)，世界座標；a、b 太近時 None。"""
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
    """切面和高模的交線：[(np.ndarray (k, 3) 世界座標, 封閉)]。

    三角形的頂點分在切面兩側時，剛好有兩條邊被切到；相鄰的三角形共用被切到的邊，串起來就是交線。
    """
    V, T = surface.tri_arrays()
    if len(T) == 0:
        return []
    mw = np.array(surface.mw, dtype=np.float64)
    m3, tr = mw[:3, :3], mw[:3, 3]
    n_l = m3.T @ np.array(normal, dtype=np.float64)   # 切面轉進局部座標
    o_l = np.array(surface.imw @ origin, dtype=np.float64)
    d = (V - o_l) @ n_l
    d[np.abs(d) < 1e-12] = 1e-12                      # 剛好在切面上的頂點當成正側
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
    kc = keys[cross].reshape(-1, 2)                    # 每個三角形剛好兩條
    uniq, inv = np.unique(kc, return_inverse=True)
    inv = inv.reshape(-1, 2)
    i, j = uniq // nv, uniq % nv
    t = d[i] / (d[i] - d[j])
    pts = V[i] + (V[j] - V[i]) * t[:, None]
    pts = pts @ m3.T + tr                              # 世界座標

    # 串起來：每條被切到的邊連著兩個三角形（開口 / 非流形的地方例外）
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
    """點 p 到每段 A→B 的距離和參數 t。"""
    ab = B - A
    L2 = np.einsum("ij,ij->i", ab, ab)
    t = np.clip(np.einsum("ij,ij->i", p - A, ab) / np.maximum(L2, 1e-30), 0.0, 1.0)
    q = A + ab * t[:, None]
    return np.linalg.norm(q - p, axis=1), t


def _resample(P, closed, step, start):
    """等弧長放點：封閉的從 start（弧長）開始一圈 N 個；開放的頭到尾 N+1 個。"""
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
    """picks：線底下打到高模的點（世界座標），決定圍哪幾圈。沒有可圍的回傳 None。"""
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
    chosen = {}  # 哪一圈 -> 線第一次經過的位置（弧長），從那裡開始放點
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
    """切口上的點 mid 沿著表面往兩側各推 half：回傳兩側的點 (A, B)。

    推的方向 = 表面法線 × 切口的走向（在表面上、垂直於切口），統一朝切面法線那一側（A）。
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
    """建立兩側的點和中間那排 quad（每圈各自一排）。回傳新增的面數。"""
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
