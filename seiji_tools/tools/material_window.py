# SPDX-License-Identifier: GPL-3.0-or-later
"""Material Window

Button at the top of the material's Surface panel: opens the nodes of the
material that is selected there in a Shader Editor window of its own, fitted to
the window. When that window is open already it is used again.

The window follows the active object and its selected material slot. For any
other material, for example in a pinned Properties editor, it is pinned to that
material.
"""

import bpy

from .. import common

OP_OPEN = "material.seiji_shader_window"
EDITOR = 'ShaderNodeTree'

_frame = common.frame_all(EDITOR, lambda: bpy.ops.node.view_all)
_state = {"class": False, "panels": []}


class MATERIAL_OT_seiji_shader_window(bpy.types.Operator):
    """Open the nodes of this material in a Shader Editor window"""
    bl_idname = OP_OPEN
    bl_label = "Open in Shader Editor"

    @classmethod
    def poll(cls, context):
        return getattr(context, "material", None) is not None

    def execute(self, context):
        material = context.material
        if material.node_tree is None:
            self.report({'WARNING'}, "This material has no nodes")
            return {'CANCELLED'}
        active = context.view_layer.objects.active
        window = common.find_window(context, EDITOR) or common.open_window(context, EDITOR)
        if window is None:
            self.report({'ERROR'}, "Could not open a window")
            return {'CANCELLED'}
        space = window.screen.areas[0].spaces.active
        space.shader_type = 'OBJECT'
        space.pin = False
        if active is None or active.active_material != material:
            space.pin = True
            space.node_tree = material.node_tree
        bpy.app.timers.register(_frame, first_interval=0.2)
        return {'FINISHED'}


def draw_button(self, _context):
    self.layout.operator(OP_OPEN, icon='NODE_MATERIAL')


def register():
    bpy.utils.register_class(MATERIAL_OT_seiji_shader_window)
    _state["class"] = True
    for name in ("CYCLES_MATERIAL_PT_surface", "EEVEE_MATERIAL_PT_surface"):
        panel = getattr(bpy.types, name, None)  # Cycles is an add-on and can be off
        if panel is not None:
            panel.prepend(draw_button)
            _state["panels"].append(panel)


def unregister():
    if bpy.app.timers.is_registered(_frame):
        bpy.app.timers.unregister(_frame)
    for panel in _state["panels"]:
        panel.remove(draw_button)
    _state["panels"].clear()
    if _state["class"]:
        bpy.utils.unregister_class(MATERIAL_OT_seiji_shader_window)
        _state["class"] = False
