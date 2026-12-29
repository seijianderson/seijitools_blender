# SPDX-License-Identifier: GPL-3.0-or-later
"""Isolate Levels

Isolate the selected objects in the viewport, in nested levels.

  * Selection + shortcut      -> hide everything else (one level deeper)
  * No selection + shortcut   -> step back out one level
  * Optional: lights always stay visible, so the isolated set stays lit

Each object hidden by the tool is tagged with the level that hid it, so
stepping out only restores what that level hid. Anything you hid yourself
before isolating stays hidden.
"""

import bpy
from bpy.props import BoolProperty, IntProperty

from .. import common

TOOL = "isolate_levels"
OP_STEP = "view3d.isolate_levels_step"
OP_EXIT = "view3d.isolate_levels_exit_all"

PREFS = {
    "keep_lights": BoolProperty(
        name="Keep Lights Visible",
        description="Never hide light objects when isolating, so the isolated objects stay lit",
        default=True,
    ),
}

SHORTCUTS = (("3D View", OP_STEP), ("3D View", OP_EXIT))


# ---------------------------------------------------------------------------
# Core logic (takes scene / view layer explicitly so it does not depend on UI)
# ---------------------------------------------------------------------------

def objects_to_hide(view_layer, keep, keep_lights):
    """Visible objects that isolating `keep` would hide."""
    keep = set(keep)
    out = []
    for ob in view_layer.objects:
        if ob in keep:
            continue
        if keep_lights and ob.type == 'LIGHT':
            continue
        if not ob.visible_get(view_layer=view_layer):
            continue
        out.append(ob)
    return out


def isolate(scene, view_layer, to_hide):
    """Hide `to_hide` as a new isolation level. Returns the new depth."""
    level = scene.isolate_levels_depth + 1
    for ob in to_hide:
        ob.hide_set(True, view_layer=view_layer)
        ob.isolate_levels_tag = level
    scene.isolate_levels_depth = level
    return level


def step_out(scene, view_layer):
    """Restore what the current level hid. Returns the new depth."""
    level = scene.isolate_levels_depth
    if level <= 0:
        return 0
    for ob in scene.objects:
        if ob.isolate_levels_tag >= level:
            ob.isolate_levels_tag = 0
            try:
                ob.hide_set(False, view_layer=view_layer)
            except RuntimeError:
                pass  # object is not in this view layer any more
    scene.isolate_levels_depth = level - 1
    return level - 1


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class VIEW3D_OT_isolate_levels_step(bpy.types.Operator):
    """Isolate the selected objects. With nothing selected, step back out one level"""
    bl_idname = OP_STEP
    bl_label = "Isolate Selection / Step Out"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        view_layer = context.view_layer
        selected = list(context.selected_objects)

        if selected:
            keep_lights = common.tool_pref(context, TOOL, "keep_lights", True)
            to_hide = objects_to_hide(view_layer, selected, keep_lights)
            if to_hide:
                level = isolate(scene, view_layer, to_hide)
                self.report({'INFO'}, f"Isolated {len(selected)} object(s) - level {level}")
                return {'FINISHED'}
            # Everything visible is already selected: treat the key as a toggle.

        if scene.isolate_levels_depth > 0:
            level = step_out(scene, view_layer)
            self.report({'INFO'}, f"Isolation level {level}" if level else "Isolation off")
            return {'FINISHED'}

        self.report({'INFO'}, "Nothing to isolate")
        return {'CANCELLED'}


class VIEW3D_OT_isolate_levels_exit_all(bpy.types.Operator):
    """Leave every isolation level at once"""
    bl_idname = OP_EXIT
    bl_label = "Exit All Isolation Levels"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.scene.isolate_levels_depth > 0

    def execute(self, context):
        while context.scene.isolate_levels_depth > 0:
            step_out(context.scene, context.view_layer)
        self.report({'INFO'}, "Isolation off")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def draw_view_menu(self, context):
    layout = self.layout
    layout.separator()
    layout.operator(OP_STEP)
    layout.operator(OP_EXIT)
    prefs = common.get_prefs(context)
    if prefs is not None and hasattr(prefs, TOOL + "_keep_lights"):
        layout.prop(prefs, TOOL + "_keep_lights", text="Isolate: Keep Lights Visible")


def draw_header(self, context):
    depth = context.scene.isolate_levels_depth
    if depth > 0:
        row = self.layout.row(align=True)
        row.alert = True
        row.operator(OP_EXIT, text=f"Isolated: {depth}", icon='X')


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

classes = (
    VIEW3D_OT_isolate_levels_step,
    VIEW3D_OT_isolate_levels_exit_all,
)

_keymaps = []
_state = {"classes": [], "props": False, "ui": False}


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)

    bpy.types.Scene.isolate_levels_depth = IntProperty(
        name="Isolation Depth", default=0, min=0, options={'HIDDEN'})
    bpy.types.Object.isolate_levels_tag = IntProperty(
        name="Hidden By Isolation Level", default=0, min=0, options={'HIDDEN'})
    _state["props"] = True

    bpy.types.VIEW3D_MT_view.append(draw_view_menu)
    bpy.types.VIEW3D_HT_header.append(draw_header)
    _state["ui"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="3D View", space_type='VIEW_3D')
        kmi = km.keymap_items.new(OP_STEP, 'I', 'PRESS', shift=True)
        _keymaps.append((km, kmi))
        kmi = km.keymap_items.new(OP_EXIT, 'I', 'PRESS', shift=True, alt=True)
        _keymaps.append((km, kmi))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()

    if _state["ui"]:
        bpy.types.VIEW3D_HT_header.remove(draw_header)
        bpy.types.VIEW3D_MT_view.remove(draw_view_menu)
        _state["ui"] = False

    if _state["props"]:
        del bpy.types.Object.isolate_levels_tag
        del bpy.types.Scene.isolate_levels_depth
        _state["props"] = False

    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
