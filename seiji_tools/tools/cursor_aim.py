# SPDX-License-Identifier: GPL-3.0-or-later
"""Cursor Aim

Shift + Right Click places the 3D cursor on the surface with Z along the
surface normal. Keep holding and drag to aim the cursor's Y axis along the
surface, release to set it.

  * Ctrl while dragging  -> 15 degree steps, measured from the surface's own
                            orientation
  * Esc                  -> put the cursor back where it was

Placement is Blender's own Set 3D Cursor with Geometry orientation, so it
follows the same surfaces in Object and Edit Mode. Off the surface the cursor
faces the view, as usual, and dragging aims Y in the view plane.
"""

import math

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix

OP_AIM = "view3d.cursor_aim"

SHORTCUTS = (("3D View", OP_AIM),)

SNAP_STEP = math.radians(15)
DRAG_START = 8  # pixels, before UI scale: a plain click should not aim


_guide = {"handle": None, "line": None}


def _draw_guide():
    if _guide["line"] is None:
        return
    color = bpy.context.preferences.themes[0].user_interface.axis_y
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    batch = batch_for_shader(shader, 'LINES', {"pos": _guide["line"]})
    shader.bind()
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", 2.5 * bpy.context.preferences.system.ui_scale)
    shader.uniform_float("color", (color[0], color[1], color[2], 1.0))
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    batch.draw(shader)
    gpu.state.blend_set('NONE')


def _guide_on():
    if _guide["handle"] is None:
        _guide["handle"] = bpy.types.SpaceView3D.draw_handler_add(
            _draw_guide, (), 'WINDOW', 'POST_VIEW')


def _guide_off():
    _guide["line"] = None
    if _guide["handle"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_guide["handle"], 'WINDOW')
        _guide["handle"] = None


def aim_vector(region, rv3d, mouse, origin, normal):
    """Vector from `origin` to the mouse, on the plane through `origin`."""
    start = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse)
    ray = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse)
    facing = ray.dot(normal)
    if abs(facing) > 1e-5:
        dist = (origin - start).dot(normal) / facing
        if dist > 0.0 or not rv3d.is_perspective:
            return start + ray * dist - origin
    # The mouse is past the plane's horizon: head the way the view ray goes.
    return ray - normal * facing


class VIEW3D_OT_cursor_aim(bpy.types.Operator):
    """Place the 3D cursor on the surface. Drag to aim its Y axis, release to set it"""
    bl_idname = OP_AIM
    bl_label = "Place and Aim 3D Cursor"

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.area.type == 'VIEW_3D'
                and context.region is not None and context.region.type == 'WINDOW'
                and context.region_data is not None)

    def invoke(self, context, event):
        cursor = context.scene.cursor
        self._before = cursor.matrix.copy()
        bpy.ops.view3d.cursor3d('INVOKE_DEFAULT', use_depth=True, orientation='GEOM')

        self._origin = cursor.matrix.to_translation()
        self._rot = cursor.matrix.to_3x3().normalized()
        self._press = (event.mouse_region_x, event.mouse_region_y)
        self._button = event.type
        self._aiming = False

        _guide_on()
        context.area.header_text_set("Drag to aim cursor Y    |    Ctrl: 15\u00b0 steps    |    Esc: cancel")
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'ESC' and event.value == 'PRESS':
            context.scene.cursor.matrix = self._before
            self._finish(context)
            return {'CANCELLED'}
        if event.type == self._button and event.value == 'RELEASE':
            self._finish(context)
            return {'FINISHED'}
        if event.type in {'MOUSEMOVE', 'LEFT_CTRL', 'RIGHT_CTRL'}:
            self._aim(context, event)
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        self._finish(context)

    def _aim(self, context, event):
        mouse = (event.mouse_region_x, event.mouse_region_y)
        if not self._aiming:
            limit = DRAG_START * context.preferences.system.ui_scale
            if math.dist(mouse, self._press) < limit:
                return
            self._aiming = True

        x_axis, y_axis, z_axis = self._rot.col
        vec = aim_vector(context.region, context.region_data, mouse, self._origin, z_axis)
        if vec.length < 1e-9:
            return
        angle = math.atan2(-vec.dot(x_axis), vec.dot(y_axis))
        if event.ctrl:
            angle = round(angle / SNAP_STEP) * SNAP_STEP

        rot = self._rot @ Matrix.Rotation(angle, 3, 'Z')
        context.scene.cursor.matrix = Matrix.LocRotScale(self._origin, rot, None)
        _guide["line"] = (self._origin.copy(), self._origin + rot.col[1] * vec.length)
        self._redraw(context)

    def _finish(self, context):
        _guide_off()
        if context.area is not None:
            context.area.header_text_set(None)
        self._redraw(context)

    @staticmethod
    def _redraw(context):
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()


_keymaps = []
_state = {"class": False}


def register():
    bpy.utils.register_class(VIEW3D_OT_cursor_aim)
    _state["class"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="3D View", space_type='VIEW_3D')
        kmi = km.keymap_items.new(OP_AIM, 'RIGHTMOUSE', 'PRESS', shift=True)
        _keymaps.append((km, kmi))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()
    _guide_off()

    if _state["class"]:
        bpy.utils.unregister_class(VIEW3D_OT_cursor_aim)
        _state["class"] = False
