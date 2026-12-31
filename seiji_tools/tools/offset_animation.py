# SPDX-License-Identifier: GPL-3.0-or-later
"""Offset Animation

Moves an animated object together with its whole animation, so the framing or
placement changes and the motion stays the same. Object Mode, any object with
location, rotation or scale keys.

  * Toggle in the 3D View header, after Proportional Editing. While it is on,
    every way of moving an object counts: G / R / S, gizmos, the sidebar, and
    navigating with Lock Camera to View
  * Shift+Alt+O: the same for one move. It is Blender's normal move from there
    (X / Y / Z, numbers, R to rotate, S to scale, Esc to cancel)

Location and Euler rotation get the same amount added to every key, scale is
multiplied, quaternions are turned around the object's own axes. Channels
without keys simply stay where they were moved to. No keys are added: Auto
Keying is off meanwhile and comes back afterwards.
"""

import blf
import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.props import BoolProperty
from bpy_extras import anim_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Quaternion

OP_ONCE = "object.seiji_offset_animation"
PROP = "seiji_offset_animation"

SHORTCUTS = (("Object Mode", OP_ONCE),)

_state = {
    "once": False,       # Shift+Alt+O is running
    "auto_key": None,    # Auto Keying before we turned it off
    "note": "",          # why something was left alone
    "classes": [], "handler": None, "header": None, "props": False,
}
_seen = {}      # object -> its channels when last looked at
_originals = {}  # curve -> keys and value before the current move, and what we wrote


def _on(context):
    return _state["once"] or getattr(context.window_manager, PROP, False)


# ---------------------------------------------------------------------------
# Reading objects and curves
# ---------------------------------------------------------------------------

def _rotation_path(ob):
    if ob.rotation_mode == 'QUATERNION':
        return "rotation_quaternion"
    return "rotation_axis_angle" if ob.rotation_mode == 'AXIS_ANGLE' else "rotation_euler"


def _channels(ob):
    rotation = _rotation_path(ob)
    return {"location": tuple(ob.location), rotation: tuple(getattr(ob, rotation)), "scale": tuple(ob.scale)}


def _close(a, b):
    return abs(a - b) <= 3e-6 * max(1.0, abs(a), abs(b))


def _same(a, b):
    return a.keys() == b.keys() and all(_close(x, y) for k in a for x, y in zip(a[k], b[k]))


def _curves(ob):
    """{(path, index): curve} of the object's own transform keys. Sets a note when they are out of reach."""
    data = ob.animation_data
    if data is None or data.action is None:
        return {}
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    paths = ("location", _rotation_path(ob), "scale")
    curves = {(c.data_path, c.array_index): c for c in (bag.fcurves if bag else ())
              if c.data_path in paths and not c.mute and len(c.keyframe_points)}
    if not curves:
        return {}
    if not data.action.is_editable:
        _state["note"] = f"{ob.name}: its animation is linked from another file"
        return {}
    if (data.use_nla and any(t.strips and not t.mute for t in data.nla_tracks)) or data.action_influence < 1.0:
        _state["note"] = f"{ob.name}: NLA strips are not supported"
        return {}
    driven = {(d.data_path, d.array_index) for d in data.drivers}
    return {key: curve for key, curve in curves.items() if key not in driven}


def _remember(context):
    """Take the objects as they are now for given."""
    _seen.clear()
    for ob in context.scene.objects:
        if ob.animation_data and ob.animation_data.action:
            _seen[ob.session_uid] = _channels(ob)


# ---------------------------------------------------------------------------
# Offsetting
# ---------------------------------------------------------------------------

FIELDS = ("co", "handle_left", "handle_right")


def _read(curve):
    points = curve.keyframe_points
    out = []
    for field in FIELDS:
        values = [0.0] * (len(points) * 2)
        points.foreach_get(field, values)
        out.append(values)
    return out


def _write(curve, keys):
    for field, values in zip(FIELDS, keys):
        curve.keyframe_points.foreach_set(field, values)
    curve.update()


def _original(ob, key, curve, frame):
    """Keys and value from before the move. Working from these, a cancelled move
    restores the keys exactly and nothing drifts while dragging."""
    uid = (ob.animation_data.action.session_uid, ob.animation_data.action_slot_handle, key)
    keys = _read(curve)
    known = _originals.get(uid)
    if known is None or known["written"] != keys or known["frame"] != frame:
        known = _originals[uid] = {"keys": keys, "value": curve.evaluate(frame), "frame": frame, "written": keys}
    return known


def _change(curve, known, convert):
    _write(curve, [[v if i % 2 == 0 else convert(v) for i, v in enumerate(values)] for values in known["keys"]])
    known["written"] = _read(curve)


def _offset_quaternion(ob, curves, frame):
    parts = [curves.get(("rotation_quaternion", i)) for i in range(4)]
    if None in parts:
        _state["note"] = f"{ob.name}: rotation needs keys on W, X, Y and Z"
        return False
    known = [_original(ob, ("rotation_quaternion", i), c, frame) for i, c in enumerate(parts)]
    times = [k["keys"][0][::2] for k in known]
    if any(t != times[0] for t in times):
        _state["note"] = f"{ob.name}: rotation keys are not on the same frames"
        return False
    old = Quaternion([k["value"] for k in known]).normalized()
    new = ob.rotation_quaternion.normalized()
    if old.dot(new) < 0.0:
        new.negate()
    turn = old.inverted() @ new
    # q @ turn is linear in q, so it can be applied to keys and handles alike.
    results = [[list(values) for values in k["keys"]] for k in known]
    for field in range(3):
        for i in range(1, len(known[0]["keys"][field]), 2):
            turned = Quaternion([k["keys"][field][i] for k in known]) @ turn
            for part in range(4):
                results[part][field][i] = turned[part]
    for curve, k, keys in zip(parts, known, results):
        _write(curve, keys)
        k["written"] = _read(curve)
    return True


def _offset(ob, frame):
    """Shift the keys so the animation passes through where the object is now."""
    curves = _curves(ob)
    changed = False
    turned = False
    for (path, index), curve in curves.items():
        value = getattr(ob, path)[index]
        if _close(curve.evaluate(frame), value):
            continue
        if path == "rotation_quaternion":
            turned = True
            continue
        known = _original(ob, (path, index), curve, frame)
        base = known["value"]
        if path == "scale" and abs(base) > 1e-6:
            factor = value / base
            _change(curve, known, lambda v: v * factor)
        else:
            amount = value - base
            _change(curve, known, lambda v: v + amount)
        changed = True
    if turned:
        changed |= _offset_quaternion(ob, curves, frame)
    if changed:
        ob.animation_data.action.update_tag()
    return changed


def _modal_operators(context):
    return [op for window in context.window_manager.windows for op in window.modal_operators]


@persistent
def _on_update(scene, depsgraph):
    context = bpy.context
    if not _on(context) or scene != context.scene or context.mode != 'OBJECT':
        return
    if scene.tool_settings.use_keyframe_insert_auto and not _state["once"]:
        # Turned on by hand: keys are wanted again.
        _state["auto_key"] = None
        setattr(context.window_manager, PROP, False)
        return
    moved = []
    for update in depsgraph.updates:
        ob = update.id.original
        if not isinstance(ob, bpy.types.Object) or not update.is_updated_transform:
            continue
        if ob.animation_data is None or ob.animation_data.action is None:
            continue
        now = _channels(ob)
        before = _seen.get(ob.session_uid)
        _seen[ob.session_uid] = now
        if before is not None and not _same(before, now):
            moved.append(ob)
    if not moved:
        return
    _state["note"] = ""
    frame = scene.frame_current_final
    changed = [_offset(ob, frame) for ob in moved]
    if any(changed):
        _redraw(context)
        if not _modal_operators(context):
            # The move was over before we saw it, and so is its undo step.
            viewed = {a.spaces.active.camera if a.spaces.active.use_local_camera else scene.camera
                      for w in context.window_manager.windows for a in w.screen.areas
                      if a.type == 'VIEW_3D' and a.spaces.active.lock_camera
                      and a.spaces.active.region_3d.view_perspective == 'CAMERA'}
            last = context.window_manager.operators[-1].name if context.window_manager.operators else ""
            name = last if last in STEP_NAMES[:-1] and not viewed.intersection(moved) else (
                "Zoom View" if viewed.intersection(moved) else "")
            bpy.app.timers.register(lambda: _add_to_step(name), first_interval=0.0)


@persistent
def _on_jump(_scene, _depsgraph=None):
    """Frame changes and undo: what the objects show now is no move."""
    context = bpy.context
    if _on(context):
        _originals.clear()
        _remember(context)


@persistent
def _on_load(_file):
    _state.update(once=False, auto_key=None, note="")
    _seen.clear()
    _originals.clear()
    if getattr(bpy.context.window_manager, PROP, False):
        setattr(bpy.context.window_manager, PROP, False)


# Auto Keying is a scene setting: save it as the user left it.

@persistent
def _on_save(_file):
    if _state["auto_key"]:
        bpy.context.scene.tool_settings.use_keyframe_insert_auto = True


@persistent
def _on_saved(_file):
    if _state["auto_key"]:
        bpy.context.scene.tool_settings.use_keyframe_insert_auto = False


def _redraw(context):
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type in {'VIEW_3D', 'GRAPH_EDITOR', 'DOPESHEET_EDITOR'}:
                area.tag_redraw()


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------

# A grouped operator replaces the undo step before it when that has the name of
# its group. This is how keys end up in the same step as the move.
STEP_NAMES = ("Move", "Rotate", "Resize", "Zoom View")


def _step_class(name):
    slug = name.lower().replace(" ", "_") or "own"
    return type(f"OBJECT_OT_seiji_offset_step_{slug}", (bpy.types.Operator,), {
        "bl_idname": f"object.seiji_offset_step_{slug}", "bl_label": name or "Offset Animation",
        "bl_options": {'UNDO_GROUPED', 'INTERNAL'} if name else {'UNDO', 'INTERNAL'},
        "bl_undo_group": name, "execute": lambda self, context: {'FINISHED'}})


STEPS = {name: _step_class(name) for name in (*STEP_NAMES, "")}


def _add_to_step(name):
    window = bpy.context.window_manager.windows[0]
    slug = STEPS[name].bl_idname.split(".")[1]
    with bpy.context.temp_override(window=window):
        getattr(bpy.ops.object, slug)('EXEC_DEFAULT', True)
    return None


# ---------------------------------------------------------------------------
# On and off
# ---------------------------------------------------------------------------

def _begin(context):
    settings = context.scene.tool_settings
    if _state["auto_key"] is None:
        _state["auto_key"] = settings.use_keyframe_insert_auto
    settings.use_keyframe_insert_auto = False
    _state["note"] = ""
    _originals.clear()
    _remember(context)


def _end(context):
    if _state["auto_key"]:
        context.scene.tool_settings.use_keyframe_insert_auto = True
    _state["auto_key"] = None
    _state["note"] = ""
    _originals.clear()
    _seen.clear()


def _toggled(self, context):
    if getattr(self, PROP):
        _begin(context)
    elif not _state["once"]:
        _end(context)
    _redraw(context)


class OBJECT_OT_seiji_offset_animation(bpy.types.Operator):
    """Move the selected objects together with their whole animation"""
    bl_idname = OP_ONCE
    bl_label = "Offset Animation"

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.area.type == 'VIEW_3D' and context.mode == 'OBJECT'
                and bool(context.selected_objects))

    def invoke(self, context, _event):
        if not getattr(context.window_manager, PROP):
            _state["once"] = True
            _begin(context)
            bpy.app.timers.register(_watch, first_interval=0.1)
        bpy.ops.transform.translate('INVOKE_DEFAULT')
        return {'FINISHED'}


def _watch():
    """Timer: end the single offset when its move is over."""
    context = bpy.context
    if not _state["once"]:
        return None
    if any(op.bl_idname.startswith("TRANSFORM_OT") for op in _modal_operators(context)):
        return 0.1
    _state["once"] = False
    if not getattr(context.window_manager, PROP):
        _end(context)
    _redraw(context)
    return None


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def _draw_label():
    context = bpy.context
    if not _on(context) or context.mode != 'OBJECT':
        return
    scale = context.preferences.system.ui_scale
    text = "Offset Animation" + (f"   {_state['note']}" if _state["note"] else "")
    blf.size(0, 12 * scale)
    width, _height = blf.dimensions(0, text)
    pad = 9 * scale
    x, y = (context.region.width - width) / 2, 40 * scale
    x0, x1, y0, y1 = x - pad, x + width + pad, y - 7 * scale, y + 15 * scale
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    batch = batch_for_shader(shader, 'TRI_STRIP', {"pos": ((x0, y0), (x1, y0), (x0, y1), (x1, y1))})
    gpu.state.blend_set('ALPHA')
    shader.uniform_float("color", (0.16, 0.33, 0.62, 0.92))
    batch.draw(shader)
    gpu.state.blend_set('NONE')
    blf.color(0, 1.0, 1.0, 1.0, 1.0)
    blf.position(0, x, y, 0)
    blf.draw(0, text)


def _draw_header(layout, context):
    if context.mode == 'OBJECT':
        layout.prop(context.window_manager, PROP, text="", icon='ANIM_DATA')


def _add_to_header():
    """Blender has no hook in the middle of the header, so wrap the part that draws
    pivot, snapping and proportional editing."""
    header = bpy.types.VIEW3D_HT_header
    original = header.draw_xform_template

    def draw_xform_template(layout, context):
        original(layout, context)
        if _state["header"] is not None:
            _draw_header(layout, context)

    _state["header"] = (original, draw_xform_template)
    header.draw_xform_template = staticmethod(draw_xform_template)


def _remove_from_header():
    if _state["header"] is None:
        return
    original, ours = _state["header"]
    _state["header"] = None  # draws nothing from here on, even if another add-on wrapped it again
    if bpy.types.VIEW3D_HT_header.draw_xform_template is ours:
        bpy.types.VIEW3D_HT_header.draw_xform_template = staticmethod(original)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

classes = (OBJECT_OT_seiji_offset_animation, *STEPS.values())
_keymaps = []


def _handlers():
    handlers = bpy.app.handlers
    return ((handlers.depsgraph_update_post, _on_update), (handlers.frame_change_post, _on_jump),
            (handlers.undo_post, _on_jump), (handlers.redo_post, _on_jump), (handlers.load_post, _on_load),
            (handlers.save_pre, _on_save), (handlers.save_post, _on_saved))


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)
    setattr(bpy.types.WindowManager, PROP, BoolProperty(
        name="Offset Animation", options={'SKIP_SAVE'}, update=_toggled,
        description="Moving an animated object shifts its whole animation. Auto Keying is off meanwhile"))
    _state["props"] = True
    for handlers, function in _handlers():
        handlers.append(function)
    if not bpy.app.background:
        _state["handler"] = bpy.types.SpaceView3D.draw_handler_add(_draw_label, (), 'WINDOW', 'POST_PIXEL')
        _add_to_header()
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Object Mode", space_type='EMPTY')
        _keymaps.append((km, km.keymap_items.new(OP_ONCE, 'O', 'PRESS', shift=True, alt=True)))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()
    _remove_from_header()
    if _state["handler"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_state["handler"], 'WINDOW')
        _state["handler"] = None
    if bpy.app.timers.is_registered(_watch):
        bpy.app.timers.unregister(_watch)
    for handlers, function in _handlers():
        if function in handlers:
            handlers.remove(function)
    if _state["auto_key"] is not None:
        _end(bpy.context)
    _state["once"] = False
    if _state["props"]:
        delattr(bpy.types.WindowManager, PROP)
        _state["props"] = False
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
