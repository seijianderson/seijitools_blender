# SPDX-License-Identifier: GPL-3.0-or-later
"""Camera List

Every camera in the scene in one short list, wherever it sits in the
Outliner: 3D View sidebar (N) > Cameras, or Shift+Alt+C to pop it up at the
mouse.

  * Star                  -> mark the camera as a shot; Queue Shots adds all
                             marked ones to the render queue
  * Click a name          -> select that camera
  * Double-click a name   -> rename it
  * View button           -> look through it in this viewport, without changing
                             which camera renders; again to leave
  * Render button         -> make it the camera that renders
  * Store Range           -> keep a frame range on the highlighted camera. The
                             timeline is set to it whenever that camera becomes
                             the render camera (camera_range.py)
  * Make Local            -> tie this viewport to the highlighted camera, whatever
                             the render camera is; again to follow the render
                             camera (Blender's own Local Camera setting)
  * Camera from View      -> new camera framed like this viewport, or a copy of
                             the camera you are looking through
  * Lock Camera to View   -> navigating this viewport moves the camera you are
                             looking through (Blender's own setting)
  * Limit Render to Frame -> Rendered view skips everything outside the camera
                             frame. Final renders are not affected
  * Lens Distortion       -> fold-out section with distortion settings for each
                             camera (camera_lens.py)
  * Composition           -> fold-out section with guides, crop frames and safe
                             areas over the camera frame (camera_guides.py)

Cameras are sorted by name. Hidden ones are listed too, greyed out.
"""

import re

import bpy
from bpy.props import IntProperty, StringProperty
from mathutils import Matrix, Vector

from .. import common
from . import camera_guides, camera_lens, camera_range, render_queue

OP_POPUP = "seiji.camera_list_popup"
OP_LOOK = "seiji.camera_look_through"
OP_RENDER_CAM = "seiji.camera_set_render"
OP_FROM_VIEW = "seiji.camera_from_view"
OP_LIMIT = "seiji.camera_limit_render"
OP_LOCAL = "seiji.camera_make_local"

SHORTCUTS = (("3D View", OP_POPUP),)

LIST_ROWS = 7  # cameras shown at once, the rest scrolls


def natural_key(name):
    """camera2 sorts before camera10."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.lower())
            for part in re.split(r"(\d+)", name) if part]


viewed_camera = common.viewed_camera


# The highlighted row is simply the active object, so it never goes stale.

def _index_get(_self):
    ob = bpy.context.view_layer.objects.active
    if ob is None or ob.type != 'CAMERA':
        return -1
    return bpy.context.scene.objects.find(ob.name)


def _index_set(_self, index):
    context = bpy.context
    objects = context.scene.objects
    if context.mode != 'OBJECT' or not 0 <= index < len(objects):
        return
    ob = objects[index]
    if ob.type != 'CAMERA' or context.view_layer.objects.get(ob.name) is None:
        return  # its collection is excluded from this view layer
    for other in context.selected_objects:
        other.select_set(False)
    ob.select_set(True)
    context.view_layer.objects.active = ob


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

def _get_camera(context, name):
    ob = context.scene.objects.get(name)
    return ob if ob is not None and ob.type == 'CAMERA' else None


class SEIJI_OT_camera_look_through(bpy.types.Operator):
    """Look through this camera here, without changing which camera renders. Click again to leave"""
    bl_idname = OP_LOOK
    bl_label = "Look Through Camera"
    bl_options = {'INTERNAL'}

    camera: StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == 'VIEW_3D'

    def execute(self, context):
        ob = _get_camera(context, self.camera)
        if ob is None:
            return {'CANCELLED'}
        space = context.space_data
        if viewed_camera(context) == ob:
            common.set_camera_view(context, False)
            if _made_local.get(space.as_pointer()) != ob.name:
                space.use_local_camera = False
            return {'FINISHED'}
        if ob == context.scene.camera and not is_local(space, ob):
            space.use_local_camera = False
        else:
            space.use_local_camera = True
            space.camera = ob
        common.set_camera_view(context, True)
        return {'FINISHED'}


_made_local = {}  # viewport -> camera set with Make Local, kept when leaving the camera


def is_local(space, ob):
    return space.use_local_camera and space.camera == ob


class SEIJI_OT_camera_make_local(bpy.types.Operator):
    """Tie this viewport to the highlighted camera, whichever camera renders. Click again to follow the render camera"""
    bl_idname = OP_LOCAL
    bl_label = "Make Local Camera"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        if context.space_data is None or context.space_data.type != 'VIEW_3D':
            return False
        active = context.view_layer.objects.active
        if active is None or active.type != 'CAMERA':
            cls.poll_message_set("Click a camera in the list first")
            return False
        return True

    def execute(self, context):
        space = context.space_data
        ob = context.view_layer.objects.active
        if is_local(space, ob):
            space.use_local_camera = False
            _made_local.pop(space.as_pointer(), None)
        else:
            space.use_local_camera = True
            space.camera = ob
            _made_local[space.as_pointer()] = ob.name
        context.area.tag_redraw()
        return {'FINISHED'}


class SEIJI_OT_camera_set_render(bpy.types.Operator):
    """Render with this camera"""
    bl_idname = OP_RENDER_CAM
    bl_label = "Set Render Camera"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    camera: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        ob = _get_camera(context, self.camera)
        if ob is None:
            return {'CANCELLED'}
        context.scene.camera = ob
        camera_range.apply_to(context.scene)  # here, so that undo takes back both
        for area in context.screen.areas:
            if area.type in {'VIEW_3D', 'OUTLINER', 'PROPERTIES', 'DOPESHEET_EDITOR', 'GRAPH_EDITOR'}:
                area.tag_redraw()
        return {'FINISHED'}


def _new_name():
    number = 1
    while f"cam_{number:02d}" in bpy.data.objects:
        number += 1
    return f"cam_{number:02d}"


def _frame_like_view(context, cam):
    """Give `cam` the largest frame that fits in the viewport. Returns its matrix."""
    space = context.space_data
    view = space.region_3d
    render = context.scene.render
    aspect = ((render.resolution_x * render.pixel_aspect_x)
              / (render.resolution_y * render.pixel_aspect_y))
    half_x, half_y = 1.0 / view.window_matrix[0][0], 1.0 / view.window_matrix[1][1]
    width = min(half_x, half_y * aspect)
    longest = width if aspect >= 1.0 else width / aspect  # what the lens refers to

    cam.clip_start, cam.clip_end = space.clip_start, space.clip_end
    matrix = view.view_matrix.inverted()
    if view.is_perspective:
        cam.lens = cam.sensor_width / 2 / longest
        return matrix

    # An orthographic view also shows what is behind its own position, so back
    # the camera away until everything is in front of it.
    cam.type = 'ORTHO'
    cam.ortho_scale = longest * 2
    back = matrix.col[2].xyz.normalized()
    depths = [(inst.matrix_world @ Vector(corner) - matrix.translation).dot(back)
              for inst in context.evaluated_depsgraph_get().object_instances
              if inst.object.type in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}
              for corner in inst.object.bound_box]
    if depths:
        offset = max(max(depths), 0.0) + 1.0
        matrix = Matrix.Translation(back * offset) @ matrix
        cam.clip_end = max(cam.clip_end, offset - min(depths) + 1.0)
    return matrix


class SEIJI_OT_camera_from_view(bpy.types.Operator):
    """Create a camera that matches this view and look through it. From inside a camera, copies that camera"""
    bl_idname = OP_FROM_VIEW
    bl_label = "Camera from View"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == 'VIEW_3D'

    def execute(self, context):
        scene = context.scene
        space = context.space_data
        name = _new_name()
        source = viewed_camera(context)
        if source is not None and source.type == 'CAMERA':
            cam = source.data.copy()
            cam.name = name
            matrix = source.matrix_world.normalized()
        else:
            cam = bpy.data.cameras.new(name)
            matrix = _frame_like_view(context, cam)
        if cam.animation_data:
            cam.animation_data_clear()

        ob = bpy.data.objects.new(name, cam)
        self._collection(context).objects.link(ob)
        ob.matrix_world = matrix
        if scene.camera is None:
            scene.camera = ob
        if context.mode == 'OBJECT':
            for other in context.selected_objects:
                other.select_set(False)
            ob.select_set(True)
            context.view_layer.objects.active = ob

        entering = space.region_3d.view_perspective != 'CAMERA'
        space.use_local_camera = ob != scene.camera
        if space.use_local_camera:
            space.camera = ob
        common.set_camera_view(context, True)
        if entering:
            region = next(r for r in context.area.regions if r.type == 'WINDOW')
            with context.temp_override(area=context.area, region=region):
                bpy.ops.view3d.view_center_camera()
        self.report({'INFO'}, f"Created {ob.name}")
        return {'FINISHED'}

    @staticmethod
    def _collection(context):
        """Beside the render camera, or else the active collection."""
        scene = context.scene
        local = [c for c in scene.collection.children_recursive if c.is_editable]
        if scene.camera is not None:
            for col in local:
                if scene.camera.name in col.objects and col.objects[scene.camera.name] == scene.camera:
                    return col
        active = context.collection
        return active if active in local else scene.collection


class SEIJI_OT_camera_limit_render(bpy.types.Operator):
    """In Rendered view, render only what is inside the camera frame. Replaces a render region you drew"""
    bl_idname = OP_LIMIT
    bl_label = "Limit Render to Frame"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    def execute(self, context):
        render = context.scene.render
        if render.use_border and common.region_is_full_frame(render):
            render.use_border = False
            return {'FINISHED'}
        render.border_min_x = render.border_min_y = 0.0
        render.border_max_x = render.border_max_y = 1.0
        render.use_border = True
        return {'FINISHED'}


class SEIJI_OT_camera_list_popup(bpy.types.Operator):
    """List every camera in the scene at the mouse"""
    bl_idname = OP_POPUP
    bl_label = "Camera List"

    def execute(self, context):
        return bpy.ops.wm.call_panel(name="VIEW3D_PT_seiji_cameras", keep_open=True)


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class VIEW3D_UL_seiji_cameras(bpy.types.UIList):
    def draw_item(self, context, layout, _data, ob, _icon, _active_data, _active_prop, _index):
        row = layout.row(align=True)
        star = row.row(align=True)
        star.enabled = ob.is_editable
        star.active = ob.seiji_shot
        star.prop(ob, "seiji_shot", text="", icon='SOLO_ON' if ob.seiji_shot else 'SOLO_OFF', emboss=False)
        name = row.row(align=True)
        name.active = ob.visible_get()
        name.prop(ob, "name", text="", emboss=False, icon='OUTLINER_OB_CAMERA')

        lens = row.row(align=True)
        lens.alignment = 'RIGHT'
        lens.active = False
        cam = ob.data
        frames = camera_range.stored(ob)
        size = f"{cam.lens:.0f} mm" if cam.type == 'PERSP' else cam.type.title()
        wide = context.region is not None and context.region.width > 330 * context.preferences.system.ui_scale
        if frames:
            size = f"{camera_range.text(frames)}   {size}" if wide else camera_range.text(frames)
        lens.label(text=size)

        row.operator(OP_LOOK, text="", icon='VIEW_CAMERA',
                     depress=viewed_camera(context) == ob).camera = ob.name
        row.operator(OP_RENDER_CAM, text="", icon='RESTRICT_RENDER_OFF',
                     depress=context.scene.camera == ob).camera = ob.name

    def draw_filter(self, _context, layout):
        layout.prop(self, "filter_name", text="", icon='VIEWZOOM')

    def filter_items(self, _context, data, prop):
        objects = getattr(data, prop)
        wanted = self.filter_name.lower()
        flags = []
        cameras = []
        others = []
        for i, ob in enumerate(objects):
            if ob.type == 'CAMERA':
                cameras.append((natural_key(ob.name), i))
                show = wanted in ob.name.lower()
            else:
                others.append(i)
                show = False
            flags.append(self.bitflag_filter_item if show else 0)
        cameras.sort()
        order = [0] * len(flags)
        for new, i in enumerate([i for _key, i in cameras] + others):
            order[i] = new
        return flags, order


class VIEW3D_PT_seiji_cameras(bpy.types.Panel):
    bl_label = "Cameras"
    bl_idname = "VIEW3D_PT_seiji_cameras"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Cameras"
    bl_ui_units_x = 15

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        count = sum(1 for ob in scene.objects if ob.type == 'CAMERA')
        if self.is_popover:
            layout.label(text=f"Cameras ({count})")
        if count:
            rows = min(max(count, 3), LIST_ROWS)
            layout.template_list(
                "VIEW3D_UL_seiji_cameras", "", scene, "objects",
                context.window_manager, "seiji_camera_index", rows=rows, maxrows=rows)
        else:
            layout.label(text="No cameras in this scene", icon='INFO')

        space = context.space_data
        active = context.view_layer.objects.active
        picked = active is not None and active.type == 'CAMERA'
        if picked:
            camera_range.draw(layout, context, active)
        if hasattr(bpy.types, "SEIJI_OT_queue_shots"):
            render_queue.draw_shots(layout, scene)
        if space is not None and space.type == 'VIEW_3D':
            col = layout.column(align=True)
            local = picked and is_local(space, active)
            text = (f"Local Camera: {active.name}" if local
                    else f"Make {active.name} Local" if picked else "Make Local Camera")
            col.operator(OP_LOCAL, text=text, icon='PINNED' if local else 'UNPINNED', depress=local)
            col.operator(OP_FROM_VIEW, icon='ADD')
            row = col.row(align=True)
            row.active = space.lock_camera or viewed_camera(context) is not None
            row.prop(space, "lock_camera", text="Lock Camera to View", toggle=True,
                     icon='LOCKED' if space.lock_camera else 'UNLOCKED')
            render = scene.render
            col.operator(OP_LIMIT, icon='FULLSCREEN_ENTER',
                         depress=render.use_border and common.region_is_full_frame(render))
        if count:
            camera_guides.draw(layout, context)
            camera_lens.draw(layout, context)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

classes = (
    SEIJI_OT_camera_look_through,
    SEIJI_OT_camera_make_local,
    SEIJI_OT_camera_set_render,
    SEIJI_OT_camera_from_view,
    SEIJI_OT_camera_limit_render,
    SEIJI_OT_camera_list_popup,
    VIEW3D_UL_seiji_cameras,
    VIEW3D_PT_seiji_cameras,
)

_keymaps = []
_state = {"classes": [], "props": False}


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)
    camera_range.register()
    camera_lens.register()
    camera_guides.register()  # after the lens, to be drawn over it

    bpy.types.WindowManager.seiji_camera_index = IntProperty(
        name="Camera", description="Click to select, double-click to rename",
        get=_index_get, set=_index_set, options={'HIDDEN', 'SKIP_SAVE'})
    _state["props"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="3D View", space_type='VIEW_3D')
        kmi = km.keymap_items.new(OP_POPUP, 'C', 'PRESS', shift=True, alt=True)
        _keymaps.append((km, kmi))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()

    if _state["props"]:
        del bpy.types.WindowManager.seiji_camera_index
        _state["props"] = False

    camera_guides.unregister()
    camera_lens.unregister()
    camera_range.unregister()
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
