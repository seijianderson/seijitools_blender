# SPDX-License-Identifier: GPL-3.0-or-later
"""Graph Easing

Sets how strongly Bezier keyframes ease, as a percentage, in the Graph Editor.

    100 %  Blender's default: the handle covers a third of the way to the next key
      0 %  no easing: the handle sits on the keyframe
    300 %  the handle reaches all the way to the next key

  * Sidebar (N) > Easing: sliders for the handle before the key, the one after
    it, or both.
  * Handle Angle: Keep leaves the angle of the handles alone, Flat makes them
    horizontal. A handle at 0 % has no angle: with Keep it comes back out at the
    one it had, or along the straight line to the next key. It applies to the
    sliders, the % buttons and Alt+E.
  * Flatten turns handles horizontal and keeps their easing percentage.
  * Alt+E: drag left / right to set it
        A before, D after, S both sides, F flatten, Shift fine,
        Ctrl 10 % steps, or type a number. Click to confirm, Esc to cancel.
"""

import time

import bpy
from bpy.props import EnumProperty, FloatProperty

OP_DRAG = "graph.seiji_ease_drag"
OP_SET = "graph.seiji_ease_set"
OP_FLATTEN = "graph.seiji_ease_flatten"
OP_RESET = "graph.seiji_ease_reset"

SHORTCUTS = (("Graph Editor", OP_DRAG),)

SIDE_ITEMS = (
    ('BEFORE', "Before", "The handle before the keyframe: how the motion arrives"),
    ('BOTH', "Both", "The handles on both sides of the keyframe"),
    ('AFTER', "After", "The handle after the keyframe: how the motion leaves"),
)
ANGLE_ITEMS = (
    ('KEEP', "Keep", "Keep the angle of the handles when changing the easing"),
    ('FLAT', "Flat", "Make the handles horizontal when changing the easing"),
)
SIDES = {'BEFORE': (-1,), 'AFTER': (1,), 'BOTH': (-1, 1)}
MAX_PERCENT = 300.0


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------

class Handle:
    """One handle of a keyframe, with the key it points toward."""

    __slots__ = ("fcurve", "index", "side", "third", "slope_to_key")

    def __init__(self, fcurve, index, side):
        keys = fcurve.keyframe_points
        self.fcurve = fcurve
        self.index = index
        self.side = side
        dx = keys[index + side].co.x - self.key.co.x
        self.third = dx / 3.0
        self.slope_to_key = (keys[index + side].co.y - self.key.co.y) / dx

    @property
    def key(self):
        # Always looked up: FCurve.update() can move the keyframes in memory,
        # so a kept reference would point at the old ones.
        return self.fcurve.keyframe_points[self.index]

    @property
    def co(self):
        return self.key.handle_left if self.side < 0 else self.key.handle_right

    @property
    def percent(self):
        return max((self.co.x - self.key.co.x) / self.third * 100.0, 0.0)

    def slope(self, live=False):
        """Slope of the handle.

        At 0 % it has none, so it comes out at the angle it had before, or
        along the straight line to the next key, which is what the curve looks
        like then. Going back to horizontal is left to a slider still being
        dragged (`live`), so passing 0 % on the way does not change the curve.
        """
        key = self.key
        dx = self.co.x - key.co.x
        # Blender itself keeps collapsed handles 0.001 frames off the key.
        if abs(dx) > max(1e-3 * abs(self.third), 2e-3):
            return (self.co.y - key.co.y) / dx
        slope, when = _slopes.get(self._memory_key(), (0.0, 0.0))
        if slope != 0.0 or (live and time.monotonic() - when < 1.0):
            return slope
        return self.slope_to_key

    def _memory_key(self):
        curve = self.fcurve
        return (curve.id_data.name, curve.data_path, curve.array_index,
                round(self.key.co.x, 3), round(self.key.co.y, 5), self.side)

    def set(self, percent, flat=False, live=False):
        slope = 0.0 if flat else self.slope(live)
        _slopes[self._memory_key()] = (slope, time.monotonic())
        key = self.key
        dx = self.third * percent / 100.0
        position = (key.co.x + dx, key.co.y + dx * slope)
        # Both free: an automatic or aligned handle on the other side would
        # otherwise be recalculated and move too.
        left, right = key.handle_left.copy(), key.handle_right.copy()
        key.handle_left_type = key.handle_right_type = 'FREE'
        key.handle_left = position if self.side < 0 else left
        key.handle_right = position if self.side > 0 else right


_slopes = {}  # handle -> (last slope, when it was set), for handles at 0 %


def _tie_handles(key):
    """Aligned when both handles form a line, free when they do not."""
    manual = {'FREE', 'ALIGNED'}
    if key.handle_left_type not in manual or key.handle_right_type not in manual:
        return  # just reset to automatic
    ax, ay = key.co.x - key.handle_left.x, key.co.y - key.handle_left.y
    bx, by = key.handle_right.x - key.co.x, key.handle_right.y - key.co.y
    straight = False
    if ax > 1e-4 and bx > 1e-4:
        # Relative to the slopes themselves: on a shallow curve every slope is
        # tiny, and linking handles that differ would rotate one of them.
        sa, sb = ay / ax, by / bx
        rounding = 1e-6 * max(1.0, abs(key.co.y)) / min(ax, bx)
        straight = abs(sa - sb) <= max(1e-3 * max(abs(sa), abs(sb)), rounding)
    key.handle_left_type = key.handle_right_type = 'ALIGNED' if straight else 'FREE'


def _curves(context):
    space = context.space_data
    if space is None or space.type != 'GRAPH_EDITOR' or space.mode != 'FCURVES':
        return []
    return context.editable_fcurves or []


def _selected(fcurve):
    keys = fcurve.keyframe_points
    n = len(keys)
    if not n:
        return []
    flags = [False] * n
    picked = set()
    for name in ("select_control_point", "select_left_handle", "select_right_handle"):
        keys.foreach_get(name, flags)
        picked.update(i for i, on in enumerate(flags) if on)
    return sorted(picked)


def handles(context, side):
    """Selected handles that shape a Bezier segment."""
    out = []
    for fcurve in _curves(context):
        keys = fcurve.keyframe_points
        for i in _selected(fcurve):
            for s in SIDES[side]:
                if not 0 <= i + s < len(keys):
                    continue
                start = keys[i] if s > 0 else keys[i - 1]
                if start.interpolation == 'BEZIER' and keys[i + s].co.x != keys[i].co.x:
                    out.append(Handle(fcurve, i, s))
    return out


def finish(context, edited):
    """Settle handle types, then let Blender recalculate the curves."""
    curves = {}
    for handle in edited:
        _tie_handles(handle.key)
        curves[handle.fcurve.as_pointer()] = handle.fcurve
    for fcurve in curves.values():
        fcurve.update()
        fcurve.id_data.update_tag()
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type in {'GRAPH_EDITOR', 'DOPESHEET_EDITOR', 'VIEW_3D'}:
                area.tag_redraw()


def set_easing(context, side, percent, live=False):
    flat = context.scene.seiji_ease_angle == 'FLAT'
    edited = handles(context, side)
    for handle in edited:
        handle.set(min(max(percent, 0.0), MAX_PERCENT), flat, live)
    finish(context, edited)
    return len(edited)


def average(items):
    return sum(h.percent for h in items) / len(items) if items else 0.0


# ---------------------------------------------------------------------------
# Sliders: they read and write the selected handles directly
# ---------------------------------------------------------------------------

def _slider(side, name, description):
    return FloatProperty(
        name=name, description=description, subtype='PERCENTAGE', precision=0, step=100,
        min=0.0, max=MAX_PERCENT, soft_min=0.0, soft_max=200.0, default=100.0,
        get=lambda self: average(handles(bpy.context, side)),
        set=lambda self, value: set_easing(bpy.context, side, value, live=True) and None,
        options={'SKIP_SAVE'})


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class _GraphOperator:
    @classmethod
    def poll(cls, context):
        space = context.space_data
        return space is not None and space.type == 'GRAPH_EDITOR' and space.mode == 'FCURVES'

    def warn(self):
        self.report({'WARNING'}, "Select Bezier keyframes first")
        return {'CANCELLED'}


class GRAPH_OT_seiji_ease_set(_GraphOperator, bpy.types.Operator):
    """Set the easing of the selected keyframes. Handle Angle decides whether they keep their angle"""
    bl_idname = OP_SET
    bl_label = "Set Easing"
    bl_options = {'REGISTER', 'UNDO'}

    side: EnumProperty(name="Side", items=SIDE_ITEMS, default='BOTH', options={'SKIP_SAVE'})
    percent: FloatProperty(name="Easing", subtype='PERCENTAGE', precision=0,
                           min=0.0, max=MAX_PERCENT, soft_max=200.0, default=100.0)

    def execute(self, context):
        return {'FINISHED'} if set_easing(context, self.side, self.percent) else self.warn()


class GRAPH_OT_seiji_ease_flatten(_GraphOperator, bpy.types.Operator):
    """Turn the handles horizontal, keeping their easing percentage"""
    bl_idname = OP_FLATTEN
    bl_label = "Flatten Handles"
    bl_options = {'REGISTER', 'UNDO'}

    side: EnumProperty(name="Side", items=SIDE_ITEMS, default='BOTH', options={'SKIP_SAVE'})

    def execute(self, context):
        edited = handles(context, self.side)
        if not edited:
            return self.warn()
        for handle in edited:
            handle.set(handle.percent, flat=True)
        finish(context, edited)
        return {'FINISHED'}


class GRAPH_OT_seiji_ease_reset(_GraphOperator, bpy.types.Operator):
    """Give the selected keyframes Blender's default automatic handles again"""
    bl_idname = OP_RESET
    bl_label = "Reset to Automatic"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        edited = handles(context, 'BOTH')
        if not edited:
            return self.warn()
        for handle in edited:
            _slopes.pop(handle._memory_key(), None)
            handle.key.handle_left_type = handle.key.handle_right_type = 'AUTO_CLAMPED'
        finish(context, edited)
        return {'FINISHED'}


class GRAPH_OT_seiji_ease_drag(_GraphOperator, bpy.types.Operator):
    """Drag left or right to set the easing of the selected keyframes"""
    bl_idname = OP_DRAG
    bl_label = "Drag Easing"
    bl_options = {'REGISTER', 'UNDO', 'BLOCKING', 'GRAB_CURSOR'}

    side: EnumProperty(name="Side", items=SIDE_ITEMS, default='BOTH', options={'SKIP_SAVE'})

    def invoke(self, context, event):
        for fcurve in _curves(context):
            fcurve.update()  # settles duplicate keys now, so indices stay valid
        self._all = handles(context, 'BOTH')
        if not self._all:
            return self.warn()
        self._saved = [(h, h.key.handle_left_type, h.key.handle_right_type,
                        h.key.handle_left.copy(), h.key.handle_right.copy()) for h in self._all]
        self._flat = context.scene.seiji_ease_angle == 'FLAT'
        self._typed = ""
        self._last_x = event.mouse_x
        self._start()
        self._show(context)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _start(self):
        self._active = [h for h in self._all if h.side in SIDES[self.side]]
        self._percent = average(self._active)

    def _restore(self, context):
        for handle, left_type, right_type, left, right in self._saved:
            key = handle.key
            key.handle_left_type, key.handle_right_type = 'FREE', 'FREE'
            key.handle_left, key.handle_right = left, right
            key.handle_left_type, key.handle_right_type = left_type, right_type
        for fcurve in {h.fcurve.as_pointer(): h.fcurve for h in self._all}.values():
            fcurve.update()
            fcurve.id_data.update_tag()

    def _apply(self, context, percent):
        self._restore(context)
        for handle in self._active:
            handle.set(percent, self._flat)
        finish(context, self._active)

    def _value(self, event):
        if self._typed:
            return min(float(self._typed), MAX_PERCENT)
        value = min(max(self._percent, 0.0), MAX_PERCENT)
        return round(value / 10.0) * 10.0 if event is not None and event.ctrl else value

    def _show(self, context, event=None):
        side = dict((i[0], i[1]) for i in SIDE_ITEMS)[self.side]
        value = self._typed + "_" if self._typed else f"{self._value(event):.0f}"
        context.area.header_text_set(
            f"Easing: {value} %    |    {side}  (A before, D after, S both)    |    "
            f"F: flatten {'on' if self._flat else 'off'}    |    Shift: fine    |    "
            "Ctrl: 10 % steps    |    type a number")

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self._restore(context)
            context.area.header_text_set(None)
            context.area.tag_redraw()
            return {'CANCELLED'}
        if event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            context.area.header_text_set(None)
            context.area.tag_redraw()
            return {'FINISHED'}

        if event.type == 'MOUSEMOVE':
            step = (event.mouse_x - self._last_x) * 0.5
            self._last_x = event.mouse_x
            self._percent += step * (0.1 if event.shift else 1.0)
            self._percent = min(max(self._percent, 0.0), MAX_PERCENT)
        elif event.value == 'PRESS' and event.type in {'A', 'S', 'D'}:
            self._restore(context)
            self.side = {'A': 'BEFORE', 'S': 'BOTH', 'D': 'AFTER'}[event.type]
            self._start()
        elif event.value == 'PRESS' and event.type == 'F':
            self._flat = not self._flat
        elif event.value == 'PRESS' and event.type == 'BACK_SPACE':
            self._typed = self._typed[:-1]
        elif event.value == 'PRESS' and event.unicode and event.unicode in "0123456789":
            self._typed += event.unicode
        elif event.type not in {'LEFT_CTRL', 'RIGHT_CTRL'}:
            return {'RUNNING_MODAL'}

        self._apply(context, self._value(event))
        self._show(context, event)
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        if context.area is not None:
            context.area.header_text_set(None)


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class GRAPH_PT_seiji_easing(bpy.types.Panel):
    bl_label = "Easing"
    bl_idname = "GRAPH_PT_seiji_easing"
    bl_space_type = 'GRAPH_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Easing"

    @classmethod
    def poll(cls, context):
        return context.space_data.mode == 'FCURVES'

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        before, after = handles(context, 'BEFORE'), handles(context, 'AFTER')
        if not before and not after:
            layout.label(text="Select Bezier keyframes", icon='INFO')

        col = layout.column(align=True)
        col.label(text="Handle Angle")
        col.row(align=True).prop(scene, "seiji_ease_angle", expand=True)

        col = layout.column(align=True)
        col.enabled = bool(before or after)
        col.prop(scene, "seiji_ease_both", slider=True)
        row = col.row(align=True)
        for percent in (0, 50, 100, 150):
            op = row.operator(OP_SET, text=f"{percent}%")
            op.side, op.percent = 'BOTH', percent

        col = layout.column(align=True)
        row = col.row(align=True)
        row.enabled = bool(before)
        row.prop(scene, "seiji_ease_before", slider=True)
        row = col.row(align=True)
        row.enabled = bool(after)
        row.prop(scene, "seiji_ease_after", slider=True)

        col = layout.column(align=True)
        col.enabled = bool(before or after)
        col.label(text="Flatten Now")
        row = col.row(align=True)
        for side, label, _desc in SIDE_ITEMS:
            row.operator(OP_FLATTEN, text=label).side = side
        layout.operator(OP_RESET, icon='LOOP_BACK')


def draw_menu(self, _context):
    self.layout.separator()
    self.layout.operator(OP_DRAG)
    self.layout.operator(OP_FLATTEN)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

classes = (
    GRAPH_OT_seiji_ease_set,
    GRAPH_OT_seiji_ease_flatten,
    GRAPH_OT_seiji_ease_reset,
    GRAPH_OT_seiji_ease_drag,
    GRAPH_PT_seiji_easing,
)

_keymaps = []
_state = {"classes": [], "props": False, "ui": False}


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)

    bpy.types.Scene.seiji_ease_angle = EnumProperty(
        name="Handle Angle", items=ANGLE_ITEMS, default='KEEP')
    bpy.types.Scene.seiji_ease_both = _slider(
        'BOTH', "Both Sides", "Easing on both sides of the selected keyframes. 100 is Blender's default, 0 is none")
    bpy.types.Scene.seiji_ease_before = _slider(
        'BEFORE', "Before Key", "How strongly the motion eases into the selected keyframes")
    bpy.types.Scene.seiji_ease_after = _slider(
        'AFTER', "After Key", "How strongly the motion eases out of the selected keyframes")
    _state["props"] = True

    bpy.types.GRAPH_MT_key.append(draw_menu)
    _state["ui"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Graph Editor", space_type='GRAPH_EDITOR')
        kmi = km.keymap_items.new(OP_DRAG, 'E', 'PRESS', alt=True)
        _keymaps.append((km, kmi))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()
    _slopes.clear()

    if _state["ui"]:
        bpy.types.GRAPH_MT_key.remove(draw_menu)
        _state["ui"] = False
    if _state["props"]:
        del bpy.types.Scene.seiji_ease_after
        del bpy.types.Scene.seiji_ease_before
        del bpy.types.Scene.seiji_ease_both
        del bpy.types.Scene.seiji_ease_angle
        _state["props"] = False
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
