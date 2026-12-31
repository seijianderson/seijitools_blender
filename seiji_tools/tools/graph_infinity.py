# SPDX-License-Identifier: GPL-3.0-or-later
"""Graph Infinity

What a curve does before its first key and after its last one. Graph Editor
sidebar (N) > Easing > Infinity, one menu for each end:

    Hold              stays at the value of the end key
    Continue          keeps going at the speed it has there
    Loop              repeats
    Loop with Offset  repeats, each time from where the last one ended
    Ping-Pong         repeats, every other time backwards

Works on the selected curves, or on all curves in view when none is selected.

It is stored in Blender's own terms, so files work without this add-on: loops
are a Cycles modifier, Continue is linear extrapolation. That setting is for
both ends at once, but it follows the outer handle of each end key. A flat
outer handle makes one end hold while the other continues. Outer handles have
no effect between the keys.
"""

import bpy
from bpy.props import EnumProperty

OP_SET = "graph.seiji_infinity_set"

MODES = (
    ('HOLD', "Hold", "Stay at the value of the end key", 'IPO_CONSTANT'),
    ('CONTINUE', "Continue", "Keep going at the speed the curve has at its end key", 'IPO_LINEAR'),
    ('LOOP', "Loop", "Repeat the animation. Smooth when the first and last key have the same value", 'FILE_REFRESH'),
    ('OFFSET', "Loop with Offset", "Repeat, each time from where the last one ended, like walking on", 'NLA_PUSHDOWN'),
    ('MIRROR', "Ping-Pong", "Repeat, every other time backwards", 'ARROW_LEFTRIGHT'),
)
LABELS = {mode[0]: mode[1] for mode in MODES}
ICONS = {mode[0]: mode[3] for mode in MODES}
MODE_ITEMS = [(m[0], m[1], m[2], m[3], i) for i, m in enumerate(MODES)]
SIDE_ITEMS = (('BEFORE', "Before", "Before the first key"), ('AFTER', "After", "After the last key"))

TO_CYCLES = {'LOOP': 'REPEAT', 'OFFSET': 'REPEAT_OFFSET', 'MIRROR': 'MIRROR'}
FROM_CYCLES = {value: key for key, value in TO_CYCLES.items()}


# ---------------------------------------------------------------------------
# One curve
# ---------------------------------------------------------------------------

def _cycles(curve):
    return next((m for m in curve.modifiers if m.type == 'CYCLES'), None)


def _ends(curve, after):
    """End key, the key next to it, and the direction out of the animation."""
    points = curve.keyframe_points
    return (points[-1], points[-2], 1) if after else (points[0], points[1], -1)


def _outer(key, after):
    return key.handle_right if after else key.handle_left


def _slope(a, b):
    return (b.y - a.y) / (b.x - a.x) if abs(b.x - a.x) > 1e-6 else 0.0


def _end_slope(curve, after):
    """Speed of the curve where it meets its end key."""
    key, neighbor, _out = _ends(curve, after)
    kind = (neighbor if after else key).interpolation  # of the segment between the two
    if kind == 'CONSTANT':
        return 0.0
    if kind == 'LINEAR':
        return _slope(neighbor.co, key.co)
    if kind == 'BEZIER':
        inner = key.handle_left if after else key.handle_right
        if abs(inner.x - key.co.x) > 2e-3:
            return _slope(inner, key.co)
        far = neighbor.handle_right if after else neighbor.handle_left
        if abs(far.x - key.co.x) > 2e-3:  # handle on the key: the other one gives the direction
            return _slope(far, key.co)
        return _slope(neighbor.co, key.co)
    step = (neighbor.co.x - key.co.x) / 200
    return (curve.evaluate(key.co.x + step) - key.co.y) / step


def _point_outer(curve, after, slope):
    """Aim the outer handle. Everything between the keys stays as it is."""
    key, neighbor, out = _ends(curve, after)
    if key.interpolation == 'LINEAR':
        if after:
            key.interpolation = 'BEZIER'  # of the segment after the last key: there is none
        else:
            # Linear keys ignore their handles, so draw the same straight line with handles.
            step = (neighbor.co - key.co) / 3
            key.interpolation = 'BEZIER'
            key.handle_right_type = neighbor.handle_left_type = 'FREE'
            key.handle_right = key.co + step
            neighbor.handle_left = neighbor.co - step
    length = abs(neighbor.co.x - key.co.x) / 3 * out
    if after:
        key.handle_right_type = 'FREE'
        key.handle_right = (key.co.x + length, key.co.y + length * slope)
    else:
        key.handle_left_type = 'FREE'
        key.handle_left = (key.co.x + length, key.co.y + length * slope)


def _pin_inner(curve, places):
    """Automatic end handles change with the extrapolation, and aligned ones with
    the outer handle. Keep the inner ones where they were."""
    for after, place in zip((False, True), places):
        key = _ends(curve, after)[0]
        side = "handle_left" if after else "handle_right"
        if getattr(key, side + "_type") in {'AUTO', 'AUTO_CLAMPED', 'ALIGNED'}:
            setattr(key, side + "_type", 'FREE')
            setattr(key, side, place)


def read(curve):
    """(before, after) of a curve."""
    if len(curve.keyframe_points) < 2:
        return 'HOLD', 'HOLD'
    cycles = _cycles(curve)
    found = []
    for after in (False, True):
        mode = 'NONE'
        if cycles is not None and not cycles.mute:
            mode = cycles.mode_after if after else cycles.mode_before
        if mode != 'NONE':
            found.append(FROM_CYCLES[mode])
        elif curve.extrapolation != 'LINEAR':
            found.append('HOLD')
        else:
            key, _neighbor, _out = _ends(curve, after)
            if key.interpolation == 'LINEAR':
                found.append('CONTINUE')
            else:
                flat = key.interpolation == 'CONSTANT' or abs(_slope(key.co, _outer(key, after))) < 1e-9
                found.append('HOLD' if flat else 'CONTINUE')
    return tuple(found)


def write(curve, before, after):
    """Set both ends. Returns False when Continue has no speed to go on with."""
    modes = (before, after)
    slopes = [_end_slope(curve, side) for side in (False, True)]
    cycles = _cycles(curve)
    if any(mode in TO_CYCLES for mode in modes):
        if cycles is None:
            cycles = curve.modifiers.new('CYCLES')
        cycles.mute = False
        cycles.mode_before = TO_CYCLES.get(before, 'NONE')
        cycles.mode_after = TO_CYCLES.get(after, 'NONE')
    elif cycles is not None:
        curve.modifiers.remove(cycles)

    if 'CONTINUE' in modes:
        places = [curve.keyframe_points[0].handle_right.copy(), curve.keyframe_points[-1].handle_left.copy()]
        curve.extrapolation = 'LINEAR'
        _pin_inner(curve, places)
        for side, mode in enumerate(modes):
            if mode == 'CONTINUE':
                key = _ends(curve, bool(side))[0]
                if key.interpolation != 'LINEAR' or side:
                    _point_outer(curve, bool(side), slopes[side])
            elif mode == 'HOLD':
                _point_outer(curve, bool(side), 0.0)
    else:
        curve.extrapolation = 'CONSTANT'
    curve.update()
    return all(mode != 'CONTINUE' or abs(slope) > 1e-9 for mode, slope in zip(modes, slopes))


# ---------------------------------------------------------------------------
# Blender
# ---------------------------------------------------------------------------

def curves(context):
    """Selected curves with something to extend, or all in view."""
    visible = [c for c in (context.visible_fcurves or ()) if len(c.keyframe_points) > 1]
    return [c for c in visible if c.select] or visible


class GRAPH_OT_seiji_infinity_set(bpy.types.Operator):
    """What the curves do beyond their keys"""
    bl_idname = OP_SET
    bl_label = "Set Infinity"
    bl_options = {'REGISTER', 'UNDO'}

    side: EnumProperty(name="Side", items=SIDE_ITEMS, options={'SKIP_SAVE'})
    mode: EnumProperty(name="Behavior", items=MODE_ITEMS, options={'SKIP_SAVE'})

    @classmethod
    def description(cls, _context, properties):
        return next(m[2] for m in MODES if m[0] == properties.mode)

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'GRAPH_EDITOR'

    def execute(self, context):
        targets = [c for c in curves(context) if c.id_data.is_editable and not c.lock]
        if not targets:
            self.report({'WARNING'}, "No curve with two or more keys to change")
            return {'CANCELLED'}
        stopped = 0
        for curve in targets:
            before, after = read(curve)
            if self.side == 'BEFORE':
                before = self.mode
            else:
                after = self.mode
            stopped += not write(curve, before, after)
        for action in {c.id_data for c in targets}:
            action.update_tag()
        context.space_data.show_extrapolation = True
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                if area.type in {'GRAPH_EDITOR', 'VIEW_3D', 'DOPESHEET_EDITOR'}:
                    area.tag_redraw()
        if self.mode == 'CONTINUE' and stopped:
            which = "the curve is" if len(targets) == 1 else f"{stopped} of {len(targets)} curves are"
            self.report({'INFO'}, f"Nothing to continue: {which} flat at that end. Angle the end key's handle first")
        return {'FINISHED'}


class _SideMenu:
    bl_label = "Infinity"

    def draw(self, _context):
        for mode, label, _description, icon in MODES:
            op = self.layout.operator(OP_SET, text=label, icon=icon)
            op.side, op.mode = self.side, mode


class GRAPH_MT_seiji_infinity_before(_SideMenu, bpy.types.Menu):
    side = 'BEFORE'


class GRAPH_MT_seiji_infinity_after(_SideMenu, bpy.types.Menu):
    side = 'AFTER'


class GRAPH_PT_seiji_infinity(bpy.types.Panel):
    bl_label = "Infinity"
    bl_space_type = 'GRAPH_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Easing"
    bl_order = 10

    def draw(self, context):
        layout = self.layout
        targets = curves(context)
        if not targets:
            layout.label(text="No curves to extend", icon='INFO')
            return
        found = [read(curve) for curve in targets]
        col = layout.column(align=True)
        for index, (label, menu) in enumerate((("Before", "GRAPH_MT_seiji_infinity_before"),
                                               ("After", "GRAPH_MT_seiji_infinity_after"))):
            modes = {pair[index] for pair in found}
            row = col.split(factor=0.3, align=True)
            row.label(text=label)
            if len(modes) == 1:
                mode = modes.pop()
                row.menu(menu, text=LABELS[mode], icon=ICONS[mode])
            else:
                row.menu(menu, text="Mixed")
        chosen = any(curve.select for curve in targets)
        note = layout.column()
        note.active = False
        count = len(targets)
        note.label(text=f"{count} {'selected' if chosen else 'visible'} curve{'' if count == 1 else 's'}")


classes = (
    GRAPH_OT_seiji_infinity_set,
    GRAPH_MT_seiji_infinity_before,
    GRAPH_MT_seiji_infinity_after,
    GRAPH_PT_seiji_infinity,
)
_registered = []


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _registered.append(cls)


def unregister():
    for cls in reversed(_registered):
        bpy.utils.unregister_class(cls)
    _registered.clear()
