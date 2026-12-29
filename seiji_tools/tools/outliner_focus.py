# SPDX-License-Identifier: GPL-3.0-or-later
"""Outliner Focus

Makes it easier to find what you have selected in a crowded Outliner.

  * Follow Active Object: when the active object changes, every Outliner
    opens the collections/parents around it and scrolls to it. If its row is
    already on screen the Outliner is left where it is, so clicking rows in
    the Outliner itself does not make the list jump.
  * Selected Only: a header button (and shortcut) that flips the Outliner's
    "Selected" object filter on and off, remembering the filter it replaced.

Both live in the Outliner header: to the right of the filter button, or at
the far left when the Outliner is too narrow for them to fit on the right.
"""

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty

from .. import common

TOOL = "outliner_focus"
OP_SELECTED = "outliner.focus_selected_only"
OP_REVEAL = "outliner.focus_reveal_active"

PREFS = {
    "auto_follow": BoolProperty(
        name="Follow Active Object",
        description="When the active object changes, expand and scroll every Outliner to it",
        default=True,
    ),
}

SHORTCUTS = (("Outliner", OP_SELECTED),)

# Display modes whose tree lists the scene's objects.
_OBJECT_MODES = {'VIEW_LAYER'}

# A row counts as "already on screen" if it is at least this far (px) inside
# the top/bottom edge of the Outliner.
_EDGE_MARGIN = 30

# Seconds between expanding the tree and centring on the row. Row positions
# are only refreshed when the Outliner redraws, so centring has to wait for it.
_SETTLE = 0.05


# ---------------------------------------------------------------------------
# Reveal the active object
# ---------------------------------------------------------------------------

def _outliners():
    """(window, area, region) of every Outliner that lists objects."""
    wm = bpy.context.window_manager
    if wm is None:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type != 'OUTLINER':
                continue
            space = area.spaces.active
            if space is None or space.display_mode not in _OBJECT_MODES:
                continue
            for region in area.regions:
                if region.type == 'WINDOW':
                    yield win, area, region
                    break


def _view_top(region):
    return region.view2d.region_to_view(0, region.height)[1]


def _scroll_by(delta):
    """Move the Outliner view by `delta` view units (context must be an Outliner)."""
    delta = int(round(delta))
    if delta > 0:
        bpy.ops.view2d.scroll_up(deltay=delta)
    elif delta < 0:
        bpy.ops.view2d.scroll_down(deltay=-delta)


def _show_active(win, area, region):
    """Run Blender's Show Active in one Outliner. Returns False if it could not run."""
    try:
        with bpy.context.temp_override(window=win, area=area, region=region):
            if not bpy.ops.outliner.show_active.poll():
                return False
            bpy.ops.outliner.show_active()
    except RuntimeError:
        return False
    return True


_origin = {}  # area pointer -> view top before the reveal started


def _expand_pass(force):
    """Open everything around the active object, without moving the view yet."""
    _origin.clear()
    for win, area, region in _outliners():
        top = _view_top(region)
        if not _show_active(win, area, region):
            continue
        try:
            with bpy.context.temp_override(window=win, area=area, region=region):
                _scroll_by(top - _view_top(region))
        except RuntimeError:
            pass
        _origin[area.as_pointer()] = None if force else top
        area.tag_redraw()


def _centre_pass():
    """Centre on the active object, unless its row was already on screen."""
    for win, area, region in _outliners():
        key = area.as_pointer()
        if key not in _origin:
            continue
        origin = _origin[key]
        if not _show_active(win, area, region):
            continue
        if origin is not None:
            moved = _view_top(region) - origin
            if abs(moved) < region.height / 2 - _EDGE_MARGIN:
                # The row was already visible: put the view back.
                try:
                    with bpy.context.temp_override(window=win, area=area, region=region):
                        _scroll_by(-moved)
                except RuntimeError:
                    pass
        area.tag_redraw()
    _origin.clear()


def _timer_expand():
    _expand_pass(force=False)
    if not bpy.app.timers.is_registered(_timer_centre):
        bpy.app.timers.register(_timer_centre, first_interval=_SETTLE)
    return None


def _timer_expand_forced():
    _expand_pass(force=True)
    if not bpy.app.timers.is_registered(_timer_centre):
        bpy.app.timers.register(_timer_centre, first_interval=_SETTLE)
    return None


def _timer_centre():
    _centre_pass()
    return None


def reveal_active(force=False):
    """Expand and scroll every Outliner to the active object.

    With force=False the view is left alone when the row is already visible.
    Runs from a timer, so it is safe to call from handlers.
    """
    fn = _timer_expand_forced if force else _timer_expand
    if not bpy.app.timers.is_registered(fn):
        bpy.app.timers.register(fn, first_interval=0.0)


# ---------------------------------------------------------------------------
# Follow the active object
# ---------------------------------------------------------------------------

_owner = object()


def _on_active_changed():
    if common.tool_pref(bpy.context, TOOL, "auto_follow", True):
        reveal_active()


def _subscribe():
    bpy.msgbus.clear_by_owner(_owner)
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.LayerObjects, "active"),
        owner=_owner,
        args=(),
        notify=_on_active_changed,
        options={'PERSISTENT'},
    )


@persistent
def _on_load_post(_dummy):
    # Loading a file drops every message bus subscription.
    _subscribe()


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

_previous_filter = {}  # space pointer -> filter_state before Selected Only


class OUTLINER_OT_focus_selected_only(bpy.types.Operator):
    """Show only the selected objects in this Outliner. Run again to go back"""
    bl_idname = OP_SELECTED
    bl_label = "Selected Only"

    @classmethod
    def poll(cls, context):
        space = context.space_data
        return (space is not None and space.type == 'OUTLINER'
                and space.display_mode in _OBJECT_MODES)

    def execute(self, context):
        space = context.space_data
        key = space.as_pointer()
        if space.filter_state == 'SELECTED':
            space.filter_state = _previous_filter.pop(key, 'ALL')
            # Back in the full list: land on the active object.
            reveal_active(force=True)
        else:
            _previous_filter[key] = space.filter_state
            space.filter_state = 'SELECTED'
        context.area.tag_redraw()
        return {'FINISHED'}


class OUTLINER_OT_focus_reveal_active(bpy.types.Operator):
    """Expand and scroll every Outliner to the active object"""
    bl_idname = OP_REVEAL
    bl_label = "Reveal Active in Outliner"

    @classmethod
    def poll(cls, context):
        return context.view_layer is not None and context.view_layer.objects.active is not None

    def execute(self, context):
        reveal_active(force=True)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

# Below this header width (px at UI scale 1) buttons added on the right would
# be cut off, so they are drawn at the left end instead.
_NARROW_HEADER = 420


def _is_narrow(context):
    return context.region.width < _NARROW_HEADER * context.preferences.system.ui_scale


def _draw_buttons(layout, context):
    space = context.space_data
    row = layout.row(align=True)
    row.operator(OP_SELECTED, text="", icon='RESTRICT_SELECT_OFF',
                 depress=space.filter_state == 'SELECTED')
    prefs = common.get_prefs(context)
    if prefs is not None and hasattr(prefs, TOOL + "_auto_follow"):
        row.prop(prefs, TOOL + "_auto_follow", text="", icon='TRACKER')


def draw_header(self, context):
    if context.space_data.display_mode in _OBJECT_MODES and not _is_narrow(context):
        _draw_buttons(self.layout, context)


def draw_header_narrow(self, context):
    if context.space_data.display_mode in _OBJECT_MODES and _is_narrow(context):
        _draw_buttons(self.layout, context)


def draw_object_menu(self, context):
    self.layout.separator()
    self.layout.operator(OP_REVEAL, icon='OUTLINER')


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

classes = (
    OUTLINER_OT_focus_selected_only,
    OUTLINER_OT_focus_reveal_active,
)

_keymaps = []
_state = {"classes": [], "ui": False, "handler": False}


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)

    bpy.types.OUTLINER_HT_header.append(draw_header)
    bpy.types.OUTLINER_HT_header.prepend(draw_header_narrow)
    bpy.types.VIEW3D_MT_object_context_menu.append(draw_object_menu)
    _state["ui"] = True

    _subscribe()
    bpy.app.handlers.load_post.append(_on_load_post)
    _state["handler"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Outliner", space_type='OUTLINER')
        kmi = km.keymap_items.new(OP_SELECTED, 'F', 'PRESS', shift=True)
        _keymaps.append((km, kmi))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()

    for fn in (_timer_expand, _timer_expand_forced, _timer_centre):
        if bpy.app.timers.is_registered(fn):
            bpy.app.timers.unregister(fn)
    bpy.msgbus.clear_by_owner(_owner)
    if _state["handler"]:
        if _on_load_post in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.remove(_on_load_post)
        _state["handler"] = False

    if _state["ui"]:
        bpy.types.VIEW3D_MT_object_context_menu.remove(draw_object_menu)
        bpy.types.OUTLINER_HT_header.remove(draw_header_narrow)
        bpy.types.OUTLINER_HT_header.remove(draw_header)
        _state["ui"] = False

    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
    _previous_filter.clear()
    _origin.clear()
