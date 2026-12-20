"""Viewport drawing: 3D overlay (guides, previews) and 2D UI (mode frame, the hint panel at the top).

The hint panel at the top:
  - First row: grip (hold and drag to move the whole panel, double-click to put it back), PAINTOPO, mode tabs
    (click a tab to switch mode, click the current tab again to hide / show the key hints)
  - One status line, below it the key hints (two columns), and at the bottom one line of general commands
    (confirm, undo, cancel, backface culling, exit)
  - Keys are drawn as icons: keycaps, a mouse (the button to press lights up), a drag arrow, ×2 for a
    double-click, hold for keys that only need holding; they follow the key settings in the preferences
"""

import math

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import keymap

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
COLOR_SEL = (1.0, 0.42, 0.0, 1.0)  # border edges selected in Point mode
COLOR_KNIFE = (1.0, 0.3, 0.85, 1.0)  # knife
COLOR_MOVE = (1.0, 1.0, 1.0, 0.85)  # Point mode: the edge / face under the cursor that can be dragged

MODE_COLORS = {
    "POINT": (0.35, 0.95, 0.5, 1.0),
    "FACE": (0.25, 0.8, 1.0, 1.0),
}
MODE_TABS = (("mode_point", "POINT", "Point"), ("mode_face", "FACE", "Face"))
FOOTER = (  # bottom line: the general commands
    (('act', 'confirm', 'click'), "confirm"),
    (('act', 'undo', 'click'), "undo"),
    (('act', 'cancel', 'click'), "cancel"),
    (('act', 'backface', 'click'), "back faces"),
    (('act', 'exit', 'click'), "exit"),
)
FOOTER_NOTE = "click the tab: hide keys"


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
        # 5.x: Vulkan / Metal read the size uniform, OpenGL reads point_size_set (tested: setting only size gives
        # 5px), so both are set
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
    """Draw only in the 3D viewport the tool was started in; once the tool has ended (or the operator is no longer
    valid), draw nothing.
    """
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
    hd = getattr(op, "hud_drag", None)
    if hd is not None:
        fade = False
    rz = old.get("resize")
    hot = (hd is not None and hd.get("kind") == "resize") or (
        hd is None and m is not None and rz is not None and rz[0] <= m[0] < rz[2] and rz[1] <= m[1] < rz[3])
    op.hud = draw_hud(p, region.width, region.height, op.cur, op.tool.hints(), op.tool.status(),
                      hud_bounds(bpy.context.area, region), op.show_hints, fade,
                      offset=keymap.hud_offset(), binds=keymap.bindings(), zoom=keymap.hud_scale(), resize_hot=hot)
    gpu.state.blend_set('NONE')


def hud_bounds(area, region):
    """The range the panel may occupy (left, right, top in region coordinates).

    With "Region Overlap" on, the header, the tool settings bar, the toolbar on the left and the sidebar on the
    right all lie over the 3D viewport; the panel has to sit between them and below the header, so that it does
    not overlap Blender's own buttons.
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
            continue  # does not lie over the 3D viewport
        if r.type in {'HEADER', 'TOOL_HEADER'} and y0 > ry0 + region.height / 2:
            top = min(top, float(y0 - ry0))
        elif r.type == 'TOOLS' and x0 <= rx0 + 1:
            left = max(left, float(x1 - rx0))
        elif r.type == 'UI' and x1 >= rx1 - 1:
            right = min(right, float(x0 - rx0))
    return left, right, top


# ---------------------------------------------------------------- Rounded rectangles, key icons

def _arc(cx, cy, r, a0, a1, n):
    return [(cx + r * math.cos(a0 + (a1 - a0) * k / n), cy + r * math.sin(a0 + (a1 - a0) * k / n))
            for k in range(n + 1)]


def _round_poly(x0, y0, x1, y1, r):
    """Outline points of a rounded rectangle (counter-clockwise)."""
    r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = []
    pts += _arc(x1 - r, y0 + r, r, -math.pi / 2, 0.0, 4)
    pts += _arc(x1 - r, y1 - r, r, 0.0, math.pi / 2, 4)
    pts += _arc(x0 + r, y1 - r, r, math.pi / 2, math.pi, 4)
    pts += _arc(x0 + r, y0 + r, r, math.pi, 1.5 * math.pi, 4)
    return pts


def _fan(p, center, pts, color, closed=True):
    ring = pts + pts[:1] if closed else pts
    tris = []
    for a, b in zip(ring, ring[1:]):
        tris += [center, a, b]
    p.tris(tris, color)


def round_rect(p, x0, y0, x1, y1, r, color):
    _fan(p, ((x0 + x1) / 2, (y0 + y1) / 2), _round_poly(x0, y0, x1, y1, r), color)


def round_frame(p, x0, y0, x1, y1, r, color, width=1.0):
    pts = _round_poly(x0, y0, x1, y1, r)
    ring = pts + pts[:1]
    p.lines([c for a, b in zip(ring, ring[1:]) for c in (a, b)], color, width)


def _text_w(text, size):
    blf.size(0, size)
    return blf.dimensions(0, text)[0]


def _text(x, y, text, size, color):
    blf.size(0, size)
    blf.color(0, *color)
    blf.position(0, x, y, 0)
    blf.draw(0, text)


# Icon sizes (multiplied by the UI scale)
KEY_H = 16.0
KEY_FONT = 9.5
MOUSE_W = 13.0
MOUSE_H = 19.0
PLUS_W = 9.0
DRAG_W = 16.0


def _key_w(text, s):
    return max(KEY_H * s, _text_w(text, KEY_FONT * s) + 9.0 * s)


def _layout(toks, s):
    """For each icon (icon, x offset, whether a "+" follows it), and the total width. A "+" goes between a
    modifier key and the key / mouse after it.
    """
    out, x = [], 0.0
    for i, tok in enumerate(toks):
        kind = tok[0]
        if kind == 'key':
            w = _key_w(tok[1], s)
        elif kind == 'mouse':
            w = MOUSE_W * s
            if tok[2] == 'drag':
                w += 2.5 * s + DRAG_W * s
            elif tok[2] == 'double':
                w += 2.5 * s + _text_w("×2", 10.0 * s) + 1.0 * s
        elif kind == 'wheel':
            w = MOUSE_W * s + 8.0 * s
        elif kind == 'drag':
            w = DRAG_W * s
        elif kind == 'x2':
            w = _text_w("×2", 10.0 * s) + 1.0 * s
        elif kind == 'hold':
            w = _text_w("hold", 8.5 * s) + 9.0 * s
        elif kind == 'btn':
            w = _text_w(tok[1], 9.5 * s) + 14.0 * s
        else:
            w = _text_w(tok[1], 10.5 * s)
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        plus = kind == 'key' and nxt is not None and nxt[0] in ('key', 'mouse', 'wheel')
        out.append((tok, x, w, plus))
        x += w
        if nxt is not None:
            x += PLUS_W * s if plus else 3.0 * s
    return out, x


def tokens_width(toks, s):
    return _layout(toks, s)[1] if toks else 0.0


def _draw_key(p, x, ymid, text, s, alpha):
    w = _key_w(text, s)
    y0, y1 = ymid - KEY_H * s / 2, ymid + KEY_H * s / 2
    round_rect(p, x, y0, x + w, y1, 3.5 * s, (0.50, 0.50, 0.52, alpha))            # side of the key (looks like a key)
    round_rect(p, x, y0 + 2.0 * s, x + w, y1, 3.5 * s, (0.90, 0.90, 0.92, alpha))  # key top
    tw = _text_w(text, KEY_FONT * s)
    _text(x + (w - tw) / 2, y0 + 5.2 * s, text, KEY_FONT * s, (0.08, 0.08, 0.09, alpha))


def _draw_mouse(p, x, ymid, which, s, accent, alpha):
    """Mouse: a capsule-shaped body with the two buttons in its upper half; the button to press (or the middle
    button / wheel) lights up.
    """
    w, h = MOUSE_W * s, MOUSE_H * s
    r = w / 2
    y0, y1 = ymid - h / 2, ymid + h / 2
    xc, ys = x + r, y1 - r
    split = y1 - h * 0.46  # lower edge of the two buttons
    body = _arc(xc, y1 - r, r, 0.0, math.pi, 10) + _arc(xc, y0 + r, r, math.pi, 2 * math.pi, 10)
    _fan(p, (xc, ymid), body, (0.14, 0.14, 0.15, alpha))
    hot = (accent[0], accent[1], accent[2], alpha)
    if which in ('L', 'R'):
        # The whole button to press lights up (a quarter circle + the piece below it)
        if which == 'L':
            pts = [(xc, split), (x, split), (x, ys)] + _arc(xc, ys, r, math.pi, math.pi / 2, 6)
            c = (x + r * 0.5, (split + y1) / 2)
        else:
            pts = [(xc, split), (xc, y1)] + _arc(xc, ys, r, math.pi / 2, 0.0, 6) + [(x + w, split)]
            c = (xc + r * 0.5, (split + y1) / 2)
        _fan(p, c, pts, hot)
    white = (0.92, 0.92, 0.92, alpha)
    ring = body + body[:1]
    p.lines([c for a, b in zip(ring, ring[1:]) for c in (a, b)], white, 1.3)
    p.lines([(x, split), (x + w, split), (xc, split), (xc, y1)], white, 1.1)
    wc = hot if which == 'M' else (0.14, 0.14, 0.15, alpha)  # middle button / wheel
    p.rect(xc - 1.6 * s, split + 2.0 * s, xc + 1.6 * s, y1 - 3.0 * s, wc)
    p.lines([(xc - 1.6 * s, split + 2.0 * s), (xc + 1.6 * s, split + 2.0 * s), (xc + 1.6 * s, split + 2.0 * s),
             (xc + 1.6 * s, y1 - 3.0 * s), (xc + 1.6 * s, y1 - 3.0 * s), (xc - 1.6 * s, y1 - 3.0 * s),
             (xc - 1.6 * s, y1 - 3.0 * s), (xc - 1.6 * s, split + 2.0 * s)], white, 1.0)
    if which not in ('L', 'R', 'M'):
        _text(xc - 2.5 * s, y0 + 2.5 * s, which, 7.5 * s, hot)


def _draw_drag(p, x, ymid, s, accent, alpha):
    """Drag: a dashed tail with an arrowhead."""
    c = (accent[0], accent[1], accent[2], alpha)
    segs = [(x + 1.5 * s, x + 4.0 * s), (x + 6.0 * s, x + 8.5 * s), (x + 10.0 * s, x + 12.0 * s)]
    p.lines([pt for a, b in segs for pt in ((a, ymid), (b, ymid))], c, 1.6)
    tip = x + DRAG_W * s - 0.5 * s
    p.tris([(tip, ymid), (tip - 5.0 * s, ymid + 3.6 * s), (tip - 5.0 * s, ymid - 3.6 * s)], c)


def draw_tokens(p, x, ymid, toks, s, accent, alpha=1.0):
    """Draw one group of key icons; returns the width."""
    items, total = _layout(toks, s)
    hot = (accent[0], accent[1], accent[2], alpha)
    for tok, dx, w, plus in items:
        xx = x + dx
        kind = tok[0]
        if kind == 'key':
            _draw_key(p, xx, ymid, tok[1], s, alpha)
        elif kind == 'mouse':
            _draw_mouse(p, xx, ymid, tok[1], s, accent, alpha)
            if tok[2] == 'drag':
                _draw_drag(p, xx + MOUSE_W * s + 2.5 * s, ymid, s, accent, alpha)
            elif tok[2] == 'double':
                _text(xx + MOUSE_W * s + 2.5 * s, ymid - 3.6 * s, "×2", 10.0 * s, hot)
        elif kind == 'wheel':
            _draw_mouse(p, xx, ymid, 'M', s, accent, alpha)
            ax = xx + MOUSE_W * s + 2.0 * s
            p.tris([(ax + 3.0 * s, ymid + 7.0 * s), (ax, ymid + 2.0 * s), (ax + 6.0 * s, ymid + 2.0 * s),
                    (ax + 3.0 * s, ymid - 7.0 * s), (ax, ymid - 2.0 * s), (ax + 6.0 * s, ymid - 2.0 * s)], hot)
        elif kind == 'drag':
            _draw_drag(p, xx, ymid, s, accent, alpha)
        elif kind == 'x2':
            _text(xx, ymid - 3.6 * s, "×2", 10.0 * s, hot)
        elif kind == 'hold':
            round_frame(p, xx + 1.0 * s, ymid - 6.0 * s, xx + w - 1.0 * s, ymid + 6.0 * s, 6.0 * s,
                        (0.75, 0.75, 0.75, alpha), 1.0)
            _text(xx + 4.5 * s, ymid - 3.0 * s, "hold", 8.5 * s, (0.8, 0.8, 0.8, alpha))
        elif kind == 'btn':
            p.rect(xx, ymid - 8.0 * s, xx + w, ymid + 8.0 * s, (0.18, 0.18, 0.18, alpha))
            round_frame(p, xx, ymid - 8.0 * s, xx + w, ymid + 8.0 * s, 1.0, hot, 1.2)
            _text(xx + 7.0 * s, ymid - 3.4 * s, tok[1], 9.5 * s, (1.0, 1.0, 1.0, alpha))
        else:
            _text(xx, ymid - 3.6 * s, tok[1], 10.5 * s, (0.75, 0.75, 0.75, alpha))
        if plus:
            _text(xx + w + 2.0 * s, ymid - 3.6 * s, "+", 10.0 * s, (0.7, 0.7, 0.7, alpha))
    return total


def _spec(spec):
    return ('txt', spec) if isinstance(spec, str) else spec


def spec_tokens(spec, binds):
    return keymap.spec_tokens(_spec(spec), binds)


# ---------------------------------------------------------------- Hint panel at the top

def draw_hud(p, w, h, mode, hints, status, bounds=None, show_hints=True, fade=False, offset=(0.0, 0.0),
             binds=None, footer=FOOTER, zoom=1.0, resize_hot=False):
    """Mode frame + the hint panel at the top.

    hints: [(spec, description)]; for spec see keymap.spec_tokens (the old plain text works too).
    Returns {"tabs": [(mode, x0, y0, x1, y1)], "rect": tab bar, "panel": the whole panel, "grip": grip,
             "offset": the offset actually used (dragging out of the 3D viewport is blocked),
             "resize": the resize handle in the bottom right corner}.
    zoom: size of the panel (set by the user dragging the bottom right corner); resize_hot: the cursor is on the
    handle / a resize is in progress (the handle lights up).
    The tab bar swallows clicks; a click on the hints part still draws on the model, and the hints fade while the
    mouse is over them (fade).
    """
    s0 = p.scale
    s = s0 * zoom
    color = MODE_COLORS[mode]
    left, right, top = bounds if bounds is not None else (0.0, float(w), float(h))
    binds = binds or keymap.bindings()

    # Frame (does not scale with the panel)
    m = 2.0 * s0
    p.lines([(m, m), (w - m, m), (w - m, m), (w - m, h - m),
             (w - m, h - m), (m, h - m), (m, h - m), (m, m)], color, 4.0)

    # ---- Measure the sizes
    title = "PAINTOPO"
    tab_pad, gap, tab_h, inner = 9.0 * s, 4.0 * s, 25.0 * s, 9.0 * s
    grip_w = 16.0 * s
    title_w = _text_w(title, 12.5 * s)
    tabs = []
    for aid, m_, label in MODE_TABS:
        toks = keymap.tokens(binds[aid], 'click')
        tabs.append((m_, toks, label, tokens_width(toks, s * 0.9) + 6.0 * s + _text_w(label, 12.5 * s) + 2 * tab_pad))
    bar_w = grip_w + title_w + 14.0 * s + sum(t[3] for t in tabs) + gap * (len(tabs) - 1)

    rows = [(spec_tokens(sp, binds), text) for sp, text in hints]
    row_h = 23.0 * s
    col_gap, col_sep = 8.0 * s, 24.0 * s
    half = (len(rows) + 1) // 2 if len(rows) > 4 else len(rows)
    cols = [rows[:half], rows[half:]] if half < len(rows) else [rows]

    def col_size(c):
        return (max((tokens_width(t, s) for t, _a in c), default=0.0),
                max((_text_w(a, 10.5 * s) for _t, a in c), default=0.0))

    sizes = [col_size(c) for c in cols]
    # The width is always measured with the full hints: the tabs do not shift when the hints are hidden, and
    # clicking the same spot again opens them
    hint_w = sum(kw + col_gap + aw for kw, aw in sizes) + col_sep * (len(cols) - 1)
    foot = [(spec_tokens(sp, binds), text) for sp, text in footer]
    foot_items = [tokens_width(t, s) + 5.0 * s + _text_w(a, 10.0 * s) for t, a in foot]
    foot_w = sum(foot_items) + 16.0 * s * len(foot_items) + _text_w(FOOTER_NOTE, 9.5 * s)
    body_w = max(_text_w(status, 10.5 * s), hint_w, foot_w)
    panel_w = max(bar_w, body_w) + 2 * inner
    n_rows = max(len(c) for c in cols) if show_hints and rows else 0
    body_h = row_h * (1 + n_rows + (1 if n_rows else 0)) + 8.0 * s

    sep_y = top - 8.0 * s - 0.6 * inner - tab_h
    py1 = sep_y + tab_h + 0.6 * inner
    py0 = sep_y - body_h
    cx = (left + right) / 2.0
    px0 = cx - panel_w / 2.0
    if panel_w + 8.0 * s <= right - left:
        px0 = max(left + 4.0 * s, min(px0, right - 4.0 * s - panel_w))
    # The offset the user dragged it by (kept inside the 3D viewport)
    ox, oy = offset
    nx0 = min(max(px0 + ox, 4.0 * s), max(4.0 * s, w - 4.0 * s - panel_w))
    dy = min(max(oy, 4.0 * s - py0), h - 4.0 * s - py1)
    used = (nx0 - px0, dy)
    px0 = nx0
    px1 = px0 + panel_w
    sep_y += dy
    py0 += dy
    py1 += dy

    # ---- Background, grip, tabs
    k = 0.3 if fade else 1.0  # opacity of the hints part
    round_rect(p, px0, sep_y, px1, py1, 5.0 * s, (0.07, 0.07, 0.07, 0.9))
    p.rect(px0, py0, px1, sep_y, (0.07, 0.07, 0.07, 0.74 * k))
    text_y = sep_y + (tab_h - 9.0 * s) / 2.0
    gx = (px0 + px1) / 2.0 - bar_w / 2.0  # tabs centered as one group: hint length (e.g. curve edit) never shifts them
    for i in range(2):
        for j in range(3):
            dx, dy_ = gx + 4.0 * s + i * 5.0 * s, sep_y + tab_h / 2 - 5.0 * s + j * 5.0 * s
            p.rect(dx - 1.1 * s, dy_ - 1.1 * s, dx + 1.1 * s, dy_ + 1.1 * s, (0.65, 0.65, 0.65, 1.0))
    _text(gx + grip_w, text_y, title, 12.5 * s, (1.0, 1.0, 1.0, 0.95))
    x = gx + grip_w + title_w + 14.0 * s
    grip = (px0, sep_y, x - 4.0 * s, py1)
    tab_rects = []
    for m_, toks, label, wd in tabs:
        on = m_ == mode
        if on:
            p.rect(x, sep_y, x + wd, sep_y + tab_h, color)
        else:
            p.rect(x, sep_y + 3.0 * s, x + wd, sep_y + tab_h, (0.24, 0.24, 0.24, 1.0))
        ym = sep_y + tab_h / 2 + (0.0 if on else 1.5 * s)
        tw = draw_tokens(p, x + tab_pad, ym, toks, s * 0.9, (0.1, 0.1, 0.1, 1.0) if on else color)
        _text(x + tab_pad + tw + 6.0 * s, text_y, label, 12.5 * s,
              (0.05, 0.05, 0.05, 1.0) if on else (0.78, 0.78, 0.78, 1.0))
        tab_rects.append((m_, x, sep_y, x + wd, sep_y + tab_h))
        x += wd + gap
    p.rect(px0, sep_y - 1.0 * s, px1, sep_y + 1.0 * s, color)  # line below the tabs, ties the hints to this tab

    # ---- Status, key hints
    def mid(i):
        return sep_y - 4.0 * s - i * row_h - row_h * 0.5

    _text(px0 + inner, mid(0) - 3.6 * s, status, 10.5 * s, (color[0], color[1], color[2], k))
    if n_rows:
        cx0 = px0 + inner
        for c, (kw, aw) in zip(cols, sizes):
            for i, (toks, action) in enumerate(c, start=1):
                draw_tokens(p, cx0, mid(i), toks, s, color, 0.95 * k)
                _text(cx0 + kw + col_gap, mid(i) - 3.6 * s, action, 10.5 * s, (0.93, 0.93, 0.93, k))
            cx0 += kw + col_gap + aw + col_sep
        yf = mid(n_rows + 1)
        p.rect(px0 + inner, yf + row_h * 0.5 - 0.5 * s, px1 - inner, yf + row_h * 0.5 + 0.5 * s,
               (0.35, 0.35, 0.35, 0.8 * k))
        fx = px0 + inner
        for (toks, text), iw in zip(foot, foot_items):
            tw = draw_tokens(p, fx, yf, toks, s, color, 0.9 * k)
            _text(fx + tw + 5.0 * s, yf - 3.4 * s, text, 10.0 * s, (0.8, 0.8, 0.8, k))
            fx += iw + 16.0 * s
        _text(fx, yf - 3.2 * s, FOOTER_NOTE, 9.5 * s, (0.55, 0.55, 0.55, k))

    # ---- Resize handle in the bottom right corner: three diagonal lines (still easy to grab on a tiny panel)
    R = max(14.0 * s0, 12.0 * s)
    rx1, ry0 = px1 - 2.0 * s0, py0 + 2.0 * s0
    hc = (color[0], color[1], color[2], 1.0) if resize_hot else (0.75, 0.75, 0.75, max(k, 0.7))
    segs = []
    for f in (0.3, 0.6, 0.9):
        segs += [(rx1 - R * f, ry0), (rx1, ry0 + R * f)]
    p.lines(segs, hc, 1.6 if resize_hot else 1.3)
    return {"tabs": tab_rects, "rect": (px0, sep_y, px1, py1), "panel": (px0, py0, px1, py1), "grip": grip,
            "offset": used, "resize": (px1 - R - 2.0 * s0, py0, px1, py0 + R + 2.0 * s0)}
