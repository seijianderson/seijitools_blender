# SPDX-License-Identifier: GPL-3.0-or-later
"""Cursor Scale

Ctrl+Alt+S scales the selection from the 3D cursor, in Object Mode and mesh
Edit Mode, whatever the pivot point is set to. It is the normal Blender scale
from there on: X/Y/Z to constrain, type a number, Esc to cancel.

Over the 3D viewport this takes the key from File > Save Incremental, which
keeps it everywhere else.
"""

import bpy

OP_SCALE = "view3d.cursor_scale"

SHORTCUTS = (("Object Mode", OP_SCALE), ("Mesh", OP_SCALE))


class VIEW3D_OT_cursor_scale(bpy.types.Operator):
    """Scale the selection from the 3D cursor, without changing the pivot point setting"""
    bl_idname = OP_SCALE
    bl_label = "Scale from 3D Cursor"

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.area.type == 'VIEW_3D'
                and context.mode in {'OBJECT', 'EDIT_MESH'})

    def invoke(self, context, event):
        # The transform reads the pivot once, when it starts, so the user's
        # setting can go back immediately. center_override keeps the cursor as
        # the centre when the result is adjusted in the redo panel.
        ts = context.scene.tool_settings
        pivot = ts.transform_pivot_point
        try:
            ts.transform_pivot_point = 'CURSOR'
            bpy.ops.transform.resize(
                'INVOKE_DEFAULT', center_override=context.scene.cursor.location)
        finally:
            ts.transform_pivot_point = pivot
        return {'FINISHED'}


def draw_menu(self, context):
    self.layout.separator()
    self.layout.operator(OP_SCALE)


_keymaps = []
_state = {"class": False, "ui": False}


def register():
    bpy.utils.register_class(VIEW3D_OT_cursor_scale)
    _state["class"] = True

    bpy.types.VIEW3D_MT_transform_object.append(draw_menu)
    bpy.types.VIEW3D_MT_transform.append(draw_menu)
    _state["ui"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        for name in ("Object Mode", "Mesh"):
            km = kc.keymaps.new(name=name, space_type='EMPTY')
            kmi = km.keymap_items.new(OP_SCALE, 'S', 'PRESS', ctrl=True, alt=True)
            _keymaps.append((km, kmi))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()

    if _state["ui"]:
        bpy.types.VIEW3D_MT_transform.remove(draw_menu)
        bpy.types.VIEW3D_MT_transform_object.remove(draw_menu)
        _state["ui"] = False

    if _state["class"]:
        bpy.utils.unregister_class(VIEW3D_OT_cursor_scale)
        _state["class"] = False
