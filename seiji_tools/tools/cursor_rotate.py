# SPDX-License-Identifier: GPL-3.0-or-later
"""Cursor Rotate

Shift+Alt+R rotates the selection around the 3D cursor, in Object Mode and
mesh Edit Mode, whatever the pivot point and transform orientation are set to.
It is the normal Blender rotate from there on:

  * Mouse                -> rotate around the view axis
  * X / Y / Z            -> rotate around the cursor's own axis
                            (the same key again: global axis, then free)
  * Type a number        -> exact angle
  * Shift fine, Ctrl snap, click to confirm, Esc to cancel
"""

import bpy

OP_ROTATE = "view3d.cursor_rotate"

SHORTCUTS = (("Object Mode", OP_ROTATE), ("Mesh", OP_ROTATE))


class VIEW3D_OT_cursor_rotate(bpy.types.Operator):
    """Rotate the selection around the 3D cursor. X, Y and Z use the cursor's own axes"""
    bl_idname = OP_ROTATE
    bl_label = "Rotate around 3D Cursor"

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.area.type == 'VIEW_3D'
                and context.mode in {'OBJECT', 'EDIT_MESH'})

    def invoke(self, context, event):
        # The transform reads the pivot and orientation once, when it starts,
        # so the user's settings can go back immediately.
        scene = context.scene
        ts = scene.tool_settings
        slots = scene.transform_orientation_slots
        used = [slots[0]] + ([slots[2]] if slots[2].use else [])  # 2: Rotate's own
        pivot, before = ts.transform_pivot_point, [slot.type for slot in used]
        try:
            ts.transform_pivot_point = 'CURSOR'
            for slot in used:
                slot.type = 'CURSOR'
            bpy.ops.transform.rotate(
                'INVOKE_DEFAULT', center_override=scene.cursor.location)
        finally:
            for slot, orientation in zip(used, before):
                slot.type = orientation
            ts.transform_pivot_point = pivot
        return {'FINISHED'}


def draw_menu(self, context):
    self.layout.operator(OP_ROTATE)


_keymaps = []
_state = {"class": False, "ui": False}


def register():
    bpy.utils.register_class(VIEW3D_OT_cursor_rotate)
    _state["class"] = True

    bpy.types.VIEW3D_MT_transform_object.append(draw_menu)
    bpy.types.VIEW3D_MT_transform.append(draw_menu)
    _state["ui"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        for name in ("Object Mode", "Mesh"):
            km = kc.keymaps.new(name=name, space_type='EMPTY')
            kmi = km.keymap_items.new(OP_ROTATE, 'R', 'PRESS', shift=True, alt=True)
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
        bpy.utils.unregister_class(VIEW3D_OT_cursor_rotate)
        _state["class"] = False
