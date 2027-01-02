# SPDX-License-Identifier: GPL-3.0-or-later
"""Outliner Type Solo

Shows only one kind of object in the Outliner. One button in the Outliner's
header opens the list of kinds. The button is filled in while any kind is
hidden:

  * Click        -> show only that kind (lights, empties, ...). Click it again
                    to get back what was shown before
  * Shift+Click  -> add that kind to what is shown, or take it out

It sets the same checkboxes as the popover's own Meshes, Armatures, Lights,
Empties, Cameras, Grease Pencil and Others, so both stay in step.
"""

import bpy
from bpy.props import EnumProperty

OP_SOLO = "outliner.seiji_type_solo"

KINDS = (
    ('mesh', "Meshes", 'OUTLINER_OB_MESH'),
    ('armature', "Armatures", 'OUTLINER_OB_ARMATURE'),
    ('light', "Lights", 'OUTLINER_OB_LIGHT'),
    ('empty', "Empties", 'OUTLINER_OB_EMPTY'),
    ('camera', "Cameras", 'OUTLINER_OB_CAMERA'),
    ('grease_pencil', "Grease Pencil", 'OUTLINER_OB_GREASEPENCIL'),
    ('others', "Others", 'OBJECT_DATAMODE'),
)
NAMES = {kind: name for kind, name, _icon in KINDS}

_before = {}  # Outliner -> what was shown before a kind was soloed


def _get(space):
    return {kind: getattr(space, "use_filter_object_" + kind) for kind, _name, _icon in KINDS}


def _set(space, shown):
    for kind, value in shown.items():
        setattr(space, "use_filter_object_" + kind, value)


def _solo(space):
    """The one kind that is shown, or "" when it is not exactly one."""
    on = [kind for kind, value in _get(space).items() if value]
    return on[0] if len(on) == 1 else ""


class OUTLINER_OT_seiji_type_solo(bpy.types.Operator):
    bl_idname = OP_SOLO
    bl_label = "Show Only This Kind"

    kind: EnumProperty(items=[(kind, name, "") for kind, name, _icon in KINDS])

    @classmethod
    def description(cls, context, properties):
        return ("Show only %s in the Outliner. Click again for what was shown before.\n"
                "Shift: add or take out %s" % (NAMES[properties.kind], NAMES[properties.kind]))

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == 'OUTLINER'

    def invoke(self, context, event):
        space = context.space_data
        key = space.as_pointer()
        shown = _get(space)
        if event.shift:
            shown[self.kind] = not shown[self.kind]
            if not any(shown.values()):
                shown[self.kind] = True  # never nothing at all
            _set(space, shown)
        elif _solo(space) == self.kind:
            _set(space, _before.pop(key, None) or dict.fromkeys(shown, True))
        else:
            if not _solo(space):
                _before[key] = shown
            _set(space, {kind: kind == self.kind for kind in shown})
        space.use_filter_object = True
        context.area.tag_redraw()
        return {'FINISHED'}

    def execute(self, context):
        return {'CANCELLED'}


ICONS = {kind: icon for kind, _name, icon in KINDS}


def _applies(space):
    return space.display_mode == 'VIEW_LAYER' and space.use_filter_object


class OUTLINER_PT_seiji_type_solo(bpy.types.Panel):
    bl_space_type = 'OUTLINER'
    bl_region_type = 'HEADER'
    bl_label = "Show Only"
    bl_ui_units_x = 7

    def draw(self, context):
        space = context.space_data
        solo = _solo(space)
        shown = _get(space)
        col = self.layout.column(align=True)
        col.label(text="Show Only")
        for kind, name, icon in KINDS:
            row = col.row(align=True)
            row.active = shown[kind]
            row.operator(OP_SOLO, text=name, icon=icon, depress=solo == kind).kind = kind


def draw_header(self, context):
    space = context.space_data
    if _applies(space):
        # An operator button, not a popover button: only that can be drawn filled in.
        filtering = not all(_get(space).values())
        props = self.layout.operator("wm.call_panel", text="", depress=filtering,
                                     icon='FILTER_FILLED' if filtering else 'FILTER')
        props.name = "OUTLINER_PT_seiji_type_solo"
        props.keep_open = True


_state = {"classes": [], "ui": False}


def register():
    for cls in (OUTLINER_OT_seiji_type_solo, OUTLINER_PT_seiji_type_solo):
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)
    bpy.types.OUTLINER_HT_header.append(draw_header)
    _state["ui"] = True


def unregister():
    _before.clear()
    if _state["ui"]:
        bpy.types.OUTLINER_HT_header.remove(draw_header)
        _state["ui"] = False
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
