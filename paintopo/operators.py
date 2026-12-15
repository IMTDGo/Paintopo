"""Modal 工具（點 / 面兩種模式）與側邊欄面板。"""

import math

import bpy
from mathutils import Vector

from . import draw, face_mode, point_mode
from .capture import View, ui_scale
from .face_mode import FaceTool
from .point_mode import PointTool
from .retopo import RetopoMesh
from .surface import Surface

# 編號沿用舊版（舊版的 1 是已經拿掉的線模式），存檔裡的模式才不會對錯
MODES = (
    ('POINT', "Point", "Place points, fill quads, grow strips from borders (Maya Quad Draw style)",
     'VERTEXSEL', 0),
    ('FACE', "Face", "Draw guide lines, every closed loop fills with quads", 'FACESEL', 2),
)
MODE_KEYS = {'ONE': 'POINT', 'TWO': 'FACE'}
MODE_HINTS = {'POINT': point_mode.HINTS, 'FACE': face_mode.HINTS}
UNDO_LIMIT = 64

_running = None  # 執行中的工具（同時只會有一個）
_show_hints = True  # 上方面板的按鍵說明；收起後這次開 Blender 都維持收起


def running_tool():
    """回傳執行中的工具；Blender 自己結束掉 modal（例如開新檔）時也能正確判斷成沒在執行。"""
    global _running
    if _running is None:
        return None
    try:
        wm = bpy.context.window_manager
        # 清單裡可能有 None（剛被 Blender 標記要清掉的 handler），要跳過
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


class _Event:
    """把 DOUBLE_CLICK 當成 PRESS 交給各模式。

    Blender 會把快速的第二下點擊送成 DOUBLE_CLICK；只認 PRESS 的話，連點兩個點、
    或連續快速畫兩筆時，第二下會被吃掉。
    """
    __slots__ = ("type", "value", "ctrl", "shift", "alt", "mouse_x", "mouse_y")

    def __init__(self, e, value):
        self.type, self.value = e.type, value
        self.ctrl, self.shift, self.alt = e.ctrl, e.shift, e.alt
        self.mouse_x, self.mouse_y = e.mouse_x, e.mouse_y


def get_source_and_target(context):
    """選中的是高模就用它當 Source；選中的是之前建出來的 retopo 物件就找回它的 Source。"""
    obj = context.active_object
    src_name = obj.get("paintopo_source")
    if src_name:
        source = bpy.data.objects.get(src_name)
        if source is None:
            return None, None
        return source, obj

    source = obj
    name = source.name + "_retopo"
    target = bpy.data.objects.get(name)
    if target is None or target.type != 'MESH':
        target = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        collection = source.users_collection[0] if source.users_collection else context.collection
        collection.objects.link(target)
    target["paintopo_source"] = source.name
    target.show_wire = True
    target.show_in_front = True
    if not target.data.materials:
        mat = bpy.data.materials.get("Paintopo_Retopo") or bpy.data.materials.new("Paintopo_Retopo")
        mat.diffuse_color = (0.25, 0.55, 0.95, 1.0)  # Solid 模式顯示色，和高模區分
        target.data.materials.append(mat)
    return source, target


class ToolContext:
    """兩種模式共用的東西：高模表面、retopo 網格、視角、密度、復原堆疊。"""

    def __init__(self, scene, source, target, depsgraph, view):
        self.scene = scene
        self.surface = Surface(source, depsgraph)
        self.rm = RetopoMesh(target)
        self.view = view
        self.tools = {}
        self.undo_stack = []
        self.brush_px = 60.0  # 平滑筆刷大小（螢幕 px，兩種模式共用）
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
        """判斷「被高模擋住」時容許的深度。"""
        return max(self.quad_size * 0.3, self.surface.size * 1e-3)

    @property
    def weld(self):
        return self.quad_size * 1e-3

    def face_under(self, co):
        """游標下「看得到」的 retopo 面：(face, 位置) 或 None。

        網格繞到模型背面時，視線穿過高模還是會打到背面的面；那些被高模擋住的不算。
        大的平面會陷進高模一點，容許量跟著面的大小放寬。
        """
        o, d = self.view.ray(co)
        hit = self.rm.ray_face(o, d)
        if hit is None:
            return None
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
        """拿掉最後一個復原點（按下時存了、結果什麼都沒做）。"""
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

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (context.area is not None and context.area.type == 'VIEW_3D'
                and context.mode == 'OBJECT'
                and obj is not None and obj.type == 'MESH')

    def invoke(self, context, event):
        global _running
        live = running_tool()
        if live is not None:
            # 工具已經在跑（例如在側邊欄又按了一次模式按鈕）：切換模式，不另外開第二個
            if self.mode != 'LAST':
                live._set_mode(context, self.mode)
                live._update_status(context)
            return {'CANCELLED'}

        source, target = get_source_and_target(context)
        if source is None:
            self.report({'ERROR'}, "Source object of this retopo mesh is missing")
            return {'CANCELLED'}

        # 從側邊欄按鈕啟動時 context.region 是側邊欄，要自己找主視窗區域
        self.area = context.area
        self.region = next(r for r in self.area.regions if r.type == 'WINDOW')
        self.region_ptr = self.region.as_pointer()
        view = View(self.region, self.area.spaces.active.region_3d, ui_scale())

        scene = context.scene
        self.ctx = ToolContext(scene, source, target, context.evaluated_depsgraph_get(), view)
        self.target = target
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
        self.hud = {"tabs": [], "rect": None, "panel": None}
        self.show_hints = _show_hints
        self.mouse_co = None
        self._done = False
        context.window_manager.modal_handler_add(self)
        _running = self
        self._update_status(context)
        return {'RUNNING_MODAL'}

    @property
    def tool(self):
        return self.ctx.tools[self.cur]

    # ------------------------------------------------------------------

    def _mouse(self, event):
        # 各模式都拿它做向量運算（距離、內插），一定要是 Vector，不能是 tuple
        return Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))

    def _inside(self, event):
        """滑鼠在 3D 視窗裡，而且不在側邊欄、工具列、導航球上面。

        側邊欄 / 工具列開了「區域重疊」時是蓋在 3D 視窗上的，不排除的話，
        工具執行中按不到側邊欄的按鈕。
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
                right = min(right, other.x)  # 側邊欄在右邊時，導航球在它左邊
        space = self.area.spaces.active
        prefs = bpy.context.preferences.view
        if (getattr(space, "show_gizmo", True) and getattr(space, "show_gizmo_navigate", True)
                and getattr(prefs, "mini_axis_type", 'GIZMO') == 'GIZMO'):
            # 右上角的導航球（軸向球 + 縮放 / 平移 / 攝影機 / 透視按鈕）留給 Blender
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
        """在分頁列上（說明的部分點下去照樣畫在模型上）。"""
        r = self.hud["rect"]
        return r is not None and r[0] <= co[0] < r[2] and r[1] <= co[1] < r[3]

    def _update_status(self, context):
        # 狀態和說明都畫在 3D 視窗上方的面板；不寫進標題列（會和面板疊在一起）
        context.workspace.status_text_set(
            f"Paintopo {self.cur.title()}:   " + "   ".join(f"{k}: {a}" for k, a in self.tool.hints()))
        self.area.tag_redraw()

    def _set_mode(self, context, mode):
        if mode == self.cur:
            return
        self.tool.leave()
        self.cur = mode
        context.scene.paintopo_mode = mode
        if mode == 'FACE':
            self.tool.refresh()  # 其他模式可能改過網格

    def _finish(self, context):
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
                self.area.tag_redraw()  # 連側邊欄一起重畫，模式按鈕的高亮才會消失
            except ReferenceError:
                pass
            context.workspace.status_text_set(None)
            bpy.ops.ed.undo_push(message="Paintopo")

    def modal(self, context, event):
        if getattr(self, "_done", False):
            return {'CANCELLED'}  # 已經被收尾（例如出錯後），安靜結束
        try:
            return self._modal(context, event)
        except Exception:
            self._finish(context)
            raise

    def _modal(self, context, event):
        if event.value == 'DOUBLE_CLICK':
            event = _Event(event, 'PRESS')
        co = self._mouse(event)
        self.mouse_co = co
        t, v = event.type, event.value
        tool = self.tool

        busy = (getattr(tool, "capture", None) is not None or getattr(tool, "drag", None) is not None
                or getattr(tool, "smooth", None) is not None)  # 面模式的 Shift 平滑拖到一半
        if busy:
            tool.on_event(event, co)
            self._update_status(context)
            return {'RUNNING_MODAL'}

        # Ctrl+Z / Ctrl+Shift+Z 不管滑鼠在哪都由工具處理：
        # 工具執行中讓 Blender 自己復原 / 重做，會蓋掉工具手上的網格
        if v == 'PRESS' and t == 'Z' and event.ctrl:
            if not event.shift:
                self.ctx.undo()
                self._update_status(context)
            return {'RUNNING_MODAL'}

        a = self.area
        if not (a.x <= event.mouse_x < a.x + a.width and a.y <= event.mouse_y < a.y + a.height):
            return {'PASS_THROUGH'}  # 滑鼠在別的編輯器
        pointer = (t.endswith('MOUSE') or t in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}
                   or t.startswith('WHEEL') or t.startswith('TRACKPAD'))
        if (pointer or t in {'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL'}) and not self._inside(event):
            return {'PASS_THROUGH'}  # 滑鼠在側邊欄、工具列或導航球上：滑鼠事件交給它們，鍵盤快捷鍵照樣有效

        # 按著 Alt 的滑鼠鍵放行：Maya 鍵位用 Alt+左 / 中 / 右鍵轉視角、平移、縮放，
        # Blender 鍵位開「模擬三鍵滑鼠」時 Alt+左鍵也是轉視角。
        # 例外：點模式的 Alt+左鍵是視角切片（工具的 ALT_LMB）。
        if event.alt and t in {'LEFTMOUSE', 'MIDDLEMOUSE', 'RIGHTMOUSE'}:
            if not (t == 'LEFTMOUSE' and getattr(tool, "ALT_LMB", False)):
                return {'PASS_THROUGH'}

        if t == 'LEFTMOUSE' and v == 'PRESS' and self._in_hud(co):
            # 點上方面板：分頁切換模式，再點一次目前的分頁收起 / 打開按鍵說明；其他地方不畫到模型上
            global _show_hints
            tab = self._tab_at(co)
            if tab == self.cur:
                self.show_hints = _show_hints = not self.show_hints
            elif tab is not None:
                self._set_mode(context, tab)
            self._update_status(context)
            return {'RUNNING_MODAL'}

        if t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            if (event.ctrl or event.shift) and tool.on_wheel(event, t == 'WHEELUPMOUSE'):
                self._update_status(context)
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}

        if v == 'PRESS' and not (event.ctrl or event.shift or event.alt):
            if t in MODE_KEYS:
                self._set_mode(context, MODE_KEYS[t])
                self._update_status(context)
                return {'RUNNING_MODAL'}
            if t in {'RET', 'NUMPAD_ENTER'}:
                n = tool.confirm()
                if n:
                    self.report({'INFO'}, f"Paintopo: built {n} quads")
                self._update_status(context)
                return {'RUNNING_MODAL'}
            if t == 'BACK_SPACE':
                self.ctx.undo()
                self._update_status(context)
                return {'RUNNING_MODAL'}
            if t in {'ESC', 'RIGHTMOUSE'}:
                # 拖曳到一半（例如拉長面、標記刪除、面模式畫線時已經放開修飾鍵）：先讓工具取消那次拖曳，不離開工具
                if (getattr(tool, "drag", None) is not None or getattr(tool, "busy", False)) and tool.on_event(event, co):
                    self._update_status(context)
                    self.area.tag_redraw()
                    return {'RUNNING_MODAL'}
                # 面模式：右鍵在導引線上 = 刪掉那一段（不在線上才離開工具）
                if t == 'RIGHTMOUSE' and hasattr(tool, "on_rmb") and tool.on_rmb(co):
                    self._update_status(context)
                    self.area.tag_redraw()
                    return {'RUNNING_MODAL'}
                self._finish(context)
                return {'FINISHED'}
        handled = tool.on_event(event, co)
        if t in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL'}:
            self.area.tag_redraw()
        if handled:
            self._update_status(context)
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}


class PAINTOPO_PT_panel(bpy.types.Panel):
    bl_label = "Paintopo"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Paintopo"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        active = running_mode()  # 只有工具執行中才高亮目前的模式
        col = layout.column(align=True)
        col.label(text=f"Running: {active.title()}  (Esc to exit)" if active else "Start in mode:")
        row = col.row(align=True)
        row.scale_y = 1.4
        for ident, label, _desc, icon, _n in MODES:
            op = row.operator(PAINTOPO_OT_draw.bl_idname, text=label, icon=icon,
                              depress=(active == ident))
            op.mode = ident

        # 按鍵說明：執行中是目前的模式，沒在執行是上次用的模式
        shown = active or scene.paintopo_mode
        if shown not in MODE_HINTS:
            shown = 'FACE'
        hints = MODE_HINTS[shown]
        live = running_tool() if active else None
        if live is not None:
            try:
                hints = live.tool.hints()
            except ReferenceError:
                pass
        box = layout.box().column(align=True)
        box.label(text=f"{shown.title()} mode keys")
        for key, action in hints:
            r = box.split(factor=0.4, align=True)
            r.scale_y = 0.85
            r.label(text=key)
            r.label(text=action)
        if not active:
            layout.label(text="Select the high-poly (or its _retopo).")


classes = (PAINTOPO_OT_draw, PAINTOPO_PT_panel)


def register():
    bpy.types.Scene.paintopo_quad_size = bpy.props.FloatProperty(
        name="Quad Size", default=0.0, min=0.0, precision=4,
        description="Target edge length of new quads (0 = auto from the source size)")
    bpy.types.Scene.paintopo_relax = bpy.props.IntProperty(
        name="Relax Iterations", default=10, min=0, max=100,
        description="Tangential smoothing passes inside new patches")
    bpy.types.Scene.paintopo_mode = bpy.props.EnumProperty(
        name="Mode", items=list(MODES), default='FACE')
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.paintopo_mode
    del bpy.types.Scene.paintopo_relax
    del bpy.types.Scene.paintopo_quad_size
