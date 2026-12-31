# SPDX-License-Identifier: GPL-3.0-or-later
"""Helpers shared by the tools."""

import bpy

ADDON = __package__  # the suite's add-on id, e.g. "bl_ext.user_default.seiji_tools"


def get_prefs(context=None):
    """The suite's preferences, or None while they are not available."""
    context = context or bpy.context
    try:
        return context.preferences.addons[ADDON].preferences
    except (KeyError, AttributeError):
        return None


def tool_pref(context, tool, name, default=None):
    """Value of a tool's PREFS entry."""
    prefs = get_prefs(context)
    if prefs is None:
        return default
    return getattr(prefs, f"{tool}_{name}", default)


def viewed_camera(context):
    """The camera this viewport is looking through, or None."""
    space = context.space_data
    if space is None or space.type != 'VIEW_3D' or space.region_3d is None:
        return None
    if space.region_3d.view_perspective != 'CAMERA':
        return None
    return space.camera if space.use_local_camera else context.scene.camera


def region_is_full_frame(render):
    """True when the render region covers the whole camera frame."""
    return (render.border_min_x <= 1e-4 and render.border_min_y <= 1e-4
            and render.border_max_x >= 1.0 - 1e-4 and render.border_max_y >= 1.0 - 1e-4)


def set_camera_view(context, enter):
    """Enter or leave camera view in the current viewport.

    Goes through Blender's own toggle, which remembers the view to return to.
    """
    if (context.space_data.region_3d.view_perspective == 'CAMERA') == enter:
        return
    region = next(r for r in context.area.regions if r.type == 'WINDOW')
    with context.temp_override(area=context.area, region=region):
        bpy.ops.view3d.view_camera()


def find_window(context, ui_type):
    """An extra window that holds nothing but this kind of editor, or None."""
    for window in context.window_manager.windows:
        areas = window.screen.areas
        if window.parent is not None and len(areas) == 1 and areas[0].ui_type == ui_type:
            return window
    return None


def open_window(context, ui_type):
    """Open such a window. Returns it, or None."""
    before = {w.as_pointer() for w in context.window_manager.windows}
    bpy.ops.wm.window_new()
    for window in context.window_manager.windows:
        if window.as_pointer() not in before:
            window.screen.areas[0].ui_type = ui_type
            return window
    return None


def frame_all(ui_type, operator):
    """Timer callback: fit the contents of that window. It has to be drawn once before."""
    def run():
        window = find_window(bpy.context, ui_type)
        if window is not None:
            area = window.screen.areas[0]
            region = next(r for r in area.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=window, area=area, region=region):
                if operator().poll():
                    operator()()
            area.tag_redraw()
        return None
    return run
