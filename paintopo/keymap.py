"""Key settings: which key each action in Retopo Mode uses (changeable in the preferences), and translating the
user's keys into the events the tool knows.

Every action has its "original binding" (the one hard-coded in the tool code, e.g. slice = Alt+LMB) and the binding
the user set.
The operator hands every event it receives to the Translator first:
  - Commands (leave, switch mode, confirm, undo, cancel, backface culling): it returns which command to run
  - Tool gestures (mouse buttons): the user's binding is translated into the original binding and handed to the
    tool; the moves and the release while it is held are translated too
  - Wheel: only the modifier keys are swapped
  - Modifier keys held alone (the Shift / Ctrl previews): where a binding changed its modifier keys, the preview
    changes with it
For actions that were not changed, the events are handed to the tool untouched.
Drag: fires only on hold and drag (released without moving does not count), so one key can serve two purposes,
"click" and "drag".
"""

import time
from typing import NamedTuple

import bpy


class Binding(NamedTuple):
    type: str            # Blender event type (LEFTMOUSE, TAB, A...); the wheel is WHEEL (up and down both count)
    ctrl: bool = False
    shift: bool = False
    alt: bool = False
    drag: bool = False   # fires only on hold and drag

    @property
    def mods(self):
        return (self.ctrl, self.shift, self.alt)

    @property
    def combo(self):
        return (self.type, self.ctrl, self.shift, self.alt)


class Action(NamedTuple):
    id: str
    kind: str      # 'cmd' command / 'tool' tool gesture / 'wheel' wheel
    scope: str     # 'ALL' both modes / 'POINT' / 'FACE'
    default: Binding
    label: str


B = Binding
ACTIONS = (
    # ---- General
    Action("exit", 'cmd', 'ALL', B('TAB'), "Leave Retopo Mode"),
    Action("mode_point", 'cmd', 'ALL', B('ONE'), "Point mode"),
    Action("mode_face", 'cmd', 'ALL', B('TWO'), "Face mode"),
    Action("confirm", 'cmd', 'ALL', B('RET'), "Confirm: knife cut, hole fill, strip, Face patches"),
    Action("undo", 'cmd', 'ALL', B('Z', ctrl=True), "Undo"),
    Action("undo2", 'cmd', 'ALL', B('BACK_SPACE'), "Undo (second key)"),
    Action("cancel", 'cmd', 'ALL', B('ESC'), "Cancel: the knife, the selection, or the drag in progress"),
    Action("backface", 'cmd', 'ALL', B('B'), "Backface culling on / off (hide faces seen from behind)"),
    # ---- Both modes
    Action("slice", 'tool', 'ALL', B('LEFTMOUSE', alt=True, drag=True), "Slice: a ring of quads round the model"),
    Action("knife", 'tool', 'ALL', B('RIGHTMOUSE'),
           "Knife point (Face mode: on a guide = delete that guide)"),
    Action("mark", 'tool', 'ALL', B('LEFTMOUSE', ctrl=True, shift=True),
           "Mark points / edges / faces (drag = more), release = delete"),
    Action("wheel_shift", 'wheel', 'ALL', B('WHEEL', shift=True), "Brush size"),
    Action("wheel_ctrl", 'wheel', 'ALL', B('WHEEL', ctrl=True),
           "Point: brush size (strip density while editing a strip) / Face: density"),
    # ---- Point mode
    Action("p_main", 'tool', 'POINT', B('LEFTMOUSE'),
           "Add a point / clear the edge selection; drag a point, edge or face = move it"),
    Action("p_shift", 'tool', 'POINT', B('LEFTMOUSE', shift=True),
           "Fill quad, grow a strip, select border edges, smooth"),
    Action("p_ctrl", 'tool', 'POINT', B('LEFTMOUSE', ctrl=True), "Insert an edge loop"),
    # ---- Face mode
    Action("f_main", 'tool', 'FACE', B('LEFTMOUSE'),
           "Draw a guide; click a guide = add a node; click a hole = fill it"),
    Action("f_ctrl", 'tool', 'FACE', B('LEFTMOUSE', ctrl=True, drag=True), "Move a yellow node"),
    Action("f_shift", 'tool', 'FACE', B('LEFTMOUSE', shift=True), "Smooth"),
    Action("f_delnode", 'tool', 'FACE', B('RIGHTMOUSE', ctrl=True), "Delete a node"),
)
ACTION = {a.id: a for a in ACTIONS}
SECTIONS = (  # groups in the preferences: (title, icon, scope)
    ("General", 'PREFERENCES', ('exit', 'mode_point', 'mode_face', 'confirm', 'undo', 'undo2', 'cancel', 'backface')),
    ("Both modes", 'MOD_REMESH', ('slice', 'knife', 'mark', 'wheel_shift', 'wheel_ctrl')),
    ("Point mode", 'VERTEXSEL', ('p_main', 'p_shift', 'p_ctrl')),
    ("Face mode", 'FACESEL', ('f_main', 'f_ctrl', 'f_shift', 'f_delnode')),
)
ALIASES = {"confirm": (('NUMPAD_ENTER', False, False, False),)}  # aliases that also work while the default key is kept
REPEAT = {"undo", "undo2"}   # commands that repeat while the key is held
ANYWHERE = {"undo", "undo2"}  # also with the mouse in another editor (or Blender's own undo overwrites the tool's mesh)

MOVE = {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}
MOD_KEYS = {'LEFT_SHIFT': 1, 'RIGHT_SHIFT': 1, 'LEFT_CTRL': 0, 'RIGHT_CTRL': 0, 'LEFT_ALT': 2, 'RIGHT_ALT': 2}
WHEELS = {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}
BUTTONS = {'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE', 'BUTTON4MOUSE', 'BUTTON5MOUSE', 'BUTTON6MOUSE', 'BUTTON7MOUSE'}
IGNORE = MOVE | {'TIMER', 'TIMER0', 'TIMER1', 'TIMER2', 'TIMER_JOBS', 'TIMER_AUTOSAVE', 'TIMER_REPORT',
                 'TIMERREGION', 'WINDOW_DEACTIVATE', 'TEXTINPUT', 'NONE', 'ACTIONZONE_AREA', 'ACTIONZONE_REGION',
                 'ACTIONZONE_FULLSCREEN', 'XR_ACTION', 'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE',
                 'MOUSESMARTZOOM', 'PEN', 'ERASER'}

# ---------------------------------------------------------------- Where it is stored

_test_overrides = {}  # used when there are no preferences (registered from source, background tests)
_version = [0]        # incremented whenever a key changes; the Translator rebuilds when it sees that
_hud_offset = [0.0, 0.0]
_hud_scale = [1.0]
HUD_SCALE_MIN, HUD_SCALE_MAX = 0.5, 2.0
capturing = None      # the action for which the preferences are waiting for the user to press a key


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
    """The current binding of every action: {id: Binding} (the default where it was not changed)."""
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
    """Change the binding of one action; if it equals the default, the custom one is removed (back to the default)."""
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
    """Size of the hint panel (1 = default)."""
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
    """Actions with the same binding (Drag included) in the same mode: {id: [ids it conflicts with]}."""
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


# ---------------------------------------------------------------- Display names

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
    """The "Ctrl Shift A" notation (on the buttons in the preferences)."""
    parts = [n for on, n in zip(b.mods, ("Ctrl", "Shift", "Alt")) if on]
    return " ".join(parts + [type_name(b.type)])


def tokens(b, qual=None):
    """Icons the hint panel draws: [('key', text) / ('mouse', 'L'|'R'|'M'|'4'..., gesture) / ('wheel',) / ('drag',) /
    ('x2',) / ('hold',)].

    qual: 'click' / 'drag' / 'double' / 'hold' (only the modifier keys held) / None. A binding with Drag set is
    always drawn as a drag.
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
    """Spec of a hint row → icons. spec: ('act', id, gesture) / ('btn', text) / ('txt', text)."""
    kind = spec[0]
    if kind == 'act':
        b = (binds or bindings())[spec[1]]
        return tokens(b, spec[2] if len(spec) > 2 else None)
    if kind == 'btn':
        return [('btn', spec[1])]
    return [('txt', spec[1])]


def spec_text(spec, binds=None):
    """Spec of a hint row → plain text (for the status bar)."""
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


# ---------------------------------------------------------------- Translating events

class Ev:
    """The event as the tool sees it (translated or original): the same fields as Blender's Event."""
    __slots__ = ("type", "value", "ctrl", "shift", "alt", "mouse_x", "mouse_y", "double", "is_repeat")

    def __init__(self, type, value, ctrl=False, shift=False, alt=False, mouse_x=0, mouse_y=0,
                 double=False, is_repeat=False):
        self.type, self.value = type, value
        self.ctrl, self.shift, self.alt = ctrl, shift, alt
        self.mouse_x, self.mouse_y = mouse_x, mouse_y
        self.double, self.is_repeat = double, is_repeat

    @classmethod
    def of(cls, e):
        """Blender event → Ev; DOUBLE_CLICK becomes a PRESS with double set."""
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
    """Modifier keys held at the moment of the event (the press / release of a modifier key itself is counted in)."""
    m = [bool(e.ctrl), bool(e.shift), bool(e.alt)]
    i = MOD_KEYS.get(e.type)
    if i is not None and e.value in ('PRESS', 'RELEASE'):
        m[i] = e.value == 'PRESS'
    return tuple(m)


class _Table:
    """The key table of one mode."""

    def __init__(self, mode, binds):
        self.binds = binds
        acts = [a for a in ACTIONS if a.scope in ('ALL', mode)]
        self.acts = acts
        self.press = {}
        for a in acts:
            b = binds[a.id]
            slot = self.press.setdefault(b.combo, {})
            slot.setdefault('drag' if b.drag else 'click', a)  # conflict: first defined wins (red in the preferences)
        for aid, combos in ALIASES.items():
            a = ACTION[aid]
            if a in acts and binds[aid] == a.default:
                for c in combos:
                    self.press.setdefault(c, {}).setdefault('click', a)
        # Original bindings that no action uses any more (they were rebound): mouse ones pass through to Blender,
        # keyboard ones are swallowed
        self.freed = {}
        for a in acts:
            c = a.default.combo
            if c not in self.press:
                self.freed[c] = a
        # Preview with only modifier keys held: the user's modifier keys → the original ones (the LMB tool gestures)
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
    """The user's keys → [(kind, content)]: ('event', Ev) goes to the tool, ('cmd', id) runs a command,
    ('pass',) passes through to Blender, ('swallow',) swallows it.
    """

    def __init__(self):
        self._ver = None
        self._tables = {}
        self.held = None
        self.cur_mods = (False, False, False)  # the modifier keys last handed to the tool (for the previews)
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
            self.held = None  # the release was lost (e.g. released in another window): treat it as a new press
        t, v = e.type, e.value
        pointer = t in BUTTONS or t in MOVE or t in WHEELS or t.startswith('WHEEL') or t.startswith('TRACKPAD')
        if busy:
            # The tool is dragging (e.g. a drag started from a panel button): no new action is started, and the
            # cancel key is still translated to Esc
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
                        return [('swallow',)]  # key repeat while held: only undo repeats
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
                        return [('pass',)]  # view navigation is handed back to Blender
                return [('swallow',)]
            if not in_area or (pointer and not inside):
                return [('pass',)]
            if t in WHEELS:
                if (e.ctrl, e.shift, e.alt) in tb.wheel_freed:
                    return [('pass',)]
                return [('event', e)]
            if t in {'Z', 'Y'} and e.ctrl:
                return [('swallow',)]  # no Blender undo / redo of its own while the tool is running
            return [('event', e)]
        # Moves, modifier keys, releases
        if not in_area or ((pointer or t in MOD_KEYS) and not inside):
            return [('pass',)]
        m = raw_mods(e)
        c = tb.hover_mods(m)
        if t in MOD_KEYS:
            prev, self.cur_mods = self.cur_mods, c
            if c == m and prev == raw_mods_before(e):
                return [('event', e)]  # as it is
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
            self.held = None  # a command runs on press; its release and repeats are handled like ordinary events
            return [('cmd', a.id)]
        c = a.default
        h = self.held = _Held(e.type, 'tool', a)
        h.canon = c
        h.remap = tb.binds[a.id].combo != c.combo
        self.cur_mods = c.mods
        return [('event', e.but(type=c.type, ctrl=c.ctrl, shift=c.shift, alt=c.alt))]

    def _feed_held(self, e, tb, busy):
        """Events while a key is held. Returns None = the hold has expired: handle the event again as a new one."""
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
                return [('swallow',)]  # key repeat while held
            return None  # the same key pressed again: the previous release never arrived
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
            # The tool is not dragging (e.g. a knife point pressed and not released yet): commands still work
            slot = tb.press.get(('WHEEL' if t in WHEELS else t, e.ctrl, e.shift, e.alt)) or {}
            a = slot.get('click')
            if a is not None and a.kind == 'cmd' and not (e.is_repeat and a.id not in REPEAT):
                return [('cmd', a.id)]
        if not h.remap:
            return [('event', e)]
        if t in MOD_KEYS:
            return [('swallow',)]  # while held, the modifier keys stay as the original binding has them
        return [('event', e.with_mods(h.canon.mods))]


def raw_mods_before(e):
    """The modifier keys held "before" the modifier key event happened."""
    m = list(raw_mods(e))
    i = MOD_KEYS.get(e.type)
    if i is not None and e.value in ('PRESS', 'RELEASE'):
        m[i] = e.value != 'PRESS'
    return tuple(m)


class DoubleClick:
    """Our own double-click check: the same button is pressed again soon after its release, at about the same place.

    Blender sometimes does not flag the second press as DOUBLE_CLICK (e.g. when another keyboard event came
    between the two presses), and then the tool cannot tell; here it is checked once more by time and distance,
    and either of the two ways is enough to count as a double-click.
    """

    def __init__(self):
        self.last = None  # (type, time, x, y)
        self.after_double = False  # just double-clicked: skip the next release (3 clicks are not 2 double-clicks)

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
