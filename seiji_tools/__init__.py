# SPDX-License-Identifier: GPL-3.0-or-later
"""Seiji Tools: a suite of small workflow tools in one install.

Every tool is one module in tools/. To add a tool, drop its module in tools/
and add a line to TOOLS below.

A tool module provides:
    register() / unregister()   required
    PREFS = {name: bpy.props definition}
                                optional; shown on the suite preferences page
                                and stored as <tool id>_<name>
    draw_prefs(layout, prefs)   optional; draws PREFS in place of a plain list
    SHORTCUTS = ((keymap name, operator idname), ...)
                                optional; listed on the preferences page so
                                they can be rebound

Tools are started one by one. A tool that fails to load is skipped (the error
is shown on the preferences page) and the rest of the suite keeps working.
"""

import importlib
import traceback

import bpy
from bpy.props import BoolProperty

from . import common, updater

# (module name in tools/, label, description)
TOOLS = (
    ("universal_import", "Universal Import",
     "File > Import > All Supported Formats, with the format filter inside the file browser"),
    ("isolate_levels", "Isolate Levels",
     "Isolate the selected objects in the viewport, in nested levels"),
    ("outliner_focus", "Outliner Focus",
     "Outliner follows the active object, plus a Selected Only toggle in its header"),
    ("outliner_type_solo", "Outliner Type Solo",
     "Outliner header: click an icon to show just lights, empties or another kind of object"),
    ("cursor_scale", "Cursor Scale",
     "Shift+Alt+S scales the selection from the 3D cursor"),
    ("cursor_rotate", "Cursor Rotate",
     "Shift+Alt+R rotates the selection around the 3D cursor; X, Y and Z use the cursor's axes"),
    ("cursor_move", "Cursor Move",
     "Shift+Alt+G moves the selection from the 3D cursor; X, Y and Z use its axes, and it snaps by the cursor"),
    ("cursor_aim", "Cursor Aim",
     "Shift+Right Click puts the 3D cursor on the surface; drag to aim its Y axis"),
    ("slide_to_vertex", "Slide to Vertex",
     "Shift+Alt+V slides the last selected vertex straight toward the other selected one"),
    ("render_panel", "Render Panel",
     "Sidebar (N) > Render, or Ctrl+Shift+F12: every render setting in one panel, with auto-named saves and a render queue"),
    ("camera_list", "Camera List",
     "Shift+Alt+C, or sidebar (N) > Cameras: every camera in one list to select, look through or render, with frame ranges, composition guides and lens distortion"),
    ("material_window", "Material Window",
     "Button in the material's Surface panel: its nodes in a Shader Editor window"),
    ("offset_animation", "Offset Animation",
     "3D View header toggle, or Shift+Alt+O: move an object together with its whole animation"),
    ("graph_window", "Graph Window",
     "Outliner header button, or Shift+Alt+F: curves of the selected objects in a Graph Editor window"),
    ("graph_easing", "Graph Easing",
     "Graph Editor sidebar (N) > Easing, or Alt+E: easing strength of Bezier keyframes, per side"),
    ("graph_infinity", "Graph Infinity",
     "Graph Editor sidebar (N) > Easing: hold, continue or loop curves before and after their keys"),
    ("graph_track_select", "Graph Track Select",
     "Clicking a track in the Graph Editor's list also selects its keyframes"),
    ("review", "Review Markup",
     "Shift+Alt+M, or sidebar (N) > Review: draw feedback on the model or over the view, add notes, submit it as a round"),
    ("review_send", "Review Send",
     "Sidebar (N) > Review > Send to Claude: hand a submitted round straight to a Claude Code session kept per asset"),
)

_modules = {}    # tool id -> imported module
_active = set()  # tool ids currently registered
_errors = {}     # tool id -> one-line error
_prefs_cls = None


def _last_line(text):
    lines = text.strip().splitlines()
    return lines[-1] if lines else "unknown error"


def _start(tool_id):
    mod = _modules.get(tool_id)
    if mod is None or tool_id in _active:
        return
    try:
        mod.register()
    except Exception:
        _errors[tool_id] = _last_line(traceback.format_exc())
        traceback.print_exc()
        try:
            mod.unregister()  # roll back whatever did get registered
        except Exception:
            pass
        return
    _errors.pop(tool_id, None)
    _active.add(tool_id)


def _stop(tool_id):
    if tool_id not in _active:
        return
    try:
        _modules[tool_id].unregister()
    except Exception:
        traceback.print_exc()
    _active.discard(tool_id)


def _make_toggle(tool_id):
    def update(self, context):
        if getattr(self, "use_" + tool_id):
            _start(tool_id)
        else:
            _stop(tool_id)
    return update


def _draw_prefs(self, context):
    import rna_keymap_ui

    layout = self.layout
    updater.draw(layout)
    kc = context.window_manager.keyconfigs.user
    for tool_id, _label, desc in TOOLS:
        box = layout.box()
        box.prop(self, "use_" + tool_id)
        if tool_id in _errors:
            row = box.row()
            row.alert = True
            row.label(text="Could not load: " + _errors[tool_id], icon='ERROR')
            continue
        box.label(text=desc)
        if tool_id not in _active:
            continue
        mod = _modules[tool_id]
        col = box.column()
        if hasattr(mod, "draw_prefs"):
            mod.draw_prefs(col, self)
        else:
            for name in getattr(mod, "PREFS", {}):
                col.prop(self, f"{tool_id}_{name}")
        for km_name, idname in getattr(mod, "SHORTCUTS", ()):
            km = kc.keymaps.get(km_name)
            if km is None:
                continue
            for kmi in km.keymap_items:
                if kmi.idname == idname:
                    col.context_pointer_set("keymap", km)
                    rna_keymap_ui.draw_kmi([], kc, km, kmi, col, 0)


def _build_prefs():
    annotations = {}
    for tool_id, label, desc in TOOLS:
        annotations["use_" + tool_id] = BoolProperty(
            name=label, description=desc, default=True, update=_make_toggle(tool_id))
        for name, prop in getattr(_modules.get(tool_id), "PREFS", {}).items():
            annotations[f"{tool_id}_{name}"] = prop
    return type("SeijiToolsPreferences", (bpy.types.AddonPreferences,), {
        "bl_idname": __package__,
        "__annotations__": annotations,
        "draw": _draw_prefs,
    })


def register():
    global _prefs_cls
    updater.register()
    for tool_id, _label, _desc in TOOLS:
        try:
            _modules[tool_id] = importlib.import_module(f".tools.{tool_id}", __package__)
        except Exception:
            _errors[tool_id] = _last_line(traceback.format_exc())
            traceback.print_exc()

    _prefs_cls = _build_prefs()
    bpy.utils.register_class(_prefs_cls)

    prefs = common.get_prefs()
    for tool_id, _label, _desc in TOOLS:
        if prefs is None or getattr(prefs, "use_" + tool_id, True):
            _start(tool_id)


def unregister():
    global _prefs_cls
    for tool_id, _label, _desc in reversed(TOOLS):
        _stop(tool_id)
    if _prefs_cls is not None:
        bpy.utils.unregister_class(_prefs_cls)
        _prefs_cls = None
    _modules.clear()
    _errors.clear()
    updater.unregister()
