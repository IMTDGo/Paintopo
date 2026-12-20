"""Quad fill patterns for closed areas, and the integer solve that decides the segment counts.

A closed area with any number of corners is split into a few regular grids (Coons patches):

  4 corners           the whole area is one grid, opposite sides have the same segment count
  3, 5, 6… corners    midpoint subdivision: a center point + one spoke per side, split into N quad patches
                      segment count of side i = s(i-1) + s(i+1) (s is the spoke segment count)
  2 corners           each of the two sides gets one virtual corner, making 4 corners
  1 corner            3 virtual corners are added
  0 corners (circle)  4 virtual corners + inner square + outer ring (avoids 180° grid corners on the circumference)

All segment counts (strokes, spokes, virtual corner positions) go into one integer problem together:
  minimize Σ w·(x − ideal)², subject to the linear equalities above.
Greedy rounding: "first solve the continuous least squares, fix the variable closest to an integer, then solve again".
"""

import bisect
import math

import numpy as np
from mathutils import Vector

from . import core


# ---------------------------------------------------------------------------
# Integer solve
# ---------------------------------------------------------------------------

def _solve_lambda(M, r):
    """Minimum-norm solution of (A W⁻¹ Aᵀ) λ = r. M is symmetric positive semi-definite and may be singular
    (equalities that repeat each other).

    np.linalg.pinv is not used: it goes through the general SVD (gesdd), which throws "SVD did not converge" when
    the matrix is a bit larger and singular, and it is slow. For a symmetric matrix eigh is used, and very small
    eigenvalues are treated as 0.
    If it really cannot be computed, return 0 (the same as using the ideal values directly) instead of stopping
    the whole tool.
    """
    if not (np.all(np.isfinite(M)) and np.all(np.isfinite(r))):
        return np.zeros(len(r))
    # numpy's LAPACK errors are not always LinAlgError (sometimes ValueError / SystemError): catch them all
    try:
        w, V = np.linalg.eigh(M)
        cut = 1e-9 * max(1.0, float(np.abs(w).max()))
        keep = np.abs(w) > cut
        inv = np.zeros_like(w)
        inv[keep] = 1.0 / w[keep]
        lam = V @ (inv * (V.T @ r))
        if np.all(np.isfinite(lam)):
            return lam
    except Exception:
        pass
    try:
        lam = np.linalg.lstsq(M, r, rcond=1e-9)[0]
        if np.all(np.isfinite(lam)):
            return lam
    except Exception:
        pass
    return np.zeros(len(r))


class IntProblem:
    def __init__(self):
        self.ideal = {}
        self.weight = {}
        self.fixed = {}
        self.lo = {}
        self.rows = []

    def var(self, key, ideal, weight=1.0, fixed=None, lo=1):
        """lo: lower bound (a segment count is at least 1); None = no bound (e.g. the number of 3→1 transition
        units, which may be 0 or negative).
        """
        ideal = float(ideal)
        if not math.isfinite(ideal):
            ideal = float(lo) if lo is not None else 0.0
        self.ideal[key] = max(float(lo), ideal) if lo is not None else ideal
        self.weight[key] = weight
        self.lo[key] = lo
        if fixed is not None:
            self.fixed[key] = int(fixed)

    def _clamp(self, k, v):
        lo = self.lo[k]
        return v if lo is None else max(lo, v)

    def eq(self, coefs):
        """sum(coef * var) == 0"""
        row = {}
        for k, c in coefs:
            row[k] = row.get(k, 0) + c
        self.rows.append({k: c for k, c in row.items() if c})
        return len(self.rows) - 1

    # ---------------------------------------------------------------- Grouping

    def _groups(self, rows, free):
        """The groups that rows (equality indices) form when linked through the free variables only: [(rows, vars)],
        with vars kept in the order of free.

        Two groups with no shared variable do not affect each other: the least-squares solve and the rounding
        can be done separately, and the result is the same as doing them together.
        """
        parent = {k: k for k in free}

        def find(k):
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        live = []
        for r in rows:
            ks = [k for k in self.rows[r] if k in parent]
            if not ks:
                continue
            live.append((r, ks[0]))
            a = find(ks[0])
            for k in ks[1:]:
                b = find(k)
                if b != a:
                    parent[b] = a
        groups = {}
        for r, k in live:
            groups.setdefault(find(k), ([], []))[0].append(r)
        for k in free:
            g = groups.get(find(k))
            if g is not None:
                g[1].append(k)
        return list(groups.values())

    # ---------------------------------------------------------------- Continuous solution + rounding

    def _ls(self, rows, free, values):
        """Continuous least-squares solution of the free variables (the others come from values): {variable: value}."""
        col = {k: i for i, k in enumerate(free)}
        A = np.zeros((len(rows), len(free)))
        b = np.zeros(len(rows))
        for i, r in enumerate(rows):
            for k, c in self.rows[r].items():
                j = col.get(k)
                if j is None:
                    b[i] -= c * values[k]
                else:
                    A[i, j] += c
        t = np.array([self.ideal[k] for k in free])
        winv = np.array([1.0 / self.weight[k] for k in free])
        lam = _solve_lambda((A * winv) @ A.T, A @ t - b)
        x = t - winv * (A.T @ lam)
        return dict(zip(free, x.tolist()))

    def _greedy(self, rows, free, values):
        """Round one variable at a time: each time, solve the continuous least squares again and fix the variable
        closest to an integer (written into values).

        Once a variable is fixed, the remaining ones often fall apart into unrelated groups: each group is
        solved separately, with much smaller matrices.
        """
        stack = self._groups(rows, [k for k in free if k not in values])
        while stack:
            grows, gfree = stack.pop()
            while gfree:
                x = self._ls(grows, gfree, values)
                # The continuous solution does not know about "at least 1 segment": first fix the variables that fell
                # below their lower bound (the furthest below first) to that bound and solve again;
                # otherwise they only get clamped back to 1 in the final rounding and the equalities break (e.g. a
                # triangle sitting on a 2-segment mesh edge: both spokes have to be 1)
                low = [k for k in gfree if self.lo[k] is not None and x[k] < self.lo[k] - 1e-6]
                if low:
                    k = min(low, key=lambda k: x[k] - self.lo[k])
                    values[k] = self.lo[k]
                else:
                    def cost(k):
                        r = self._clamp(k, round(x[k]))
                        return (abs(x[k] - r), -self.ideal[k])

                    k = min(gfree, key=cost)
                    values[k] = self._clamp(k, int(round(x[k])))
                gfree = [f for f in gfree if f != k]
                if not gfree:
                    break
                parts = self._groups(grows, gfree)
                if len(parts) != 1:
                    stack.extend(parts)
                    break
                grows, gfree = parts[0]
        return {r for r in rows if sum(c * values[k] for k, c in self.rows[r].items()) != 0}

    def _cost(self, values, keys):
        return sum(self.weight[k] * (values[k] - self.ideal[k]) ** 2 for k in keys)

    def _solve_group(self, rows, free, max_trials, per_round):
        """Solution of one group: (values of the free variables, equalities that could not be solved).

        Rounding one at a time never goes back, so it can get stuck where no integer solution exists. The most
        common case is parity: an area filled with quads always has an even segment count around its outline;
        e.g. a circle drawn in one stroke with an ideal count of 10.8 has no solution once that is rounded to 11.
        So when some equalities cannot be solved, try ±1 on the variables in those equalities (closest to the
        ideal value first) and solve again.
        Each round tries at most per_round candidates and keeps the one with the fewest unsolved equalities and
        the segment counts closest to the ideal ones; at most max_trials tries in total.
        """
        base = {k: v for r in rows for k, v in ((k, self.fixed.get(k)) for k in self.rows[r]) if v is not None}
        pos = {k: i for i, k in enumerate(free)}
        values = dict(base)
        bad = self._greedy(rows, free, values)
        extra = {}
        trials = 0
        while bad and trials < max_trials:
            cands = set()
            for i in bad:
                for k in self.rows[i]:
                    if k not in pos or k in extra:
                        continue
                    for d in (1, -1):
                        if self.lo[k] is None or values[k] + d >= self.lo[k]:
                            cands.add((abs(values[k] + d - self.ideal[k]), pos[k], values[k] + d))
            best = None
            for _c, i, v in sorted(cands)[:per_round]:
                if trials >= max_trials:
                    break
                trials += 1
                trial = dict(extra)
                trial[free[i]] = v
                v2 = dict(base)
                v2.update(trial)
                b2 = self._greedy(rows, free, v2)
                if len(b2) < len(bad):
                    score = (len(b2), self._cost(v2, free))
                    if best is None or score < best[0]:
                        best = (score, trial, v2, b2)
            if best is None:
                break
            _score, extra, values, bad = best
        return [values[k] for k in free], bad

    def solve(self, max_trials=24, per_round=8, cache=None):
        """Returns (values, indices of the equalities that could not be solved).

        The equalities are split by shared variables into unrelated groups, each solved separately (the retries
        after a failure also touch that one group only).
        cache (dict): the last solution of the same group problem (same ideal values, weights and equalities), so
        areas that were not touched on screen are not computed again.
        """
        values = dict(self.fixed)
        used = {k for r in self.rows for k in r}
        free = []
        for k in self.ideal:
            if k in values:
                continue
            if k in used:
                free.append(k)
            else:
                values[k] = self._clamp(k, round(self.ideal[k]))
        bad = set()
        for r, row in enumerate(self.rows):  # equalities with fixed variables only: solvable or not is already decided
            if all(k in self.fixed for k in row) and sum(c * self.fixed[k] for k, c in row.items()) != 0:
                bad.add(r)
        for rows, gfree in self._groups(range(len(self.rows)), free):
            key = None
            if cache is not None:
                pos = {k: i for i, k in enumerate(gfree)}
                key = (max_trials, per_round,
                       tuple(self.ideal[k] for k in gfree), tuple(self.weight[k] for k in gfree),
                       tuple(self.lo[k] for k in gfree),
                       tuple((tuple((pos[k], c) for k, c in self.rows[r].items() if k in pos),
                              sum(c * self.fixed[k] for k, c in self.rows[r].items() if k not in pos))
                             for r in rows))
                hit = cache.get(key)
            if key is not None and hit is not None:
                vals, local_bad = hit
                gbad = {rows[i] for i in local_bad}
            else:
                vals, gbad = self._solve_group(rows, gfree, max_trials, per_round)
                if key is not None:
                    at = {r: i for i, r in enumerate(rows)}
                    cache[key] = (vals, tuple(sorted(at[r] for r in gbad)))
            values.update(zip(gfree, vals))
            bad |= gbad
        return values, bad


# ---------------------------------------------------------------------------
# Small mesh used for the preview / for writing out
# ---------------------------------------------------------------------------

class PatchMesh:
    """Quad mesh of several grids; points on a shared side have identical coordinates and are merged by coordinate."""

    def __init__(self):
        self.verts = []
        self.faces = []
        self._index = {}

    def _vid(self, p):
        key = (round(p.x, 7), round(p.y, 7), round(p.z, 7))
        i = self._index.get(key)
        if i is None:
            i = len(self.verts)
            self._index[key] = i
            self.verts.append(p.copy())
        return i

    def add_grid(self, grid):
        idx = [[self._vid(p) for p in row] for row in grid]
        for j in range(len(grid) - 1):
            for i in range(len(grid[0]) - 1):
                q = (idx[j][i], idx[j][i + 1], idx[j + 1][i + 1], idx[j + 1][i])
                if len(set(q)) == 4:
                    self.faces.append(q)
        return self

    def edges(self):
        out = set()
        for f in self.faces:
            for k in range(4):
                a, b = f[k], f[(k + 1) % 4]
                out.add((a, b) if a < b else (b, a))
        return out

    def boundary_verts(self):
        count = {}
        for f in self.faces:
            for k in range(4):
                a, b = f[k], f[(k + 1) % 4]
                e = (a, b) if a < b else (b, a)
                count[e] = count.get(e, 0) + 1
        out = set()
        for (a, b), c in count.items():
            if c == 1:
                out.update((a, b))
        return out

    def relax(self, nearest, iterations=10, factor=0.5):
        """Tangential Laplacian smoothing, the border stays put; every step is projected back onto the surface."""
        if iterations <= 0:
            return self
        nbr = {}
        for a, b in self.edges():
            nbr.setdefault(a, []).append(b)
            nbr.setdefault(b, []).append(a)
        fixed = self.boundary_verts()
        inner = [i for i in nbr if i not in fixed]
        normals = {}
        for i in inner:
            hit = nearest(self.verts[i])
            normals[i] = hit[1] if hit is not None else None
        for _ in range(iterations):
            moved = {}
            for i in inner:
                p = self.verts[i]
                ns = nbr[i]
                avg = sum((self.verts[k] for k in ns), Vector()) / len(ns)
                d = (avg - p) * factor
                n = normals.get(i)
                if n is not None:
                    d -= n * d.dot(n)
                moved[i] = p + d
            for i, p in moved.items():
                hit = nearest(p)
                if hit is not None:
                    self.verts[i], normals[i] = hit[0], hit[1]
                else:
                    self.verts[i] = p
        return self

    def center(self):
        return sum(self.verts, Vector()) / max(1, len(self.verts))


# ---------------------------------------------------------------------------
# The fill patterns: border points in (already sampled to the segment counts), a PatchMesh out
# ---------------------------------------------------------------------------

def _grid(surface, bottom, right, top, left):
    g = core.coons_grid(bottom, right, top, left)
    return core.project_grid_along_normals(g, surface.nearest, surface.ray_cast)


def fill_quad(surface, sides, relax=10):
    """sides: 4 borders (counter-clockwise, each running from a corner to the next corner)."""
    s0, s1, s2, s3 = sides
    pm = PatchMesh().add_grid(_grid(surface, s0, s1, s2[::-1], s3[::-1]))
    return pm.relax(surface.nearest, relax)


def _transition_row(pm, surface, lo, hi):
    """A row of faces lo (M segments) → hi (m segments), M = m + 2u: u transitions (3 → 1) spread evenly, the
    rest one to one.

    lo / hi are PatchMesh vertex indices (the first and last are the border points on either side, not a closed
    loop).
    The faces are oriented as in add_grid (lo is the lower row); when M < m it is built the other way round and
    the faces are flipped back.
    """
    M, m = len(lo) - 1, len(hi) - 1
    flip = M < m
    if flip:
        lo, hi, M, m = hi, lo, m, M
    u = (M - m) // 2
    units = {int(round((j + 0.5) * m / u - 0.5)) for j in range(u)} if u else set()
    faces = []
    bi = 0
    for ti in range(m):
        q0, q1 = hi[ti], hi[ti + 1]
        if ti in units:
            p0, p1, p2, p3 = lo[bi:bi + 4]
            Q0, Q1 = pm.verts[q0], pm.verts[q1]
            xs = []
            for P, f in ((pm.verts[p1], 1.0 / 3.0), (pm.verts[p2], 2.0 / 3.0)):
                g = (P + Q0.lerp(Q1, f)) * 0.5
                h = surface.nearest(g)
                xs.append(pm._vid(h[0] if h is not None else g))
            x, y = xs
            faces += [(p0, p1, x, q0), (p1, p2, y, x), (p2, p3, q1, y), (x, y, q1, q0)]
            bi += 3
        else:
            faces.append((lo[bi], lo[bi + 1], q1, q0))
            bi += 1
    if flip:
        faces = [tuple(reversed(f)) for f in faces]
    pm.faces.extend(f for f in faces if len(set(f)) == 4)


def _transition_counts(M, m, rows):
    """Long side M segments, short side m segments, rows rows of faces in between: the segment count of each row
    of points (counted from the short side, rows + 1 values); returns None when it cannot be done.

    Every transition is 3 → 1 and uses up 1 segment of the shorter row. Transitions in the same row are not
    adjacent (two transitions squeezed together give a vertex with 6 edges), so one row holds at most
    ceil(shorter segment count / 2) of them; a larger difference is spread over several rows, with more
    transitions the nearer a row is to the long side, so the density changes gradually.
    Squeezing them together is allowed only when there are not enough rows; if that is still not enough, it
    cannot be done. The rows with transitions are placed in the middle.
    """
    u = (M - m) // 2
    steps = None
    for cap in (lambda cur: (cur + 1) // 2, lambda cur: cur):
        st, cur, left = [], m, u
        while left > 0:
            k = min(left, cap(cur))
            st.append(k)
            cur += 2 * k
            left -= k
        if len(st) <= rows:
            steps = st
            break
    if steps is None:
        return None
    start = (rows - len(steps)) // 2
    out = [m] * (start + 1)
    cur = m
    for k in steps:
        cur += 2 * k
        out.append(cur)
    out += [M] * (rows + 1 - len(out))
    return out


def fill_quad_transition(surface, sides, relax=10):
    """Four corners, one pair of opposite sides with different segment counts (differing by an even number):
    3 → 1 transitions are inserted in the middle, the rest is a regular grid.

    sides is as in fill_quad (counter-clockwise, each running from a corner to the next corner). The pair of
    opposite sides with different counts is rotated to bottom and top; each row of points takes its positions
    from the Coons grid of that row's segment count; two adjacent rows with the same count make a regular grid,
    with different counts a row of transitions.
    Neither pair of opposite sides matches, the difference is odd, or there are too few rows for the transitions:
    returns None.
    """
    counts = [len(s) - 1 for s in sides]
    if counts[0] == counts[2] and counts[1] == counts[3]:
        return fill_quad(surface, sides, relax)
    if counts[0] == counts[2]:
        sides = sides[1:] + sides[:1]
        counts = counts[1:] + counts[:1]
    a, b, c, d = counts
    if b != d or (a - c) % 2:
        return None
    seq = _transition_counts(max(a, c), min(a, c), b)
    if seq is None:
        return None
    if a > c:
        seq = seq[::-1]  # now counted from the bottom side (row 0)
    s0, s1, s2, s3 = sides
    bottom, right, top, left = s0, s1, s2[::-1], s3[::-1]
    grids = {}

    def row(r):
        n = seq[r]
        g = grids.get(n)
        if g is None:
            bt = bottom if n == a else core.resample(bottom, n)
            tp = top if n == c else core.resample(top, n)
            g = grids[n] = _grid(surface, bt, right, tp, left)
        return g[r]

    pm = PatchMesh()
    idx = [[pm._vid(p) for p in row(r)] for r in range(b + 1)]
    for r in range(b):
        lo, hi = idx[r], idx[r + 1]
        if len(lo) == len(hi):
            for i in range(len(lo) - 1):
                q = (lo[i], lo[i + 1], hi[i + 1], hi[i])
                if len(set(q)) == 4:
                    pm.faces.append(q)
        else:
            _transition_row(pm, surface, lo, hi)
    return pm.relax(surface.nearest, relax)


def split_closed(side, counts):
    """Cut one closed border into pieces by segment counts (adjacent pieces share an end point)."""
    out, k = [], 0
    for c in counts:
        out.append(side[k:k + c + 1])
        k += c
    return out


def fill_ngon(surface, sides, spokes, relax=10):
    """Midpoint subdivision: N corners, N sides; side i is cut at s(i-1) segments and the center point is
    connected to the cut point.
    """
    n = len(sides)
    pts = [p for s in sides for p in s[:-1]]
    centroid = sum(pts, Vector()) / len(pts)
    normal = sum((surface.normal(p) for p in pts[::max(1, len(pts) // 16)]), Vector())
    hit = surface.project(centroid, normal)
    center = hit[0] if hit is not None else centroid
    nc = surface.normal(center)

    mids = [sides[i][spokes[i - 1]] for i in range(n)]
    lines = [surface.line(mids[i], center, spokes[i], surface.normal(mids[i]), nc) for i in range(n)]

    pm = PatchMesh()
    for i in range(n):
        x = spokes[i - 1]
        bottom = sides[i][:x + 1]                     # c_i → m_i
        right = lines[i]                              # m_i → C
        top = lines[i - 1]                            # m_{i-1} → C
        left = sides[i - 1][spokes[i - 2]:][::-1]     # c_i → m_{i-1}
        pm.add_grid(_grid(surface, bottom, right, top, left))
    return pm.relax(surface.nearest, relax)


def fill_disk(surface, side, k, ring, relax=10):
    """Circle (no corners): 4 outer-ring patches + an inner square. k = segment counts of the four arcs,
    ring = number of layers of the outer ring.
    """
    arcs = split_closed(side, k)
    corners = [a[0] for a in arcs]
    pts = side[:-1]
    centroid = sum(pts, Vector()) / len(pts)
    normal = sum((surface.normal(p) for p in pts[::max(1, len(pts) // 16)]), Vector())
    hit = surface.project(centroid, normal)
    center = hit[0] if hit is not None else centroid
    nc = surface.normal(center)

    inner = []
    for c in corners:
        h = surface.project(c.lerp(center, 0.5), surface.normal(c).lerp(nc, 0.5))
        inner.append(h[0] if h is not None else c.lerp(center, 0.5))
    nin = [surface.normal(p) for p in inner]
    spokes = [surface.line(corners[i], inner[i], ring, surface.normal(corners[i]), nin[i]) for i in range(4)]
    isides = [surface.line(inner[i], inner[(i + 1) % 4], k[i], nin[i], nin[(i + 1) % 4]) for i in range(4)]

    pm = PatchMesh()
    for i in range(4):
        j = (i + 1) % 4
        pm.add_grid(_grid(surface, arcs[i], spokes[j], isides[i], spokes[i]))
    pm.add_grid(_grid(surface, isides[0], isides[1], isides[2][::-1], isides[3][::-1]))
    return pm.relax(surface.nearest, relax)


def strip_grid(surface, centerline, columns, width, rows):
    """Grow a strip of grid along the center line, width wide (Line mode)."""
    pts = core.resample(centerline, columns)
    hits = [surface.nearest(p) for p in pts]
    pts = [h[0] if h is not None else p for h, p in zip(hits, pts)]
    normals = [h[1] if h is not None else Vector((0, 0, 1)) for h in hits]
    grid = [[None] * (columns + 1) for _ in range(rows + 1)]
    for i in range(columns + 1):
        a = pts[max(0, i - 1)]
        b = pts[min(columns, i + 1)]
        t = (b - a).normalized()
        side = normals[i].cross(t).normalized()
        for j in range(rows + 1):
            off = (j / rows - 0.5) * width
            h = surface.project(pts[i] + side * off, normals[i])
            grid[j][i] = h[0] if h is not None else pts[i] + side * off
    return PatchMesh().add_grid(grid)


# ---------------------------------------------------------------------------
# Closed holes: the segment count of the whole border loop is fixed, pick a fill pattern
# ---------------------------------------------------------------------------

def _loop_turns(surface, loop):
    """Turning angle at each point (degrees, about the surface normal, counter-clockwise is positive)."""
    m = len(loop)
    return [core.signed_angle(loop[i] - loop[i - 1], loop[(i + 1) % m] - loop[i], surface.normal(loop[i]))
            for i in range(m)]


def hole_shape(surface, loop):
    """Shape of a hole: (turning angles, cumulative arc length, whether it is close to a circle). When the turning
    angles sum to a negative value (clockwise), the caller has to reverse the points first.
    """
    m = len(loop)
    turns = _loop_turns(surface, loop)
    cum = [0.0]
    for i in range(m):
        cum.append(cum[-1] + (loop[(i + 1) % m] - loop[i]).length)
    perim = cum[-1]
    nrm = sum((surface.normal(p) for p in loop[::max(1, m // 24)]), Vector())
    if nrm.length < 1e-9:
        return turns, cum, False
    nrm.normalize()
    c = sum(loop, Vector()) / m
    area = 0.5 * abs(sum((loop[i] - c).cross(loop[(i + 1) % m] - c).dot(nrm) for i in range(m)))
    q = 4.0 * math.pi * area / max(perim * perim, 1e-18)  # circle = 1
    return turns, cum, (q > 0.72 and max(turns) < 40.0)


def _split4(loop, turns, cum):
    """Cut a closed loop of m segments (even) into four sides with segment counts [a, b, a, b]: the corners are
    picked where it turns the most, and opposite sides should be close in length.

    Returns (start index o, a).
    """
    m = len(loop)
    perim = cum[-1]

    def arc(i, j):  # arc length i → j (going forward)
        return (cum[j] - cum[i]) if j >= i else (perim - cum[i] + cum[j])

    half = m // 2
    best = None
    for o in range(m):
        for a in range(1, half):
            b = half - a
            idx = (o, (o + a) % m, (o + a + b) % m, (o + 2 * a + b) % m)
            l0, l1 = arc(idx[0], idx[1]), arc(idx[1], idx[2])
            l2, l3 = arc(idx[2], idx[3]), arc(idx[3], idx[0])
            mis = abs(l0 - l2) / max(l0 + l2, 1e-12) + abs(l1 - l3) / max(l1 + l3, 1e-12)
            ratio = math.log(max(a / b, 1e-9) / max((l0 + l2) / max(l1 + l3, 1e-12), 1e-9))
            score = sum(max(0.0, min(turns[i], 120.0)) for i in idx) - 120.0 * mis - 60.0 * ratio * ratio
            if best is None or score > best[0]:
                best = (score, o, a)
    return best[1], best[2]


def fill_hole(surface, loop, relax=10):
    """Fill a whole border loop (m points, m segments, the first point not repeated at the end) with quads; the
    inner points of the grid are projected onto the surface along the normals, following the curvature.

    A round hole: outer ring + inner square (fill_disk); otherwise: one a × b grid with the corners placed where
    the loop turns the most.
    An odd segment count cannot be filled with quads only: returns None.
    """
    m = len(loop)
    if m < 4 or m % 2:
        return None
    turns, cum, round_ = hole_shape(surface, loop)
    if sum(turns) < 0.0:
        loop = [loop[0]] + loop[:0:-1]
        turns, cum, round_ = hole_shape(surface, loop)
    if m == 4:
        pm = PatchMesh()
        idx = [pm._vid(p) for p in loop]
        pm.faces.append(tuple(idx))
        return pm
    o, a = _split4(loop, turns, cum)
    b = m // 2 - a
    rot = loop[o:] + loop[:o]
    closed = rot + rot[:1]
    if round_ and m >= 8:
        q = cum[-1] / m
        ring = max(1, round(0.35 * cum[-1] / (2 * math.pi) / q))
        ring = min(ring, max(1, min(a, b) // 2))
        return fill_disk(surface, closed, [a, b, a, b], ring, relax)
    sides = split_closed(closed, [a, b, a, b])
    return fill_quad(surface, sides, relax)


# ---------------------------------------------------------------------------
# Joining two closed border loops (bridge): with different segment counts the middle row uses 3 → 1 transitions
# ---------------------------------------------------------------------------

def _ring_params(ring):
    m = len(ring)
    cum = [0.0]
    for i in range(m):
        cum.append(cum[-1] + (ring[(i + 1) % m] - ring[i]).length)
    total = cum[-1] or 1.0
    return [c / total for c in cum]  # m + 1 values (the last one = 1)


def _ring_at(ring, params, s):
    m = len(ring)
    s = s % 1.0
    j = max(0, min(m - 1, bisect.bisect_right(params, s) - 1))
    seg = params[j + 1] - params[j]
    t = 0.0 if seg <= 0.0 else (s - params[j]) / seg
    return ring[j].lerp(ring[(j + 1) % m], t)


def align_ring(ra, rb):
    """Whether rb (starting at the point where the connecting line ends) must be reversed to wind the same way as
    ra: returns the adjusted rb.
    """
    pa, pb = _ring_params(ra), _ring_params(rb)
    rr = [rb[0]] + rb[:0:-1]
    pr = _ring_params(rr)
    a0, b0 = ra[0], rb[0]

    def cost(ring, params):
        return sum(((_ring_at(ra, pa, s) - a0) - (_ring_at(ring, params, s) - b0)).length
                   for s in (0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875))
    return rb if cost(rb, pb) <= cost(rr, pr) else rr


def _band(pm, surface, lo, hi):
    """A row of faces lo (M points) → hi (m points); both loops are closed and start at the seam (index 0). When
    M ≠ m, 3 → 1 transitions are inserted.
    """
    M, m = len(lo), len(hi)
    flip = M < m
    if flip:
        lo, hi, M, m = hi, lo, m, M
    faces = []
    u = (M - m) // 2
    units = {int(round((j + 0.5) * m / u - 0.5)) for j in range(u)} if u else set()
    bi = 0
    for ti in range(m):
        q0, q1 = hi[ti], hi[(ti + 1) % m]
        if ti in units:
            p0, p1, p2, p3 = (lo[(bi + c) % M] for c in range(4))
            P1, P2 = pm.verts[p1], pm.verts[p2]
            Q0, Q1 = pm.verts[q0], pm.verts[q1]
            xs = []
            for P, f in ((P1, 1.0 / 3.0), (P2, 2.0 / 3.0)):
                g = (P + Q0.lerp(Q1, f)) * 0.5
                h = surface.nearest(g)
                xs.append(pm._vid(h[0] if h is not None else g))
            x, y = xs
            faces += [(p0, p1, x, q0), (p1, p2, y, x), (p2, p3, q1, y), (x, y, q1, q0)]
            bi += 3
        else:
            faces.append((lo[bi % M], lo[(bi + 1) % M], q1, q0))
            bi += 1
    if flip:
        faces = [tuple(reversed(f)) for f in faces]
    pm.faces.extend(f for f in faces if len(set(f)) == 4)


def bridge_rings(surface, ra, rb, guide, relax=10):
    """Grow a piece of tube between two closed border loops.

    ra / rb: the points of the two loops (the first point not repeated at the end), both starting at the end
    point of the connecting line and winding the same way (use align_ring first);
    guide: the connecting line (ra[0] → rb[0]), already sampled to the wanted number of rows. The tube bends
    along with the connecting line.
    The two loops must differ by an even number of segments to be filled with quads only; with an odd difference
    it returns None.
    """
    ma, mb = len(ra), len(rb)
    if ma < 3 or mb < 3 or (ma - mb) % 2:
        return None
    if abs(ma - mb) // 2 > min(ma, mb):
        return None  # the difference is too large: every transition uses up 1 segment
    n = max(1, len(guide) - 1)
    pa, pb = _ring_params(ra), _ring_params(rb)
    a0, b0 = guide[0], guide[-1]
    T = n // 2
    rows = []
    for i in range(n + 1):
        if i == 0:
            rows.append(list(ra))
            continue
        if i == n:
            rows.append(list(rb))
            continue
        t = i / n
        dev = guide[i] - a0.lerp(b0, t)
        params = pa[:-1] if (ma == mb or i <= T) else pb[:-1]
        row = []
        for s in params:
            A, B = _ring_at(ra, pa, s), _ring_at(rb, pb, s)
            p = A.lerp(B, t) + dev
            nrm = surface.normal(A).lerp(surface.normal(B), t)
            h = surface.project(p, nrm)
            row.append(h[0] if h is not None else p)
        rows.append(row)
    pm = PatchMesh()
    idx = [[pm._vid(p) for p in row] for row in rows]
    for i in range(n):
        _band(pm, surface, idx[i], idx[i + 1])
    return pm.relax(surface.nearest, relax)


def rows_patch(rows, closed):
    """Rows of points (same count in each row) joined into a grid; closed: each row wraps around (a full loop)."""
    pm = PatchMesh()
    idx = [[pm._vid(p) for p in row] for row in rows]
    k = len(rows[0])
    for j in range(len(rows) - 1):
        lo, hi = idx[j], idx[j + 1]
        for i in range(k if closed else k - 1):
            q = (lo[i], lo[(i + 1) % k], hi[(i + 1) % k], hi[i])
            if len(set(q)) == 4:
                pm.faces.append(q)
    return pm
