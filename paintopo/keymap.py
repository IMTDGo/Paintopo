"""按鍵設定：Retopo Mode 裡每個動作用哪個鍵（偏好設定裡可以改），以及把使用者的按鍵翻成工具認得的事件。

每個動作有「原本的按法」（工具程式裡寫死的那個，例如切片 = Alt+左鍵），和使用者設定的按法。
operator 收到事件先交給 Translator：
  - 指令（離開、切模式、確認、復原、取消、背面剔除）：回傳要做哪個指令
  - 工具手勢（滑鼠按鍵）：把使用者的按法翻成原本的按法交給工具；按住期間的移動、放開也跟著翻
  - 滾輪：只換修飾鍵
  - 只按著修飾鍵（Shift / Ctrl 的預覽）：按法換了修飾鍵的，預覽也跟著換
沒改過的動作，事件原封不動交給工具。
Drag：要按住拖曳才觸發（沒移動就放開不算），同一個鍵可以分成「點一下」和「拖曳」兩種用途。
"""

import time
from typing import NamedTuple

import bpy


class Binding(NamedTuple):
    type: str            # Blender 的事件種類（LEFTMOUSE、TAB、A…）；滾輪是 WHEEL（上下都算）
    ctrl: bool = False
    shift: bool = False
    alt: bool = False
    drag: bool = False   # 要按住拖曳才觸發

    @property
    def mods(self):
        return (self.ctrl, self.shift, self.alt)

    @property
    def combo(self):
        return (self.type, self.ctrl, self.shift, self.alt)


class Action(NamedTuple):
    id: str
    kind: str      # 'cmd' 指令 / 'tool' 工具手勢 / 'wheel' 滾輪
    scope: str     # 'ALL' 兩種模式 / 'POINT' / 'FACE'
    default: Binding
    label: str


B = Binding
ACTIONS = (
    # ---- 一般
    Action("exit", 'cmd', 'ALL', B('TAB'), "Leave Retopo Mode"),
    Action("mode_point", 'cmd', 'ALL', B('ONE'), "Point mode"),
    Action("mode_face", 'cmd', 'ALL', B('TWO'), "Face mode"),
    Action("confirm", 'cmd', 'ALL', B('RET'), "Confirm: knife cut, hole fill, strip, Face patches"),
    Action("undo", 'cmd', 'ALL', B('Z', ctrl=True), "Undo"),
    Action("undo2", 'cmd', 'ALL', B('BACK_SPACE'), "Undo (second key)"),
    Action("cancel", 'cmd', 'ALL', B('ESC'), "Cancel: the knife, the selection, or the drag in progress"),
    Action("backface", 'cmd', 'ALL', B('B'), "Backface culling on / off (hide faces seen from behind)"),
    # ---- 兩種模式都有
    Action("slice", 'tool', 'ALL', B('LEFTMOUSE', alt=True, drag=True), "Slice: a ring of quads round the model"),
    Action("knife", 'tool', 'ALL', B('RIGHTMOUSE'),
           "Knife point (Face mode: on a guide = delete that guide)"),
    Action("mark", 'tool', 'ALL', B('LEFTMOUSE', ctrl=True, shift=True),
           "Mark points / edges / faces (drag = more), release = delete"),
    Action("wheel_shift", 'wheel', 'ALL', B('WHEEL', shift=True), "Brush size"),
    Action("wheel_ctrl", 'wheel', 'ALL', B('WHEEL', ctrl=True),
           "Point: brush size (strip density while editing a strip) / Face: density"),
    # ---- 點模式
    Action("p_main", 'tool', 'POINT', B('LEFTMOUSE'),
           "Add a point / clear the edge selection; drag a point, edge or face = move it"),
    Action("p_shift", 'tool', 'POINT', B('LEFTMOUSE', shift=True),
           "Fill quad, grow a strip, select border edges, smooth"),
    Action("p_ctrl", 'tool', 'POINT', B('LEFTMOUSE', ctrl=True), "Insert an edge loop"),
    # ---- 面模式
    Action("f_main", 'tool', 'FACE', B('LEFTMOUSE'),
           "Draw a guide; click a guide = add a node; click a hole = fill it"),
    Action("f_ctrl", 'tool', 'FACE', B('LEFTMOUSE', ctrl=True, drag=True), "Move a yellow node"),
    Action("f_shift", 'tool', 'FACE', B('LEFTMOUSE', shift=True), "Smooth"),
    Action("f_delnode", 'tool', 'FACE', B('RIGHTMOUSE', ctrl=True), "Delete a node"),
)
ACTION = {a.id: a for a in ACTIONS}
SECTIONS = (  # 偏好設定裡的分組：(標題, 圖示, scope)
    ("General", 'PREFERENCES', ('exit', 'mode_point', 'mode_face', 'confirm', 'undo', 'undo2', 'cancel', 'backface')),
    ("Both modes", 'MOD_REMESH', ('slice', 'knife', 'mark', 'wheel_shift', 'wheel_ctrl')),
    ("Point mode", 'VERTEXSEL', ('p_main', 'p_shift', 'p_ctrl')),
    ("Face mode", 'FACESEL', ('f_main', 'f_ctrl', 'f_shift', 'f_delnode')),
)
ALIASES = {"confirm": (('NUMPAD_ENTER', False, False, False),)}  # 預設鍵沒改時一起有效的別名
REPEAT = {"undo", "undo2"}   # 按住會連發的指令
ANYWHERE = {"undo", "undo2"}  # 滑鼠在別的編輯器也有效（不讓 Blender 自己復原，蓋掉工具手上的網格）

MOVE = {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}
MOD_KEYS = {'LEFT_SHIFT': 1, 'RIGHT_SHIFT': 1, 'LEFT_CTRL': 0, 'RIGHT_CTRL': 0, 'LEFT_ALT': 2, 'RIGHT_ALT': 2}
WHEELS = {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}
BUTTONS = {'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE', 'BUTTON4MOUSE', 'BUTTON5MOUSE', 'BUTTON6MOUSE', 'BUTTON7MOUSE'}
IGNORE = MOVE | {'TIMER', 'TIMER0', 'TIMER1', 'TIMER2', 'TIMER_JOBS', 'TIMER_AUTOSAVE', 'TIMER_REPORT',
                 'TIMERREGION', 'WINDOW_DEACTIVATE', 'TEXTINPUT', 'NONE', 'ACTIONZONE_AREA', 'ACTIONZONE_REGION',
                 'ACTIONZONE_FULLSCREEN', 'XR_ACTION', 'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE',
                 'MOUSESMARTZOOM', 'PEN', 'ERASER'}

# ---------------------------------------------------------------- 存在哪裡

_test_overrides = {}  # 沒有偏好設定時（從原始碼註冊、背景測試）用這裡
_version = [0]        # 按鍵改了就加一，Translator 看到就重建
_hud_offset = [0.0, 0.0]
_hud_scale = [1.0]
HUD_SCALE_MIN, HUD_SCALE_MAX = 0.5, 2.0
capturing = None      # 偏好設定裡正在等使用者按鍵的動作


def _prefs():
    try:
        addon = bpy.context.preferences.addons.get(__package__)
        return addon.preferences if addon is not None else None
    except (AttributeError, ReferenceError):
        return None


def version():
    return _version[0]


def bump():
    _version[0] += 1


def bindings():
    """目前每個動作的按法：{id: Binding}（沒改過的用預設）。"""
    out = {a.id: a.default for a in ACTIONS}
    p = _prefs()
    if p is not None:
        for it in getattr(p, "bindings", ()):
            if it.name in out and it.type:
                out[it.name] = Binding(it.type, it.ctrl, it.shift, it.alt, it.drag)
    out.update({k: v for k, v in _test_overrides.items() if k in out})
    return out


def binding(aid):
    return bindings()[aid]


def set_binding(aid, b):
    """改一個動作的按法；和預設一樣就拿掉自訂（回到預設）。"""
    a = ACTION[aid]
    p = _prefs()
    if p is None:
        if b == a.default:
            _test_overrides.pop(aid, None)
        else:
            _test_overrides[aid] = b
        bump()
        return
    items = p.bindings
    idx = next((i for i, it in enumerate(items) if it.name == aid), -1)
    if b == a.default:
        if idx >= 0:
            items.remove(idx)
    else:
        it = items[idx] if idx >= 0 else items.add()
        it.name = aid
        it.type, it.ctrl, it.shift, it.alt, it.drag = b.type, b.ctrl, b.shift, b.alt, b.drag
    bump()


def reset(aid=None):
    for a in ACTIONS:
        if aid is None or a.id == aid:
            set_binding(a.id, a.default)


def hud_offset():
    p = _prefs()
    if p is not None and hasattr(p, "hud_offset"):
        return (float(p.hud_offset[0]), float(p.hud_offset[1]))
    return tuple(_hud_offset)


def set_hud_offset(x, y):
    _hud_offset[:] = [x, y]
    p = _prefs()
    if p is not None and hasattr(p, "hud_offset"):
        p.hud_offset = (x, y)


def hud_scale():
    """提示介面的大小（1 = 預設）。"""
    p = _prefs()
    if p is not None and hasattr(p, "hud_scale"):
        return float(p.hud_scale)
    return _hud_scale[0]


def set_hud_scale(v):
    v = min(max(float(v), HUD_SCALE_MIN), HUD_SCALE_MAX)
    _hud_scale[0] = v
    p = _prefs()
    if p is not None and hasattr(p, "hud_scale"):
        p.hud_scale = v
    return v


def conflicts(binds=None):
    """同一個模式裡按法一樣（含 Drag）的動作：{id: [跟它衝突的 id]}。"""
    binds = binds or bindings()
    out = {}
    for i, a in enumerate(ACTIONS):
        for b in ACTIONS[i + 1:]:
            if a.scope != 'ALL' and b.scope != 'ALL' and a.scope != b.scope:
                continue
            if binds[a.id] == binds[b.id]:
                out.setdefault(a.id, []).append(b.id)
                out.setdefault(b.id, []).append(a.id)
    return out


# ---------------------------------------------------------------- 顯示用的名字

_NAMES = {
    'LEFTMOUSE': "LMB", 'RIGHTMOUSE': "RMB", 'MIDDLEMOUSE': "MMB", 'BUTTON4MOUSE': "Mouse 4",
    'BUTTON5MOUSE': "Mouse 5", 'BUTTON6MOUSE': "Mouse 6", 'BUTTON7MOUSE': "Mouse 7", 'WHEEL': "Wheel",
    'RET': "Enter", 'NUMPAD_ENTER': "Num Enter", 'BACK_SPACE': "Backspace", 'ESC': "Esc", 'TAB': "Tab",
    'SPACE': "Space", 'DEL': "Delete", 'ZERO': "0", 'ONE': "1", 'TWO': "2", 'THREE': "3", 'FOUR': "4",
    'FIVE': "5", 'SIX': "6", 'SEVEN': "7", 'EIGHT': "8", 'NINE': "9", 'LEFT_ARROW': "Left", 'RIGHT_ARROW': "Right",
    'UP_ARROW': "Up", 'DOWN_ARROW': "Down", 'PAGE_UP': "PgUp", 'PAGE_DOWN': "PgDn", 'ACCENT_GRAVE': "`",
    'MINUS': "-", 'EQUAL': "=", 'LEFT_BRACKET': "[", 'RIGHT_BRACKET': "]", 'SEMI_COLON': ";", 'QUOTE': "'",
    'COMMA': ",", 'PERIOD': ".", 'SLASH': "/", 'BACK_SLASH': "\\", 'HOME': "Home", 'END': "End",
    'INSERT': "Insert", 'CAPSLOCK': "Caps Lock", 'OSKEY': "OS",
}


def type_name(t):
    if t in _NAMES:
        return _NAMES[t]
    try:
        it = bpy.types.Event.bl_rna.properties["type"].enum_items.get(t)
        if it is not None and it.name:
            return it.name
    except (AttributeError, KeyError):
        pass
    return t.replace("_", " ").title()


def combo_text(b):
    """「Ctrl Shift A」這種寫法（偏好設定的按鈕上）。"""
    parts = [n for on, n in zip(b.mods, ("Ctrl", "Shift", "Alt")) if on]
    return " ".join(parts + [type_name(b.type)])


def tokens(b, qual=None):
    """提示介面要畫的圖示：[('key', 字) / ('mouse', 'L'|'R'|'M'|'4'…, 手勢) / ('wheel',) / ('drag',) / ('x2',) / ('hold',)]。

    qual：'click' / 'drag' / 'double' / 'hold'（只按著修飾鍵）/ None。綁定設了 Drag 時一律畫成拖曳。
    """
    out = [('key', n) for on, n in zip(b.mods, ("Ctrl", "Shift", "Alt")) if on]
    if qual == 'hold':
        if not out:
            out.append(('key', type_name(b.type)))
        out.append(('hold',))
        return out
    gesture = 'drag' if (b.drag or qual == 'drag') else ('double' if qual == 'double' else 'click')
    t = b.type
    if t in BUTTONS:
        which = {'LEFTMOUSE': 'L', 'RIGHTMOUSE': 'R', 'MIDDLEMOUSE': 'M'}.get(t, t[6])
        out.append(('mouse', which, gesture))
    elif t == 'WHEEL':
        out.append(('wheel',))
    else:
        out.append(('key', type_name(t)))
        if gesture == 'drag':
            out.append(('drag',))
        elif gesture == 'double':
            out.append(('x2',))
    return out


def spec_tokens(spec, binds=None):
    """提示列的 spec → 圖示。spec：('act', id, 手勢) / ('btn', 字) / ('txt', 字)。"""
    kind = spec[0]
    if kind == 'act':
        b = (binds or bindings())[spec[1]]
        return tokens(b, spec[2] if len(spec) > 2 else None)
    if kind == 'btn':
        return [('btn', spec[1])]
    return [('txt', spec[1])]


def spec_text(spec, binds=None):
    """提示列的 spec → 純文字（狀態列用）。"""
    if spec[0] != 'act':
        return spec[1]
    b = (binds or bindings())[spec[1]]
    qual = spec[2] if len(spec) > 2 else None
    mods = [n for on, n in zip(b.mods, ("Ctrl", "Shift", "Alt")) if on]
    if qual == 'hold':
        return "+".join(mods or [type_name(b.type)]) + " (hold)"
    text = "+".join(mods + [type_name(b.type)])
    if b.drag or qual == 'drag':
        text += " drag"
    elif qual == 'double':
        text += " double-click"
    return text


# ---------------------------------------------------------------- 翻譯事件

class Ev:
    """工具看到的事件（翻過的或原本的）：和 Blender 的 Event 一樣的欄位。"""
    __slots__ = ("type", "value", "ctrl", "shift", "alt", "mouse_x", "mouse_y", "double", "is_repeat")

    def __init__(self, type, value, ctrl=False, shift=False, alt=False, mouse_x=0, mouse_y=0,
                 double=False, is_repeat=False):
        self.type, self.value = type, value
        self.ctrl, self.shift, self.alt = ctrl, shift, alt
        self.mouse_x, self.mouse_y = mouse_x, mouse_y
        self.double, self.is_repeat = double, is_repeat

    @classmethod
    def of(cls, e):
        """Blender 的事件 → Ev；DOUBLE_CLICK 變成帶 double 的 PRESS。"""
        v = e.value
        double = bool(getattr(e, "double", False))
        if v == 'DOUBLE_CLICK':
            v, double = 'PRESS', True
        return cls(e.type, v, bool(e.ctrl), bool(e.shift), bool(e.alt), int(getattr(e, "mouse_x", 0)),
                   int(getattr(e, "mouse_y", 0)), double, bool(getattr(e, "is_repeat", False)))

    def but(self, **kw):
        e = Ev(self.type, self.value, self.ctrl, self.shift, self.alt, self.mouse_x, self.mouse_y,
               self.double, self.is_repeat)
        for k, v in kw.items():
            setattr(e, k, v)
        return e

    def with_mods(self, m):
        if (self.ctrl, self.shift, self.alt) == tuple(m):
            return self
        return self.but(ctrl=m[0], shift=m[1], alt=m[2])


def raw_mods(e):
    """事件當下按著的修飾鍵（修飾鍵本身的按下 / 放開也算進去）。"""
    m = [bool(e.ctrl), bool(e.shift), bool(e.alt)]
    i = MOD_KEYS.get(e.type)
    if i is not None and e.value in ('PRESS', 'RELEASE'):
        m[i] = e.value == 'PRESS'
    return tuple(m)


class _Table:
    """一個模式的按鍵表。"""

    def __init__(self, mode, binds):
        self.binds = binds
        acts = [a for a in ACTIONS if a.scope in ('ALL', mode)]
        self.acts = acts
        self.press = {}
        for a in acts:
            b = binds[a.id]
            slot = self.press.setdefault(b.combo, {})
            slot.setdefault('drag' if b.drag else 'click', a)  # 衝突時先定義的贏（偏好設定裡會標紅）
        for aid, combos in ALIASES.items():
            a = ACTION[aid]
            if a in acts and binds[aid] == a.default:
                for c in combos:
                    self.press.setdefault(c, {}).setdefault('click', a)
        # 原本的按法已經沒有任何動作用了（被改走）：滑鼠的放行給 Blender，鍵盤的吃掉
        self.freed = {}
        for a in acts:
            c = a.default.combo
            if c not in self.press:
                self.freed[c] = a
        # 只按著修飾鍵時的預覽：使用者的修飾鍵 → 原本的修飾鍵（左鍵的工具手勢）
        self.hover = {}
        canon_lmb = set()
        for a in acts:
            if a.kind == 'tool' and a.default.type == 'LEFTMOUSE':
                canon_lmb.add(a.default.mods)
                b = binds[a.id]
                if b.type == 'LEFTMOUSE':
                    self.hover.setdefault(b.mods, a.default.mods)
        self.hover_freed = {m for m in canon_lmb if m not in self.hover}
        self.wheel = {}
        for a in acts:
            if a.kind == 'wheel':
                self.wheel.setdefault(binds[a.id].mods, a.default.mods)
        self.wheel_freed = {a.default.mods for a in acts if a.kind == 'wheel'} - set(self.wheel)
        self.cancel = binds["cancel"].combo

    def hover_mods(self, m):
        if m in self.hover:
            return self.hover[m]
        if m in self.hover_freed:
            return (False, False, False)
        return m


class _Held:
    __slots__ = ("trigger", "kind", "act", "pending", "press", "drag_act", "click_act", "remap", "canon")

    def __init__(self, trigger, kind, act=None, pending=False, press=None, drag_act=None, click_act=None):
        self.trigger, self.kind, self.act = trigger, kind, act
        self.pending, self.press = pending, press
        self.drag_act, self.click_act = drag_act, click_act
        self.remap = False
        self.canon = None


class Translator:
    """使用者的按鍵 → [(種類, 內容)]：('event', Ev) 交給工具、('cmd', id) 執行指令、
    ('pass',) 放行給 Blender、('swallow',) 吃掉。"""

    def __init__(self):
        self._ver = None
        self._tables = {}
        self.held = None
        self.cur_mods = (False, False, False)  # 上一次交給工具的修飾鍵（預覽用）
        self.threshold_px = 3.0

    def table(self, mode):
        if self._ver != version():
            self._ver = version()
            self._tables = {}
        t = self._tables.get(mode)
        if t is None:
            t = self._tables[mode] = _Table(mode, bindings())
        return t

    def reset(self):
        self.held = None

    def _drag_px(self):
        try:
            inp = bpy.context.preferences.inputs
            return float(getattr(inp, "drag_threshold_mouse", 3)) * bpy.context.preferences.system.ui_scale
        except (AttributeError, ReferenceError):
            return self.threshold_px

    def feed(self, e, mode, busy=False, in_area=True, inside=True):
        tb = self.table(mode)
        if self.held is not None:
            out = self._feed_held(e, tb, busy)
            if out is not None:
                return out
            self.held = None  # 放開的事件掉了（例如在別的視窗放開）：當成新的一下
        t, v = e.type, e.value
        pointer = t in BUTTONS or t in MOVE or t in WHEELS or t.startswith('WHEEL') or t.startswith('TRACKPAD')
        if busy:
            # 工具在拖（例如從面板按鈕開始的）：不開始新的動作，取消鍵照樣翻成 Esc
            if v == 'PRESS' and (t, e.ctrl, e.shift, e.alt) == tb.cancel:
                return [('event', e.but(type='ESC', ctrl=False, shift=False, alt=False))]
            return [('event', e.with_mods(tb.hover_mods(raw_mods(e))))]
        if v == 'PRESS' and t not in MOD_KEYS and t not in IGNORE:
            key = ('WHEEL' if t in WHEELS else t, e.ctrl, e.shift, e.alt)
            slot = tb.press.get(key)
            if slot:
                click, drag = slot.get('click'), slot.get('drag')
                a = drag or click
                if a.kind == 'cmd':
                    if not (in_area or a.id in ANYWHERE):
                        return [('pass',)]
                    if e.is_repeat and a.id not in REPEAT:
                        return [('swallow',)]  # 按住不放的連發：只有復原會連發
                elif not inside:
                    return [('pass',)]
                if a.kind == 'wheel':
                    return [('event', e.with_mods(a.default.mods))]
                if drag is not None and t not in WHEELS:
                    self.held = _Held(t, 'pending', pending=True, press=e, drag_act=drag, click_act=click)
                    return [('swallow',)]
                return self._fire(click, e, tb)
            if key in tb.freed:
                a = tb.freed[key]
                if not in_area:
                    return [('pass',)]
                if t in BUTTONS or t in WHEELS:
                    if e.alt or t == 'MIDDLEMOUSE' or t in WHEELS:
                        return [('pass',)]  # 視角操作交還給 Blender
                return [('swallow',)]
            if not in_area or (pointer and not inside):
                return [('pass',)]
            if t in WHEELS:
                if (e.ctrl, e.shift, e.alt) in tb.wheel_freed:
                    return [('pass',)]
                return [('event', e)]
            if t in {'Z', 'Y'} and e.ctrl:
                return [('swallow',)]  # 工具執行中不讓 Blender 自己復原 / 重做
            return [('event', e)]
        # 移動、修飾鍵、放開
        if not in_area or ((pointer or t in MOD_KEYS) and not inside):
            return [('pass',)]
        m = raw_mods(e)
        c = tb.hover_mods(m)
        if t in MOD_KEYS:
            prev, self.cur_mods = self.cur_mods, c
            if c == m and prev == raw_mods_before(e):
                return [('event', e)]  # 照原樣
            out = []
            for i, (name, side) in enumerate((('LEFT_CTRL', 0), ('LEFT_SHIFT', 1))):
                if prev[side] != c[side]:
                    out.append(('event', e.but(type=name, value='PRESS' if c[side] else 'RELEASE',
                                               ctrl=c[0], shift=c[1], alt=c[2], is_repeat=False)))
            return out or [('event', e.but(type='MOUSEMOVE', value='NOTHING', ctrl=c[0], shift=c[1], alt=c[2]))]
        self.cur_mods = c
        return [('event', e.with_mods(c))]

    def _fire(self, a, e, tb):
        if a.kind == 'cmd':
            self.held = None  # 指令按下就做；放開、連發照一般的事件走
            return [('cmd', a.id)]
        c = a.default
        h = self.held = _Held(e.type, 'tool', a)
        h.canon = c
        h.remap = tb.binds[a.id].combo != c.combo
        self.cur_mods = c.mods
        return [('event', e.but(type=c.type, ctrl=c.ctrl, shift=c.shift, alt=c.alt))]

    def _feed_held(self, e, tb, busy):
        """按住某個鍵期間的事件。回傳 None = 這個按住已經失效，當成新的事件重新處理。"""
        h = self.held
        t, v = e.type, e.value
        if t == h.trigger and v == 'RELEASE':
            self.held = None
            if h.pending:
                if h.click_act is not None:
                    out = self._fire(h.click_act, h.press, tb)
                    if self.held is not None and self.held.kind == 'tool':
                        c = self.held.canon
                        out.append(('event', e.but(type=c.type, ctrl=c.ctrl, shift=c.shift, alt=c.alt)))
                    self.held = None
                    return out
                return [('swallow',)]
            if not h.remap:
                return [('event', e)]
            c = h.canon
            return [('event', e.but(type=c.type, ctrl=c.ctrl, shift=c.shift, alt=c.alt))]
        if t == h.trigger and v == 'PRESS':
            if e.is_repeat:
                return [('swallow',)]  # 按住不放的連發
            return None  # 同一個鍵又按下：上一次的放開沒收到
        if h.pending:
            if t in MOVE:
                p = h.press
                d = ((e.mouse_x - p.mouse_x) ** 2 + (e.mouse_y - p.mouse_y) ** 2) ** 0.5
                if d < self._drag_px():
                    return [('swallow',)]
                a = h.drag_act
                if a.kind == 'cmd':
                    self.held = None
                    return [('cmd', a.id)]
                c = a.default
                h.kind, h.act, h.pending, h.canon = 'tool', a, False, c
                h.remap = tb.binds[a.id].combo != c.combo
                self.cur_mods = c.mods
                press = p.but(type=c.type, ctrl=c.ctrl, shift=c.shift, alt=c.alt)
                move = e.with_mods(c.mods) if h.remap else e
                return [('event', press), ('event', move)]
            if v == 'PRESS' and (t, e.ctrl, e.shift, e.alt) == tb.cancel:
                self.held = None
            return [('swallow',)]
        if v == 'PRESS' and (t, e.ctrl, e.shift, e.alt) == tb.cancel:
            return [('event', e.but(type='ESC', ctrl=False, shift=False, alt=False))]
        if v == 'PRESS' and not busy and t not in MOD_KEYS:
            # 工具沒在拖（例如刀子點下去還沒放開）：指令照樣有效
            slot = tb.press.get(('WHEEL' if t in WHEELS else t, e.ctrl, e.shift, e.alt)) or {}
            a = slot.get('click')
            if a is not None and a.kind == 'cmd' and not (e.is_repeat and a.id not in REPEAT):
                return [('cmd', a.id)]
        if not h.remap:
            return [('event', e)]
        if t in MOD_KEYS:
            return [('swallow',)]  # 按住期間修飾鍵維持原本按法的樣子
        return [('event', e.with_mods(h.canon.mods))]


def raw_mods_before(e):
    """修飾鍵事件發生「之前」按著的修飾鍵。"""
    m = list(raw_mods(e))
    i = MOD_KEYS.get(e.type)
    if i is not None and e.value in ('PRESS', 'RELEASE'):
        m[i] = e.value != 'PRESS'
    return tuple(m)


class DoubleClick:
    """自己判斷雙擊：同一個鍵放開後很快又在差不多的地方按下。

    Blender 有時不會把第二下標成 DOUBLE_CLICK（例如兩下之間有別的鍵盤事件），工具就分不出來；
    這裡用時間和距離再判斷一次，兩種只要一種成立就算雙擊。
    """

    def __init__(self):
        self.last = None  # (種類, 時間, x, y)
        self.after_double = False  # 剛雙擊過：下一次放開不算（連點三下不是兩次雙擊）

    def mark(self, e):
        if e.type not in BUTTONS:
            return e
        now = time.monotonic()
        if e.value == 'RELEASE':
            if self.after_double:
                self.after_double = False
                self.last = None
            else:
                self.last = (e.type, now, e.mouse_x, e.mouse_y)
            return e
        if e.value != 'PRESS':
            return e
        last, self.last = self.last, None
        self.after_double = False
        if e.double:
            self.after_double = True
            return e
        if last is None or last[0] != e.type:
            return e
        try:
            prefs = bpy.context.preferences
            limit = prefs.inputs.mouse_double_click_time / 1000.0
            near = max(float(prefs.inputs.drag_threshold_mouse), 3.0) * prefs.system.ui_scale * 2.0
        except (AttributeError, ReferenceError):
            limit, near = 0.35, 6.0
        if now - last[1] <= limit and ((e.mouse_x - last[2]) ** 2 + (e.mouse_y - last[3]) ** 2) ** 0.5 <= near:
            e.double = True
            self.after_double = True
        return e
