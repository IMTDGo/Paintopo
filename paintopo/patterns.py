"""封閉區域的四邊形填法，以及決定分段數的整數求解。

任意角數的封閉區域都拆成數塊規則格子（Coons patch）：

  4 個角   整塊一張格子，對邊段數相同
  3、5、6… 個角   中點分割：中心點 + 每邊一條輻條，拆成 N 塊四邊形
                   邊 i 的段數 = s(i-1) + s(i+1)（s 是輻條段數）
  2 個角   兩條邊各加一個虛擬角，變成 4 角
  1 個角   加 3 個虛擬角
  0 個角（圓）  4 個虛擬角 + 內方塊 + 外環（避免圓周上出現 180° 的格子角）

所有段數（筆畫、輻條、虛擬角位置）一起放進一個整數問題：
  最小化 Σ w·(x − 理想值)²，限制條件是上面那些線性等式。
用「先解連續最小平方，挑最接近整數的變數固定，再重解」的貪婪取整。
"""

import math

from mathutils import Vector

from . import core


# ---------------------------------------------------------------------------
# 整數求解
# ---------------------------------------------------------------------------

def _solve_lambda(M, r):
    """(A W⁻¹ Aᵀ) λ = r 的最小範數解。M 是對稱半正定的，可能奇異（等式互相重複）。

    不用 np.linalg.pinv：它走一般的 SVD（gesdd），矩陣大一點又奇異時會丟
    「SVD did not converge」，而且很慢。對稱矩陣用 eigh，很小的特徵值當成 0。
    真的算不出來就回傳 0（等於直接用理想值），不要讓整個工具停掉。
    """
    import numpy as np
    if not (np.all(np.isfinite(M)) and np.all(np.isfinite(r))):
        return np.zeros(len(r))
    # numpy 的 LAPACK 錯誤不一定是 LinAlgError（有時是 ValueError / SystemError）：全部接住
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
        """lo：下限（段數至少 1）；None = 不限（例如 3→1 轉接的組數，可以是 0 或負的）。"""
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

    # ---------------------------------------------------------------- 分組

    def _groups(self, rows, free):
        """rows（等式編號）裡只看 free 變數連起來的幾組：[(rows, vars)]，vars 保持 free 的順序。

        沒有共用變數的兩組互不影響：最小平方解、取整都可以分開做，結果和一起做一樣。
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

    # ---------------------------------------------------------------- 連續解 + 取整

    def _ls(self, rows, free, values):
        """free 變數的連續最小平方解（其他變數用 values 的值）：{變數: 值}。"""
        import numpy as np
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
        """逐一取整：每次重解連續最小平方，把最接近整數的變數固定下來（寫進 values）。

        固定一個變數之後，剩下的變數常常會斷成互不相關的幾組：各組分開解，矩陣小很多。
        """
        stack = self._groups(rows, [k for k in free if k not in values])
        while stack:
            grows, gfree = stack.pop()
            while gfree:
                x = self._ls(grows, gfree, values)
                # 連續解不知道「至少 1 段」：先把掉到下限以下的變數（掉最多的先）固定成下限再重解，
                # 不然最後取整時才被夾回 1，等式就斷了（例如貼在 2 段網格邊上的三角形，兩根輻條一定都是 1）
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
        """一組的解：(free 變數的值, 解不出來的等式)。

        逐一取整不會回頭，可能卡在整數上無解的地方。最常見的是奇偶：用四邊形填滿的區域，
        外圈段數一定是偶數，例如一筆畫的圓理想段數 10.8，取整成 11 就無解。
        所以有等式解不出來時，試著把那些等式裡的變數 ±1（離理想值近的先試）再解一次。
        每一輪最多試 per_round 種，採用解不出來的等式最少、離理想段數最近的那一種；總共最多 max_trials 次。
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
        """回傳 (values, 解不出來的等式編號)。

        等式依共用的變數分成互不相關的幾組，各組分開解（解不出來時的重試也只動那一組）。
        cache（dict）：同一組問題（理想值、權重、等式都一樣）上次的解，畫面上沒動到的區域就不用重算。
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
        for r, row in enumerate(self.rows):  # 只有固定變數的等式：解不解得出來已經定了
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
# 預覽 / 寫入用的小網格
# ---------------------------------------------------------------------------

class PatchMesh:
    """由數張格子拼成的四邊形網格；共用邊上的點座標完全相同，用座標合併。"""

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
        """切向 Laplacian 平滑，邊界不動；每步投回表面。"""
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
# 各種填法：輸入邊界點（已依段數取樣），輸出 PatchMesh
# ---------------------------------------------------------------------------

def _grid(surface, bottom, right, top, left):
    g = core.coons_grid(bottom, right, top, left)
    return core.project_grid_along_normals(g, surface.nearest, surface.ray_cast)


def fill_quad(surface, sides, relax=10):
    """sides: 4 條邊界（逆時針，每條從角走到下一個角）。"""
    s0, s1, s2, s3 = sides
    pm = PatchMesh().add_grid(_grid(surface, s0, s1, s2[::-1], s3[::-1]))
    return pm.relax(surface.nearest, relax)


def _transition_row(pm, surface, lo, hi):
    """lo（M 段）→ hi（m 段）一排面，M = m + 2u：u 個 3 → 1 轉接平均分散，其餘一對一。

    lo / hi 是 PatchMesh 的頂點索引（頭尾是兩旁的邊界點，不是封閉的圈）。
    面的方向和 add_grid 一樣（lo 是下面那排）；M < m 時反過來做再把面翻回來。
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
    """長邊 M 段、短邊 m 段、中間 rows 排面：每排點的段數（從短邊那頭數起，rows + 1 個），沒辦法回傳 None。

    每個轉接 3 → 1，在短的那排吃掉 1 段。同一排的轉接不相鄰（兩個轉接擠在一起會有接 6 條邊的點），
    所以一排最多 ceil(短的段數 / 2) 個，差太多就分到好幾排，越靠長邊那排轉接越多，密度慢慢變。
    排數不夠才允許擠在一起；還是不夠就做不到。轉接那幾排放在中間。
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
    """四個角、有一組對邊段數不同（差偶數）：中間插 3 → 1 轉接，其他照一般格子。

    sides 和 fill_quad 一樣（逆時針，每條從角走到下一個角）。段數不同的那組對邊轉到上下，
    每一排點用它那排的段數取 Coons 格子上的位置；相鄰兩排段數一樣就是一般的格子，不一樣就是一排轉接。
    兩組對邊都對不上、差奇數，或排數不夠放轉接：回傳 None。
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
        seq = seq[::-1]  # 改成從底邊（第 0 排）數起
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
    """把一條封閉邊界依段數切成幾段（每段頭尾共用點）。"""
    out, k = [], 0
    for c in counts:
        out.append(side[k:k + c + 1])
        k += c
    return out


def fill_ngon(surface, sides, spokes, relax=10):
    """中點分割：N 個角、N 條邊；邊 i 在 s(i-1) 段處切開，中心點連到切點。"""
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
    """圓（沒有角）：外環 4 塊 + 內方塊。k = 四段弧的段數，ring = 外環的層數。"""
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
    """沿中心線長出一條寬 width 的格子（線模式）。"""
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
# 封閉的洞：整圈邊界的段數固定，挑填法
# ---------------------------------------------------------------------------

def _loop_turns(surface, loop):
    """每個點的轉角（度，繞表面法線，逆時針為正）。"""
    m = len(loop)
    return [core.signed_angle(loop[i] - loop[i - 1], loop[(i + 1) % m] - loop[i], surface.normal(loop[i]))
            for i in range(m)]


def hole_shape(surface, loop):
    """洞的形狀：(轉角, 弧長累計, 是否接近圓形)。轉角總和是負的（順時針）時呼叫端要先把點反過來。"""
    import math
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
    q = 4.0 * math.pi * area / max(perim * perim, 1e-18)  # 圓 = 1
    return turns, cum, (q > 0.72 and max(turns) < 40.0)


def _split4(loop, turns, cum):
    """把封閉的 m 段（偶數）切成段數 [a, b, a, b] 的四條邊：角挑在轉得最多的地方，對邊長度要接近。

    回傳 (起點索引 o, a)。
    """
    import math
    m = len(loop)
    perim = cum[-1]

    def arc(i, j):  # i → j（往前走）的弧長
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
    """整圈邊界（m 個點，m 段，頭尾不重複）填 quad；格子內部點沿法線投到表面，貼著曲率。

    圓形的洞：外環 + 內方塊（fill_disk）；其他：一張 a × b 的格子，角放在轉得最多的地方。
    段數是奇數填不了全 quad：回傳 None。
    """
    import math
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
# 兩圈封閉的邊界接起來（bridge）：段數不同時中間一排用 3 → 1 的轉接
# ---------------------------------------------------------------------------

def _ring_params(ring):
    m = len(ring)
    cum = [0.0]
    for i in range(m):
        cum.append(cum[-1] + (ring[(i + 1) % m] - ring[i]).length)
    total = cum[-1] or 1.0
    return [c / total for c in cum]  # m + 1 個（最後一個 = 1）


def _ring_at(ring, params, s):
    import bisect
    m = len(ring)
    s = s % 1.0
    j = max(0, min(m - 1, bisect.bisect_right(params, s) - 1))
    seg = params[j + 1] - params[j]
    t = 0.0 if seg <= 0.0 else (s - params[j]) / seg
    return ring[j].lerp(ring[(j + 1) % m], t)


def align_ring(ra, rb):
    """rb（從接線那個點開始）要不要反向，才和 ra 繞同一個方向：回傳調整後的 rb。"""
    pa, pb = _ring_params(ra), _ring_params(rb)
    rr = [rb[0]] + rb[:0:-1]
    pr = _ring_params(rr)
    a0, b0 = ra[0], rb[0]

    def cost(ring, params):
        return sum(((_ring_at(ra, pa, s) - a0) - (_ring_at(ring, params, s) - b0)).length
                   for s in (0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875))
    return rb if cost(rb, pb) <= cost(rr, pr) else rr


def _band(pm, surface, lo, hi):
    """lo（M 點）→ hi（m 點）的一排面，兩圈都是封閉的、從接縫（索引 0）開始。M ≠ m 時插 3 → 1 轉接。"""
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
    """兩圈封閉的邊界之間長一段管子。

    ra / rb：兩圈的點（頭尾不重複），都從接線的端點開始、繞同一個方向（先用 align_ring）；
    guide：接線（ra[0] → rb[0]），已經取樣成要的排數。管子的形狀跟著接線彎。
    兩圈段數差偶數才填得了全 quad；差奇數回傳 None。
    """
    ma, mb = len(ra), len(rb)
    if ma < 3 or mb < 3 or (ma - mb) % 2:
        return None
    if abs(ma - mb) // 2 > min(ma, mb):
        return None  # 差太多：每個轉接要吃掉 1 段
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
    """一排一排的點（每排點數相同）連成格子；closed：每排頭尾相接（整圈）。"""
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
