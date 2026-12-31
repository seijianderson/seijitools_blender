# SPDX-License-Identifier: GPL-3.0-or-later
"""Graph Track Select

In the Graph Editor, selecting tracks in the list on the left also selects
their keyframes, so numpad . frames them and any key tool works right away.

  * Click a track            -> its keys, and only those
  * Click a group header     -> the keys of every track in it
  * Shift / Ctrl click, box select, Ctrl+A / Alt+A in the list
                             -> the keys follow the selected tracks

Blender's own clicks are left alone: this runs right after them. Clicking an
object or action row, which holds no keys itself, changes nothing.
"""

import bpy

OP_FOLLOW = "graph.seiji_keys_follow_tracks"

BOX_SELECT = 'ANIM_OT_channels_select_box'


def keys_follow_tracks(curves):
    """Select the keys of the selected tracks. Returns True if anything changed."""
    chosen = [curve for curve in curves if curve.select]
    if not chosen:
        chosen = [curve for curve in curves if curve.group and curve.group.select]
        if not chosen:
            return False
    chosen = {curve.as_pointer() for curve in chosen}

    changed = False
    for curve in curves:
        keys = curve.keyframe_points
        want = [curve.as_pointer() in chosen] * len(keys)
        have = [False] * len(keys)
        for name in ("select_control_point", "select_left_handle", "select_right_handle"):
            keys.foreach_get(name, have)
            if have != want:
                keys.foreach_set(name, want)
                changed = True
    return changed


class GRAPH_OT_seiji_keys_follow_tracks(bpy.types.Operator):
    """Select the keyframes of the tracks selected in the list"""
    bl_idname = OP_FOLLOW
    bl_label = "Keys Follow Selected Tracks"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        area = context.area
        return (area is not None and area.type == 'GRAPH_EDITOR'
                and context.space_data.mode == 'FCURVES')

    def invoke(self, context, event):
        # Pass the event on and act once Blender has changed the track selection.
        window, area = context.window, context.area

        def follow():
            if window not in list(bpy.context.window_manager.windows):
                return None
            if any(op.bl_idname == BOX_SELECT for op in window.modal_operators):
                return 0.05
            if area not in list(window.screen.areas) or area.type != 'GRAPH_EDITOR':
                return None
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region is None:
                return None
            with bpy.context.temp_override(window=window, area=area, region=region):
                curves = list(bpy.context.visible_fcurves or [])
                if keys_follow_tracks(curves):
                    for other in window.screen.areas:
                        if other.type in {'GRAPH_EDITOR', 'DOPESHEET_EDITOR'}:
                            other.tag_redraw()
                    bpy.ops.ed.undo_push(message="Select Track Keys")
            return None

        bpy.app.timers.register(follow, first_interval=0.0)
        return {'PASS_THROUGH'}


_keymaps = []
_state = {"class": False}


def register():
    bpy.utils.register_class(GRAPH_OT_seiji_keys_follow_tracks)
    _state["class"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Animation Channels", space_type='EMPTY')
        for key, value in (('LEFTMOUSE', 'RELEASE'), ('LEFTMOUSE', 'CLICK_DRAG'),
                           ('B', 'PRESS'), ('A', 'RELEASE')):
            _keymaps.append((km, km.keymap_items.new(OP_FOLLOW, key, value, any=True)))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()

    if _state["class"]:
        bpy.utils.unregister_class(GRAPH_OT_seiji_keys_follow_tracks)
        _state["class"] = False
