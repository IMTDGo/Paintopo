"""The modal tool (two modes: Point / Face), the Retopo Mode switch, the sidebar panel.

Retopo Mode:
  - Toggled with the button at the top of the sidebar (F3, searching for Retopo Mode, works too); Blender's header
    is not changed
  - The high-poly to retopologize goes in the Source field: a mesh that is selected on entering is used directly;
    with none selected the tool waits for the user to pick one in the field (dragging it in from the Outliner
    works too) and starts as soon as one is picked
  - A newly created retopo object always goes into the green "Paintopo" collection
  - Ending the tool (Tab, the switch in the sidebar, switching to another mode with Blender's own menu) leaves
    Retopo Mode; Esc and the right mouse button do not
  - Every key can be changed in the preferences (keymap.py): events go to the Translator first, which translates
    them into the bindings the tool knows
  - The hint panel at the top can be moved by dragging its grip (double-click the grip to put it back)
  - Backface Culling in the sidebar: the back faces of the retopo mesh are not drawn (newly added faces do not
    block the view)
  - Video Tutorial at the bottom of the sidebar: opens the tutorial in the web browser
"""

import math
import traceback

import bpy
from mathutils import Vector

from . import draw, keymap
from .capture import View, ui_scale
from .face_mode import FaceTool
from .point_mode import PointTool
from .retopo import RetopoMesh
from .surface import Surface

# The numbers are kept from the old version (its 1 was the Line mode that has been removed), so that the mode
# stored in a saved file still means the same mode
MODES = (
    ('POINT', "Point", "Place points, fill quads, grow strips from borders (Maya Quad Draw style)",
     'VERTEXSEL', 0),
    ('FACE', "Face", "Draw guide lines, every closed loop fills with quads", 'FACESEL', 2),
)
UNDO_LIMIT = 64

COLLECTION = "Paintopo"
RETOPO_ICON = 'MOD_REMESH'
TUTORIAL_URL = "https://youtu.be/k-Qcj2KVfnY"  # the narrated video tutorial, opened from the sidebar

_running = None  # the running tool (there is only ever one)
_quiet = False   # do not trigger the "object changed, restart" when the code itself changes the Source field
_show_hints = True  # key hints of the top panel; once collapsed they stay collapsed for this Blender session


def running_tool():
    """Return the running tool; when Blender itself has ended the modal (e.g. a new file was opened) this still
    correctly finds that it is not running.
    """
    global _running
    if _running is None:
        return None
    try:
        wm = bpy.context.window_manager
        # The list may hold None (a handler Blender has just flagged for removal): skip those
        alive = any(op is not None and op.bl_idname == "PAINTOPO_OT_draw"
                    for w in wm.windows for op in w.modal_operators)
    except (AttributeError, ReferenceError):
        alive = False
    if not alive:
        _running = None
    return _running


def running_mode():
    op = running_tool()
    try:
        return op.cur if op is not None else None
    except ReferenceError:
        return None


def is_retopo(context=None):
    """Retopo Mode is on: the tool is running, or it is waiting for the user to pick the object to retopologize."""
    if running_tool() is not None:
        return True
    try:
        return bool((context or bpy.context).window_manager.paintopo_waiting)
    except AttributeError:
        return False


def redraw_view3d():
    """Redraw every 3D viewport (the sidebar buttons change with it)."""
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
    except (AttributeError, ReferenceError):
        pass


RETOPO_MAT = "Paintopo_Retopo"


def _retopo_materials(obj=None):
    """Materials backface culling has to change: the retopo object's own materials; with no object, Paintopo_Retopo."""
    mats = []
    if obj is not None:
        try:
            mats = [m for m in obj.data.materials if m is not None]
        except (AttributeError, ReferenceError):
            mats = []
    if not mats:
        m = bpy.data.materials.get(RETOPO_MAT)
        mats = [m] if m is not None else []
    return mats


def backface_target(context=None):
    """The object the backface culling switch in the sidebar changes: the retopo object of the running tool, or the
    selected retopo object.
    """
    live = running_tool()
    if live is not None:
        try:
            return live.target
        except ReferenceError:
            pass
    obj = getattr(context or bpy.context, "active_object", None)
    if obj is not None and obj.get("paintopo_source"):
        return obj
    return None


def _view3d_spaces(context=None):
    """Every 3D viewport of this screen (backface culling is switched in all of them together, so that the button
    shows the current state).
    """
    ctx = context or bpy.context
    screen = getattr(ctx, "screen", None)
    if screen is None:
        win = getattr(ctx, "window", None)
        screen = getattr(win, "screen", None)
    if screen is None:
        return []
    return [a.spaces.active for a in screen.areas if a.type == 'VIEW_3D']


def backface_on(context=None):
    """Whether backface culling is on in the current 3D viewport (the Backface Culling of Solid mode)."""
    ctx = context or bpy.context
    sp = getattr(ctx, "space_data", None)
    if sp is None or getattr(sp, "type", None) != 'VIEW_3D':
        spaces = _view3d_spaces(ctx)
        sp = spaces[0] if spaces else None
    return bool(sp is not None and sp.shading.show_backface_culling)


def set_backface(context, on, obj=None):
    """Backface culling: the Backface Culling of the 3D viewport (the only one Solid looks at) + that of the retopo
    materials (the one Material Preview looks at).
    """
    for sp in _view3d_spaces(context):
        sp.shading.show_backface_culling = on
    for m in _retopo_materials(obj):
        m.use_backface_culling = on
    redraw_view3d()


def paintopo_collection(scene):
    """The collection for the retopo objects (green); created and linked under the scene when it is missing."""
    coll = bpy.data.collections.get(COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(COLLECTION)
    if coll not in scene.collection.children_recursive:
        scene.collection.children.link(coll)
    if coll.color_tag != 'COLOR_04':
        coll.color_tag = 'COLOR_04'
    return coll


def source_of(obj):
    """Object → the high-poly to retopologize: a retopo result is traced back to its Source; None for a non-mesh."""
    if obj is None or obj.type != 'MESH':
        return None
    name = obj.get("paintopo_source")
    if name:
        src = bpy.data.objects.get(name)
        return src if src is not None and src.type == 'MESH' else None
    return obj


def _set_source(scene, obj):
    global _quiet
    if scene.paintopo_source == obj:
        return
    _quiet = True
    try:
        scene.paintopo_source = obj
    finally:
        _quiet = False


def get_source_and_target(context, source=None):
    """A selected high-poly is used as the Source; a selected retopo object that was built earlier is traced back
    to its Source.

    When source is given (the Source field) it is used; if the selected object happens to be its retopo object,
    that object is reused.
    """
    obj = context.active_object
    if source is None:
        src_name = obj.get("paintopo_source")
        if src_name:
            source = bpy.data.objects.get(src_name)
            if source is None:
                return None, None
            return source, obj
        source = obj
    elif obj is not None and obj.get("paintopo_source") == source.name and obj.type == 'MESH':
        return source, obj

    name = source.name + "_retopo"
    target = bpy.data.objects.get(name)
    if target is None or target.type != 'MESH':
        target = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        paintopo_collection(context.scene).objects.link(target)  # new ones always go into the Paintopo collection
    target["paintopo_source"] = source.name
    target.show_wire = True
    target.show_in_front = True
    if not target.data.materials:
        mat = bpy.data.materials.get(RETOPO_MAT) or bpy.data.materials.new(RETOPO_MAT)
        mat.diffuse_color = (0.25, 0.55, 0.95, 1.0)  # color shown in Solid mode, to tell it apart from the high-poly
        target.data.materials.append(mat)
    return source, target


class ToolContext:
    """What both modes share: the high-poly surface, the retopo mesh, the view, the density, the undo stack."""

    def __init__(self, scene, source, target, depsgraph, view):
        self.scene = scene
        self.surface = Surface(source, depsgraph)
        self.rm = RetopoMesh(target)
        self.view = view
        self.tools = {}
        self.undo_stack = []
        self.brush_px = 60.0  # smooth brush size (screen px, shared by both modes)
        self.slice_scale = 1.0  # quad scale of the slice ring (wheel during the Alt slice drag, shared by both modes)
        if scene.paintopo_quad_size <= 0.0:
            scene.paintopo_quad_size = self.surface.size / 16.0

    @property
    def quad_size(self):
        return self.scene.paintopo_quad_size

    @quad_size.setter
    def quad_size(self, value):
        self.scene.paintopo_quad_size = max(value, self.surface.size * 1e-4)

    @property
    def relax(self):
        return self.scene.paintopo_relax

    @property
    def tol(self):
        """Depth tolerance for the "hidden behind the high-poly" test."""
        return max(self.quad_size * 0.3, self.surface.size * 1e-3)

    @property
    def weld(self):
        return self.quad_size * 1e-3

    def face_under(self, co):
        """The "visible" retopo face under the cursor: (face, position) or None.

        Where the mesh wraps round to the back of the model, the view ray goes through the high-poly and still
        hits the faces at the back; those are hidden behind the high-poly and do not count.
        Large flat faces sink into the high-poly a little, so the tolerance grows with the size of the face.
        """
        o, d = self.view.ray(co)
        hit = self.rm.ray_face(o, d)
        if hit is None:
            return None
        if self.rm.cull and not self.rm.is_front(hit[0], self.view):
            return None  # culling on: back faces cannot be picked, so the point under the cursor is added on the front
        front = self.surface.ray_cast(o, d)
        if front is not None:
            dn = d.normalized()
            slack = max(self.tol, 0.5 * math.sqrt(max(hit[0].calc_area(), 0.0)))
            if (hit[1] - o).dot(dn) > (front[0] - o).dot(dn) + slack:
                return None
        return hit

    def push_undo(self):
        self.undo_stack.append((self.rm.snapshot(), {k: t.state() for k, t in self.tools.items()}))
        if len(self.undo_stack) > UNDO_LIMIT:
            self.undo_stack.pop(0)[0].free()

    def drop_undo(self):
        """Drop the last undo step (it was saved on press, and then nothing was done)."""
        if self.undo_stack:
            self.undo_stack.pop()[0].free()

    def undo(self):
        if not self.undo_stack:
            return False
        bm, states = self.undo_stack.pop()
        self.rm.restore(bm)
        for k, t in self.tools.items():
            t.restore(states[k])
        return True

    def free(self):
        for bm, _states in self.undo_stack:
            bm.free()
        self.undo_stack.clear()
        self.rm.free()


class PAINTOPO_OT_draw(bpy.types.Operator):
    """Retopology tool: Point / Face modes over the active mesh"""
    bl_idname = "paintopo.draw"
    bl_label = "Paintopo"
    bl_options = {'REGISTER'}

    mode: bpy.props.EnumProperty(
        name="Mode", items=[('LAST', "Last Used", "", 'NONE', 9)] + list(MODES),
        default='LAST', options={'SKIP_SAVE'})
    use_field: bpy.props.BoolProperty(options={'SKIP_SAVE', 'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        global _running
        live = running_tool()
        if live is not None:
            # The tool is already running (e.g. a mode button in the sidebar was pressed once more): switch the mode
            # instead of starting a second one
            if self.mode != 'LAST':
                live._set_mode(context, self.mode)
                live._update_status(context)
            return {'CANCELLED'}

        scene = context.scene
        wm = context.window_manager
        field = scene.paintopo_source
        if self.use_field:
            src = field
        else:
            # Entered with a mesh selected: use it (a selected retopo object is traced back to its high-poly);
            # the one in the field is used only when no mesh is selected
            obj = context.active_object
            picked = obj if obj is not None and obj.select_get() else None
            src = source_of(picked) or field
        if src is None:
            # Nothing to retopologize yet: Retopo Mode goes on and waits for the user to pick an object in the sidebar
            if self.mode != 'LAST':
                scene.paintopo_mode = self.mode
            wm.paintopo_waiting = True
            redraw_view3d()
            self.report({'INFO'}, "Retopo Mode: pick the mesh to retopologize in the Paintopo sidebar")
            return {'CANCELLED'}
        if context.mode != 'OBJECT' and context.active_object is not None:
            bpy.ops.object.mode_set(mode='OBJECT')
        if context.active_object is not None and context.active_object.get("paintopo_source") == src.name:
            source, target = get_source_and_target(context)
        else:
            source, target = get_source_and_target(context, src)
        if source is None:
            self.report({'ERROR'}, "Source object of this retopo mesh is missing")
            return {'CANCELLED'}
        _set_source(scene, source)
        wm.paintopo_waiting = False

        # Started from a sidebar button, context.region is the sidebar: find the main window region ourselves
        self.area = context.area
        self.region = next(r for r in self.area.regions if r.type == 'WINDOW')
        self.region_ptr = self.region.as_pointer()
        view = View(self.region, self.area.spaces.active.region_3d, ui_scale())

        scene = context.scene
        self.ctx = ToolContext(scene, source, target, context.evaluated_depsgraph_get(), view)
        self.target = target
        self.source_name = source.name
        self.ctx.tools = {
            'POINT': PointTool(self.ctx),
            'FACE': FaceTool(self.ctx),
        }
        guides = target.get("paintopo_guides")
        if guides:
            self.ctx.tools['FACE'].load(guides)
        else:
            self.ctx.tools['FACE'].refresh()

        mode = self.mode if self.mode != 'LAST' else scene.paintopo_mode
        self.cur = mode if mode in self.ctx.tools else 'FACE'
        scene.paintopo_mode = self.cur

        self._h3d = bpy.types.SpaceView3D.draw_handler_add(draw.draw_3d, (self,), 'WINDOW', 'POST_VIEW')
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(draw.draw_2d, (self,), 'WINDOW', 'POST_PIXEL')
        self.hud = {"tabs": [], "rect": None, "panel": None, "grip": None, "offset": (0.0, 0.0)}
        self.hud_drag = None  # dragging the grip to move the hint panel: {"start", "off0"}
        self.show_hints = _show_hints
        self.mouse_co = None
        self.keys = keymap.Translator()   # the user's keys → the bindings the tool knows
        self.dbl = keymap.DoubleClick()    # our own check for when Blender did not flag a double-click
        self._done = False
        context.window_manager.modal_handler_add(self)
        _running = self
        self._update_status(context)
        redraw_view3d()
        return {'RUNNING_MODAL'}

    @property
    def tool(self):
        return self.ctx.tools[self.cur]

    # ------------------------------------------------------------------

    def _mouse(self, event):
        # Every mode does vector math with it (distances, interpolation): it has to be a Vector, not a tuple
        return Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))

    def _inside(self, event):
        """The mouse is in the 3D viewport and not over the sidebar, the toolbar or the navigation gizmo.

        With "Region Overlap" on, the sidebar / toolbar lie on top of the 3D viewport; if they were not excluded,
        the sidebar buttons could not be clicked while the tool is running.
        """
        x, y = event.mouse_x, event.mouse_y
        r = self.region
        if not (r.x <= x < r.x + r.width and r.y <= y < r.y + r.height):
            return False
        right = r.x + r.width
        for other in self.area.regions:
            if other.type == 'WINDOW' or other.width <= 1 or other.height <= 1:
                continue
            if other.x <= x < other.x + other.width and other.y <= y < other.y + other.height:
                return False
            if other.type == 'UI' and other.x > r.x and other.x + other.width >= right - 2:
                right = min(right, other.x)  # with the sidebar on the right, the navigation gizmo is to its left
        space = self.area.spaces.active
        prefs = bpy.context.preferences.view
        if (getattr(space, "show_gizmo", True) and getattr(space, "show_gizmo_navigate", True)
                and getattr(prefs, "mini_axis_type", 'GIZMO') == 'GIZMO'):
            # The navigation gizmo in the top right corner (axis gizmo + zoom / pan / camera / perspective buttons) is
            # left to Blender
            s = self.ctx.view.scale
            size = getattr(prefs, "gizmo_size_navigate_v3d", 80)
            if right - (size + 30) * s <= x < right and y >= r.y + r.height - (size * 2.8 + 40) * s:
                return False
        return True

    def _tab_at(self, co):
        for mode, x0, y0, x1, y1 in self.hud["tabs"]:
            if x0 <= co[0] < x1 and y0 <= co[1] < y1:
                return mode
        return None

    def _in_hud(self, co):
        """On the tab row (a click on the hints part still draws on the model as usual)."""
        r = self.hud["rect"]
        return r is not None and r[0] <= co[0] < r[2] and r[1] <= co[1] < r[3]

    def _update_status(self, context):
        # Status and hints are both drawn in the panel at the top of the 3D viewport; they are not written into the
        # header (they would overlap the panel)
        binds = keymap.bindings()
        context.workspace.status_text_set(
            f"Paintopo {self.cur.title()}:   " + "   ".join(
                f"{keymap.spec_text(k if not isinstance(k, str) else ('txt', k), binds)}: {a}"
                for k, a in self.tool.hints()))
        self.area.tag_redraw()

    def _set_mode(self, context, mode):
        if mode == self.cur:
            return
        self.tool.leave()
        self.cur = mode
        context.scene.paintopo_mode = mode
        if mode == 'FACE':
            self.tool.refresh()  # another mode may have changed the mesh

    def _finish(self, context, undo=True):
        """Clean up: remove the draw handlers, free the BMesh, clear the status bar.
        undo=False: no extra undo step is pushed (see cancel).
        """
        global _running
        if self._done:
            return
        self._done = True
        if _running is self:
            _running = None
        try:
            for t in self.ctx.tools.values():
                t.leave()
            self.target["paintopo_guides"] = self.ctx.tools['FACE'].dump()
        finally:
            bpy.types.SpaceView3D.draw_handler_remove(self._h3d, 'WINDOW')
            bpy.types.SpaceView3D.draw_handler_remove(self._h2d, 'WINDOW')
            self.ctx.free()
            try:
                self.area.tag_redraw()  # redraws the sidebar too, so that the highlight of the mode button goes away
            except ReferenceError:
                pass
            workspace = getattr(context, "workspace", None)
            if workspace is not None:
                workspace.status_text_set(None)
            context.window_manager.paintopo_waiting = False
            redraw_view3d()
            if undo:
                bpy.ops.ed.undo_push(message="Paintopo")

    def cancel(self, context):
        """Called when Blender itself ends this modal (opening a new file / another file, closing the window the tool
        is in, quitting Blender).

        modal() is not entered again then; without cleaning up here, the draw handlers and the BMesh would stay
        until Blender is closed.
        No undo step is pushed: the file is about to be replaced, or the window or Blender is about to close, and
        that is no time to call another operator.
        """
        self._finish(context, undo=False)

    def modal(self, context, event):
        if getattr(self, "_done", False):
            return {'CANCELLED'}  # already cleaned up (e.g. after an error): end quietly
        try:
            return self._modal(context, event)
        except Exception:
            self._finish(context)
            raise

    def _modal(self, context, event):
        if getattr(context, "mode", 'OBJECT') != 'OBJECT':
            # Blender's own mode menu, Ctrl+Tab etc. switched to Edit / Sculpt / ... mode: leave Retopo Mode, otherwise
            # the mesh the tool is holding and the edit-mode mesh would overwrite each other
            self._finish(context)
            return {'FINISHED'}
        e = self.dbl.mark(keymap.Ev.of(event))
        co = self._mouse(e)
        self.mouse_co = co
        # Backface culling on (our button, the B key or Blender's own Shading menu): back faces cannot be picked
        self.ctx.rm.cull = backface_on(context)
        tool = self.tool
        if self.hud_drag is not None:
            return self._hud_drag_event(context, e, co)
        keys = self.keys
        busy = tool.busy
        if keys.held is None and not busy:
            a = self.area
            in_area = a.x <= e.mouse_x < a.x + a.width and a.y <= e.mouse_y < a.y + a.height
            inside = in_area and self._inside(e)
            if inside and e.type == 'LEFTMOUSE' and e.value == 'PRESS' and not (e.ctrl or e.shift or e.alt):
                # Clicks on the UI (the hint panel at the top, the tool's own buttons) always use the left button,
                # however the keys are set
                r = self._hud_click(context, e, co)
                if r is not None:
                    return r
                if tool.ui_at(co):
                    tool.on_event(e, co)
                    self._update_status(context)
                    return {'RUNNING_MODAL'}
            out = keys.feed(e, self.cur, False, in_area, inside)
        else:
            out = keys.feed(e, self.cur, busy)
        result = {'RUNNING_MODAL'}
        for item in out:
            kind = item[0]
            if kind == 'pass':
                return {'PASS_THROUGH'}
            if kind == 'swallow':
                continue
            if kind == 'cmd':
                r = self._command(context, item[1], e, co)
                if r is not None:
                    return r
                continue
            ev = item[1]
            result = self._dispatch(context, ev, co if ev is e else self._mouse(ev))
        return result

    def _command(self, context, cid, e, co):
        """A command from the preferences (leave, switch mode, confirm, undo, cancel, backface culling).
        Returns None = carry on.
        """
        tool = self.tool
        if cid == 'exit':
            # Leave Retopo Mode (Tab by default, the same way Blender uses Tab to enter and leave Edit Mode)
            self._finish(context)
            return {'FINISHED'}
        if cid in ('mode_point', 'mode_face'):
            self._set_mode(context, 'POINT' if cid == 'mode_point' else 'FACE')
        elif cid == 'confirm':
            knife = len(tool.knife.pts) >= 2
            n = tool.confirm()
            if n:
                self.report({'INFO'}, f"Paintopo: knife cut {n} face(s)" if knife else f"Paintopo: built {n} quads")
        elif cid in ('undo', 'undo2'):
            self.ctx.undo()
        elif cid == 'cancel':
            # Cancel: halfway through a drag it cancels just that drag; otherwise it cancels the knife → clears the
            # Point mode selection. It does not leave the tool
            if tool.busy:
                tool.on_event(e.but(type='ESC', value='PRESS', ctrl=False, shift=False, alt=False), co)
            else:
                tool.on_esc()
        elif cid == 'backface':
            set_backface(context, not backface_on(context), self.target)
        self._update_status(context)
        self.area.tag_redraw()
        return None

    def _dispatch(self, context, e, co):
        """Hand a translated event to the tool (the binding is already the one the tool knows)."""
        tool = self.tool
        t, v = e.type, e.value
        if tool.busy:
            # In the middle of a drag / line / smooth / slice / mark for deletion: every event goes to the tool first
            tool.on_event(e, co)
            self._update_status(context)
            return {'RUNNING_MODAL'}
        # Mouse buttons with Alt held pass through: the Maya keymap orbits, pans and zooms with Alt+LMB / MMB / RMB,
        # and the Blender keymap with "Emulate 3 Button Mouse" on also orbits with Alt+LMB.
        # Exception: Alt+LMB in Point mode and Face mode is the slice (the tool's ALT_LMB).
        if e.alt and t in {'LEFTMOUSE', 'MIDDLEMOUSE', 'RIGHTMOUSE'}:
            if not (t == 'LEFTMOUSE' and getattr(tool, "ALT_LMB", False)):
                return {'PASS_THROUGH'}
        if t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            if (e.ctrl or e.shift) and tool.on_wheel(e, t == 'WHEELUPMOUSE'):
                self._update_status(context)
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        if v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'} and not (e.ctrl or e.shift or e.alt):
            # Right button: in Face mode on a guide = delete that segment; anywhere else = the knife adds a point.
            # Esc: cancel the knife → clear the selection
            if t == 'ESC':
                tool.on_esc()
            else:
                tool.on_rmb(co)
            self._update_status(context)
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}
        handled = tool.on_event(e, co)
        if t in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL'}:
            self.area.tag_redraw()
        if handled:
            self._update_status(context)
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}

    # ------------------------------------------------------------------ Hint panel at the top

    def _hud_click(self, context, e, co):
        """Left button pressed on the tab row of the hint panel: a tab switches mode / collapses the hints; dragging
        the grip moves the panel (double-click puts it back).
        Not on the tab row: returns None (a click on the hints part still draws on the model as usual).
        """
        global _show_hints
        rz = self.hud.get("resize")
        if rz is not None and rz[0] <= co[0] < rz[2] and rz[1] <= co[1] < rz[3]:
            # The handle in the bottom right corner: drag to resize (centered on the middle of the panel's top edge),
            # double-click to go back to the original size
            if e.double:
                keymap.set_hud_scale(1.0)
            else:
                pn = self.hud["panel"]
                anchor = Vector(((pn[0] + pn[2]) / 2.0, pn[3]))
                self.hud_drag = {"kind": "resize", "anchor": anchor, "d0": max((co - anchor).length, 1.0),
                                 "z0": keymap.hud_scale(), "saved_scale": keymap.hud_scale()}
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if not self._in_hud(co):
            return None
        tab = self._tab_at(co)
        if tab == self.cur:
            self.show_hints = _show_hints = not self.show_hints
        elif tab is not None:
            self._set_mode(context, tab)
        else:
            g = self.hud.get("grip")
            if g is not None and g[0] <= co[0] < g[2] and g[1] <= co[1] < g[3]:
                if e.double:
                    keymap.set_hud_offset(0.0, 0.0)
                else:
                    self.hud_drag = {"kind": "move", "start": co.copy(),
                                     "off0": tuple(self.hud.get("offset") or (0.0, 0.0)), "saved": keymap.hud_offset()}
        self._update_status(context)
        return {'RUNNING_MODAL'}

    def _hud_drag_event(self, context, e, co):
        dr = self.hud_drag
        resize = dr.get("kind") == "resize"
        if e.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            if resize:
                keymap.set_hud_scale(dr["z0"] * (co - dr["anchor"]).length / dr["d0"])
            else:
                d = co - dr["start"]
                keymap.set_hud_offset(dr["off0"][0] + d.x, dr["off0"][1] + d.y)
        elif e.type == 'LEFTMOUSE' and e.value == 'RELEASE':
            self.hud_drag = None
        elif e.value == 'PRESS' and e.type in {'ESC', 'RIGHTMOUSE'}:
            if resize:
                keymap.set_hud_scale(dr["saved_scale"])
            else:
                keymap.set_hud_offset(*dr["saved"])
            self.hud_drag = None
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}


def _view3d_area(context=None):
    """Find a 3D viewport (the current one first): (window, area, region)."""
    context = context or bpy.context
    area = getattr(context, "area", None)
    win = getattr(context, "window", None)
    if area is not None and area.type == 'VIEW_3D' and win is not None:
        return win, area, next(r for r in area.regions if r.type == 'WINDOW')
    for w in context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                return w, a, next(r for r in a.regions if r.type == 'WINDOW')
    return None, None, None


def _start_from_field():
    """The Source field got a different object (picked while waiting, or swapped while running): start / restart
    the tool with the object in the field.
    """
    try:
        live = running_tool()
        win = area = region = None
        if live is not None:
            try:
                area = live.area
                region = live.region
                win = next(w for w in bpy.context.window_manager.windows if area in w.screen.areas[:])
            except (ReferenceError, StopIteration):
                area = None
        if area is None:
            win, area, region = _view3d_area()
        if area is None:
            return None
        with bpy.context.temp_override(window=win, area=area, region=region):
            if live is not None:
                live._finish(bpy.context)
            bpy.ops.paintopo.draw('INVOKE_DEFAULT', use_field=True)
    except Exception:
        traceback.print_exc()
    return None


def _source_changed(scene, context):
    if _quiet:
        return
    obj = scene.paintopo_source
    if obj is not None:
        src = source_of(obj)  # a retopo object was dragged in: swap it for its high-poly
        if src is not obj:
            _set_source(scene, src)
            obj = src
    if obj is None:
        return
    live = running_tool()
    if live is None and not context.window_manager.paintopo_waiting:
        return  # only picked ahead of time; it starts when Retopo Mode is pressed
    if live is not None and getattr(live, "source_name", None) == obj.name:
        return
    bpy.app.timers.register(_start_from_field, first_interval=0.0)


def _source_poll(_scene, obj):
    return obj.type == 'MESH' and not obj.get("paintopo_source")


def leave_retopo(context):
    """Leave Retopo Mode: end the tool and stop waiting for the user to pick an object."""
    live = running_tool()
    if live is not None:
        live._finish(context)
    context.window_manager.paintopo_waiting = False
    redraw_view3d()


class PAINTOPO_OT_retopo_mode(bpy.types.Operator):
    """Enter or leave Retopo Mode: retopologize the selected mesh (or the one in the Source field)"""
    bl_idname = "paintopo.retopo_mode"
    bl_label = "Retopo Mode"
    bl_options = {'REGISTER'}

    def invoke(self, context, event):
        if is_retopo(context):
            leave_retopo(context)
            return {'FINISHED'}
        win, area, region = _view3d_area(context)
        if area is None:
            self.report({'ERROR'}, "Paintopo needs a 3D Viewport")
            return {'CANCELLED'}
        with context.temp_override(window=win, area=area, region=region):
            bpy.ops.paintopo.draw('INVOKE_DEFAULT')
        redraw_view3d()
        return {'FINISHED'}

    def execute(self, context):
        return self.invoke(context, None)


class PAINTOPO_PT_panel(bpy.types.Panel):
    bl_label = "Paintopo"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Paintopo"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        active = running_mode()  # the current mode is highlighted only while the tool is running
        waiting = bool(getattr(getattr(context, "window_manager", None), "paintopo_waiting", False))
        on = active is not None or waiting

        # Retopo Mode switch
        row = layout.row()
        row.scale_y = 1.6
        row.operator(PAINTOPO_OT_retopo_mode.bl_idname, text="Retopo Mode", icon=RETOPO_ICON, depress=on)

        col = layout.column(align=True)
        if active:
            col.label(text=f"Running: {active.title()}")
        elif waiting:
            col.label(text="Retopo Mode: pick the mesh below")
        else:
            col.label(text="Start in mode:")
        row = col.row(align=True)
        row.scale_y = 1.4
        for ident, label, _desc, icon, _n in MODES:
            op = row.operator(PAINTOPO_OT_draw.bl_idname, text=label, icon=icon,
                              depress=(active == ident) or (waiting and scene.paintopo_mode == ident))
            op.mode = ident

        # The object to retopologize: filled in automatically when entering with a mesh selected; with none selected,
        # pick it here or drag it in from the Outliner
        box = layout.box().column(align=True)
        r = box.row(align=True)
        r.alert = waiting and scene.paintopo_source is None
        r.prop(scene, "paintopo_source", text="", icon='MESH_DATA')
        if waiting and scene.paintopo_source is None:
            box.label(text="Pick it, or drag it here from the Outliner", icon='INFO')
        elif active:
            live = running_tool()
            try:
                box.label(text=f"Paintopo / {live.target.name}", icon='OUTLINER_COLLECTION')
            except (AttributeError, ReferenceError):
                pass

        if active:
            _draw_stats(layout, running_tool())

        # Display: backface culling (turn the back faces off when newly added faces block the view)
        row = layout.row()
        row.operator(PAINTOPO_OT_backface.bl_idname, text="Backface Culling", icon='NORMALS_FACE',
                     depress=backface_on(context))
        if not on:
            layout.label(text="Select the high-poly (or its _retopo)")

        # Help: the video tutorial opens in the web browser (Blender's own operator; the add-on itself does not
        # go online)
        layout.separator()
        layout.operator("wm.url_open", text="Video Tutorial", icon='URL').url = TUTORIAL_URL


def _draw_stats(layout, live):
    """Vertices / edges / faces / triangles of the mesh; with a preview in Face mode there is one more block,
    "after the fill" (it updates live when Ctrl+wheel changes the density).
    """
    try:
        now = live.ctx.rm.stats()
        add = live.ctx.tools['FACE'].preview_stats() if live.cur == 'FACE' else None
    except (AttributeError, ReferenceError, KeyError):
        return
    names = ("Vertices", "Edges", "Faces", "Triangles")

    def block(title, icon, values, extra=None):
        col = layout.box().column(align=True)
        col.label(text=title, icon=icon)
        for k, name in enumerate(names):
            sp = col.split(factor=0.42, align=True)
            sp.label(text=name)
            r = sp.row(align=True)
            r.alignment = 'RIGHT'
            r.label(text=f"{values[k]:,}" + (f"  (+{extra[k]:,})" if extra else ""))
        return col

    block("Mesh", 'MESH_DATA', now)
    if add:
        block("After fill (preview)", 'MOD_REMESH', [a + b for a, b in zip(now, add)], add)
    elif live.cur == 'FACE':
        layout.label(text="No preview to fill", icon='INFO')


class PAINTOPO_OT_backface(bpy.types.Operator):
    """Hide back faces in the 3D view (new faces behind the model stop blocking the view). Click again to show them"""
    bl_idname = "paintopo.backface"
    bl_label = "Backface Culling"
    bl_options = {'REGISTER', 'INTERNAL'}

    def execute(self, context):
        set_backface(context, not backface_on(context), backface_target(context))
        return {'FINISHED'}


classes = (PAINTOPO_OT_draw, PAINTOPO_OT_retopo_mode, PAINTOPO_OT_backface, PAINTOPO_PT_panel)


def register():
    bpy.types.Scene.paintopo_quad_size = bpy.props.FloatProperty(
        name="Quad Size", default=0.0, min=0.0, precision=4,
        description="Target edge length of new quads (0 = auto from the source size)")
    bpy.types.Scene.paintopo_relax = bpy.props.IntProperty(
        name="Relax Iterations", default=10, min=0, max=100,
        description="Tangential smoothing passes inside new patches")
    bpy.types.Scene.paintopo_mode = bpy.props.EnumProperty(
        name="Mode", items=list(MODES), default='FACE')
    bpy.types.Scene.paintopo_source = bpy.props.PointerProperty(
        name="Source", type=bpy.types.Object, poll=_source_poll, update=_source_changed,
        description="The high-poly mesh to retopologize (drag it here from the Outliner)")
    bpy.types.WindowManager.paintopo_waiting = bpy.props.BoolProperty(
        name="Waiting", default=False, options={'SKIP_SAVE'},
        description="Retopo Mode is on and waits for the mesh to retopologize")
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    if bpy.app.timers.is_registered(_start_from_field):
        bpy.app.timers.unregister(_start_from_field)  # a queued "start with the object in the field" (not run yet)
    live = running_tool()
    if live is not None:
        try:
            live._finish(bpy.context)
        except Exception:
            pass
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.WindowManager.paintopo_waiting
    del bpy.types.Scene.paintopo_source
    del bpy.types.Scene.paintopo_mode
    del bpy.types.Scene.paintopo_relax
    del bpy.types.Scene.paintopo_quad_size
