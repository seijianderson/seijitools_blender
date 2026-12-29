# SPDX-License-Identifier: GPL-3.0-or-later
"""Slide to Vertex

Like vertex slide, but along the straight line between two selected vertices.
They do not need an edge or face between them, and in multi-object editing
they can be in different meshes.

Select a target vertex, then the vertex to move, and press Shift+Alt+V. The
last selected vertex slides: 0 is where it was, 1 is on the target.

  * Mouse                -> slide        Shift -> fine    Ctrl -> 0.1 steps
  * Type a number        -> exact factor (0.5 is halfway)
  * F                    -> slide the other vertex instead
  * C                    -> allow going past the two ends
  * Click / Enter        -> confirm      Right click / Esc -> cancel

Mirror modifier clipping is respected.
"""

import bmesh
import bpy
import gpu
from bpy.props import BoolProperty, FloatProperty
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

OP_SLIDE = "mesh.slide_to_vertex"

SHORTCUTS = (("Mesh", OP_SLIDE),)

MIN_SCREEN = 12.0    # px: shorter than this, the line points at the viewer
FALLBACK_PX = 200.0  # px of horizontal mouse travel for the full distance then


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------

class Point:
    """One selected vertex, with its position when the slide started."""

    def __init__(self, ob, bm, vert):
        self.ob = ob
        self.bm = bm
        self.vert = vert
        self.co = vert.co.copy()
        self.world = ob.matrix_world @ self.co
        self.to_local = ob.matrix_world.inverted_safe()
        self.clip = self._clip_axes()

    def _clip_axes(self):
        """{axis: True if the vertex sits on that mirror plane}"""
        axes = {}
        for mod in self.ob.modifiers:
            if (mod.type == 'MIRROR' and mod.show_viewport and mod.use_clip
                    and mod.mirror_object is None):
                for i in range(3):
                    if mod.use_axis[i]:
                        on_plane = abs(self.co[i]) <= mod.merge_threshold
                        axes[i] = axes.get(i, False) or on_plane
        return axes

    def move_to(self, world):
        co = self.to_local @ world
        for i, on_plane in self.clip.items():
            if on_plane:
                co[i] = self.co[i]
            elif co[i] * self.co[i] < 0.0:
                co[i] = 0.0
        self._set(co)

    def restore(self):
        self._set(self.co)

    def _set(self, co):
        self.vert.co = co
        faces = self.vert.link_faces
        for face in faces:
            face.normal_update()
        for vert in {v for face in faces for v in face.verts} | {self.vert}:
            vert.normal_update()
        bmesh.update_edit_mesh(self.ob.data, loop_triangles=True, destructive=False)


def find_pair(context):
    """(vertex to move, target), or None unless exactly two are selected."""
    objects = context.objects_in_mode_unique_data
    if sum(ob.data.total_vert_sel for ob in objects) != 2:
        return None
    points = []
    active = None
    for ob in objects:
        if not ob.data.total_vert_sel:
            continue
        bm = bmesh.from_edit_mesh(ob.data)
        last = bm.select_history.active if ob == context.active_object else None
        for vert in bm.verts:
            if vert.select:
                point = Point(ob, bm, vert)
                points.append(point)
                if vert == last:
                    active = point
    if len(points) != 2:
        return None
    if active is points[0]:
        points.reverse()
    return points[1], points[0]


def screen_factor(region, rv3d, start, end, delta):
    """Slide factor for a mouse movement of `delta` pixels. None if undefined."""
    a = view3d_utils.location_3d_to_region_2d(region, rv3d, start)
    b = view3d_utils.location_3d_to_region_2d(region, rv3d, end)
    if a is None or b is None or (b - a).length < MIN_SCREEN:
        return delta.x / FALLBACK_PX
    line = b - a
    s = delta.dot(line) / line.length_squared
    # Undo perspective foreshortening, so the vertex stays under the mouse.
    w0 = (rv3d.perspective_matrix @ start.to_4d()).w
    w1 = (rv3d.perspective_matrix @ end.to_4d()).w
    div = w1 + s * (w0 - w1)
    if div <= 1e-6:
        return None
    return s * w0 / div


# ---------------------------------------------------------------------------
# Guide line
# ---------------------------------------------------------------------------

_guide = {"handle": None, "line": None}


def _draw_guide():
    if _guide["line"] is None:
        return
    prefs = bpy.context.preferences
    color = prefs.themes[0].view_3d.edge_select
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    batch = batch_for_shader(shader, 'LINES', {"pos": _guide["line"]})
    shader.bind()
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", 2.0 * prefs.system.ui_scale)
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


# ---------------------------------------------------------------------------
# Operator
# ---------------------------------------------------------------------------

class MESH_OT_slide_to_vertex(bpy.types.Operator):
    """Slide the last selected vertex in a straight line toward the other selected vertex"""
    bl_idname = OP_SLIDE
    bl_label = "Slide to Vertex"
    bl_options = {'REGISTER', 'UNDO', 'BLOCKING'}

    factor: FloatProperty(
        name="Factor", description="0 is the original position, 1 is on the other vertex",
        default=0.0, soft_min=0.0, soft_max=1.0, step=1, precision=3, options={'SKIP_SAVE'})
    flip: BoolProperty(
        name="Slide the Other Vertex", description="Move the first selected vertex instead of the last",
        default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH'

    def _setup(self, context):
        pair = find_pair(context)
        if pair is None:
            self.report({'WARNING'}, "Select exactly two vertices; the last one selected will slide")
            return False
        self._pair = pair
        return True

    def _apply(self):
        mover, target = reversed(self._pair) if self.flip else self._pair
        mover.move_to(mover.world.lerp(target.world, self.factor))

    def execute(self, context):
        if not self._setup(context):
            return {'CANCELLED'}
        self._apply()
        return {'FINISHED'}

    def invoke(self, context, event):
        if context.region_data is None or context.region.type != 'WINDOW':
            return self.execute(context)
        if not self._setup(context):
            return {'CANCELLED'}
        self.factor = 0.0
        self._mouse = Vector((event.mouse_region_x, event.mouse_region_y))
        self._delta = Vector((0.0, 0.0))
        self._typed = ""
        self._clamp = True
        _guide_on()
        self._update(context, event)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            for point in self._pair:
                point.restore()
            self._finish(context)
            return {'CANCELLED'}
        if event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            self._finish(context)
            return {'FINISHED'}

        if event.type == 'MOUSEMOVE':
            mouse = Vector((event.mouse_region_x, event.mouse_region_y))
            self._delta += (mouse - self._mouse) * (0.1 if event.shift else 1.0)
            self._mouse = mouse
        elif event.value == 'PRESS':
            if event.type == 'F':
                for point in self._pair:
                    point.restore()
                self.flip = not self.flip
                self._delta.zero()
            elif event.type == 'C':
                self._clamp = not self._clamp
            elif event.type == 'BACK_SPACE':
                self._typed = self._typed[:-1]
            elif event.unicode == '-':
                self._typed = self._typed[1:] if self._typed.startswith('-') else '-' + self._typed
            elif event.unicode in {'.', ','}:
                if '.' not in self._typed:
                    self._typed += '.'
            elif event.unicode and event.unicode in "0123456789":
                self._typed += event.unicode

        self._update(context, event)
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        self._finish(context)

    def _update(self, context, event):
        mover, target = reversed(self._pair) if self.flip else self._pair
        if self._typed:
            try:
                self.factor = float(self._typed)
            except ValueError:
                pass  # only "-" or "." so far
        else:
            factor = screen_factor(
                context.region, context.region_data, mover.world, target.world, self._delta)
            if factor is not None:
                if event.ctrl:
                    factor = round(factor, 2 if event.shift else 1)
                self.factor = min(max(factor, 0.0), 1.0) if self._clamp else factor
        self._apply()

        _guide["line"] = (mover.world.copy(), target.world.copy())
        value = self._typed + "_" if self._typed else f"{self.factor:.3f}"
        context.area.header_text_set(
            f"Slide to Vertex: {value}    |    F: other vertex    |    "
            f"C: clamp {'on' if self._clamp else 'off'}    |    Shift: fine    |    "
            "Ctrl: 0.1 steps    |    type a factor")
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


def draw_menu(self, context):
    self.layout.separator()
    self.layout.operator(OP_SLIDE)


_keymaps = []
_state = {"class": False, "ui": False}


def register():
    bpy.utils.register_class(MESH_OT_slide_to_vertex)
    _state["class"] = True

    bpy.types.VIEW3D_MT_edit_mesh_vertices.append(draw_menu)
    _state["ui"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Mesh", space_type='EMPTY')
        kmi = km.keymap_items.new(OP_SLIDE, 'V', 'PRESS', shift=True, alt=True)
        _keymaps.append((km, kmi))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()
    _guide_off()

    if _state["ui"]:
        bpy.types.VIEW3D_MT_edit_mesh_vertices.remove(draw_menu)
        _state["ui"] = False

    if _state["class"]:
        bpy.utils.unregister_class(MESH_OT_slide_to_vertex)
        _state["class"] = False
