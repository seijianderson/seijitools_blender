# SPDX-License-Identifier: GPL-3.0-or-later
"""Frame ranges and shot flags per camera, part of the Cameras panel (camera_list.py)

A camera can carry its own frame range. It is set on the timeline whenever that
camera becomes the render camera, by whatever means, so playback, renders and
the render queue use it.

The Render panel and the queue always take the range of the render camera, also
when the timeline has been changed since, unless Manual Range is on there.

A star in the list marks a camera as a shot, apart from cameras that were only
made to try something. Queue Shots (render_queue.py) queues the starred ones.

The timeline never writes back by itself: shortening it to look at one moment
does not touch the stored range. Scenes that cut between cameras with markers
are left alone.
"""

from contextlib import contextmanager

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, IntProperty, PointerProperty, StringProperty

OP_STORE = "seiji.camera_range_store"
OP_CLEAR = "seiji.camera_range_clear"
OP_APPLY = "seiji.camera_range_apply"
MANUAL = "seiji_render_manual"  # scene: render the timeline's range instead

_known = {}  # scene -> its camera when last looked at
_state = {"classes": [], "props": False, "hold": False}


def shots(scene):
    """Starred cameras, sorted by name."""
    from .camera_list import natural_key
    return sorted((ob for ob in scene.objects if ob.type == 'CAMERA' and ob.seiji_shot),
                  key=lambda ob: natural_key(ob.name))


@contextmanager
def borrowed_camera(scene, ob):
    """Make `ob` the only camera for a moment, for a snapshot. Markers cannot cut away from it."""
    camera = scene.camera
    cuts = [(marker, marker.camera) for marker in scene.timeline_markers if marker.camera]
    _state["hold"] = True
    try:
        for marker, _camera in cuts:
            marker.camera = None
        scene.camera = ob
        yield
    finally:
        scene.camera = camera
        for marker, cut in cuts:
            marker.camera = cut
        _state["hold"] = False


def stored(ob):
    """(start, end) of a camera with its own range, else None."""
    values = getattr(ob, "seiji_range", None) if ob is not None else None
    return (values.start, values.end) if values is not None and values.use else None


def text(frames):
    return f"{frames[0]}\N{EN DASH}{frames[1]}"


def timeline(scene):
    return scene.frame_start, scene.frame_end


def render_range(scene):
    """What the Render panel and the queue render: the render camera's own range,
    or the timeline's when it has none or Manual Range is on."""
    frames = None if getattr(scene, MANUAL, False) else stored(scene.camera)
    return frames or timeline(scene)


def set_timeline(scene, frames):
    # Blender keeps start and end in order by pushing the other one along.
    scene.frame_start = frames[0]
    scene.frame_end = frames[1]


def apply_to(scene):
    """The render camera changed: use its range, if it has one."""
    _known[scene.session_uid] = scene.camera.session_uid if scene.camera else None
    frames = stored(scene.camera)
    if frames and frames != timeline(scene) and not any(m.camera for m in scene.timeline_markers):
        set_timeline(scene, frames)


def _edited(side):
    def update(self, context):
        if self.start > self.end:  # the one not being edited gives way
            setattr(self, "end" if side == "start" else "start", getattr(self, side))
        scene = context.scene
        if self.use and scene is not None and scene.camera == self.id_data:
            set_timeline(scene, (self.start, self.end))
    return update


class SeijiCameraRange(bpy.types.PropertyGroup):
    use: BoolProperty(options={'HIDDEN'})
    start: IntProperty(name="Start", min=0, max=1048574, update=_edited("start"),
                       description="First frame of this camera's shot")
    end: IntProperty(name="End", min=0, max=1048574, default=250, update=_edited("end"),
                     description="Last frame of this camera's shot")


@persistent
def _on_update(scene, _depsgraph=None):
    if _state["hold"]:
        return
    camera = scene.camera.session_uid if scene.camera else None
    uid = scene.session_uid
    if uid not in _known:
        _known[uid] = camera
    elif _known[uid] != camera:
        if bpy.app.is_job_running('RENDER'):
            return
        apply_to(scene)


@persistent
def _on_jump(*_args):
    """Loading and undo bring their own ranges."""
    _known.clear()
    for scene in bpy.data.scenes:
        _known[scene.session_uid] = scene.camera.session_uid if scene.camera else None


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class _RangeOperator:
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    camera: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def find(self, context):
        ob = context.scene.objects.get(self.camera)
        return ob if ob is not None and ob.type == 'CAMERA' else None


class SEIJI_OT_camera_range_store(_RangeOperator, bpy.types.Operator):
    """Store the timeline's current frame range on this camera. It comes back whenever this is the render camera"""
    bl_idname = OP_STORE
    bl_label = "Store Frame Range"

    def execute(self, context):
        ob = self.find(context)
        if ob is None or not ob.is_editable:
            return {'CANCELLED'}
        start, end = timeline(context.scene)
        values = ob.seiji_range
        values.use = False  # no timeline changes while both ends are being set
        values.start, values.end = start, end
        values.start = start
        values.use = True
        return {'FINISHED'}


class SEIJI_OT_camera_range_clear(_RangeOperator, bpy.types.Operator):
    """Forget this camera's frame range. The timeline stays as it is"""
    bl_idname = OP_CLEAR
    bl_label = "Clear Frame Range"

    def execute(self, context):
        ob = self.find(context)
        if ob is None or not ob.is_editable:
            return {'CANCELLED'}
        ob.seiji_range.use = False
        return {'FINISHED'}


class SEIJI_OT_camera_range_apply(_RangeOperator, bpy.types.Operator):
    """Set the timeline to this camera's frame range"""
    bl_idname = OP_APPLY
    bl_label = "Use Camera's Frame Range"

    def execute(self, context):
        frames = stored(self.find(context))
        if frames is None:
            return {'CANCELLED'}
        set_timeline(context.scene, frames)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def draw(layout, context, ob):
    """Range of the camera highlighted in the list."""
    scene = context.scene
    frames = stored(ob)
    col = layout.column(align=True)
    if not ob.is_editable:
        if frames:
            col.operator(OP_APPLY, text=f"Use {text(frames)} in Timeline", icon='TIME').camera = ob.name
        return
    if frames is None:
        col.operator(OP_STORE, text=f"Store Range {text(timeline(scene))}", icon='PREVIEW_RANGE').camera = ob.name
        return
    row = col.row(align=True)
    row.prop(ob.seiji_range, "start")
    row.prop(ob.seiji_range, "end")
    row.operator(OP_CLEAR, text="", icon='X').camera = ob.name
    if frames != timeline(scene):
        row = col.row(align=True)
        row.operator(OP_APPLY, text="Use in Timeline", icon='TIME').camera = ob.name
        row.operator(OP_STORE, text=f"Store {text(timeline(scene))}").camera = ob.name


def draw_render_range(layout, scene):
    """Top of the Render panel, when the render camera has its own range."""
    frames = stored(scene.camera)
    if frames is None:
        return
    col = layout.column(align=True)
    row = col.row(align=True)
    row.prop(scene, MANUAL, text="Manual Range")
    sub = row.row(align=True)
    sub.alignment = 'RIGHT'
    sub.active = False
    sub.label(text=f"Renders {text(render_range(scene))}")
    if getattr(scene, MANUAL):
        row = col.row(align=True)
        row.prop(scene, "frame_start", text="Start")
        row.prop(scene, "frame_end", text="End")


def draw_range_fields(col, scene):
    """Start and end in the Animation Range section: of the camera, or else of the timeline."""
    camera = scene.camera
    if stored(camera) and not getattr(scene, MANUAL):
        sub = col.column(align=True)
        sub.enabled = camera.is_editable
        sub.prop(camera.seiji_range, "start", text=f"{camera.name} Start")
        sub.prop(camera.seiji_range, "end", text="End")
        return
    col.prop(scene, "frame_start", text="Start")
    col.prop(scene, "frame_end", text="End")
    if camera is not None and camera.is_editable and stored(camera) is None and hasattr(camera, "seiji_range"):
        col.operator(OP_STORE, text=f"Store on {camera.name}", icon='PREVIEW_RANGE').camera = camera.name


# ---------------------------------------------------------------------------
# Registration, called by camera_list
# ---------------------------------------------------------------------------

classes = (SeijiCameraRange, SEIJI_OT_camera_range_store, SEIJI_OT_camera_range_clear, SEIJI_OT_camera_range_apply)


def _handlers():
    handlers = bpy.app.handlers
    return ((handlers.depsgraph_update_post, _on_update), (handlers.undo_post, _on_jump),
            (handlers.redo_post, _on_jump), (handlers.load_post, _on_jump))


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)
    bpy.types.Object.seiji_range = PointerProperty(type=SeijiCameraRange)
    bpy.types.Object.seiji_shot = BoolProperty(
        name="Shot", description="Mark this camera as a shot. Queue Shots renders all marked cameras")
    setattr(bpy.types.Scene, MANUAL, BoolProperty(
        name="Manual Range", description="Render the timeline's start and end instead of the range stored on the camera"))
    _state["props"] = True
    for handlers, function in _handlers():
        handlers.append(function)


def unregister():
    for handlers, function in _handlers():
        if function in handlers:
            handlers.remove(function)
    _known.clear()
    if _state["props"]:
        del bpy.types.Object.seiji_range
        del bpy.types.Object.seiji_shot
        delattr(bpy.types.Scene, MANUAL)
        _state["props"] = False
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
