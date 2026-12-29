# SPDX-License-Identifier: GPL-3.0-or-later
"""Camera List

Every camera in the scene in one short list, wherever it sits in the
Outliner: 3D View sidebar (N) > Cameras, or Shift+Alt+C to pop it up at the
mouse.

  * Click a name          -> select that camera
  * Double-click a name   -> rename it
  * View button           -> look through it in this viewport, without changing
                             which camera renders; again to leave
  * Render button         -> make it the camera that renders

Cameras are sorted by name. Hidden ones are listed too, greyed out.
"""

import re

import bpy
from bpy.props import IntProperty, StringProperty

from .. import common

OP_POPUP = "seiji.camera_list_popup"
OP_LOOK = "seiji.camera_look_through"
OP_RENDER_CAM = "seiji.camera_set_render"

SHORTCUTS = (("3D View", OP_POPUP),)


def natural_key(name):
    """camera2 sorts before camera10."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.lower())
            for part in re.split(r"(\d+)", name) if part]


def viewed_camera(context):
    """The camera this viewport is looking through, or None."""
    space = context.space_data
    if space is None or space.type != 'VIEW_3D' or space.region_3d is None:
        return None
    if space.region_3d.view_perspective != 'CAMERA':
        return None
    return space.camera if space.use_local_camera else context.scene.camera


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
            space.use_local_camera = False
            return {'FINISHED'}
        if ob == context.scene.camera:
            space.use_local_camera = False
        else:
            space.use_local_camera = True
            space.camera = ob
        common.set_camera_view(context, True)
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
        for area in context.screen.areas:
            if area.type in {'VIEW_3D', 'OUTLINER', 'PROPERTIES'}:
                area.tag_redraw()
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
        name = row.row(align=True)
        name.active = ob.visible_get()
        name.prop(ob, "name", text="", emboss=False, icon='OUTLINER_OB_CAMERA')

        lens = row.row(align=True)
        lens.alignment = 'RIGHT'
        lens.active = False
        cam = ob.data
        lens.label(text=f"{cam.lens:.0f} mm" if cam.type == 'PERSP' else cam.type.title())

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
        if not count:
            layout.label(text="No cameras in this scene", icon='INFO')
            return
        rows = min(max(count, 3), 14)
        layout.template_list(
            "VIEW3D_UL_seiji_cameras", "", scene, "objects",
            context.window_manager, "seiji_camera_index", rows=rows, maxrows=rows)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

classes = (
    SEIJI_OT_camera_look_through,
    SEIJI_OT_camera_set_render,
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

    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
