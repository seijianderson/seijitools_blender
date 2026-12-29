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


def set_camera_view(context, enter):
    """Enter or leave camera view in the current viewport.

    Goes through Blender's own toggle, which remembers the view to return to.
    """
    if (context.space_data.region_3d.view_perspective == 'CAMERA') == enter:
        return
    region = next(r for r in context.area.regions if r.type == 'WINDOW')
    with context.temp_override(area=context.area, region=region):
        bpy.ops.view3d.view_camera()
