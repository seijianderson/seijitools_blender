# SPDX-License-Identifier: GPL-3.0-or-later
"""Review Markup

Draw feedback straight onto the model or flat over the view, add short notes,
and submit it as a review round.

Shift+Alt+M, or sidebar (N) > Review > Mark Up. While it runs:

  * Drag            -> draw with the current tool
  * 1 to 6          -> Freehand, Line, Polyline, Arrow, Box, Circle
  * Tab             -> Paint Over / Surface. Hold Ctrl when starting a stroke
                       to use the other one for that stroke
  * R, G, Y, B      -> Remove (red), Add (green), Change (yellow),
                       Question (blue)
  * Shift           -> line and arrow in 45 degree steps, square box, true
                       circle, a straight piece inside a freehand stroke
  * Polyline        -> click point by point. Enter, right click or double
                       click ends it, a click on the first point closes it,
                       Backspace takes the last point back. In Surface mode
                       the view can be turned between clicks
  * N               -> type a note, Enter to keep it. Strokes drawn one after
                       the other are one markup with one number and one note,
                       until the note is typed, the meaning changes, or
  * Space           -> the next stroke starts a new markup
  * Click a number  -> select that markup: the others are dimmed and new
                       strokes join it. Click it again to let go. The rows in
                       the panel do the same
  * Ctrl+Z, Delete  -> take the last stroke back
  * E or 7          -> eraser: drag over strokes of the selected markup (the
                       one being drawn, or the one whose number was clicked)
                       to remove them, whole strokes at a time. Other markups
                       are left alone. E again goes back to the tool before
  * V               -> back to the view of the last stroke
  * H               -> hide or show the notes of the other markups, to keep
                       them out of the way while drawing. Their numbers stay
  * Enter or Esc    -> done

Paint Over strokes belong to the view they were drawn in and only show from
that view. Surface strokes stick to the model and show from anywhere. Every
view that gets a stroke is stored (camera, lens, frame), so it can be visited
again from the panel, and a screen capture of it is saved in a "review" folder
beside the .blend.

Submit Round closes the current set of markups, writes it to that folder as
JSON and starts the next round. Clear Earlier Rounds removes every submitted
round again: markups, captures and round files.

For scripts: export(), resolve(), show_view() and hide_markups() below.
"""

import json
import math
import os
import re
import traceback
import uuid

import blf
import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       FloatVectorProperty, IntProperty, PointerProperty, StringProperty)
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

OP_MARKUP = "view3d.seiji_review_markup"
OP_GOTO = "view3d.seiji_review_goto"
OP_DELETE = "view3d.seiji_review_delete"
OP_SUBMIT = "view3d.seiji_review_submit"
OP_FOLDER = "view3d.seiji_review_folder"
OP_SELECT = "view3d.seiji_review_select"
OP_CLEAR = "view3d.seiji_review_clear"

SHORTCUTS = (("3D View", OP_MARKUP),)

VERBS = (
    ('REMOVE', "Remove", "Take this away (R)", 'STRIP_COLOR_01', 0),
    ('ADD', "Add", "Add something here (G)", 'STRIP_COLOR_04', 1),
    ('CHANGE', "Change", "Change this (Y)", 'STRIP_COLOR_03', 2),
    ('QUESTION', "Question", "A question or a remark (B)", 'STRIP_COLOR_05', 3),
)
VERB_COLOR = {
    'REMOVE': (0.96, 0.23, 0.20),
    'ADD': (0.25, 0.82, 0.36),
    'CHANGE': (1.00, 0.78, 0.10),
    'QUESTION': (0.30, 0.62, 1.00),
}
VERB_ICON = {v[0]: v[3] for v in VERBS}
VERB_NAME = {v[0]: v[1] for v in VERBS}
VERB_KEY = {'R': 'REMOVE', 'G': 'ADD', 'Y': 'CHANGE', 'B': 'QUESTION'}

TOOL_ITEMS = (
    ('FREEHAND', "Freehand", "Draw freely. Hold Shift for a straight piece (1)", 'GREASEPENCIL', 0),
    ('LINE', "Line", "Straight line. Shift: 45 degree steps (2)", 'IPO_LINEAR', 1),
    ('POLYLINE', "Polyline", "Click point by point. Click the first point to close the shape (3)", 'IPO_CONSTANT', 2),
    ('ARROW', "Arrow", "Arrow from tail to head. Shift: 45 degree steps (4)", 'FORWARD', 3),
    ('BOX', "Box", "Box. Shift: square (5)", 'MESH_PLANE', 4),
    ('CIRCLE', "Circle", "Ellipse. Shift: true circle (6)", 'MESH_CIRCLE', 5),
    ('ERASE', "Erase", "Drag over strokes of the selected markup to remove them (7 or E)", 'TRASH', 6),
)
TOOL_NAME = {t[0]: t[1] for t in TOOL_ITEMS}
TOOL_KEY = {'ONE': 'FREEHAND', 'TWO': 'LINE', 'THREE': 'POLYLINE',
            'FOUR': 'ARROW', 'FIVE': 'BOX', 'SIX': 'CIRCLE', 'SEVEN': 'ERASE'}

MODE_ITEMS = (
    ('SCREEN', "Paint Over", "Draw flat over the view, like on a screenshot (Tab)"),
    ('SURFACE', "Surface", "Draw on the model. The stroke sticks to it (Tab)"),
)
MODE_NAME = {m[0]: m[1] for m in MODE_ITEMS}

STATUS_ITEMS = (
    ('OPEN', "Open", "Not dealt with yet"),
    ('DONE', "Done", "Dealt with"),
    ('CANT', "Not done", "Could not be done, or only partly"),
)

NAV_EVENTS = {
    'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'WHEELINMOUSE', 'WHEELOUTMOUSE',
    'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE', 'MOUSESMARTZOOM',
    'NUMPAD_0', 'NUMPAD_1', 'NUMPAD_2', 'NUMPAD_3', 'NUMPAD_4', 'NUMPAD_5', 'NUMPAD_6',
    'NUMPAD_7', 'NUMPAD_8', 'NUMPAD_9', 'NUMPAD_PERIOD', 'NUMPAD_PLUS', 'NUMPAD_MINUS',
    'NUMPAD_SLASH', 'NUMPAD_ASTERIX', 'ACCENT_GRAVE', 'HOME',
    'NDOF_MOTION', 'NDOF_BUTTON_FIT', 'NDOF_BUTTON_TOP', 'NDOF_BUTTON_FRONT', 'NDOF_BUTTON_RIGHT',
}
MOVE_EVENTS = {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}
QUIET_EVENTS = MOVE_EVENTS | {'TIMER', 'TIMER_REPORT', 'TIMERREGION', 'WINDOW_DEACTIVATE', 'NONE'}
MODIFIER_KEYS = {'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_ALT', 'RIGHT_ALT', 'OSKEY'}

# What the running Mark Up operator shares with the draw callbacks.
_live = {"running": False, "stop": False, "area": 0, "preview": None, "typing": "", "hide": False,
         "badges": []}
_cache = {}            # stroke uid -> {"paths": [[Vector]], "batches": [GPUBatch] or None}
_pending_capture = set()

# For other tools. SUBMIT_HOOKS: callables (context, round number) run after a
# round is submitted; a returned text is reported. SUBMIT_LABELS: callables
# (context) that may return another text for the Submit Round button.
SUBMIT_HOOKS = []
SUBMIT_LABELS = []


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def _redraw_all():
    wm = bpy.context.window_manager
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _tag(self, context):
    _redraw_all()


class SeijiReviewStroke(bpy.types.PropertyGroup):
    uid: StringProperty()
    group: StringProperty()    # uid of the first stroke of the markup; empty on that stroke
    number: IntProperty()
    verb: EnumProperty(items=VERBS, default='CHANGE')
    mode: EnumProperty(items=MODE_ITEMS, default='SCREEN')
    tool: EnumProperty(items=TOOL_ITEMS, default='FREEHAND')
    closed: BoolProperty(description="The stroke goes around something")
    note: StringProperty(name="Note", description="What should happen here", update=_tag)
    status: EnumProperty(items=STATUS_ITEMS, default='OPEN', update=_tag)
    reply: StringProperty(name="Reply", description="Answer to this markup")
    data: StringProperty()     # JSON: paths, normals, keys, lift
    targets: StringProperty()  # JSON: objects under the stroke and inside it


class SeijiReviewView(bpy.types.PropertyGroup):
    uid: StringProperty()
    number: IntProperty()
    round_no: IntProperty(default=1)
    submitted: BoolProperty()
    perspective: StringProperty(default='PERSP')
    view_matrix: FloatVectorProperty(size=16)
    window_matrix: FloatVectorProperty(size=16)
    location: FloatVectorProperty(size=3)
    rotation: FloatVectorProperty(size=4)
    distance: FloatProperty()
    lens: FloatProperty()
    camera: StringProperty()
    cam_zoom: FloatProperty()
    cam_offset: FloatVectorProperty(size=2)
    frame: IntProperty()
    region_size: FloatVectorProperty(size=2)
    plane: FloatVectorProperty(size=3)
    capture: StringProperty(subtype='FILE_PATH')
    strokes: CollectionProperty(type=SeijiReviewStroke)


class SeijiReviewSettings(bpy.types.PropertyGroup):
    views: CollectionProperty(type=SeijiReviewView)
    round_no: IntProperty(default=1, min=1)
    counter: IntProperty()
    active: StringProperty(update=_tag)  # uid of the selected markup's first stroke
    tool: EnumProperty(name="Tool", items=TOOL_ITEMS, default='FREEHAND', update=_tag)
    mode: EnumProperty(name="Mode", items=MODE_ITEMS, default='SCREEN', update=_tag)
    verb: EnumProperty(name="Meaning", items=VERBS, default='CHANGE', update=_tag)
    width: FloatProperty(name="Line Width", default=3.0, min=1.0, max=12.0, update=_tag)
    show: BoolProperty(name="Show Markups", default=True, update=_tag)
    show_resolved: BoolProperty(name="Show Resolved", default=True,
                                description="Also show markups that are done", update=_tag)
    show_history: BoolProperty(name="Earlier Rounds", default=False)
    other_notes: BoolProperty(
        name="Other Notes", default=True, update=_tag,
        description="Show the notes of every markup in the viewport. Off: only the note of the "
                    "markup being drawn or selected, the others keep just their number (H)")


def _uid():
    return uuid.uuid4().hex[:10]


def _find_view(st, uid):
    for i, view in enumerate(st.views):
        if view.uid == uid:
            return i, view
    return -1, None


def _find_stroke(st, uid):
    for view in st.views:
        for i, stroke in enumerate(view.strokes):
            if stroke.uid == uid:
                return view, i, stroke
    return None, -1, None


def _leader(st, stroke):
    """The first stroke of this stroke's markup. It carries the note."""
    if stroke.group:
        found = _find_stroke(st, stroke.group)[2]
        if found is not None:
            return found
    return stroke


def _group_uids(st, uid):
    """This stroke and the strokes that joined its markup."""
    return [s.uid for v in st.views for s in v.strokes if s.uid == uid or s.group == uid]


def _selected(st):
    """uid of the selected markup, or "" when there is none."""
    return st.active if st.active and _find_stroke(st, st.active)[2] is not None else ""


def _drop_view(st, index):
    """Remove a stored view together with its capture on disk."""
    path = st.views[index].capture
    st.views.remove(index)
    if path:
        try:
            os.remove(bpy.path.abspath(path))
        except OSError:
            pass


def _remove_strokes(st, uids):
    touched = set()
    for uid in uids:
        view, index, stroke = _find_stroke(st, uid)
        if stroke is not None:
            _cache.pop(uid, None)
            touched.add(view.uid)
            view.strokes.remove(index)
    if st.active in uids:
        st.active = ""
    for i in range(len(st.views) - 1, -1, -1):
        if not len(st.views[i].strokes):
            _drop_view(st, i)
    for view in st.views:
        if view.uid in touched:
            _schedule_capture(view.uid)  # its capture shows strokes that are gone
    if not any(v.round_no == st.round_no for v in st.views):
        st.counter = 0  # an emptied round starts at 1 again


def _erase_stroke(st, uid):
    """Remove one stroke. True when that removed a whole markup.

    When it was the first stroke of a markup with more strokes, the next one
    takes over the note.
    """
    view, index, stroke = _find_stroke(st, uid)
    if stroke is None:
        return False
    members = [] if stroke.group else [u for u in _group_uids(st, uid) if u != uid]
    whole = not stroke.group and not members
    number = stroke.number
    if members:
        note, status, reply = stroke.note, stroke.status, stroke.reply
        heir = _find_stroke(st, members[0])[2]
        heir.group = ""
        heir.note = note
        heir.status = status
        heir.reply = reply
        for other in members[1:]:
            _find_stroke(st, other)[2].group = members[0]
    if st.active == uid:
        st.active = members[0] if members else ""
    view, index, stroke = _find_stroke(st, uid)
    view_uid = view.uid
    _cache.pop(uid, None)
    view.strokes.remove(index)
    if len(view.strokes):
        _schedule_capture(view_uid)
    else:
        _drop_view(st, _find_view(st, view_uid)[0])
    if whole and number == st.counter:
        st.counter -= 1
    if not any(v.round_no == st.round_no for v in st.views):
        st.counter = 0
    return whole


def _seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _count_markups(views):
    return sum(1 for v in views for s in v.strokes if not s.group)


def _flat(matrix):
    return [matrix[i][j] for i in range(4) for j in range(4)]


def _snapshot(scene, space, region, rv3d):
    cam = space.camera if space.use_local_camera else scene.camera
    return {
        "perspective": rv3d.view_perspective,
        "view_matrix": _flat(rv3d.view_matrix),
        "window_matrix": _flat(rv3d.window_matrix),
        "location": tuple(rv3d.view_location),
        "rotation": tuple(rv3d.view_rotation),
        "distance": rv3d.view_distance,
        "lens": space.lens,
        "camera": cam.name if (cam and rv3d.view_perspective == 'CAMERA') else "",
        "cam_zoom": rv3d.view_camera_zoom,
        "cam_offset": tuple(rv3d.view_camera_offset),
        "frame": scene.frame_current,
        "region_size": (region.width, region.height),
    }


def _matches(view, space, rv3d, flat=None):
    """True when this viewport looks exactly the way the stored view does."""
    if view.perspective != rv3d.view_perspective:
        return False
    if flat is None:
        flat = _flat(rv3d.view_matrix)
    stored = view.view_matrix
    for i in range(16):
        tol = 1e-4 if (i % 4) != 3 else 1e-4 * (1.0 + abs(stored[i]))
        if abs(flat[i] - stored[i]) > tol:
            return False
    if view.perspective == 'PERSP':
        return abs(space.lens - view.lens) < 1e-3
    if view.perspective == 'ORTHO':
        return abs(rv3d.view_distance - view.distance) <= 1e-4 * (1.0 + abs(view.distance))
    return True


def goto_view(scene, area, view):
    """Put the viewport of `area` back on a stored view."""
    space = area.spaces.active
    rv3d = space.region_3d
    if view.perspective == 'CAMERA':
        cam = bpy.data.objects.get(view.camera)
        if cam is None:
            return False
        if space.use_local_camera:
            space.camera = cam
        elif scene.camera is not cam:
            scene.camera = cam
        rv3d.view_perspective = 'CAMERA'
        rv3d.view_camera_zoom = view.cam_zoom
        rv3d.view_camera_offset = view.cam_offset
    else:
        rv3d.view_perspective = view.perspective
        rv3d.view_location = view.location
        rv3d.view_rotation = view.rotation
        rv3d.view_distance = view.distance
        space.lens = view.lens
    if scene.frame_current != view.frame:
        scene.frame_set(view.frame)
    rv3d.update()
    area.tag_redraw()
    return True


def review_dir(create=True):
    """Folder for captures and submitted rounds: review/<file name> beside the .blend."""
    blend = bpy.data.filepath
    if blend:
        folder = os.path.join(os.path.dirname(blend), "review",
                              os.path.splitext(os.path.basename(blend))[0])
    else:
        folder = os.path.join(bpy.app.tempdir, "seiji_review")
    if create:
        os.makedirs(folder, exist_ok=True)
    return folder


# ---------------------------------------------------------------------------
# For scripts
# ---------------------------------------------------------------------------

def _r(vec, digits=6):
    return [round(float(x), digits) for x in vec]


def export(scene=None, round_no=None, points=False):
    """The markups as plain data. round_no None = every round."""
    scene = scene or bpy.context.scene
    st = scene.seiji_review
    out = {"file": bpy.data.filepath, "scene": scene.name, "current_round": st.round_no, "views": []}
    for view in st.views:
        if round_no is not None and view.round_no != round_no:
            continue
        entry = {
            "uid": view.uid, "view": view.number, "round": view.round_no, "submitted": view.submitted,
            "perspective": view.perspective, "camera": view.camera, "frame": view.frame,
            "lens": round(view.lens, 3), "view_matrix": _r(view.view_matrix),
            "capture": view.capture, "strokes": [],
        }
        for s in view.strokes:
            data = json.loads(s.data) if s.data else {}
            pts = [p for path in data.get("paths", []) for p in path]
            lead = _leader(st, s)
            item = {
                "uid": s.uid, "markup": lead.uid, "number": s.number, "verb": s.verb,
                "mode": s.mode, "tool": s.tool, "closed": s.closed,
                "note": lead.note, "status": lead.status, "reply": lead.reply,
                "keys": data.get("keys", []),
                "targets": json.loads(s.targets) if s.targets else {},
                "points": len(pts),
            }
            if pts:
                item["bounds"] = [_r([min(p[i] for p in pts) for i in range(3)], 4),
                                  _r([max(p[i] for p in pts) for i in range(3)], 4)]
            if points:
                item["paths"] = data.get("paths", [])
                if data.get("normals"):
                    item["normals"] = data["normals"]
            entry["strokes"].append(item)
        out["views"].append(entry)
    return out


def resolve(uid, status='DONE', reply="", scene=None):
    """Mark a markup as dealt with ('DONE'), not done ('CANT') or 'OPEN' again."""
    st = (scene or bpy.context.scene).seiji_review
    _view, _i, stroke = _find_stroke(st, uid)
    if stroke is None:
        return False
    lead_uid = _leader(st, stroke).uid
    for member in _group_uids(st, lead_uid):
        _find_stroke(st, member)[2].status = status
    _find_stroke(st, lead_uid)[2].reply = reply
    return True


def show_view(uid, scene=None):
    """Put the first 3D viewport on a stored view."""
    scene = scene or bpy.context.scene
    _i, view = _find_view(scene.seiji_review, uid)
    if view is None:
        return False
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                return goto_view(scene, area, view)
    return False


def hide_markups(hide=True):
    """Hide the markups of submitted rounds, for a clean look at the model.

    The Show setting is not changed, and the round that is being drawn stays
    in view.
    """
    _live["hide"] = bool(hide)
    _redraw_all()


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _stroke_cache(stroke):
    entry = _cache.get(stroke.uid)
    if entry is None:
        try:
            data = json.loads(stroke.data)
        except ValueError:
            data = {}
        normals = data.get("normals")
        lift = data.get("lift", 0.0)
        paths = []
        k = 0
        for path in data.get("paths", []):
            pts = []
            for p in path:
                v = Vector(p)
                if normals:
                    v = v + Vector(normals[k]) * lift
                k += 1
                pts.append(v)
            paths.append(pts)
        entry = {"paths": paths, "batches": None}
        _cache[stroke.uid] = entry
    return entry


def _batches(entry, shader):
    if entry["batches"] is None:
        entry["batches"] = [batch_for_shader(shader, 'LINE_STRIP', {"pos": path})
                            for path in entry["paths"] if len(path) > 1]
    return entry["batches"]


def _visible(st, stroke):
    return stroke.status == 'OPEN' or st.show_resolved


def _draw_view():
    context = bpy.context
    st = getattr(context.scene, "seiji_review", None)
    rv3d = context.region_data
    if st is None or rv3d is None:
        return
    space = context.space_data
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    shader.bind()
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", st.width * context.preferences.system.ui_scale)
    gpu.state.blend_set('ALPHA')

    if st.show:
        flat = _flat(rv3d.view_matrix)
        selected = _selected(st)
        for view in st.views:
            if _live["hide"] and view.submitted:
                continue  # the round being drawn always stays in view
            on_view = None
            for stroke in view.strokes:
                if not _visible(st, stroke):
                    continue
                if stroke.mode == 'SCREEN':
                    if on_view is None:
                        on_view = _matches(view, space, rv3d, flat)
                    if not on_view:
                        continue
                batches = _batches(_stroke_cache(stroke), shader)
                r, g, b = VERB_COLOR[stroke.verb]
                alpha = 1.0 if stroke.status == 'OPEN' else 0.35
                if selected and (stroke.group or stroke.uid) != selected:
                    alpha *= 0.3
                if stroke.mode == 'SURFACE':
                    # Faint where the model hides it, full where it is in view.
                    gpu.state.depth_test_set('NONE')
                    shader.uniform_float("color", (r, g, b, alpha * 0.25))
                    for batch in batches:
                        batch.draw(shader)
                    gpu.state.depth_test_set('LESS_EQUAL')
                else:
                    gpu.state.depth_test_set('NONE')
                shader.uniform_float("color", (r, g, b, alpha))
                for batch in batches:
                    batch.draw(shader)

    preview = _live["preview"]
    if preview and context.area is not None and context.area.as_pointer() == _live["area"]:
        gpu.state.depth_test_set('NONE')
        r, g, b = preview["color"]
        shader.uniform_float("color", (r, g, b, 1.0))
        for path in preview["paths"]:
            if len(path) > 1:
                batch_for_shader(shader, 'LINE_STRIP', {"pos": path}).draw(shader)

    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('NONE')


def _rect(x0, y0, x1, y1, color):
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    batch = batch_for_shader(shader, 'TRI_FAN', {"pos": ((x0, y0), (x1, y0), (x1, y1), (x0, y1))})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_pixel():
    context = bpy.context
    st = getattr(context.scene, "seiji_review", None)
    rv3d = context.region_data
    region = context.region
    if st is None or rv3d is None:
        return
    space = context.space_data
    ui = context.preferences.system.ui_scale
    font = 0
    size = 12.0 * ui
    pad = 4.0 * ui
    gpu.state.blend_set('ALPHA')
    live_area = (_live["running"] and context.area is not None
                 and context.area.as_pointer() == _live["area"])
    badges = []

    if st.show:
        flat = _flat(rv3d.view_matrix)
        blf.size(font, size)
        by_uid = {s.uid: s for v in st.views for s in v.strokes}
        selected = st.active if st.active in by_uid else ""
        shown = set()
        for view in st.views:
            if _live["hide"] and view.submitted:
                continue  # the round being drawn always stays in view
            on_view = None
            for stroke in view.strokes:
                if not _visible(st, stroke):
                    continue
                if stroke.mode == 'SCREEN':
                    if on_view is None:
                        on_view = _matches(view, space, rv3d, flat)
                    if not on_view:
                        continue
                paths = _stroke_cache(stroke)["paths"]
                if not paths or not paths[0]:
                    continue
                co = view3d_utils.location_3d_to_region_2d(region, rv3d, paths[0][0])
                if co is None:
                    continue
                lead = by_uid.get(stroke.group) if stroke.group else None
                if lead is None:
                    lead = stroke
                if lead.uid in shown:
                    continue  # one number per markup, on its first stroke in view
                shown.add(lead.uid)
                r, g, b = VERB_COLOR[stroke.verb]
                alpha = 1.0 if lead.status == 'OPEN' else 0.45
                if selected and lead.uid != selected:
                    alpha *= 0.35
                label = str(stroke.number)
                if lead.status == 'DONE':
                    label += " done"
                elif lead.status == 'CANT':
                    label += " not done"
                x = co.x + 6.0 * ui
                y = co.y + 6.0 * ui
                w, _h = blf.dimensions(font, label)
                if selected == lead.uid:
                    edge = 2.0 * ui
                    _rect(x - edge, y - edge, x + w + 2 * pad + edge, y + size + 2 * pad + edge,
                          (1.0, 1.0, 1.0, 1.0))
                _rect(x, y, x + w + 2 * pad, y + size + 2 * pad, (r, g, b, alpha))
                if live_area:
                    badges.append((x, y, x + w + 2 * pad, y + size + 2 * pad, lead.uid))
                blf.color(font, 0.0, 0.0, 0.0, 1.0)
                blf.position(font, x + pad, y + pad + 1.0 * ui, 0)
                blf.draw(font, label)
                note = lead.note
                typing = _live["typing"] == lead.uid
                if not st.other_notes and lead.uid != selected and not typing:
                    note = ""
                if typing:
                    note += "|"
                if note:
                    x2 = x + w + 2 * pad
                    w2, _h = blf.dimensions(font, note)
                    _rect(x2, y, x2 + w2 + 2 * pad, y + size + 2 * pad,
                          (0.0, 0.0, 0.0, 0.8 if typing else 0.62 * alpha))
                    blf.color(font, 1.0, 1.0, 1.0, alpha)
                    blf.position(font, x2 + pad, y + pad + 1.0 * ui, 0)
                    blf.draw(font, note)

    if live_area:
        _live["badges"] = badges
        r, g, b = VERB_COLOR[st.verb]
        t = 3.0 * ui
        w, h = region.width, region.height
        color = (r, g, b, 0.9)
        _rect(0, 0, w, t, color)
        _rect(0, h - t, w, h, color)
        _rect(0, 0, t, h, color)
        _rect(w - t, 0, w, h, color)

    gpu.state.blend_set('NONE')


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------

def _densify(pts, step):
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        n = max(1, int(math.ceil(math.dist(a, b) / step)))
        for i in range(1, n + 1):
            f = i / n
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
    return out


def _snap45(a, b):
    length = math.dist(a, b)
    if length < 1e-6:
        return b
    step = math.pi / 4
    angle = round(math.atan2(b[1] - a[1], b[0] - a[0]) / step) * step
    return (a[0] + length * math.cos(angle), a[1] + length * math.sin(angle))


def _shape(tool, a, b, shift, ui):
    """-> (paths, keys, closed) in region pixels."""
    if tool in {'LINE', 'ARROW'}:
        if shift:
            b = _snap45(a, b)
        length = math.dist(a, b)
        if tool == 'LINE' or length < 1e-6:
            return [[a, b]], [a, b], False
        head = min(max(length * 0.25, 10.0 * ui), 28.0 * ui)
        angle = math.atan2(b[1] - a[1], b[0] - a[0]) + math.pi
        wings = [(b[0] + head * math.cos(angle + s), b[1] + head * math.sin(angle + s))
                 for s in (-0.45, 0.45)]
        return [[a, b], [wings[0], b, wings[1]]], [a, b], False
    dx, dy = b[0] - a[0], b[1] - a[1]
    if shift:
        side = max(abs(dx), abs(dy))
        dx = math.copysign(side, dx if dx else 1.0)
        dy = math.copysign(side, dy if dy else 1.0)
    x0, y0 = a
    x1, y1 = a[0] + dx, a[1] + dy
    if tool == 'BOX':
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return [corners + [corners[0]]], corners, True
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rx, ry = abs(dx) / 2, abs(dy) / 2
    pts = [(cx + rx * math.cos(i * math.tau / 64), cy + ry * math.sin(i * math.tau / 64))
           for i in range(65)]
    keys = [(cx, cy), (cx + rx, cy), (cx, cy + ry), (cx - rx, cy), (cx, cy - ry)]
    return [pts], keys, True


def _in_poly(co, poly):
    x, y = co
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _path_length(pts):
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


# ---------------------------------------------------------------------------
# Mark Up
# ---------------------------------------------------------------------------

class VIEW3D_OT_seiji_review_markup(bpy.types.Operator):
    """Draw feedback on the model or flat over the view. Press again, Enter or Esc to stop"""
    bl_idname = OP_MARKUP
    bl_label = "Mark Up"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    # The selected markup is the one new strokes join.
    @property
    def group_uid(self):
        return bpy.context.scene.seiji_review.active

    @group_uid.setter
    def group_uid(self, uid):
        bpy.context.scene.seiji_review.active = uid

    # -- start and stop -----------------------------------------------------

    def invoke(self, context, event):
        if _live["running"]:
            _live["stop"] = True
            _redraw_all()
            return {'CANCELLED'}
        area = context.area
        region = next((r for r in area.regions if r.type == 'WINDOW'), None)
        space = area.spaces.active
        if region is None or space.region_3d is None:
            return {'CANCELLED'}
        self.area = area
        self.region = region
        self.space = space
        self.rv3d = space.region_3d
        self.state = 'IDLE'
        self.session = []
        self.session_views = []
        self.last_view = ""
        self.last_t = None
        self.view_uid = ""
        self.pending = None
        self.plane = Vector()
        self.made = 0
        self.erased = 0
        self.prev_tool = 'FREEHAND'
        self.eraser_cursor = False

        context.scene.seiji_review.show = True
        _live.update(running=True, stop=False, area=area.as_pointer(), preview=None, typing="")
        self._header(context)
        context.window_manager.modal_handler_add(self)
        _redraw_all()
        return {'RUNNING_MODAL'}

    def _alive(self, context):
        screen = context.screen
        if screen is None:
            return False
        pointer = _live["area"]
        return any(a.as_pointer() == pointer for a in screen.areas)

    def _finish(self, context):
        alive = self._alive(context)
        _live.update(running=False, stop=False, preview=None, typing="", badges=[])
        context.scene.seiji_review.active = ""
        if getattr(self, "eraser_cursor", False) and context.window is not None:
            context.window.cursor_modal_restore()
            self.eraser_cursor = False
        if alive:
            self.area.header_text_set(None)
        _redraw_all()
        if self.made:
            self.report({'INFO'}, "%d markup%s added" % (self.made, "" if self.made == 1 else "s"))
        return {'FINISHED'}

    def cancel(self, context):
        self._finish(context)

    def _header(self, context):
        st = context.scene.seiji_review
        if self.state == 'TYPING':
            text = "Note: type, Enter to keep, Esc to drop"
        elif self.state == 'POLY':
            text = ("Polyline: click to add points   |   click the first point to close   |   "
                    "Enter / right click: end   |   Backspace: point back   |   Esc: cancel")
        else:
            text = ("Mark Up   |   %s [1-7, E: erase]   |   %s [Tab, Ctrl+drag: other]   |   %s [R G Y B]   |   "
                    "Shift: straight   |   N: note   |   Space: next markup   |   click a number: select   |   "
                    "H: other notes   |   Ctrl+Z: undo   |   V: view   |   "
                    "Enter / Esc: done" % (TOOL_NAME[st.tool], MODE_NAME[st.mode], VERB_NAME[st.verb]))
        self.area.header_text_set(text)

    # -- events -------------------------------------------------------------

    def modal(self, context, event):
        if _live["stop"] or not self._alive(context):
            return self._finish(context)
        try:
            return self._modal(context, event)
        except Exception:
            text = traceback.format_exc()
            print(text)
            self.report({'ERROR'}, "Mark Up stopped: " + text.strip().splitlines()[-1])
            return self._finish(context)

    @staticmethod
    def _is_shortcut(context, event):
        """True for the key that starts Mark Up, so the same key stops it."""
        km = context.window_manager.keyconfigs.user.keymaps.get("3D View")
        if km is None:
            return False
        for kmi in km.keymap_items:
            if kmi.idname == OP_MARKUP and kmi.active and kmi.type == event.type:
                return (bool(kmi.shift) == event.shift and bool(kmi.ctrl) == event.ctrl
                        and bool(kmi.alt) == event.alt and bool(kmi.oskey) == event.oskey)
        return False

    def _inside(self, event):
        x, y = event.mouse_x, event.mouse_y
        r = self.region
        if not (r.x <= x < r.x + r.width and r.y <= y < r.y + r.height):
            return False
        for other in self.area.regions:
            if other.type != 'WINDOW' and other.width > 1 and other.height > 1:
                if other.x <= x < other.x + other.width and other.y <= y < other.y + other.height:
                    return False
        return True

    def _modal(self, context, event):
        st = context.scene.seiji_review
        et = event.type
        press = event.value in {'PRESS', 'DOUBLE_CLICK'}
        inside = self._inside(event)
        co = (float(event.mouse_x - self.region.x), float(event.mouse_y - self.region.y))

        if self.state == 'TYPING':
            result = self._typing(context, event, press)
            if result is not None:
                return result

        wanted = st.tool == 'ERASE' and inside
        if wanted != self.eraser_cursor and context.window is not None:
            if wanted:
                context.window.cursor_modal_set('ERASER')
            else:
                context.window.cursor_modal_restore()
            self.eraser_cursor = wanted

        if self.state == 'ERASE':
            return self._erase(context, event, co)

        if self.state == 'DRAG':
            return self._drag(context, event, co)

        if self.state == 'POLY':
            result = self._poly(context, event, co, inside, press)
            if result is not None:
                return result

        if not inside:
            return {'PASS_THROUGH'}

        emulate = context.preferences.inputs.use_mouse_emulate_3_button
        if et in NAV_EVENTS or (et == 'LEFTMOUSE' and event.alt and emulate):
            if self.state == 'POLY' and self.mode == 'SCREEN':
                return {'RUNNING_MODAL'}  # a flat stroke belongs to one view
            return {'PASS_THROUGH'}
        if self.state == 'POLY':
            return {'RUNNING_MODAL'}

        if et in QUIET_EVENTS or et in MODIFIER_KEYS or not press:
            return {'PASS_THROUGH'}

        if et == 'LEFTMOUSE':
            hit = next((uid for x0, y0, x1, y1, uid in _live["badges"]
                        if x0 <= co[0] <= x1 and y0 <= co[1] <= y1), None)
            lead = _find_stroke(st, hit)[2] if hit else None
            if lead is None:
                self._begin(context, event, co)
            elif st.active == hit:
                st.active = ""
            else:
                st.active = hit
                st.verb = lead.verb
        elif et in {'ESC', 'RET', 'NUMPAD_ENTER'} or self._is_shortcut(context, event):
            return self._finish(context)
        elif et == 'Z' and event.ctrl or et == 'DEL':
            self._undo_last(context)
        elif et == 'S' and event.ctrl:
            return {'PASS_THROUGH'}
        elif event.ctrl or event.alt or event.oskey:
            pass
        elif et in TOOL_KEY:
            st.tool = TOOL_KEY[et]
        elif et == 'TAB':
            st.mode = 'SURFACE' if st.mode == 'SCREEN' else 'SCREEN'
        elif et in VERB_KEY:
            st.verb = VERB_KEY[et]
            self.group_uid = ""
        elif et == 'SPACE':
            self.group_uid = ""
        elif et == 'N':
            self._start_typing(context)
        elif et == 'H':
            st.other_notes = not st.other_notes
        elif et == 'E':
            if st.tool == 'ERASE':
                st.tool = self.prev_tool
            else:
                self.prev_tool = st.tool
                st.tool = 'ERASE'
        elif et == 'V':
            _i, view = _find_view(st, self.last_view)
            if view is not None:
                goto_view(context.scene, self.area, view)
        self._header(context)
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    # -- notes --------------------------------------------------------------

    def _start_typing(self, context):
        st = context.scene.seiji_review
        uid = _selected(st) or (self.session[-1] if self.session else "")
        _view, _i, stroke = _find_stroke(st, uid)
        if stroke is None:
            self.report({'INFO'}, "Draw a stroke first, then N adds its note")
            return
        stroke = _leader(st, stroke)
        self.note_before = stroke.note
        _live["typing"] = stroke.uid
        self.state = 'TYPING'

    def _end_typing(self, context, keep):
        st = context.scene.seiji_review
        view, _i, stroke = _find_stroke(st, _live["typing"])
        if stroke is not None:
            if keep:
                self.group_uid = ""  # noted: the next stroke is a new markup
            else:
                stroke.note = self.note_before
            _schedule_capture(view.uid)
            bpy.ops.ed.undo_push(message="Review Note")
        _live["typing"] = ""
        self.state = 'IDLE'
        self._header(context)
        self.area.tag_redraw()

    def _typing(self, context, event, press):
        st = context.scene.seiji_review
        _view, _i, stroke = _find_stroke(st, _live["typing"])
        et = event.type
        if stroke is None:
            self._end_typing(context, True)
            return None
        if et in QUIET_EVENTS or et in {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE',
                                        'TRACKPADPAN', 'TRACKPADZOOM'}:
            return {'PASS_THROUGH'}
        if et == 'LEFTMOUSE':
            if press:
                self._end_typing(context, True)
                return None  # the click goes on as usual
            return {'PASS_THROUGH'}
        if not press:
            return {'RUNNING_MODAL'}
        if et in {'RET', 'NUMPAD_ENTER'}:
            self._end_typing(context, True)
        elif et == 'ESC':
            self._end_typing(context, False)
        elif et == 'BACK_SPACE':
            text = stroke.note
            if event.ctrl:
                text = text.rstrip()
                text = text[:text.rfind(" ") + 1] if " " in text else ""
            else:
                text = text[:-1]
            stroke.note = text
        elif et == 'V' and event.ctrl:
            stroke.note += " ".join(context.window_manager.clipboard.split())
        elif event.unicode and event.unicode.isprintable() and not event.ctrl:
            stroke.note += event.unicode
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    # -- projecting ---------------------------------------------------------

    def _ray(self, co):
        origin = view3d_utils.region_2d_to_origin_3d(self.region, self.rv3d, co)
        direction = view3d_utils.region_2d_to_vector_3d(self.region, self.rv3d, co)
        return origin, direction

    def _on_plane(self, co):
        return view3d_utils.region_2d_to_location_3d(self.region, self.rv3d, co, self.plane)

    def _cast(self, context, pts2d, mode, last_t=None):
        """Region pixels -> (world points, normals or None, depth of the last hit)."""
        if mode == 'SCREEN':
            return [self._on_plane(co) for co in pts2d], None, last_t
        scene = context.scene
        depsgraph = context.evaluated_depsgraph_get()
        rays = []
        for co in pts2d:
            origin, direction = self._ray(co)
            hit, loc, normal, _index, _ob, _matrix = scene.ray_cast(depsgraph, origin, direction)
            if hit:
                rays.append((loc, normal, (loc - origin).dot(direction)))
            else:
                rays.append((origin, direction, None))
        ahead = [None] * len(rays)
        depth = None
        for i in range(len(rays) - 1, -1, -1):
            if rays[i][2] is not None:
                depth = rays[i][2]
            ahead[i] = depth
        points, normals = [], []
        for i, (a, b, t) in enumerate(rays):
            if t is not None:
                points.append(a)
                normals.append(b)
                last_t = t
                continue
            # Off the model: stay at the depth of the nearest hit along the stroke.
            use = last_t if last_t is not None else ahead[i]
            points.append(self._on_plane(pts2d[i]) if use is None else a + b * use)
            normals.append(-b)
        return points, normals, last_t

    def _targets(self, context, outline, closed):
        """Names of the objects under the stroke, and inside it when it is closed."""
        scene = context.scene
        depsgraph = context.evaluated_depsgraph_get()
        on, inside = {}, {}

        def shoot(co, bucket):
            origin, direction = self._ray(co)
            hit, _loc, _normal, _index, ob, _matrix = scene.ray_cast(depsgraph, origin, direction)
            if hit and ob is not None:
                name = ob.original.name
                bucket[name] = bucket.get(name, 0) + 1

        count = len(outline)
        if not count:
            return {"on": on, "inside": inside}
        for co in outline[::max(1, count // 80)]:
            shoot(co, on)
        if closed and count >= 3:
            poly = outline[::max(1, count // 120)]
            xs = [p[0] for p in poly]
            ys = [p[1] for p in poly]
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            grid = 14
            for i in range(grid):
                for j in range(grid):
                    co = (x0 + (x1 - x0) * (i + 0.5) / grid, y0 + (y1 - y0) * (j + 0.5) / grid)
                    if _in_poly(co, poly):
                        shoot(co, inside)
        return {"on": on, "inside": inside}

    def _to_screen(self, point):
        co = view3d_utils.location_3d_to_region_2d(self.region, self.rv3d, point)
        return None if co is None else (co.x, co.y)

    # -- strokes ------------------------------------------------------------

    # -- erasing ------------------------------------------------------------

    def _near(self, stroke, co, radius):
        for path in _stroke_cache(stroke)["paths"]:
            before = None
            for point in path:
                here = self._to_screen(point)
                if here is not None:
                    if before is None:
                        if math.dist(here, co) <= radius:
                            return True
                    elif _seg_dist(co, before, here) <= radius:
                        return True
                before = here
        return False

    def _erase_at(self, context, co):
        st = context.scene.seiji_review
        selected = _selected(st)
        if not selected:
            return
        radius = 10.0 * context.preferences.system.ui_scale
        flat = _flat(self.rv3d.view_matrix)
        hits = []
        for view in st.views:
            if view.round_no != st.round_no or view.submitted:
                continue
            on_view = None
            for stroke in view.strokes:
                if (stroke.group or stroke.uid) != selected:
                    continue
                if stroke.mode == 'SCREEN':
                    if on_view is None:
                        on_view = _matches(view, self.space, self.rv3d, flat)
                    if not on_view:
                        continue
                if self._near(stroke, co, radius):
                    hits.append(stroke.uid)
        for uid in hits:
            if _erase_stroke(st, uid):
                self.made = max(0, self.made - 1)
            self.erased += 1
        if hits:
            self.area.tag_redraw()

    def _erase(self, context, event, co):
        et = event.type
        if ((et == 'LEFTMOUSE' and event.value == 'RELEASE')
                or (et in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS')):
            self.state = 'IDLE'
            if self.erased:
                self.erased = 0
                bpy.ops.ed.undo_push(message="Erase Review Markup")
            self._header(context)
        elif et in MOVE_EVENTS:
            self._erase_at(context, co)
        return {'RUNNING_MODAL'}

    # -- strokes ------------------------------------------------------------

    def _begin(self, context, event, co):
        scene = context.scene
        st = scene.seiji_review
        if st.tool == 'ERASE':
            if not _selected(st):
                self.report({'INFO'}, "Click a markup's number first: the eraser only works on the selected markup")
                return
            self.erased = 0
            self.state = 'ERASE'
            self._erase_at(context, co)
            return
        ui = context.preferences.system.ui_scale
        self.mode = st.mode
        if event.ctrl:
            self.mode = 'SURFACE' if st.mode == 'SCREEN' else 'SCREEN'
        self.tool = st.tool
        self.verb = st.verb
        self.ui = ui
        self.last_t = None

        # The view this stroke belongs to: one that is already stored, or a new one.
        self.view_uid = ""
        self.pending = None
        flat = _flat(self.rv3d.view_matrix)
        for view in st.views:
            if (view.round_no == st.round_no and not view.submitted
                    and _matches(view, self.space, self.rv3d, flat)):
                self.view_uid = view.uid
                self.plane = Vector(view.plane)
                break
        else:
            origin, direction = self._ray(co)
            hit, loc, _n, _i, _ob, _m = scene.ray_cast(context.evaluated_depsgraph_get(), origin, direction)
            if hit:
                self.plane = loc.copy()
            elif self.rv3d.view_perspective == 'CAMERA':
                self.plane = origin + direction * max(1.0, 10.0 * self.space.clip_start)
            else:
                self.plane = self.rv3d.view_location.copy()
            self.pending = _snapshot(scene, self.space, self.region, self.rv3d)
            self.pending["plane"] = tuple(self.plane)

        if self.tool == 'POLYLINE':
            self.pk = []      # corner points, world
            self.ppath = []   # the whole line, world
            self.pnrm = []
            self.pcount = []  # length of ppath after each corner
            self.state = 'POLY'
            self._poly_add(context, co)
            self._header(context)
            return
        self.start = co
        self.pts = [co]
        self.pts3, self.nrm, self.last_t = self._cast(context, [co], self.mode)
        self.straight = None
        self.state = 'DRAG'

    def _color(self):
        return VERB_COLOR[self.verb]

    def _fh_extend(self, context, co):
        seg = _densify([self.pts[-1], co], 6.0 * self.ui)[1:]
        pts, nrm, self.last_t = self._cast(context, seg, self.mode, self.last_t)
        self.pts.extend(seg)
        self.pts3.extend(pts)
        if nrm is not None:
            self.nrm.extend(nrm)

    def _drag_update(self, context, co, shift):
        if self.tool == 'FREEHAND':
            if shift:
                self.straight = co
            else:
                if self.straight is not None:
                    self._fh_extend(context, self.straight)
                    self.straight = None
                if math.dist(co, self.pts[-1]) >= 2.0:
                    self._fh_extend(context, co)
            paths = [list(self.pts3)]
            if self.straight is not None:
                seg = _densify([self.pts[-1], self.straight], 10.0 * self.ui)[1:]
                paths[0].extend(self._cast(context, seg, self.mode, self.last_t)[0])
        else:
            paths2d, _keys, _closed = _shape(self.tool, self.start, co, shift, self.ui)
            paths = [self._cast(context, _densify(p, 10.0 * self.ui), self.mode)[0] for p in paths2d]
        _live["preview"] = {"paths": paths, "color": self._color()}
        self.area.tag_redraw()

    def _drop(self, context):
        _live["preview"] = None
        self.state = 'IDLE'
        self._header(context)
        self.area.tag_redraw()

    def _drag(self, context, event, co):
        et = event.type
        if et in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self._drop(context)
        elif et == 'LEFTMOUSE' and event.value == 'RELEASE':
            self._drag_commit(context, co, event.shift)
        elif et in MOVE_EVENTS or et in {'LEFT_SHIFT', 'RIGHT_SHIFT'}:
            self._drag_update(context, co, event.shift)
        return {'RUNNING_MODAL'}

    def _drag_commit(self, context, co, shift):
        ui = self.ui
        if self.tool == 'FREEHAND':
            self._drag_update(context, co, shift)
            if self.straight is not None:
                self._fh_extend(context, self.straight)
                self.straight = None
            length = _path_length(self.pts)
            if len(self.pts) < 2 or length < 4.0 * ui:
                self._drop(context)
                return
            xs = [p[0] for p in self.pts]
            ys = [p[1] for p in self.pts]
            diagonal = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
            closed = (length > 60.0 * ui
                      and math.dist(self.pts[0], self.pts[-1]) < max(14.0 * ui, 0.15 * diagonal))
            self._commit(context, [self.pts3], self.nrm, [self.pts3[0], self.pts3[-1]], closed, self.pts)
            return
        if math.dist(self.start, co) < 4.0 * ui:
            self._drop(context)
            return
        paths2d, keys2d, closed = _shape(self.tool, self.start, co, shift, ui)
        paths, normals = [], []
        for p in paths2d:
            pts, nrm, _t = self._cast(context, _densify(p, 4.0 * ui), self.mode)
            paths.append(pts)
            if nrm is not None:
                normals.extend(nrm)
        keys = self._cast(context, keys2d, self.mode)[0]
        self._commit(context, paths, normals or None, keys, closed, _densify(paths2d[0], 4.0 * ui))

    # -- polyline -----------------------------------------------------------

    def _poly_constrain(self, co, shift):
        if shift and self.pk:
            last = self._to_screen(self.pk[-1])
            if last is not None:
                return _snap45(last, co)
        return co

    def _poly_segment(self, context, co, step):
        """World points from the last corner to `co`, not including the corner."""
        last = self._to_screen(self.pk[-1]) if self.pk else None
        seg = [co] if last is None else _densify([last, co], step)[1:]
        return self._cast(context, seg, self.mode, self.last_t)

    def _poly_add(self, context, co):
        pts, nrm, self.last_t = self._poly_segment(context, co, 4.0 * self.ui)
        if not pts:
            return
        self.ppath.extend(pts)
        if nrm is not None:
            self.pnrm.extend(nrm)
        self.pk.append(pts[-1].copy())
        self.pcount.append(len(self.ppath))
        self._poly_preview(context, co, False)

    def _poly_preview(self, context, co, shift):
        co = self._poly_constrain(co, shift)
        pts = self._poly_segment(context, co, 10.0 * self.ui)[0]
        _live["preview"] = {"paths": [list(self.ppath) + pts], "color": self._color()}
        self.area.tag_redraw()

    def _poly_commit(self, context, closed):
        if len(self.pk) < 2:
            self._drop(context)
            return
        if closed:
            first = self._to_screen(self.pk[0])
            if first is not None:
                pts, nrm, self.last_t = self._poly_segment(context, first, 4.0 * self.ui)
                self.ppath.extend(pts)
                if nrm is not None:
                    self.pnrm.extend(nrm)
        outline = [c for c in (self._to_screen(p) for p in self.ppath) if c is not None]
        self._commit(context, [self.ppath], self.pnrm or None, self.pk, closed, outline)

    def _poly(self, context, event, co, inside, press):
        et = event.type
        if et in MOVE_EVENTS or et in {'LEFT_SHIFT', 'RIGHT_SHIFT'}:
            self._poly_preview(context, co, event.shift)
            return {'PASS_THROUGH'}
        if not press:
            return None
        if et == 'ESC':
            self._drop(context)
            return {'RUNNING_MODAL'}
        if et in {'RET', 'NUMPAD_ENTER', 'RIGHTMOUSE', 'SPACE'}:
            self._poly_commit(context, False)
            return {'RUNNING_MODAL'}
        if et == 'BACK_SPACE':
            self.pk.pop()
            self.pcount.pop()
            if not self.pk:
                self._drop(context)
                return {'RUNNING_MODAL'}
            del self.ppath[self.pcount[-1]:]
            if self.pnrm:
                del self.pnrm[self.pcount[-1]:]
            self._poly_preview(context, co, event.shift)
            return {'RUNNING_MODAL'}
        emulate = context.preferences.inputs.use_mouse_emulate_3_button
        if et == 'LEFTMOUSE' and inside and not (event.alt and emulate):
            co = self._poly_constrain(co, event.shift)
            first = self._to_screen(self.pk[0])
            last = self._to_screen(self.pk[-1])
            if len(self.pk) >= 3 and first is not None and math.dist(co, first) < 12.0 * self.ui:
                self._poly_commit(context, True)
            elif (event.value == 'DOUBLE_CLICK' and last is not None
                    and math.dist(co, last) < 10.0 * self.ui):
                self._poly_commit(context, False)
            else:
                self._poly_add(context, co)
            return {'RUNNING_MODAL'}
        return None

    # -- storing ------------------------------------------------------------

    def _commit(self, context, paths, normals, keys, closed, outline):
        scene = context.scene
        st = scene.seiji_review
        _i, view = _find_view(st, self.view_uid)
        if view is None:
            snap = self.pending or _snapshot(scene, self.space, self.region, self.rv3d)
            view = st.views.add()
            view.uid = _uid()
            view.round_no = st.round_no
            view.number = 1 + max([v.number for v in st.views if v.round_no == st.round_no
                                   and v.uid != view.uid] or [0])
            for key, value in snap.items():
                setattr(view, key, value)
            if "plane" not in snap:
                view.plane = self.plane
            self.session_views.append(view.uid)

        lift = 0.0
        if self.mode == 'SURFACE':
            if self.rv3d.is_perspective:
                eye = self.rv3d.view_matrix.inverted().translation
                lift = 0.0015 * (paths[0][0] - eye).length
            else:
                lift = 0.0015 * self.rv3d.view_distance

        lead_view, _li, lead = _find_stroke(st, self.group_uid) if self.group_uid else (None, -1, None)
        join = (lead is not None and not lead.group and lead.verb == self.verb
                and lead.status == 'OPEN' and lead_view.round_no == st.round_no
                and not lead_view.submitted)
        lead_number = lead.number if join else 0
        stroke = view.strokes.add()
        stroke.uid = _uid()
        if join:
            stroke.group = self.group_uid
            stroke.number = lead_number
        else:
            st.counter += 1
            stroke.number = st.counter
            self.group_uid = stroke.uid
            self.made += 1
        stroke.verb = self.verb
        stroke.mode = self.mode
        stroke.tool = self.tool
        stroke.closed = closed
        stroke.data = json.dumps({
            "paths": [[_r(p) for p in path] for path in paths],
            "normals": [_r(n, 3) for n in normals] if normals else None,
            "keys": [_r(k) for k in keys],
            "lift": round(lift, 6),
        }, separators=(",", ":"))
        stroke.targets = json.dumps(self._targets(context, outline, closed), separators=(",", ":"))

        self.session.append(stroke.uid)
        self.last_view = view.uid
        _schedule_capture(view.uid)
        self._drop(context)
        bpy.ops.ed.undo_push(message="Review Markup")

    def _undo_last(self, context):
        st = context.scene.seiji_review
        while self.session:
            uid = self.session.pop()
            view, index, stroke = _find_stroke(st, uid)
            if stroke is None:
                continue
            if stroke.group:
                self.group_uid = stroke.group
            else:
                self.group_uid = ""
                self.made = max(0, self.made - 1)
                if stroke.number == st.counter:
                    st.counter -= 1
            _cache.pop(uid, None)
            view_uid = view.uid
            view.strokes.remove(index)
            if not len(view.strokes) and view_uid in self.session_views:
                _drop_view(st, _find_view(st, view_uid)[0])
                self.session_views.remove(view_uid)
            else:
                _schedule_capture(view_uid)
            bpy.ops.ed.undo_push(message="Remove Review Markup")
            break


# ---------------------------------------------------------------------------
# Captures
# ---------------------------------------------------------------------------

def _schedule_capture(view_uid):
    _pending_capture.add(view_uid)
    if bpy.app.timers.is_registered(_capture_timer):
        bpy.app.timers.unregister(_capture_timer)
    bpy.app.timers.register(_capture_timer, first_interval=0.6)


def _capture_timer():
    """Save a screen capture of each view that changed, if a viewport still shows it."""
    uids = list(_pending_capture)
    _pending_capture.clear()
    context = bpy.context
    st = getattr(context.scene, "seiji_review", None)
    if st is None:
        return None
    for uid in uids:
        _i, view = _find_view(st, uid)
        if view is None or not len(view.strokes):
            continue
        done = False
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                if done or area.type != 'VIEW_3D':
                    continue
                space = area.spaces.active
                if space.region_3d is None or not _matches(view, space, space.region_3d):
                    continue
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                path = os.path.join(review_dir(), "round_%02d_view_%02d.png" % (view.round_no, view.number))
                try:
                    with context.temp_override(window=window, area=area, region=region):
                        bpy.ops.screen.screenshot_area(filepath=path)
                    view.capture = path
                except Exception:
                    traceback.print_exc()
                done = True
    return None


# ---------------------------------------------------------------------------
# Panel operators
# ---------------------------------------------------------------------------

class VIEW3D_OT_seiji_review_goto(bpy.types.Operator):
    """Put the viewport back on this view, so its paint-over strokes show"""
    bl_idname = OP_GOTO
    bl_label = "Go to View"

    uid: StringProperty()

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    def execute(self, context):
        _i, view = _find_view(context.scene.seiji_review, self.uid)
        if view is None:
            return {'CANCELLED'}
        if not goto_view(context.scene, context.area, view):
            self.report({'WARNING'}, "Camera '%s' is no longer in the file" % view.camera)
            return {'CANCELLED'}
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_delete(bpy.types.Operator):
    """Delete this markup and all its strokes"""
    bl_idname = OP_DELETE
    bl_label = "Delete Markup"
    bl_options = {'UNDO'}

    uid: StringProperty()
    kind: EnumProperty(items=(('STROKE', "Markup", ""), ('VIEW', "View", "")))

    @classmethod
    def description(cls, context, properties):
        return "Delete this view and its markups" if properties.kind == 'VIEW' else "Delete this markup and all its strokes"

    def execute(self, context):
        st = context.scene.seiji_review
        if self.kind == 'VIEW':
            _index, view = _find_view(st, self.uid)
            if view is None:
                return {'CANCELLED'}
            uids = []
            for stroke in view.strokes:
                uids.extend(_group_uids(st, stroke.uid))
            _remove_strokes(st, uids)
        else:
            _remove_strokes(st, _group_uids(st, self.uid))
        _redraw_all()
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_select(bpy.types.Operator):
    """Select this markup: the others are dimmed, and new strokes join it. Click again to let go"""
    bl_idname = OP_SELECT
    bl_label = "Select Markup"

    uid: StringProperty()

    def execute(self, context):
        st = context.scene.seiji_review
        stroke = _find_stroke(st, self.uid)[2]
        if stroke is None:
            return {'CANCELLED'}
        if st.active == self.uid:
            st.active = ""
        else:
            st.active = self.uid
            st.verb = stroke.verb
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_submit(bpy.types.Operator):
    """Close this round of markups and start the next one. The round is written to the review folder and a one-line summary is copied, ready to paste"""
    bl_idname = OP_SUBMIT
    bl_label = "Submit Round"
    bl_options = {'UNDO'}

    def execute(self, context):
        scene = context.scene
        st = scene.seiji_review
        number = st.round_no
        for i in range(len(st.views) - 1, -1, -1):
            if st.views[i].round_no == number and not len(st.views[i].strokes):
                _drop_view(st, i)
        views = [v for v in st.views if v.round_no == number]
        if not views:
            self.report({'WARNING'}, "Nothing to submit yet")
            return {'CANCELLED'}
        if _live["running"]:
            _live["stop"] = True
        for view in views:
            view.submitted = True
        count = _count_markups(views)
        path = os.path.join(review_dir(), "round_%02d.json" % number)
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(export(scene, number, points=True), handle)
        except OSError as error:
            self.report({'WARNING'}, "Could not write %s: %s" % (path, error))
        name = os.path.basename(bpy.data.filepath) or "unsaved file"
        text = "Review round %d submitted: %d markup%s in %d view%s (%s)" % (
            number, count, "" if count == 1 else "s", len(views), "" if len(views) == 1 else "s", name)
        context.window_manager.clipboard = text
        st.round_no = number + 1
        st.counter = 0
        st.active = ""
        self.report({'INFO'}, text + ". Copied")
        for hook in list(SUBMIT_HOOKS):
            try:
                message = hook(context, number)
            except Exception:
                traceback.print_exc()
                message = "A tool that acts on submitted rounds failed, see the console"
            if message:
                self.report({'WARNING'} if message.startswith("Not sent") else {'INFO'}, message)
        _redraw_all()
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_clear(bpy.types.Operator):
    """Remove every submitted round: its markups, its captures and its round file. Markups that are not submitted yet are kept"""
    bl_idname = OP_CLEAR
    bl_label = "Clear Earlier Rounds"
    bl_options = {'UNDO'}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Clear Earlier Rounds", confirm_text="Clear",
            message="Deletes the markups, captures and round files of every submitted round. "
                    "Undo does not bring the files back")

    def execute(self, context):
        st = context.scene.seiji_review
        current = st.round_no
        rounds = {v.round_no for v in st.views if v.round_no != current}
        _remove_strokes(st, [s.uid for v in st.views if v.round_no != current for s in v.strokes])
        for i in range(len(st.views) - 1, -1, -1):
            if st.views[i].round_no != current:
                _drop_view(st, i)
        # With nothing drawn in the current round, numbering starts over too.
        fresh = not any(v.round_no == current for v in st.views)
        files = 0
        folder = review_dir(create=False)
        if os.path.isdir(folder):
            for name in os.listdir(folder):
                match = re.match(r"round_(\d+)(_view_\d+\.png|\.json)$", name)
                if match and (fresh or int(match.group(1)) < current):
                    rounds.add(int(match.group(1)))
                    try:
                        os.remove(os.path.join(folder, name))
                        files += 1
                    except OSError:
                        pass
            try:
                os.rmdir(folder)  # only goes when it is empty
            except OSError:
                pass
        if fresh:
            st.round_no = 1
            st.counter = 0
        st.active = ""
        count = len(rounds)
        self.report({'INFO'}, "Cleared %d round%s, %d file%s" % (
            count, "" if count == 1 else "s", files, "" if files == 1 else "s"))
        _redraw_all()
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_folder(bpy.types.Operator):
    """Open the folder with the captures and submitted rounds"""
    bl_idname = OP_FOLDER
    bl_label = "Open Review Folder"

    def execute(self, context):
        bpy.ops.wm.path_open(filepath=review_dir())
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------

class VIEW3D_PT_seiji_review(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Review"
    bl_label = "Review Markup"

    def draw(self, context):
        layout = self.layout
        st = context.scene.seiji_review
        running = _live["running"]

        row = layout.row()
        row.scale_y = 1.5
        row.operator(OP_MARKUP, text="Stop Marking Up" if running else "Mark Up",
                     icon='GREASEPENCIL', depress=running)

        col = layout.column(align=True)
        col.row(align=True).prop(st, "mode", expand=True)
        col.row(align=True).prop(st, "tool", expand=True, icon_only=True)
        col.row(align=True).prop(st, "verb", expand=True)

        row = layout.row(align=True)
        row.prop(st, "show", text="Show", toggle=True)
        row.prop(st, "show_resolved", text="Resolved", toggle=True)
        row.prop(st, "other_notes", text="Notes", toggle=True)
        row.prop(st, "width", text="Width")

        current = [v for v in st.views if v.round_no == st.round_no]
        count = _count_markups(current)
        layout.label(text="Round %d: %d markup%s" % (st.round_no, count, "" if count == 1 else "s"))
        for view in current:
            self._view(layout, st, view)
        row = layout.row()
        row.scale_y = 1.3
        row.enabled = count > 0
        label = next((text for text in (get(context) for get in SUBMIT_LABELS) if text), "Submit Round")
        row.operator(OP_SUBMIT, text=label, icon='EXPORT')

        earlier = [v for v in st.views if v.round_no != st.round_no]
        if earlier:
            row = layout.row()
            row.prop(st, "show_history", emboss=False,
                     icon='DISCLOSURE_TRI_DOWN' if st.show_history else 'DISCLOSURE_TRI_RIGHT')
            if st.show_history:
                shown = None
                for view in sorted(earlier, key=lambda v: (-v.round_no, v.number)):
                    if view.round_no != shown:
                        shown = view.round_no
                        strokes = [s for v in earlier if v.round_no == shown
                                   for s in v.strokes if not s.group]
                        left = sum(1 for s in strokes if s.status == 'OPEN')
                        layout.label(text="Round %d: %d of %d open" % (shown, left, len(strokes)))
                    self._view(layout, st, view)
        row = layout.row()
        row.enabled = bool(earlier) or st.round_no > 1
        row.operator(OP_CLEAR, icon='TRASH')
        layout.operator(OP_FOLDER, icon='FILE_FOLDER')

    @staticmethod
    def _view(layout, st, view):
        box = layout.box()
        row = box.row(align=True)
        op = row.operator(OP_GOTO, text="View %d" % view.number,
                          icon='VIEW_CAMERA' if view.perspective == 'CAMERA' else 'RESTRICT_VIEW_OFF')
        op.uid = view.uid
        op = row.operator(OP_DELETE, text="", icon='X')
        op.uid = view.uid
        op.kind = 'VIEW'
        for stroke in view.strokes:
            if stroke.group:
                continue  # listed with the first stroke of its markup
            extra = len(_group_uids(st, stroke.uid)) - 1
            row = box.row(align=True)
            split = row.split(factor=0.3 if extra else 0.22, align=True)
            op = split.operator(OP_SELECT, icon=VERB_ICON[stroke.verb], depress=st.active == stroke.uid,
                                text="%d  x%d" % (stroke.number, extra + 1) if extra else str(stroke.number))
            op.uid = stroke.uid
            split.prop(stroke, "note", text="")
            if stroke.status == 'DONE':
                row.label(text="", icon='CHECKMARK')
            elif stroke.status == 'CANT':
                row.label(text="", icon='ERROR')
            op = row.operator(OP_DELETE, text="", icon='X')
            op.uid = stroke.uid
            op.kind = 'STROKE'
            if stroke.reply:
                box.label(text=stroke.reply, icon='BLANK1')


# ---------------------------------------------------------------------------

@persistent
def _reset(*_args):
    _cache.clear()
    _pending_capture.clear()


_classes = (
    SeijiReviewStroke,
    SeijiReviewView,
    SeijiReviewSettings,
    VIEW3D_OT_seiji_review_markup,
    VIEW3D_OT_seiji_review_goto,
    VIEW3D_OT_seiji_review_delete,
    VIEW3D_OT_seiji_review_submit,
    VIEW3D_OT_seiji_review_folder,
    VIEW3D_OT_seiji_review_select,
    VIEW3D_OT_seiji_review_clear,
    VIEW3D_PT_seiji_review,
)
_keymaps = []
_state = {"classes": [], "prop": False, "view": None, "pixel": None, "handlers": False}


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)
    bpy.types.Scene.seiji_review = PointerProperty(type=SeijiReviewSettings)
    _state["prop"] = True

    _state["view"] = bpy.types.SpaceView3D.draw_handler_add(_draw_view, (), 'WINDOW', 'POST_VIEW')
    _state["pixel"] = bpy.types.SpaceView3D.draw_handler_add(_draw_pixel, (), 'WINDOW', 'POST_PIXEL')
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        handlers.append(_reset)
    _state["handlers"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="3D View", space_type='VIEW_3D')
        _keymaps.append((km, km.keymap_items.new(OP_MARKUP, 'M', 'PRESS', shift=True, alt=True)))


def unregister():
    _live.update(running=False, stop=True, preview=None, typing="")
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()
    if bpy.app.timers.is_registered(_capture_timer):
        bpy.app.timers.unregister(_capture_timer)
    if _state["handlers"]:
        for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
            if _reset in handlers:
                handlers.remove(_reset)
        _state["handlers"] = False
    for key in ("view", "pixel"):
        if _state[key] is not None:
            bpy.types.SpaceView3D.draw_handler_remove(_state[key], 'WINDOW')
            _state[key] = None
    _cache.clear()
    if _state["prop"]:
        del bpy.types.Scene.seiji_review
        _state["prop"] = False
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
    _redraw_all()
