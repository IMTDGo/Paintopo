"""視窗繪製：3D 疊圖（導引線、預覽）與 2D 介面（模式外框、上方的分頁和操作說明）。"""

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

COLOR_GUIDE = (1.0, 0.55, 0.1, 1.0)
COLOR_CURRENT = (1.0, 1.0, 1.0, 1.0)
COLOR_GRID = (0.2, 0.85, 1.0, 0.9)
COLOR_BAD = (1.0, 0.15, 0.15, 1.0)
COLOR_NODE = (1.0, 0.9, 0.2, 1.0)
COLOR_HOVER = (1.0, 1.0, 1.0, 1.0)
COLOR_HANDLE = (0.9, 0.9, 0.9, 0.9)
COLOR_VERT = (0.75, 0.9, 1.0, 0.9)
COLOR_FILL = (0.3, 1.0, 0.45, 0.35)
COLOR_FILL_EDGE = (0.3, 1.0, 0.45, 1.0)
COLOR_LOOP = (1.0, 0.85, 0.1, 1.0)
COLOR_DELETE = (1.0, 0.2, 0.2, 0.5)
COLOR_DELETE_LINE = (1.0, 0.25, 0.25, 1.0)

MODE_COLORS = {
    "POINT": (0.35, 0.95, 0.5, 1.0),
    "FACE": (0.25, 0.8, 1.0, 1.0),
}
MODE_TABS = (("1", "POINT", "Point"), ("2", "FACE", "Face"))
FOOTER = "Ctrl+Z: undo    Esc: exit    click the tab: hide keys"


def _v3(c):
    return (c[0], c[1], 0.0) if len(c) == 2 else (c[0], c[1], c[2])


class Painter:
    def __init__(self, region, scale):
        self.size = (region.width, region.height)
        self.scale = scale

    def lines(self, coords, color, width=2.0):
        if not coords:
            return
        sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        sh.bind()
        sh.uniform_float("viewportSize", self.size)
        sh.uniform_float("lineWidth", width * self.scale)
        sh.uniform_float("color", color)
        batch_for_shader(sh, 'LINES', {"pos": [_v3(c) for c in coords]}).draw(sh)

    def points(self, coords, color, size):
        if not coords:
            return
        size *= self.scale
        # 5.x：Vulkan / Metal 看 size uniform，OpenGL 看 point_size_set（實測只設 size 會變 5px），兩個都設
        try:
            sh = gpu.shader.from_builtin('POINT_UNIFORM_COLOR')
            has_size = True
        except ValueError:
            sh = gpu.shader.from_builtin('UNIFORM_COLOR')
            has_size = False
        sh.bind()
        sh.uniform_float("color", color)
        if has_size:
            sh.uniform_float("size", size)
        gpu.state.point_size_set(size)
        batch_for_shader(sh, 'POINTS', {"pos": [_v3(c) for c in coords]}).draw(sh)
        gpu.state.point_size_set(1.0)

    def tris(self, coords, color):
        if not coords:
            return
        sh = gpu.shader.from_builtin('UNIFORM_COLOR')
        sh.bind()
        sh.uniform_float("color", color)
        batch_for_shader(sh, 'TRIS', {"pos": [_v3(c) for c in coords]}).draw(sh)

    def rect(self, x0, y0, x1, y1, color):
        self.tris([(x0, y0), (x1, y0), (x1, y1), (x0, y0), (x1, y1), (x0, y1)], color)


def _ours(op):
    """只畫在啟動工具的那個 3D 視窗；工具結束（或 operator 已經失效）就不畫。"""
    try:
        if getattr(op, "_done", False):
            return False
        region = bpy.context.region
        return region is not None and region.as_pointer() == op.region_ptr
    except ReferenceError:
        return False


def draw_3d(op):
    if not _ours(op):
        return
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    op.tool.draw(Painter(bpy.context.region, op.ctx.view.scale))
    gpu.state.blend_set('NONE')


def draw_2d(op):
    if not _ours(op):
        return
    region = bpy.context.region
    p = Painter(region, op.ctx.view.scale)
    gpu.state.blend_set('ALPHA')
    if hasattr(op.tool, "draw_2d"):
        op.tool.draw_2d(p)
    old = getattr(op, "hud", None) or {}
    m = getattr(op, "mouse_co", None)
    panel = old.get("panel")
    fade = (m is not None and panel is not None and panel[0] <= m[0] < panel[2] and panel[1] <= m[1] < panel[3]
            and not (old.get("rect") and old["rect"][1] <= m[1]))
    op.hud = draw_hud(p, region.width, region.height, op.cur, op.tool.hints(), op.tool.status(),
                      hud_bounds(bpy.context.area, region), op.show_hints, fade)
    gpu.state.blend_set('NONE')


def hud_bounds(area, region):
    """介面可以放的範圍（region 座標的 left, right, top）。

    開了「區域重疊」時，標題列、工具設定列、左邊工具列、右邊側邊欄都蓋在 3D 視窗上，
    介面要放在它們中間、標題列下面，才不會和 Blender 自己的按鈕疊在一起。
    """
    left, right, top = 0.0, float(region.width), float(region.height)
    if area is None:
        return left, right, top
    rx0, ry0 = region.x, region.y
    rx1, ry1 = rx0 + region.width, ry0 + region.height
    for r in area.regions:
        if r.type == 'WINDOW' or r.width <= 1 or r.height <= 1:
            continue
        x0, y0, x1, y1 = r.x, r.y, r.x + r.width, r.y + r.height
        if x1 <= rx0 or x0 >= rx1 or y1 <= ry0 or y0 >= ry1:
            continue  # 沒有蓋在 3D 視窗上
        if r.type in {'HEADER', 'TOOL_HEADER'} and y0 > ry0 + region.height / 2:
            top = min(top, float(y0 - ry0))
        elif r.type == 'TOOLS' and x0 <= rx0 + 1:
            left = max(left, float(x1 - rx0))
        elif r.type == 'UI' and x1 >= rx1 - 1:
            right = min(right, float(x0 - rx0))
    return left, right, top


def draw_hud(p, w, h, mode, hints, status, bounds=None, show_hints=True, fade=False):
    """模式外框 + 上方面板：分頁一列，下面是目前模式的狀態和按鍵說明。

    hints：[(按鍵, 說明)]。回傳 {"tabs": [(mode, x0, y0, x1, y1)], "rect": 分頁列, "panel": 整個面板}。
    分頁列會吃掉點擊（點分頁切換模式）；說明的部分點下去照樣畫在模型上，
    滑鼠移到說明上面時（fade）說明變淡，看得到底下的模型。
    """
    s = p.scale
    color = MODE_COLORS[mode]
    left, right, top = bounds if bounds is not None else (0.0, float(w), float(h))

    # 外框
    m = 2.0 * s
    p.lines([(m, m), (w - m, m), (w - m, m), (w - m, h - m),
             (w - m, h - m), (m, h - m), (m, h - m), (m, m)], color, 4.0)

    font = 0
    # ---- 量尺寸
    blf.size(font, 12.5 * s)
    title = "PAINTOPO"
    tab_pad, gap, tab_h, inner = 10.0 * s, 4.0 * s, 23.0 * s, 9.0 * s
    title_w = blf.dimensions(font, title)[0]
    tabs_text = [(m_, f"{key}  {label}") for key, m_, label in MODE_TABS]
    tab_ws = [blf.dimensions(font, t)[0] + 2 * tab_pad for _m, t in tabs_text]
    bar_w = title_w + 14.0 * s + sum(tab_ws) + gap * (len(tab_ws) - 1)

    blf.size(font, 10.5 * s)
    line_h = 15.0 * s
    col_gap = 14.0 * s
    # 說明超過 4 條就排成左右兩欄：面板矮一點，少蓋到模型
    half = (len(hints) + 1) // 2 if len(hints) > 4 else len(hints)
    cols = [hints[:half], hints[half:]] if half < len(hints) else [hints]
    col_sep = 26.0 * s

    def col_size(c):
        return (max((blf.dimensions(font, k)[0] for k, _a in c), default=0.0),
                max((blf.dimensions(font, a)[0] for _k, a in c), default=0.0))

    sizes = [col_size(c) for c in cols]
    # 寬度一律用完整的說明量：收起說明時分頁不會跑位，同一個位置再點一次就能打開
    hint_w = sum(kw + col_gap + aw for kw, aw in sizes) + col_sep * (len(cols) - 1)
    body_w = max(blf.dimensions(font, status)[0], hint_w, blf.dimensions(font, FOOTER)[0])
    panel_w = max(bar_w, body_w) + 2 * inner
    n_rows = max(len(c) for c in cols) if show_hints and hints else 0
    n_lines = 1 + (n_rows + 1 if n_rows else 0)

    sep_y = top - 8.0 * s - 0.6 * inner - tab_h
    py1 = sep_y + tab_h + 0.6 * inner
    py0 = sep_y - 5.0 * s - n_lines * line_h - 5.0 * s
    cx = (left + right) / 2.0
    px0 = cx - panel_w / 2.0
    if panel_w + 8.0 * s <= right - left:
        px0 = max(left + 4.0 * s, min(px0, right - 4.0 * s - panel_w))
    px1 = px0 + panel_w

    # ---- 底板、分頁
    k = 0.3 if fade else 1.0  # 說明部分的不透明度
    p.rect(px0, sep_y, px1, py1, (0.07, 0.07, 0.07, 0.88))
    p.rect(px0, py0, px1, sep_y, (0.07, 0.07, 0.07, 0.72 * k))
    blf.size(font, 12.5 * s)
    text_y = sep_y + (tab_h - 9.0 * s) / 2.0
    blf.color(font, 1.0, 1.0, 1.0, 0.95)
    # 分頁整組置中：說明長短不同（例如編輯曲線時）分頁也不會跑位
    gx = (px0 + px1) / 2.0 - bar_w / 2.0
    blf.position(font, gx, text_y, 0)
    blf.draw(font, title)
    x = gx + title_w + 14.0 * s
    tabs = []
    for (m_, text), wd in zip(tabs_text, tab_ws):
        if m_ == mode:
            p.rect(x, sep_y, x + wd, sep_y + tab_h, color)
            blf.color(font, 0.05, 0.05, 0.05, 1.0)
        else:
            p.rect(x, sep_y + 3.0 * s, x + wd, sep_y + tab_h, (0.24, 0.24, 0.24, 1.0))
            blf.color(font, 0.78, 0.78, 0.78, 1.0)
        blf.position(font, x + tab_pad, text_y, 0)
        blf.draw(font, text)
        tabs.append((m_, x, sep_y, x + wd, sep_y + tab_h))
        x += wd + gap
    p.rect(px0, sep_y - 1.0 * s, px1, sep_y + 1.0 * s, color)  # 分頁下緣的線，讓說明看起來屬於這個分頁

    # ---- 狀態、按鍵說明
    blf.size(font, 10.5 * s)

    def baseline(i):
        return sep_y - 5.0 * s - i * line_h - line_h * 0.5 - 3.5 * s

    blf.color(font, color[0], color[1], color[2], k)
    blf.position(font, px0 + inner, baseline(0), 0)
    blf.draw(font, status)
    if n_rows:
        cx0 = px0 + inner
        for c, (kw, aw) in zip(cols, sizes):
            for i, (key, action) in enumerate(c, start=1):
                blf.color(font, color[0], color[1], color[2], 0.95 * k)
                blf.position(font, cx0, baseline(i), 0)
                blf.draw(font, key)
                blf.color(font, 0.93, 0.93, 0.93, k)
                blf.position(font, cx0 + kw + col_gap, baseline(i), 0)
                blf.draw(font, action)
            cx0 += kw + col_gap + aw + col_sep
        blf.color(font, 0.6, 0.6, 0.6, k)
        blf.position(font, px0 + inner, baseline(n_rows + 1), 0)
        blf.draw(font, FOOTER)
    return {"tabs": tabs, "rect": (px0, sep_y, px1, py1), "panel": (px0, py0, px1, py1)}
