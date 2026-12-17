"""Modal 工具（點 / 面兩種模式）、Retopo Mode 的切換、側邊欄面板、3D 視窗標題列的模式選單。

Retopo Mode：
  - 側邊欄最上面的按鈕（或標題列模式選單裡的 Retopo Mode）切換；開著的時候標題列的模式選單顯示 Retopo Mode
  - 要拓樸的高模放在 Source 欄位：進入時選著 mesh 就直接用它；沒選就等使用者在欄位裡挑
    （從 Outliner 拖進欄位也可以），挑好就開始
  - 新建的 retopo 物件一律放進綠色的「Paintopo」collection
  - 工具結束（Tab、標題列換別的模式、側邊欄的開關）就離開 Retopo Mode；Esc 和右鍵不會離開
  - 按鍵都可以在偏好設定裡改（keymap.py）：事件先交給 Translator 翻成工具認得的按法
  - 上方的提示介面可以拖著抓把移動（雙擊抓把回到原位）
  - 側邊欄的 Backface Culling：retopo 網格的背面不畫（新加的面不會擋住視線）
"""

import math

import bpy
from mathutils import Vector

from . import draw, keymap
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
UNDO_LIMIT = 64

COLLECTION = "Paintopo"
MESH_MODES = ('OBJECT', 'EDIT', 'SCULPT', 'VERTEX_PAINT', 'WEIGHT_PAINT', 'TEXTURE_PAINT')
RETOPO_ICON = 'MOD_REMESH'

_running = None  # 執行中的工具（同時只會有一個）
_quiet = False   # 程式自己改 Source 欄位時不要觸發「換物件重開」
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


def is_retopo(context=None):
    """Retopo Mode 開著：工具在跑，或是在等使用者挑要拓樸的物件。"""
    if running_tool() is not None:
        return True
    try:
        return bool((context or bpy.context).window_manager.paintopo_waiting)
    except AttributeError:
        return False


def redraw_view3d():
    """所有 3D 視窗重畫（標題列的模式選單、側邊欄的按鈕跟著變）。"""
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
    except (AttributeError, ReferenceError):
        pass


RETOPO_MAT = "Paintopo_Retopo"


def _retopo_materials(obj=None):
    """背面剔除要改的材質：retopo 物件自己的材質；沒有物件時用 Paintopo_Retopo。"""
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
    """側邊欄的背面剔除開關改哪個物件：執行中的工具的 retopo 物件，或選著的 retopo 物件。"""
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
    """這個畫面裡所有 3D 視窗（背面剔除一起開關，按鈕才看得出現在的狀態）。"""
    ctx = context or bpy.context
    screen = getattr(ctx, "screen", None)
    if screen is None:
        win = getattr(ctx, "window", None)
        screen = getattr(win, "screen", None)
    if screen is None:
        return []
    return [a.spaces.active for a in screen.areas if a.type == 'VIEW_3D']


def backface_on(context=None):
    """現在的 3D 視窗有沒有開背面剔除（Solid 模式的 Backface Culling）。"""
    ctx = context or bpy.context
    sp = getattr(ctx, "space_data", None)
    if sp is None or getattr(sp, "type", None) != 'VIEW_3D':
        spaces = _view3d_spaces(ctx)
        sp = spaces[0] if spaces else None
    return bool(sp is not None and sp.shading.show_backface_culling)


def set_backface(context, on, obj=None):
    """背面剔除：3D 視窗的 Backface Culling（Solid 只看這個）＋ retopo 材質的（Material Preview 看這個）。"""
    for sp in _view3d_spaces(context):
        sp.shading.show_backface_culling = on
    for m in _retopo_materials(obj):
        m.use_backface_culling = on
    redraw_view3d()


def paintopo_collection(scene):
    """放 retopo 物件的 collection（綠色）；沒有就建一個掛在場景底下。"""
    coll = bpy.data.collections.get(COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(COLLECTION)
    if coll not in scene.collection.children_recursive:
        scene.collection.children.link(coll)
    if coll.color_tag != 'COLOR_04':
        coll.color_tag = 'COLOR_04'
    return coll


def source_of(obj):
    """物件 → 要拓樸的高模：retopo 結果就找回它的 Source；不是 mesh 回傳 None。"""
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
    """選中的是高模就用它當 Source；選中的是之前建出來的 retopo 物件就找回它的 Source。

    source 指定時（Source 欄位）用它；選中的剛好是它的 retopo 物件就沿用那個物件。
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
        paintopo_collection(context.scene).objects.link(target)  # 新建的一律放進 Paintopo collection
    target["paintopo_source"] = source.name
    target.show_wire = True
    target.show_in_front = True
    if not target.data.materials:
        mat = bpy.data.materials.get(RETOPO_MAT) or bpy.data.materials.new(RETOPO_MAT)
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
        self.slice_scale = 1.0  # 切片那圈面的 quad 大小倍率（Alt 切片拖曳中滾輪調，兩種模式共用）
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
        if self.rm.cull and not self.rm.is_front(hit[0], self.view):
            return None  # 背面剔除開著：背對相機的面選不到（讓游標下的點加在正面）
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
    use_field: bpy.props.BoolProperty(options={'SKIP_SAVE', 'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        global _running
        live = running_tool()
        if live is not None:
            # 工具已經在跑（例如在側邊欄又按了一次模式按鈕）：切換模式，不另外開第二個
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
            # 選著 mesh 進來就用它（選的是 retopo 物件就找回它的高模）；沒選 mesh 才用欄位裡的
            obj = context.active_object
            picked = obj if obj is not None and obj.select_get() else None
            src = source_of(picked) or field
        if src is None:
            # 還沒有要拓樸的物件：Retopo Mode 先開著，等使用者在側邊欄挑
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

        # 從側邊欄按鈕啟動時 context.region 是側邊欄，要自己找主視窗區域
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
        self.hud_drag = None  # 拖著抓把移動提示介面：{"start", "off0"}
        self.show_hints = _show_hints
        self.mouse_co = None
        self.keys = keymap.Translator()   # 使用者的按鍵 → 工具認得的按法
        self.dbl = keymap.DoubleClick()    # Blender 沒標成雙擊時自己判斷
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
            context.window_manager.paintopo_waiting = False
            redraw_view3d()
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
        e = self.dbl.mark(keymap.Ev.of(event))
        co = self._mouse(e)
        self.mouse_co = co
        # 背面剔除（我們的按鈕、B 鍵或 Blender 自己的 Shading 選單都算）開著時背面選不到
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
                # 介面上的點擊（上方的提示介面、工具自己的按鈕）一律用左鍵，不管按鍵怎麼設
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
        """偏好設定裡的指令（離開、切模式、確認、復原、取消、背面剔除）。回傳 None = 繼續。"""
        tool = self.tool
        if cid == 'exit':
            # 離開 Retopo Mode（預設 Tab，和 Blender 用 Tab 進出編輯模式一樣）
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
            # 取消：拖到一半就取消那一下；不然取消刀子 → 清掉點模式的選取。不會離開工具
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
        """翻好的事件交給工具（按法已經是工具認得的樣子）。"""
        tool = self.tool
        t, v = e.type, e.value
        if tool.busy:
            # 拖曳 / 畫線 / 平滑 / 切片 / 標記刪除到一半：所有事件先交給工具
            tool.on_event(e, co)
            self._update_status(context)
            return {'RUNNING_MODAL'}
        # 按著 Alt 的滑鼠鍵放行：Maya 鍵位用 Alt+左 / 中 / 右鍵轉視角、平移、縮放，
        # Blender 鍵位開「模擬三鍵滑鼠」時 Alt+左鍵也是轉視角。
        # 例外：點模式、面模式的 Alt+左鍵是視角切片（工具的 ALT_LMB）。
        if e.alt and t in {'LEFTMOUSE', 'MIDDLEMOUSE', 'RIGHTMOUSE'}:
            if not (t == 'LEFTMOUSE' and getattr(tool, "ALT_LMB", False)):
                return {'PASS_THROUGH'}
        if t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            if (e.ctrl or e.shift) and tool.on_wheel(e, t == 'WHEELUPMOUSE'):
                self._update_status(context)
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        if v == 'PRESS' and t in {'ESC', 'RIGHTMOUSE'} and not (e.ctrl or e.shift or e.alt):
            # 右鍵：面模式在導引線上 = 刪掉那一段；其他地方 = 刀子加一個點。Esc：取消刀子 → 清掉選取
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

    # ------------------------------------------------------------------ 上方的提示介面

    def _hud_click(self, context, e, co):
        """左鍵按在提示介面的分頁列上：分頁切模式 / 收起說明；抓把拖曳移動介面（雙擊回原位）。
        不在分頁列上回傳 None（說明的部分點下去照樣畫在模型上）。"""
        global _show_hints
        rz = self.hud.get("resize")
        if rz is not None and rz[0] <= co[0] < rz[2] and rz[1] <= co[1] < rz[3]:
            # 右下角的把手：拖曳縮放（以介面上緣中間為中心），雙擊回到原本大小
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
    """找一個 3D 視窗（優先用目前的）：(window, area, region)。"""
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
    """Source 欄位換了物件（在等待中挑好、或執行中換別的）：用欄位裡的物件開始 / 重開工具。"""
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
        import traceback
        traceback.print_exc()
    return None


def _source_changed(scene, context):
    if _quiet:
        return
    obj = scene.paintopo_source
    if obj is not None:
        src = source_of(obj)  # 拖進來的是 retopo 物件：換成它的高模
        if src is not obj:
            _set_source(scene, src)
            obj = src
    if obj is None:
        return
    live = running_tool()
    if live is None and not context.window_manager.paintopo_waiting:
        return  # 只是先挑好，按 Retopo Mode 才開始
    if live is not None and getattr(live, "source_name", None) == obj.name:
        return
    bpy.app.timers.register(_start_from_field, first_interval=0.0)


def _source_poll(_scene, obj):
    return obj.type == 'MESH' and not obj.get("paintopo_source")


def leave_retopo(context):
    """離開 Retopo Mode：結束工具、不再等使用者挑物件。"""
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


class PAINTOPO_OT_leave_retopo(bpy.types.Operator):
    """Leave Retopo Mode and switch the active object to this mode"""
    bl_idname = "paintopo.leave_retopo"
    bl_label = "Leave Retopo Mode"
    bl_options = {'REGISTER', 'INTERNAL'}

    mode: bpy.props.StringProperty(default='OBJECT', options={'SKIP_SAVE'})

    def execute(self, context):
        leave_retopo(context)
        obj = context.active_object
        if obj is not None and self.mode != obj.mode:
            try:
                bpy.ops.object.mode_set(mode=self.mode)
            except (RuntimeError, TypeError) as e:
                self.report({'WARNING'}, str(e))
        return {'FINISHED'}


class PAINTOPO_MT_mode(bpy.types.Menu):
    """標題列左上角的模式選單：Blender 的物件模式加上 Retopo Mode。"""
    bl_idname = "PAINTOPO_MT_mode"
    bl_label = "Mode"

    def draw(self, context):
        layout = self.layout
        on = is_retopo(context)
        obj = context.active_object
        if not on:
            layout.operator_enum("object.mode_set", "mode")
        else:
            items = bpy.types.Object.bl_rna.properties["mode"].enum_items
            kinds = MESH_MODES if obj is not None and obj.type == 'MESH' else ('OBJECT',)
            for ident in kinds:
                it = items.get(ident)
                if it is None:
                    continue
                op = layout.operator(PAINTOPO_OT_leave_retopo.bl_idname, text=it.name, icon=it.icon)
                op.mode = ident
        layout.separator()
        layout.operator(PAINTOPO_OT_retopo_mode.bl_idname,
                        text="Leave Retopo Mode" if on else "Retopo Mode", icon=RETOPO_ICON)


# ---------------------------------------------------------------- 3D 視窗標題列：模式選單換成有 Retopo Mode 的

class _LayoutProxy:
    """把 UILayout 包起來：只攔「object.mode_set 的模式下拉選單」，其他全部照原樣轉給 Blender。"""
    __slots__ = ("_l",)
    _WRAP = {"row", "column", "split", "box", "grid_flow", "column_flow"}

    def __init__(self, layout):
        object.__setattr__(self, "_l", layout)

    def __getattr__(self, name):
        attr = getattr(self._l, name)
        if name in _LayoutProxy._WRAP:
            def wrapped(*a, **k):
                return _LayoutProxy(attr(*a, **k))
            return wrapped
        if name == "operator_menu_enum":
            layout = self._l

            def mode_menu(op, prop, **k):
                if op != "object.mode_set" or prop != "mode":
                    return attr(op, prop, **k)
                # layout.menu() 在標題列會畫成 View / Select 那種平面的選單（沒有外框）；
                # prop_with_menu 和原本的 operator_menu_enum 一樣是有外框、有下拉箭頭的按鈕，點了打開我們的選單。
                # 按鈕上的字和圖示 = paintopo_mode_ui 目前的值（目前的模式 / Retopo Mode）；給 text 會多一個標籤
                return layout.prop_with_menu(bpy.context.window_manager, "paintopo_mode_ui", text="",
                                             menu=PAINTOPO_MT_mode.bl_idname)
            return mode_menu
        return attr

    def __setattr__(self, name, value):
        setattr(self._l, name, value)


class _HeaderProxy:
    __slots__ = ("_h", "layout")

    def __init__(self, header):
        self._h = header
        self.layout = _LayoutProxy(header.layout)

    def __getattr__(self, name):
        return getattr(self._h, name)


RETOPO_ID = 'PAINTOPO_RETOPO'
_MODE_ITEMS = []   # 標題列模式按鈕用的 enum：Blender 的物件模式 + Retopo Mode（register 時建）
_MODE_INDEX = {}


def _build_mode_items():
    _MODE_ITEMS.clear()
    for i, it in enumerate(bpy.types.Object.bl_rna.properties["mode"].enum_items):
        _MODE_ITEMS.append((it.identifier, it.name, it.description, it.icon, i))
    _MODE_ITEMS.append((RETOPO_ID, "Retopo Mode", "Paintopo retopology", RETOPO_ICON, len(_MODE_ITEMS)))
    _MODE_INDEX.clear()
    _MODE_INDEX.update({ident: n for ident, _name, _d, _i, n in _MODE_ITEMS})


def _mode_ui_get(_wm):
    """目前的模式（只用來顯示；按鈕的文字和圖示是畫的時候直接給的）。"""
    try:
        if is_retopo():
            return _MODE_INDEX[RETOPO_ID]
        obj = bpy.context.active_object
        return _MODE_INDEX.get(obj.mode if obj is not None else 'OBJECT', 0)
    except (AttributeError, KeyError, ReferenceError):
        return 0


def _mode_ui_set(_wm, _value):
    pass  # 按鈕只負責打開選單，切模式由選單裡的項目做


_header_draw_orig = None


def _header_draw(self, context):
    _header_draw_orig(_HeaderProxy(self), context)


def _patch_header():
    global _header_draw_orig
    hdr = bpy.types.VIEW3D_HT_header
    if _header_draw_orig is None and getattr(hdr.draw, "__name__", "") != "_header_draw":
        _header_draw_orig = hdr.draw
        hdr.draw = _header_draw


def _unpatch_header():
    global _header_draw_orig
    hdr = getattr(bpy.types, "VIEW3D_HT_header", None)
    if hdr is not None and _header_draw_orig is not None and hdr.draw is _header_draw:
        hdr.draw = _header_draw_orig
    _header_draw_orig = None


class PAINTOPO_PT_panel(bpy.types.Panel):
    bl_label = "Paintopo"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Paintopo"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        active = running_mode()  # 只有工具執行中才高亮目前的模式
        waiting = bool(getattr(getattr(context, "window_manager", None), "paintopo_waiting", False))
        on = active is not None or waiting

        # Retopo Mode 開關（標題列的模式選單也會跟著顯示 Retopo Mode）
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

        # 要拓樸的物件：選著 mesh 進來會自動填；沒選就在這裡挑，或從 Outliner 拖進來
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

        # 顯示：背面剔除（新加的面擋住視線時關掉背面）
        row = layout.row()
        row.operator(PAINTOPO_OT_backface.bl_idname, text="Backface Culling", icon='NORMALS_FACE',
                     depress=backface_on(context))
        if not on:
            layout.label(text="Select the high-poly (or its _retopo).")


def _draw_stats(layout, live):
    """網格的頂點 / 邊 / 面 / 三角面；面模式有預覽時多一塊「填下去之後」（Ctrl+滾輪改密度會即時更新）。"""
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


classes = (PAINTOPO_OT_draw, PAINTOPO_OT_retopo_mode, PAINTOPO_OT_leave_retopo, PAINTOPO_MT_mode,
           PAINTOPO_OT_backface, PAINTOPO_PT_panel)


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
    _build_mode_items()
    bpy.types.WindowManager.paintopo_mode_ui = bpy.props.EnumProperty(
        name="Mode", items=_MODE_ITEMS, get=_mode_ui_get, set=_mode_ui_set, options={'SKIP_SAVE'},
        description="Object interaction mode, or Paintopo's Retopo Mode")
    for cls in classes:
        bpy.utils.register_class(cls)
    _patch_header()


def unregister():
    _unpatch_header()
    live = running_tool()
    if live is not None:
        try:
            live._finish(bpy.context)
        except Exception:
            pass
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.WindowManager.paintopo_mode_ui
    del bpy.types.WindowManager.paintopo_waiting
    del bpy.types.Scene.paintopo_source
    del bpy.types.Scene.paintopo_mode
    del bpy.types.Scene.paintopo_relax
    del bpy.types.Scene.paintopo_quad_size
