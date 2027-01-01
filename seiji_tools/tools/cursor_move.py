# SPDX-License-Identifier: GPL-3.0-or-later
"""Cursor Move

Shift+Alt+G moves the selection from the 3D cursor, in Object Mode and mesh
Edit Mode, whatever the pivot point and transform orientation are set to. It is
the normal Blender move from there on:

  * X / Y / Z            -> move along the cursor's own axis
                            (the same key again: global axis, then free)
  * Shift+X / Y / Z      -> move in the cursor's plane, without that axis
  * Snapping             -> the point under the cursor is what lands on the
                            target, so put the cursor on the spot to carry it by
  * Type a number        -> exact distance
  * Shift fine, Ctrl snap, click to confirm, Esc to cancel

In Object Mode this takes the key from Object > Collection > Remove Selected
from Active Collection, which stays in the menu.
"""

import bpy

OP_MOVE = "view3d.cursor_move"

SHORTCUTS = (("Object Mode", OP_MOVE), ("Mesh", OP_MOVE))


class VIEW3D_OT_cursor_move(bpy.types.Operator):
    """Move the selection from the 3D cursor. X, Y and Z use the cursor's own axes, and it snaps by the cursor"""
    bl_idname = OP_MOVE
    bl_label = "Move from 3D Cursor"

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.area.type == 'VIEW_3D'
                and context.mode in {'OBJECT', 'EDIT_MESH'})

    def invoke(self, context, _event):
        # The transform reads these once, when it starts, so the user's
        # settings can go back immediately.
        scene = context.scene
        ts = scene.tool_settings
        slots = scene.transform_orientation_slots
        used = [slots[0]] + ([slots[1]] if slots[1].use else [])  # 1: Move's own
        pivot, snap, before = ts.transform_pivot_point, ts.snap_target, [slot.type for slot in used]
        try:
            ts.transform_pivot_point = 'CURSOR'
            ts.snap_target = 'CENTER'  # of the transform: the cursor
            for slot in used:
                slot.type = 'CURSOR'
            bpy.ops.transform.translate('INVOKE_DEFAULT')
        finally:
            for slot, orientation in zip(used, before):
                slot.type = orientation
            ts.snap_target = snap
            ts.transform_pivot_point = pivot
        return {'FINISHED'}


def draw_menu(self, context):
    self.layout.operator(OP_MOVE)


_keymaps = []
_state = {"class": False, "ui": False}


def register():
    bpy.utils.register_class(VIEW3D_OT_cursor_move)
    _state["class"] = True

    bpy.types.VIEW3D_MT_transform_object.append(draw_menu)
    bpy.types.VIEW3D_MT_transform.append(draw_menu)
    _state["ui"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        for name in ("Object Mode", "Mesh"):
            km = kc.keymaps.new(name=name, space_type='EMPTY')
            kmi = km.keymap_items.new(OP_MOVE, 'G', 'PRESS', shift=True, alt=True)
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
        bpy.utils.unregister_class(VIEW3D_OT_cursor_move)
        _state["class"] = False
