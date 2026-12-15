"""Paintopo 核心演算法：只用 mathutils，不碰 bpy，方便單獨測試。

  折線工具（重取樣、平滑、切割、2D 相交）
  Stroke（導引線）
  Coons patch、沿法線投影、切向 Relax
  三次 Bezier 擬合（線模式）
"""

import itertools
import math

from mathutils import Vector
from mathutils.geometry import intersect_line_line_2d

_uid = itertools.count(1)


# ---------------------------------------------------------------------------
# 折線工具
# ---------------------------------------------------------------------------

def polyline_length(pts):
    return sum((pts[i + 1] - pts[i]).length for i in range(len(pts) - 1))


def cumulative(pts):
    cum = [0.0]
    for i in range(len(pts) - 1):
        cum.append(cum[-1] + (pts[i + 1] - pts[i]).length)
    return cum


def resample(pts, segments):
    """把折線重新取樣成 segments 段等弧長，回傳 segments + 1 個點。

    頭尾兩點原樣複製，相鄰 patch 共用同一條筆畫時角點才會完全一致。
    """
    segments = max(1, int(segments))
    if len(pts) < 2:
        return [pts[0].copy() for _ in range(segments + 1)]

    cum = cumulative(pts)
    total = cum[-1]
    if total <= 0.0:
        return [pts[0].copy() for _ in range(segments + 1)]

    out = [pts[0].copy()]
    j = 0
    for k in range(1, segments):
        target = total * k / segments
        while j < len(pts) - 2 and cum[j + 1] < target:
            j += 1
        seg = cum[j + 1] - cum[j]
        t = 0.0 if seg <= 0.0 else (target - cum[j]) / seg
        out.append(pts[j].lerp(pts[j + 1], t))
    out.append(pts[-1].copy())
    return out


def smooth(pts, iterations=3, factor=0.5):
    """一維 Laplacian 平滑，去掉手抖；頭尾固定。"""
    pts = [p.copy() for p in pts]
    for _ in range(iterations):
        new = [pts[0]]
        for i in range(1, len(pts) - 1):
            avg = (pts[i - 1] + pts[i + 1]) * 0.5
            new.append(pts[i].lerp(avg, factor))
        new.append(pts[-1])
        pts = new
    return pts


def point_at(pts, cum, dist):
    """沿折線走 dist 的位置。"""
    if dist <= 0.0:
        return pts[0].copy()
    for i in range(len(pts) - 1):
        if cum[i + 1] >= dist:
            seg = cum[i + 1] - cum[i]
            t = 0.0 if seg <= 0.0 else (dist - cum[i]) / seg
            return pts[i].lerp(pts[i + 1], t)
    return pts[-1].copy()


def start_direction(pts, dist):
    """從起點沿折線走 dist 之後的方向（用來判斷節點上各條線的夾角）。"""
    cum = cumulative(pts)
    d = min(dist, cum[-1])
    return point_at(pts, cum, max(d, 1e-9)) - pts[0]


def start_tangent(pts, dist):
    """起點的切線方向：二階單側差分 4·P(d) − P(2d) − 3·P(0)。

    只拿弦的方向的話，彎的線（小圓圈）在節點兩側各偏 d/(2r)，會被誤判成轉角；
    二階差分把曲率造成的誤差消掉，雜訊又比只看最前面一兩個點小。
    """
    cum = cumulative(pts)
    d = max(min(dist, cum[-1] * 0.5), 1e-9)
    t = point_at(pts, cum, d) * 4.0 - point_at(pts, cum, 2.0 * d) - pts[0] * 3.0
    if t.length < 1e-12:
        t = point_at(pts, cum, d) - pts[0]
    return t


def cut_polyline(pts, cuts):
    """在多個位置把折線切開。

    cuts: [(seg_index, frac, point)]，point 是切點的確切座標（兩段共用）。
    回傳 len(cuts) + 1 段折線。
    """
    cuts = sorted(cuts, key=lambda c: (c[0], c[1]))
    pieces = []
    cur = [pts[0].copy()]
    ci = 0
    for i in range(len(pts) - 1):
        while ci < len(cuts) and cuts[ci][0] == i:
            p = cuts[ci][2].copy()
            if (p - cur[-1]).length > 1e-12 or len(cur) == 1:
                cur.append(p)
            pieces.append(cur)
            cur = [p.copy()]
            ci += 1
        nxt = pts[i + 1]
        if (nxt - cur[-1]).length > 1e-12:
            cur.append(nxt.copy())
    pieces.append(cur)
    # 長度為 0 的片段（切點剛好落在頂點）補成兩點
    return [pc if len(pc) >= 2 else [pc[0].copy(), pc[0].copy()] for pc in pieces]


def closest_on_polyline_2d(pts2d, co):
    """回傳 (距離, seg_index, frac)；pts2d 裡的 None（看不到的點）會被跳過。"""
    best = (float("inf"), -1, 0.0)
    for i in range(len(pts2d) - 1):
        a, b = pts2d[i], pts2d[i + 1]
        if a is None or b is None:
            continue
        ab = b - a
        L2 = ab.length_squared
        t = 0.0 if L2 <= 0.0 else max(0.0, min(1.0, (co - a).dot(ab) / L2))
        d = (a + ab * t - co).length
        if d < best[0]:
            best = (d, i, t)
    return best


def segment_hits_2d(a2d, b2d):
    """兩條 2D 折線（可含 None）的所有交點：[(i, t, j, u)]。"""
    def bbox(pts):
        xs = [p.x for p in pts if p is not None]
        ys = [p.y for p in pts if p is not None]
        return (min(xs), min(ys), max(xs), max(ys)) if xs else None

    ba, bb = bbox(a2d), bbox(b2d)
    if ba is None or bb is None or ba[0] > bb[2] or bb[0] > ba[2] or ba[1] > bb[3] or bb[1] > ba[3]:
        return []
    out = []
    for i in range(len(a2d) - 1):
        p, q = a2d[i], a2d[i + 1]
        if p is None or q is None:
            continue
        pminx, pmaxx = min(p.x, q.x), max(p.x, q.x)
        pminy, pmaxy = min(p.y, q.y), max(p.y, q.y)
        if pmaxx < bb[0] or pminx > bb[2] or pmaxy < bb[1] or pminy > bb[3]:
            continue
        for j in range(len(b2d) - 1):
            r, s = b2d[j], b2d[j + 1]
            if r is None or s is None:
                continue
            if (max(r.x, s.x) < pminx or min(r.x, s.x) > pmaxx
                    or max(r.y, s.y) < pminy or min(r.y, s.y) > pmaxy):
                continue
            x = intersect_line_line_2d(p, q, r, s)
            if x is None:
                continue
            pq, rs = q - p, s - r
            t = 0.0 if pq.length_squared <= 0 else (x - p).dot(pq) / pq.length_squared
            u = 0.0 if rs.length_squared <= 0 else (x - r).dot(rs) / rs.length_squared
            out.append((i, max(0.0, min(1.0, t)), j, max(0.0, min(1.0, u))))
    return out


def signed_angle(a, b, n):
    """a 轉到 b 的角度（繞 n，逆時針為正），單位：度。"""
    a = a - n * a.dot(n)
    b = b - n * b.dot(n)
    if a.length < 1e-12 or b.length < 1e-12:
        return 0.0
    return math.degrees(math.atan2(a.cross(b).dot(n), a.dot(b)))


def tangent_basis(n):
    t1 = n.orthogonal().normalized()
    return t1, n.cross(t1).normalized()


# ---------------------------------------------------------------------------
# 導引線
# ---------------------------------------------------------------------------

class Stroke:
    """一條導引線：表面上的折線，兩端各接一個節點（可以是同一個：封閉線）。

    exact=True 表示這條線來自既有網格的邊界，點就是網格頂點，不能重取樣。
    key 用來快取預覽網格；內容改了就換新的 key。
    """

    __slots__ = ("points", "n0", "n1", "length", "exact", "key")

    def __init__(self, points, n0, n1, exact=False, key=None):
        self.points = points
        self.n0 = n0
        self.n1 = n1
        self.exact = exact
        self.length = polyline_length(points)
        self.key = key if key is not None else ("u", next(_uid))

    def touch(self):
        self.length = polyline_length(self.points)
        self.key = ("u", next(_uid))

    def copy(self):
        return Stroke([p.copy() for p in self.points], self.n0, self.n1, self.exact, self.key)


# ---------------------------------------------------------------------------
# 填 patch
# ---------------------------------------------------------------------------

def coons_grid(bottom, right, top, left):
    """雙線性 Coons patch（transfinite interpolation）。

    S(u,v) = (1-v)·C0(u) + v·C1(u) + (1-u)·D0(v) + u·D1(v)
             − [(1-u)(1-v)·P00 + u(1-v)·P10 + (1-u)v·P01 + uv·P11]

    bottom: P00→P10，top: P01→P11，left: P00→P01，right: P10→P11。
    回傳 grid[j][i]，j 是 v 方向（列），i 是 u 方向（欄）。
    """
    nu = len(bottom) - 1
    nv = len(left) - 1
    p00, p10 = bottom[0], bottom[-1]
    p01, p11 = top[0], top[-1]

    grid = []
    for j in range(nv + 1):
        v = j / nv
        row = []
        for i in range(nu + 1):
            u = i / nu
            if j == 0:
                row.append(bottom[i].copy())
            elif j == nv:
                row.append(top[i].copy())
            elif i == 0:
                row.append(left[j].copy())
            elif i == nu:
                row.append(right[j].copy())
            else:
                ruled = ((1 - v) * bottom[i] + v * top[i]
                         + (1 - u) * left[j] + u * right[j])
                corner = ((1 - u) * (1 - v) * p00 + u * (1 - v) * p10
                          + (1 - u) * v * p01 + u * v * p11)
                row.append(ruled - corner)
        grid.append(row)
    return grid


def project_grid_along_normals(grid, nearest, ray_cast):
    """把 Coons 內插出的內部點投到表面上。

    Coons 點可能埋在表面下很深（凹凸大的地方），直接找最近點容易跳到別的面，
    沿視線投影又會在斜面上讓整排點錯位、折疊。
    這裡把邊界點的表面法線也做一次 Coons 內插，得到每個內部點的「預期法線」，
    從表面外側沿這條法線往回打，拿第一個命中點；打不到才退回最近點。
    """
    nv = len(grid) - 1
    nu = len(grid[0]) - 1

    def normal_at(p):
        hit = nearest(p)
        return hit[1] if hit is not None else Vector((0.0, 0.0, 1.0))

    bottom = [normal_at(p) for p in grid[0]]
    top = [normal_at(p) for p in grid[nv]]
    left = [normal_at(row[0]) for row in grid]
    right = [normal_at(row[nu]) for row in grid]
    ngrid = coons_grid(bottom, right, top, left)

    for j in range(1, nv):
        for i in range(1, nu):
            p = grid[j][i]
            n = ngrid[j][i]
            if n.length < 1e-9:
                n = normal_at(p)
            n = n.normalized()
            near = nearest(p)
            depth = (near[0] - p).length if near is not None else 0.0
            reach = depth * 3.0 + 1e-4
            hit = ray_cast(p + n * reach, -n)
            if hit is not None and (hit[0] - p).length < reach * 1.5:
                grid[j][i] = hit[0]
            elif near is not None:
                grid[j][i] = near[0]
    return grid


# ---------------------------------------------------------------------------
# 三次 Bezier 擬合（Schneider 1990 的簡化版）
# ---------------------------------------------------------------------------

def bezier_point(seg, t):
    p0, p1, p2, p3 = seg
    mt = 1.0 - t
    return p0 * (mt * mt * mt) + p1 * (3 * mt * mt * t) + p2 * (3 * mt * t * t) + p3 * (t * t * t)


def sample_bezier(segs, per_segment=24):
    out = [segs[0][0].copy()]
    for seg in segs:
        for k in range(1, per_segment + 1):
            out.append(bezier_point(seg, k / per_segment))
    return out


def _chord_params(pts):
    cum = cumulative(pts)
    total = cum[-1] or 1.0
    return [c / total for c in cum]


def _fit_one(pts, u, t1, t2):
    """固定兩端切線方向，最小平方求兩個 handle 長度。"""
    p0, p3 = pts[0], pts[-1]
    c00 = c01 = c11 = x0 = x1 = 0.0
    for p, t in zip(pts, u):
        mt = 1.0 - t
        b0, b1, b2, b3 = mt ** 3, 3 * mt * mt * t, 3 * mt * t * t, t ** 3
        a1, a2 = t1 * b1, t2 * b2
        c00 += a1.dot(a1)
        c01 += a1.dot(a2)
        c11 += a2.dot(a2)
        tmp = p - (p0 * (b0 + b1) + p3 * (b2 + b3))
        x0 += a1.dot(tmp)
        x1 += a2.dot(tmp)
    det = c00 * c11 - c01 * c01
    chord = (p3 - p0).length
    if abs(det) > 1e-12:
        al = (x0 * c11 - x1 * c01) / det
        ar = (c00 * x1 - c01 * x0) / det
    else:
        al = ar = chord / 3.0
    if al < chord * 1e-3 or ar < chord * 1e-3:
        al = ar = chord / 3.0
    return (p0.copy(), p0 + t1 * al, p3 + t2 * ar, p3.copy())


def fit_bezier(pts, tolerance, max_depth=6):
    """把折線擬合成數段三次 Bezier：[(p0, h0, h1, p1), ...]。"""
    if len(pts) < 2:
        return [(pts[0].copy(),) * 4]

    def tangent(a, b):
        d = b - a
        return d.normalized() if d.length > 1e-12 else Vector((1.0, 0.0, 0.0))

    k = min(3, len(pts) - 1)
    t1 = tangent(pts[0], pts[k])
    t2 = tangent(pts[-1], pts[-1 - k])

    def fit(sub, ta, tb, depth):
        if len(sub) <= 3:
            d = (sub[-1] - sub[0]).length / 3.0
            return [(sub[0].copy(), sub[0] + ta * d, sub[-1] + tb * d, sub[-1].copy())]
        u = _chord_params(sub)
        seg = _fit_one(sub, u, ta, tb)
        worst, split = 0.0, len(sub) // 2
        for i in range(1, len(sub) - 1):
            e = (bezier_point(seg, u[i]) - sub[i]).length
            if e > worst:
                worst, split = e, i
        if worst <= tolerance or depth >= max_depth:
            return [seg]
        split = max(2, min(len(sub) - 3, split))
        tc = tangent(sub[split + 1], sub[split - 1])
        return fit(sub[:split + 1], ta, tc, depth + 1) + fit(sub[split:], -tc, tb, depth + 1)

    return fit(pts, t1, t2, 0)
