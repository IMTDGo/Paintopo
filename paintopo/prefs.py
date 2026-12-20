"""Preferences (Preferences → Add-ons / Extensions → expand Paintopo): changing the keys.

One row per action: what it does | key button (click it, then press the new key; Esc cancels) | Drag (fires only
on hold and drag) | reset to default.
Two actions with the same binding in the same mode are marked red. The key hints are drawn only in the hint panel
at the top of the 3D viewport (they follow the settings made here).
"""

import bpy

from . import keymap


class PAINTOPO_PG_binding(bpy.types.PropertyGroup):
    # name = the action id (the id in keymap.ACTIONS)
    type: bpy.props.StringProperty()
    ctrl: bpy.props.BoolProperty()
    shift: bpy.props.BoolProperty()
    alt: bpy.props.BoolProperty()
    drag: bpy.props.BoolProperty()


def _redraw_prefs():
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type in {'PREFERENCES', 'VIEW_3D'}:
                    area.tag_redraw()
    except (AttributeError, ReferenceError):
        pass


class PAINTOPO_OT_capture_key(bpy.types.Operator):
    """Click, then press the new key or mouse button (hold Ctrl / Shift / Alt for a combo). Esc cancels"""
    bl_idname = "paintopo.capture_key"
    bl_label = "Set Key"
    bl_options = {'INTERNAL'}

    action: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        if self.action not in keymap.ACTION:
            return {'CANCELLED'}
        keymap.capturing = self.action
        context.window_manager.modal_handler_add(self)
        _redraw_prefs()
        return {'RUNNING_MODAL'}

    def _done(self):
        keymap.capturing = None
        _redraw_prefs()

    def modal(self, context, event):
        t, v = event.type, event.value
        if keymap.capturing != self.action:
            return {'CANCELLED'}  # the button of another row was pressed in the meantime
        if t in keymap.IGNORE or t in keymap.MOD_KEYS or v not in {'PRESS', 'DOUBLE_CLICK'}:
            return {'RUNNING_MODAL'}
        if t == 'ESC' and not (event.ctrl or event.shift or event.alt):
            self._done()
            return {'CANCELLED'}
        a = keymap.ACTION[self.action]
        wheel = t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}
        if a.kind == 'wheel':
            if not wheel:
                self.report({'WARNING'}, "This one uses the mouse wheel: hold the modifiers and scroll")
                return {'RUNNING_MODAL'}
            t = 'WHEEL'
        elif wheel or t.startswith('WHEEL') or t.startswith('NDOF') or t.startswith('TRACKPAD'):
            return {'RUNNING_MODAL'}
        old = keymap.binding(self.action)
        keymap.set_binding(self.action, keymap.Binding(t, event.ctrl, event.shift, event.alt,
                                                       old.drag and a.kind != 'wheel'))
        self._done()
        return {'FINISHED'}

    def cancel(self, context):
        self._done()


class PAINTOPO_OT_binding_drag(bpy.types.Operator):
    """Drag: the key only fires when you press it and move the mouse (a plain click does nothing)"""
    bl_idname = "paintopo.binding_drag"
    bl_label = "Drag"
    bl_options = {'INTERNAL'}

    action: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        if self.action not in keymap.ACTION or keymap.ACTION[self.action].kind != 'tool':
            return {'CANCELLED'}
        b = keymap.binding(self.action)
        keymap.set_binding(self.action, b._replace(drag=not b.drag))
        _redraw_prefs()
        return {'FINISHED'}


class PAINTOPO_OT_binding_reset(bpy.types.Operator):
    """Back to the default key (empty = every key)"""
    bl_idname = "paintopo.binding_reset"
    bl_label = "Reset Key"
    bl_options = {'INTERNAL'}

    action: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        keymap.reset(self.action or None)
        _redraw_prefs()
        return {'FINISHED'}


class PAINTOPO_OT_hud_reset(bpy.types.Operator):
    """Put the key hint panel back to the top middle of the viewport, at its normal size"""
    bl_idname = "paintopo.hud_reset"
    bl_label = "Reset Hint Panel"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        keymap.set_hud_offset(0.0, 0.0)
        keymap.set_hud_scale(1.0)
        _redraw_prefs()
        return {'FINISHED'}


def draw_row(layout, aid, binds, clash):
    """One row: what it does | key button | Drag | reset to default."""
    a = keymap.ACTION[aid]
    b = binds[aid]
    row = layout.row(align=False)
    split = row.split(factor=0.5, align=True)
    lab = split.row()
    lab.alert = aid in clash
    lab.label(text=a.label)
    keys = split.split(factor=0.62, align=True)
    keys.alert = aid in clash
    capturing = keymap.capturing == aid
    op = keys.operator(PAINTOPO_OT_capture_key.bl_idname,
                       text="Press a key…" if capturing else keymap.combo_text(b), depress=capturing)
    op.action = aid
    if a.kind == 'tool':
        # Only tool actions tell "click / drag" apart; a command runs on press, and the wheel has no drag
        icon = {'LEFTMOUSE': 'MOUSE_LMB_DRAG', 'RIGHTMOUSE': 'MOUSE_RMB_DRAG', 'MIDDLEMOUSE': 'MOUSE_MMB_DRAG'}.get(
            b.type, 'MOUSE_MOVE')
        op = keys.operator(PAINTOPO_OT_binding_drag.bl_idname, text="Drag", icon=icon, depress=b.drag)
        op.action = aid
    else:
        keys.label(text="")
    r = row.row()
    r.enabled = b != a.default
    op = r.operator(PAINTOPO_OT_binding_reset.bl_idname, text="", icon='LOOP_BACK', emboss=b != a.default)
    op.action = aid
    if aid in clash:
        sub = layout.row()
        sub.alert = True
        names = ", ".join(keymap.ACTION[x].label.split(":")[0].split(";")[0] for x in clash[aid])
        sub.label(text=f"Same key as: {names}", icon='ERROR')


class PAINTOPO_AP_prefs(bpy.types.AddonPreferences):
    bl_idname = __package__

    bindings: bpy.props.CollectionProperty(type=PAINTOPO_PG_binding)
    hud_offset: bpy.props.FloatVectorProperty(
        name="Hint Panel Offset", size=2, default=(0.0, 0.0), options={'HIDDEN'},
        description="Where the key hint panel was dragged to (from the top middle of the viewport)")
    hud_scale: bpy.props.FloatProperty(
        name="Hint Panel Size", default=1.0, min=keymap.HUD_SCALE_MIN, max=keymap.HUD_SCALE_MAX, step=5,
        subtype='FACTOR',
        description="Size of the key hint panel (you can also drag its bottom-right corner; double-click it = normal size)")

    def draw(self, context):
        layout = self.layout
        col = layout.column()
        col.label(text="Keys while Retopo Mode is running", icon='INFO')
        sub = col.column(align=True)
        sub.scale_y = 0.8
        sub.label(text="Click a key button, then press the new key or mouse button "
                       "(hold Ctrl / Shift / Alt for a combo, Esc cancels).")
        sub.label(text="Drag = the key only works when you press it and move the mouse; "
                       "a plain click is left free.")
        sub.label(text="The hint panel at the top of the viewport always shows the keys set here.")
        binds = keymap.bindings()
        clash = keymap.conflicts(binds)
        for title, icon, ids in keymap.SECTIONS:
            box = layout.box()
            box.label(text=title, icon=icon)
            c = box.column(align=False)
            for aid in ids:
                draw_row(c, aid, binds, clash)
        row = layout.row()
        op = row.operator(PAINTOPO_OT_binding_reset.bl_idname, text="Reset All Keys", icon='LOOP_BACK')
        op.action = ""
        row = layout.row()
        row.prop(self, "hud_scale", slider=True)
        row.operator(PAINTOPO_OT_hud_reset.bl_idname, icon='PIVOT_BOUNDBOX')


classes = (PAINTOPO_PG_binding, PAINTOPO_OT_capture_key, PAINTOPO_OT_binding_drag, PAINTOPO_OT_binding_reset,
           PAINTOPO_OT_hud_reset, PAINTOPO_AP_prefs)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    keymap.bump()


def unregister():
    keymap.capturing = None
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
