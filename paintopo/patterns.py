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

from mathutils import Vector

from . import core


# ---------------------------------------------------------------------------
# 整數求解
# ---------------------------------------------------------------------------

class IntProblem:
    def __init__(self):
        self.ideal = {}
        self.weight = {}
        self.fixed = {}
        self.rows = []

    def var(self, key, ideal, weight=1.0, fixed=None):
        self.ideal[key] = max(1.0, float(ideal))
        self.weight[key] = weight
        if fixed is not None:
            self.fixed[key] = int(fixed)

    def eq(self, coefs):
        """sum(coef * var) == 0"""
        row = {}
        for k, c in coefs:
            row[k] = row.get(k, 0) + c
        self.rows.append({k: c for k, c in row.items() if c})
        return len(self.rows) - 1

    def _ls(self, free, values):
        import numpy as np
        idx = {k: i for i, k in enumerate(free)}
        rows, rhs = [], []
        for r in self.rows:
            a = np.zeros(len(free))
            b = 0.0
            has = False
            for k, c in r.items():
                if k in idx:
                    a[idx[k]] += c
                    has = True
                else:
                    b -= c * values[k]
            if has:
                rows.append(a)
                rhs.append(b)
        t = np.array([self.ideal[k] for k in free])
        if not rows:
            return dict(zip(free, t))
        A = np.array(rows)
        b = np.array(rhs)
        winv = np.array([1.0 / self.weight[k] for k in free])
        lam = np.linalg.pinv((A * winv) @ A.T) @ (A @ t - b)
        x = t - winv * (A.T @ lam)
        return dict(zip(free, x))

    def _greedy(self, extra):
        """逐一取整：每次重解連續最小平方，把最接近整數的變數固定下來。extra：額外先固定的值。"""
        values = dict(self.fixed)
        values.update(extra)
        used = {k for r in self.rows for k in r}
        free = []
        for k in self.ideal:
            if k in values:
                continue
            if k in used:
                free.append(k)
            else:
                values[k] = max(1, round(self.ideal[k]))
        while free:
            x = self._ls(free, values)
            # 連續解不知道「至少 1 段」：先把掉到 1 以下的變數（最小的先）固定成 1 再重解，
            # 不然最後取整時才被夾回 1，等式就斷了（例如貼在 2 段網格邊上的三角形，兩根輻條一定都是 1）
            low = [k for k in free if x[k] < 1.0 - 1e-6]
            if low:
                k = min(low, key=lambda k: x[k])
                values[k] = 1
                free.remove(k)
                continue

            def cost(k):
                r = max(1, round(x[k]))
                return (abs(x[k] - r), -self.ideal[k])

            best = min(free, key=cost)
            values[best] = max(1, int(round(x[best])))
            free.remove(best)
        bad = {i for i, r in enumerate(self.rows)
               if sum(c * values[k] for k, c in r.items()) != 0}
        return values, bad

    def _cost(self, values):
        return sum(self.weight[k] * (values[k] - self.ideal[k]) ** 2 for k in self.ideal if k in values)

    def solve(self, max_trials=24, per_round=8):
        """回傳 (values, 解不出來的等式編號)。

        逐一取整不會回頭，可能卡在整數上無解的地方。最常見的是奇偶：用四邊形填滿的區域，
        外圈段數一定是偶數，例如一筆畫的圓理想段數 10.8，取整成 11 就無解。
        所以有等式解不出來時，試著把那些等式裡的變數 ±1（離理想值近的先試）再解一次。
        每一輪最多試 per_round 種，採用解不出來的等式最少、離理想段數最近的那一種；總共最多 max_trials 次。
        """
        extra = {}
        values, bad = self._greedy(extra)
        trials = 0
        while bad and trials < max_trials:
            cands = set()
            for i in bad:
                for k in self.rows[i]:
                    if k in self.fixed or k in extra:
                        continue
                    for d in (1, -1):
                        if values[k] + d >= 1:
                            cands.add((abs(values[k] + d - self.ideal[k]), repr(k), k, values[k] + d))
            best = None
            for _c, _r, k, v in sorted(cands)[:per_round]:
                if trials >= max_trials:
                    break
                trials += 1
                trial = dict(extra)
                trial[k] = v
                v2, b2 = self._greedy(trial)
                if len(b2) < len(bad):
                    score = (len(b2), self._cost(v2))
                    if best is None or score < best[0]:
                        best = (score, trial, v2, b2)
            if best is None:
                break
            _score, extra, values, bad = best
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
