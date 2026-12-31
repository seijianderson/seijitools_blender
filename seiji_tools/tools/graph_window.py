# SPDX-License-Identifier: GPL-3.0-or-later
"""Graph Window

Shows the curves of what is selected in a Graph Editor of its own: a button in
the Outliner header, the Outliner's right-click menu, or Shift+Alt+F anywhere.

  * No such window yet -> opens one, with the Easing tab showing
  * Already open       -> frames it on the current selection. It follows the
                          selection by itself, this only brings the curves into
                          view

Any extra window that holds nothing but a Graph Editor is used, also one that
was opened by hand. Close it like any window.
"""

import bpy

from .. import common
from . import outliner_focus

OP_OPEN = "wm.seiji_graph_window"
EDITOR = 'FCURVES'

SHORTCUTS = (("Screen", OP_OPEN),)

_keymaps = []
_state = {"class": False, "ui": False}


def graph_window(context):
    return common.find_window(context, EDITOR)


def _is_animated(ob):
    blocks = [ob, ob.data]
    blocks.append(getattr(ob.data, "shape_keys", None))
    return any(block is not None and block.animation_data is not None and block.animation_data.action is not None
               for block in blocks)


_frame_curves = common.frame_all(EDITOR, lambda: bpy.ops.graph.view_all)


def _show_easing_tab():
    window = graph_window(bpy.context)
    if window is not None:
        for region in window.screen.areas[0].regions:
            if region.type == 'UI':
                try:
                    region.active_panel_category = "Easing"
                    region.tag_redraw()
                except (AttributeError, TypeError):
                    pass  # no such tab when Graph Easing is switched off
    return None


class WM_OT_seiji_graph_window(bpy.types.Operator):
    """Show the curves of the selected objects in a Graph Editor window. Opens it, or frames the open one"""
    bl_idname = OP_OPEN
    bl_label = "Curves in Graph Editor"

    def execute(self, context):
        window = graph_window(context)
        if window is None:
            window = common.open_window(context, EDITOR)
            if window is None:
                self.report({'ERROR'}, "Could not open a window")
                return {'CANCELLED'}
            window.screen.areas[0].spaces.active.show_region_ui = True
            bpy.app.timers.register(_show_easing_tab, first_interval=0.3)
        space = window.screen.areas[0].spaces.active
        space.dopesheet.show_only_selected = True
        bpy.app.timers.register(_frame_curves, first_interval=0.15)
        selected = context.view_layer.objects.selected
        if not selected:
            self.report({'INFO'}, "Select an animated object to see its curves")
        elif not any(_is_animated(ob) for ob in selected):
            self.report({'INFO'}, "Nothing selected is animated")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def _draw_button(self, context):
    self.layout.operator(OP_OPEN, text="", icon='GRAPH')


def draw_header(self, context):
    if context.space_data.display_mode == 'VIEW_LAYER' and not outliner_focus._is_narrow(context):
        _draw_button(self, context)


def draw_header_narrow(self, context):
    if context.space_data.display_mode == 'VIEW_LAYER' and outliner_focus._is_narrow(context):
        _draw_button(self, context)


def draw_menu(self, _context):
    self.layout.separator()
    self.layout.operator(OP_OPEN, icon='GRAPH')


def register():
    bpy.utils.register_class(WM_OT_seiji_graph_window)
    _state["class"] = True
    bpy.types.OUTLINER_HT_header.append(draw_header)
    bpy.types.OUTLINER_HT_header.prepend(draw_header_narrow)
    bpy.types.OUTLINER_MT_object.append(draw_menu)
    _state["ui"] = True
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Screen", space_type='EMPTY')
        _keymaps.append((km, km.keymap_items.new(OP_OPEN, 'F', 'PRESS', shift=True, alt=True)))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()
    for timer in (_frame_curves, _show_easing_tab):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    if _state["ui"]:
        bpy.types.OUTLINER_MT_object.remove(draw_menu)
        bpy.types.OUTLINER_HT_header.remove(draw_header_narrow)
        bpy.types.OUTLINER_HT_header.remove(draw_header)
        _state["ui"] = False
    if _state["class"]:
        bpy.utils.unregister_class(WM_OT_seiji_graph_window)
        _state["class"] = False
