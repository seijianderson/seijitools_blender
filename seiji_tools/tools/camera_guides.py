# SPDX-License-Identifier: GPL-3.0-or-later
"""Composition, a fold-out section of the Cameras panel (camera_list.py)

Guides, crop frames and safe areas over the camera frame of the viewport. They
are drawn here instead of with the camera's own guides so that they

  * work with every camera, also ones linked from another file
  * stay straight when Lens Distortion shows in Solid view
  * can follow a crop frame

The setup belongs to the scene. Each viewport can hide it. Turning overlays off
hides it too, and it never appears in renders.
"""

import math

import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty,
                       PointerProperty)
from gpu_extras.batch import batch_for_shader

from .. import common
from .camera_lens import camera_frame

OP_FLIP = "seiji.camera_guides_flip"
OP_SHOW = "seiji.camera_guides_show"

PHI = (1 + math.sqrt(5)) / 2

CROPS = (
    ('NONE', "Full Frame", "No crop frame", 0.0),
    ('2.39', "2.39 Scope", "Widescreen cinema", 2.39),
    ('1.85', "1.85 Flat", "Standard cinema", 1.85),
    ('16:9', "16:9", "Television and web video", 16 / 9),
    ('1:1', "1:1 Square", "Square post", 1.0),
    ('4:5', "4:5 Portrait", "Portrait post", 4 / 5),
    ('9:16', "9:16 Vertical", "Phone video", 9 / 16),
    ('CUSTOM', "Custom Ratio", "Your own width to height ratio", None),
)
RATIOS = {item[0]: item[3] for item in CROPS}
GUIDES = ("thirds", "golden", "center", "diagonals", "spiral", "grid", "safe")

_hidden = set()  # viewports that do not show the guides
_state = {"handler": None, "classes": [], "props": False}


def _redraw(_self=None, _context=None):
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


class SeijiGuides(bpy.types.PropertyGroup):
    thirds: BoolProperty(name="Thirds", description="Rule of thirds", update=_redraw)
    golden: BoolProperty(name="Golden Ratio", description="Lines at the golden ratio", update=_redraw)
    center: BoolProperty(name="Center", description="Horizontal and vertical center lines", update=_redraw)
    diagonals: BoolProperty(name="Diagonals", description="Corner to corner", update=_redraw)
    spiral: BoolProperty(name="Spiral", description="Golden spiral, stretched to the frame", update=_redraw)
    flip: IntProperty(min=0, max=3, options={'HIDDEN'}, update=_redraw)
    grid: BoolProperty(name="Grid", description="Even grid", update=_redraw)
    columns: IntProperty(name="Columns", default=4, min=1, max=64, update=_redraw)
    rows: IntProperty(name="Rows", default=4, min=1, max=64, update=_redraw)
    safe: BoolProperty(name="Safe Areas", update=_redraw,
                       description="Action and title safe areas, with the margins set in Blender's Safe Areas")
    crop: EnumProperty(name="Crop", items=[item[:3] for item in CROPS], default='NONE', update=_redraw,
                       description="Show how another format would crop the frame. Guides follow it")
    ratio: FloatProperty(name="Ratio", default=2.0, min=0.1, max=10.0, precision=3, step=1, update=_redraw,
                         description="Width divided by height")
    darken: FloatProperty(name="Darken Outside", default=0.7, min=0.0, max=1.0, subtype='FACTOR', update=_redraw)
    color: FloatVectorProperty(name="Color", default=(1.0, 1.0, 1.0, 0.5), size=4, min=0.0, max=1.0,
                               subtype='COLOR_GAMMA', update=_redraw, description="Color and opacity of the lines")
    width: FloatProperty(name="Line Width", default=1.0, min=0.5, max=8.0, step=25, precision=1, update=_redraw)


# ---------------------------------------------------------------------------
# Shapes, in a frame from 0 to 1. Lists of point pairs.
# ---------------------------------------------------------------------------

def _cuts(columns, rows):
    """Full-length lines at the given places across and up."""
    return ([p for x in columns for p in ((x, 0.0), (x, 1.0))]
            + [p for y in rows for p in ((0.0, y), (1.0, y))])


def _box(margin_x, margin_y):
    x0, x1, y0, y1 = margin_x, 1.0 - margin_x, margin_y, 1.0 - margin_y
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    return [p for i in range(4) for p in (corners[i], corners[(i + 1) % 4])]


def spiral(flip=0, turns=10, steps=24):
    """Quarter circles in the squares of a golden rectangle."""
    x, y, width, height = 0.0, 0.0, PHI, 1.0
    points = []
    for turn in range(turns):
        side = turn % 4
        if side == 0:    # square cut off on the left
            size, center, start = height, (x + height, y), 180
        elif side == 1:  # top
            size, center, start = width, (x, y + height - width), 90
        elif side == 2:  # right
            size, center, start = height, (x + width - height, y + height), 0
        else:            # bottom
            size, center, start = width, (x + width, y + width), -90
        for step in range(steps + 1):
            angle = math.radians(start - 90 * step / steps)
            points.append((center[0] + size * math.cos(angle), center[1] + size * math.sin(angle)))
        if side == 0:
            x, width = x + size, width - size
        elif side == 1:
            height -= size
        elif side == 2:
            width -= size
        else:
            y, height = y + size, height - size
    points = [(px / PHI, py) for px, py in points]
    points = [(1 - px if flip & 1 else px, 1 - py if flip & 2 else py) for px, py in points]
    return [p for pair in zip(points, points[1:]) for p in pair]


def lines(guides, safe_areas):
    out = []
    if guides.thirds:
        out += _cuts((1 / 3, 2 / 3), (1 / 3, 2 / 3))
    if guides.golden:
        out += _cuts((1 - 1 / PHI, 1 / PHI), (1 - 1 / PHI, 1 / PHI))
    if guides.center:
        out += _cuts((0.5,), (0.5,))
    if guides.diagonals:
        out += [(0.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1.0, 0.0)]
    if guides.grid:
        out += _cuts([i / guides.columns for i in range(1, guides.columns)],
                     [i / guides.rows for i in range(1, guides.rows)])
    if guides.spiral:
        out += spiral(guides.flip)
    if guides.safe:
        for margins in (safe_areas.action, safe_areas.title):
            out += _box(margins[0] / 2, margins[1] / 2)
    return out


def crop_box(frame, ratio):
    """The crop inside a frame given as left, bottom, right, top."""
    x0, y0, x1, y1 = frame
    width, height = x1 - x0, y1 - y0
    if not ratio:
        return frame
    if width / height > ratio:
        half, middle = height * ratio / 2, (x0 + x1) / 2
        return middle - half, y0, middle + half, y1
    half, middle = width / ratio / 2, (y0 + y1) / 2
    return x0, middle - half, x1, middle + half


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _active(guides):
    return guides.crop != 'NONE' or any(getattr(guides, name) for name in GUIDES)


def _draw_viewport():
    context = bpy.context
    space = context.space_data
    guides = context.scene.seiji_guides
    if not _active(guides) or space.as_pointer() in _hidden or not space.overlay.show_overlays:
        return
    ob = common.viewed_camera(context)
    if ob is None or ob.type != 'CAMERA':
        return
    frame = camera_frame(context, ob)
    if frame is None:
        return
    x, y, half_x, half_y = frame
    x0, y0, x1, y1 = full = x - half_x, y - half_y, x + half_x, y + half_y
    cropped = guides.crop != 'NONE'
    left, bottom, right, top = crop_box(full, guides.ratio if guides.crop == 'CUSTOM' else RATIOS[guides.crop])

    gpu.state.blend_set('ALPHA')
    if cropped and guides.darken > 0.0:
        corners = []
        for a, b, c, d in ((x0, y0, left, y1), (right, y0, x1, y1), (left, y0, right, bottom), (left, top, right, y1)):
            if c - a > 0.01 and d - b > 0.01:
                corners += [(a, b), (c, b), (c, d), (a, b), (c, d), (a, d)]
        if corners:
            shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            shader.uniform_float("color", (0.0, 0.0, 0.0, guides.darken))
            batch_for_shader(shader, 'TRIS', {"pos": corners}).draw(shader)

    shape = lines(guides, context.scene.safe_areas)
    if cropped:
        shape = shape + _box(0.0, 0.0)
    if shape:
        width, height = right - left, top - bottom
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        shader.uniform_float("viewportSize", (context.region.width, context.region.height))
        shader.uniform_float("lineWidth", guides.width * context.preferences.system.ui_scale)
        shader.uniform_float("color", guides.color)
        points = [[left + px * width, bottom + py * height, 0.0] for px, py in shape]
        for start, end in zip(points[::2], points[1::2]):  # straight lines on whole pixels, to stay crisp
            for axis in (0, 1):
                if abs(start[axis] - end[axis]) < 0.01:
                    start[axis] = end[axis] = math.floor(start[axis]) + 0.5
        batch_for_shader(shader, 'LINES', {"pos": points}).draw(shader)
    gpu.state.blend_set('NONE')


@persistent
def _on_load(_file):
    _hidden.clear()


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class SEIJI_OT_camera_guides_flip(bpy.types.Operator):
    """Move the end of the spiral to the next corner"""
    bl_idname = OP_FLIP
    bl_label = "Flip Spiral"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    def execute(self, context):
        guides = context.scene.seiji_guides
        order = (0, 1, 3, 2)  # around the frame
        guides.flip = order[(order.index(guides.flip) + 1) % 4]
        return {'FINISHED'}


class SEIJI_OT_camera_guides_show(bpy.types.Operator):
    """Show the composition guides in this viewport when looking through a camera"""
    bl_idname = OP_SHOW
    bl_label = "Show in Viewport"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == 'VIEW_3D'

    def execute(self, context):
        _hidden.symmetric_difference_update({context.space_data.as_pointer()})
        context.area.tag_redraw()
        return {'FINISHED'}


def draw(layout, context):
    header, body = layout.panel("seiji_camera_guides", default_closed=True)
    header.label(text="Composition")
    if body is None:
        return
    guides = context.scene.seiji_guides
    col = body.column(align=True)
    for names in (("thirds", "golden"), ("center", "diagonals"), ("spiral", "grid")):
        row = col.row(align=True)
        for name in names:
            row.prop(guides, name, toggle=True)
    col.prop(guides, "safe", toggle=True)
    if guides.spiral:
        body.operator(OP_FLIP, icon='FILE_REFRESH')
    if guides.grid:
        row = body.row(align=True)
        row.prop(guides, "columns")
        row.prop(guides, "rows")

    col = body.column(align=True)
    col.prop(guides, "crop", text="")
    if guides.crop == 'CUSTOM':
        col.prop(guides, "ratio")
    if guides.crop != 'NONE':
        col.prop(guides, "darken", slider=True)

    row = body.row(align=True)
    row.prop(guides, "color", text="")
    row.prop(guides, "width")

    space = context.space_data
    if space is not None and space.type == 'VIEW_3D':
        shown = space.as_pointer() not in _hidden
        body.operator(OP_SHOW, icon='HIDE_OFF' if shown else 'HIDE_ON', depress=shown)
        if shown and _active(guides) and not space.overlay.show_overlays:
            body.label(text="Overlays are off in this viewport", icon='INFO')


# ---------------------------------------------------------------------------
# Registration, called by camera_list
# ---------------------------------------------------------------------------

classes = (SeijiGuides, SEIJI_OT_camera_guides_flip, SEIJI_OT_camera_guides_show)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)
    bpy.types.Scene.seiji_guides = PointerProperty(type=SeijiGuides)
    _state["props"] = True
    bpy.app.handlers.load_post.append(_on_load)
    if not bpy.app.background:
        _state["handler"] = bpy.types.SpaceView3D.draw_handler_add(_draw_viewport, (), 'WINDOW', 'POST_PIXEL')


def unregister():
    if _state["handler"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_state["handler"], 'WINDOW')
        _state["handler"] = None
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    if _state["props"]:
        del bpy.types.Scene.seiji_guides
        _state["props"] = False
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
